#!/usr/bin/env python3
"""
Demodulateur FSK pour captures HackRF .cs8 (int8 I/Q entrelace) du poele Ravelli.

Pipeline :
  cs8 -> complexe -> suppression DC -> mixage a l'offset porteuse -> LPF ->
  decimation -> discriminateur FM -> detection de salves -> recuperation
  d'horloge (snap sur transitions) -> bits.

Sortie : fichier texte, une ligne par salve :
  <idx> <t_ms> <dev:A|B> <baud_est> <nbits> <bitstring>

Les parametres par defaut collent a la capture de reference
(2 Msps, centre 868.0 MHz, porteuse a 868.3 MHz => offset +300 kHz, ~4800 bauds).
Ajuster via les options si une future capture change de reglages.
"""
import argparse
import numpy as np
from scipy import signal


def load_cs8(path):
    d = np.fromfile(path, dtype=np.int8).astype(np.float32)
    x = d[0::2] + 1j * d[1::2]
    return x.astype(np.complex64)


def demod(path, fs=2e6, carrier=300e3, baud=4800.0, bw=45e3, dec=10,
          burst_ms=5.0, snr_thresh=6.0):
    x = load_cs8(path)
    x -= x.mean()

    # Mixage a l'offset porteuse nominal
    t = np.arange(len(x)) / fs
    y = x * np.exp(-2j * np.pi * carrier * t).astype(np.complex64)

    # Filtre passe-bas + decimation
    h = signal.firwin(129, bw, fs=fs)
    y = signal.lfilter(h, 1, y)[::dec]
    fs2 = fs / dec

    # Discriminateur FM (frequence instantanee)
    fm = np.angle(y[1:] * np.conj(y[:-1])) * fs2 / (2 * np.pi)

    # Enveloppe de puissance et detection de salves
    pw = np.abs(y) ** 2
    k = max(1, int(fs2 * 0.5e-3))
    env = np.convolve(pw, np.ones(k) / k, "same")
    med = np.median(env)
    act = env > med * snr_thresh
    edges = np.diff(act.astype(int))
    starts = np.where(edges == 1)[0]
    ends = np.where(edges == -1)[0]
    if len(ends) and len(starts) and ends[0] < starts[0]:
        ends = ends[1:]
    n = min(len(starts), len(ends))
    starts, ends = starts[:n], ends[:n]
    min_len = fs2 * burst_ms * 1e-3
    bursts = [(s, e) for s, e in zip(starts, ends) if e - s > min_len]

    results = []
    hlp = signal.firwin(31, 8e3, fs=fs2)
    spb = fs2 / baud
    for i, (s, e) in enumerate(bursts):
        seg = signal.filtfilt(hlp, 1, fm[s:e])
        core = seg[int(spb * 4):-int(spb * 4)] if len(seg) > spb * 10 else seg
        if len(core) < spb * 4:
            continue
        # Offset de porteuse de la salve = mediane de la frequence instantanee
        # (equilibree sur des donnees 0/1 => centre entre les deux tons)
        c = (np.percentile(core, 90) + np.percentile(core, 10)) / 2
        dev = "A" if abs(c) < 3000 else "B"
        b = (seg > c).astype(int)
        tr = np.where(np.diff(b) != 0)[0]
        if len(tr) < 10:
            continue
        # Fin du preambule = premier long plateau (> 12 bits) apres le debut
        gaps = np.diff(tr)
        longs = [j for j in range(len(gaps)) if gaps[j] > 12 * spb and j > 5]
        if not longs:
            continue
        j = longs[0]
        start_bit = tr[j + 1] if j + 1 < len(tr) else tr[j]
        # La liaison est de l'UART (start=1, 8 data, stop=0 dans cette polarite) :
        # on se recale sur le front montant du bit de start de CHAQUE octet et on
        # decide chaque bit sur la moyenne de sa moitie centrale.
        bits = []
        p = int(start_bit)
        n = len(b)
        q = int(spb / 4)
        while True:
            while p < n and b[p] == 0:      # repos : attendre un start
                p += 1
            if p + 10 * spb >= n:
                break
            for k in range(10):
                m = int(p + (k + 0.5) * spb)
                bits.append(int(seg[m - q:m + q + 1].mean() > c))
            # reprise de la recherche au milieu du bit de stop
            p = int(p + 9.5 * spb)
            if b[p] == 1:                   # stop absent : avancer jusqu'au repos
                while p < n and b[p] == 1:
                    p += 1
        if len(bits) < 16:
            continue
        results.append((i, s / fs2 * 1e3, dev, fs2 / spb, bits))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("capture", help="fichier .cs8 (int8 I/Q entrelace)")
    ap.add_argument("--fs", type=float, default=2e6, help="echantillonnage (Hz)")
    ap.add_argument("--carrier", type=float, default=300e3,
                    help="offset porteuse / centre capture (Hz)")
    ap.add_argument("--baud", type=float, default=4800.0)
    ap.add_argument("--out", default="bits.txt")
    a = ap.parse_args()

    res = demod(a.capture, fs=a.fs, carrier=a.carrier, baud=a.baud)
    with open(a.out, "w") as f:
        for i, tms, dev, baud_est, bits in res:
            f.write(f"{i} {tms:.1f} {dev} {baud_est:.0f} {len(bits)} "
                    f"{''.join(map(str, bits))}\n")
    na = sum(1 for r in res if r[2] == "A")
    nb = sum(1 for r in res if r[2] == "B")
    print(f"{len(res)} salves ({na} A, {nb} B) -> {a.out}")


if __name__ == "__main__":
    main()
