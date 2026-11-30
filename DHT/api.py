"""
API REST du projet Cold Chain.

Routes du TP (inchangees pour l'ESP8266) :
    GET  /api/get        -> Dlist     : toutes les mesures {"data": [...]}
    POST /api/post       -> Dhtviews  : ajoute une mesure (reponse 201)
    POST /api/add/       -> Dhtviews  : meme vue, adresse du TP du professeur

Ajouts :
    GET  /api/etat/                         etat complet pour le tableau de bord
    GET  /api/stats/?heures=24              statistiques
    GET  /api/incidents/?statut=ouverts     journal des incidents
    GET  /api/incidents/<id>/               detail (commentaires, notifications)
    POST /api/incidents/<id>/accuser/       accuse de reception (connecte)
    POST /api/incidents/<id>/commentaires/  commentaire {"texte": "..."} (connecte)
"""
from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import services
from .models import Configuration, Dht11, Incident
from .serializers import (CommentaireSerializer, DHT11serialize, IncidentDetailSerializer,
                          IncidentSerializer)


@api_view(['GET'])
def Dlist(request):
    all_data = Dht11.objects.all()
    data = DHT11serialize(all_data, many=True).data
    return Response({'data': data})


class Dhtviews(generics.CreateAPIView):
    name = "Ajouter Mesure"   # titre affiche par Django REST framework dans le navigateur
    queryset = Dht11.objects.all()
    serializer_class = DHT11serialize

    # Appelee par Django REST juste apres la validation du JSON recu en POST.
    def perform_create(self, serializer):
        # 1) Enregistrer la mesure dans la base (comme avant)
        mesure = serializer.save()
        # 2) Appliquer l'algorithme du professeur (incident, compteur, op1/op2/op3),
        #    tenir le journal d'incidents et prevenir les operateurs.
        #    Les erreurs d'envoi sont gerees dans services : l'ESP recoit toujours 201,
        #    et la reponse contient incident / compteur (l'ESP allume sa LED si incident).
        services.traiter_nouvelle_mesure(mesure, base_url=self.request.build_absolute_uri("/"))


# ---------------------------------------------------------------------------
# Etat pour le tableau de bord (une seule requete toutes les 5 s)
# ---------------------------------------------------------------------------
def _incident_resume(inc):
    if inc is None:
        return None
    return {
        "id": inc.pk,
        "debut": inc.debut,
        "fin": inc.fin,
        "duree": inc.duree_lisible,
        "duree_s": int(inc.duree.total_seconds()),
        "niveau": inc.niveau,
        "libelle_niveau": inc.libelle_niveau,
        "nb_mesures": inc.nb_mesures,
        "temp_min_obs": inc.temp_min_obs,
        "temp_max_obs": inc.temp_max_obs,
        "accuse": inc.est_accuse,
        "accuse_par": (inc.accuse_par.get_full_name() or inc.accuse_par.get_username())
        if inc.accuse_par else None,
        "accuse_le": inc.accuse_le,
        "nb_commentaires": inc.commentaires.count(),
    }


@api_view(['GET'])
def etat(request):
    try:
        n = min(max(int(request.GET.get("n", 60)), 1), 500)
    except ValueError:
        n = 60
    # Verification "capteur hors ligne" a chaque rafraichissement du tableau de bord
    try:
        services.verifier_hors_ligne()
    except Exception:  # pragma: no cover - ne jamais casser le tableau de bord
        services.log.exception("Erreur verification hors ligne")

    conf = Configuration.get()
    dernieres = list(Dht11.objects.order_by("-pk")[:n])
    age = services.age_derniere_mesure()
    ouvert = Incident.objects.filter(fin__isnull=True).select_related("accuse_par").first()
    dernier_clos = Incident.objects.filter(fin__isnull=False).order_by("-fin").first()
    user = request.user
    return Response({
        "maintenant": timezone.now(),
        "config": {
            "temp_min": conf.temp_min, "temp_max": conf.temp_max,
            "seuil_op1": conf.seuil_op1, "seuil_op2": conf.seuil_op2,
            "seuil_op3": conf.seuil_op3, "hors_ligne_apres_s": conf.hors_ligne_apres_s,
        },
        "capteur": {
            "en_ligne": age is not None and age <= conf.hors_ligne_apres_s,
            "derniere_mesure_il_y_a_s": age,
        },
        "derniere": DHT11serialize(dernieres[0]).data if dernieres else None,
        "mesures": DHT11serialize(list(reversed(dernieres)), many=True).data,
        "incident": _incident_resume(ouvert),
        "dernier_incident_clos": _incident_resume(dernier_clos),
        "stats_24h": services.statistiques(24),
        "led": services.etat_led(),
        "brokers": services.etat_brokers(),
        "mqtt": {"broker": f"{settings.MQTT_HOST}:{settings.MQTT_PORT}",
                 "topic_led": settings.MQTT_TOPIC_LED_FMT.format(carte=settings.MQTT_CARTE),
                 "connexion_requise": settings.LED_CONNEXION_REQUISE,
                 "actif": settings.MQTT_ACTIF},
        "utilisateur": {
            "connecte": user.is_authenticated,
            "nom": (user.get_full_name() or user.get_username()) if user.is_authenticated
            else None,
            "peut_agir": services.peut_agir(user),
        },
    })


