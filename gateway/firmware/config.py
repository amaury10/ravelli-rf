# Reglages propres a CE montage (a refaire pour chaque module CC1101).
#
# Correction du quartz : mesuree le 2027-01-02 sur le premier module, qui emettait a
# 868.1925 MHz pour 868.300 demandes (-107.5 kHz, -124 ppm). Sans elle, aucune trame
# recue. Procedure de mesure : gateway/README.md.
FREQ_CORR_HZ = 107_500

# Mode actif au demarrage (voir MODES dans main.py)
DEFAULT_MODE = "ravelli"
