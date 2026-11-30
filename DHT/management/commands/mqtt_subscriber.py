"""
Subscriber MQTT : recoit les mesures publiees sur le broker Mosquitto.

    python manage.py mqtt_subscriber

Topics ecoutes (settings.MQTT_TOPICS_MESURES) :
    coldchain/<capteur>/mesure   JSON {"temp": 5.2, "hum": 55}           (ce projet)
    sensors/<capteur>/dht11      JSON {"temperature": 5.2, "humidity": 55} (TP MQTT du prof)

Chaque message suit EXACTEMENT le meme chemin qu'une mesure HTTP :
validation (serializer), enregistrement, algorithme incident / compteur,
journal et alertes. HTTP et MQTT peuvent donc fonctionner en meme temps.
"""
import json
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from DHT import services
from DHT.serializers import DHT11serialize


def convertir(payload: bytes) -> dict:
    """Accepte {"temp","hum"} (projet) ou {"temperature","humidity"} (TP MQTT)."""
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("le message doit etre un objet JSON")
    return {"temp": data.get("temp", data.get("temperature")),
            "hum": data.get("hum", data.get("humidity"))}


def enregistrer_message(topic: str, payload: bytes):
    """Valide et enregistre un message MQTT. Retourne la mesure ou leve ValueError."""
    serializer = DHT11serialize(data=convertir(payload))
    if not serializer.is_valid():
        raise ValueError(f"message refuse : {serializer.errors}")
    mesure = serializer.save()
    services.traiter_nouvelle_mesure(mesure, base_url=settings.SITE_URL)
    return mesure


class Command(BaseCommand):
    help = "Subscriber MQTT : enregistre les mesures publiees sur Mosquitto."

    def add_arguments(self, parser):
        parser.add_argument("--host", default=settings.MQTT_HOST)
        parser.add_argument("--port", type=int, default=settings.MQTT_PORT)

    def handle(self, *args, **opts):
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            raise CommandError("Installez paho-mqtt : pip install -r requirements.txt")

        def on_connect(client, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                self.stderr.write(f"Erreur MQTT : {reason_code}")
                return
            for topic in settings.MQTT_TOPICS_MESURES + [settings.MQTT_TOPIC_LED_ETAT]:
                client.subscribe(topic, qos=1)
            self.stdout.write(self.style.SUCCESS(
                f"MQTT connecté à {opts['host']}:{opts['port']} – topics : "
                f"{', '.join(settings.MQTT_TOPICS_MESURES)} (+ etat LED)"))

        def on_disconnect(client, userdata, flags, reason_code, properties):
            if reason_code != 0:
                self.stderr.write(f"MQTT deconnecte ({reason_code}) : reconnexion automatique…")

        def on_message(client, userdata, msg):
            close_old_connections()   # connexion a la base propre pour chaque message
            if mqtt.topic_matches_sub(settings.MQTT_TOPIC_LED_ETAT, msg.topic):
                carte = msg.topic.split("/")[1]
                etat = msg.payload.decode("utf-8", "replace")
                services.confirmer_etat_led(carte, etat)
                self.stdout.write(f"[{msg.topic}] LED de {carte} : {etat} (confirme par la carte)")
                return
            try:
                m = enregistrer_message(msg.topic, msg.payload)
                etat = (f"INCIDENT compteur={m.compteur} op1={int(m.op1)} op2={int(m.op2)} "
                        f"op3={int(m.op3)}" if m.incident else "normal")
                self.stdout.write(f"[{msg.topic}] mesure n°{m.pk} : {m.temp} °C / {m.hum} % "
                                  f"-> {etat}")
            except Exception as e:
                self.stderr.write(f"[{msg.topic}] message ignore : {e}")

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="django-coldchain")
        if settings.MQTT_USERNAME:
            client.username_pw_set(settings.MQTT_USERNAME, settings.MQTT_PASSWORD)
        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        try:
            client.connect(opts["host"], opts["port"], keepalive=60)
        except OSError as e:
            raise CommandError(f"Broker MQTT injoignable ({opts['host']}:{opts['port']}) : {e}. "
                               f"Mosquitto est-il demarre ? (net start mosquitto)")
        client.loop_start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            self.stdout.write("Arret du subscriber.")
        finally:
            client.loop_stop()
            client.disconnect()
