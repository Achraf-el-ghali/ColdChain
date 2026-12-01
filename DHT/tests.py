"""
Tests automatiques du projet Cold Chain :  python manage.py test

Aucun vrai message n'est envoye : Telegram est remplace par une fonction
factice (mock) et les e-mails restent en memoire (mail.outbox).
"""
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from . import services
from .management.commands.mqtt_subscriber import AntiDoublon, convertir, enregistrer_message
from .services import mqtt_publier as mqtt_publier_reel   # avant tout mock
from .models import (CommandeLed, Commentaire, Configuration, Dht11, EtatBroker, Incident,
                     Notification, Operateur)

User = get_user_model()

SANS_CONTACTS = dict(TELEGRAM_TOKEN="jeton-de-test", TELEGRAM_CHAT_ID="", ALERT_EMAIL_TO="",
                     SITE_URL="", TELEGRAM_WEBHOOK_SECRET="secret-test")


@override_settings(**SANS_CONTACTS)
class BaseColdChain(TestCase):
    def setUp(self):
        patcher = mock.patch("DHT.services.envoyer_telegram")
        self.telegram = patcher.start()
        self.addCleanup(patcher.stop)
        patcher_mqtt = mock.patch("DHT.services.mqtt_publier")   # pas de vrai broker
        self.mqtt = patcher_mqtt.start()
        self.addCleanup(patcher_mqtt.stop)
        self.conf = Configuration.get()   # plage 2 - 8, seuils 1 / 3 / 5

    def poster(self, temp, hum=50.0, url="/api/post"):
        rep = self.client.post(url, {"temp": temp, "hum": hum}, content_type="application/json")
        self.assertEqual(rep.status_code, 201, rep.content)
        return rep.json()

    def operateur(self, username, niveau, chat_id="", email=""):
        user = User.objects.create_user(username, email=email, password="Mdp-de-test-123",
                                        first_name="Op", last_name=str(niveau))
        Operateur.objects.create(user=user, niveau=niveau, telegram_chat_id=chat_id)
        return user

    def chats_telegram(self):
        return [c.args[0] for c in self.telegram.call_args_list]


class AlgorithmeDuProfesseurTests(BaseColdChain):
    def test_tableau_du_professeur(self):
        """5, 10, 4, 9 °C -> incident 0,1,0,1 et compteur 0,1,0,1 (tableau au tableau)."""
        reponses = [self.poster(t) for t in (5, 10, 4, 9)]
        self.assertEqual([r["incident"] for r in reponses], [False, True, False, True])
        self.assertEqual([r["compteur"] for r in reponses], [0, 1, 0, 1])
        self.assertEqual([r["op1"] for r in reponses], [False, True, False, True])
        self.assertEqual([r["op2"] for r in reponses], [False] * 4)
        self.assertEqual(Incident.objects.count(), 2)

    def test_bornes_incluses(self):
        """2 <= T <= 8 -> normal (bornes incluses)."""
        self.assertFalse(self.poster(2.0)["incident"])
        self.assertFalse(self.poster(8.0)["incident"])
        self.assertTrue(self.poster(8.1)["incident"])
        self.assertTrue(self.poster(1.9)["incident"])

    def test_compteur_et_escalade(self):
        """compteur++ tant que l'incident dure ; op1 a 1, op2 a 3, op3 a 5."""
        reponses = [self.poster(12) for _ in range(6)]
        self.assertEqual([r["compteur"] for r in reponses], [1, 2, 3, 4, 5, 6])
        self.assertEqual([r["op2"] for r in reponses], [False, False, True, True, True, True])
        self.assertEqual([r["op3"] for r in reponses], [False] * 4 + [True, True])
        inc = Incident.objects.get()
        self.assertEqual((inc.niveau, inc.nb_mesures, inc.compteur_max), (3, 6, 6))
        self.assertTrue(inc.est_ouvert)

    def test_temperature_absente_ne_cree_pas_incident(self):
        rep = self.client.post("/api/post", {"temp": None, "hum": 40},
                               content_type="application/json")
        self.assertEqual(rep.status_code, 201)
        self.assertFalse(rep.json()["incident"])


