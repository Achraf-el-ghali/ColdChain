# Démonstration Cold Chain — 8 minutes

**Avant le professeur** : serveur lancé (local `runserver 0.0.0.0:8000` ou site en ligne
https://achraf.pythonanywhere.com/), un compte opérateur prêt (`/admin` → Utilisateurs → fiche Opérateur,
avec son chat_id Telegram), Telegram ouvert sur le téléphone, navigateur sur le tableau de bord avec le
**son activé**. Sans carte : préparer `python manage.py simuler_capteur --scenario incident` dans un terminal.

---

## 1. Le problème et l'architecture (1 min)

Je dis : « Dans la chaîne du froid (vaccins, médicaments, aliments), un produit doit rester entre **2 et 8 °C**.
L'ESP8266 mesure la température avec le DHT11 et l'envoie à une **API REST Django** (HTTP, ou MQTT via
Mosquitto). Le serveur applique la règle, tient un **journal d'incidents** et prévient **3 opérateurs par escalade**. »

```
DHT11 → ESP8266 ──HTTP POST /api/add/──► Django REST ──► base ──► tableau de bord / journal
                 └─MQTT coldchain/…/mesure─► Mosquitto ─► mqtt_subscriber ─┘   └─► Telegram + Gmail (op1, op2, op3)
```

## 2. Le code (1 min 30, PyCharm)

| Je montre | Je dis |
|---|---|
| `DHT/models.py` → `Dht11` | « Le modèle du TP (`temp`, `hum`, `dt`) plus vos variables : `incident`, `compteur`, `op1`, `op2`, `op3`. » |
| `DHT/services.py` → `evaluer_mesure` | « L'algorithme du tableau : `si 2 <= T <= 8 incident = 0 sinon 1` ; `if (incident) compteur++ else compteur = 0`. Le compteur déclenche op1, op2, op3. » |
| `DHT/api.py` → `perform_create` | « L'API du TP n'a pas changé : l'ESP poste sur `/api/add/`, reçoit 201, et la réponse contient `incident` et `compteur`. » |
| `DHT/models.py` → `Incident`, `Commentaire` | « Le journal : début, fin, durée, accusé de réception une seule fois, commentaires. » |
| `DHT/tests.py` | « 30 tests automatiques, dont un qui rejoue exactement votre tableau 5 / 10 / 4 / 9. » |

## 3. Le tableau de bord en direct (1 min)

Je montre `/` : la **jauge** (aiguille + zone verte 2–8 °C), « EN DIRECT », capteur en ligne, compteur,
escalade op1/op2/op3, graphique avec la bande verte (survol = valeur exacte), 5 dernières mesures avec
les colonnes du tableau du prof, conformité sur 24 h.

## 4. Un incident complet (2 min)

Je lance `python manage.py simuler_capteur --scenario incident` (ou je réchauffe le capteur avec la main).

- La jauge passe au **rouge**, le bandeau affiche **ALERTE** puis **SÉVÈRE** puis **CRITIQUE**, une notification
  animée apparaît, le son retentit.
- Sur le téléphone : l'alerte Telegram de niveau 1 arrive avec le bouton **« ✅ J'ai vu »**.
- Je dis : « op1 est prévenu au compteur 1, op2 au compteur 3, op3 au compteur 5 — chacun une seule fois. »
- Quand la température redescend : « ✅ retour à la normale », avec la durée de l'incident.

## 4 bis. La LED par MQTT (1 min, avec Mosquitto)

Terminal : `python manage.py mqtt_subscriber` → « MQTT connecté ». Je clique **LED ON** : l'ampoule du
tableau de bord s'allume, la LED de la carte aussi, et « ✔ confirmé par la carte » s'affiche. Je dis :
« Django publie ON sur `devices/esp8266-001/cmd/led` ; la carte est abonnée à ce topic et renvoie son état. »
Pendant l'incident, la LED s'est allumée toute seule.

## 4 ter. Plusieurs brokers (1 min) — « architecture edge / cloud »

Je montre la carte **🛰️ Supervision des brokers** : Mosquitto (PC) et HiveMQ public **connectés**, latence
(~15 ms en local, ~80–110 ms sur Internet), nombre de messages. Je dis : « Le subscriber écoute plusieurs
brokers en parallèle ; une même mesure reçue deux fois n'est enregistrée qu'une fois ; si Mosquitto tombe,
l'ESP bascule tout seul sur le broker Internet. » J'arrête Mosquitto (`net stop mosquitto`) : sa carte passe
**hors ligne**, l'autre continue. Le pont envoie tout au site PythonAnywhere, et le bouton LED du site en ligne
allume la carte à travers le pont.

## 4 quater. Les nouveautés IoT (1 min 30)

- **IA prédictive** : `python manage.py simuler_capteur --mqtt --scenario derive`. La flèche de la carte
  « 🔮 » tourne vers le haut, puis : « 8 °C atteint dans ≈ 20 s » et l'**alerte prédictive** part AVANT
  l'incident. Je dis : « régression linéaire sur la série récente ; on prévient l'opérateur avant que la
  chaîne du froid soit rompue — c'est de la maintenance prédictive. »
