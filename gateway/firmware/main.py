# Passerelle Ravelli - firmware MicroPython pour Raspberry Pi Pico + CC1101.
#
# Le Pico est un modem radio "bete" : il emet les octets qu'on lui donne et renvoie
# ceux qu'il entend. Trames, CRC et decodage sont faits cote PC (ravelli_usb.py).
#
# Radio : 868.3 MHz, 2-FSK +/-22 kHz, UART 4800 8N1 brut (CC1101 en mode serie
# asynchrone). Repos de la liaison = ton BAS, d'ou l'inversion des broches UART.
#
# Protocole USB (une ligne texte par commande, reponse sur une ligne) :
#   I                 -> "I part=00 ver=14"          identite du CC1101
#   T <hex> [ms]      -> "R <hex>"                   emet la trame, ecoute ms (defaut 200)
#   L [ms]            -> "R <hex>"                   ecoute seule
#   P <hex>           -> "OK"                        puissance d'emission (PATABLE)
# Erreur -> "E <message>"
import sys
import time

from machine import Pin, SPI, UART

# --- Cablage (voir README) ---------------------------------------------------
PIN_SCK, PIN_MOSI, PIN_MISO, PIN_CS = 18, 19, 16, 17
PIN_TX = 0      # UART0 TX -> GDO0 du CC1101 (donnees a emettre)
PIN_RX = 1      # UART0 RX <- GDO2 du CC1101 (donnees recues)

# --- Parametres radio ----------------------------------------------------------
BAUD = 4800
LEAD_MS = 40            # porteuse (ton bas) avant le preambule
GAP_US = 3400           # repos entre "55 55" et la trame
PATABLE = 0xC0          # ~ +10 dBm a 868 MHz

# Registres CC1101 (quartz 26 MHz)
CONFIG = (
    (0x00, 0x0D),   # IOCFG2  : GDO2 = sortie donnees serie asynchrones
    (0x02, 0x2E),   # IOCFG0  : GDO0 haute impedance (entree donnees en emission)
    (0x07, 0x00),   # PKTCTRL1: pas d'adresse, pas d'octets de statut
    (0x08, 0x32),   # PKTCTRL0: mode serie asynchrone, longueur infinie, sans CRC
    (0x0B, 0x06),   # FSCTRL1 : frequence intermediaire
    (0x0D, 0x21),   # FREQ2   \
    (0x0E, 0x65),   # FREQ1    > 868.300 MHz
    (0x0F, 0x6A),   # FREQ0   /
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
    (0x22, 0x10),   # FREND0  : PATABLE index 0
    (0x23, 0xE9),   # FSCAL3
    (0x24, 0x2A),   # FSCAL2
    (0x25, 0x00),   # FSCAL1
    (0x26, 0x1F),   # FSCAL0
    (0x2C, 0x81),   # TEST2
    (0x2D, 0x35),   # TEST1
    (0x2E, 0x09),   # TEST0
)
SRES, SRX, STX, SIDLE = 0x30, 0x34, 0x35, 0x36

cs = Pin(PIN_CS, Pin.OUT, value=1)
spi = SPI(0, baudrate=1_000_000, polarity=0, phase=0,
          sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI), miso=Pin(PIN_MISO))
uart = UART(0, baudrate=BAUD, bits=8, parity=None, stop=1,
            tx=Pin(PIN_TX), rx=Pin(PIN_RX), rxbuf=512,
            invert=UART.INV_TX | UART.INV_RX)


def _xfer(data):
    buf = bytearray(data)
    cs.value(0)
    spi.write_readinto(buf, buf)
    cs.value(1)
    return buf


def strobe(cmd):
    _xfer(bytes([cmd]))


def write_reg(addr, val):
    _xfer(bytes([addr, val]))


def read_status(addr):
    return _xfer(bytes([addr | 0xC0, 0]))[1]


def radio_init():
    cs.value(0)
    time.sleep_ms(1)
    cs.value(1)
    time.sleep_ms(1)
    strobe(SRES)
    time.sleep_ms(10)
    for addr, val in CONFIG:
        write_reg(addr, val)
    write_reg(0x3E, PATABLE)
    strobe(SRX)


def listen(ms):
    uart.read()                             # vide ce qui traine
    out = bytearray()
    end = time.ticks_add(time.ticks_ms(), ms)
    while time.ticks_diff(end, time.ticks_ms()) > 0:
        chunk = uart.read()
        if chunk:
            out += chunk
        else:
            time.sleep_ms(2)
    return out


def transmit(frame, ms):
    strobe(SIDLE)
    strobe(STX)                             # porteuse sur le ton bas (ligne au repos)
    time.sleep_ms(LEAD_MS)
    uart.write(b"\x55\x55")
    uart.flush()
    time.sleep_us(GAP_US)
    uart.write(frame)
    uart.flush()
    time.sleep_ms(1)
    strobe(SRX)                             # bascule directe emission -> reception
    return listen(ms)


def hexs(b):
    return "".join("%02X" % x for x in b)


def handle(line):
    p = line.split()
    if not p:
        return None
    c = p[0].upper()
    if c == "I":
        return "I part=%02X ver=%02X" % (read_status(0x30), read_status(0x31))
    if c == "T":
        frame = bytes.fromhex(p[1])
        ms = int(p[2]) if len(p) > 2 else 200
        return "R " + hexs(transmit(frame, ms))
    if c == "L":
        return "R " + hexs(listen(int(p[1]) if len(p) > 1 else 200))
    if c == "P":
        write_reg(0x3E, int(p[1], 16))
        return "OK"
    return "E commande inconnue"


radio_init()
while True:
    try:
        line = sys.stdin.readline()
        if not line:
            continue
        rep = handle(line.strip())
        if rep:
            print(rep)
    except Exception as e:                  # ne jamais planter : repondre et continuer
        print("E", e)