class EscaladeEtNotificationsTests(BaseColdChain):
    def setUp(self):
        super().setUp()
        self.op1 = self.operateur("op1", 1, chat_id="111", email="op1@test.ma")
        self.op2 = self.operateur("op2", 2, chat_id="222")
        self.op3 = self.operateur("op3", 3, chat_id="333")

    def test_chaque_operateur_prevenu_une_seule_fois(self):
        for _ in range(7):
            self.poster(11)
        self.assertEqual(self.chats_telegram(), ["111", "222", "333"])
        self.assertEqual(len(mail.outbox), 1)                  # e-mail de l'op1
        self.assertIn("niveau 1", mail.outbox[0].subject)

    def test_retour_a_la_normale(self):
        for t in (11, 11, 11, 5):
            self.poster(t)
        inc = Incident.objects.get()
        self.assertFalse(inc.est_ouvert)
        self.assertEqual(inc.niveau, 2)
        # alertes op1, op2 puis "retour a la normale" pour op1 et op2
        self.assertEqual(self.chats_telegram(), ["111", "222", "111", "222"])
        self.assertTrue(Notification.objects.filter(type="retour_normal").exists())

    def test_escalade_arretee_apres_accuse(self):
        self.poster(11)                                        # op1 prevenu
        services.accuser_reception(Incident.objects.get(), self.op1)
        self.telegram.reset_mock()
        for _ in range(5):
            self.poster(11)
        self.assertNotIn("222", self.chats_telegram())          # pas d'escalade
        self.assertEqual(Incident.objects.get().niveau, 3)     # niveau tout de meme suivi

    def test_erreur_telegram_ne_bloque_pas_l_esp(self):
        self.telegram.side_effect = RuntimeError("Telegram en panne")
        rep = self.poster(11)
        self.assertTrue(rep["incident"])
        self.assertTrue(Notification.objects.filter(canal="telegram", succes=False).exists())

    def test_notifications_desactivees(self):
        self.conf.notifications_actives = False
        self.conf.save()
        self.poster(11)
        self.telegram.assert_not_called()
        self.assertTrue(Notification.objects.filter(canal="console").exists())


class ContactParDefautTests(BaseColdChain):
    @override_settings(TELEGRAM_CHAT_ID="999", ALERT_EMAIL_TO="defaut@test.ma")
    def test_contact_du_env_si_aucun_operateur(self):
        self.poster(11)
        self.assertEqual(self.chats_telegram(), ["999"])
        self.assertEqual(mail.outbox[0].to, ["defaut@test.ma"])


class AccuseEtCommentairesTests(BaseColdChain):
    def setUp(self):
        super().setUp()
        self.op1 = self.operateur("op1", 1)
        self.poster(11)
        self.inc = Incident.objects.get()

    def test_accuse_une_seule_fois(self):
        self.client.force_login(self.op1)
        url = f"/api/incidents/{self.inc.pk}/accuser/"
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 409)
        self.inc.refresh_from_db()
        self.assertEqual(self.inc.accuse_par, self.op1)

    def test_accuse_refuse_si_non_connecte_ou_non_operateur(self):
        url = f"/api/incidents/{self.inc.pk}/accuser/"
        self.assertEqual(self.client.post(url).status_code, 401)
        self.client.force_login(User.objects.create_user("visiteur", password="x"))
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_page_journal_accuse_et_commentaire(self):
        self.client.force_login(self.op1)
        url = f"/journal/{self.inc.pk}/"
        self.assertRedirects(self.client.post(url, {"action": "accuser"}), url)
        self.assertRedirects(self.client.post(url, {"action": "commenter",
                                                    "texte": "Porte du frigo refermée"}), url)
        page = self.client.get(url)
        self.assertContains(page, "Porte du frigo refermée")
        self.assertContains(page, "Pris en charge")
        self.assertEqual(Commentaire.objects.count(), 1)

    def test_commentaire_vide_refuse(self):
        self.client.force_login(self.op1)
        rep = self.client.post(f"/api/incidents/{self.inc.pk}/commentaires/", {"texte": "  "},
                               content_type="application/json")
        self.assertEqual(rep.status_code, 400)


class HorsLigneTests(BaseColdChain):
    def test_alerte_hors_ligne_une_seule_fois_puis_retour(self):
        self.operateur("op1", 1, chat_id="111")
        self.poster(5)
        Dht11.objects.update(dt=timezone.now() - timedelta(seconds=600))
        self.assertTrue(services.verifier_hors_ligne())
        self.assertFalse(services.verifier_hors_ligne())       # pas de doublon
        self.poster(5)                                         # le capteur revient
        types = list(Notification.objects.values_list("type", flat=True))
        self.assertIn("hors_ligne", types)
        self.assertIn("en_ligne", types)

    def test_pas_d_alerte_si_capteur_recent(self):
        self.poster(5)
        self.assertFalse(services.verifier_hors_ligne())


