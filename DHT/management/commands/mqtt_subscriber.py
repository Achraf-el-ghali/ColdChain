"""
Subscriber MQTT MULTI-BROKERS (et pont vers PythonAnywhere).

    python manage.py mqtt_subscriber
        -> ecoute TOUS les brokers de settings.MQTT_BROKERS en parallele
           (Mosquitto du PC, HiveMQ public, HiveMQ Cloud si configure)

    python manage.py mqtt_subscriber --relais https://achraf.pythonanywhere.com
        -> en plus, PONT vers le site en ligne :
           * chaque mesure MQTT est envoyee en HTTPS sur /api/post du site ;
           * les commandes LED cliquees sur le site sont publiees sur les brokers ;
           * l'etat des brokers est affiche sur le tableau de bord en ligne.
           (PONT_TOKEN identique dans le .env du PC et celui de PythonAnywhere)

    --sans-local : ne pas enregistrer dans la base du PC (pont seulement)
    --groupe NOM : abonnement PARTAGE MQTT 5 ($share/NOM/...) : lancer plusieurs
                   subscribers avec le meme groupe repartit la charge entre eux
    --broker local --broker public : n'ecouter que certains brokers

Topics ecoutes sur chaque broker (avec son prefixe eventuel) :
    coldchain/<carte>/mesure   {"temp": 5.2, "hum": 55}               (ce projet)
    sensors/<carte>/dht11      {"temperature": 5.2, "humidity": 55}   (TP MQTT du prof)
    devices/<carte>/state/led  "ON" / "OFF"                           (confirmation LED)

Une mesure recue par plusieurs brokers n'est enregistree qu'une fois (anti-doublon).
"""
import json
import os
import threading
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from DHT import services
from DHT.serializers import DHT11serialize

TOPIC_PING = "coldchain/ping/{nom}"
TOPIC_STATUS = "devices/+/status"      # "online" / "offline" (LWT de la carte)
FENETRE_DOUBLON_S = 5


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


class AntiDoublon:
    """Retient les mesures recues ces dernieres secondes (tous brokers confondus)."""

    def __init__(self, fenetre_s=FENETRE_DOUBLON_S):
        self.fenetre = fenetre_s
        self.vus = {}
        self.verrou = threading.Lock()

    def deja_vu(self, carte: str, payload: bytes, broker: str):
        """Retourne le nom du broker qui l'a deja apportee, sinon None (et la retient)."""
        maintenant = time.monotonic()
        cle = (carte, payload.strip())
        with self.verrou:
            self.vus = {k: v for k, v in self.vus.items() if maintenant - v[0] < self.fenetre}
            if cle in self.vus:
                return self.vus[cle][1]
            self.vus[cle] = (maintenant, broker)
            return None


