# ❄️ Cold Chain — surveillance de la chaîne du froid (ESP8266 + DHT11 + Django)

Un ESP8266 mesure la température et l'humidité (DHT11) et les envoie à une **API REST Django**
(HTTP, ou MQTT via Mosquitto). Le serveur applique la règle de la chaîne du froid
**2 °C ≤ T ≤ 8 °C**, tient un **journal d'incidents**, prévient **3 opérateurs par escalade**
(Telegram + Gmail) et affiche un **tableau de bord animé en temps réel**.

En ligne : **https://achraf.pythonanywhere.com/**

---

## 1. Fonctionnalités

| Domaine | Ce qui est fait |
|---|---|
| Capteur | ESP8266 + DHT11 → `POST /api/post` (ou `/api/add/`) toutes les 10 s (démo) ou **20 min** (projet final) ; LED de la carte allumée si incident |
| Règle du prof | `2 <= T <= 8` → normal, sinon **`incident = 1`** ; **`if (incident) compteur++ else compteur = 0`** |
| Escalade | **op1** (alerte), **op2** (sévère), **op3** (critique) selon le compteur — seuils réglables par l'admin |
| Comptes | 1 **admin** (règle la plage et les seuils, crée les comptes) + **3 opérateurs** (nom, prénom, e-mail, chat_id Telegram) |
| Journal d'incidents | début, fin, **durée**, températures mini/maxi, niveau atteint, **accusé de réception (une seule fois par incident)**, **commentaires** des opérateurs, chronologie, notifications envoyées |
| Archivage / historique | bouton **« Archiver »** (incidents terminés), page **Historique** `/journal/archives/`, « Archiver tous les terminés », sortie des archives |
| LED (actionneur MQTT) | boutons **LED ON / LED OFF** du tableau de bord → topic `devices/esp8266-001/cmd/led` ; LED allumée **automatiquement** pendant un incident ; confirmation par la carte (`devices/esp8266-001/state/led`) |
| Alertes | Telegram (avec bouton **« ✅ J'ai vu »**) + Gmail ; retour à la normale ; prise en charge ; **capteur hors ligne** |
| Tableau de bord | graphes **température**, **humidité** et **incidents par jour** ; jauge animée, compteur et escalade op1/op2/op3, graphique interactif avec la bande 2–8 °C, 5 dernières mesures (colonnes du tableau du prof), conformité 24 h, son d'alarme, notifications animées |
| Exports | journal et mesures en CSV (Excel) |
| **IA prédictive** | régression linéaire sur la série récente : pente °C/min, R², **prévision du dépassement** (« 8 °C dans 4 min »), **alerte avant l'incident**, détection d'**anomalie** du capteur |
| **MKT (pharma)** | *Mean Kinetic Temperature* sur 24 h (norme USP <1079>, ΔH/R = 10 000 K) |
| **Jumeau numérique** | état **désiré** (serveur) / **rapporté** (carte, LWT `online/offline`, état LED) et **écart** — `/api/jumeau/` |
| **MQTT 5** | expiration des commandes LED, propriétés utilisateur (source), **abonnements partagés** `$share/<groupe>/…` (`--groupe`) |
| **Temps réel** | le navigateur s'abonne en **MQTT sur WebSocket** (`wss://`) : badge « ⚡ reçu en direct » |
| **Observabilité** | `/metrics` au format **Prometheus** (Grafana) |
| **PWA** | tableau de bord **installable** sur le téléphone, page hors connexion |
| **Multi-brokers** | **Mosquitto (PC)** + **broker.hivemq.com** (Internet) + **HiveMQ Cloud TLS** (optionnel) écoutés en parallèle, anti-doublon, latence mesurée, **supervision** sur le tableau de bord, **pont** MQTT → PythonAnywhere, **basculement automatique** de l'ESP |
| MQTT | broker **Mosquitto** + `python manage.py mqtt_subscriber` (topics `coldchain/+/mesure` et `sensors/+/dht11` du TP) ; code ESP **MQTT** dans `arduino/ColdChain_ESP8266_MQTT/` |
| Qualité | **76 tests automatiques**, secrets dans `.env`, code commenté en français |

## 2. Structure du projet

```
ColdChain/
├── .env / .env.example        secrets (jamais publiés) / modèle sans valeurs
├── requirements.txt
├── test_alertes.ps1           envoie le tableau du prof (5, 10, 4, 9 °C) + une escalade
├── projet/settings.py         configuration (plage par défaut, MQTT, Telegram, Gmail…)
├── DHT/
│   ├── models.py              Dht11 (+ incident, compteur, op1-3), Configuration, Operateur,
│   │                          Incident, Commentaire, Notification
│   ├── services.py            ★ logique métier : algorithme du prof, escalade, journal, alertes
│   ├── api.py                 API REST (Dlist, Dhtviews + état, incidents, accusé, commentaires)
│   ├── views.py               pages : tableau de bord, journal, connexion, exports, webhook Telegram
│   ├── admin.py               administration (configuration, comptes opérateurs, journal)
│   ├── tests.py               76 tests automatiques
│   ├── templates/             base, dashboard, journal, journal_detail, connexion
│   └── management/commands/   init_coldchain, simuler_capteur, mqtt_subscriber,
│                              verifier_capteur, telegram_webhook
└── arduino/
    ├── ColdChain_ESP8266/ColdChain_ESP8266.ino            version HTTP (PythonAnywhere)
    └── ColdChain_ESP8266_MQTT/ColdChain_ESP8266_MQTT.ino  version MQTT (Mosquitto + LED)
```

## 3. Installation (PC, terminal PyCharm)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env        # puis remplir .env (clé Django, Gmail, Telegram)
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser           # le compte ADMIN
.\.venv\Scripts\python.exe manage.py init_coldchain             # plage 2-8 °C, seuils 1/3/5
.\.venv\Scripts\python.exe manage.py runserver 0.0.0.0:8000
```

Comptes de démonstration (facultatif) : `python manage.py init_coldchain --demo --mot-de-passe "VotreMotDePasse"`
crée `op1`, `op2`, `op3` (niveaux 1, 2, 3).

## 4. Adresses

| Page / API | URL |
|---|---|
| **Front Angular** (interface principale) | `/app/` (la racine `/` y redirige) : `/app/journal`, `/app/historique`, `/app/journal/<n°>`, `/app/connexion` |
| Version Django (gabarits HTML, conservée) | `/classique/` et `/api/dashboard/` (adresse du TP MQTT) |
| Journal des incidents (Django) | `/journal/` — détail : `/journal/<n°>/` (lien des alertes Telegram) |
| Historique (Django) | `/journal/archives/` |
| Connexion opérateurs (Django) | `/connexion/` |
| API du front Angular | `/api/auth/moi/`, `/api/auth/connexion/`, `/api/auth/deconnexion/`, `/api/journal/`, `/api/incidents/<n°>/page/`, `/api/incidents/<n°>/desarchiver/`, `/api/journal/archiver-termines/` |
| Administration | `/admin/` |
| Mesures (GET) — TP | `/api/get` |
| Ajouter une mesure (POST) — ESP | `/api/post` et `/api/add/` (avec le `/` final) |
| État complet (tableau de bord) | `/api/etat/` |
| Statistiques | `/api/stats/?heures=24` |
| Incidents (JSON) | `/api/incidents/`, `/api/incidents/<n°>/` |
| Accusé de réception (POST, connecté) | `/api/incidents/<n°>/accuser/` |
| Commentaire (POST, connecté, à partir de son niveau) | `/api/incidents/<n°>/commentaires/` `{"texte": "..."}` |
| Modifier / supprimer SON commentaire | `PATCH` / `DELETE /api/commentaires/<n°>/` |
| Incidents par jour (graphe) | `/api/stats/incidents/?jours=14` |
| Archiver un incident terminé (POST, connecté) | `/api/incidents/<n°>/archiver/` |
| **LED** (MQTT) | `POST /api/led/` `{"etat": "ON"}` ; comme le TP : `/api/led/?cmd=ON`, `/api/led/on/`, `/api/led/off/` ; état : `/api/led/etat/` |
| Exports Excel (connecté) | `/export/mesures.csv`, `/export/incidents.csv` |

JSON envoyé par l'ESP : `{"temp": 5.4, "hum": 55.2}`.
Réponse **201** : la mesure avec les variables calculées par le serveur :
`{"id": 510, "temp": 11.3, "hum": 52.0, "dt": "...", "incident": true, "compteur": 3, "op1": true, "op2": true, "op3": false}`.

## 4 bis. Front Angular (dossier `frontend/`)

L'interface est une application **Angular 20** (composants autonomes, signaux, sans zone.js)
qui consomme l'API Django REST. Django sert le build sur `/app/` : rien à installer sur
PythonAnywhere, le dossier `frontend/dist/coldchain/` est dans Git.

| Fichier | Rôle |
|---|---|
| `frontend/src/app/api.ts` | appels HTTP, types, session (connexion), notifications |
| `frontend/src/app/app.html` | barre latérale et zone de contenu |
| `frontend/src/app/pages/tableau-de-bord.*` | jauge, indicateurs, graphes (canvas), prévision, LED, brokers |
| `frontend/src/app/pages/journal.ts` | journal et historique, filtres, archivage |
| `frontend/src/app/pages/incident.ts` | détail : opérateurs, chronologie, accusé, commentaires |
| `frontend/src/app/pages/connexion.ts` | connexion (session Django + jeton CSRF) |
| `DHT/api_front.py` | API ajoutée pour Angular + service des fichiers du build |

Développer le front (Node.js 20+) :

```powershell
cd frontend
npm install
npm start            # http://localhost:4200/app/  (Django doit tourner sur le port 8000)
npm run build        # met à jour frontend/dist/coldchain, servi par Django sur /app/
```

## 5. Règle de la chaîne du froid (cahier des charges du professeur)

```
si 2 <= T <= 8 :  incident = 0          sinon : incident = 1
if (incident)     compteur++            else  compteur = 0
op1 = compteur >= seuil_op1 (1)   op2 = compteur >= seuil_op2 (3)   op3 = compteur >= seuil_op3 (5)
```

Tableau du professeur (vérifié par un test automatique et par `test_alertes.ps1`) :

| Temps | Température | incident | compteur | op1 | op2 | op3 |
|---|---|---|---|---|---|---|
| t = 0 | 5 | 0 | 0 | 0 | 0 | 0 |
| t = 20 min | 10 | 1 | 1 | 1 | 0 | 0 |
| t = 40 min | 4 | 0 | 0 | 0 | 0 | 0 |
| t = 60 min | 9 | 1 | 1 | 1 | 0 | 0 |

- **Incident** = suite continue de mesures hors plage : début = première mesure hors plage, fin = première mesure revenue dans la plage.
- Chaque opérateur n'est prévenu **qu'une fois par incident** (pas de spam).
- **Accusé de réception : une seule fois par incident** ; ensuite l'escalade s'arrête (réglable).
- Tant qu'aucun opérateur de niveau 1 n'existe, les alertes de niveau 1 vont au **contact par défaut** du `.env`
  (`TELEGRAM_CHAT_ID`, `ALERT_EMAIL_TO`).
- L'admin change la plage et les seuils dans **/admin → Configuration** (effet immédiat, sans redémarrer).

## 6. Rôles et comptes

**Règles des opérateurs (cahier des charges du professeur)**

| Règle | Détail |
|---|---|
| Affichage conditionnel (étape 1) | un opérateur intervient **à partir de son niveau** : op1 dès l'alerte, op2 au niveau sévère, op3 au niveau critique ; avant, sa carte est grisée et ses boutons sont verrouillés (🔒) |
| Accusé de réception | **une seule fois par incident** : le premier opérateur (du bon niveau) qui coche prend l'incident en charge ; les autres voient « pris en charge par … » |
| Commentaires | chaque opérateur peut écrire **plusieurs** commentaires ; il ne peut **modifier / supprimer que les siens** (op2 ne touche pas aux commentaires de op1) ; l'admin peut modérer |
| Température qui stagne hors plage | c'est le **compteur** du professeur : il augmente à chaque mesure hors plage et fait monter l'escalade op1 → op2 → op3 |


1. **Admin** : `createsuperuser`. Dans `/admin` : *Configuration* (plage, seuils, délai hors ligne),
   *Utilisateurs* → « Ajouter » : nom, prénom, e-mail, puis la fiche **Opérateur** (niveau 1/2/3, chat_id Telegram).
2. **Opérateurs** : se connectent sur `/connexion/`, accusent réception (tableau de bord, journal ou bouton
   Telegram) et écrivent des **commentaires** dans le journal (« Journalisation aujourd'hui à 7 h : … »).

Trouver le chat_id d'un opérateur : il envoie `/start` au bot, puis
`https://api.telegram.org/bot<TOKEN>/getUpdates` (ou, si le webhook est actif, le bot lui répond son chat_id).

## 7. Notifications Telegram / Gmail

- `.env` : `TELEGRAM_TOKEN` (BotFather), `EMAIL_HOST_USER` + `EMAIL_HOST_PASSWORD` (mot de passe d'**application** Google).
- Bouton **« ✅ J'ai vu »** dans Telegram (site en ligne, HTTPS) : mettre `TELEGRAM_WEBHOOK_SECRET` et `SITE_URL`
  dans le `.env` de PythonAnywhere puis :
  `python manage.py telegram_webhook --url https://achraf.pythonanywhere.com/telegram/webhook/`
- Une erreur Telegram ou Gmail n'empêche **jamais** l'enregistrement : l'ESP reçoit toujours 201,
  l'erreur est visible dans la console et dans *Notifications* (admin) / la page de l'incident.
- **Capteur hors ligne** : alerte si aucune mesure depuis `hors_ligne_apres_s` (90 s en démo, 1500 s pour 20 min).
  Vérifiée à chaque rafraîchissement du tableau de bord, ou par `python manage.py verifier_capteur --boucle 60`.

## 8. MQTT avec Mosquitto (facultatif, en plus du HTTP)

1. Installer Mosquitto (https://mosquitto.org/download/, cocher *Service* et *PATH*), puis dans
   `C:\Program Files\mosquitto\mosquitto.conf` : `listener 1883 0.0.0.0` et `allow_anonymous true` ;
   `net stop mosquitto` puis `net start mosquitto` (terminal administrateur).
2. Terminal 1 : `python manage.py runserver 0.0.0.0:8000`
3. Terminal 2 : `python manage.py mqtt_subscriber` → « MQTT connecté »
4. Test sans carte : `python manage.py simuler_capteur --mqtt --scenario prof`
   ou `mosquitto_pub -h 127.0.0.1 -t sensors/test/dht11 -m "{\"temperature\":9.5,\"humidity\":40}"`

Un message MQTT suit **exactement** le même chemin qu'une mesure HTTP (validation, incident, compteur, journal, alertes).

**LED (actionneur)** : boutons LED ON / LED OFF du tableau de bord, ou
`mosquitto_pub -h 127.0.0.1 -t devices/esp8266-001/cmd/led -m "ON"`. La carte (code
`arduino/ColdChain_ESP8266_MQTT`) applique la commande et renvoie l'état sur `devices/esp8266-001/state/led`
(affiché « ✔ confirmé par la carte »). Pendant un incident, Django publie ON automatiquement, puis OFF au
retour à la normale (désactivable dans Configuration). Si le broker est arrêté, le tableau de bord l'indique
(« broker MQTT injoignable ») et l'API répond 503.

**ESP en MQTT** : ouvrir `arduino/ColdChain_ESP8266_MQTT/ColdChain_ESP8266_MQTT.ino`, installer la
bibliothèque **PubSubClient**, mettre le Wi-Fi et l'**IP du PC** (`MQTT_SERVER`), téléverser.
PythonAnywhere (compte gratuit) ne peut pas héberger un broker : MQTT s'utilise sur le PC / réseau local.

## 8 bis. Architecture multi-brokers et pont vers PythonAnywhere

```
                         ┌───────────── Internet ──────────────┐
ESP8266 ──MQTT──► Mosquitto (PC, principal) ┐      broker.hivemq.com (secours, préfixe coldchain-achraf/)
   │   (basculement automatique) ───────────┼────►       │            HiveMQ Cloud TLS (optionnel)
   │                                        ▼            ▼                   ▼
   │                         python manage.py mqtt_subscriber  (écoute TOUS les brokers, anti-doublon)
   │                                        │ --relais
   │                                        ▼ HTTPS
   └──── LED ◄── commandes ◄──── PythonAnywhere (site en ligne : base, journal, alertes, supervision)
```

| Broker | Rôle | Configuration |
|---|---|---|
| Mosquitto (PC) | principal, réseau local, TP | `MQTT_HOST`, `MQTT_PORT` |
| broker.hivemq.com | secours sur Internet, sans compte (données publiques : topics préfixés) | `MQTT_PUBLIC_*` |
| HiveMQ Cloud | cloud privé, **TLS 8883** + identifiants | `MQTT_CLOUD_*` (après création du compte) |

- **Subscriber multi-brokers** : une connexion par broker (`connect_async` : un broker en panne ne bloque pas
  les autres), reconnexion automatique, **anti-doublon** (une mesure reçue par 2 brokers n'est enregistrée
  qu'une fois), **latence** mesurée toutes les 15 s (ping aller-retour).
- **LED** publiée sur **tous** les brokers (QoS 1, retenue) : la carte la reçoit quel que soit son broker.
- **Supervision** : carte « 🛰️ Supervision des brokers MQTT » (connecté, latence, messages, activité) + `/api/brokers/`.
- **Basculement de l'ESP** (`arduino/ColdChain_ESP8266_MQTT`) : 3 échecs → broker suivant ; retour au principal toutes les 5 min ; LWT `offline`.
- **Pont vers PythonAnywhere** (le compte gratuit ne peut pas faire de MQTT) :
  1. même `PONT_TOKEN` dans le `.env` du PC **et** dans celui de PythonAnywhere (puis Reload) ;
  2. sur le PC : `python manage.py mqtt_subscriber --relais https://achraf.pythonanywhere.com`
     (`--sans-local` pour ne pas enregistrer aussi dans la base du PC) ;
  3. les mesures MQTT arrivent sur le site, le bouton LED du **site en ligne** pilote la carte
     (« en attente du pont » puis « relayée par le pont »), et la supervision s'affiche en ligne.

Test sans carte : `python manage.py simuler_capteur --mqtt --broker public --scenario prof`.

## 8 ter. Nouveautés IoT

| Nouveauté | Où | Comment la montrer |
|---|---|---|
| IA prédictive (edge analytics) | `services.analyser_tendance`, `verifier_prevision` ; carte « 🔮 IA prédictive » ; `/api/prevision/` | `python manage.py simuler_capteur --scenario derive` : l'alerte « 🔮 » part **avant** 8 °C |
| Détection d'anomalie | même analyse (saut > 3σ et > 3 °C) | une mesure aberrante affiche « 🧪 Anomalie détectée » |
| MKT | `services.mkt`, statistiques, `/metrics` | case « MKT (pharma) » du tableau de bord |
| Jumeau numérique | modèle `EtatCarte`, `/api/jumeau/`, badge « 🪞 » de la carte LED | cliquer LED ON : écart puis « synchronisé » quand la carte confirme |
| MQTT 5 | `services.proprietes_mqtt5`, `mqtt_subscriber --groupe coldchain` | console : « (MQTT 5) [abonnement partage $share/coldchain] » |
| Temps réel WebSocket | tableau de bord (`mqtt.js` 4.3.7, `MQTT_WEBSOCKET_URL`) | badge « ⚡ 7,2 °C reçu en direct » à chaque message |
| Observabilité | `/metrics` | `curl http://127.0.0.1:8000/metrics` (format Prometheus) |
| PWA | `/manifest.webmanifest`, `/sw.js` | Chrome sur téléphone → « Installer l'application » |

L'alerte prédictive est réglable dans **/admin → Configuration → IA prédictive** (délai, 0 = désactivée).

## 9. Tests

```powershell
.\.venv\Scripts\python.exe manage.py test DHT                     # 76 tests automatiques
.\.venv\Scripts\python.exe manage.py simuler_capteur --scenario prof      # tableau du prof
.\.venv\Scripts\python.exe manage.py simuler_capteur --scenario incident  # escalade op1 -> op3
& C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -ExecutionPolicy Bypass -File .\test_alertes.ps1
```

## 10. ESP8266

1. Arduino IDE → carte « NodeMCU 1.0 (ESP-12E Module) », bibliothèques « DHT sensor library » + « Adafruit Unified Sensor ».
2. DHT11 : VCC → 3V3, GND → GND, DATA → D2.
3. Dans le `.ino` : `WIFI_SSID`, `WIFI_PASSWORD`, `SERVER_URL`
   (`http://achraf.pythonanywhere.com/api/add/` en ligne, ou `http://<IP du PC>:8000/api/post` en local).
4. `MODE_DEMO = true` → une mesure toutes les 10 s ; `false` → **toutes les 20 min** (projet final).
5. La LED de la carte s'allume quand le serveur répond `"incident": true`.
6. Moniteur série 115200 bauds → « Code HTTP : 201 ».

## 11. Hébergement PythonAnywhere — mise à jour

```bash
workon mysitevirtualenv && cd ~/ColdChain
git pull
pip install -r requirements.txt
python manage.py migrate
python manage.py init_coldchain
```
Puis onglet **Web** → **Reload**. Compléter le `.env` en ligne (Gmail, Telegram, `SITE_URL`) au besoin.

## 12. Dépannage

| Symptôme | Cause / solution |
|---|---|
| **201** | OK : mesure enregistrée (la réponse contient `incident` et `compteur`). |
| **400** | JSON invalide ou valeur non numérique (`"temp": "abc"`). |
| **404** | Mauvaise URL : `/api/post` (sans `/`) ou `/api/add/` (avec `/`). |
| **405** | POST sur `/api/get`, ou GET sur `/api/add/` (normal dans le navigateur). |
| **500** | Erreur Python : lire la console du serveur / Error log PythonAnywhere. |
| **-1** sur l'ESP | serveur arrêté, mauvaise IP, pare-feu, pas d'Internet, ou client HTTP/HTTPS qui ne correspond pas à l'URL. |
| Pas d'alerte Telegram | `TELEGRAM_TOKEN` vide, chat_id faux, `/start` jamais envoyé, ou notifications désactivées dans Configuration. |
| Gmail 535 | utiliser un **mot de passe d'application** (validation en deux étapes obligatoire). |
| Tout est « hors plage » | normal à température ambiante (~22 °C) : la plage est 2–8 °C. Pour la démo, changer la plage dans /admin → Configuration. |
| « Capteur hors ligne » | aucune mesure depuis le délai de la configuration (augmenter à 1500 s en mode 20 min). |
| Broker « hors ligne » dans la supervision | broker arrêté, pas d'Internet (broker public), ou identifiants HiveMQ Cloud faux ; les autres brokers continuent. |
| LED « en attente du pont » sur le site | le pont n'est pas lancé sur le PC, ou `PONT_TOKEN` différent entre le PC et le site. |
| `mqtt_subscriber` : broker injoignable | Mosquitto non démarré (`net start mosquitto`) ou port 1883 bloqué. |
| LED : « broker MQTT injoignable » (503) | même cause ; sur PythonAnywhere la LED MQTT n'est pas disponible (pas de broker). |
| Un incident n'apparaît plus dans le journal | il a été archivé : voir **Historique** (`/journal/archives/`). |