class TelegramWebhookTests(BaseColdChain):
    def setUp(self):
        super().setUp()
        self.op1 = self.operateur("op1", 1, chat_id="111")
        self.poster(11)
        self.inc = Incident.objects.get()

    def appel(self, update, secret="secret-test"):
        with mock.patch("DHT.views._repondre_telegram") as repondre:
            rep = self.client.post("/telegram/webhook/", json.dumps(update),
                                   content_type="application/json",
                                   HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret)
        return rep, repondre

    def test_secret_obligatoire(self):
        rep, _ = self.appel({}, secret="faux")
        self.assertEqual(rep.status_code, 403)

    def test_bouton_j_ai_vu(self):
        cb = {"callback_query": {"id": "1", "from": {"id": 111}, "data": f"ack:{self.inc.pk}"}}
        rep, repondre = self.appel(cb)
        self.assertEqual(rep.status_code, 200)
        self.inc.refresh_from_db()
        self.assertEqual(self.inc.accuse_par, self.op1)
        self.assertIn("accusé de réception enregistré", repondre.call_args.kwargs["text"])

    def test_chat_inconnu(self):
        texte = services.accuse_depuis_telegram("555", f"ack:{self.inc.pk}")
        self.assertIn("introuvable", texte)
        self.assertIsNone(Incident.objects.get().accuse_le)

    def test_start_donne_le_chat_id(self):
        _, repondre = self.appel({"message": {"text": "/start", "chat": {"id": 777}}})
        self.assertIn("777", repondre.call_args.kwargs["text"])


