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
        tracer("console", raison)
        ligne = f"[ALERTE] (console, {raison}) {texte}"
        try:
            print(ligne, flush=True)
        except UnicodeEncodeError:      # console Windows (cp1252) sans emojis
            print(ligne.encode("ascii", "replace").decode(), flush=True)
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
        verifier_prevision(mesure)          # IA : alerte avant l'incident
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


def peut_agir_sur(user, incident: Incident) -> bool:
    """Affichage conditionnel des operateurs (etape 1 du TP du professeur) :
    un operateur n'intervient sur un incident que lorsque celui-ci a atteint
    SON niveau (op1 des l'alerte, op2 au niveau severe, op3 au niveau critique).
    L'administrateur peut toujours agir."""
    if not peut_agir(user):
        return False
    if user.is_superuser or user.is_staff:
        return True
    return incident.niveau >= user.operateur.niveau


def raison_refus(user, incident: Incident) -> str:
    if not getattr(user, "is_authenticated", False):
        return "Connexion requise."
    if not peut_agir(user):
        return "Reserve aux operateurs et a l'administrateur."
    n = user.operateur.niveau
    return (f"L'operateur {n} intervient a partir du niveau {n} "
            f"({LIBELLES_NIVEAU[n]}) ; cet incident est au niveau {incident.niveau} "
            f"({LIBELLES_NIVEAU.get(incident.niveau, '?')}).")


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
    if not peut_agir_sur(op.user, incident):
        return raison_refus(op.user, incident)
    try:
        accuser_reception(incident, op.user)
    except DejaAccuse as e:
        par = e.incident.accuse_par
        nom = (par.get_full_name() or par.get_username()) if par else "?"
        return f"Incident n°{incident.pk} déjà pris en charge par {nom}."
    return f"Merci {op.nom_complet} : accusé de réception enregistré pour l'incident n°{incident.pk}."


def modifier_commentaire(commentaire: Commentaire, user, texte: str) -> Commentaire:
    """Chaque operateur ne modifie QUE ses propres commentaires (l'admin peut tout moderer)."""
    if not (commentaire.auteur_id == user.pk or user.is_superuser):
        raise PermissionError("Vous ne pouvez modifier que vos propres commentaires.")
    texte = (texte or "").strip()
    if not texte:
        raise ValueError("Le commentaire est vide.")
    commentaire.texte = texte[:2000]
    commentaire.modifie_le = timezone.now()
    commentaire.save(update_fields=["texte", "modifie_le"])
    return commentaire


def supprimer_commentaire(commentaire: Commentaire, user) -> None:
    if not (commentaire.auteur_id == user.pk or user.is_superuser):
        raise PermissionError("Vous ne pouvez supprimer que vos propres commentaires.")
    commentaire.delete()


def operateurs_par_niveau(incident: Optional[Incident] = None) -> List[dict]:
    """Les 3 niveaux d'operateurs, et pour un incident : sollicite ou non, et quand."""
    liste = []
    for n in (1, 2, 3):
        ops = Operateur.objects.filter(actif=True, niveau=n).select_related("user")
        notif = (incident.notifications.filter(type="alerte", niveau=n).order_by("cree_le").first()
                 if incident is not None else None)
        liste.append({"niveau": n, "libelle": LIBELLES_NIVEAU[n],
                      "noms": [op.nom_complet for op in ops],
                      "sollicite": incident is not None and incident.niveau >= n,
                      "prevenu_le": notif.cree_le if notif else None})
    return liste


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
    temperatures = list(qs.values_list("temp", flat=True))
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
        "mkt": mkt(temperatures),          # Mean Kinetic Temperature (pharmacie)
    }


# ---------------------------------------------------------------------------
# 7) MQTT MULTI-BROKERS : LED de la carte (actionneur) et pont PythonAnywhere
#    Topics du TP : devices/<carte>/cmd/led ("ON" / "OFF")
#    Brokers : settings.MQTT_BROKERS (local Mosquitto, HiveMQ public, HiveMQ Cloud)
# ---------------------------------------------------------------------------
class MqttIndisponible(Exception):
    pass


