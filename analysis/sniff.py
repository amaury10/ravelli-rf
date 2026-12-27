#!/usr/bin/env python3
"""
Ecoute passive a la cle RTL-SDR pendant N secondes, puis decode les echanges.

  python analysis/sniff.py 30
"""
import os
import subprocess
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import demod  # noqa: E402
import frame as fr  # noqa: E402

RTL_SDR = os.path.join(HERE, "..", "tools", "rtl-sdr", "x64", "rtl_sdr.exe")
FS = 2_000_000


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 30
    with tempfile.TemporaryDirectory() as d:
        rxu, rxs = os.path.join(d, "rx.cu8"), os.path.join(d, "rx.cs8")
        subprocess.run([RTL_SDR, "-f", "868000000", "-s", str(FS), "-g", "30",
                        "-n", str(int(secs * FS)), rxu], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        u = np.fromfile(rxu, dtype=np.uint8)
        (u.astype(np.int16) - 128).astype(np.int8).tofile(rxs)
        del u
        res = demod.demod(rxs, fs=FS)
    n = 0
    for _, t_ms, _, _, bits in res:
        f = fr.parse(fr.uart_decode("".join(map(str, bits)))[0])
        if f["ok"]:
            n += 1
            who = "palmaire" if f["dir"] == 0x21 else "poele   "
            print(f"{t_ms / 1000:7.2f}s  {who}  {f['payload'].hex(' ').upper()}")
        else:
            print(f"{t_ms / 1000:7.2f}s  KO({f['why']})  {f['raw'].hex(' ').upper()}")
    print(f"{n} trames valides sur {len(res)} salves en {secs:.0f} s")


if __name__ == "__main__":
    main()
