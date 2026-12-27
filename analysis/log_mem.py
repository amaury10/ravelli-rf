#!/usr/bin/env python3
"""
Releve periodique de la memoire 00..1F du poele (lecture seule).

  python analysis/log_mem.py 900 findings/allumage.log     # 900 s
Arret propre : creer le fichier <log>.stop (ne pas tuer le processus).
Chaque ligne : heure, secondes ecoulees, 32 octets hexa ('--' si pas de reponse).
"""
import os
import sys
import time

sys.path.insert(0, __file__.rsplit("log_mem.py", 1)[0])
from query import query  # noqa: E402

BLOCKS = [("mem", "00:8"), ("mem", "08:8"), ("mem", "10:8"), ("mem", "18:8")]


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 600
    path = sys.argv[2] if len(sys.argv) > 2 else "mem.log"
    t0 = time.time()
    with open(path, "a") as f:
        # Arret propre : creer le fichier <log>.stop. Ne JAMAIS tuer le processus en
        # cours d'emission : hackrf_transfer reste alors bloque et verrouille le HackRF.
        stop = path + ".stop"
        while time.time() - t0 < dur:
            if os.path.exists(stop):
                os.remove(stop)
                print("arret demande", flush=True)
                break
            try:
                res = query(BLOCKS)
            except Exception as e:  # une lecture ratee ne doit pas arreter le releve
                res = [(None, None)] * 4
                print("erreur:", e, flush=True)
            cells = []
            for _, resp in res:
                cells += [f"{b:02X}" for b in resp[3:]] if resp and len(resp) == 11 else ["--"] * 8
            line = f"{time.strftime('%H:%M:%S')} {time.time() - t0:6.0f} {' '.join(cells)}"
            f.write(line + "\n")
            f.flush()
            print(line, flush=True)


if __name__ == "__main__":
    main()