@api_view(['GET'])
def stats(request):
    try:
        heures = min(max(int(request.GET.get("heures", 24)), 1), 24 * 365)
    except ValueError:
        heures = 24
    return Response(services.statistiques(heures))


# ---------------------------------------------------------------------------
# Journal des incidents
# ---------------------------------------------------------------------------
@api_view(['GET'])
def incidents(request):
    qs = Incident.objects.select_related("accuse_par")
    statut = request.GET.get("statut")
    qs = qs.filter(archive=(statut == "archives"))
    if statut == "ouverts":
        qs = qs.filter(fin__isnull=True)
    elif statut == "clos":
        qs = qs.filter(fin__isnull=False)
    return Response({"incidents": IncidentSerializer(qs[:200], many=True).data})


@api_view(['GET'])
def incident_detail(request, pk):
    inc = get_object_or_404(Incident, pk=pk)
    return Response(IncidentDetailSerializer(inc).data)


def _refus_si_non_autorise(request):
    if not request.user.is_authenticated:
        return Response({"erreur": "Connexion requise (/connexion/)."},
                        status=status.HTTP_401_UNAUTHORIZED)
    if not services.peut_agir(request.user):
        return Response({"erreur": "Reserve aux operateurs et a l'administrateur."},
                        status=status.HTTP_403_FORBIDDEN)
    return None


@api_view(['POST'])
def incident_accuser(request, pk):
    refus = _refus_si_non_autorise(request)
    if refus:
        return refus
    inc = get_object_or_404(Incident, pk=pk)
    try:
        inc = services.accuser_reception(inc, request.user)
    except services.DejaAccuse as e:
        return Response({"erreur": "Accuse de reception deja fait (une seule fois par incident).",
                         "incident": IncidentSerializer(e.incident).data},
                        status=status.HTTP_409_CONFLICT)
    return Response(IncidentSerializer(inc).data)


