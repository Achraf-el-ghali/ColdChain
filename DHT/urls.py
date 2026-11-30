from django.contrib.auth import views as auth_views
from django.urls import path

from . import api, views

urlpatterns = [
    # --- Pages ---
    path("", views.dashboard, name='dashboard'),                       # tableau de bord
    path("journal/", views.journal, name='journal'),                   # journal des incidents
    path("journal/<int:pk>/", views.journal_detail, name='journal_detail'),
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
]
