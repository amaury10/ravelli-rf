# Passerelle USB — Raspberry Pi Pico + CC1101

Prototype MicroPython. **Jamais essayé sur matériel** au moment de l'écriture
(2026-12-27) : prévoir une séance de mise au point. Portage C/C++ prévu ensuite.

## Principe
La liaison radio du poêle est de l'UART 4800 8N1 brut en FSK. Le CC1101 est donc
utilisé en **mode série asynchrone** : il module ce que l'UART du Pico lui envoie
et lui rend ce qu'il démodule. Le Pico ne fait que la séquence radio
(porteuse 40 ms, `55 55`, pause, trame, bascule en réception). Trames, CRC et
décodage restent côté PC, avec le code de `analysis/` validé au HackRF.

## Câblage (3,3 V uniquement)
| CC1101 | Pico | Rôle |
|---|---|---|
| VCC | 3V3 (broche 36) | alimentation — **pas 5 V** |
| GND | GND | masse |
| SCK | GP18 | SPI horloge |
| MOSI (SI) | GP19 | SPI vers le CC1101 |
| MISO (SO / GDO1) | GP16 | SPI vers le Pico |
| CSN | GP17 | sélection |
| GDO0 | GP0 (UART0 TX) | données à émettre |
| GDO2 | GP1 (UART0 RX) | données reçues |

Suivre la sérigraphie du module : l'ordre des broches varie d'une carte à l'autre.
Antenne : brin de 8,2 cm (quart d'onde à 868 MHz), pas l'antenne 433 fournie.

## Installation
1. Flasher MicroPython sur le Pico (fichier `.uf2` officiel, bouton BOOTSEL).
2. Copier `firmware/main.py` à la racine du Pico (Thonny, ou `mpremote cp firmware/main.py :main.py`).
3. Côté PC : `pip install -r requirements.txt` (ajoute `pyserial`).
4. Repérer le port série du Pico (Gestionnaire de périphériques, ex. `COM5`).

## Mise au point, dans l'ordre
1. **Le CC1101 répond-il ?**
   `python gateway/ravelli_usb.py --port COM5 info`
   Attendu : `I part=00 ver=14` (d'autres numéros de version existent sur les
   clones). `ver=00` ou `FF` = câblage SPI à revoir.
2. **Émet-il une trame correcte ?** Écouter à la NESDR pendant une lecture d'état :
   `python analysis/sniff.py 15` dans un terminal, puis dans un autre
   `python gateway/ravelli_usb.py --port COM5 status`.
   `sniff.py` doit afficher une trame « palmaire » `10 07 04` (c'est le Pico) et,
   si le poêle l'a reçue, sa réponse.
3. **Entend-il la réponse ?** La commande `status` doit afficher
   `10 07 04 -> 10 07 04 …`. Puis `etat` pour le résumé complet.

## Points à surveiller
- **Bruit en réception** : en mode asynchrone le CC1101 sort du bruit hors
  émission. Le PC ne garde que ce qui commence par `CB`, a la bonne longueur, un
  CRC juste, et reprend le début de la requête.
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
Une ligne texte par commande :
`I` (identité), `T <hex> [ms]` (émettre puis écouter), `L [ms]` (écouter),
`P <hex>` (puissance). Réponses : `I …`, `R <hex>`, `OK`, `E <erreur>`.
