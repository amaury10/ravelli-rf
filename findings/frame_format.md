# Format de trame radio — établi sur `bits_on.txt` (capture `ravelli_on`)

Reproductible : `python analysis/frame.py bits_on.txt`

## 1. La radio transporte de l'UART brut (pas le mode paquet SX1211)
Chaque octet occupe 10 bits radio : `[start][8 data LSB-first][stop]`, soit du
**4800 bauds 8N1** modulé tel quel en FSK (mode « transparent/continu »).
Avec la polarité de `demod.py` (ton haut = `1`) : start = `1`, stop/repos = `0`,
données inversées.

- Il n'y a donc **ni sync word, ni whitening, ni CRC matériel** SX1211.
  L'ancien « sync 24 bits » `111010111101101100010100` était simplement les
  octets `21 AE` avec leurs bits start/stop ; la « différence A/B » était
  l'octet `21` (requête) contre `11` (réponse).
- L'émetteur B insère des bits de repos entre octets → il faut se recaler sur
  chaque bit de start (fait dans `uart_decode`).
- Preuve : 25/25 trames A sans aucune erreur de start/stop, longueur et CRC justes.

## 2. Trame
```
<BC|CB> <len> <21|11> <AE> <cmd> <data…> <CRC hi> <CRC lo>
```
| Champ | Valeur | Sens |
|---|---|---|
| octet 0 | `BC` (A) / `CB` (B) | marqueur de début, propre à la radio |
| `len` | ex. `07`, `0B` | nombre d'octets qui suivent, CRC inclus |
| direction | `21` requête / `11` réponse | identique à la liaison série |
| `AE` | fixe dans cette capture | vaut `00` sur la liaison série → **probable identifiant d'appairage** (à confirmer) |
| CRC | 2 octets, poids fort d'abord | **CRC-16/XMODEM** (poly 0x1021, init 0) de `21/11` jusqu'avant le CRC |

À partir de `21`/`11`, c'est **exactement la trame série** de
MQTT2Ravelli/Python2Ravelli (même en-tête, mêmes commandes, même CRC), avec
`AE` à la place de `00`. Hypothèse de travail du projet : **confirmée**.

