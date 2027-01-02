#!/usr/bin/env python3
"""
Convertit un releve de log_mem.py en CSV (une ligne par releve complet).

  python analysis/log2csv.py findings/allumage.log article/allumage.csv
"""
import csv
import sys

STATUTS = {0: "Arret", 1: "Attente demarrage", 3: "Allumage", 5: "Flamme presente",
           6: "Travail", 8: "Extinction", 9: "Eco", 0x11: "Entree en eco"}


def main():
    src, dst = sys.argv[1], sys.argv[2]
    t0 = None
    n = 0
    with open(src, encoding="utf-8") as f, open(dst, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g)
        w.writerow(["heure", "secondes", "statut_code", "statut", "fumees_c", "extracteur_rpm",
                    "ambiante_c", "ventilation_appliquee", "puissance_appliquee"])
        for line in f:
            p = line.split()
            if len(p) != 34 or "--" in p[2:]:
                continue
            try:
                m = [int(x, 16) for x in p[2:]]
                h, mi, s = (int(x) for x in p[0].split(":"))
            except ValueError:
                continue
            t = h * 3600 + mi * 60 + s
            if t0 is None:
                t0 = t
            if t < t0:
                t += 86400
            st = m[7]
            nom = f"AL {st - 18:02d}" if 19 <= st <= 36 else STATUTS.get(st, f"Statut {st}")
            w.writerow([p[0], t - t0, st, nom, m[5] | m[6] << 8, m[3] | m[4] << 8,
                        m[0], m[0x13], m[0x16]])
            n += 1
    print(f"{n} releves -> {dst}")


if __name__ == "__main__":
    main()
