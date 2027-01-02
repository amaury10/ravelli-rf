# Passerelle radio USB - firmware MicroPython pour Raspberry Pi Pico + CC1101.
#
# Une ligne texte par commande sur le port serie USB, reponse sur une ligne
# (erreur : "E <message>"). Commandes communes a tous les modes :
#   I               -> "I part=00 ver=04 mode=ravelli fw=2"
#   MODE            -> "M <mode actif>"
#   MODE <nom>      -> "M <nom>"     change de mode et recharge sa configuration radio
#   MODES           -> "M ravelli raw"
# Les autres commandes sont celles du mode actif : voir ravelli.py et raw.py.
#
# Ajouter un protocole = un fichier <nom>.py avec NAME, enter() et handle(mots), puis
# l'inscrire dans MODES ci-dessous.
import sys

import cc1101 as rf
import config
import ravelli
import raw

FW = 2
MODES = {m.NAME: m for m in (ravelli, raw)}
mode = MODES.get(config.DEFAULT_MODE, ravelli)


def handle(line):
    global mode
    p = line.split()
    if not p:
        return None
    c = p[0].upper()
    if c == "I":
        return "I part=%02X ver=%02X mode=%s fw=%d" % (
            rf.read_status(0x30), rf.read_status(0x31), mode.NAME, FW)
    if c == "MODES":
        return "M " + " ".join(MODES)
    if c == "MODE":
        if len(p) > 1:
            if p[1] not in MODES:
                return "E mode inconnu"
            mode = MODES[p[1]]
            mode.enter()
        return "M " + mode.NAME
    return mode.handle(p)


mode.enter()
while True:
    try:
        line = sys.stdin.readline()
        if not line:
            continue
        rep = handle(line.strip())
        if rep:
            print(rep)
    except Exception as e:              # ne jamais planter : repondre et continuer
        print("E", e)
