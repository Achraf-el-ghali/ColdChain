"""
Pages HTML du projet Cold Chain.

/                       tableau de bord (JavaScript : interroge /api/etat/ toutes les 5 s)
/journal/               journal des incidents
/journal/<id>/          detail : accuse de reception (une fois) + commentaires des operateurs
/connexion/             connexion des operateurs / de l'administrateur
/export/mesures.csv     export des mesures (Excel)
/export/incidents.csv   export du journal (Excel)
/telegram/webhook/      bouton "J'ai vu" des alertes Telegram
"""
import csv
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_POST

from . import services
from .models import Configuration, Dht11, Incident, Operateur

log = logging.getLogger("DHT")


@ensure_csrf_cookie   # le bouton "Accuser reception" du tableau de bord envoie un POST
def dashboard(request):
    return render(request, "dashboard.html", {
        "conf": Configuration.get(),
        "peut_agir": services.peut_agir(request.user),
    })


# ---------------------------------------------------------------------------
# Journal des incidents
# ---------------------------------------------------------------------------
def journal(request, archives=False):
    qs = (Incident.objects.select_related("accuse_par", "archive_par")
          .prefetch_related("commentaires").filter(archive=archives))
    filtre = request.GET.get("statut", "")
    if filtre == "ouverts":
        qs = qs.filter(fin__isnull=True)
    elif filtre == "clos":
        qs = qs.filter(fin__isnull=False)
    elif filtre == "non_accuses":
        qs = qs.filter(accuse_le__isnull=True)
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "journal.html", {
        "page": page,
        "filtre": filtre,
        "archives": archives,
        "nb_archives": Incident.objects.filter(archive=True).count(),
        "nb_a_archiver": Incident.objects.filter(archive=False, fin__isnull=False).count(),
        "conf": Configuration.get(),
        "peut_agir": services.peut_agir(request.user),
        "stats": services.statistiques(24 * 7),
    })


def archives(request):
    """Historique : incidents termines et archives (etape 4)."""
    return journal(request, archives=True)


@login_required
@require_POST
def archiver_termines(request):
    """Archive d'un coup tous les incidents termines (bouton du journal)."""
    if not services.peut_agir(request.user):
        return HttpResponseForbidden("Reserve aux operateurs et a l'administrateur.")
    n = 0
    for inc in Incident.objects.filter(archive=False, fin__isnull=False):
        services.archiver(inc, request.user)
        n += 1
    messages.success(request, f"{n} incident(s) termine(s) archive(s).")
    return redirect("journal")


def _chronologie(inc, commentaires, notifications):
    """Tous les evenements de l'incident, dans l'ordre : debut, alertes, prise en
    charge, commentaires, fin. Sert a la frise de la page de detail."""
    def nom(u):
        return (u.get_full_name() or u.get_username()) if u else "?"

    evts = [(inc.debut, "alert", "rouge", "Début de l'incident",
             f"Première mesure hors plage ({inc.temp_max_obs} °C max observée)")]
    vus = set()
    for n in notifications:
        if n.type == "alerte" and n.niveau not in vus:
            vus.add(n.niveau)
            evts.append((n.cree_le, "bell", "orange", f"Escalade niveau {n.niveau}",
                         f"Opérateur {n.niveau} prévenu ({n.get_canal_display()})"))
    if inc.accuse_le:
        evts.append((inc.accuse_le, "hand", "vert", "Accusé de réception",
                     f"Pris en charge par {nom(inc.accuse_par)}"))
    for c in commentaires:
        evts.append((c.cree_le, "message", "bleu", f"Commentaire de {nom(c.auteur)}", c.texte))
    if inc.fin:
        evts.append((inc.fin, "check", "vert", "Retour à la normale",
                     f"Durée totale : {inc.duree_lisible}"))
    if inc.archive_le:
        evts.append((inc.archive_le, "archive", "bleu", "Incident archivé",
                     f"Rangé dans l'historique par {nom(inc.archive_par)}"))
    evts.sort(key=lambda e: e[0])
    return [{"quand": q, "icone": i, "couleur": c, "titre": t, "texte": x}
            for q, i, c, t, x in evts]