## 3. Qui est qui
A envoie les requêtes `21`, dont « température ambiante = 21 °C » → **A = palmaire**
(c'est lui qui porte la sonde), **B = poêle**.

## 4. Commandes vérifiées sur `captures/ravelli.cs8` (121/124 trames valides)
Payload après `AE`, sans CRC. Chaque ligne est recoupée avec `captures/actions.txt`.

| Requête palmaire | Réponse poêle | Sens | Statut |
|---|---|---|---|
| `02 00 53 TT` | écho | **écrire consigne** (`18` = 24 °C, `16` = 22 °C) | confirmé |
| `02 00 52 PP` | écho | **écrire puissance** (`03`, `05`) | confirmé |
| `02 00 58 FF` | écho | **écrire ventilation** (`03` = niveau 3, `06` = auto) ; le palmaire envoie une trame par cran | confirmé |
| `07 01` | `07 01 00` | **bascule on/off** (même trame pour allumer et éteindre) | confirmé |
| `01 00 53` | `01 00 53 1F 07 29 16` | lire consigne → 22 | confirmé |
| `01 00 52` | `01 00 52 05 01 05 05` | lire puissance → 5 | confirmé |
| `01 00 58` | `01 00 58 22 00 06 06` | lire ventilation → 6 (auto) | confirmé |
| `10 07 04` | `10 07 04 SS 00 00 EE` | état poêle : `00…00` arrêté ; `01…07` juste après ON ; `08…02` juste après OFF | confirmé |
| `11 00 01 TT` | `11 00 01` | envoi T° ambiante du palmaire (`16` = 22 °C, `12` = 18 °C), degrés entiers ; rangée à l'adresse mémoire `00`. Émise au réveil, après chaque action, puis toutes les ~10 s tant que le palmaire est éveillé. Trame complète : `BC 08 21 AE 11 00 01 16 B9 B1` → `CB 07 11 AE 11 00 01 82 55` | confirmé en écoute ; jamais encore émise par nos outils |
| `10 13 01` | `10 13 01 00` | lu à l'entrée de l'écran ventilation | sens inconnu |
| `10 01 07` | `10 01 07 00 00 00 00 66 00 00` | écran « état poêle » | champs inconnus |
| `01 00 43` / `21` / `17` | `20 00 03 03` / `00 00 01 01` / `00 00 01 00` | lus à l'entrée du menu utilisateur | sens inconnu |
| `01 00 1E` / `63` | `10 00 01 00` / `00 00 01 00` | lus au réveil du palmaire | sens inconnu |
| `13` | `13 02 10` | lu au réveil | sens inconnu |
| `10 17 01` | `10 17 01 00` | lu au réveil | sens inconnu |

Lecture d'un registre `01 00 RR` → réponse `<?> <min> <max> <valeur>`
(consigne 7..41, puissance 1..5, ventilation 0..6) ; le premier octet reste inconnu.

Comportement du palmaire : il dort entre deux actions (pas de trames
périodiques visibles hors interaction) ; à chaque action il envoie la commande
puis T° ambiante + état poêle.

## 5. Démodulation
`demod.py` se recale désormais sur le bit de start de chaque octet et décide
chaque bit sur la moyenne de sa moitié centrale. Résultat : 121/124 trames
valides (contre 79/124 avant) ; les 3 restantes sont des salves faibles.

## 6. Correction d'une erreur de doc
« période bit ≈ 41.7 µs » était faux : 41.7 est le nombre d'**échantillons** par
bit à 200 kéch/s. La période bit à 4800 bauds est **≈ 208 µs**.

## 7. Lecture mémoire `10 <adresse> <n>` (relevé du 2026-12-27, poêle à l'arrêt)
`10 AA NN` lit NN octets à partir de l'adresse AA ; réponse = écho + octets.
Outil : `python analysis/query.py mem=AA:N …` (HackRF émet, NESDR écoute).
Les adresses ≥ 0x20 ne répondent pas.

| Adresse | Valeur lue | Interprétation | Statut |
|---|---|---|---|
| `00` | `16` (22) | T° ambiante reçue du palmaire, °C | confirmé avec l'affichage (22°) |
| `01`–`02` | `00 00` | inconnu | — |
| `03`–`04` | `B4 05` = 1460 | **RPM** ventilateur fumées, 16 bits poids faible d'abord ; 0 à l'arrêt, apparaît ~1 min 30 après le passage en allumage (palmaire : 1410 puis ~1460) | confirmé (1460 affiché = 1460 lu) |
| `05`–`06` | `4D 00` = 77 … `86 01` = 390 | **T** de l'écran « état poêle » (fumées), 16 bits poids faible d'abord | confirmé (77, 74, 65, 121, 389 affichés) |
| `07` | `00` / `01` / `08` | statut poêle (0 arrêt, 1 après ON, 8 extinction) | confirmé |
| `08`–`0A` | `00 00 07` après ON, `00 00 02` après OFF | `0A` = second code d'état | sens à préciser |
| `12` | `2D` (45) | T° carte électronique, demi-degrés → 22,5 °C | selon MQTT2Ravelli |
| `16` | `05` | puissance en cours ? (réglée à 5) | hypothèse |
| `1E`–`1F` | `28 00` → `26 00` → `25 00` (40 → 38 → 37) | « T° fumées » selon MQTT2Ravelli ; vaut environ la moitié de `05` sans la suivre exactement, non affichée | relation avec `05` non comprise |

Écran « état poêle » du palmaire (relevé du 2026-12-27) : **T = 77** (adresse `05`),
**T SK = 22**. Origine de T SK non tranchée : trois sources valent 22 au même
moment (adresse `00`, adresse `12` / 2 = 22,5, sonde du palmaire), et dans la
capture le palmaire n'a lu que `10 01 07` pour cet écran, plage qui ne contient
aucune des trois. « SK » pourrait être « scheda » (carte), ce qui désignerait `12`.

Séquence d'allumage relevée le 2026-12-27 (`findings/allumage.log`, statut `07` / code `0A`) :
`00/00` arrêt → `01/07` attente démarrage → `09/01` éco (consigne = ambiante) →
`01/07` après consigne 26 → `03/02` allumage (22:51:26) → ventilateur à 1460 tr/min (22:53).
Suite : `05/02` flamme présente (22:57:25), T = 122, RPM 1450.
T SK : à 22:57 l'adresse `00` est passée à 23 (nouvelle ambiante envoyée par le
palmaire) alors que l'écran affichait toujours T SK = 22 et que `12` valait 44
→ **T SK = adresse `12` en demi-degrés (probable)**, pas l'adresse `00`.
Suite : `06/02` **travail** (23:07:30), T = 390, RPM retombé vers 1120–1430.
T dépasse 255 → champ 16 bits `05`–`06`. Au passage en travail, `13` passe de 0 à 5
et `16` de 5 à 1 (sens inconnu ; `16` n'est donc pas « puissance réglée »).
Brefs passages à 1 de `10` (22:58:56) et `0E` (23:03:01), sens inconnu.
L'écran « état poêle » tient donc en une requête `10 01 07` :
`01`–`02` ? · `03`–`04` RPM · `05`–`06` T · `07` statut.
**Correction** : `13` n'est pas la puissance mais le **niveau de ventilation
d'ambiance appliqué**. Relevés du 2026-12-27, poêle en travail :
ventil auto + puissance 5 → `13` = 5 ; auto + puissance 3 → 3 ; ventil 3 + puissance 5 → 3 ;
ventil 1 → 1 ; retour auto + puissance 5 → 5. En auto, le niveau suit donc la puissance.
`13` vaut 0 hors travail. Réglages relus en parallèle par `01 00 58` / `01 00 52`.
`16` = **puissance appliquée** (confirmé le 2026-12-27) : monte de 1 à 5 par pas
de ~38 s à l'entrée en travail ; après écriture puissance 3 à 23:20:11, passe à 4
(23:21:06) puis 3 (23:21:44) et s'y arrête, le RPM suivant (2280 → 1970 → 1670).
Elle suit donc le réglage avec ~1 min de retard puis un cran toutes les ~38 s.
Garde sa dernière valeur poêle éteint.
Fin de séance (23:27) : consigne 26 → 22 poêle en travail → statut `11` (17, entrée en
éco) dans les secondes qui suivent ; bascule `07 01` → statut `08` (extinction),
RPM 2420 pendant le nettoyage final.
Statuts vus ce soir : `00` arrêt, `01` attente démarrage, `03` allumage, `05` flamme
présente, `06` travail, `08` extinction, `09` éco, `11` entrée en éco.

## 8. Codes de statut et d'alarme (source : DuchkPy/MQTT2Ravelli, non vérifié sur ce poêle sauf mention)

Statut (adresse `07`, valeurs décimales) : 0 arrêt · 1 nettoyage brasier · 2 attente
granulés · 3 allumage · 5 flamme présente · 6 travail · 7 nettoyage brasier (sablier) ·
8 extinction / nettoyage final · 9 éco · 10 alarme · 11 modulation · 17 entrée en éco ·
18 pré-entrée en éco · 19 modulation H2O · 26 arrêté sur erreur (vu après AL-06).
Vus sur ce poêle : 0, 1, 3, 5, 6, 8, 9, 17.

Second code (adresse `0A`) : 0 stop · 1 pause · 2 en fonctionnement · 3 défaut ·
4 distant · 6 entrée en éco · 7 nettoyage · 8 trappe granulés ouverte · 9 attente ·
10 vérification erreur · 12 AL-06 · 14 nettoyage · 16 en fonctionnement · 17 pré-éco.

Aucune table numéro d'alarme → libellé dans ces projets (« alarm list : not yet
implemented »). Le numéro de l'alarme en cours n'est pas localisé en mémoire.

