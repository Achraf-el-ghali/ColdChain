"""
API utilisee par le front Angular (dossier frontend/, servi sur /app/).

    GET  /api/auth/moi/                         utilisateur connecte (+ cookie CSRF)
    POST /api/auth/connexion/                   {"username", "password"}
    POST /api/auth/deconnexion/
    GET  /api/journal/?statut=&archives=1       journal + resume 7 jours
    POST /api/journal/archiver-termines/        archive tous les incidents termines
    GET  /api/incidents/<id>/page/              tout ce qu'affiche la page d'un incident
    POST /api/incidents/<id>/desarchiver/       sortir un incident des archives

Les routes existantes (api/etat, api/incidents/<id>/accuser, ...) restent inchangees.
"""
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.static import serve
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import services
from .models import Configuration, Dht11, Incident
from .serializers import DHT11serialize, IncidentSerializer, NotificationSerializer
from .views import _chronologie


def _nom(user):
    return (user.get_full_name() or user.get_username()) if user else None


def _utilisateur(user):
    if not user.is_authenticated:
        return {"connecte": False, "nom": None, "admin": False, "peut_agir": False,
                "niveau_operateur": None}
    op = getattr(user, "operateur", None)
    return {"connecte": True, "nom": _nom(user), "admin": user.is_superuser or user.is_staff,
            "peut_agir": services.peut_agir(user),
            "niveau_operateur": op.niveau if op else None}


# ---------------------------------------------------------------------------
# Authentification (session Django, comme les pages HTML)
# ---------------------------------------------------------------------------
@api_view(["GET"])
@ensure_csrf_cookie
def moi(request):
    return Response(_utilisateur(request.user))


@api_view(["POST"])
def connexion(request):
    user = authenticate(request, username=request.data.get("username", ""),
                        password=request.data.get("password", ""))
    if user is None or not user.is_active:
        return Response({"erreur": "Nom d'utilisateur ou mot de passe incorrect."},
                        status=status.HTTP_400_BAD_REQUEST)
    login(request, user)
    return Response(_utilisateur(user))


@api_view(["POST"])
def deconnexion(request):
    logout(request)
    return Response(_utilisateur(request.user))


# ---------------------------------------------------------------------------
# Journal des incidents
# ---------------------------------------------------------------------------
@api_view(["GET"])
def journal(request):
    archives = request.GET.get("archives") in ("1", "true")
    qs = (Incident.objects.select_related("accuse_par")
          .prefetch_related("commentaires").filter(archive=archives))
    filtre = request.GET.get("statut", "")
    if filtre == "ouverts":
        qs = qs.filter(fin__isnull=True)
    elif filtre == "clos":
        qs = qs.filter(fin__isnull=False)
    elif filtre == "non_accuses":
        qs = qs.filter(accuse_le__isnull=True)
    lignes = []
    for inc in qs[:300]:
        d = IncidentSerializer(inc).data
        d["nb_commentaires"] = len(inc.commentaires.all())
        lignes.append(d)
    conf = Configuration.get()
    return Response({
        "incidents": lignes,
        "nb_archives": Incident.objects.filter(archive=True).count(),
        "nb_a_archiver": Incident.objects.filter(archive=False, fin__isnull=False).count(),
        "stats_7j": services.statistiques(24 * 7),
        "config": {"temp_min": conf.temp_min, "temp_max": conf.temp_max},
        "utilisateur": _utilisateur(request.user),
    })


@api_view(["POST"])
def archiver_termines(request):
    if not services.peut_agir(request.user):
        return Response({"erreur": "Reserve aux operateurs et a l'administrateur."},
                        status=status.HTTP_403_FORBIDDEN)
    n = 0
    for inc in Incident.objects.filter(archive=False, fin__isnull=False):
        services.archiver(inc, request.user)
        n += 1
    return Response({"archives": n})


@api_view(["POST"])
def desarchiver(request, pk):
    if not services.peut_agir(request.user):
        return Response({"erreur": "Reserve aux operateurs et a l'administrateur."},
                        status=status.HTTP_403_FORBIDDEN)
    inc = get_object_or_404(Incident, pk=pk)
    services.desarchiver(inc)
    return Response(IncidentSerializer(inc).data)


# ---------------------------------------------------------------------------
# Page d'un incident
# ---------------------------------------------------------------------------
@api_view(["GET"])
def incident_page(request, pk):
    inc = get_object_or_404(Incident.objects.select_related("accuse_par", "archive_par"), pk=pk)
    user = request.user
    peut = services.peut_agir(user)
    peut_inc = services.peut_agir_sur(user, inc)
    mesures = Dht11.objects.filter(dt__gte=inc.debut)
    if inc.fin:
        mesures = mesures.filter(dt__lte=inc.fin)
    commentaires = list(inc.commentaires.select_related("auteur"))
    notifications = list(inc.notifications.all()[:50])
    conf = Configuration.get()

    def com(c):
        op = getattr(c.auteur, "operateur", None) if c.auteur else None
        return {"id": c.pk, "texte": c.texte, "cree_le": c.cree_le, "modifie_le": c.modifie_le,
                "auteur": _nom(c.auteur) or "compte supprime",
                "niveau": op.niveau if op else None,
                "admin": bool(c.auteur and c.auteur.is_superuser),
                "modifiable": user.is_authenticated and (c.auteur_id == user.pk
                                                          or user.is_superuser)}

    data = IncidentSerializer(inc).data
    data.update({
        "archive": inc.archive, "archive_le": inc.archive_le, "archive_par": _nom(inc.archive_par),
        "delai_prise_en_charge": str(inc.delai_prise_en_charge or ""),
        "commentaires": [com(c) for c in commentaires],
        "notifications": [dict(NotificationSerializer(n).data, type_libelle=n.get_type_display(),
                               canal_libelle=n.get_canal_display()) for n in notifications],
        "mesures": DHT11serialize(mesures.order_by("pk")[:300], many=True).data,
        "chronologie": _chronologie(inc, commentaires, notifications),
        "operateurs": services.operateurs_par_niveau(inc),
        "config": {"temp_min": conf.temp_min, "temp_max": conf.temp_max,
                   "seuils": [conf.seuil_op1, conf.seuil_op2, conf.seuil_op3]},
        "utilisateur": _utilisateur(user),
        "peut_agir_incident": peut_inc,
        "raison_refus": services.raison_refus(user, inc) if peut and not peut_inc else "",
    })
    return Response(data)


# ---------------------------------------------------------------------------
# Fichiers du build Angular (frontend/dist/coldchain/browser)
# ---------------------------------------------------------------------------
DOSSIER_ANGULAR = Path(settings.BASE_DIR) / "frontend" / "dist" / "coldchain" / "browser"


@ensure_csrf_cookie
def application_angular(request, chemin=""):
    """Sert le front Angular : les fichiers du build, sinon index.html (routes Angular)."""
    if chemin and (DOSSIER_ANGULAR / chemin).is_file():
        return serve(request, chemin, document_root=DOSSIER_ANGULAR)
    index = DOSSIER_ANGULAR / "index.html"
    if not index.is_file():
        return HttpResponse("Front Angular non construit : cd frontend && npm install && "
                            "npm run build", status=503, content_type="text/plain; charset=utf-8")
    return HttpResponse(index.read_text(encoding="utf-8"), content_type="text/html; charset=utf-8")
