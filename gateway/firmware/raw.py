# Mode "raw" : modem radio brut, pour explorer d'autres protocoles a 868 MHz.
#
# Le Pico emet les octets qu'on lui donne et renvoie la ligne de reception
# echantillonnee ; trames, CRC et decodage sont faits cote PC. Il demarre sur les
# reglages radio du mode ravelli (2-FSK, UART asynchrone) et tout se modifie a chaud.
#
#   T <hex> [ms]     -> "S <hex>"   emet (porteuse, preambule, repos, trame) puis ecoute
#   L [ms]           -> "S <hex>"   ecoute seule
#   FREQ <Hz>        -> "OK"        frequence porteuse (quartz corrige)
#   BAUD <n>         -> "OK"        debit UART et cadence d'echantillonnage (8 x n)
#   TXP <ms> <hex|-> <us>  -> "OK"  porteuse avant trame, preambule, repos apres preambule
#   P <hex>          -> "OK"        puissance d'emission (PATABLE)
#   REG <aa> <vv>    -> "OK"        ecrit un registre du CC1101
#   RREG <aa>        -> "R <vv>"    lit un registre (30..3D : registres d'etat)
#
# "S" : mots de 32 bits, octets de poids faible d'abord, premier echantillon dans le
# bit de poids fort, 8 echantillons par bit, repos = 1.
import gc

import cc1101 as rf
import ravelli

NAME = "raw"
_tx = [ravelli.LEAD_MS, ravelli.PREAMBLE, ravelli.GAP_US]


def enter():
    rf.setup(ravelli.REGS, ravelli.FREQ_HZ, ravelli.BAUD, ravelli.PATABLE)


def _listen(ms):
    return "S " + rf.samples_hex(rf.capture(min(ms, rf.max_ms())))


def handle(p):
    c = p[0].upper()
    if c == "T":
        frame = bytes.fromhex(p[1])
        gc.collect()
        rf.send(frame, _tx[0], _tx[1], _tx[2])
        return _listen(int(p[2]) if len(p) > 2 else 200)
    if c == "L":
        gc.collect()
        return _listen(int(p[1]) if len(p) > 1 else 200)
    if c == "FREQ":
        rf.set_freq(int(p[1]))
        return "OK"
    if c == "BAUD":
        rf.set_baud(int(p[1]))
        return "OK"
    if c == "TXP":
        _tx[0] = int(p[1])
        _tx[1] = b"" if p[2] == "-" else bytes.fromhex(p[2])
        _tx[2] = int(p[3])
        return "OK"
    if c == "P":
        rf.write_reg(0x3E, int(p[1], 16))
        return "OK"
    if c == "REG":
        rf.strobe(rf.SIDLE)
        rf.write_reg(int(p[1], 16), int(p[2], 16))
        rf.strobe(rf.SRX)
        return "OK"
    if c == "RREG":
        a = int(p[1], 16)
        return "R %02X" % (rf.read_status(a) if 0x30 <= a <= 0x3D else rf.read_reg(a))
    return "E commande inconnue en mode raw"
