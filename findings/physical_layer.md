# Couche physique — mesures confirmees

Source : capture `captures/ravelli_on.cs8` (HackRF, 2 Msps, centre 868.0 MHz,
~18 s, sequence de mise en route du poele).

| Paramètre            | Valeur mesurée                          |
|----------------------|-----------------------------------------|
| Porteuse             | 868.3 MHz (offset +300 kHz / centre)    |
| Modulation           | 2-FSK                                   |
| Déviation            | ±22 kHz                                 |
| Débit                | ≈ 4800 bauds (bit ≈ 41.7 µs, stable)    |
| Encodage ligne       | NRZ (longs runs présents → pas Manchester) |
| Préambule            | `0101…` long                            |
| Chip radio probable  | Semtech SX1211                          |

## Deux émetteurs
La liaison est bidirectionnelle. Les salves se répartissent en deux populations
selon l'offset de porteuse (tolérance quartz) :
- **A** : offset ≈ 0 Hz (réf.)
- **B** : offset ≈ −6 kHz

Dialogue : chaque trame A est immédiatement suivie d'une réponse B (≈ 60–70 ms
après). Reste à déterminer qui est le palmaire et qui est le poêle (indice :
l'émetteur le plus bavard en « idle » envoie la température ambiante).

> **Mise à jour 2026-12-27** : les deux sections ci-dessous sont obsolètes. Il n'y
> a pas de sync word : la radio transporte de l'UART brut. Voir `frame_format.md`.
> Et la période bit est ≈ 208 µs (41.7 = échantillons par bit à 200 kéch/s).

## Point ouvert sur le sync word
`frame.py` détecte un sync 24 bits sur les trames **A** :
`111010111101101100010100`. Sur les trames **B**, la zone équivalente diffère
légèrement au milieu (`…111011101100010100`). À trancher avec plus de captures :
- soit sync word différent par direction,
- soit artefact de démodulation (polarité/offset du côté B) → envisager de
  traiter A et B séparément, ou de tester l'inversion de bits sur B.

## Structure de trame (hypothèse)
`[préambule 0101…][sync word][longueur/adresse ?][payload][CRC-16 ?]`
conforme au mode paquet SX1211. Le whitening PN9 semble **désactivé** (longs runs
de `1`), donc le payload devrait être lisible une fois l'alignement octet correct.
