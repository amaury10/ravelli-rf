# Projet — Reverse-engineering radio du poêle Ravelli R-Evolution 9

## But
Décoder la liaison radio 868 MHz entre le palmaire « Handheld Touch Radio » et le
poêle à granulés Ravelli R-Evolution 9, pour à terme piloter le poêle depuis la
domotique (Home Assistant via MQTT) **sans débrancher le palmaire**.

Matériel perso du propriétaire, télécommande perso. Rien d'illégal : on décode
sa propre liaison domestique pour l'automatiser.

## Contexte matériel (confirmé)
- Transceiver probable : **Semtech SX1211** (identifié sur des projets voisins :
  Ravelli Gateway Arduino, et chaudière Frisquet qui utilise le même chip).
- SDR de capture : **HackRF One** sous Windows (outils `hackrf_transfer`,
  visualisation SDR++ / URH).
- Il existe deux projets filaires (prise série du palmaire, PAS la radio) qui
  documentent le protocole applicatif poêle ⇄ palmaire :
  - `DuchkPy/Python2Ravelli` (archivé déc. 2025)
  - `DuchkPy/MQTT2Ravelli`
  Hypothèse de travail : **le payload radio encapsule les mêmes trames que la
  liaison série**. À vérifier.

## Couche physique (mesurée sur capture `ravelli_on.cs8`, 2 Msps, centre 868.0 MHz)
- Modulation : **FSK 2-FSK**, déviation **±22 kHz**.
- Porteuse : **868.3 MHz** (≈ +300 kHz dans la capture).
- Débit : **≈ 4800 bauds** (période bit ≈ 41.7 µs, très stable).
- Encodage : **NRZ** (présence de longs runs `11111111` → whitening probablement
  OFF ; Manchester exclu à ce niveau). À confirmer.
- Préambule `0101…` long, suivi d'un mot de synchro commun à toutes les trames.
- **Deux émetteurs** distinguables par leur offset de porteuse :
  - « A » : offset de porteuse ≈ 0 (réf.) → un côté de la liaison
  - « B » : offset ≈ −6 kHz → l'autre côté
  - Dialogue bidirectionnel : chaque trame A est suivie d'une réponse B.

## Format de trame (établi le 2026-12-27, voir findings/frame_format.md)
- La radio transporte de l'**UART 4800 8N1 brut** (10 bits radio par octet), PAS
  le mode paquet SX1211 : pas de sync word, pas de whitening, pas de CRC matériel.
  Les points 1 à 4 de la liste ci-dessous sont donc **résolus/caducs**.
- Trame : `<BC|CB> <len> <21|11> <AE> <cmd> <data…> <CRC16 XMODEM, BE>`.
  À partir de `21`/`11` c'est la trame série DuchkPy, avec `AE` au lieu de `00`
  (probable identifiant d'appairage).
- A = palmaire (requêtes `21`), B = poêle (réponses `11`).
- Période bit = 208 µs (le « 41.7 µs » plus haut est une erreur : 41.7 échantillons).
- Commandes d'écriture confirmées (capture `ravelli.cs8`) : consigne `02 00 53 TT`,
  puissance `02 00 52 PP`, ventilation `02 00 58 FF` (6 = auto), on/off `07 01`
  (bascule), état `10 07 04`. Démodulation fiable (121/124).
- **Émission validée le 2026-12-27** : `analysis/tx.py consigne 23 --send` (HackRF,
  gain TX 40, sans ampli) → le palmaire affiche 23. `tx.py` n'accepte que les
  commandes utilisateur.
- **Requête/réponse validée le 2026-12-27** : HackRF en émission + clé NESDR Smart
  en écoute (`tools/rtl-sdr/x64/rtl_sdr.exe -f 868000000 -s 2000000 -g 30`, sortie
  uint8 à convertir en int8 pour `demod.py`). `status` → réponse du poêle décodée,
  CRC juste.
- **Passerelle retenue par le propriétaire (2026-12-27)** : passerelle **USB**,
  Raspberry Pi Pico (ou équivalent) + CC1101, plutôt qu'un ESP32 Wi-Fi. Il a 3
  modules CC1101 version 433 MHz (commandés par erreur) : utilisables pour
  prototyper à courte portée, antenne à remplacer par un brin de 8,2 cm.
- **Exigence (2026-12-27)** : la passerelle Pico doit être compatible Home
  Assistant (mode d'intégration à choisir selon son installation HA).
- Carte mémoire du poêle (RPM, T, statut, ventilation et puissance appliquées) :
  voir findings/frame_format.md §7. Arrêter `log_mem.py` par son fichier `.stop`,
  jamais en tuant le processus (sinon `hackrf_transfer` verrouille le HackRF).
- Reste : firmware de la passerelle, pont MQTT/Home Assistant, registres inconnus,
  sens de `AE`.

## Ce qui reste à faire (liste d'origine — points 1 à 4 caducs)
1. **Figer le mot de synchro** (longueur exacte en bits) en recoupant toutes les
   trames. `analysis/frame.py` en a une première estimation.
2. **Réaligner les octets** à partir de la fin du sync word (tester MSB-first ET
   LSB-first — le SX1211 peut faire les deux).
3. **Tester le de-whitening PN9** du SX1211 si le payload paraît aléatoire
   (fonction fournie dans `frame.py`).
4. **Trouver le CRC** : le SX1211 ajoute un CRC-16 en fin de trame. Brute-forcer
   les variantes (CCITT/XMODEM, IBM/ANSI) sur différentes plages d'octets
   jusqu'à ce que les 2 derniers octets tombent juste. `frame.py` a un squelette.
5. **Corréler le payload** avec les trames série de Python2Ravelli/MQTT2Ravelli
   (champs : on/off, consigne, température ambiante, puissance 1-5, ventilateur).
6. Identifier les champs variables : adresse d'appairage (octets fixes), compteur
   éventuel, et le(s) octet(s) qui suivent consigne / puissance / température.

## Captures à demander au propriétaire (voir findings/captures.md)
- **`ravelli_idle.cs8`** : plusieurs minutes sans toucher au palmaire → les trames
  périodiques de température ambiante, idéales pour caler le format.
- **`ravelli_consigne_plus.cs8`** : uniquement consigne +1, répétée 3×, pour
  isoler le champ consigne.
- Idem puissance +1, on, off. Noter l'état affiché avant/après chaque action.

## Contraintes / prudence
- Ne jouer (émettre) que des **commandes utilisateur**, jamais le menu technicien
  (combustion). Laisser les sécurités du poêle faire leur travail.
- Pendant les essais d'émission, prévoir de retirer les piles du palmaire pour
  éviter deux maîtres sur la même adresse.
- Datasheet SX1211 (registres bitrate/fdev/sync/whitening/CRC) = référence clé.

## Lancer l'analyse
```bash
pip install -r requirements.txt
python analysis/demod.py captures/ravelli_on.cs8 --out bits_on.txt
python analysis/frame.py bits_on.txt
```