def journal_detail(request, pk):
    inc = get_object_or_404(Incident.objects.select_related("accuse_par"), pk=pk)
    peut = services.peut_agir(request.user)

    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(f"{settings.LOGIN_URL}?next={request.path}")
        if not peut:
            return HttpResponseForbidden("Reserve aux operateurs et a l'administrateur.")
        action = request.POST.get("action")
        if action in ("accuser", "commenter") and not services.peut_agir_sur(request.user, inc):
            messages.warning(request, services.raison_refus(request.user, inc))
            return redirect("journal_detail", pk=inc.pk)
        if action in ("modifier_commentaire", "supprimer_commentaire"):
            from .models import Commentaire

            com = get_object_or_404(Commentaire, pk=request.POST.get("commentaire_id"),
                                    incident=inc)
            try:
                if action == "supprimer_commentaire":
                    services.supprimer_commentaire(com, request.user)
                    messages.success(request, "Commentaire supprime.")
                else:
                    services.modifier_commentaire(com, request.user, request.POST.get("texte"))
                    messages.success(request, "Commentaire modifie.")
            except (PermissionError, ValueError) as e:
                messages.error(request, str(e))
            return redirect("journal_detail", pk=inc.pk)
        if action == "accuser":
            try:
                services.accuser_reception(inc, request.user)
                messages.success(request, "Accuse de reception enregistre.")
            except services.DejaAccuse:
                messages.warning(request, "Cet incident a deja ete pris en charge "
                                          "(un seul accuse de reception par incident).")
        elif action in ("archiver", "desarchiver"):
            try:
                if action == "archiver":
                    services.archiver(inc, request.user)
                    messages.success(request, "Incident archive : il est maintenant dans "
                                              "l'historique.")
                else:
                    services.desarchiver(inc)
                    messages.success(request, "Incident sorti des archives.")
            except ValueError as e:
                messages.warning(request, str(e))
        elif action == "commenter":
            try:
                services.ajouter_commentaire(inc, request.user, request.POST.get("texte"))
                messages.success(request, "Commentaire ajoute au journal.")
            except ValueError as e:
                messages.error(request, str(e))
        return redirect("journal_detail", pk=inc.pk)   # evite le double envoi (F5)

    mesures = Dht11.objects.filter(dt__gte=inc.debut)
    if inc.fin:
        mesures = mesures.filter(dt__lte=inc.fin)
    commentaires = list(inc.commentaires.select_related("auteur"))
    notifications = list(inc.notifications.all()[:50])
    return render(request, "journal_detail.html", {
        "inc": inc,
        "mesures": mesures.order_by("pk")[:300],
        "commentaires": commentaires,
        "notifications": notifications,
        "chronologie": _chronologie(inc, commentaires, notifications),
        "operateurs": services.operateurs_par_niveau(inc),
        "peut_agir_incident": services.peut_agir_sur(request.user, inc),
        "raison_refus": services.raison_refus(request.user, inc)
        if peut and not services.peut_agir_sur(request.user, inc) else "",
        "peut_agir": peut,
        "conf": Configuration.get(),
    })


# ---------------------------------------------------------------------------
# Exports CSV (ouvrables dans Excel : separateur ";" et accents UTF-8)
# ---------------------------------------------------------------------------
def _csv(nom_fichier):
    reponse = HttpResponse(content_type="text/csv; charset=utf-8")
    reponse["Content-Disposition"] = f'attachment; filename="{nom_fichier}"'
    reponse.write("﻿")   # BOM : Excel reconnait l'UTF-8
    return reponse, csv.writer(reponse, delimiter=";")


def _date(dt):
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M:%S") if dt else ""


@login_required
def export_mesures(request):
    reponse, w = _csv(f"mesures_{timezone.localdate():%Y%m%d}.csv")
    w.writerow(["id", "date", "temperature (°C)", "humidite (%)", "incident", "compteur",
                "op1", "op2", "op3"])
    for m in Dht11.objects.order_by("pk").iterator():
        w.writerow([m.pk, _date(m.dt), m.temp, m.hum, int(m.incident), m.compteur,
                    int(m.op1), int(m.op2), int(m.op3)])
    return reponse


@login_required
def export_incidents(request):
    reponse, w = _csv(f"journal_incidents_{timezone.localdate():%Y%m%d}.csv")
    w.writerow(["incident", "debut", "fin", "duree", "niveau atteint", "mesures hors plage",
                "temp. mini", "temp. maxi", "accuse par", "accuse le", "commentaires"])
    for inc in Incident.objects.order_by("debut").select_related("accuse_par") \
            .prefetch_related("commentaires__auteur"):
        commentaires = " | ".join(
            f"{c.auteur.get_full_name() or c.auteur if c.auteur else '?'} : {c.texte}"
            for c in inc.commentaires.all())
        w.writerow([inc.pk, _date(inc.debut), _date(inc.fin) or "en cours", inc.duree_lisible,
                    inc.libelle_niveau, inc.nb_mesures, inc.temp_min_obs, inc.temp_max_obs,
                    (inc.accuse_par.get_full_name() or inc.accuse_par.get_username())
                    if inc.accuse_par else "", _date(inc.accuse_le), commentaires])
    return reponse