### Alarme AL 07 relevée le 2026-12-28 (22:05, provoquée par le propriétaire)

Mémoire 00..1F pendant l'alarme affichée (lecture `10 00 10` et `10 10 10`, le poêle
accepte donc des lectures de 16 octets ; rien ne répond à partir de l'adresse `20`) :

    00: 12 00 00 60 09 4C 00 19 | 00 00 03 00 02 00 00 00
    10: 00 00 2E 00 00 00 05 00 | 00 00 00 00 00 00 32 00

- `07` = `19` (25) : statut inédit, absent de la table DuchkPy ; extracteur à 2400 tr/min.
- `0A` = `03` (« défaut » chez DuchkPy).
- `0C` = `02` : toujours `00` sur les 210 relevés du 27/12 → octet lié à l'alarme.
- Le chiffre 7 n'apparaît nulle part : le lien numéro d'alarme ↔ (`07`, `0C`) reste à
  établir avec une autre alarme.
- Acquittement (indiqué par le propriétaire le 2026-12-28) : envoyer la bascule `07 01`
  (« off ») pendant l'alarme ; le poêle passe alors en extinction (statut 8).

## 9. Corrections air et pellets du menu utilisateur (capture du 2026-12-28, 22:21)

Le propriétaire a balayé toute la plage des deux réglages au palmaire ; écoute passive
à la clé SDR, 234 trames valides sur 239.