def topic_broker(broker: dict, topic: str) -> str:
    """Ajoute le prefixe du broker (ex. broker public partage par tous)."""
    return f"{broker['prefixe']}/{topic}" if broker.get("prefixe") else topic


def topic_sans_prefixe(broker: dict, topic: str) -> str:
    prefixe = broker.get("prefixe")
    if prefixe and topic.startswith(prefixe + "/"):
        return topic[len(prefixe) + 1:]
    return topic


def client_mqtt(broker: dict, client_id: Optional[str] = None):
    """Client paho MQTT 5 configure pour un broker (identifiants, TLS)."""
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or "",
                         protocol=mqtt.MQTTv5)
    if broker.get("utilisateur"):
        client.username_pw_set(broker["utilisateur"], broker.get("mot_de_passe"))
    if broker.get("tls"):
        client.tls_set()   # certificats publics du systeme (HiveMQ Cloud)
    return client


def proprietes_mqtt5(source: str = "django", expiration_s: Optional[int] = None):
    """Proprietes MQTT 5 d'un message : expiration, type de contenu, proprietes utilisateur."""
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.properties import Properties

    props = Properties(PacketTypes.PUBLISH)
    if expiration_s:
        props.MessageExpiryInterval = int(expiration_s)
    props.ContentType = "text/plain"
    props.UserProperty = [("source", source), ("application", "coldchain")]
    return props


def _publier_sur(broker: dict, topic: str, message: str, source: str = "django") -> None:
    """Publie un message retenu (QoS 1, MQTT 5) sur UN broker et attend son accuse."""
    try:
        client = client_mqtt(broker)
    except ImportError as e:
        raise MqttIndisponible("paho-mqtt n'est pas installe") from e
    try:
        client.connect(broker["hote"], broker["port"], keepalive=10)
    except OSError as e:
        raise MqttIndisponible(f"{broker['hote']}:{broker['port']} injoignable ({e})") from e
    client.loop_start()
    try:
        info = client.publish(topic_broker(broker, topic), message, qos=1, retain=True,
                              properties=proprietes_mqtt5(source, settings.MQTT_EXPIRATION_LED_S))
        try:
            info.wait_for_publish(timeout=5)   # accuse de reception du broker (QoS 1)
        except (RuntimeError, ValueError) as e:
            raise MqttIndisponible(f"publication impossible : {e}") from e
        if not info.is_published():
            raise MqttIndisponible("pas d'accuse du broker en 5 s")
    finally:
        client.disconnect()
        client.loop_stop()


def mqtt_publier(topic: str, message: str, source: str = "django") -> List[tuple]:
    """Publie sur TOUS les brokers configures. Retourne [(nom, ok, erreur), ...].

    Leve MqttIndisponible seulement si AUCUN broker n'a accepte le message.
    """
    resultats = []
    for broker in settings.MQTT_BROKERS:
        try:
            _publier_sur(broker, topic, message, source)
            resultats.append((broker["nom"], True, ""))
        except MqttIndisponible as e:
            resultats.append((broker["nom"], False, str(e)))
    if not any(ok for _, ok, _ in resultats):
        raise MqttIndisponible(" ; ".join(f"{n} : {err}" for n, _, err in resultats))
    return resultats


