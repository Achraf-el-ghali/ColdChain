from django.contrib.auth import views as auth_views
from django.urls import path, re_path
from django.views.generic import RedirectView

from . import api, api_front, views

urlpatterns = [
    # --- Pages ---
    # Front Angular (frontend/) : servi sur /app/ ; la racine y redirige
    path("", RedirectView.as_view(url="/app/", permanent=False), name='accueil'),
    re_path(r"^app/(?P<chemin>.*)$", api_front.application_angular, name='angular'),
    # Version Django (gabarits HTML) conservee
    path("classique/", views.dashboard, name='dashboard'),             # tableau de bord
    path("api/dashboard/", views.dashboard, name='dashboard_tp'),      # adresse du TP MQTT
    path("journal/archives/", views.archives, name='archives'),        # historique (etape 4)
    path("journal/", views.journal, name='journal'),                   # journal des incidents
    path("journal/<int:pk>/", views.journal_detail, name='journal_detail'),
    path("journal/archiver-termines/", views.archiver_termines, name='archiver_termines'),
    path("connexion/", auth_views.LoginView.as_view(template_name="connexion.html"),
         name='connexion'),
    path("deconnexion/", auth_views.LogoutView.as_view(), name='deconnexion'),
    path("export/mesures.csv", views.export_mesures, name='export_mesures'),
    path("export/incidents.csv", views.export_incidents, name='export_incidents'),
    path("telegram/webhook/", views.telegram_webhook, name='telegram_webhook'),

    # --- API du TP (inchangee : utilisee par l'ESP8266) ---
    path("api/get", api.Dlist, name='json'),
    path("api/post", api.Dhtviews.as_view(), name='json_post'),   # utilise par l'ESP8266
    path("api/add/", api.Dhtviews.as_view(), name='json_add'),    # meme vue, adresse du TP du prof

    # --- API ajoutee ---
    path("api/etat/", api.etat, name='api_etat'),
    path("api/stats/", api.stats, name='api_stats'),
    path("api/incidents/", api.incidents, name='api_incidents'),
    path("api/incidents/<int:pk>/", api.incident_detail, name='api_incident'),
    path("api/incidents/<int:pk>/accuser/", api.incident_accuser, name='api_accuser'),
    path("api/incidents/<int:pk>/commentaires/", api.incident_commenter,
         name='api_commenter'),
    path("api/incidents/<int:pk>/archiver/", api.incident_archiver, name='api_archiver'),
    path("api/commentaires/<int:pk>/", api.commentaire, name='api_commentaire'),
    path("api/stats/incidents/", api.stats_incidents, name='api_stats_incidents'),

    # --- LED de la carte par MQTT (memes adresses que le TP MQTT) ---
    path("api/led/", api.led, name='api_led'),                 # POST {"etat": "ON"} ou GET ?cmd=ON
    path("api/led/on/", api.led_on, name='api_led_on'),
    path("api/led/off/", api.led_off, name='api_led_off'),
    path("api/led/etat/", api.led_etat, name='api_led_etat'),

    # --- Multi-brokers : supervision et pont PC -> PythonAnywhere ---
    path("api/brokers/", api.brokers, name='api_brokers'),
    path("api/pont/commandes/", api.pont_commandes, name='pont_commandes'),
    path("api/pont/commandes/<int:pk>/relayee/", api.pont_commande_relayee,
         name='pont_commande_relayee'),
    path("api/pont/brokers/", api.pont_brokers, name='pont_brokers'),

    # --- Nouveautes IoT : IA predictive, jumeau numerique, observabilite, PWA ---
    path("api/prevision/", api.prevision, name='api_prevision'),
    path("api/jumeau/", api.jumeau_numerique, name='api_jumeau'),

    # --- API du front Angular ---
    path("api/auth/moi/", api_front.moi, name='api_moi'),
    path("api/auth/connexion/", api_front.connexion, name='api_connexion'),
    path("api/auth/deconnexion/", api_front.deconnexion, name='api_deconnexion'),
    path("api/journal/", api_front.journal, name='api_journal'),
    path("api/journal/archiver-termines/", api_front.archiver_termines,
         name='api_archiver_termines'),
    path("api/incidents/<int:pk>/page/", api_front.incident_page, name='api_incident_page'),
    path("api/incidents/<int:pk>/desarchiver/", api_front.desarchiver, name='api_desarchiver'),
    path("metrics", api.metriques_prometheus, name='metrics'),
    path("manifest.webmanifest", views.manifeste, name='manifeste'),
    path("sw.js", views.service_worker, name='service_worker'),
    path("icone.svg", views.icone, name='icone'),
]
