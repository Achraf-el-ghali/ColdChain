"""
Modeles de l'application DHT (projet Cold Chain).

Dht11         : une mesure du capteur (champs du TP conserves : temp, hum, dt)
                + les variables demandees par le professeur :
                  incident (booleen), compteur (entier), op1, op2, op3.
Configuration : la plage normale (2-8 degres) et les seuils d'escalade,
                modifiables par l'administrateur (une seule ligne).
Operateur     : les 3 operateurs (niveau 1, 2, 3) et leur contact Telegram.
Incident      : le journal d'incidents (debut, fin, duree, accuse de reception).
Commentaire   : ce que les operateurs ecrivent sur un incident.
Notification  : l'historique de toutes les alertes envoyees.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Dht11(models.Model):
    # --- Champs du TP (inchanges : l'ESP envoie toujours {"temp": .., "hum": ..}) ---
    temp = models.FloatField(null=True)
    hum = models.FloatField(null=True)
    dt = models.DateTimeField(auto_now_add=True, null=True)

    # --- Variables du professeur, calculees par le serveur a chaque mesure ---
    incident = models.BooleanField(default=False,
                                   help_text="1 si la temperature sort de la plage normale")
    compteur = models.PositiveIntegerField(default=0,
                                           help_text="if (incident) compteur++ else compteur = 0")
    op1 = models.BooleanField(default=False, help_text="operateur 1 sollicite (alerte)")
    op2 = models.BooleanField(default=False, help_text="operateur 2 sollicite (severe)")
    op3 = models.BooleanField(default=False, help_text="operateur 3 sollicite (critique)")

    class Meta:
        verbose_name = "mesure"
        verbose_name_plural = "mesures"
        indexes = [models.Index(fields=["dt"])]

    def __str__(self):
        return f"{self.temp} °C / {self.hum} %  ({self.dt:%d/%m/%Y %H:%M:%S})"


class Configuration(models.Model):
    """Reglages de l'administrateur. Il n'en existe qu'une : id = 1."""

    temp_min = models.FloatField("temperature minimale (°C)", default=2.0)
    temp_max = models.FloatField("temperature maximale (°C)", default=8.0)
    seuil_op1 = models.PositiveSmallIntegerField(
        "seuil d'alerte (operateur 1)", default=1,
        help_text="operateur 1 prevenu quand le compteur atteint cette valeur")
    seuil_op2 = models.PositiveSmallIntegerField(
        "seuil severe (operateur 2)", default=3,
        help_text="operateur 2 prevenu quand le compteur atteint cette valeur")
    seuil_op3 = models.PositiveSmallIntegerField(
        "seuil critique (operateur 3)", default=5,
        help_text="operateur 3 prevenu quand le compteur atteint cette valeur")
    hors_ligne_apres_s = models.PositiveIntegerField(
        "capteur hors ligne apres (secondes sans mesure)", default=90,
        help_text="demo (mesure toutes les 10 s) : 90 ; projet final (toutes les 20 min) : 1500")
    notifications_actives = models.BooleanField("envoyer les alertes Telegram / e-mail",
                                                default=True)
    escalade_stop_si_accuse = models.BooleanField(
        "arreter l'escalade des que l'incident est pris en charge", default=True)
    led_alarme_auto = models.BooleanField(
        "allumer la LED de la carte (MQTT) pendant un incident", default=True,
        help_text="publie ON au debut de l'incident et OFF au retour a la normale")
    alerte_predictive_min = models.PositiveSmallIntegerField(
        "alerte predictive si depassement prevu dans moins de (min)", default=15,
        help_text="IA : regression lineaire sur les dernieres mesures ; 0 = desactivee")
    hors_ligne_signale_le = models.DateTimeField(null=True, blank=True, editable=False)
    prevision_signalee_le = models.DateTimeField(null=True, blank=True, editable=False)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "configuration"
        verbose_name_plural = "configuration"

    def __str__(self):
        return f"Plage normale {self.temp_min:g} - {self.temp_max:g} °C"

    def clean(self):
        erreurs = {}
        if self.temp_min is not None and self.temp_max is not None \
                and self.temp_min >= self.temp_max:
            erreurs["temp_max"] = "La temperature maximale doit etre superieure a la minimale."
        if self.seuil_op1 is not None and self.seuil_op1 < 1:
            erreurs["seuil_op1"] = "Le seuil de l'operateur 1 vaut au moins 1."
        if None not in (self.seuil_op1, self.seuil_op2, self.seuil_op3) \
                and not (self.seuil_op1 <= self.seuil_op2 <= self.seuil_op3):
            erreurs["seuil_op3"] = "Il faut : seuil op1 <= seuil op2 <= seuil op3."
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        self.pk = 1   # toujours la meme ligne
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):   # on ne supprime pas la configuration
        return 0, {}

    @classmethod
    def get(cls):
        conf, _ = cls.objects.get_or_create(pk=1, defaults=settings.COLDCHAIN_DEFAULTS)
        return conf

    def plage_ok(self, temperature):
        """Regle du professeur : 2 <= T <= 8 -> normal."""
        return self.temp_min <= temperature <= self.temp_max

    def niveau_pour(self, compteur):
        """0 = normal, 1 = alerte (op1), 2 = severe (op2), 3 = critique (op3)."""
        if compteur >= self.seuil_op3:
            return 3
        if compteur >= self.seuil_op2:
            return 2
        if compteur >= self.seuil_op1:
            return 1
        return 0


