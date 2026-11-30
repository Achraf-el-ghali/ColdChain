"""
Logique metier de la chaine du froid (independante du HTTP et du MQTT).

Algorithme du professeur, applique a chaque nouvelle mesure :

    si 2 <= T <= 8 :  incident = 0          sinon : incident = 1
    if (incident)     compteur++            else  compteur = 0

Puis l'escalade : le compteur indique depuis combien de mesures le
probleme dure. Quand il atteint le seuil d'un operateur, on previent cet
operateur (op1 -> alerte, op2 -> severe, op3 -> critique). Chaque operateur
n'est prevenu qu'UNE fois par incident, et l'escalade s'arrete des qu'un
operateur a accuse reception (reglable par l'administrateur).

Les envois (Telegram, e-mail) ne bloquent jamais l'enregistrement d'une
mesure : une erreur est ecrite dans la console et dans l'historique des
notifications, et l'ESP8266 recoit toujours sa reponse 201.
"""
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import List, Optional

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Avg, Count, Max, Min, Q
from django.utils import timezone

from .models import (LIBELLES_NIVEAU, Commentaire, Configuration, Dht11, Incident,
                     Notification, Operateur)

log = logging.getLogger("DHT")

EMOJI_NIVEAU = {1: "⚠️", 2: "🟠", 3: "🔴"}


# ---------------------------------------------------------------------------
# 1) Evaluation d'une mesure : incident, compteur, op1/op2/op3, journal
# ---------------------------------------------------------------------------
@dataclass
class Evenement:
    type: str                       # "ouverture" | "escalade" | "fermeture" | "en_ligne"
    incident: Optional[Incident]
    mesure: Dht11
    niveau: int = 0


def evaluer_mesure(mesure: Dht11, conf: Optional[Configuration] = None) -> List[Evenement]:
    """Calcule les variables du professeur pour `mesure` et met a jour le journal.

    Retourne la liste des evenements a notifier (les envois se font ensuite,
    hors de la transaction, avec `notifier`).
    """
    conf = conf or Configuration.get()
    evenements: List[Evenement] = []

    with transaction.atomic():
        precedente = (Dht11.objects.filter(pk__lt=mesure.pk).order_by("-pk").first())

        # --- Algorithme du professeur ---
        incident = mesure.temp is not None and not conf.plage_ok(mesure.temp)
        compteur_precedent = precedente.compteur if precedente else 0
        compteur = compteur_precedent + 1 if incident else 0
        niveau = conf.niveau_pour(compteur) if incident else 0

        mesure.incident = incident
        mesure.compteur = compteur
        mesure.op1, mesure.op2, mesure.op3 = niveau >= 1, niveau >= 2, niveau >= 3
        mesure.save(update_fields=["incident", "compteur", "op1", "op2", "op3"])

        # --- Capteur de nouveau en ligne apres une coupure signalee ---
        if precedente and conf.hors_ligne_signale_le and precedente.dt \
                and conf.hors_ligne_signale_le > precedente.dt:
            evenements.append(Evenement("en_ligne", None, mesure))

        # --- Journal d'incidents ---
        ouvert = (Incident.objects.select_for_update()
                  .filter(fin__isnull=True).order_by("-debut").first())
        if incident:
            if ouvert is None:
                ouvert = Incident.objects.create(debut=mesure.dt or timezone.now(),
                                                 temp_min_obs=mesure.temp,
                                                 temp_max_obs=mesure.temp)
                evenements.append(Evenement("ouverture", ouvert, mesure))
                log.warning("Incident n°%s ouvert : %.1f °C hors plage [%g ; %g]",
                            ouvert.pk, mesure.temp, conf.temp_min, conf.temp_max)
            ouvert.nb_mesures += 1
            ouvert.temp_min_obs = min(ouvert.temp_min_obs, mesure.temp) \
                if ouvert.temp_min_obs is not None else mesure.temp
            ouvert.temp_max_obs = max(ouvert.temp_max_obs, mesure.temp) \
                if ouvert.temp_max_obs is not None else mesure.temp
            ouvert.compteur_max = max(ouvert.compteur_max, compteur)
            if niveau > ouvert.niveau:
                nouveaux_niveaux = range(ouvert.niveau + 1, niveau + 1)
                ouvert.niveau = niveau
                if conf.escalade_stop_si_accuse and ouvert.est_accuse:
                    log.info("Incident n°%s deja pris en charge : pas d'escalade", ouvert.pk)
                else:
                    evenements += [Evenement("escalade", ouvert, mesure, n)
                                   for n in nouveaux_niveaux]
            ouvert.save()
        elif ouvert is not None:
            ouvert.fin = mesure.dt or timezone.now()
            ouvert.save(update_fields=["fin"])
            evenements.append(Evenement("fermeture", ouvert, mesure))
            log.info("Incident n°%s termine (duree %s)", ouvert.pk, ouvert.duree_lisible)

    return evenements


