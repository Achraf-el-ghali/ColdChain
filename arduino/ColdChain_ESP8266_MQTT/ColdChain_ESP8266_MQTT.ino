// ColdChain - ESP8266 NodeMCU + DHT11 -> MQTT MULTI-BROKERS -> Django
// Version MQTT (TP "Communication MQTT avec Django et ESP8266 (DHT11 + LED)").
// La version HTTP (site PythonAnywhere) est dans ../ColdChain_ESP8266/.
//
// Carte : NodeMCU 1.0 (ESP-12E Module) - Moniteur serie : 115200 bauds
// Bibliotheques : "DHT sensor library" (Adafruit), "Adafruit Unified Sensor",
//                 "PubSubClient" (Nick O'Leary)
//
// BASCULEMENT AUTOMATIQUE (failover) entre plusieurs brokers :
//   1) Mosquitto sur le PC (principal, reseau local, TP)
//   2) broker public HiveMQ (secours, Internet)          topics prefixes
//   3) HiveMQ Cloud en TLS (si vous le configurez)         identifiants
// Apres 3 echecs, la carte passe au broker suivant ; toutes les 5 min elle
// retente le broker principal.
//
// Topics (identiques au TP, precedes du prefixe du broker s'il y en a un) :
//   publie   sensors/esp8266-001/dht11      {"temperature":5.2,"humidity":55.0,"broker":"local"}
//   s'abonne devices/esp8266-001/cmd/led    "ON" / "OFF"
//   publie   devices/esp8266-001/state/led  etat reel de la LED (confirmation pour Django)
//   publie   devices/esp8266-001/status     "online" ; "offline" automatique si coupure (LWT)
//
// Cote PC : python manage.py runserver 0.0.0.0:8000  et  python manage.py mqtt_subscriber

#include <ESP8266WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <DHT.h>

#define DHTPIN D2           // DATA du DHT11 sur D2 (GPIO4), comme la version HTTP
#define DHTTYPE DHT11
#define LED_PIN LED_BUILTIN // LED integree (D4 / GPIO2), active a l'etat bas

// ====== A MODIFIER ======
const char* WIFI_SSID     = "NOM_DU_WIFI";
const char* WIFI_PASSWORD = "MOT_DE_PASSE";
const char* CARTE         = "esp8266-001";

struct Broker {
  const char* nom;
  const char* hote;
  int port;
  bool tls;
  const char* utilisateur;   // "" si pas d'identifiants
  const char* motDePasse;
  const char* prefixe;       // "" ou ex. "coldchain-achraf" (broker public partage)
};

Broker BROKERS[] = {
  // 1) Mosquitto du PC : IPv4 du PC (ipconfig), PAS 127.0.0.1
  {"local",  "192.168.1.20",      1883, false, "", "", ""},
  // 2) Broker public (secours) : meme prefixe que MQTT_PUBLIC_PREFIXE du .env Django
  {"public", "broker.hivemq.com", 1883, false, "", "", "coldchain-achraf"},
  // 3) HiveMQ Cloud (decommenter et remplir apres creation du compte)
  // {"cloud", "xxxxxxxx.s1.eu.hivemq.cloud", 8883, true, "IDENTIFIANT", "MOT_DE_PASSE", ""},
};
const int NB_BROKERS = sizeof(BROKERS) / sizeof(BROKERS[0]);

// true  = demonstration : une mesure toutes les 10 s
// false = projet final (cahier des charges) : une mesure toutes les 20 min
const bool MODE_DEMO = true;
// ========================

const unsigned long INTERVALLE_MS = MODE_DEMO ? 10000UL : 20UL * 60UL * 1000UL;
const unsigned long RETOUR_PRINCIPAL_MS = 5UL * 60UL * 1000UL;

WiFiClient clientSimple;
WiFiClientSecure clientTls;
PubSubClient mqtt;
DHT dht(DHTPIN, DHTTYPE);

int brokerActuel = 0, echecs = 0;
unsigned long derniereMesure = 0, dernierEssai = 0, connecteDepuis = 0;
bool premiereMesure = true;
String topicMesure, topicLed, topicEtatLed, topicStatus;

String avecPrefixe(const char* topic) {
  const Broker& b = BROKERS[brokerActuel];
  return strlen(b.prefixe) ? String(b.prefixe) + "/" + topic : String(topic);
}

void calculerTopics() {
  topicMesure  = avecPrefixe((String("sensors/") + CARTE + "/dht11").c_str());
  topicLed     = avecPrefixe((String("devices/") + CARTE + "/cmd/led").c_str());
  topicEtatLed = avecPrefixe((String("devices/") + CARTE + "/state/led").c_str());
  topicStatus  = avecPrefixe((String("devices/") + CARTE + "/status").c_str());
}

void connecterWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connexion Wi-Fi a ");
  Serial.print(WIFI_SSID);
  unsigned long debut = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
    if (millis() - debut > 20000) {
      Serial.println("\nWi-Fi introuvable : verifier nom, mot de passe, reseau 2,4 GHz");
      debut = millis();
    }
  }
  Serial.print("\nWi-Fi connecte, IP de l'ESP8266 : ");
  Serial.println(WiFi.localIP());
}

void appliquerLed(const String& etat) {
  digitalWrite(LED_PIN, etat == "ON" ? LOW : HIGH);   // LOW = allumee
  mqtt.publish(topicEtatLed.c_str(), etat.c_str(), true);
  Serial.println("LED " + etat + " (etat publie sur " + topicEtatLed + ")");
}

void messageRecu(char* topic, byte* payload, unsigned int longueur) {
  String message;
  for (unsigned int i = 0; i < longueur; i++) message += (char)payload[i];
  message.trim();
  message.toUpperCase();
  Serial.println("MQTT recu [" + String(topic) + "] : " + message);
  if (String(topic) == topicLed) {
    if (message == "ON" || message == "OFF") appliquerLed(message);
    else Serial.println("Commande inconnue (utiliser ON ou OFF)");
  }
}

void choisirBroker(int index) {
  if (mqtt.connected()) mqtt.disconnect();
  brokerActuel = index;
  echecs = 0;
  const Broker& b = BROKERS[brokerActuel];
  if (b.tls) {
    clientTls.setInsecure();          // TLS sans verification du certificat (TP)
    clientTls.setBufferSizes(1024, 1024);
    mqtt.setClient(clientTls);
  } else {
    mqtt.setClient(clientSimple);
  }
  mqtt.setServer(b.hote, b.port);
  calculerTopics();
  Serial.println(String(">>> Broker ") + b.nom + " : " + b.hote + ":" + b.port + (b.tls ? " (TLS)" : ""));
}

// Connexion sans bloquer la boucle (un essai toutes les 3 s) + basculement
bool connecterMqtt() {
  if (mqtt.connected()) {
    // Sur un broker de secours : on retente regulierement le principal
    if (brokerActuel != 0 && millis() - connecteDepuis > RETOUR_PRINCIPAL_MS) {
      Serial.println("Retour vers le broker principal...");
      choisirBroker(0);
      return false;
    }
    return true;
  }
  if (millis() - dernierEssai < 3000) return false;
  dernierEssai = millis();
  const Broker& b = BROKERS[brokerActuel];
  String clientId = String("ColdChain-") + String(ESP.getChipId(), HEX);
  Serial.print(String("Connexion a ") + b.nom + "... ");
  bool ok = strlen(b.utilisateur)
    ? mqtt.connect(clientId.c_str(), b.utilisateur, b.motDePasse, topicStatus.c_str(), 1, true, "offline")
    : mqtt.connect(clientId.c_str(), topicStatus.c_str(), 1, true, "offline");   // LWT
  if (ok) {
    Serial.println("OK");
    connecteDepuis = millis();
    echecs = 0;
    mqtt.publish(topicStatus.c_str(), "online", true);
    mqtt.subscribe(topicLed.c_str(), 1);
    Serial.println("Abonne a " + topicLed);
    return true;
  }
  echecs++;
  Serial.print("ECHEC (rc=");
  Serial.print(mqtt.state());
  Serial.print(") essai ");
  Serial.println(echecs);
  if (echecs >= 3 && NB_BROKERS > 1) {
    Serial.println("Broker indisponible : BASCULEMENT vers le suivant");
    choisirBroker((brokerActuel + 1) % NB_BROKERS);
  }
  return false;
}

void publierMesure() {
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) {
    Serial.println("Erreur lecture DHT11 (verifier 3V3, GND, DATA sur D2)");
    return;
  }
  // Format exact du TP (temperature, humidity) + le broker utilise
  char json[110];
  snprintf(json, sizeof(json), "{\"temperature\":%.1f,\"humidity\":%.1f,\"broker\":\"%s\"}",
           t, h, BROKERS[brokerActuel].nom);
  bool ok = mqtt.publish(topicMesure.c_str(), json);
  Serial.println("Publie sur " + topicMesure + " : " + String(json) + (ok ? " | OK" : " | ECHEC"));
}

void setup() {
  Serial.begin(115200);
  delay(100);
  Serial.println("\n=== ColdChain ESP8266 + DHT11 (MQTT multi-brokers) ===");
  Serial.println(MODE_DEMO ? "Mode : demonstration (toutes les 10 s)"
                           : "Mode : projet final (toutes les 20 min)");
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, HIGH);   // eteinte au demarrage
  dht.begin();
  connecterWiFi();
  mqtt.setCallback(messageRecu);
  mqtt.setBufferSize(512);
  choisirBroker(0);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Wi-Fi perdu, reconnexion...");
    connecterWiFi();
  }
  if (!connecterMqtt()) return;
  mqtt.loop();   // recoit les commandes LED

  if (premiereMesure || millis() - derniereMesure >= INTERVALLE_MS) {
    premiereMesure = false;
    derniereMesure = millis();
    publierMesure();
  }
}
