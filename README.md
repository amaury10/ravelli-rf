# ravelli-rf

Décodage de la liaison radio 868 MHz entre un poêle à granulés **Ravelli
R-Evolution 9** et sa télécommande « Handheld Touch Radio » (le « palmaire »),
pour piloter le poêle depuis un Flipper Zero ou depuis Home Assistant, sans
ouvrir le poêle et sans débrancher la télécommande d'origine.

> Projet personnel, mené sur mon propre poêle. Rien ici n'est fourni ni validé
> par Ravelli. Un poêle à granulés est un appareil de chauffage à combustion :
> à utiliser à vos risques, voir [Sécurité](#sécurité).

L'histoire complète du décodage est racontée dans l'article
[Poêle Ravelli : protocole radio et Flipper Zero](https://amaury-laurent.fr/poele-ravelli-protocole-radio-flipper-zero/).

## État du projet

| Élément | État |
|---|---|
| Couche physique et format de trame | décodés, vérifiés sur plusieurs centaines de trames |
| Lecture de l'état (statut, fumées, extracteur, consigne, puissance, ventilation) | fonctionne |
| Écriture consigne / puissance / ventilation, marche-arrêt | fonctionne |
| Émission au HackRF, réception à la clé RTL-SDR (`analysis/`) | fonctionne |
| Application Flipper Zero (`flipper/ravelli`) | fonctionne, fiabilité radio en cours de mise au point |
| Pont MQTT avec découverte Home Assistant (`gateway/bridge.py`) | lecture vérifiée sur le poêle, partie MQTT pas encore essayée |
| Passerelle USB Raspberry Pi Pico + CC1101 (`gateway/firmware`) | prototype écrit, jamais essayé sur matériel |
| Corrections air / pellets (menu utilisateur) | fonctionne depuis le Flipper ; dans le pont, pas encore essayé |
| Envoi de la température ambiante à la place du palmaire | trame décodée, ajoutée aux outils et au pont, jamais encore émise |
| Numéro de l'alarme en cours (AL xx) | non localisé |

## Le protocole en bref

Le détail, avec les relevés qui le justifient, est dans
[`findings/frame_format.md`](findings/frame_format.md).

**Radio.** 2-FSK à 868,3 MHz, déviation ±22 kHz, 4800 bauds. La radio transporte
de l'**UART 4800 8N1 brut**, sans mode paquet : pas de mot de synchro, pas de
blanchiment, pas de CRC matériel. Un bit de start vaut le ton haut, le repos et
le bit de stop le ton bas, les données sont inversées, poids faible d'abord.
Chaque salve du palmaire commence par 40 ms de porteuse sur le ton bas, puis
`55 55`, une pause de 3,4 ms et la trame. Le poêle répond 60 à 90 ms plus tard.

**Trame.**

```
<BC|CB> <len> <21|11> <ID> <commande> <données…> <CRC16 poids fort> <CRC16 poids faible>
```

- `BC` + `21` : requête du palmaire ; `CB` + `11` : réponse du poêle.
- `len` : nombre d'octets qui suivent, CRC compris.
- `ID` : identifiant propre à l'installation (probablement l'appairage). Il vaut
  `AE` chez moi : **il faudra relever le vôtre** dans une capture.
- CRC-16/XMODEM (polynôme 0x1021, initialisé à 0) calculé de `21`/`11` jusqu'au
  dernier octet de données.

À partir de `21`/`11`, c'est la trame de la liaison série du palmaire, déjà
documentée par [DuchkPy/MQTT2Ravelli](https://github.com/DuchkPy/MQTT2Ravelli) et
[DuchkPy/Python2Ravelli](https://github.com/DuchkPy/Python2Ravelli).

**Commandes utilisateur.**

| Requête | Réponse | Rôle |
|---|---|---|
| `02 00 53 TT` | écho | écrire la consigne (7 à 41 °C) |
| `02 00 52 PP` | écho | écrire la puissance (1 à 5) |
| `02 00 58 FF` | écho | écrire la ventilation (0 à 5, 6 = auto) |
| `02 00 5C VV` | écho | écrire la correction pellets du menu utilisateur (0 à 10 pour −5 à +5) |
| `02 00 5D VV` | écho | écrire la correction air du menu utilisateur (0 à 10 pour −5 à +5) |
| `07 01` | `07 01 00` | **bascule** marche/arrêt ; acquitte aussi une alarme |
| `01 00 RR` | `01 00 RR <?> <min> <max> <valeur>` | lire un réglage (`53`, `52`, `58`, `5C`, `5D`) |
| `10 AA NN` | écho + NN octets | lire la mémoire (adresses `00` à `1F`) |
| `11 00 01 TT` | `11 00 01` | température ambiante mesurée par le palmaire (°C entiers), rangée à l'adresse `00` |

**Mémoire du poêle.**

| Adresse | Contenu |
|---|---|
| `00` | température ambiante reçue du palmaire (°C) |
| `03`–`04` | vitesse de l'extracteur de fumées (tr/min, 16 bits, poids faible d'abord) |
| `05`–`06` | température des fumées (°C, 16 bits, poids faible d'abord) |
| `07` | statut |
| `0A` | second code d'état |
| `12` | « T SK » de l'écran d'état, en demi-degrés (probable) |
| `13` | niveau de ventilation appliqué |
| `16` | puissance appliquée |

**Statuts** (adresse `07`) : 0 arrêt · 1 attente démarrage · 3 allumage ·
5 flamme présente · 6 travail · 8 extinction · 9 éco · 17 entrée en éco ·
25 alarme (vu pendant une AL 07). D'autres valeurs, tirées de MQTT2Ravelli et non
vérifiées ici, sont listées dans les notes.

## Contenu du dépôt

| Dossier | Contenu |
|---|---|
| `analysis/` | outils Python : démodulation (`demod.py`), décodage (`frame.py`), émission HackRF (`tx.py`), requête/réponse HackRF + RTL-SDR (`query.py`), écoute passive (`sniff.py`), relevé périodique (`log_mem.py`) |
| `findings/` | notes de décodage et relevés datés |
| `flipper/ravelli/` | application Flipper Zero |
| `gateway/` | pont MQTT pour Home Assistant, prototype de passerelle Pico + CC1101 |
| `captures/` | mode d'emploi des captures (les fichiers bruts ne sont pas versionnés) |

## Application Flipper Zero

Le Flipper contient un CC1101, suffisant pour parler au poêle.

- Écran principal façon palmaire : statut, température ambiante, consigne,
  puissance, ventilation, âge du dernier relevé.
- Relevé automatique toutes les 30 secondes.
- Haut / bas : consigne. Gauche / droite : écran d'état (fumées, extracteur,
  T SK, puissance et ventilation appliquées, corrections). OK : menu puissance,
  ventilation, marche-arrêt, corrections pellets et air. OK long : marche-arrêt, avec écran de confirmation.

Compilation avec [ufbt](https://github.com/flipperdevices/flipperzero-ufbt),
Flipper branché en USB :

```bash
cd flipper/ravelli
ufbt update          # ou le canal de votre firmware (Momentum, Unleashed…)
ufbt launch
```

À adapter avant de compiler, en tête de `ravelli.c` :

- `ADDR` : l'identifiant de votre installation ;
- `FREQ_HZ` : la valeur du dépôt compense le décalage du quartz de **mon**
  Flipper (−7,3 kHz). Repartez de 868 300 000 et corrigez d'après une mesure.

Le Flipper doit être dans une région qui autorise l'émission à 868,3 MHz.

## Home Assistant

`gateway/bridge.py` relève le poêle toutes les 30 secondes et publie sur MQTT,
avec découverte automatique : un thermostat (consigne, marche-arrêt), la
puissance, la ventilation, les corrections pellets et air, le statut, un
indicateur d'alarme, la température des fumées, la vitesse de l'extracteur.

```bash
pip install -r requirements.txt
python gateway/bridge.py --once                           # un relevé, sans MQTT
python gateway/bridge.py --host homeassistant.local --user ravelli
```

**Thermostat déporté.** L'entité « Température ambiante envoyée » émet la trame
que le palmaire envoie d'ordinaire : le poêle régule alors sur le capteur de
votre choix. Le palmaire écrase cette valeur à chaque réveil, il faut donc la
renvoyer régulièrement, par exemple (identifiants à adapter) :

```yaml
automation:
  - alias: "Poêle : température du salon"
    trigger:
      - platform: time_pattern
        minutes: "/5"
    action:
      - service: number.set_value
        target:
          entity_id: number.ravelli_temperature_ambiante_envoyee
        data:
          value: "{{ states('sensor.salon_temperature') | float | round(0) }}"
```

Le mot de passe MQTT se donne par la variable `RAVELLI_MQTT_PASSWORD` ou sur la
première ligne du fichier `~/.ravelli_mqtt`. Le pont utilise pour l'instant le
couple HackRF (émission) + clé RTL-SDR (réception) ; la passerelle Pico + CC1101
doit le remplacer.

## Refaire l'analyse

```bash
pip install -r requirements.txt
hackrf_transfer -r captures/ravelli.cs8 -f 868000000 -s 2000000 -l 24 -g 20
python analysis/demod.py captures/ravelli.cs8 --out bits.txt
python analysis/frame.py bits.txt
```

## Sécurité

- Seules les commandes de l'utilisateur sont émises. Le menu technicien
  (paramètres de combustion) n'est volontairement ni décodé ni utilisé.
- Les sécurités du poêle restent seules juges : ce projet ne les contourne pas.
- La commande marche-arrêt est une **bascule** : l'envoyer deux fois annule le
  premier envoi. Les outils ne la réémettent jamais à l'aveugle : seulement si
  le statut relu prouve que le poêle ne l'a pas reçue.
- Le palmaire d'origine sert de thermostat (il envoie la température ambiante au
  poêle) : il reste en service à côté de ces outils.
- La bande 868,0–868,6 MHz limite le temps d'émission à 1 % : les relevés
  automatiques sont espacés en conséquence.

## Remerciements

À DuchkPy pour la documentation du protocole série du palmaire, qui a servi de
pierre de Rosette.
