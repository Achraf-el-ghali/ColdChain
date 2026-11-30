from rest_framework import serializers

from .models import Commentaire, Dht11, Incident, Notification


class DHT11serialize(serializers.ModelSerializer):
    """Serializer du TP. L'ESP envoie seulement temp et hum ; les variables
    incident / compteur / op1 / op2 / op3 sont calculees par le serveur
    (lecture seule) et renvoyees dans la reponse 201."""

    class Meta:
        model = Dht11
        fields = '__all__'
        read_only_fields = ("incident", "compteur", "op1", "op2", "op3")


def _nom(user):
    if user is None:
        return None
    return user.get_full_name() or user.get_username()


class CommentaireSerializer(serializers.ModelSerializer):
    auteur = serializers.SerializerMethodField()

    class Meta:
        model = Commentaire
        fields = ("id", "auteur", "texte", "cree_le")

    def get_auteur(self, obj):
        return _nom(obj.auteur)


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ("id", "type", "canal", "niveau", "destinataire", "succes", "erreur",
                  "cree_le")


class IncidentSerializer(serializers.ModelSerializer):
    duree = serializers.CharField(source="duree_lisible", read_only=True)
    libelle_niveau = serializers.CharField(read_only=True)
    accuse_par = serializers.SerializerMethodField()
    en_cours = serializers.BooleanField(source="est_ouvert", read_only=True)

    class Meta:
        model = Incident
        fields = ("id", "debut", "fin", "en_cours", "duree", "niveau", "libelle_niveau",
                  "nb_mesures", "compteur_max", "temp_min_obs", "temp_max_obs",
                  "accuse_par", "accuse_le")

    def get_accuse_par(self, obj):
        return _nom(obj.accuse_par)


class IncidentDetailSerializer(IncidentSerializer):
    commentaires = CommentaireSerializer(many=True, read_only=True)
    notifications = NotificationSerializer(many=True, read_only=True)

    class Meta(IncidentSerializer.Meta):
        fields = IncidentSerializer.Meta.fields + ("commentaires", "notifications")
