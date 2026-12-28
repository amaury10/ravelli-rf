#!/usr/bin/env python3
"""
Requete(s) -> reponse(s) : emet au HackRF, ecoute a la cle RTL-SDR, decode.

  python analysis/query.py status
  python analysis/query.py mem=01:7 mem=1E:2 lire=53
Chaque argument est une commande de tx.py, avec sa valeur apres '='.
"""
import os
import subprocess
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import demod  # noqa: E402
import frame as fr  # noqa: E402
import tx  # noqa: E402

RTL_SDR = os.path.join(HERE, "..", "tools", "rtl-sdr", "x64", "rtl_sdr.exe")
GAP_MS = 300.0


def query(cmds, tx_gain=40, rx_gain=30, verbose=False):
    """cmds : liste de (cmd, val). Renvoie une liste de (payload requete, payload reponse|None)."""
    return query_payloads([tx.payload_for(c, v) for c, v in cmds], tx_gain, rx_gain, verbose)


def query_payloads(payloads, tx_gain=40, rx_gain=30, verbose=False):
    """Comme query(), mais a partir de payloads deja construits."""
    frames = [tx.build_frame(p) for p in payloads]
    with tempfile.TemporaryDirectory() as d:
        txf, rxu, rxs = (os.path.join(d, n) for n in ("tx.cs8", "rx.cu8", "rx.cs8"))
        iq = tx.modulate(frames, gap_ms=GAP_MS)
        iq.tofile(txf)
        dur = len(iq) / 2 / tx.FS + 3.0
        rx = subprocess.Popen([RTL_SDR, "-f", str(tx.CENTER_HZ), "-s", str(tx.FS),
                               "-g", str(rx_gain), "-n", str(int(dur * tx.FS)), rxu],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        subprocess.run(["hackrf_transfer", "-t", txf, "-f", str(tx.CENTER_HZ),
                        "-s", str(tx.FS), "-x", str(tx_gain)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        rx.wait(timeout=dur + 10)
        u = np.fromfile(rxu, dtype=np.uint8)
        (u.astype(np.int16) - 128).astype(np.int8).tofile(rxs)
        got = []
        for _, t_ms, _, _, bits in demod.demod(rxs, fs=tx.FS):
            f = fr.parse(fr.uart_decode("".join(map(str, bits)))[0])
            if verbose:
                print(f"  {t_ms:8.1f}ms {'ok' if f['ok'] else 'KO'} {f['raw'].hex(' ').upper()}")
            if f["ok"]:
                got.append(f)
    # Associer chaque requete (dans l'ordre) a la reponse qui la suit
    out, i = [], 0
    for frm in frames:
        req = frm[4:-2]
        while i < len(got) and not (got[i]["dir"] == 0x21 and got[i]["payload"] == req):
            i += 1
        resp = None
        # la reponse reprend le debut de la requete : evite d'apparier une trame
        # etrangere (ex. le palmaire qui parle au meme moment)
        k = min(3, len(req))
        if (i + 1 < len(got) and got[i + 1]["dir"] == 0x11
                and got[i + 1]["payload"][:k] == req[:k]):
            resp = got[i + 1]["payload"]
        out.append((req, resp))
        i += 1
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if not args:
        raise SystemExit(__doc__)
    cmds = [(a.split("=", 1) + [None])[:2] for a in args]
    for req, resp in query(cmds, verbose="-v" in sys.argv):
        print(f"{req.hex(' ').upper():<12} -> {resp.hex(' ').upper() if resp else '(pas de reponse)'}")


if __name__ == "__main__":
    main()
