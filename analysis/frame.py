#!/usr/bin/env python3
"""
Decodage des trames radio Ravelli a partir des bitstreams de demod.py.

Format etabli sur ravelli_on (voir findings/frame_format.md) :
  - La radio transporte de l'UART asynchrone brut, PAS le mode paquet SX1211 :
    chaque octet = 10 bits radio  [start=1][8 data, LSB-first, inverses][stop=0]
    (avec la polarite de demod.py : ton haut = 1). Des bits de repos (0)
    peuvent s'intercaler entre octets -> on se recale sur chaque bit de start.
  - Trame :  <BC|CB> <len> <21|11> <AE> <cmd> <data...> <CRC hi> <CRC lo>
      BC = emetteur A (requete), CB = emetteur B (reponse)
      len = nombre d'octets qui suivent (CRC inclus)
      CRC = CRC-16/XMODEM (poly 0x1021, init 0x0000) sur les octets apres <len>,
            hors CRC, poids fort en premier.
"""
import argparse
import collections


def load_bits(path):
    rows = []
    for line in open(path):
        p = line.split()
        if len(p) < 6:
            continue
        rows.append({"idx": int(p[0]), "t": float(p[1]), "dev": p[2],
                     "bits": p[5]})
    return rows


def uart_decode(bits):
    """Bits radio -> (octets, nb d'erreurs de bit de stop). Resynchro par octet."""
    out, errs, i = bytearray(), 0, 0
    while i + 10 <= len(bits):
        if bits[i] != "1":          # repos : on attend un bit de start
            i += 1
            continue
        if bits[i + 9] != "0":
            errs += 1
        out.append(sum((1 - int(bits[i + 1 + k])) << k for k in range(8)))
        i += 10
    return bytes(out), errs


def crc16_xmodem(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def parse(raw):
    """Octets bruts -> dict. 'ok' = longueur coherente ET CRC juste."""
    f = {"raw": raw, "ok": False, "why": ""}
    if len(raw) < 6:
        f["why"] = "trop court"
        return f
    f["lead"], f["len"] = raw[0], raw[1]
    body = raw[2:2 + f["len"]]
    if f["len"] < 4 or len(body) != f["len"]:
        f["why"] = "longueur"
        return f
    f["dir"], f["addr"] = body[0], body[1]
    f["payload"] = body[2:-2]
    if crc16_xmodem(body[:-2]) != (body[-2] << 8 | body[-1]):
        f["why"] = "CRC"
        return f
    f["ok"] = True
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bitfile")
    a = ap.parse_args()

    frames = []
    for r in load_bits(a.bitfile):
        raw, errs = uart_decode(r["bits"])
        f = parse(raw)
        f.update(idx=r["idx"], t=r["t"], dev=r["dev"])
        frames.append(f)
        tag = "ok " if f["ok"] else f"KO({f['why']})"
        print(f"[{f['idx']:>3} {f['t']:>8.1f}ms {f['dev']}] {tag:<12} {raw.hex(' ').upper()}")

    good = [f for f in frames if f["ok"]]
    print(f"\n{len(good)}/{len(frames)} trames valides (longueur + CRC)")

    # Echanges requete (dir 0x21) -> reponse (dir 0x11) valides et consecutifs
    pairs = collections.Counter()
    for q, r in zip(frames, frames[1:]):
        if q["ok"] and r["ok"] and q["dir"] == 0x21 and r["dir"] == 0x11:
            pairs[(q["payload"].hex(" ").upper(), r["payload"].hex(" ").upper())] += 1
    print("\nEchanges requete -> reponse (payload sans entete/CRC) :")
    for (q, r), n in sorted(pairs.items()):
        print(f"  {n}x  {q:<14} -> {r}")


if __name__ == "__main__":
    main()