def publier_led(commande: str, source: str = "dashboard", user=None,
                carte: Optional[str] = None):
    """Allume ("ON") ou eteint ("OFF") la LED de l'ESP8266 et garde une trace.

    - PC (MQTT actif) : publication sur tous les brokers ;
    - PythonAnywhere (MQTT impossible) : la commande attend le pont du PC.
    Leve ValueError si la commande est invalide ; une panne n'interrompt rien.
    """
    from .models import CommandeLed

    commande = (commande or "").strip().upper()
    if commande not in ("ON", "OFF"):
        raise ValueError("La commande doit etre ON ou OFF.")
    carte = carte or settings.MQTT_CARTE
    cmd = CommandeLed(carte=carte, commande=commande, source=source,
                      utilisateur=user if getattr(user, "is_authenticated", False) else None)
    if not settings.MQTT_ACTIF:
        cmd.erreur = "en attente du pont MQTT du PC"
        cmd.save()
        log.info("LED %s en attente du pont (%s)", commande, source)
        return cmd
    try:
        resultats = mqtt_publier(settings.MQTT_TOPIC_LED_FMT.format(carte=carte), commande,
                                 source=source)
        cmd.envoyee = True
        cmd.brokers = ", ".join(f"{n} {'OK' if ok else 'echec'}" for n, ok, _ in resultats)
        cmd.erreur = " ; ".join(f"{n} : {e}" for n, ok, e in resultats if not ok)[:1000]
        log.info("LED %s publiee pour %s (%s) : %s", commande, carte, source, cmd.brokers)
    except MqttIndisponible as e:
        cmd.erreur = str(e)[:1000]
        cmd.brokers = "aucun broker joignable"
        log.warning("LED %s non envoyee : %s", commande, e)
    cmd.save()
    return cmd


def confirmer_etat_led(carte: str, etat: str) -> None:
    """La carte renvoie son etat reel (topic devices/<carte>/state/led)."""
    from .models import CommandeLed

    etat = (etat or "").strip().upper()
    cmd = (CommandeLed.objects.filter(carte=carte, commande=etat, confirmee_le__isnull=True)
           .filter(Q(envoyee=True) | Q(relayee_le__isnull=False)).first())
    if cmd:
        cmd.confirmee_le = timezone.now()
        cmd.save(update_fields=["confirmee_le"])


def etat_led(carte: Optional[str] = None) -> dict:
    from .models import CommandeLed

    carte = carte or settings.MQTT_CARTE
    derniere = CommandeLed.objects.filter(carte=carte).first()
    if derniere is None:
        return {"carte": carte, "etat": None, "le": None, "envoyee": None, "confirmee": None,
                "en_attente": False, "relayee": False, "brokers": "", "erreur": ""}
    en_attente = not derniere.envoyee and derniere.relayee_le is None and not settings.MQTT_ACTIF
    return {"carte": carte, "etat": derniere.commande, "le": derniere.cree_le,
            "envoyee": derniere.envoyee or derniere.relayee_le is not None,
            "confirmee": derniere.confirmee_le is not None,
            "en_attente": en_attente, "relayee": derniere.relayee_le is not None,
            "source": derniere.get_source_display(), "brokers": derniere.brokers,
            "erreur": "" if en_attente else derniere.erreur}


# ---------------------------------------------------------------------------
# Supervision des brokers et pont PC -> PythonAnywhere
# ---------------------------------------------------------------------------
def maj_etat_broker(broker: dict, **champs):
    """Met a jour (ou cree) la ligne de supervision d'un broker."""
    from .models import EtatBroker

    defaults = {"libelle": broker.get("libelle", broker["nom"]), "hote": broker["hote"],
                "port": broker["port"], "tls": bool(broker.get("tls"))}
    defaults.update(champs)
    obj, _ = EtatBroker.objects.update_or_create(nom=broker["nom"], defaults=defaults)
    return obj


def etat_brokers() -> List[dict]:
    from .models import EtatBroker

    maintenant = timezone.now()
    liste = []
    for b in EtatBroker.objects.all():
        age = (int((maintenant - b.derniere_activite).total_seconds())
               if b.derniere_activite else None)
        liste.append({"nom": b.nom, "libelle": b.libelle, "hote": b.hote, "port": b.port,
                      "tls": b.tls, "connecte": b.connecte and (age is None or age < 120),
                      "nb_messages": b.nb_messages, "latence_ms": b.latence_ms,
                      "derniere_activite_il_y_a_s": age, "erreur": b.erreur})
    return liste


def commandes_en_attente():
    """Commandes LED creees sur PythonAnywhere, pas encore publiees par le pont."""
    from .models import CommandeLed

    limite = timezone.now() - timedelta(minutes=10)   # au-dela, la commande est perimee
    return (CommandeLed.objects.filter(envoyee=False, relayee_le__isnull=True,
                                       cree_le__gte=limite).order_by("cree_le"))


