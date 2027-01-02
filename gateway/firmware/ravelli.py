# Mode "ravelli" : protocole du poele Ravelli (palmaire Handheld Touch Radio) embarque.
#
# 868.3 MHz, 2-FSK +/-22 kHz, UART 4800 8N1 brut.
# Trame : BC|CB <len> 21|11 AE <payload> <CRC16/XMODEM, poids fort d'abord>.
#
# Commandes USB de ce mode :
#   Q <payload hex> [essais]  -> "A <payload de la reponse>"  |  "E ..."
#   L [ms]                    -> "F <trame hex>" par trame entendue, puis "OK <n>"
#
# La passerelle n'emet que des commandes utilisateur (voir allowed). La bascule
# marche/arret 07 01 n'est JAMAIS reemise, quel que soit le nombre d'essais demande.
import gc
import time

import micropython

import cc1101 as rf

NAME = "ravelli"
FREQ_HZ = 868_300_000
BAUD = 4800
LEAD_MS = 40            # porteuse avant le preambule
PREAMBLE = b"\x55\x55"
GAP_US = 3400           # repos entre le preambule et la trame
PATABLE = 0xC0          # ~ +10 dBm
ADDR = 0xAE
LISTEN_MS = 150         # la reponse commence < 30 ms apres la requete, dure < 60 ms

# Registres CC1101 (quartz 26 MHz) ; la frequence est posee par cc1101.set_freq
REGS = (
    (0x00, 0x0D),   # IOCFG2  : GDO2 = sortie donnees serie asynchrones
    (0x02, 0x2E),   # IOCFG0  : GDO0 haute impedance (entree donnees en emission)
    (0x07, 0x00),   # PKTCTRL1
    (0x08, 0x32),   # PKTCTRL0: mode serie asynchrone, longueur infinie, sans CRC
    (0x0B, 0x06),   # FSCTRL1 : frequence intermediaire
    (0x10, 0xC7),   # MDMCFG4 : bande RX 101 kHz, exposant du debit
    (0x11, 0x83),   # MDMCFG3 : debit 4.8 kBaud
    (0x12, 0x00),   # MDMCFG2 : 2-FSK, ni Manchester ni mot de synchro
    (0x13, 0x22),   # MDMCFG1
    (0x14, 0xF8),   # MDMCFG0
    (0x15, 0x36),   # DEVIATN : deviation 22.2 kHz
    (0x18, 0x18),   # MCSM0   : calibration automatique en quittant IDLE
    (0x19, 0x16),   # FOCCFG
    (0x1A, 0x6C),   # BSCFG
    (0x1B, 0x43),   # AGCCTRL2
    (0x1C, 0x40),   # AGCCTRL1
    (0x1D, 0x91),   # AGCCTRL0
    (0x21, 0x56),   # FREND1
    (0x22, 0x10),   # FREND0
    (0x23, 0xE9),   # FSCAL3
    (0x24, 0x2A),   # FSCAL2
    (0x25, 0x00),   # FSCAL1
    (0x26, 0x1F),   # FSCAL0
    (0x2C, 0x81),   # TEST2
    (0x2D, 0x35),   # TEST1
    (0x2E, 0x09),   # TEST0
)

# Reglages utilisateur : registre -> (min, max) de l'octet ecrit
WRITABLE = {0x53: (7, 41),      # consigne (degres)
            0x52: (1, 5),       # puissance
            0x58: (0, 6),       # ventilation (6 = auto)
            0x5C: (0, 10),      # correction pellets (affiche + 5)
            0x5D: (0, 10)}      # correction air (affiche + 5)

_out = bytearray(64)


def enter():
    rf.setup(REGS, FREQ_HZ, BAUD, PATABLE)


def crc16(data):
    c = 0
    for x in data:
        c ^= x << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


def build(payload):
    body = bytes([0x21, ADDR]) + payload
    c = crc16(body)
    return bytes([0xBC, len(body) + 2]) + body + bytes([c >> 8, c & 0xFF])


def allowed(p):
    """Vrai si le payload est une commande utilisateur connue et dans ses bornes."""
    n = len(p)
    if n == 3 and p[0] == 0x10 and 1 <= p[2] <= 16:             # lecture memoire
        return True
    if n == 3 and p[0] == 0x01 and p[1] == 0x00:                # lecture d'un reglage
        return True
    if n == 2 and p[0] == 0x07 and p[1] == 0x01:                # bascule marche/arret
        return True
    if n == 4 and p[0] == 0x02 and p[1] == 0x00 and p[2] in WRITABLE:
        lo, hi = WRITABLE[p[2]]
        return lo <= p[3] <= hi
    if n == 4 and p[0] == 0x11 and p[1] == 0x00 and p[2] == 0x01:   # temperature ambiante
        return p[3] <= 40
    return False