class Command(BaseCommand):
    help = "Subscriber MQTT multi-brokers (+ pont vers PythonAnywhere avec --relais)."

    def add_arguments(self, parser):
        parser.add_argument("--relais", help="adresse du site en ligne (pont HTTPS)")
        parser.add_argument("--sans-local", action="store_true",
                            help="ne pas enregistrer dans la base du PC")
        parser.add_argument("--broker", action="append",
                            help="n'ecouter que ce broker (local, public, cloud)")
        parser.add_argument("--groupe", help="abonnement partage MQTT 5 ($share/<groupe>/...)")

    # ------------------------------------------------------------------ utilitaires
    def ecrire(self, texte, style=None):
        with self.verrou_sortie:
            self.stdout.write(style(texte) if style else texte)

    def relais_http(self, methode, chemin, **kwargs):
        import requests

        kwargs.setdefault("timeout", 15)
        kwargs.setdefault("headers", {})["X-Pont-Token"] = settings.PONT_TOKEN
        return requests.request(methode, self.relais + chemin, **kwargs)

    # ------------------------------------------------------------------ callbacks
    def creer_client(self, broker):
        b = broker

        def on_connect(client, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                services.maj_etat_broker(b, connecte=False, erreur=str(reason_code))
                self.ecrire(f"[{b['nom']}] refus du broker : {reason_code}", self.style.ERROR)
                return
            # Mesures : abonnement partage si --groupe (repartition de charge MQTT 5)
            for t in settings.MQTT_TOPICS_MESURES:
                topic = services.topic_broker(b, t)
                client.subscribe(f"$share/{self.groupe}/{topic}" if self.groupe else topic, qos=1)
            for t in (settings.MQTT_TOPIC_LED_ETAT, TOPIC_STATUS, TOPIC_PING.format(nom=b["nom"])):
                client.subscribe(services.topic_broker(b, t), qos=1)
            close_old_connections()
            services.maj_etat_broker(b, connecte=True, derniere_connexion=timezone.now(),
                                     erreur="")
            self.connectes.add(b["nom"])
            prefixe = f" (prefixe {b['prefixe']}/)" if b.get("prefixe") else ""
            groupe = f" [abonnement partage $share/{self.groupe}]" if self.groupe else ""
            self.ecrire(f"MQTT connecté à {b['libelle']} – {b['hote']}:{b['port']} (MQTT 5)"
                        f"{' TLS' if b.get('tls') else ''}{prefixe}{groupe}", self.style.SUCCESS)

        def on_disconnect(client, userdata, flags, reason_code, properties):
            self.connectes.discard(b["nom"])
            close_old_connections()
            services.maj_etat_broker(b, connecte=False, erreur=f"deconnecte ({reason_code})")
            self.ecrire(f"[{b['nom']}] deconnecte ({reason_code}) : reconnexion automatique…",
                        self.style.WARNING)

        def on_message(client, userdata, msg):
            close_old_connections()   # connexion a la base propre pour chaque message
            topic = services.topic_sans_prefixe(b, msg.topic)
            self.compteurs[b["nom"]] = self.compteurs.get(b["nom"], 0) + 1
            try:
                services.maj_etat_broker(b, connecte=True, derniere_activite=timezone.now(),
                                         nb_messages=self.compteurs[b["nom"]])
                self.traiter(b, topic, msg.payload)
            except Exception as e:
                self.ecrire(f"[{b['nom']}] [{topic}] message ignore : {e}", self.style.ERROR)

        client = services.client_mqtt(b, client_id=f"django-coldchain-{b['nom']}-{os.getpid()}")
        client.on_connect, client.on_disconnect, client.on_message = (
            on_connect, on_disconnect, on_message)
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        return client

    def traiter(self, b, topic, payload):
        import paho.mqtt.client as mqtt

        if topic == TOPIC_PING.format(nom=b["nom"]):                 # mesure de latence
            envoi = self.pings.pop(b["nom"], None)
            if envoi is not None:
                services.maj_etat_broker(b, latence_ms=round((time.monotonic() - envoi) * 1000, 1))
            return
        carte = topic.split("/")[1] if topic.count("/") >= 2 else "?"
        if mqtt.topic_matches_sub(settings.MQTT_TOPIC_LED_ETAT, topic):  # confirmation LED
            etat = payload.decode("utf-8", "replace").strip().upper()
            services.confirmer_etat_led(carte, etat)
            services.maj_jumeau(carte, led_rapportee=etat[:3], led_rapportee_le=timezone.now(),
                                dernier_broker=b["nom"])
            self.ecrire(f"[{b['nom']}] LED de {carte} : {etat} (confirme par la carte)")
            return
        if mqtt.topic_matches_sub(TOPIC_STATUS, topic):                  # LWT : en ligne ?
            statut = payload.decode("utf-8", "replace").strip().lower()[:10]
            services.maj_jumeau(carte, statut=statut, statut_le=timezone.now(),
                                dernier_broker=b["nom"])
            self.ecrire(f"[{b['nom']}] carte {carte} : {statut}")
            return
        services.maj_jumeau(carte, derniere_mesure_le=timezone.now(), dernier_broker=b["nom"])
        source = self.anti_doublon.deja_vu(carte, payload, b["nom"])
        if source:
            self.ecrire(f"[{b['nom']}] [{topic}] doublon ignore (deja recu via {source})")
            return
        self.diffuser_live(carte, payload, b["nom"])
        if not self.sans_local:
            m = enregistrer_message(topic, payload)
            etat = (f"INCIDENT compteur={m.compteur} op1={int(m.op1)} op2={int(m.op2)} "
                    f"op3={int(m.op3)}" if m.incident else "normal")
            self.ecrire(f"[{b['nom']}] [{topic}] mesure n°{m.pk} : {m.temp} °C / {m.hum} % "
                        f"-> {etat}")
        if self.relais:
            rep = self.relais_http("POST", "/api/post", json=convertir(payload))
            self.ecrire(f"[{b['nom']}] -> relais {self.relais} : HTTP {rep.status_code}")

    def diffuser_live(self, carte, payload, broker):
        """Temps reel : republie la mesure sur le broker public (topic coldchain/live/<carte>)
        pour le tableau de bord qui s'y abonne en WebSocket. QoS 0, non retenu."""
        public = next((x for x in self.brokers if x["nom"] == "public"), None)
        if not public or "public" not in self.connectes:
            return
        try:
            donnees = convertir(payload)
            donnees.update(carte=carte, broker=broker, t=timezone.now().isoformat())
            self.clients["public"].publish(services.topic_broker(public, f"coldchain/live/{carte}"),
                                           json.dumps(donnees), qos=0)
        except (ValueError, KeyError):
            pass

    # ------------------------------------------------------------------ taches periodiques
    def pinger(self):
        for b in self.brokers:
            if b["nom"] in self.connectes:
                self.pings[b["nom"]] = time.monotonic()
                self.clients[b["nom"]].publish(
                    services.topic_broker(b, TOPIC_PING.format(nom=b["nom"])), "ping", qos=0)

    def relayer_commandes_led(self):
        try:
            commandes = self.relais_http("GET", "/api/pont/commandes/").json().get("commandes", [])
        except Exception as e:
            self.ecrire(f"[pont] site injoignable : {e}", self.style.WARNING)
            return
        for c in commandes:
            topic = settings.MQTT_TOPIC_LED_FMT.format(carte=c["carte"])
            resultats = []
            for b in self.brokers:
                ok = False
                if b["nom"] in self.connectes:
                    info = self.clients[b["nom"]].publish(
                        services.topic_broker(b, topic), c["commande"], qos=1, retain=True,
                        properties=services.proprietes_mqtt5("pont",
                                                             settings.MQTT_EXPIRATION_LED_S))
                    try:
                        info.wait_for_publish(timeout=5)
                        ok = info.is_published()
                    except (RuntimeError, ValueError):
                        ok = False
                resultats.append(f"{b['nom']} {'OK' if ok else 'echec'}")
            texte = ", ".join(resultats)
            self.relais_http("POST", f"/api/pont/commandes/{c['id']}/relayee/",
                             json={"brokers": texte})
            self.ecrire(f"[pont] LED {c['commande']} du site publiee : {texte}",
                        self.style.SUCCESS)

    def envoyer_etat_brokers(self):
        from DHT.models import EtatBroker

        noms = [b["nom"] for b in self.brokers]
        donnees = [{"nom": e.nom, "libelle": e.libelle, "hote": e.hote, "port": e.port,
                    "tls": e.tls, "connecte": e.connecte, "nb_messages": e.nb_messages,
                    "latence_ms": e.latence_ms, "erreur": e.erreur,
                    "derniere_activite": e.derniere_activite.isoformat()
                    if e.derniere_activite else None,
                    "derniere_connexion": e.derniere_connexion.isoformat()
                    if e.derniere_connexion else None}
                   for e in EtatBroker.objects.filter(nom__in=noms)]
        from DHT.models import EtatCarte

        cartes = [{"carte": c.carte, "statut": c.statut, "led_rapportee": c.led_rapportee,
                   "dernier_broker": c.dernier_broker,
                   "statut_le": c.statut_le.isoformat() if c.statut_le else None,
                   "led_rapportee_le": c.led_rapportee_le.isoformat()
                   if c.led_rapportee_le else None}
                  for c in EtatCarte.objects.all()]
        try:
            self.relais_http("POST", "/api/pont/brokers/",
                             json={"brokers": donnees, "cartes": cartes})
        except Exception as e:
            self.ecrire(f"[pont] etat des brokers non envoye : {e}", self.style.WARNING)

    # ------------------------------------------------------------------ programme
    def handle(self, *args, **opts):
        try:
            import paho.mqtt.client  # noqa: F401
        except ImportError:
            raise CommandError("Installez paho-mqtt : pip install -r requirements.txt")

        self.verrou_sortie = threading.Lock()
        self.groupe = opts.get("groupe")
        self.relais = (opts.get("relais") or "").rstrip("/")
        self.sans_local = opts["sans_local"]
        if self.relais and not settings.PONT_TOKEN:
            raise CommandError("PONT_TOKEN est vide dans .env (le meme que sur le site en ligne).")
        if self.sans_local and not self.relais:
            raise CommandError("--sans-local n'a de sens qu'avec --relais.")
        choix = opts.get("broker")
        self.brokers = [b for b in settings.MQTT_BROKERS if not choix or b["nom"] in choix]
        if not self.brokers:
            raise CommandError(f"Aucun broker : {choix}. Disponibles : "
                               f"{[b['nom'] for b in settings.MQTT_BROKERS]}")

        self.anti_doublon = AntiDoublon()
        self.connectes, self.compteurs, self.pings, self.clients = set(), {}, {}, {}
        self.ecrire(f"Brokers : {', '.join(b['libelle'] for b in self.brokers)}"
                    + (f" | pont vers {self.relais}" if self.relais else ""))
        for b in self.brokers:
            client = self.creer_client(b)
            self.clients[b["nom"]] = client
            services.maj_etat_broker(b, connecte=False, erreur="connexion en cours")
            client.connect_async(b["hote"], b["port"], keepalive=60)   # n'attend pas : multi-brokers
            client.loop_start()

        tic = 0
        try:
            while True:
                time.sleep(1)
                tic += 1
                close_old_connections()
                if tic % 15 == 0:
                    self.pinger()
                if self.relais and tic % 3 == 0:
                    self.relayer_commandes_led()
                if self.relais and tic % 15 == 2:
                    self.envoyer_etat_brokers()
        except KeyboardInterrupt:
            self.ecrire("Arret du subscriber.")
        finally:
            for b in self.brokers:
                self.clients[b["nom"]].loop_stop()
                self.clients[b["nom"]].disconnect()
                services.maj_etat_broker(b, connecte=False, erreur="subscriber arrete")
