"""
Administration (role "admin" du cahier des charges) :
- regler la plage normale et les seuils d'escalade (Configuration) ;
- creer les comptes des 3 operateurs (nom, prenom, e-mail, niveau, chat_id Telegram) ;
- consulter les mesures, le journal des incidents et les notifications envoyees.
"""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.shortcuts import redirect
from django.urls import reverse

from .models import Commentaire, Configuration, Dht11, Incident, Notification, Operateur

admin.site.site_header = "Cold Chain – Administration"
admin.site.site_title = "Cold Chain"
admin.site.index_title = "Gestion de la chaîne du froid"
admin.site.site_url = "/"


@admin.register(Dht11)
class Dht11Admin(admin.ModelAdmin):
    list_display = ("id", "temp", "hum", "dt", "incident", "compteur", "op1", "op2", "op3")
    list_filter = ("incident", "op1", "op2", "op3")
    ordering = ("-dt",)
    date_hierarchy = "dt"
    readonly_fields = ("incident", "compteur", "op1", "op2", "op3")


@admin.register(Configuration)
class ConfigurationAdmin(admin.ModelAdmin):
    """Une seule configuration : la liste ouvre directement le formulaire."""

    fieldsets = (
        ("Plage normale (2 <= T <= 8 -> normal)", {"fields": ("temp_min", "temp_max")}),
        ("Escalade : valeur du compteur qui previent chaque operateur",
         {"fields": ("seuil_op1", "seuil_op2", "seuil_op3", "escalade_stop_si_accuse")}),
        ("Surveillance", {"fields": ("hors_ligne_apres_s", "notifications_actives")}),
    )

    def changelist_view(self, request, extra_context=None):
        conf = Configuration.get()
        return redirect(reverse("admin:DHT_configuration_change", args=[conf.pk]))

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class OperateurInline(admin.StackedInline):
    model = Operateur
    can_delete = False
    extra = 0
    max_num = 1
    verbose_name_plural = "Operateur (laisser vide pour un compte non operateur)"


User = get_user_model()
try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:  # pragma: no cover
    pass


@admin.register(User)
class CompteAdmin(UserAdmin):
    """Comptes : l'admin y saisit nom, prenom, e-mail et la fiche operateur."""

    inlines = (OperateurInline,)
    list_display = ("username", "first_name", "last_name", "email", "niveau_operateur",
                    "is_staff", "is_active")

    @admin.display(description="operateur")
    def niveau_operateur(self, obj):
        op = getattr(obj, "operateur", None)
        return f"niveau {op.niveau}" if op else "—"


@admin.register(Operateur)
class OperateurAdmin(admin.ModelAdmin):
    list_display = ("__str__", "niveau", "email", "telegram_chat_id", "telephone", "actif")
    list_filter = ("niveau", "actif")
    list_editable = ("actif",)
    search_fields = ("user__first_name", "user__last_name", "user__username")

    @admin.display(description="e-mail")
    def email(self, obj):
        return obj.user.email


class CommentaireInline(admin.TabularInline):
    model = Commentaire
    extra = 0
    readonly_fields = ("auteur", "texte", "cree_le")
    can_delete = False


class NotificationInline(admin.TabularInline):
    model = Notification
    extra = 0
    fields = ("cree_le", "type", "canal", "niveau", "destinataire", "succes", "erreur")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    list_display = ("id", "debut", "fin", "duree", "niveau", "nb_mesures", "temp_min_obs",
                    "temp_max_obs", "accuse_par", "accuse_le")
    list_filter = ("niveau", ("fin", admin.EmptyFieldListFilter),
                   ("accuse_le", admin.EmptyFieldListFilter))
    date_hierarchy = "debut"
    readonly_fields = ("debut", "fin", "nb_mesures", "compteur_max", "niveau",
                       "temp_min_obs", "temp_max_obs", "accuse_par", "accuse_le")
    inlines = (CommentaireInline, NotificationInline)

    @admin.display(description="duree")
    def duree(self, obj):
        return obj.duree_lisible


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("cree_le", "type", "canal", "niveau", "destinataire", "succes")
    list_filter = ("type", "canal", "succes", "niveau")
    readonly_fields = [f.name for f in Notification._meta.fields]

    def has_add_permission(self, request):
        return False
