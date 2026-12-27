# Captures HackRF

## Commande de référence
```
hackrf_transfer -r ravelli_<action>.cs8 -f 868000000 -s 2000000 -l 24 -g 20
```
- `.cs8` = int8 I/Q entrelacé, 2 Msps → 4 Mo/s.
- Garder le centre à 868.0 MHz (la porteuse à 868.3 tombe à +300 kHz, hors du
  pic DC du HackRF). Si tu changes `-f` ou `-s`, passe `--carrier`/`--fs` à
  `demod.py`.
- Antenne à 20–30 cm du palmaire, gains modérés (ne pas saturer : `max abs I/Q`
  doit rester < ~110 sur du int8).

## Jeu de captures utile
| Fichier                     | Contenu                                        |
|-----------------------------|------------------------------------------------|
| `ravelli_on.cs8`            | (fourni) séquence de mise en route             |
| `ravelli_idle.cs8`          | plusieurs minutes, palmaire posé → trames temp |
| `ravelli_consigne_plus.cs8` | consigne +1, répétée 3×                        |
| `ravelli_puissance_plus.cs8`| puissance +1, répétée 3×                       |
| `ravelli_off.cs8`           | extinction                                     |

Pour chaque capture, noter dans un petit `.txt` : l'action, l'état affiché
AVANT et APRÈS (consigne, puissance, température ambiante, état poêle). C'est ce
qui permet de mapper les octets variables du payload.

## Pièges bande 868
- io-homecontrol (volets Somfy) émet vers 868.25 MHz, EnOcean pile sur 868.3.
  Si des trames parasites apparaissent, couper/éloigner ces équipements pendant
  la capture, ou filtrer par offset de porteuse.
