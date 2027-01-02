# Diagnostic du montage Pico + CC1101 (a lancer par : python -m mpremote connect COM7 run gateway/diag_pico.py)
# 1) SPI : identite, relecture des registres ecrits, etat de la radio
# 2) GDO2 (GP21) et GDO0 (GP20) : niveaux forces 0/1 puis horloge, lus en GPIO
# 3) RSSI au repos
from machine import Pin, SPI
import time
cs = Pin(17, Pin.OUT, value=1)
spi = SPI(0, baudrate=1_000_000, polarity=0, phase=0, sck=Pin(18), mosi=Pin(19), miso=Pin(16))
def xfer(b):
    buf = bytearray(b); cs.value(0); spi.write_readinto(buf, buf); cs.value(1); return buf
def strobe(c): return xfer(bytes([c]))[0]
def wreg(a, v): xfer(bytes([a, v]))
def rreg(a): return xfer(bytes([a | 0x80, 0]))[1]
def rstat(a): return xfer(bytes([a | 0xC0, 0]))[1]
CONFIG = ((0x00,0x0D),(0x02,0x2E),(0x07,0x00),(0x08,0x32),(0x0B,0x06),(0x0D,0x21),(0x0E,0x65),(0x0F,0x6A),
 (0x10,0xC7),(0x11,0x83),(0x12,0x00),(0x13,0x22),(0x14,0xF8),(0x15,0x36),(0x18,0x18),(0x19,0x16),(0x1A,0x6C),
 (0x1B,0x43),(0x1C,0x40),(0x1D,0x91),(0x21,0x56),(0x22,0x10),(0x23,0xE9),(0x24,0x2A),(0x25,0x00),(0x26,0x1F),
 (0x2C,0x81),(0x2D,0x35),(0x2E,0x09))
cs.value(0); time.sleep_ms(1); cs.value(1); time.sleep_ms(1)
strobe(0x30); time.sleep_ms(10)
print("part=%02X ver=%02X" % (rstat(0x30), rstat(0x31)))
for a, v in CONFIG: wreg(a, v)
bad = [(a, v, rreg(a)) for a, v in CONFIG if rreg(a) != v]
print("relecture registres:", "OK (%d)" % len(CONFIG) if not bad else bad)
def edges(pin, ms=200):
    p = Pin(pin, Pin.IN); n = 0; last = p.value(); hi = 0; tot = 0
    end = time.ticks_add(time.ticks_ms(), ms)
    while time.ticks_diff(end, time.ticks_ms()) > 0:
        v = p.value(); tot += 1; hi += v
        if v != last: n += 1; last = v
    return n, hi, tot
for name, reg, pin in (("GDO2", 0x00, 21), ("GDO0", 0x02, 20)):
    r = []
    for cfg in (0x2F, 0x6F, 0x2F, 0x6F):          # force a 0, force a 1, deux fois
        wreg(reg, cfg); time.sleep_ms(5); r.append(Pin(pin, Pin.IN).value())
    wreg(reg, 0x3F); time.sleep_ms(5)             # horloge quartz/192 (~135 kHz)
    e = edges(pin)
    # meme essai avec tirage interne, pour voir une broche en l'air
    wreg(reg, 0x2E); time.sleep_ms(5)
    up = Pin(pin, Pin.IN, Pin.PULL_UP).value(); dn = Pin(pin, Pin.IN, Pin.PULL_DOWN).value()
    print("%s sur GP%d : force 0/1/0/1 -> %s ; horloge : %d fronts, %d/%d hauts ; haute-Z tirage haut=%d bas=%d"
          % (name, pin, r, e[0], e[1], e[2], up, dn))
wreg(0x00, 0x0D); wreg(0x02, 0x2E)
strobe(0x36); strobe(0x34); time.sleep_ms(20)
print("MARCSTATE=%02X (0D = reception)" % (rstat(0x35) & 0x1F))
def rssi():
    v = rstat(0x34); return (v - 256 if v >= 128 else v) / 2 - 74
s = []
for _ in range(200): s.append(rssi()); time.sleep_ms(5)
print("RSSI repos : min %.0f  moy %.0f  max %.0f dBm" % (min(s), sum(s) / len(s), max(s)))
e = edges(21, 500)
print("GDO2 en reception (bruit) : %d fronts en 500 ms, %d/%d hauts" % e)