# ---------------------------------------------------------------------------
# 2) Destinataires et envois
# ---------------------------------------------------------------------------
@dataclass
class Destinataire:
    nom: str
    niveau: int = 0
    chat_id: str = ""
    email: str = ""
    user_id: Optional[int] = None


def destinataires_niveau(niveau: int) -> List[Destinataire]:
    """Operateurs actifs d'un niveau. Niveau 1 sans operateur -> contact du .env."""
    ops = (Operateur.objects.filter(actif=True, niveau=niveau).select_related("user"))
    liste = [Destinataire(nom=str(op), niveau=op.niveau, chat_id=op.telegram_chat_id,
                          email=op.user.email if op.recevoir_email else "",
                          user_id=op.user_id)
             for op in ops]
    if not liste and niveau == 1 and (settings.TELEGRAM_CHAT_ID or settings.ALERT_EMAIL_TO):
        liste.append(Destinataire(nom="contact par defaut (.env)", niveau=1,
                                  chat_id=settings.TELEGRAM_CHAT_ID,
                                  email=settings.ALERT_EMAIL_TO))
    return liste


def destinataires_jusqua(niveau: int) -> List[Destinataire]:
    liste = []
    for n in range(1, niveau + 1):
        liste += destinataires_niveau(n)
    return liste


def _clavier_accuse(incident: Optional[Incident], base_url: str):
    """Boutons Telegram : "J'ai vu" (webhook) et lien vers le journal (https seulement)."""
    if incident is None:
        return None
    try:
        from telebot import types
    except ImportError:  # pragma: no cover
        return None
    clavier = types.InlineKeyboardMarkup()
    boutons = [types.InlineKeyboardButton("✅ J'ai vu (accuser réception)",
                                          callback_data=f"ack:{incident.pk}")]
    if base_url.startswith("https://"):
        boutons.append(types.InlineKeyboardButton(
            "📋 Journal", url=f"{base_url}/journal/{incident.pk}/"))
    clavier.row(*boutons)
    return clavier


def envoyer_telegram(chat_id: str, texte: str, clavier=None):
    import telebot
    bot = telebot.TeleBot(settings.TELEGRAM_TOKEN)
    bot.send_message(chat_id, texte, reply_markup=clavier)


