#!/usr/bin/env python3
"""
Emetteur : fabrique une salve « palmaire » (FSK, UART 4800 8N1) et l'emet au HackRF.

Salve reproduite d'apres captures/ravelli.cs8 :
  porteuse ton bas ~40 ms | 55 55 | repos 17.5 bits | BC len 21 AE <payload> CRC | repos

  python analysis/tx.py status                # 10 07 04 (lecture etat)
  python analysis/tx.py consigne 23
  python analysis/tx.py puissance 3
  python analysis/tx.py ventilation 6         # 6 = auto
  python analysis/tx.py ambiante 21           # temperature ambiante, a la place du palmaire
  python analysis/tx.py pellets -2            # correction pellets -5..+5 (air : idem)
  python analysis/tx.py onoff                 # BASCULE : lire l'etat avant
  python analysis/tx.py lire 53               # lecture registre 53/52/58
  python analysis/tx.py mem 1E:2              # lecture memoire, 2 octets a 0x1E
Ajouter --send pour emettre (sinon : ecrit seulement le .cs8).

Seules les commandes utilisateur sont acceptees (pas de menu technicien).
"""
import argparse
import subprocess
import sys

import numpy as np

sys.path.insert(0, __file__.rsplit("analysis", 1)[0] + "analysis")
from frame import crc16_xmodem  # noqa: E402

FS = 2_000_000
CENTER_HZ = 868_000_000
CARRIER = 300_500.0        # porteuse palmaire / centre (Hz)
DEV = 22_200.0
BAUD = 4800.0
ADDR = 0xAE


def payload_for(cmd, val):
    if cmd == "status":
        return bytes([0x10, 0x07, 0x04])
    if cmd == "onoff":
        return bytes([0x07, 0x01])
    if cmd == "mem":                    # lecture memoire : 10 <adresse> <n octets>
        addr, n = (int(x, 16) for x in val.split(":"))
        if not (0 <= addr <= 0xFF and 1 <= n <= 8):
            raise SystemExit("mem AA:N avec N de 1 a 8")
        return bytes([0x10, addr, n])
    if cmd == "lire":
        reg = int(val, 16)
        if reg not in (0x53, 0x52, 0x58, 0x5C, 0x5D):
            raise SystemExit("registre lisible : 53, 52, 58, 5C ou 5D")
        return bytes([0x01, 0x00, reg])
    v = int(val)
    if cmd == "ambiante":               # temperature ambiante, comme le palmaire
        if not 0 <= v <= 40:
            raise SystemExit("ambiante hors plage 0..40")
        return bytes([0x11, 0x00, 0x01, v])
    if cmd in ("pellets", "air"):       # corrections du menu utilisateur, -5..+5
        if not -5 <= v <= 5:
            raise SystemExit(f"{cmd} hors plage -5..5")
        return bytes([0x02, 0x00, 0x5C if cmd == "pellets" else 0x5D, v + 5])
    lim = {"consigne": (0x53, 7, 41), "puissance": (0x52, 1, 5),
           "ventilation": (0x58, 0, 6)}[cmd]
    if not lim[1] <= v <= lim[2]:
        raise SystemExit(f"{cmd} hors plage {lim[1]}..{lim[2]}")
    return bytes([0x02, 0x00, lim[0], v])


def build_frame(payload, addr=ADDR):
    body = bytes([0x21, addr]) + payload
    crc = crc16_xmodem(body)
    body += bytes([crc >> 8, crc & 0xFF])
    return bytes([0xBC, len(body)]) + body


def uart_bits(data):
    """Polarite radio : start=1 (ton haut), data inversees LSB-first, stop=0."""
    out = []
    for b in data:
        out.append(1)
        out += [1 - ((b >> k) & 1) for k in range(8)]
        out.append(0)
    return out


def burst(frame, lead_ms=40.0, amp=100.0):
    """Salve complexe (sans silence autour) pour une trame."""
    spb = FS / BAUD
    chunks = [(0, lead_ms * 1e-3 * FS)]
    chunks += [(b, spb) for b in uart_bits(b"\x55\x55")]
    chunks.append((0, 17.5 * spb))
    chunks += [(b, spb) for b in uart_bits(frame)]
    chunks.append((0, 4 * spb))
    edges = np.cumsum([c[1] for c in chunks])
    n = int(edges[-1])
    idx = np.searchsorted(edges, np.arange(n), side="right")
    lvl = np.array([c[0] for c in chunks], dtype=np.float64)[idx] * 2 - 1
    k = int(spb / 5)                        # adoucit les transitions de frequence
    lvl = np.convolve(lvl, np.ones(k) / k, "same")
    phase = 2 * np.pi * np.cumsum(CARRIER + DEV * lvl) / FS
    return amp * np.exp(1j * phase)


def modulate(frames, gap_ms=300.0):
    """Une ou plusieurs trames -> echantillons int8 I/Q, separees par du silence."""
    if isinstance(frames, (bytes, bytearray)):
        frames = [frames]
    pad = np.zeros(int(0.1 * FS), dtype=complex)
    gap = np.zeros(int(gap_ms * 1e-3 * FS), dtype=complex)
    parts = [pad]
    for f in frames:
        parts += [burst(f), gap]
    iq = np.concatenate(parts + [pad])
    out = np.empty(2 * len(iq), dtype=np.int8)
    out[0::2] = np.round(iq.real)
    out[1::2] = np.round(iq.imag)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["status", "onoff", "lire", "mem", "consigne",
                                    "puissance", "ventilation", "ambiante",
                                    "pellets", "air"])
    ap.add_argument("val", nargs="?")
    ap.add_argument("--out", default="tx.cs8")
    ap.add_argument("--send", action="store_true", help="emettre au HackRF")
    ap.add_argument("--gain", type=int, default=40, help="gain TX VGA 0..47")
    a = ap.parse_args()

    frame = build_frame(payload_for(a.cmd, a.val))
    modulate(frame).tofile(a.out)
    print("trame :", frame.hex(" ").upper(), "->", a.out)
    if a.send:
        subprocess.run(["hackrf_transfer", "-t", a.out, "-f", str(CENTER_HZ),
                        "-s", str(FS), "-x", str(a.gain)], check=True)


if __name__ == "__main__":
    main()