- **Temps réel** : le badge « ⚡ reçu en direct » : le navigateur est abonné en MQTT sur WebSocket.
- **Jumeau numérique** : badge « 🪞 » : état désiré (serveur) contre état rapporté (carte), avec l'écart.
- **MKT** : « indicateur de l'industrie pharmaceutique : les pics de chaleur comptent plus qu'une moyenne ».
- **Observabilité** : `/metrics` → « branchable sur Prometheus et Grafana ».
- **PWA** : sur le téléphone, « Installer l'application ».

## 5. Le journal d'incidents (1 min 30)

`/journal/` → l'incident : début, fin, **durée**, températures mini/maxi, niveau atteint, **chronologie**.
Je me connecte comme opérateur → **« J'accuse réception »** → un 2e clic est refusé (une seule fois par incident).
J'ajoute un commentaire : « Journalisation aujourd'hui à 7 h : porte du frigo restée ouverte, refermée à 7 h 20. »
J'exporte le journal en Excel. L'incident terminé → **« Archiver »** → il passe dans **Historique**.

## 6. L'administration (30 s)

`/admin` → **Configuration** : je change la plage ou les seuils d'escalade (effet immédiat).
**Utilisateurs** : un compte opérateur avec nom, prénom, e-mail, niveau et chat_id Telegram.

## 7. Conclusion (30 s)

« L'API REST découple le capteur du serveur : l'ESP ne fait qu'envoyer du JSON ; toute l'intelligence
(règle 2–8 °C, compteur, escalade, journal, alertes) est côté Django, testée automatiquement, et
fonctionne en HTTP comme en MQTT. »

---

## Questions probables du professeur

**Pourquoi le calcul de `incident` et `compteur` est-il côté serveur et pas sur l'ESP ?**
La règle et les seuils changent dans `/admin` sans re-téléverser l'ESP, et toutes les sources (HTTP, MQTT,
simulateur) suivent exactement le même code (`services.traiter_nouvelle_mesure`).

**Pourquoi le compteur ?**
Une seule mesure hors plage peut être une erreur ou une porte ouverte quelques secondes ; le compteur mesure la
durée du problème et sert à l'escalade : op1 tout de suite, op2 puis op3 si cela dure.

**Que se passe-t-il si Telegram ou Gmail tombe en panne ?**
La mesure est enregistrée, l'ESP reçoit 201, l'erreur est écrite dans la console et dans l'historique des
notifications (visible sur la page de l'incident).

**Comment évitez-vous le spam ?**
Chaque opérateur n'est prévenu qu'une fois par incident et par niveau ; l'escalade s'arrête après l'accusé de
réception.

**Pourquoi un accusé de réception unique ?**
C'est la règle du cahier des charges : il horodate la prise en charge (le délai est affiché) ; un 2e accusé
renvoie l'erreur 409.

**Et si le capteur tombe en panne ?**
Alerte « capteur hors ligne » si aucune mesure n'arrive pendant le délai configuré (90 s en démo, 1500 s en mode
20 min), puis « capteur de nouveau en ligne ».

**Qu'est-ce que l'« IA » de votre projet ?**
Une régression linéaire (moindres carrés) sur les mesures récentes : la pente donne la vitesse de
réchauffement, le R² dit si la tendance est fiable ; on en déduit l'heure du dépassement de 8 °C et on
alerte avant. Simple, explicable et assez léger pour tourner sur un petit serveur (edge computing).

**C'est quoi le MKT ?**
La *Mean Kinetic Temperature* : une moyenne pondérée par l'équation d'Arrhenius (ΔH/R = 10 000 K) utilisée
par l'industrie pharmaceutique ; 2 h à 15 °C dégradent plus un vaccin que ne le laisse croire la moyenne.

**C'est quoi un jumeau numérique ?**
La copie côté serveur de l'état de la carte : ce qu'on lui a demandé (désiré) et ce qu'elle a confirmé
(rapporté). L'écart montre une commande pas encore appliquée ou une carte déconnectée (LWT).

**Qu'apporte MQTT 5 ?**
L'expiration des messages (une vieille commande LED n'est jamais appliquée), des propriétés (qui a envoyé
la commande) et les abonnements partagés pour répartir la charge entre plusieurs serveurs.

**Pourquoi plusieurs brokers ?**
Disponibilité (si un broker tombe, l'autre prend le relais), et architecture hybride : le broker local donne
la faible latence et marche sans Internet ; le broker cloud rend les données accessibles de partout. Le
subscriber dédoublonne, et le pont contourne la limite de PythonAnywhere gratuit (pas de MQTT sortant).

**MQTT ou HTTP ?**
HTTP (requête / réponse) est simple et passe partout (PythonAnywhere) ; MQTT (publish / subscribe via le broker
Mosquitto) est plus léger et temps réel, idéal sur un réseau local avec beaucoup de capteurs. Le projet gère les deux.

**Où sont les mots de passe ?**
Dans `.env` (lu par python-dotenv), exclu de Git ; `.env.example` montre seulement les noms des variables.

**Limites du matériel ?**
Le DHT11 est précis à ±2 °C : suffisant pour un TP ; un vrai frigo utiliserait un DS18B20 (±0,5 °C, mesure sous 0 °C).