| Requête | Réponse | Sens |
|---|---|---|
| `01 00 5C` | `01 00 5C 0E 00 0A 03` | lire la correction **pellets** : min 0, max 10, valeur 3 |
| `01 00 5D` | `01 00 5D 0E 00 0A 07` | lire la correction **air** : min 0, max 10, valeur 7 |
| `02 00 5C VV` | écho | écrire `5C` (une trame par cran, comme la ventilation) |
| `02 00 5D VV` | écho | écrire `5D` |

- Échelle : 0 à 10 côté radio pour −5 à +5 à l'écran (valeur affichée = octet − 5).
  Valeurs au départ et à la fin : `5C` = 3 (−2), `5D` = 7 (+2).
- **`5C` = correction pellets, `5D` = correction air** : confirmé par le propriétaire
  (pellets à −2, air à +2 sur le palmaire).
- Séquence relevée : `5C` 3 → 0 → 10 → 3, puis `5D` 7 → 10 → 0 → 7.
- Avant d'ouvrir ces réglages le palmaire lit `01 00 43`, `01 00 21`, `01 00 17`
  (entrée du menu utilisateur, sens inconnu).
- Le palmaire lui-même répète ses requêtes : `01 00 1E` trois fois, `01 00 63` quatre
  fois, `01 00 43` quatre fois avant d'obtenir une réponse, à 200–300 ms d'intervalle.
  Le poêle manque donc aussi des trames de sa propre télécommande.

## 10. Alarme AL 05 (relevé du 2026-12-29, 10:11, HackRF + NESDR)

```
00: 0E 00 00 00 00 12 00 17 | 00 00 03 00 02 00 00 00
10: 00 00 20 00 00 00 05 00 | 00 00 00 00 00 00 0D 00
```
- Statut `07` = `17` (23), contre `19` (25) pendant l'AL 07 : **statut = 18 + numéro
  d'alarme** sur les deux alarmes vues (hypothèse à recouper sur une troisième).
- `0A` = `03` et `0C` = `02` comme pendant l'AL 07 : marqueurs « alarme », pas le numéro.
- Requêtes de réveil du palmaire relues pendant l'alarme, réponses identiques à celles
  hors alarme : `13` → `13 02 10`, `10 17 01` → `00`, `10 13 01` → `00`,
  `01 00 1E` → `10 00 01 00`, `01 00 63` → `00 00 01 00`. Elles ne portent donc pas l'alarme.