@micropython.viper
def _scan(buf, start: int, nbits: int, out) -> int:
    # Cherche a partir de l'echantillon start une trame BC/CB a CRC juste, en essayant
    # chaque front descendant comme bit de start. 8 echantillons par bit, repos = 1.
    # Renvoie (indice de reprise << 8) | longueur, la trame etant copiee dans out ; 0 si rien.
    b = ptr32(buf)
    o = ptr8(out)
    i = start
    lim = nbits - 84
    while i < lim:
        if ((b[(i - 1) >> 5] >> (31 - ((i - 1) & 31))) & 1) == 1 and \
                ((b[i >> 5] >> (31 - (i & 31))) & 1) == 0:
            s = i
            n = 0
            need = 2
            while n < need:
                if s + 84 > nbits:
                    break
                j = s + 4                       # milieu du bit de start : doit valoir 0
                if ((b[j >> 5] >> (31 - (j & 31))) & 1) != 0:
                    break
                j = s + 76                      # milieu du bit de stop : doit valoir 1
                if ((b[j >> 5] >> (31 - (j & 31))) & 1) == 0:
                    break
                v = 0
                for k in range(8):
                    j = s + 12 + 8 * k
                    v |= ((b[j >> 5] >> (31 - (j & 31))) & 1) << k
                o[n] = v
                n += 1
                if n == 1 and v != 0xCB and v != 0xBC:
                    break
                if n == 2:
                    if v < 5 or v > 40:
                        break
                    need = v + 2
                e = s + 80                      # start suivant attendu ici, a +/-3 pres
                s = e
                for j in range(e - 3, e + 4):
                    if ((b[(j - 1) >> 5] >> (31 - ((j - 1) & 31))) & 1) == 1 and \
                            ((b[j >> 5] >> (31 - (j & 31))) & 1) == 0:
                        s = j
                        break
            if n == need and n >= 7:
                c = 0
                for k in range(2, n - 2):
                    c ^= o[k] << 8
                    for _ in range(8):
                        if c & 0x8000:
                            c = ((c << 1) ^ 0x1021) & 0xFFFF
                        else:
                            c = (c << 1) & 0xFFFF
                if c == ((o[n - 2] << 8) | o[n - 1]):
                    return (s << 8) | n
        i += 1
    return 0


def frames(nwords):
    """Trames valides presentes dans les nwords premiers mots de la capture."""
    out = []
    pos = 1
    nbits = nwords * 32
    while True:
        r = _scan(rf.buf, pos, nbits, _out)
        if not r:
            return out
        out.append(bytes(_out[:r & 0xFF]))
        pos = r >> 8


def query(payload, tries=3):
    """Emet la requete ; renvoie le payload de la reponse du poele, ou None."""
    if payload[:2] == b"\x07\x01":
        tries = 1                       # bascule : jamais de reemission a l'aveugle
    frame = build(payload)
    k = min(3, len(payload))
    for _ in range(tries):
        gc.collect()
        rf.send(frame, LEAD_MS, PREAMBLE, GAP_US)
        n = rf.capture(LISTEN_MS)
        for f in frames(n):
            if f[0] == 0xCB and f[2] == 0x11 and f[3] == ADDR and f[4:4 + k] == payload[:k]:
                return f[4:-2]
        time.sleep_ms(80)
    return None


def hexs(b):
    return "".join("%02X" % x for x in b)


def handle(p):
    c = p[0].upper()
    if c == "Q":
        payload = bytes.fromhex(p[1])
        if not allowed(payload):
            return "E commande non autorisee"
        r = query(payload, int(p[2]) if len(p) > 2 else 3)
        return "A " + hexs(r) if r is not None else "E sans reponse"
    if c == "L":
        gc.collect()
        ms = min(int(p[1]) if len(p) > 1 else 1000, rf.max_ms())
        fs = frames(rf.capture(ms))
        for f in fs:
            print("F", hexs(f))
        return "OK %d" % len(fs)
    return "E commande inconnue en mode ravelli"