def duree_lisible(delta):
    """timedelta -> "1 h 05 min", "3 min 20 s" ou "45 s"."""
    total = max(0, int(delta.total_seconds()))
    heures, reste = divmod(total, 3600)
    minutes, secondes = divmod(reste, 60)
    if heures:
        return f"{heures} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {secondes:02d} s"
    return f"{secondes} s"


NIVEAUX = [(1, "Operateur 1 – alerte"), (2, "Operateur 2 – severe"),
           (3, "Operateur 3 – critique")]
LIBELLES_NIVEAU = {0: "normal", 1: "alerte", 2: "severe", 3: "critique"}


class Operateur(models.Model):
    """Profil d'un operateur : le compte (nom, prenom, e-mail) est un utilisateur Django."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="operateur", verbose_name="compte")
    niveau = models.PositiveSmallIntegerField(choices=NIVEAUX, default=1)
    telegram_chat_id = models.CharField(
        "chat_id Telegram", max_length=32, blank=True,
        help_text="l'operateur envoie /start au bot, puis on lit son id avec getUpdates")
    telephone = models.CharField("telephone", max_length=20, blank=True)
    recevoir_email = models.BooleanField("recevoir aussi les e-mails", default=True)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ["niveau", "user__last_name"]
        verbose_name = "operateur"
        verbose_name_plural = "operateurs"

    def __str__(self):
        return f"Op{self.niveau} – {self.nom_complet}"

    @property
    def nom_complet(self):
        return self.user.get_full_name() or self.user.get_username()


class Incident(models.Model):
    """Une periode continue de mesures hors plage."""

    debut = models.DateTimeField(default=timezone.now)
    fin = models.DateTimeField(null=True, blank=True)
    temp_min_obs = models.FloatField("temperature mini observee", null=True, blank=True)
    temp_max_obs = models.FloatField("temperature maxi observee", null=True, blank=True)
    nb_mesures = models.PositiveIntegerField("mesures hors plage", default=0)
    compteur_max = models.PositiveIntegerField("compteur maximal", default=0)
    niveau = models.PositiveSmallIntegerField(
        "niveau atteint", default=0, help_text="0 normal, 1 alerte, 2 severe, 3 critique")
    accuse_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="incidents_accuses",
                                   verbose_name="accuse de reception par")
    accuse_le = models.DateTimeField("accuse de reception le", null=True, blank=True)
    # Archivage (etape 4) : un incident termine peut etre range dans l'historique
    archive = models.BooleanField("archive", default=False)
    archive_le = models.DateTimeField("archive le", null=True, blank=True)
    archive_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="incidents_archives",
                                    verbose_name="archive par")

    class Meta:
        ordering = ["-debut"]
        verbose_name = "incident"
        verbose_name_plural = "journal des incidents"

    def __str__(self):
        return f"Incident n°{self.pk} du {timezone.localtime(self.debut):%d/%m/%Y %H:%M}"

    @property
    def est_ouvert(self):
        return self.fin is None

    @property
    def est_accuse(self):
        return self.accuse_le is not None

    @property
    def duree(self):
        return (self.fin or timezone.now()) - self.debut

    @property
    def duree_lisible(self):
        return duree_lisible(self.duree)

    @property
    def libelle_niveau(self):
        return LIBELLES_NIVEAU.get(self.niveau, "?")

    @property
    def delai_prise_en_charge(self):
        """Temps entre le debut de l'incident et l'accuse de reception (texte)."""
        if not self.accuse_le:
            return None
        return duree_lisible(self.accuse_le - self.debut)


class Commentaire(models.Model):
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE,
                                 related_name="commentaires")
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True,
                               on_delete=models.SET_NULL)
    texte = models.TextField(max_length=2000)
    cree_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["cree_le"]

    def __str__(self):
        return f"{self.auteur} : {self.texte[:40]}"


class Notification(models.Model):
    TYPES = [
        ("alerte", "Alerte / escalade"),
        ("retour_normal", "Retour a la normale"),
        ("prise_en_charge", "Prise en charge"),
        ("hors_ligne", "Capteur hors ligne"),
        ("en_ligne", "Capteur de nouveau en ligne"),
        ("prevision", "Alerte predictive (avant incident)"),
        ("anomalie", "Anomalie du capteur"),
    ]
    CANAUX = [("telegram", "Telegram"), ("email", "E-mail"), ("console", "Console")]

    incident = models.ForeignKey(Incident, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="notifications")
    type = models.CharField(max_length=20, choices=TYPES)
    canal = models.CharField(max_length=10, choices=CANAUX)
    niveau = models.PositiveSmallIntegerField(default=0)
    destinataire = models.CharField(max_length=150, blank=True)
    message = models.TextField()
    succes = models.BooleanField(default=True)
    erreur = models.TextField(blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.get_type_display()} – {self.get_canal_display()} – {self.destinataire}"


class CommandeLed(models.Model):
    """Commande ON / OFF envoyee a la LED de l'ESP8266 par MQTT
    (topic devices/<carte>/cmd/led, comme dans le TP MQTT)."""

    SOURCES = [("dashboard", "Tableau de bord"), ("api", "API"),
               ("auto", "Automatique (incident)")]

    carte = models.CharField(max_length=64, default="esp8266-001")
    commande = models.CharField(max_length=3, choices=[("ON", "ON"), ("OFF", "OFF")])
    source = models.CharField(max_length=10, choices=SOURCES, default="dashboard")
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL)
    envoyee = models.BooleanField("publiee sur le broker", default=False)
    erreur = models.TextField(blank=True)
    confirmee_le = models.DateTimeField("etat confirme par la carte le", null=True, blank=True)
    brokers = models.CharField("resultat par broker", max_length=200, blank=True,
                               help_text="ex. local OK, public OK, cloud echec")
    relayee_le = models.DateTimeField("relayee par le pont le", null=True, blank=True,
                                      help_text="PythonAnywhere : publiee par le pont du PC")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-cree_le"]
        verbose_name = "commande LED"
        verbose_name_plural = "commandes LED"

    def __str__(self):
        return f"LED {self.commande} -> {self.carte} ({self.get_source_display()})"


class EtatBroker(models.Model):
    """Supervision : un broker MQTT vu par le subscriber (ou par le pont)."""

    nom = models.CharField(max_length=20, unique=True)
    libelle = models.CharField(max_length=60)
    hote = models.CharField(max_length=120)
    port = models.PositiveIntegerField()
    tls = models.BooleanField(default=False)
    connecte = models.BooleanField(default=False)
    derniere_connexion = models.DateTimeField(null=True, blank=True)
    derniere_activite = models.DateTimeField(null=True, blank=True)
    nb_messages = models.PositiveIntegerField(default=0)
    latence_ms = models.FloatField("latence aller-retour (ms)", null=True, blank=True)
    erreur = models.CharField(max_length=300, blank=True)
    maj_le = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "etat d'un broker MQTT"
        verbose_name_plural = "etat des brokers MQTT"

    def __str__(self):
        return f"{self.libelle} ({self.hote}:{self.port})"


class EtatCarte(models.Model):
    """Jumeau numerique (digital twin / "device shadow") d'une carte ESP8266.

    - etat DESIRE  : ce que le serveur a demande (derniere commande LED) ;
    - etat RAPPORTE : ce que la carte a annonce (state/led, status LWT, mesures).
    L'ecart entre les deux ("delta") montre si la carte est synchronisee.
    """

    carte = models.CharField(max_length=64, unique=True)
    statut = models.CharField(max_length=10, default="inconnu",
                              help_text="online / offline (LWT MQTT) / inconnu")
    statut_le = models.DateTimeField(null=True, blank=True)
    led_rapportee = models.CharField(max_length=3, blank=True)
    led_rapportee_le = models.DateTimeField(null=True, blank=True)
    derniere_mesure_le = models.DateTimeField(null=True, blank=True)
    dernier_broker = models.CharField(max_length=20, blank=True)

    class Meta:
        verbose_name = "jumeau numerique d'une carte"
        verbose_name_plural = "jumeaux numeriques des cartes"

    def __str__(self):
        return f"{self.carte} ({self.statut})"
