"""
Simule l'ESP8266 (utile sans carte, ou pour la demonstration).

    python manage.py simuler_capteur --scenario prof
        -> envoie 5, 10, 4, 9 °C : le tableau du professeur
           (incident 0,1,0,1 ; compteur 0,1,0,1)

    python manage.py simuler_capteur --scenario incident
        -> une excursion qui monte jusqu'au niveau critique (op3) puis revient

    python manage.py simuler_capteur --scenario derive
        -> montee lente 4,0 -> 8,4 °C : alerte predictive puis incident

    python manage.py simuler_capteur --scenario normal --nombre 20
        -> des mesures normales autour de 5 °C

Par defaut l'envoi se fait en HTTP sur /api/post (comme l'ESP).
Avec --mqtt, les mesures sont publiees sur le broker Mosquitto
(topic coldchain/<capteur>/mesure) et c'est mqtt_subscriber qui les enregistre.
"""
import json
import random
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

SCENARIOS = {
    "prof": [5.0, 10.0, 4.0, 9.0],
    "incident": [5.0, 5.5, 9.5, 10.2, 11.0, 11.4, 11.1, 9.8, 6.5, 5.2],
    "froid": [4.0, 1.5, 0.8, 0.5, 1.2, 3.0, 4.5],
    # derive lente vers 8 °C : l'IA previent AVANT l'incident (alerte predictive)
    "derive": [round(4.0 + 0.4 * i, 1) for i in range(12)],
}


class Command(BaseCommand):
    help = "Simule un capteur DHT11 (HTTP ou MQTT)."

    def add_arguments(self, parser):
        parser.add_argument("--scenario", choices=list(SCENARIOS) + ["normal"],
                            default="prof")
        parser.add_argument("--url", default="http://127.0.0.1:8000/api/post",
                            help="adresse de l'API (mode HTTP)")
        parser.add_argument("--mqtt", action="store_true", help="publier sur le broker MQTT")
        parser.add_argument("--capteur", default="esp8266-sim", help="identifiant MQTT")
        parser.add_argument("--broker", default="local",
                            help="broker cible en mode --mqtt (local, public, cloud)")
        parser.add_argument("--intervalle", type=float, default=2.0, help="secondes")
        parser.add_argument("--nombre", type=int, default=10, help="mesures (scenario normal)")

    def handle(self, *args, **opts):
        if opts["scenario"] == "normal":
            valeurs = [round(random.uniform(3.5, 6.5), 1) for _ in range(opts["nombre"])]
        else:
            valeurs = SCENARIOS[opts["scenario"]]
        envoyer = self._mqtt(opts) if opts["mqtt"] else self._http(opts)

        self.stdout.write(f"Scenario {opts['scenario']} : {valeurs}")
        for i, temp in enumerate(valeurs):
            hum = round(random.uniform(45, 60), 1)
            resultat = envoyer(temp, hum)
            self.stdout.write(f"{i + 1:>2}. T={temp:5.1f} °C  H={hum:4.1f} %  -> {resultat}")
            if i < len(valeurs) - 1:
                time.sleep(opts["intervalle"])

    def _http(self, opts):
        import requests

        def envoyer(temp, hum):
            try:
                rep = requests.post(opts["url"], json={"temp": temp, "hum": hum}, timeout=15)
            except requests.RequestException as e:
                raise CommandError(f"Serveur injoignable ({opts['url']}) : {e}. "
                                   f"Le serveur Django est-il lance ?")
            if rep.status_code != 201:
                return f"HTTP {rep.status_code} {rep.text[:100]}"
            d = rep.json()
            return (f"201 | incident={int(d['incident'])} compteur={d['compteur']} "
                    f"op1={int(d['op1'])} op2={int(d['op2'])} op3={int(d['op3'])}")
        return envoyer

    def _mqtt(self, opts):
        from DHT import services

        try:
            import paho.mqtt.client  # noqa: F401
        except ImportError:
            raise CommandError("Installez paho-mqtt : pip install -r requirements.txt")
        broker = next((b for b in settings.MQTT_BROKERS if b["nom"] == opts["broker"]), None)
        if broker is None:
            raise CommandError(f"Broker inconnu : {opts['broker']} "
                               f"({[b['nom'] for b in settings.MQTT_BROKERS]})")
        client = services.client_mqtt(broker, client_id=f"simulateur-{random.randint(1000, 9999)}")
        try:
            client.connect(broker["hote"], broker["port"], 30)
        except OSError as e:
            raise CommandError(f"Broker {broker['libelle']} injoignable ({broker['hote']}:"
                               f"{broker['port']}) : {e}. Mosquitto est-il demarre ?")
        client.loop_start()
        topic = services.topic_broker(broker, f"coldchain/{opts['capteur']}/mesure")

        def envoyer(temp, hum):
            info = client.publish(topic, json.dumps({"temp": temp, "hum": hum}), qos=1)
            info.wait_for_publish(5)
            return f"publie sur {broker['nom']} : {topic}"
        return envoyer