@api_view(['POST'])
def incident_commenter(request, pk):
    refus = _refus_si_non_autorise(request)
    if refus:
        return refus
    inc = get_object_or_404(Incident, pk=pk)
    try:
        com = services.ajouter_commentaire(inc, request.user, request.data.get("texte", ""))
    except ValueError as e:
        return Response({"erreur": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(CommentaireSerializer(com).data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# LED de la carte par MQTT (TP "Communication MQTT avec Django et ESP8266")
#   POST /api/led/            {"etat": "ON"}  (bouton du tableau de bord)
#   GET  /api/led/?cmd=ON     comme le projet du TP
#   GET  /api/led/on/  et  /api/led/off/
#   GET  /api/led/etat/       derniere commande et confirmation de la carte
# ---------------------------------------------------------------------------
def _commande_led(request, commande, source):
    if settings.LED_CONNEXION_REQUISE and not services.peut_agir(request.user):
        return Response({"status": "error", "erreur": "Connexion requise pour commander la LED."},
                        status=status.HTTP_403_FORBIDDEN)
    try:
        cmd = services.publier_led(commande, source=source, user=request.user)
    except ValueError as e:
        return Response({"status": "error", "erreur": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    if not cmd.envoyee and not settings.MQTT_ACTIF:
        # PythonAnywhere : la commande sera publiee par le pont MQTT du PC
        return Response({"status": "en_attente", "cmd": cmd.commande, "carte": cmd.carte,
                         "message": "Commande transmise au pont MQTT du PC."},
                        status=status.HTTP_202_ACCEPTED)
    if not cmd.envoyee:
        return Response({"status": "error", "cmd": cmd.commande,
                         "erreur": f"{cmd.erreur}. Mosquitto est-il demarre ?"},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({"status": "ok", "cmd": cmd.commande, "carte": cmd.carte,
                     "topic": settings.MQTT_TOPIC_LED_FMT.format(carte=cmd.carte),
                     "brokers": cmd.brokers})


@api_view(['GET', 'POST'])
def led(request):
    if request.method == "POST":
        commande = request.data.get("etat") or request.data.get("cmd") or request.data.get("state")
        return _commande_led(request, commande, "dashboard")
    return _commande_led(request, request.GET.get("cmd"), "api")


@api_view(['GET'])
def led_on(request):
    return _commande_led(request, "ON", "api")


@api_view(['GET'])
def led_off(request):
    return _commande_led(request, "OFF", "api")


@api_view(['GET'])
def led_etat(request):
    return Response(services.etat_led())


# ---------------------------------------------------------------------------
# Archivage des incidents (etape 4)
# ---------------------------------------------------------------------------
@api_view(['POST'])
def incident_archiver(request, pk):
    refus = _refus_si_non_autorise(request)
    if refus:
        return refus
    inc = get_object_or_404(Incident, pk=pk)
    try:
        services.archiver(inc, request.user)
    except ValueError as e:
        return Response({"erreur": str(e)}, status=status.HTTP_409_CONFLICT)
    return Response(IncidentSerializer(inc).data)


# ---------------------------------------------------------------------------
# Supervision des brokers MQTT et pont PC -> PythonAnywhere
#   GET  /api/brokers/                          etat de chaque broker
#   GET  /api/pont/commandes/                   (pont) commandes LED en attente
#   POST /api/pont/commandes/<id>/relayee/      (pont) commande publiee sur les brokers
#   POST /api/pont/brokers/                     (pont) etat des brokers vu du PC
# Les routes du pont exigent l'en-tete  X-Pont-Token: <PONT_TOKEN du .env>
# ---------------------------------------------------------------------------
@api_view(['GET'])
def brokers(request):
    return Response({"mqtt_actif": settings.MQTT_ACTIF, "brokers": services.etat_brokers()})


def _pont_autorise(request):
    import hmac

    jeton = request.headers.get("X-Pont-Token", "")
    return bool(settings.PONT_TOKEN) and hmac.compare_digest(jeton, settings.PONT_TOKEN)


def _refus_pont():
    return Response({"erreur": "Jeton du pont invalide (PONT_TOKEN)."},
                    status=status.HTTP_403_FORBIDDEN)


@api_view(['GET'])
def pont_commandes(request):
    if not _pont_autorise(request):
        return _refus_pont()
    return Response({"commandes": [
        {"id": c.pk, "carte": c.carte, "commande": c.commande, "cree_le": c.cree_le}
        for c in services.commandes_en_attente()]})


@api_view(['POST'])
def pont_commande_relayee(request, pk):
    if not _pont_autorise(request):
        return _refus_pont()
    ok = services.marquer_relayee(pk, str(request.data.get("brokers", "")))
    return Response({"ok": ok}, status=status.HTTP_200_OK if ok else status.HTTP_409_CONFLICT)


@api_view(['POST'])
def pont_brokers(request):
    if not _pont_autorise(request):
        return _refus_pont()
    from django.utils.dateparse import parse_datetime

    n = 0
    for b in request.data.get("brokers", []):
        try:
            champs = {"connecte": bool(b.get("connecte")),
                      "nb_messages": int(b.get("nb_messages") or 0),
                      "latence_ms": float(b["latence_ms"]) if b.get("latence_ms") is not None
                      else None}
            champs["erreur"] = (b.get("erreur") or "")[:300]
            for cle in ("derniere_activite", "derniere_connexion"):
                champs[cle] = parse_datetime(b[cle]) if b.get(cle) else None
            services.maj_etat_broker({"nom": b["nom"], "libelle": b.get("libelle", b["nom"]),
                                      "hote": b["hote"], "port": int(b["port"]),
                                      "tls": bool(b.get("tls"))}, **champs)
            n += 1
        except (KeyError, TypeError, ValueError):
            continue
    return Response({"ok": True, "brokers_mis_a_jour": n})
