# Pilote CC1101 en mode serie asynchrone, commun a tous les modes de la passerelle.
#
# Emission : un UART materiel pousse les octets sur GDO0.
# Reception : GDO2 est echantillonnee par PIO a 8 points par bit ; le decoupage en
# octets est fait par logiciel (par le mode, ou par le PC en mode "raw"), ce qui
# evite de dependre d'un repos avant la trame.
import array
import time
from binascii import hexlify

import rp2
from machine import Pin, SPI, UART

import config

# --- Cablage (voir README) ---------------------------------------------------
PIN_SCK, PIN_MOSI, PIN_MISO, PIN_CS = 18, 19, 16, 17
PIN_TX = 20     # UART1 TX -> GDO0 (donnees a emettre)
PIN_RX = 21     # GDO2 (donnees recues)

XTAL_HZ = 26_000_000
OVERSAMPLE = 8
MAX_WORDS = 2400                # 76800 echantillons : 2 s a 4800 bauds
SRES, SRX, STX, SIDLE = 0x30, 0x34, 0x35, 0x36

cs = Pin(PIN_CS, Pin.OUT, value=1)
spi = SPI(0, baudrate=1_000_000, polarity=0, phase=0,
          sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI), miso=Pin(PIN_MISO))
buf = array.array("I", bytes(4 * MAX_WORDS))
uart = None
sm = None
baud = 0


def _xfer(data):
    b = bytearray(data)
    cs.value(0)
    spi.write_readinto(b, b)
    cs.value(1)
    return b


def strobe(cmd):
    _xfer(bytes([cmd]))


def write_reg(addr, val):
    _xfer(bytes([addr, val]))


def read_reg(addr):
    return _xfer(bytes([addr | 0x80, 0]))[1]


def read_status(addr):
    return _xfer(bytes([addr | 0xC0, 0]))[1]


def set_freq(hz):
    """Frequence porteuse en Hz, correction du quartz du module appliquee."""
    f = ((hz + config.FREQ_CORR_HZ) * 65536 + XTAL_HZ // 2) // XTAL_HZ
    strobe(SIDLE)
    write_reg(0x0D, (f >> 16) & 0xFF)
    write_reg(0x0E, (f >> 8) & 0xFF)
    write_reg(0x0F, f & 0xFF)
    strobe(SRX)


@rp2.asm_pio(in_shiftdir=rp2.PIO.SHIFT_LEFT, autopush=True, push_thresh=32,
             fifo_join=rp2.PIO.JOIN_RX)
def _sampler():
    in_(pins, 1)


def set_baud(b):
    """Debit de la liaison : regle l'UART d'emission et l'echantillonneur."""
    global uart, sm, baud
    baud = b
    # Repos de la liaison = ton bas : broches inversees. L'inversion de l'entree vaut
    # aussi pour l'echantillonneur, qui voit donc repos = 1 comme un UART ordinaire.
    uart = UART(1, baudrate=b, bits=8, parity=None, stop=1,
                tx=Pin(PIN_TX), rx=Pin(PIN_RX), rxbuf=64,
                invert=UART.INV_TX | UART.INV_RX)
    sm = rp2.StateMachine(0, _sampler, freq=b * OVERSAMPLE, in_base=Pin(PIN_RX))


def setup(regs, freq_hz, baudrate, patable):
    """Remet le CC1101 a zero et charge la configuration radio d'un mode."""
    cs.value(0)
    time.sleep_ms(1)
    cs.value(1)
    time.sleep_ms(1)
    strobe(SRES)
    time.sleep_ms(10)
    for addr, val in regs:
        write_reg(addr, val)
    write_reg(0x3E, patable)
    set_baud(baudrate)
    set_freq(freq_hz)


def max_ms():
    return MAX_WORDS * 32000 // (baud * OVERSAMPLE)


def capture(ms):
    """Echantillonne la ligne pendant ms ; renvoie le nombre de mots remplis dans buf."""
    n = min(MAX_WORDS, ms * baud * OVERSAMPLE // 32000 + 1)
    sm.restart()
    while sm.rx_fifo():
        sm.get()
    sm.active(1)
    b = buf
    get = sm.get
    for i in range(n):
        b[i] = get()
    sm.active(0)
    return n


def samples_hex(n):
    return hexlify(memoryview(buf)[:n]).decode()


def send(frame, lead_ms, preamble, gap_us):
    """Porteuse pendant lead_ms, preambule, repos gap_us, trame, retour en reception."""
    strobe(SIDLE)
    strobe(STX)                 # porteuse sur le ton bas (ligne au repos)
    time.sleep_ms(lead_ms)
    if preamble:
        uart.write(preamble)
        uart.flush()
        time.sleep_us(gap_us)
    uart.write(frame)
    uart.flush()
    time.sleep_ms(1)
    strobe(SRX)                 # bascule directe emission -> reception
