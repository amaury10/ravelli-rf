# Passerelle USB — Raspberry Pi Pico + CC1101

Firmware MicroPython, **en service sur un premier montage depuis le 2027-01-02**
(module CC1101 868 MHz). Portage C/C++ prévu ensuite.

## Principe
La liaison radio du poêle est de l'UART 4800 8N1 brut en FSK. Le CC1101 est donc
utilisé en **mode série asynchrone** : un UART du Pico lui envoie les octets à émettre,
et sa sortie démodulée est échantillonnée à 8 points par bit.

Le Pico a plusieurs **modes**, choisis par la commande `MODE` :

| Mode | Rôle |
|---|---|
| `ravelli` (défaut) | protocole du poêle embarqué : trames, CRC, réessais, liste blanche des commandes utilisateur. Le PC envoie un payload, reçoit le payload de la réponse. |
| `raw` | modem brut pour explorer d'autres protocoles à 868 MHz : fréquence, débit, registres et préambule réglables à chaud, décodage côté PC. |

Ajouter un protocole : un fichier `firmware/<nom>.py` avec `NAME`, `enter()` et
`handle(mots)`, inscrit dans `MODES` de `firmware/main.py`.

## Câblage (3,3 V uniquement)
| CC1101 | Pico | Rôle |
|---|---|---|
| VCC | 3V3 (broche 36) | alimentation — **pas 5 V** |
| GND | GND | masse |
| SCK | GP18 | SPI horloge |
| MOSI (SI) | GP19 | SPI vers le CC1101 |
| MISO (SO / GDO1) | GP16 | SPI vers le Pico |
| CSN | GP17 | sélection |
| GDO0 | GP20 (UART1 TX) | données à émettre |
| GDO2 | GP21 (UART1 RX + échantillonnage PIO) | données reçues |

Suivre la sérigraphie du module : l'ordre des broches varie d'une carte à l'autre.
Antenne : brin de 8,2 cm (quart d'onde à 868 MHz), pas l'antenne 433 fournie.

## Installation
1. Flasher MicroPython sur le Pico (fichier `.uf2` officiel, bouton BOOTSEL).
2. Régler `FREQ_CORR_HZ` dans `firmware/config.py` (voir « Mise en service d'un module »).
3. Copier le firmware :
   `python -m mpremote connect COMx cp firmware/config.py firmware/cc1101.py firmware/ravelli.py firmware/raw.py firmware/main.py : + reset`
   (depuis `gateway/`).
4. Côté PC : `pip install pyserial`, puis
   `python gateway/ravelli_usb.py --port COMx info etat`.

## Home Assistant
Le dossier `gateway/` est aussi un **module complémentaire Home Assistant** (`config.yaml`,
`Dockerfile`, `run.sh`) qui lance `bridge.py` sur la machine Home Assistant, Pico branché
en USB dessus :

1. Paramètres → Modules complémentaires → Boutique → ⋮ → Dépôts : ajouter
   `https://github.com/amaury10/ravelli-rf`.
2. Installer « Ravelli (passerelle Pico) », choisir le port série du Pico dans sa
   configuration, démarrer.
3. Le module prend ses identifiants MQTT auprès de Home Assistant (Mosquitto requis) et
   publie la découverte : le poêle apparaît dans l'intégration MQTT.

## Points à surveiller
- **Bruit en réception** : en mode asynchrone le CC1101 sort du bruit hors
  émission. Le Pico ne garde que ce qui commence par `CB`, a la bonne longueur, un
  CRC juste, et reprend le début de la requête. Il essaie chaque front descendant comme
  début de trame : le poêle ne laisse qu'environ 1 ms de repos avant sa trame, trop peu
  pour qu'un UART matériel se recale (une réponse sur deux ou trois perdue ainsi).
- **Polarité** : repos = ton bas, d'où `invert=INV_TX|INV_RX` sur l'UART. Si
  `sniff.py` voit une salve mais ne décode rien, c'est le premier suspect.
- **Débit programmé** (`MDMCFG4/3`) : réglé à 4,8 kBaud. En mode asynchrone le
  CC1101 échantillonne l'entrée à 8 fois ce débit ; si l'émission est décodée avec
  des erreurs, l'augmenter est la première piste.
- **Modules 433 MHz** : le circuit d'antenne est accordé pour 433, d'où une perte
  inconnue à 868. Comparer à la NESDR le niveau émis avec celui du palmaire.
  Puissance réglable sans reflasher : commande `P <hex>` (PATABLE, `C0` par défaut).
- **On/off** : `07 01` est une bascule. `ravelli_usb.py` ne la réémet jamais
  automatiquement ; lire le statut avant et après.

## Protocole USB du Pico
Une ligne texte par commande, réponse sur une ligne (`E <message>` en cas d'erreur).

Commun : `I` (identité et mode), `MODE [nom]`, `MODES`.

Mode `ravelli` :
- `Q <payload hex> [essais]` → `A <payload de la réponse>` ou `E sans reponse`.
  Refuse ce qui n'est pas une commande utilisateur (`E commande non autorisee`) ;
  la bascule `07 01` n'est jamais réémise.
- `L [ms]` → une ligne `F <trame hex>` par trame valide entendue, puis `OK <n>`.

Mode `raw` : `T <hex> [ms]`, `L [ms]` (réponse `S <hex>` : ligne échantillonnée à
8 points par bit, décodée par `ravelli_usb.frames_from_samples`), `FREQ <Hz>`,
`BAUD <n>`, `TXP <ms> <préambule hex|-> <µs>`, `P <hex>`, `REG <aa> <vv>`, `RREG <aa>`.

## Mise en service d'un module (fait le 2027-01-02 sur le premier)

1. `python -m mpremote connect COMx run gateway/diag_pico.py` : SPI, relecture des
   registres, lignes GDO0/GDO2, niveau de bruit. Tout doit être cohérent avant la suite.
2. **Corriger le quartz du module** (`FREQ_CORR_HZ` dans `firmware/config.py`). Le premier
   module émettait 107,5 kHz trop bas (−124 ppm) : sans correction, aucune trame reçue.
   Mesure : porteuse du Pico enregistrée au HackRF (`hackrf_transfer -r`), ou balayage de
   la fréquence de réception pendant que le HackRF émet `tx.py status --send`.
3. Copier le firmware (voir Installation).
4. `python gateway/ravelli_usb.py --port COMx info status etat`

Résultat du premier module : Pico sur 868,300 MHz (poêle à −4,5 kHz), 59 lectures sur 60
réussies au premier essai (77 sur 80 avec le protocole embarqué).