def envoyer(texte: str, destinataires: List[Destinataire], type_: str,
            incident: Optional[Incident] = None, niveau: int = 0, sujet: str = "",
            base_url: str = "", avec_bouton: bool = False) -> List[Notification]:
    """Envoie `texte` a chaque destinataire (Telegram puis e-mail) et garde une trace."""
    conf = Configuration.get()
    traces = []

    def tracer(canal, destinataire, succes=True, erreur=""):
        traces.append(Notification.objects.create(
            incident=incident, type=type_, canal=canal, niveau=niveau,
            destinataire=destinataire[:150], message=texte, succes=succes, erreur=erreur))

    if not conf.notifications_actives or not destinataires:
        raison = ("notifications desactivees" if not conf.notifications_actives
                  else f"aucun operateur de niveau {niveau}")
        print(f"[ALERTE] (console, {raison}) {texte}", flush=True)
        tracer("console", raison)
        return traces

    clavier = _clavier_accuse(incident, base_url) if avec_bouton else None
    for dest in destinataires:
        if dest.chat_id:
            try:
                if not settings.TELEGRAM_TOKEN:
                    raise ValueError("TELEGRAM_TOKEN vide dans .env")
                envoyer_telegram(dest.chat_id, texte, clavier)
                print(f"[ALERTE] Telegram envoyé à {dest.nom}", flush=True)
                tracer("telegram", f"{dest.nom} ({dest.chat_id})")
            except Exception as e:  # une erreur Telegram n'arrete rien
                print(f"[ALERTE] ERREUR Telegram ({dest.nom}) : {e}", flush=True)
                tracer("telegram", f"{dest.nom} ({dest.chat_id})", False, str(e))
        if dest.email:
            try:
                send_mail(subject=sujet or "Cold Chain", message=texte,
                          from_email=settings.DEFAULT_FROM_EMAIL,
                          recipient_list=[dest.email], fail_silently=False)
                print(f"[ALERTE] Gmail envoyé à {dest.nom}", flush=True)
                tracer("email", f"{dest.nom} <{dest.email}>")
            except Exception as e:  # une erreur Gmail n'arrete rien
                print(f"[ALERTE] ERREUR Gmail ({dest.nom}) : {e}", flush=True)
                tracer("email", f"{dest.nom} <{dest.email}>", False, str(e))
    return traces


# ---------------------------------------------------------------------------
# 3) Messages
# ---------------------------------------------------------------------------
def _heure(dt):
    return timezone.localtime(dt).strftime("%H:%M:%S") if dt else "?"


def message_alerte(ev: Evenement, conf: Configuration, base_url: str) -> str:
    m, inc, n = ev.mesure, ev.incident, ev.niveau
    lien = f"\nJournal : {base_url}/journal/{inc.pk}/" if base_url else ""
    return (f"{EMOJI_NIVEAU.get(n, '⚠️')} Alerte Cold Chain – niveau {n} "
            f"({LIBELLES_NIVEAU[n]})\n"
            f"Incident n°{inc.pk} depuis {_heure(inc.debut)} ({inc.duree_lisible})\n"
            f"Température = {m.temp:.1f} °C (plage normale {conf.temp_min:g} – "
            f"{conf.temp_max:g} °C), humidité = {m.hum if m.hum is not None else '?'} %\n"
            f"Compteur = {m.compteur} mesure(s) hors plage de suite, à {_heure(m.dt)}"
            f"{lien}")


def message_fin(ev: Evenement) -> str:
    inc = ev.incident
    accuse = (f"pris en charge par {inc.accuse_par.get_full_name() or inc.accuse_par}"
              if inc.accuse_par else "sans accusé de réception")
    return (f"✅ Cold Chain – retour à la normale\n"
            f"Incident n°{inc.pk} terminé à {_heure(inc.fin)} : "
            f"{ev.mesure.temp:.1f} °C\n"
            f"Durée : {inc.duree_lisible} ; températures {inc.temp_min_obs:.1f} – "
            f"{inc.temp_max_obs:.1f} °C ; niveau atteint : {inc.libelle_niveau} ; {accuse}.")


def notifier(evenements: List[Evenement], base_url: str = "") -> None:
    """Envoie les notifications d'une liste d'evenements (apres l'enregistrement)."""
    if not evenements:
        return
    base_url = settings.SITE_URL or base_url.rstrip("/")
    conf = Configuration.get()
    for ev in evenements:
        # LED de la carte = alarme locale (MQTT), comme l'actionneur du TP
        if conf.led_alarme_auto and ev.type in ("ouverture", "fermeture"):
            publier_led("ON" if ev.type == "ouverture" else "OFF", source="auto")
        if ev.type == "escalade":
            envoyer(message_alerte(ev, conf, base_url), destinataires_niveau(ev.niveau),
                    "alerte", ev.incident, ev.niveau,
                    sujet=f"Cold Chain – alerte niveau {ev.niveau} "
                          f"({LIBELLES_NIVEAU[ev.niveau]})",
                    base_url=base_url, avec_bouton=True)
        elif ev.type == "fermeture" and ev.incident.niveau >= 1:
            ev.incident.refresh_from_db()
            envoyer(message_fin(ev), destinataires_jusqua(ev.incident.niveau),
                    "retour_normal", ev.incident, ev.incident.niveau,
                    sujet="Cold Chain – retour à la normale")
        elif ev.type == "en_ligne":
            envoyer(f"📡 Cold Chain – le capteur envoie de nouveau des mesures "
                    f"({ev.mesure.temp} °C à {_heure(ev.mesure.dt)}).",
                    destinataires_niveau(1), "en_ligne", sujet="Cold Chain – capteur en ligne")


