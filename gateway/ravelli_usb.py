#!/usr/bin/env python3
"""
Pilotage du poele via la passerelle USB (Pico + CC1101, gateway/firmware/).

  python gateway/ravelli_usb.py --port COM7 info
  python gateway/ravelli_usb.py --port COM7 etat
  python gateway/ravelli_usb.py --port COM7 status mem=01:7 lire=53
  python gateway/ravelli_usb.py --port COM7 consigne=23
  python gateway/ravelli_usb.py --port COM7 ecoute=1500      # trames entendues en 1,5 s
Memes commandes que analysis/query.py (HackRF + NESDR), plus info, etat et ecoute.

Le protocole (trames, CRC, reessais, liste des commandes autorisees) est dans le Pico,
mode "ravelli" : ce module n'a besoin que de pyserial. frames_from_samples() sert au
mode "raw" du Pico, pour decoder sur le PC ce qu'il a echantillonne.
"""
import argparse
import os
import sys

import serial

STATUTS = {0x00: "arret", 0x01: "attente demarrage", 0x03: "allumage",
           0x05: "flamme presente", 0x06: "travail", 0x08: "extinction",
           0x09: "eco", 0x11: "entree en eco"}


def crc16(data):
    c = 0
    for x in data:
        c ^= x << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


OVERSAMPLE = 8


def _byte_at(b, s):
    """Octet UART dont le bit de start commence a l'indice s (repos = 1), ou None."""
    c = OVERSAMPLE // 2
    if s + 10 * OVERSAMPLE > len(b) or b[s + c]:
        return None
    if not b[s + 9 * OVERSAMPLE + c]:
        return None
    return sum(b[s + (k + 1) * OVERSAMPLE + c] << k for k in range(8))


def frames_from_samples(hexwords):
    """Trames valides (CRC juste) trouvees dans une capture "S" de la passerelle.

    Essaie chaque front descendant comme debut de trame : aucun besoin d'un repos
    avant l'octet BC/CB, contrairement a un UART materiel.
    """
    raw = bytes.fromhex(hexwords)
    b = []
    for i in range(0, len(raw) - 3, 4):
        w = int.from_bytes(raw[i:i + 4], "little")
        b.extend((w >> (31 - k)) & 1 for k in range(32))
    out = []
    i = 1
    while i < len(b) - 10 * OVERSAMPLE:
        if b[i - 1] == 1 and b[i] == 0:
            s, data = i, []
            while True:
                v = _byte_at(b, s)
                if v is None:
                    break
                data.append(v)
                if len(data) == 1 and v not in (0xBC, 0xCB):
                    break
                if len(data) >= 2 and not 3 <= data[1] <= 40:
                    break
                if len(data) >= 2 and len(data) == data[1] + 2:
                    break
                e = s + 10 * OVERSAMPLE         # start suivant attendu ici, a +/-3 pres
                s = next((j for j in range(e - 3, e + 4)
                          if j < len(b) and b[j - 1] == 1 and b[j] == 0), e)
            if (len(data) >= 5 and len(data) == data[1] + 2
                    and crc16(bytes(data[2:-2])) == (data[-2] << 8 | data[-1])):
                out.append(bytes(data))
                i = s + 10 * OVERSAMPLE
                continue
        i += 1
    return out


class Gateway:
    def __init__(self, port):
        self.ser = serial.Serial(port, 115200, timeout=5)
        self.ser.reset_input_buffer()
        rep = self._cmd("MODE ravelli")
        if rep != "M ravelli":
            raise RuntimeError(f"passerelle : reponse inattendue a MODE ravelli : {rep!r}")

    def _cmd(self, line):
        self.ser.write((line + "\n").encode())
        rep = self.ser.readline().decode(errors="replace").strip()
        if not rep:
            raise TimeoutError("pas de reponse de la passerelle")
        return rep

    def info(self):
        return self._cmd("I")

    def query(self, payload, tries=3):
        """Envoie une requete, renvoie le payload de la reponse (ou None).

        Le Pico refuse ce qui n'est pas une commande utilisateur et ne reemet jamais
        la bascule marche/arret.
        """
        rep = self._cmd(f"Q {payload.hex()} {tries}")
        if rep.startswith("A "):
            return bytes.fromhex(rep[2:])
        if rep == "E sans reponse":
            return None
        raise RuntimeError(rep)

    def listen(self, ms=1000):
        """Trames valides entendues pendant ms (palmaire et poele)."""
        self.ser.write(f"L {ms}\n".encode())
        out = []
        while True:
            rep = self.ser.readline().decode(errors="replace").strip()
            if rep.startswith("F "):
                out.append(bytes.fromhex(rep[2:]))
            elif rep.startswith("OK"):
                return out
            else:
                raise RuntimeError(rep or "pas de reponse de la passerelle")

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
    ap.add_argument("--port", required=True, help="port serie du Pico (ex. COM7)")
    ap.add_argument("cmds", nargs="+")
    a = ap.parse_args()
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "analysis"))
    import tx       # table des commandes (charge numpy : banc de mise au point seulement)
    gw = Gateway(a.port)
    for c in a.cmds:
        name, val = (c.split("=", 1) + [None])[:2]
        if name == "info":
            print(gw.info())
        elif name == "etat":
            e = gw.etat()
            print(e if e else "(pas de reponse)")
        elif name == "ecoute":
            for f in gw.listen(int(val or 1000)):
                print(f.hex(" ").upper())
        else:
            req = tx.payload_for(name, val)
            resp = gw.query(req)
            print(f"{req.hex(' ').upper():<12} -> "
                  f"{resp.hex(' ').upper() if resp else '(pas de reponse)'}")


if __name__ == "__main__":
    main()