def marquer_relayee(commande_id: int, brokers: str = "") -> bool:
    from .models import CommandeLed

    n = (CommandeLed.objects.filter(pk=commande_id, relayee_le__isnull=True)
         .update(relayee_le=timezone.now(), brokers=brokers[:200], erreur=""))
    return bool(n)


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


# ---------------------------------------------------------------------------
# 9) IA EMBARQUEE / MAINTENANCE PREDICTIVE
#    Regression lineaire (moindres carres) sur les dernieres mesures :
#    pente en °C/min, qualite R², prevision du depassement de la plage,
#    alerte AVANT l'incident, detection d'anomalie du capteur (saut brutal).
# ---------------------------------------------------------------------------
PENTE_MIN = 0.05        # °C/min : en dessous, la temperature est consideree stable
R2_MIN = 0.6            # qualite minimale de la droite pour faire confiance a la prevision
POINTS_MIN = 8          # nombre minimal de mesures pour une prevision


def analyser_tendance(n: int = 20, conf: Optional[Configuration] = None) -> dict:
    """Tendance des `n` dernieres mesures et prevision de sortie de la plage."""
    from statistics import pstdev

    conf = conf or Configuration.get()
    recents = list(Dht11.objects.filter(temp__isnull=False, dt__isnull=False)
                   .order_by("-pk").values_list("dt", "temp")[:n])
    # On ne garde que la serie CONTINUE la plus recente : on s'arrete au premier
    # "trou" (capteur coupe, ancienne session), sinon la droite melange deux periodes.
    points = recents[:1]
    if len(recents) >= 2:
        pas = max((recents[0][0] - recents[1][0]).total_seconds(), 1)
        for (d_recent, _), point in zip(recents, recents[1:]):
            if (d_recent - point[0]).total_seconds() > max(15, 4 * pas):
                break
            points.append(point)
    points = points[::-1]
    res = {"n": len(points), "pente_c_par_min": None, "r2": None, "tendance": "inconnue",
           "prevision_min": None, "seuil_vise": None, "temp_dans_30_min": None,
           "fiable": False, "anomalie": False, "anomalie_texte": ""}
    if len(points) < 5:
        return res
    t0 = points[0][0]
    xs = [(d - t0).total_seconds() / 60 for d, _ in points]
    ys = [v for _, v in points]
    if xs[-1] - xs[0] < 0.1:
        return res
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    pente = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    origine = my - pente * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (pente * x + origine)) ** 2 for x, y in zip(xs, ys))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 1.0
    actuel = ys[-1]
    res.update(pente_c_par_min=round(pente, 3), r2=round(r2, 2),
               temp_dans_30_min=round(pente * (xs[-1] + 30) + origine, 1),
               tendance="stable" if abs(pente) < PENTE_MIN else
               ("hausse" if pente > 0 else "baisse"),
               fiable=len(points) >= POINTS_MIN and r2 >= R2_MIN)
    if conf.plage_ok(actuel):
        if pente >= PENTE_MIN:
            res.update(prevision_min=round((conf.temp_max - actuel) / pente, 1), seuil_vise="max")
        elif pente <= -PENTE_MIN:
            res.update(prevision_min=round((actuel - conf.temp_min) / -pente, 1), seuil_vise="min")
    # Anomalie : saut entre les 2 dernieres mesures tres superieur aux variations habituelles
    ecarts = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)]
    if len(ecarts) >= 4:
        sigma = pstdev(ecarts[:-1])
        if abs(ecarts[-1]) > max(3 * sigma, 3.0):
            res.update(anomalie=True,
                       anomalie_texte=f"saut de {ecarts[-1]:+.1f} °C en une mesure "
                                      f"(variation habituelle ±{sigma:.2f} °C) : capteur "
                                      f"deplace, porte ouverte ou mesure erronee ?")
    return res