def traiter_nouvelle_mesure(mesure: Dht11, base_url: str = "") -> List[Evenement]:
    """Point d'entree unique (API HTTP, MQTT, simulateur)."""
    evenements = evaluer_mesure(mesure)
    try:
        notifier(evenements, base_url)
    except Exception as e:  # jamais d'erreur 500 pour l'ESP a cause d'une alerte
        log.exception("Erreur pendant les notifications : %s", e)
    return evenements


# ---------------------------------------------------------------------------
# 4) Actions des operateurs : accuse de reception et commentaires
# ---------------------------------------------------------------------------
class DejaAccuse(Exception):
    def __init__(self, incident):
        super().__init__(f"Incident n°{incident.pk} deja pris en charge")
        self.incident = incident


def peut_agir(user) -> bool:
    """Administrateur ou operateur actif."""
    if not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser or user.is_staff:
        return True
    op = getattr(user, "operateur", None)
    return bool(op and op.actif)


def accuser_reception(incident: Incident, user, prevenir: bool = True) -> Incident:
    """Accuse de reception : UNE seule fois par incident (regle du professeur)."""
    with transaction.atomic():
        inc = Incident.objects.select_for_update().get(pk=incident.pk)
        if inc.accuse_le is not None:
            raise DejaAccuse(inc)
        inc.accuse_par = user
        inc.accuse_le = timezone.now()
        inc.save(update_fields=["accuse_par", "accuse_le"])
    nom = user.get_full_name() or user.get_username()
    log.info("Incident n°%s : accuse de reception par %s", inc.pk, nom)
    autres = ([d for d in destinataires_jusqua(inc.niveau) if d.user_id != user.pk]
              if prevenir and inc.niveau >= 1 else [])
    if autres:   # previent les autres operateurs deja alertes
        try:
            envoyer(f"👤 Incident n°{inc.pk} pris en charge par {nom} à "
                    f"{_heure(inc.accuse_le)}.", autres, "prise_en_charge", inc, inc.niveau,
                    sujet=f"Cold Chain – incident n°{inc.pk} pris en charge")
        except Exception as e:
            log.exception("Erreur notification de prise en charge : %s", e)
    return inc


def accuse_depuis_telegram(chat_id: str, donnees: str) -> str:
    """Bouton "J'ai vu" d'une alerte Telegram (donnees = "ack:<id incident>").

    Retourne le texte affiche a l'operateur dans Telegram.
    """
    if not donnees.startswith("ack:"):
        return "Action inconnue."
    try:
        incident = Incident.objects.get(pk=int(donnees.split(":", 1)[1]))
    except (ValueError, Incident.DoesNotExist):
        return "Incident introuvable."
    op = (Operateur.objects.select_related("user")
          .filter(telegram_chat_id=str(chat_id), actif=True).first())
    if op is None:
        return (f"Compte opérateur introuvable pour le chat_id {chat_id}. "
                f"Demandez à l'administrateur de l'ajouter dans Cold Chain.")
    try:
        accuser_reception(incident, op.user)
    except DejaAccuse as e:
        par = e.incident.accuse_par
        nom = (par.get_full_name() or par.get_username()) if par else "?"
        return f"Incident n°{incident.pk} déjà pris en charge par {nom}."
    return f"Merci {op.nom_complet} : accusé de réception enregistré pour l'incident n°{incident.pk}."