# ---------------------------------------------------------------------------
# Telegram : bouton "J'ai vu" et commande /start (affiche le chat_id)
# ---------------------------------------------------------------------------
def _repondre_telegram(methode, **params):
    try:
        import telebot
        bot = telebot.TeleBot(settings.TELEGRAM_TOKEN)
        getattr(bot, methode)(**params)
    except Exception as e:
        log.warning("Reponse Telegram impossible : %s", e)


@csrf_exempt
@require_POST
def telegram_webhook(request):
    secret = settings.TELEGRAM_WEBHOOK_SECRET
    if not secret or request.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
        return HttpResponseForbidden("secret invalide")
    try:
        update = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"ok": False}, status=400)

    # 1) Clic sur "J'ai vu" -> accuse de reception
    cb = update.get("callback_query")
    if cb:
        chat_id = str(cb.get("from", {}).get("id", ""))
        texte = services.accuse_depuis_telegram(chat_id, cb.get("data", ""))
        _repondre_telegram("answer_callback_query", callback_query_id=cb.get("id"),
                           text=texte, show_alert=True)
        return JsonResponse({"ok": True})

    # 2) Message /start ou /id -> on donne son chat_id a l'operateur
    msg = update.get("message") or {}
    texte = (msg.get("text") or "").strip().lower()
    chat_id = str(msg.get("chat", {}).get("id", ""))
    if chat_id and texte in ("/start", "/id"):
        op = Operateur.objects.filter(telegram_chat_id=chat_id, actif=True).first()
        reponse = (f"Bonjour {op.nom_complet} : vous recevez les alertes de niveau "
                   f"{op.niveau}." if op else
                   f"Votre chat_id est {chat_id}. Donnez-le à l'administrateur pour "
                   f"recevoir les alertes Cold Chain.")
        _repondre_telegram("send_message", chat_id=chat_id, text=reponse)
    return JsonResponse({"ok": True})



# ---------------------------------------------------------------------------
# PWA : tableau de bord installable sur le telephone (manifeste + service worker)
# ---------------------------------------------------------------------------
ICONE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#3b6fd8"/><stop offset="1" stop-color="#6c8ff0"/></linearGradient></defs>'
    '<rect width="512" height="512" rx="112" fill="url(#g)"/>'
    '<g stroke="#fff" stroke-width="30" stroke-linecap="round" fill="none">'
    '<path d="M256 96v320M117 176l278 160M117 336l278-160"/>'
    '<path d="M216 116l40 40 40-40M216 396l40-40 40 40"/></g>'
    '<circle cx="256" cy="256" r="44" fill="#fff"/></svg>')


def icone(request):
    return HttpResponse(ICONE_SVG, content_type="image/svg+xml")


def manifeste(request):
    return JsonResponse({
        "name": "Cold Chain Monitoring",
        "short_name": "Cold Chain",
        "description": "Surveillance de la chaine du froid (ESP8266 + DHT11)",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0f1419",
        "theme_color": "#3b6fd8",
        "lang": "fr",
        "icons": [{"src": "/icone.svg", "sizes": "any", "type": "image/svg+xml",
                   "purpose": "any maskable"}],
    }, content_type="application/manifest+json")


SERVICE_WORKER = """// Service worker Cold Chain : page hors connexion + mise en cache de l'interface
const CACHE = "coldchain-v1";
const HORS_LIGNE = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>" +
  "<body style='font-family:system-ui;background:#0f1419;color:#e6eaf0;display:grid;place-items:center;height:100vh;margin:0'>" +
  "<div style='text-align:center'><h1>Cold Chain</h1><p>Hors connexion : les mesures reviendront avec le réseau.</p></div>";
self.addEventListener("install", (e) => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then((c) => c.addAll(["/", "/icone.svg"]))); });
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET" || new URL(req.url).origin !== location.origin) return;
  if (req.mode === "navigate") {
    e.respondWith(fetch(req).then((r) => { const copie = r.clone(); caches.open(CACHE).then((c) => c.put(req, copie)); return r; })
      .catch(() => caches.match(req).then((r) => r || new Response(HORS_LIGNE, { headers: { "Content-Type": "text/html; charset=utf-8" } }))));
  }
});
"""


def service_worker(request):
    reponse = HttpResponse(SERVICE_WORKER, content_type="application/javascript")
    reponse["Service-Worker-Allowed"] = "/"
    return reponse