def verifier_prevision(mesure: Dht11, conf: Optional[Configuration] = None) -> dict:
    """Alerte predictive : prevenir l'operateur 1 AVANT que l'incident n'arrive.

    Une seule alerte par episode : elle se rearme quand le risque disparait.
    """
    conf = conf or Configuration.get()
    if not conf.alerte_predictive_min:
        return {}
    p = analyser_tendance(conf=conf)
    if p["anomalie"]:
        log.warning("Anomalie capteur : %s", p["anomalie_texte"])
    risque = (not mesure.incident and p["fiable"] and p["prevision_min"] is not None
              and p["prevision_min"] <= conf.alerte_predictive_min)
    if not risque:
        if conf.prevision_signalee_le is not None:
            Configuration.objects.filter(pk=1).update(prevision_signalee_le=None)
        return p
    pris = (Configuration.objects.filter(pk=1, prevision_signalee_le__isnull=True)
            .update(prevision_signalee_le=timezone.now()))
    if pris:
        limite = conf.temp_max if p["seuil_vise"] == "max" else conf.temp_min
        sens = "hausse" if p["seuil_vise"] == "max" else "baisse"
        delai = (f"{p['prevision_min']:.0f} min" if p["prevision_min"] >= 1
                 else f"{max(1, round(p['prevision_min'] * 60))} s")
        envoyer(f"🔮 Alerte prédictive Cold Chain : température en {sens} "
                f"({p['pente_c_par_min']:+.2f} °C/min, fiabilité R² = {p['r2']:.2f}).\n"
                f"Au rythme actuel, {limite:g} °C sera atteint dans ≈ {delai} "
                f"(actuellement {mesure.temp:.1f} °C).\n"
                f"Vérifiez le réfrigérateur AVANT l'incident.",
                destinataires_niveau(1), "prevision", sujet="Cold Chain – alerte prédictive")
        log.warning("Alerte predictive : depassement prevu dans %s min", p["prevision_min"])
    return p


def mkt(temperatures) -> Optional[float]:
    """Mean Kinetic Temperature (temperature cinetique moyenne), norme pharmaceutique.

    MKT = (ΔH/R) / -ln( moyenne( exp(-ΔH / (R·T)) ) )   avec ΔH/R = 10 000 K
    (ΔH = 83,144 kJ/mol, valeur de reference de l'USP <1079>). Les pics de chaleur
    pesent plus qu'une simple moyenne : c'est l'indicateur utilise pour juger
    si un vaccin ou un medicament a ete degrade.
    """
    import math

    temps = [t for t in temperatures if t is not None]
    if not temps:
        return None
    dh_r = 10000.0
    moyenne = sum(math.exp(-dh_r / (t + 273.15)) for t in temps) / len(temps)
    return round(dh_r / -math.log(moyenne) - 273.15, 2)


# ---------------------------------------------------------------------------
# 10) JUMEAU NUMERIQUE (digital twin / "device shadow") de la carte
# ---------------------------------------------------------------------------
def maj_jumeau(carte: str, **champs):
    from .models import EtatCarte

    obj, _ = EtatCarte.objects.update_or_create(carte=carte, defaults=champs)
    return obj


def jumeau(carte: Optional[str] = None) -> dict:
    """Etat desire (serveur) / rapporte (carte) et ecart entre les deux."""
    from .models import EtatCarte

    carte = carte or settings.MQTT_CARTE
    ec = EtatCarte.objects.filter(carte=carte).first()
    led = etat_led(carte)
    derniere = Dht11.objects.order_by("-pk").first()
    desire = {"led": led["etat"]}
    rapporte = {
        "led": (ec.led_rapportee or None) if ec else None,
        "statut": ec.statut if ec else "inconnu",
        "temperature": derniere.temp if derniere else None,
        "humidite": derniere.hum if derniere else None,
        "dernier_broker": (ec.dernier_broker or None) if ec else None,
    }
    delta = {k: {"desire": v, "rapporte": rapporte.get(k)}
             for k, v in desire.items() if v is not None and v != rapporte.get(k)}
    return {"carte": carte, "desire": desire, "rapporte": rapporte, "delta": delta,
            "synchronise": not delta and rapporte["led"] is not None,
            "led_rapportee_le": ec.led_rapportee_le if ec else None,
            "statut_le": ec.statut_le if ec else None}