def ajouter_commentaire(incident: Incident, user, texte: str) -> Commentaire:
    texte = (texte or "").strip()
    if not texte:
        raise ValueError("Le commentaire est vide.")
    return Commentaire.objects.create(incident=incident, auteur=user, texte=texte[:2000])


# ---------------------------------------------------------------------------
# 5) Capteur hors ligne
# ---------------------------------------------------------------------------
def age_derniere_mesure(maintenant=None) -> Optional[int]:
    derniere = Dht11.objects.order_by("-pk").first()
    if not derniere or not derniere.dt:
        return None
    maintenant = maintenant or timezone.now()
    return max(0, int((maintenant - derniere.dt).total_seconds()))


def verifier_hors_ligne(maintenant=None) -> bool:
    """Previent (une seule fois par coupure) si le capteur ne parle plus.

    Appelee par le tableau de bord (/api/etat/) et par la commande
    `python manage.py verifier_capteur`. Retourne True si une alerte est partie.
    """
    maintenant = maintenant or timezone.now()
    derniere = Dht11.objects.order_by("-pk").first()
    if not derniere or not derniere.dt:
        return False
    conf = Configuration.get()
    age = (maintenant - derniere.dt).total_seconds()
    if age <= conf.hors_ligne_apres_s:
        return False
    # Reservation atomique : un seul processus envoie l'alerte pour cette coupure
    pris = (Configuration.objects.filter(pk=1)
            .filter(Q(hors_ligne_signale_le__isnull=True)
                    | Q(hors_ligne_signale_le__lt=derniere.dt))
            .update(hors_ligne_signale_le=maintenant))
    if not pris:
        return False
    minutes = int(age // 60)
    envoyer(f"📡 Cold Chain – capteur hors ligne : aucune mesure depuis {minutes} min "
            f"(dernière à {_heure(derniere.dt)}, {derniere.temp} °C). Vérifier l'ESP8266, "
            f"le Wi-Fi et le serveur.", destinataires_niveau(1), "hors_ligne",
            sujet="Cold Chain – capteur hors ligne")
    return True


# ---------------------------------------------------------------------------
# 6) Statistiques
# ---------------------------------------------------------------------------
def statistiques(heures: int = 24, maintenant=None) -> dict:
    maintenant = maintenant or timezone.now()
    depuis = maintenant - timedelta(hours=heures)
    qs = Dht11.objects.filter(dt__gte=depuis, temp__isnull=False)
    agg = qs.aggregate(nb=Count("id"), tmin=Min("temp"), tmax=Max("temp"), tmoy=Avg("temp"),
                       hmoy=Avg("hum"), hors_plage=Count("id", filter=Q(incident=True)))
    nb = agg["nb"] or 0
    return {
        "heures": heures,
        "nb_mesures": nb,
        "temp_min": agg["tmin"],
        "temp_max": agg["tmax"],
        "temp_moy": round(agg["tmoy"], 2) if agg["tmoy"] is not None else None,
        "hum_moy": round(agg["hmoy"], 1) if agg["hmoy"] is not None else None,
        "conformite_pct": round(100 * (nb - agg["hors_plage"]) / nb, 1) if nb else None,
        "nb_incidents": Incident.objects.filter(debut__gte=depuis).count(),
    }


# ---------------------------------------------------------------------------
# 7) LED de la carte (actionneur) par MQTT - TP "Communication MQTT"
#    topic devices/<carte>/cmd/led, message "ON" ou "OFF"
# ---------------------------------------------------------------------------
class MqttIndisponible(Exception):
    pass


def mqtt_publier(topic: str, message: str) -> None:
    """Publie un message sur le broker Mosquitto (QoS 1, retenu : la carte
    recoit le dernier etat meme si elle se reconnecte apres)."""
    try:
        import paho.mqtt.client as mqtt
    except ImportError as e:
        raise MqttIndisponible("paho-mqtt n'est pas installe (pip install -r requirements.txt)") \
            from e
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if settings.MQTT_USERNAME:
        client.username_pw_set(settings.MQTT_USERNAME, settings.MQTT_PASSWORD)
    try:
        client.connect(settings.MQTT_HOST, settings.MQTT_PORT, keepalive=10)
    except OSError as e:
        raise MqttIndisponible(f"broker MQTT injoignable ({settings.MQTT_HOST}:"
                               f"{settings.MQTT_PORT}) : {e}") from e
    client.loop_start()
    try:
        info = client.publish(topic, message, qos=1, retain=True)
        try:
            info.wait_for_publish(timeout=5)   # attend l'accuse de reception du broker (QoS 1)
        except (RuntimeError, ValueError) as e:
            raise MqttIndisponible(f"publication MQTT impossible : {e}") from e
        if not info.is_published():
            raise MqttIndisponible("le broker n'a pas confirme la publication (5 s)")
    finally:
        client.disconnect()
        client.loop_stop()


def publier_led(commande: str, source: str = "dashboard", user=None,
                carte: Optional[str] = None):
    """Allume ("ON") ou eteint ("OFF") la LED de l'ESP8266 et garde une trace.

    Leve ValueError si la commande est invalide ; une panne du broker est
    enregistree dans la commande (envoyee=False) et n'interrompt rien.
    """
    from .models import CommandeLed

    commande = (commande or "").strip().upper()
    if commande not in ("ON", "OFF"):
        raise ValueError("La commande doit etre ON ou OFF.")
    carte = carte or settings.MQTT_CARTE
    cmd = CommandeLed(carte=carte, commande=commande, source=source,
                      utilisateur=user if getattr(user, "is_authenticated", False) else None)
    try:
        mqtt_publier(settings.MQTT_TOPIC_LED_FMT.format(carte=carte), commande)
        cmd.envoyee = True
        log.info("LED %s publiee pour %s (%s)", commande, carte, source)
    except MqttIndisponible as e:
        cmd.erreur = str(e)
        log.warning("LED %s non envoyee : %s", commande, e)
    cmd.save()
    return cmd


def confirmer_etat_led(carte: str, etat: str) -> None:
    """La carte renvoie son etat reel (topic devices/<carte>/state/led)."""
    from .models import CommandeLed

    etat = (etat or "").strip().upper()
    cmd = (CommandeLed.objects.filter(carte=carte, commande=etat, envoyee=True,
                                      confirmee_le__isnull=True).first())
    if cmd:
        cmd.confirmee_le = timezone.now()
        cmd.save(update_fields=["confirmee_le"])


def etat_led(carte: Optional[str] = None) -> dict:
    from .models import CommandeLed

    carte = carte or settings.MQTT_CARTE
    derniere = CommandeLed.objects.filter(carte=carte).first()
    if derniere is None:
        return {"carte": carte, "etat": None, "le": None, "envoyee": None, "confirmee": None,
                "erreur": ""}
    return {"carte": carte, "etat": derniere.commande, "le": derniere.cree_le,
            "envoyee": derniere.envoyee, "confirmee": derniere.confirmee_le is not None,
            "source": derniere.get_source_display(), "erreur": derniere.erreur}


# ---------------------------------------------------------------------------
# 8) Archivage des incidents (etape 4)
# ---------------------------------------------------------------------------
def archiver(incident: Incident, user) -> Incident:
    """Range un incident TERMINE dans l'historique (les incidents en cours restent visibles)."""
    if incident.est_ouvert:
        raise ValueError("Un incident en cours ne peut pas etre archive.")
    if incident.archive:
        raise ValueError("Cet incident est deja archive.")
    incident.archive = True
    incident.archive_le = timezone.now()
    incident.archive_par = user
    incident.save(update_fields=["archive", "archive_le", "archive_par"])
    log.info("Incident n°%s archive par %s", incident.pk, user)
    return incident


def desarchiver(incident: Incident) -> Incident:
    incident.archive = False
    incident.archive_le = None
    incident.archive_par = None
    incident.save(update_fields=["archive", "archive_le", "archive_par"])
    return incident