- Le palmaire lit le statut par `10 07 04` (→ `17 00 00 03`) : c'est là qu'il trouve l'alarme.
- Acquittement de l'AL 05 par `07 01` au HackRF (10:16) : accusé `07 01 00`, statut `17` → `00`
  (arrêt direct, poêle froid ; après l'AL 07 il passait en extinction).

### Alarmes du manuel R-Evolution 7-9 (rév. 1, 26/03/2018, p. 108-109)

| Code | Titre | Cause principale |
|---|---|---|
| AL 01 | Black-out | coupure de courant pendant le travail |
| AL 02 | Sonde fumée | sonde défectueuse ou débranchée |
| AL 03 | Surchauffe fumées | brasier ou passages encrassés, ventilateur tangentiel en défaut |
| AL 04 | Extracteur en panne | encodeur, alimentation ou blocage de l'extracteur |
| AL 05 | Échec allumage | réservoir vide, réglage pellets/aspiration, résistance d'allumage |
| AL 06 | Pellet terminé | réservoir vide, motoréducteur qui ne charge pas |
| AL 07 | Thermique à réarmement | thermostat de trémie, porte ou couvercle de réservoir ouvert |
| AL 08 | Dépression | conduit de fumées bouché, vacuostat |
| AL 12 | Anomalie tours extracteur | perte d'efficacité, chute de tension |
| AL 14 | Phase tarière | câblage du motoréducteur |
| AL 15 | Triac tarière | carte électronique, tension d'alimentation |
| AL 17 | No flux | débitmètre sans flux d'air (porte, tiroir à cendres, entrée d'air) |
| AL 19 | Nettoyeur défectueux | nettoyeur hors position |

Seules AL 05 (statut 23) et AL 07 (statut 25) ont été vues en radio.

## 11. Télécommandes 433,92 MHz portail / garage (capture NESDR du 2026-12-29, 21:36)

Capturées depuis la télécommande universelle KAMEUN (4 boutons, « Rolling Code 433,92 MHz »),
deux appuis par bouton. OOK/ASK.

- **Portail** : trame courte, stable, identique aux deux appuis → **code fixe**. Rejouable
  depuis la passerelle 433 ; intégrable directement à Home Assistant.
- **Garage** : trame longue (~87 ms, ~262 symboles), répétée 8× par appui. Les répétitions
  d'un même appui sont identiques au symbole près (0 écart, décodeur validé), mais **13 % des
  symboles changent entre deux appuis**, à des positions groupées → **code tournant**
  (partie fixe = identifiant + bouton, partie variable = compteur chiffré). Cohérent avec la
  KAMEUN qui est une universelle compatible rolling code : elle génère les codes successifs.

  Vérifié après coup (alignement par corrélation croisée de trames isolées, 2026-12-29) :
  deux répétitions d'un même appui = 99,2 % identiques (plancher de bruit), deux appuis
  différents = 88-90 % identiques. L'écart survit à l'alignement → changement réel, pas un
  artefact de découpage. NB : c'est la KAMEUN qui a été captée, pas la télécommande d'origine ;
  l'origine n'est donc pas certifiée tournante, mais le récepteur du garage accepte du tournant.

  Confirmé le 2026-12-29 (5 appuis, `garage5.cu8`) : trame de **64 bits**, 8-11 répétitions
  identiques par appui. **33 bits fixes** (identiques sur les 5 appuis : série + bouton) et
  **31 bits variables groupés en tête**, qui sautent de façon imprévisible (ni compteur
  croissant ni décroissant, dans les deux sens de lecture). Bloc chiffré 32 bits + identifiant
  fixe 32 bits = **signature KeeLoq** (Microchip). Rejeu impossible sans la clé fabricant :
  conclusion définitive. (Le numéro de série n'est pas noté ici : dépôt public.)

Conséquence passerelle : le portail se rejoue, le garage non (clé fabricant inconnue).
Pour le garage, actionner côté moteur (entrée contact sec, ou émetteur appairé au moteur),
pas par rejeu radio.
