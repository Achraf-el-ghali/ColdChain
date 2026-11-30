// ColdChain - ESP8266 NodeMCU + DHT11 -> broker MQTT Mosquitto -> Django
// Version MQTT (TP "Communication MQTT avec Django et ESP8266 (DHT11 + LED)").
// La version HTTP (site PythonAnywhere) est dans ../ColdChain_ESP8266/.
//
// Carte : NodeMCU 1.0 (ESP-12E Module) - Moniteur serie : 115200 bauds
// Bibliotheques : "DHT sensor library" (Adafruit), "Adafruit Unified Sensor",
//                 "PubSubClient" (Nick O'Leary)  -> Croquis > Inclure une bibliotheque > Gerer
//
// Topics (identiques au TP) :
//   publie   sensors/esp8266-001/dht11      {"temperature":5.2,"humidity":55.0}
//   s'abonne devices/esp8266-001/cmd/led    "ON" / "OFF"
// Ajouts :
//   publie   devices/esp8266-001/state/led  etat reel de la LED (confirmation pour Django)
//   publie   devices/esp8266-001/status     "online" ; "offline" automatique si coupure (LWT)
//
// Cote PC : Mosquitto demarre (listener 1883 0.0.0.0), puis
//   python manage.py runserver 0.0.0.0:8000
//   python manage.py mqtt_subscriber

#include <ESP8266WiFi.h>
#include <PubSubClient.h>
#include <DHT.h>

#define DHTPIN D2          // DATA du DHT11 sur D2 (GPIO4), comme la version HTTP
#define DHTTYPE DHT11
#define LED_PIN LED_BUILTIN // LED integree (D4 / GPIO2), active a l'etat bas

// ====== A MODIFIER ======
const char* WIFI_SSID     = "NOM_DU_WIFI";
const char* WIFI_PASSWORD = "MOT_DE_PASSE";
// IPv4 du PC qui fait tourner Mosquitto (ipconfig), PAS 127.0.0.1
const char* MQTT_SERVER   = "192.168.1.20";
const int   MQTT_PORT     = 1883;
const char* CARTE         = "esp8266-001";

// true  = demonstration : une mesure toutes les 10 s
// false = projet final (cahier des charges) : une mesure toutes les 20 min
const bool MODE_DEMO = true;
// ========================

const unsigned long INTERVALLE_MS = MODE_DEMO ? 10000UL : 20UL * 60UL * 1000UL;

String topicMesure, topicLed, topicEtatLed, topicStatus;

WiFiClient espClient;
PubSubClient mqtt(espClient);
DHT dht(DHTPIN, DHTTYPE);
unsigned long derniereMesure = 0, dernierEssaiMqtt = 0;
bool premiereMesure = true;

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

// Applique ON / OFF et renvoie l'etat reel a Django (message retenu)
void appliquerLed(const String& etat) {
  digitalWrite(LED_PIN, etat == "ON" ? LOW : HIGH);   // LOW = allumee
  mqtt.publish(topicEtatLed.c_str(), etat.c_str(), true);
  Serial.println("LED " + etat + " (etat publie sur " + topicEtatLed + ")");
}

// Appelee quand un message arrive sur un topic auquel la carte est abonnee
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

// Reconnexion sans bloquer la boucle (un essai toutes les 3 s)
bool connecterMqtt() {
  if (mqtt.connected()) return true;
  if (millis() - dernierEssaiMqtt < 3000) return false;
  dernierEssaiMqtt = millis();
  String clientId = String("ColdChain-") + String(ESP.getChipId(), HEX);
  Serial.print("Connexion au broker " + String(MQTT_SERVER) + ":" + String(MQTT_PORT) + "... ");
  // LWT : si la carte disparait, le broker publie "offline" a sa place
  if (mqtt.connect(clientId.c_str(), topicStatus.c_str(), 1, true, "offline")) {
    Serial.println("OK");
    mqtt.publish(topicStatus.c_str(), "online", true);
    mqtt.subscribe(topicLed.c_str(), 1);
    Serial.println("Abonne a " + topicLed);
    return true;
  }
  Serial.print("ECHEC (rc=");
  Serial.print(mqtt.state());
  Serial.println(") : Mosquitto demarre ? IP du PC ? pare-feu port 1883 ?");
  return false;
}

void publierMesure() {
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) {
    Serial.println("Erreur lecture DHT11 (verifier 3V3, GND, DATA sur D2)");
    return;
  }
  // Format exact du TP : cles "temperature" et "humidity"
  char json[80];
  snprintf(json, sizeof(json), "{\"temperature\":%.1f,\"humidity\":%.1f}", t, h);
  bool ok = mqtt.publish(topicMesure.c_str(), json);
  Serial.println("Publie sur " + topicMesure + " : " + String(json) + (ok ? " | OK" : " | ECHEC"));
}

void setup() {
  Serial.begin(115200);
  delay(100);
  Serial.println("\n=== ColdChain ESP8266 + DHT11 (MQTT) ===");
  Serial.println(MODE_DEMO ? "Mode : demonstration (toutes les 10 s)"
                           : "Mode : projet final (toutes les 20 min)");
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, HIGH);   // eteinte au demarrage

  topicMesure  = String("sensors/") + CARTE + "/dht11";
  topicLed     = String("devices/") + CARTE + "/cmd/led";
  topicEtatLed = String("devices/") + CARTE + "/state/led";
  topicStatus  = String("devices/") + CARTE + "/status";

  dht.begin();
  connecterWiFi();
  mqtt.setServer(MQTT_SERVER, MQTT_PORT);
  mqtt.setCallback(messageRecu);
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