class PagesEtApiTests(BaseColdChain):
    def test_routes_du_tp_inchangees(self):
        self.poster(5, url="/api/post")
        self.poster(6, url="/api/add/")
        data = self.client.get("/api/get").json()["data"]
        self.assertEqual([m["temp"] for m in data], [5.0, 6.0])
        self.assertEqual(self.client.get("/api/add/").status_code, 405)
        self.assertEqual(self.client.post("/api/post", {"temp": "abc"},
                                          content_type="application/json").status_code, 400)

    def test_les_variables_ne_sont_pas_modifiables_par_le_client(self):
        rep = self.client.post("/api/post", {"temp": 5, "hum": 50, "incident": True,
                                             "compteur": 99}, content_type="application/json")
        self.assertEqual((rep.json()["incident"], rep.json()["compteur"]), (False, 0))

    def test_pages(self):
        self.poster(11)
        inc = Incident.objects.get()
        for url in ("/classique/", "/api/dashboard/", "/journal/", f"/journal/{inc.pk}/", "/connexion/",
                    "/journal/?statut=ouverts"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_api_etat(self):
        for t in (5, 11):
            self.poster(t)
        etat = self.client.get("/api/etat/").json()
        self.assertEqual(etat["derniere"]["temp"], 11.0)
        self.assertEqual(etat["incident"]["niveau"], 1)
        self.assertTrue(etat["capteur"]["en_ligne"])
        self.assertEqual(etat["stats_24h"]["conformite_pct"], 50.0)
        self.assertEqual(len(etat["mesures"]), 2)

    def test_export_csv(self):
        self.poster(11)
        self.assertEqual(self.client.get("/export/mesures.csv").status_code, 302)  # connexion
        self.client.force_login(self.operateur("op1", 1))
        rep = self.client.get("/export/incidents.csv")
        self.assertEqual(rep.status_code, 200)
        self.assertIn("text/csv", rep["Content-Type"])
        self.assertIn("incident;debut;fin", rep.content.decode("utf-8-sig").splitlines()[0])


class ConfigurationTests(BaseColdChain):
    def test_validation(self):
        self.conf.temp_min, self.conf.temp_max = 8, 2
        with self.assertRaises(ValidationError):
            self.conf.full_clean()
        self.conf.temp_min, self.conf.temp_max = 2, 8
        self.conf.seuil_op1, self.conf.seuil_op2, self.conf.seuil_op3 = 3, 2, 5
        with self.assertRaises(ValidationError):
            self.conf.full_clean()

    def test_une_seule_configuration(self):
        Configuration(temp_min=0, temp_max=4).save()
        self.assertEqual(Configuration.objects.count(), 1)
        self.assertEqual(Configuration.get().temp_max, 4)

    def test_nouvelle_plage_appliquee(self):
        self.conf.temp_min, self.conf.temp_max = -50, 25
        self.conf.save()
        self.assertFalse(self.poster(25)["incident"])
        self.assertTrue(self.poster(30)["incident"])


class MqttTests(BaseColdChain):
    def test_formats_acceptes(self):
        self.assertEqual(convertir(b'{"temp": 5.5, "hum": 40}'), {"temp": 5.5, "hum": 40})
        self.assertEqual(convertir(b'{"temperature": 25, "humidity": 40}'),
                         {"temp": 25, "hum": 40})

    def test_message_mqtt_enregistre_comme_http(self):
        m = enregistrer_message("coldchain/esp8266-001/mesure", b'{"temp": 12, "hum": 50}')
        self.assertTrue(m.incident)
        self.assertEqual(m.compteur, 1)
        with self.assertRaises(ValueError):
            enregistrer_message("coldchain/x/mesure", b'{"temp": "chaud"}')


class LedMqttTests(BaseColdChain):
    def test_bouton_led_publie_sur_le_topic_du_tp(self):
        rep = self.client.post("/api/led/", {"etat": "ON"}, content_type="application/json")
        self.assertEqual(rep.status_code, 200)
        self.mqtt.assert_called_once_with("devices/esp8266-001/cmd/led", "ON", source="dashboard")
        self.assertTrue(CommandeLed.objects.get().envoyee)

    def test_routes_du_tp_mqtt(self):
        self.assertEqual(self.client.get("/api/led/?cmd=OFF").json()["cmd"], "OFF")
        self.assertEqual(self.client.get("/api/led/on/").json()["cmd"], "ON")
        self.assertEqual(self.client.get("/api/led/off/").json()["status"], "ok")
        self.assertEqual(self.client.get("/api/led/?cmd=BLEU").status_code, 400)
        self.assertEqual(self.client.get("/api/dashboard/").status_code, 200)

    def test_broker_injoignable(self):
        self.mqtt.side_effect = services.MqttIndisponible("broker injoignable")
        rep = self.client.post("/api/led/", {"etat": "ON"}, content_type="application/json")
        self.assertEqual(rep.status_code, 503)
        self.assertIn("Mosquitto", rep.json()["erreur"])
        self.assertFalse(CommandeLed.objects.get().envoyee)

    @override_settings(LED_CONNEXION_REQUISE=True)
    def test_connexion_requise(self):
        self.assertEqual(self.client.get("/api/led/on/").status_code, 403)
        self.mqtt.assert_not_called()

    def test_led_automatique_pendant_un_incident(self):
        for t in (5, 11, 11, 5):
            self.poster(t)
        commandes = list(CommandeLed.objects.order_by("cree_le")
                         .values_list("commande", "source"))
        self.assertEqual(commandes, [("ON", "auto"), ("OFF", "auto")])

    def test_led_automatique_desactivable(self):
        self.conf.led_alarme_auto = False
        self.conf.save()
        self.poster(11)
        self.mqtt.assert_not_called()

    def test_confirmation_par_la_carte(self):
        self.client.get("/api/led/on/")
        services.confirmer_etat_led("esp8266-001", "on")
        self.assertTrue(self.client.get("/api/led/etat/").json()["confirmee"])


class ArchivageTests(BaseColdChain):
    def setUp(self):
        super().setUp()
        self.op1 = self.operateur("op1", 1)
        self.client.force_login(self.op1)
        self.poster(11)
        self.inc = Incident.objects.get()

    def test_incident_en_cours_non_archivable(self):
        rep = self.client.post(f"/api/incidents/{self.inc.pk}/archiver/")
        self.assertEqual(rep.status_code, 409)

    def test_archiver_puis_historique(self):
        self.poster(5)                                         # l'incident se termine
        url = f"/journal/{self.inc.pk}/"
        self.assertRedirects(self.client.post(url, {"action": "archiver"}), url)
        self.inc.refresh_from_db()
        self.assertTrue(self.inc.archive)
        self.assertEqual(self.inc.archive_par, self.op1)
        self.assertNotContains(self.client.get("/journal/"), f"/journal/{self.inc.pk}/")
        self.assertContains(self.client.get("/journal/archives/"), f"/journal/{self.inc.pk}/")
        self.assertContains(self.client.get(url), "Incident archivé")     # chronologie
        self.client.post(url, {"action": "desarchiver"})
        self.inc.refresh_from_db()
        self.assertFalse(self.inc.archive)

    def test_archiver_tous_les_termines(self):
        self.poster(5)
        self.poster(12)                                        # 2e incident, en cours
        self.assertRedirects(self.client.post("/journal/archiver-termines/"), "/journal/")
        self.assertEqual(list(Incident.objects.filter(archive=True)
                              .values_list("pk", flat=True)), [self.inc.pk])


LOCAL = {"nom": "local", "libelle": "Mosquitto (PC)", "hote": "127.0.0.1", "port": 1883,
         "tls": False, "utilisateur": None, "mot_de_passe": None, "prefixe": ""}
PUBLIC = {"nom": "public", "libelle": "HiveMQ public", "hote": "broker.hivemq.com", "port": 1883,
          "tls": False, "utilisateur": None, "mot_de_passe": None, "prefixe": "coldchain-test"}


@override_settings(MQTT_BROKERS=[LOCAL, PUBLIC])
class MultiBrokersTests(BaseColdChain):
    def test_publication_sur_tous_les_brokers(self):
        with mock.patch("DHT.services._publier_sur") as publier:
            resultats = mqtt_publier_reel("devices/esp8266-001/cmd/led", "ON")
        self.assertEqual([c.args[0]["nom"] for c in publier.call_args_list], ["local", "public"])
        self.assertEqual(resultats, [("local", True, ""), ("public", True, "")])

    def test_un_broker_en_panne_n_arrete_pas_les_autres(self):
        def publier(broker, topic, message, source="django"):
            if broker["nom"] == "local":
                raise services.MqttIndisponible("Mosquitto arrete")
        with mock.patch("DHT.services._publier_sur", side_effect=publier):
            resultats = mqtt_publier_reel("devices/esp8266-001/cmd/led", "ON")
        self.assertEqual([(n, ok) for n, ok, _ in resultats], [("local", False), ("public", True)])

    def test_tous_les_brokers_en_panne(self):
        with mock.patch("DHT.services._publier_sur",
                        side_effect=services.MqttIndisponible("injoignable")):
            with self.assertRaises(services.MqttIndisponible):
                mqtt_publier_reel("devices/esp8266-001/cmd/led", "ON")

    def test_prefixe_des_topics(self):
        self.assertEqual(services.topic_broker(PUBLIC, "sensors/esp8266-001/dht11"),
                         "coldchain-test/sensors/esp8266-001/dht11")
        self.assertEqual(services.topic_sans_prefixe(PUBLIC, "coldchain-test/sensors/x/dht11"),
                         "sensors/x/dht11")
        self.assertEqual(services.topic_broker(LOCAL, "sensors/x/dht11"), "sensors/x/dht11")

    def test_anti_doublon_entre_brokers(self):
        ad = AntiDoublon()
        self.assertIsNone(ad.deja_vu("esp8266-001", b'{"temperature": 5}', "local"))
        self.assertEqual(ad.deja_vu("esp8266-001", b'{"temperature": 5}', "public"), "local")
        self.assertIsNone(ad.deja_vu("esp8266-001", b'{"temperature": 6}', "public"))


@override_settings(MQTT_ACTIF=False, PONT_TOKEN="jeton-pont")
class PontPythonAnywhereTests(BaseColdChain):
    def test_led_en_attente_du_pont_sur_le_site_en_ligne(self):
        rep = self.client.post("/api/led/", {"etat": "ON"}, content_type="application/json")
        self.assertEqual(rep.status_code, 202)
        self.mqtt.assert_not_called()                  # pas de MQTT sur PythonAnywhere
        self.assertTrue(self.client.get("/api/led/etat/").json()["en_attente"])

    def test_le_pont_recupere_et_confirme_la_commande(self):
        self.client.post("/api/led/", {"etat": "OFF"}, content_type="application/json")
        self.assertEqual(self.client.get("/api/pont/commandes/").status_code, 403)   # sans jeton
        entete = {"HTTP_X_PONT_TOKEN": "jeton-pont"}
        cmds = self.client.get("/api/pont/commandes/", **entete).json()["commandes"]
        self.assertEqual([c["commande"] for c in cmds], ["OFF"])
        url = f"/api/pont/commandes/{cmds[0]['id']}/relayee/"
        rep = self.client.post(url, {"brokers": "local OK, public OK"},
                               content_type="application/json", **entete)
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(self.client.get("/api/pont/commandes/", **entete).json()["commandes"], [])
        etat = self.client.get("/api/led/etat/").json()
        self.assertTrue(etat["relayee"])
        self.assertIn("public OK", etat["brokers"])

    def test_le_pont_envoie_l_etat_des_brokers(self):
        donnees = {"brokers": [{"nom": "local", "libelle": "Mosquitto (PC)", "hote": "127.0.0.1",
                                "port": 1883, "connecte": True, "nb_messages": 42,
                                "latence_ms": 3.5, "derniere_activite": timezone.now().isoformat()}]}
        rep = self.client.post("/api/pont/brokers/", donnees, content_type="application/json",
                               HTTP_X_PONT_TOKEN="jeton-pont")
        self.assertEqual(rep.json()["brokers_mis_a_jour"], 1)
        brokers = self.client.get("/api/brokers/").json()["brokers"]
        self.assertEqual((brokers[0]["nom"], brokers[0]["nb_messages"], brokers[0]["connecte"]),
                         ("local", 42, True))
        self.assertEqual(self.client.get("/api/etat/").json()["brokers"][0]["latence_ms"], 3.5)

    @override_settings(PONT_TOKEN="")
    def test_pont_desactive_sans_jeton_configure(self):
        rep = self.client.get("/api/pont/commandes/", HTTP_X_PONT_TOKEN="")
        self.assertEqual(rep.status_code, 403)


def creer_serie(valeurs, pas_min=1.0):
    """Cree des mesures espacees de `pas_min` minutes (sans passer par l'API)."""
    debut = timezone.now() - timedelta(minutes=pas_min * len(valeurs))
    mesures = []
    for i, v in enumerate(valeurs):
        m = Dht11.objects.create(temp=v, hum=50)
        Dht11.objects.filter(pk=m.pk).update(dt=debut + timedelta(minutes=pas_min * i))
        m.refresh_from_db()
        mesures.append(m)
    return mesures


class IAPredictiveTests(BaseColdChain):
    def test_prevision_de_depassement(self):
        creer_serie([3.0, 3.4, 3.8, 4.2, 4.6, 5.0, 5.4, 5.8, 6.2, 6.6])   # +0,4 °C/min
        p = services.analyser_tendance()
        self.assertEqual(p["tendance"], "hausse")
        self.assertAlmostEqual(p["pente_c_par_min"], 0.4, places=2)
        self.assertGreater(p["r2"], 0.99)
        self.assertTrue(p["fiable"])
        self.assertEqual(p["seuil_vise"], "max")
        self.assertAlmostEqual(p["prevision_min"], 3.5, places=1)        # (8 - 6,6) / 0,4

    def test_alerte_predictive_une_seule_fois_par_episode(self):
        self.operateur("op1", 1, chat_id="111")
        mesures = creer_serie([3.0, 3.4, 3.8, 4.2, 4.6, 5.0, 5.4, 5.8, 6.2, 6.6])
        services.verifier_prevision(mesures[-1])
        services.verifier_prevision(mesures[-1])
        self.assertEqual(Notification.objects.filter(type="prevision").count(), 1)
        self.assertIn("Alerte prédictive", Notification.objects.get(type="prevision").message)
        # la temperature se stabilise : l'alerte se rearme
        stable = creer_serie([5.0] * 12)
        services.verifier_prevision(stable[-1])
        self.assertIsNone(Configuration.get().prevision_signalee_le)

    def test_pas_de_prevision_si_stable(self):
        creer_serie([5.0, 5.1, 5.0, 4.9, 5.0, 5.1, 5.0, 4.9, 5.0, 5.0])
        p = services.analyser_tendance()
        self.assertEqual(p["tendance"], "stable")
        self.assertIsNone(p["prevision_min"])

    def test_detection_d_anomalie(self):
        creer_serie([5.0, 5.1, 5.0, 5.1, 5.0, 5.1, 15.0])
        p = services.analyser_tendance()
        self.assertTrue(p["anomalie"])
        self.assertIn("saut", p["anomalie_texte"])

    def test_alerte_predictive_desactivable(self):
        self.conf.alerte_predictive_min = 0
        self.conf.save()
        mesures = creer_serie([3.0, 3.4, 3.8, 4.2, 4.6, 5.0, 5.4, 5.8, 6.2, 6.6])
        self.assertEqual(services.verifier_prevision(mesures[-1]), {})

    def test_mkt(self):
        self.assertEqual(services.mkt([5.0, 5.0, 5.0]), 5.0)
        self.assertGreater(services.mkt([0.0, 10.0]), 5.0)   # les pics de chaleur pesent plus
        self.assertIsNone(services.mkt([]))
        creer_serie([4.0, 6.0])
        self.assertIsNotNone(self.client.get("/api/stats/").json()["mkt"])


class JumeauNumeriqueTests(BaseColdChain):
    def test_synchronise_puis_ecart(self):
        self.assertFalse(services.jumeau()["synchronise"])
        self.client.get("/api/led/on/")
        services.maj_jumeau("esp8266-001", led_rapportee="ON", statut="online")
        j = self.client.get("/api/jumeau/").json()
        self.assertTrue(j["synchronise"])
        self.assertEqual(j["rapporte"]["statut"], "online")
        self.client.get("/api/led/off/")
        j = self.client.get("/api/jumeau/").json()
        self.assertEqual(j["delta"]["led"], {"desire": "OFF", "rapporte": "ON"})

    @override_settings(PONT_TOKEN="jeton-pont")
    def test_le_pont_transmet_le_jumeau(self):
        self.client.post("/api/pont/brokers/", {"brokers": [], "cartes": [
            {"carte": "esp8266-001", "statut": "offline", "led_rapportee": "OFF"}]},
            content_type="application/json", HTTP_X_PONT_TOKEN="jeton-pont")
        self.assertEqual(services.jumeau()["rapporte"]["statut"], "offline")


class ObservabiliteEtPwaTests(BaseColdChain):
    def test_metriques_prometheus(self):
        self.poster(11)
        rep = self.client.get("/metrics")
        self.assertEqual(rep.status_code, 200)
        texte = rep.content.decode()
        self.assertIn("# TYPE coldchain_temperature_celsius gauge", texte)
        self.assertIn("coldchain_temperature_celsius 11.0", texte)
        self.assertIn("coldchain_incident_ouvert 1.0", texte)

    def test_pwa(self):
        manifeste = self.client.get("/manifest.webmanifest").json()
        self.assertEqual(manifeste["display"], "standalone")
        self.assertIn("javascript", self.client.get("/sw.js")["Content-Type"])
        self.assertIn("svg", self.client.get("/icone.svg")["Content-Type"])
        self.assertContains(self.client.get("/classique/"), 'rel="manifest"')

    def test_proprietes_mqtt5(self):
        props = services.proprietes_mqtt5("dashboard", 300)
        self.assertEqual(props.MessageExpiryInterval, 300)
        self.assertIn(("source", "dashboard"), props.UserProperty)

    def test_etat_contient_les_nouveautes(self):
        etat = self.client.get("/api/etat/").json()
        for cle in ("prevision", "jumeau", "brokers"):
            self.assertIn(cle, etat)
        self.assertIn("mkt", etat["stats_24h"])


class IASerieContinueTests(BaseColdChain):
    def test_les_anciennes_mesures_ne_faussent_pas_la_prevision(self):
        ancienne = creer_serie([7.2, 25.0, 3.0])                 # vieille session
        Dht11.objects.filter(pk__in=[m.pk for m in ancienne]).update(
            dt=timezone.now() - timedelta(hours=3))
        creer_serie([4.0, 4.4, 4.8, 5.2, 5.6, 6.0, 6.4, 6.8, 7.2], pas_min=0.05)  # toutes les 3 s
        p = services.analyser_tendance()
        self.assertEqual(p["n"], 9)                                  # seulement la serie recente
        self.assertTrue(p["fiable"])
        self.assertLess(p["prevision_min"], 1)


class RolesDesOperateursTests(BaseColdChain):
    """Etape 1 du TP : affichage conditionnel des operateurs selon le niveau."""

    def setUp(self):
        super().setUp()
        self.op1 = self.operateur("op1", 1)
        self.op2 = self.operateur("op2", 2)
        self.op3 = self.operateur("op3", 3)
        self.poster(11)                                 # incident niveau 1 (compteur 1)
        self.inc = Incident.objects.get()

    def test_op2_ne_peut_pas_agir_au_niveau_1(self):
        self.client.force_login(self.op2)
        rep = self.client.post(f"/api/incidents/{self.inc.pk}/accuser/")
        self.assertEqual(rep.status_code, 403)
        self.assertIn("niveau 2", rep.json()["erreur"])
        rep = self.client.post(f"/api/incidents/{self.inc.pk}/commentaires/", {"texte": "x"},
                               content_type="application/json")
        self.assertEqual(rep.status_code, 403)
        page = self.client.get(f"/journal/{self.inc.pk}/")
        self.assertContains(page, "pas encore votre niveau")

    def test_op2_peut_agir_au_niveau_severe(self):
        self.poster(11)
        self.poster(11)                                 # compteur 3 -> niveau 2
        self.client.force_login(self.op2)
        rep = self.client.post(f"/api/incidents/{self.inc.pk}/commentaires/",
                               {"texte": "Je vérifie le frigo"}, content_type="application/json")
        self.assertEqual(rep.status_code, 201)
        self.assertEqual(self.client.post(f"/api/incidents/{self.inc.pk}/accuser/").status_code,
                         200)

    def test_op3_attend_le_niveau_critique(self):
        self.client.force_login(self.op3)
        self.assertFalse(services.peut_agir_sur(self.op3, self.inc))
        for _ in range(4):
            self.poster(11)                             # compteur 5 -> critique
        self.inc.refresh_from_db()
        self.assertTrue(services.peut_agir_sur(self.op3, self.inc))

    def test_plusieurs_commentaires_et_seulement_les_siens(self):
        self.client.force_login(self.op1)
        url = f"/api/incidents/{self.inc.pk}/commentaires/"
        for texte in ("Porte ouverte", "Porte refermée à 7 h 20", "Température en baisse"):
            self.assertEqual(self.client.post(url, {"texte": texte},
                                              content_type="application/json").status_code, 201)
        self.assertEqual(Commentaire.objects.filter(auteur=self.op1).count(), 3)
        com = Commentaire.objects.first()
        # op2 (meme connecte) ne peut ni modifier ni supprimer le commentaire de op1
        self.client.force_login(self.op2)
        self.assertEqual(self.client.patch(f"/api/commentaires/{com.pk}/", {"texte": "pirate"},
                                           content_type="application/json").status_code, 403)
        self.assertEqual(self.client.delete(f"/api/commentaires/{com.pk}/").status_code, 403)
        # op1 modifie puis supprime le sien
        self.client.force_login(self.op1)
        rep = self.client.patch(f"/api/commentaires/{com.pk}/", {"texte": "Porte ouverte (corrigé)"},
                                content_type="application/json")
        self.assertEqual(rep.json()["texte"], "Porte ouverte (corrigé)")
        com.refresh_from_db()
        self.assertIsNotNone(com.modifie_le)
        self.assertEqual(self.client.delete(f"/api/commentaires/{com.pk}/").status_code, 204)
        self.assertEqual(Commentaire.objects.count(), 2)

    def test_page_modifier_son_commentaire(self):
        self.client.force_login(self.op1)
        url = f"/journal/{self.inc.pk}/"
        self.client.post(url, {"action": "commenter", "texte": "Premier"})
        com = Commentaire.objects.get()
        self.client.post(url, {"action": "modifier_commentaire", "commentaire_id": com.pk,
                               "texte": "Premier (modifié)"})
        com.refresh_from_db()
        self.assertEqual(com.texte, "Premier (modifié)")
        self.client.force_login(self.op2)
        self.client.post(url, {"action": "supprimer_commentaire", "commentaire_id": com.pk})
        self.assertTrue(Commentaire.objects.filter(pk=com.pk).exists())   # refuse

    def test_un_seul_accuse_par_incident_meme_avec_plusieurs_operateurs(self):
        for _ in range(4):
            self.poster(11)                             # niveau critique : tous peuvent agir
        self.client.force_login(self.op3)
        self.assertEqual(self.client.post(f"/api/incidents/{self.inc.pk}/accuser/").status_code,
                         200)
        self.client.force_login(self.op1)
        self.assertEqual(self.client.post(f"/api/incidents/{self.inc.pk}/accuser/").status_code,
                         409)

    def test_operateurs_affiches_selon_le_niveau(self):
        ops = services.operateurs_par_niveau(self.inc)
        self.assertEqual([o["sollicite"] for o in ops], [True, False, False])
        etat = self.client.get("/api/etat/").json()
        self.assertEqual(etat["operateurs"][0]["noms"], ["Op 1"])

    def test_telegram_refuse_si_niveau_insuffisant(self):
        Operateur.objects.filter(user=self.op2).update(telegram_chat_id="222")
        texte = services.accuse_depuis_telegram("222", f"ack:{self.inc.pk}")
        self.assertIn("niveau 2", texte)
        self.assertIsNone(Incident.objects.get().accuse_le)


class GrapheIncidentsTests(BaseColdChain):
    def test_incidents_par_jour(self):
        for t in (11, 5, 12, 12, 12, 5):
            self.poster(t)
        jours = self.client.get("/api/stats/incidents/?jours=7").json()["jours"]
        self.assertEqual(len(jours), 7)
        aujourd_hui = jours[-1]
        self.assertEqual(aujourd_hui["nb"], 2)
        self.assertEqual(aujourd_hui["niveau_max"], 2)


class FrontAngularTests(BaseColdChain):
    """API utilisee par le front Angular (frontend/, servi sur /app/)."""

    def setUp(self):
        super().setUp()
        self.op1 = self.operateur("op1", 1)
        self.op2 = self.operateur("op2", 2)
        self.poster(11)                                  # incident niveau 1
        self.inc = Incident.objects.get()

    def test_racine_redirige_vers_angular(self):
        self.assertRedirects(self.client.get("/"), "/app/", fetch_redirect_response=False)
        rep = self.client.get("/app/journal/3")        # route Angular -> index.html (ou 503)
        self.assertIn(rep.status_code, (200, 503))

    def test_connexion_et_moi(self):
        self.assertFalse(self.client.get("/api/auth/moi/").json()["connecte"])
        rep = self.client.post("/api/auth/connexion/", {"username": "op1", "password": "faux"},
                               content_type="application/json")
        self.assertEqual(rep.status_code, 400)
        rep = self.client.post("/api/auth/connexion/",
                               {"username": "op1", "password": "Mdp-de-test-123"},
                               content_type="application/json")
        self.assertEqual(rep.json()["niveau_operateur"], 1)
        self.assertTrue(self.client.get("/api/auth/moi/").json()["peut_agir"])
        self.client.post("/api/auth/deconnexion/")
        self.assertFalse(self.client.get("/api/auth/moi/").json()["connecte"])

    def test_journal(self):
        d = self.client.get("/api/journal/").json()
        self.assertEqual([i["id"] for i in d["incidents"]], [self.inc.pk])
        self.assertEqual(d["incidents"][0]["nb_commentaires"], 0)
        self.assertEqual(self.client.get("/api/journal/?statut=clos").json()["incidents"], [])

    def test_page_incident_selon_le_niveau(self):
        self.client.force_login(self.op2)
        d = self.client.get(f"/api/incidents/{self.inc.pk}/page/").json()
        self.assertFalse(d["peut_agir_incident"])
        self.assertIn("niveau 2", d["raison_refus"])
        self.assertEqual(len(d["operateurs"]), 3)
        self.client.force_login(self.op1)
        self.client.post(f"/api/incidents/{self.inc.pk}/commentaires/", {"texte": "Porte ouverte"},
                         content_type="application/json")
        d = self.client.get(f"/api/incidents/{self.inc.pk}/page/").json()
        self.assertTrue(d["peut_agir_incident"])
        self.assertTrue(d["commentaires"][0]["modifiable"])
        self.assertEqual(d["commentaires"][0]["niveau"], 1)

    def test_archiver_puis_desarchiver(self):
        self.poster(5)                                   # fin de l'incident
        self.client.force_login(self.op1)
        self.assertEqual(self.client.post("/api/journal/archiver-termines/").json()["archives"], 1)
        self.assertEqual(len(self.client.get("/api/journal/?archives=1").json()["incidents"]), 1)
        self.client.post(f"/api/incidents/{self.inc.pk}/desarchiver/")
        self.inc.refresh_from_db()
        self.assertFalse(self.inc.archive)
