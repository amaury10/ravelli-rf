#!/usr/bin/env python3
"""
Pilotage du poele via la passerelle USB (Pico + CC1101, firmware/main.py).

  python gateway/ravelli_usb.py --port COM5 info
  python gateway/ravelli_usb.py --port COM5 etat
  python gateway/ravelli_usb.py --port COM5 status mem=01:7 lire=53
  python gateway/ravelli_usb.py --port COM5 consigne=23
Memes commandes que analysis/query.py (HackRF + NESDR), plus 'info' et 'etat'.
"""
import argparse
import os
import sys

import serial

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "analysis"))
import frame as fr  # noqa: E402
import tx  # noqa: E402

STATUTS = {0x00: "arret", 0x01: "attente demarrage", 0x03: "allumage",
           0x05: "flamme presente", 0x06: "travail", 0x08: "extinction",
           0x09: "eco", 0x11: "entree en eco"}


def find_response(raw, req):
    """Cherche dans les octets recus (bruit compris) une reponse valide a `req`."""
    k = min(3, len(req))
    for i in range(len(raw)):
        if raw[i] != 0xCB:
            continue
        f = fr.parse(raw[i:i + 2 + raw[i + 1]] if i + 1 < len(raw) else b"")
        if f["ok"] and f["dir"] == 0x11 and f["payload"][:k] == req[:k]:
            return f["payload"]
    return None


class Gateway:
    def __init__(self, port):
        self.ser = serial.Serial(port, 115200, timeout=2)
        self.ser.reset_input_buffer()

    def _cmd(self, line):
        self.ser.write((line + "\n").encode())
        while True:
            rep = self.ser.readline().decode(errors="replace").strip()
            if not rep:
                raise TimeoutError("pas de reponse de la passerelle")
            if rep[0] in "IRE" or rep == "OK":
                return rep

    def info(self):
        return self._cmd("I")

    def query(self, payload, tries=3, listen_ms=200):
        """Envoie une requete, renvoie le payload de la reponse (ou None)."""
        frame = tx.build_frame(payload)
        for _ in range(tries):
            rep = self._cmd(f"T {frame.hex()} {listen_ms}")
            if rep.startswith("E"):
                raise RuntimeError(rep)
            resp = find_response(bytes.fromhex(rep[2:]), payload)
            if resp is not None:
                return resp
            if payload[:2] == b"\x07\x01":
                break           # bascule on/off : ne JAMAIS reemettre a l'aveugle
        return None

    def etat(self):
        a = self.query(bytes([0x10, 0x00, 0x08]))
        b = self.query(bytes([0x10, 0x10, 0x08]))
        if a is None or b is None:
            return None
        a, b = a[3:], b[3:]
        return {"ambiante": a[0], "rpm": a[3] | a[4] << 8, "T": a[5] | a[6] << 8,
                "statut": a[7], "statut_txt": STATUTS.get(a[7], "?"),
                "T_SK": b[2] / 2, "ventilation": b[3], "puissance": b[6]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True, help="port serie du Pico (ex. COM5)")
    ap.add_argument("cmds", nargs="+")
    a = ap.parse_args()
    gw = Gateway(a.port)
    for c in a.cmds:
        if c == "info":
            print(gw.info())
        elif c == "etat":
            e = gw.etat()
            print(e if e else "(pas de reponse)")
        else:
            name, val = (c.split("=", 1) + [None])[:2]
            req = tx.payload_for(name, val)
            resp = gw.query(req)
            print(f"{req.hex(' ').upper():<12} -> "
                  f"{resp.hex(' ').upper() if resp else '(pas de reponse)'}")


if __name__ == "__main__":
    main()
