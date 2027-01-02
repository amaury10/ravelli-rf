#!/usr/bin/env python3
"""
Pont poele Ravelli <-> MQTT, avec decouverte automatique Home Assistant.

  python gateway/bridge.py --once                         # lit l'etat, l'affiche, sort
  python gateway/bridge.py --host homeassistant.local --user ravelli
  python gateway/bridge.py --backend usb --serial COM5 --host ...

Radio (--backend) :
  sdr : HackRF en emission + cle RTL-SDR en ecoute (banc de mise au point, defaut)
  usb : passerelle Pico + CC1101 (gateway/firmware/main.py)
Mot de passe MQTT : variable d'environnement RAVELLI_MQTT_PASSWORD, sinon premiere
ligne du fichier ~/.ravelli_mqtt (hors depot).

Le pont n'emet que des commandes utilisateur (consigne, puissance, ventilation,
corrections pellets/air, marche/arret) et la temperature ambiante que le palmaire
envoie d'ordinaire (11 00 01 TT, degres entiers) : Home Assistant peut ainsi
fournir au poele la mesure d'un autre capteur. Le palmaire ecrase cette valeur a
chaque reveil ; a Home Assistant de la renvoyer periodiquement. Marche/arret est une bascule cote poele : le statut est toujours
lu avant, la bascule n'est jamais reemise, et le resultat est relu apres.
"""
import argparse
import json
import os
import queue
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

STATUTS = {0x00: "Arrêt", 0x01: "Attente démarrage", 0x03: "Allumage",
           0x05: "Flamme présente", 0x06: "Travail", 0x08: "Extinction",
           0x09: "Éco", 0x11: "Entrée en éco"}


def num_alarme(s):
    """Statut = 18 + numero d'alarme (releve : AL 05 -> 23, AL 07 -> 25). 0 hors alarme."""
    return s - 0x12 if 0x13 <= s <= 0x24 else 0


# Titres du manuel R-Evolution 7-9 (rev. 1, 26/03/2018)
ALARMES = {1: "Black-out", 2: "Sonde fumée", 3: "Surchauffe fumées", 4: "Extracteur en panne",
           5: "Échec allumage", 6: "Pellet terminé", 7: "Thermique à réarmement",
           8: "Dépression", 12: "Anomalie tours extracteur", 14: "Phase tarière",
           15: "Triac tarière", 17: "No flux", 19: "Nettoyeur défectueux"}


def nom_statut(s):
    n = num_alarme(s)
    return f"AL {n:02d} {ALARMES.get(n, '')}".strip() if n else STATUTS.get(s, f"Inconnu ({s:02X})")
ACTIONS = {0x00: "off", 0x01: "preheating", 0x03: "preheating", 0x05: "preheating",
           0x06: "heating", 0x08: "idle", 0x09: "idle", 0x11: "idle"}
EN_MARCHE = (0x01, 0x03, 0x05, 0x06, 0x09, 0x11)   # statuts ou « arreter » a un sens
VENTIL = ["0", "1", "2", "3", "4", "5", "auto"]     # valeur registre 58 = index

P_MEM0 = bytes([0x10, 0x00, 0x08])
P_MEM1 = bytes([0x10, 0x10, 0x08])
P_CONS = bytes([0x01, 0x00, 0x53])
P_PUIS = bytes([0x01, 0x00, 0x52])
P_VENT = bytes([0x01, 0x00, 0x58])
P_PEL = bytes([0x01, 0x00, 0x5C])    # correction pellets : 0..10 pour -5..+5
P_AIR = bytes([0x01, 0x00, 0x5D])    # correction air : 0..10 pour -5..+5
P_ONOFF = bytes([0x07, 0x01])
P_STATUS = bytes([0x10, 0x07, 0x01])


# --------------------------------------------------------------------------- radio
class SdrBackend:
    """HackRF + RTL-SDR : plusieurs requetes par transaction (~1 s + 0,35 s/requete)."""

    def ask(self, payloads):
        sys.path.insert(0, os.path.join(HERE, "..", "analysis"))
        import query
        return [resp for _, resp in query.query_payloads(payloads)]


class UsbBackend:
    """Passerelle Pico. Le port est rouvert apres une erreur (Pico debranche, redemarre)."""

    def __init__(self, port):
        self.port, self.gw = port, None

    def ask(self, payloads):
        from ravelli_usb import Gateway
        try:
            if self.gw is None:
                self.gw = Gateway(self.port)
            return [self.gw.query(p) for p in payloads]
        except Exception:
            try:
                if self.gw is not None:
                    self.gw.ser.close()
            except Exception:
                pass
            self.gw = None
            raise


# --------------------------------------------------------------------------- poele
class Stove:
    def __init__(self, radio):
        self.radio = radio

    def read_state(self):
        """Etat complet, ou None si une des lectures memoire manque."""
        m0, m1, cons, puis, vent, pel, air = self.radio.ask(
            [P_MEM0, P_MEM1, P_CONS, P_PUIS, P_VENT, P_PEL, P_AIR])
        if m0 is None or m1 is None or len(m0) != 11 or len(m1) != 11:
            return None
        a, b = m0[3:], m1[3:]
        st = {"ambiante": a[0], "rpm": a[3] | a[4] << 8, "fumees": a[5] | a[6] << 8,
              "statut_code": a[7], "statut": nom_statut(a[7]),
              "mode": "heat" if a[7] in EN_MARCHE else "off",
              "action": ACTIONS.get(a[7], "idle"),
              "t_sk": b[2] / 2, "ventilation_appliquee": b[3],
              "puissance_appliquee": b[6]}
        # reglages : reponse 01 00 RR <?> <min> <max> <valeur>
        if cons is not None and len(cons) == 7:
            st["consigne"] = cons[6]
        if puis is not None and len(puis) == 7:
            st["puissance"] = puis[6]
        if vent is not None and len(vent) == 7 and vent[6] < len(VENTIL):
            st["ventilation"] = VENTIL[vent[6]]
        if pel is not None and len(pel) == 7 and pel[6] <= 10:
            st["correction_pellets"] = pel[6] - 5
        if air is not None and len(air) == 7 and air[6] <= 10:
            st["correction_air"] = air[6] - 5
        st["alarme"] = "ON" if a[7] == 0x0A or num_alarme(a[7]) else "OFF"
        st["numero_alarme"] = num_alarme(a[7])
        return st

    def write(self, reg, val):
        """Ecrit un reglage ; vrai si le poele a acquitte (echo de la requete)."""
        req = bytes([0x02, 0x00, reg, val])
        return self.radio.ask([req])[0] == req

    def send_ambiante(self, temp):
        """Envoie la temperature ambiante (degres entiers) ; vrai si acquittee."""
        req = bytes([0x11, 0x00, 0x01, temp])
        return self.radio.ask([req])[0] == req[:3]

    def status(self):
        r = self.radio.ask([P_STATUS])[0]
        return r[3] if r is not None and len(r) == 4 else None

    def set_mode(self, mode):
        """mode 'heat' ou 'off'. Renvoie un message d'erreur, ou None si rien a redire."""
        s = self.status()
        if s is None:
            return "statut illisible, bascule non envoyee"
        if mode == "heat":
            if s in EN_MARCHE:
                return None
            # Rallumer pendant l'extinction est une fonction du poele (indique par le
            # proprietaire le 2027-01-02). Dans tout autre etat (alarme...), on refuse.
            if s not in (0x00, 0x08):
                return f"poele en « {nom_statut(s)} », allumage refuse"
        elif mode == "off":
            if s not in EN_MARCHE:
                return None
        else:
            return f"mode inconnu : {mode}"
        self.radio.ask([P_ONOFF])      # une seule emission, jamais reemise
        return None


# --------------------------------------------------------------------------- MQTT
def mqtt_password():
    pw = os.environ.get("RAVELLI_MQTT_PASSWORD")
    if pw:
        return pw
    try:
        with open(os.path.expanduser("~/.ravelli_mqtt"), encoding="utf-8") as f:
            return f.readline().strip() or None
    except OSError:
        return None


def discovery(base):
    dev = {"identifiers": ["ravelli_revolution9"], "name": "Poêle Ravelli",
           "manufacturer": "Ravelli", "model": "R-Evolution 9"}
    common = {"availability_topic": f"{base}/available", "device": dev}
    st = f"{base}/state"

    def sensor(key, name, unit=None, dclass=None, icon=None, diag=False):
        c = {"name": name, "unique_id": f"ravelli_{key}", "state_topic": st,
             "value_template": "{{ value_json.%s }}" % key, **common}
        if unit:
            c.update(unit_of_measurement=unit, state_class="measurement")
        if dclass:
            c["device_class"] = dclass
        if icon:
            c["icon"] = icon
        if diag:
            c["entity_category"] = "diagnostic"
        return "sensor", key, c

    ents = [
        ("climate", "thermostat", {
            "name": None, "unique_id": "ravelli_thermostat", **common,
            "modes": ["off", "heat"], "temperature_unit": "C", "temp_step": 1,
            "min_temp": 7, "max_temp": 41,
            "mode_state_topic": st, "mode_state_template": "{{ value_json.mode }}",
            "mode_command_topic": f"{base}/set/mode",
            "action_topic": st, "action_template": "{{ value_json.action }}",
            "current_temperature_topic": st,
            "current_temperature_template": "{{ value_json.ambiante }}",
            "temperature_state_topic": st,
            "temperature_state_template": "{{ value_json.consigne }}",
            "temperature_command_topic": f"{base}/set/consigne"}),
        ("number", "puissance", {
            "name": "Puissance", "unique_id": "ravelli_puissance", **common,
            "min": 1, "max": 5, "step": 1, "mode": "slider", "icon": "mdi:fire",
            "state_topic": st, "value_template": "{{ value_json.puissance }}",
            "command_topic": f"{base}/set/puissance"}),
        ("select", "ventilation", {
            "name": "Ventilation", "unique_id": "ravelli_ventilation", **common,
            "options": VENTIL, "icon": "mdi:fan",
            "state_topic": st, "value_template": "{{ value_json.ventilation }}",
            "command_topic": f"{base}/set/ventilation"}),
        ("number", "correction_pellets", {
            "name": "Correction pellets", "unique_id": "ravelli_correction_pellets", **common,
            "min": -5, "max": 5, "step": 1, "mode": "box", "icon": "mdi:grain",
            "entity_category": "config",
            "state_topic": st, "value_template": "{{ value_json.correction_pellets }}",
            "command_topic": f"{base}/set/correction_pellets"}),
        ("number", "correction_air", {
            "name": "Correction air", "unique_id": "ravelli_correction_air", **common,
            "min": -5, "max": 5, "step": 1, "mode": "box", "icon": "mdi:weather-windy",
            "entity_category": "config",
            "state_topic": st, "value_template": "{{ value_json.correction_air }}",
            "command_topic": f"{base}/set/correction_air"}),
        ("number", "ambiante", {
            "name": "Température ambiante envoyée", "unique_id": "ravelli_ambiante", **common,
            "min": 0, "max": 40, "step": 1, "mode": "box", "icon": "mdi:home-thermometer",
            "unit_of_measurement": "°C", "device_class": "temperature",
            "state_topic": st, "value_template": "{{ value_json.ambiante }}",
            "command_topic": f"{base}/set/ambiante"}),
        ("binary_sensor", "alarme", {
            "name": "Alarme", "unique_id": "ravelli_alarme", **common,
            "device_class": "problem",
            "state_topic": st, "value_template": "{{ value_json.alarme }}"}),
        sensor("statut", "Statut", icon="mdi:information-outline"),
        sensor("fumees", "Température fumées", "°C", "temperature"),
        sensor("rpm", "Ventilateur fumées", "rpm", icon="mdi:fan"),
        sensor("t_sk", "Température carte", "°C", "temperature", diag=True),
        sensor("puissance_appliquee", "Puissance appliquée", icon="mdi:fire", diag=True),
        sensor("ventilation_appliquee", "Ventilation appliquée", icon="mdi:fan", diag=True),
    ]
    return [(f"homeassistant/{comp}/ravelli/{key}/config", cfg) for comp, key, cfg in ents]


def run(a, stove):
    import paho.mqtt.client as mqtt

    base, cmds = a.base, queue.Queue()
    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ravelli-bridge")
    if a.user:
        cli.username_pw_set(a.user, mqtt_password())
    cli.will_set(f"{base}/available", "offline", retain=True)

    def on_connect(c, _u, _f, rc, _p):
        print(f"MQTT : {rc}", flush=True)
        if rc == 0:
            c.subscribe(f"{base}/set/#")
            for topic, cfg in discovery(base):
                c.publish(topic, json.dumps(cfg), retain=True)

    def on_message(_c, _u, msg):
        cmds.put((msg.topic.rsplit("/", 1)[1], msg.payload.decode(errors="replace").strip()))

    cli.on_connect, cli.on_message = on_connect, on_message
    cli.connect(a.host, a.port, keepalive=60)
    cli.loop_start()

    def handle(name, val):
        try:
            if name == "consigne":
                v = int(float(val))
                ok = 7 <= v <= 41 and stove.write(0x53, v)
            elif name == "puissance":
                v = int(float(val))
                ok = 1 <= v <= 5 and stove.write(0x52, v)
            elif name == "ventilation":
                ok = val in VENTIL and stove.write(0x58, VENTIL.index(val))
            elif name == "ambiante":
                v = int(round(float(val)))
                ok = 0 <= v <= 40 and stove.send_ambiante(v)
            elif name in ("correction_pellets", "correction_air"):
                v = int(float(val))
                ok = -5 <= v <= 5 and stove.write(0x5C if name == "correction_pellets" else 0x5D, v + 5)
            elif name == "mode":
                err = stove.set_mode(val)
                ok = err is None
                if err:
                    print(f"mode {val} : {err}", flush=True)
            else:
                ok = False
        except ValueError:
            ok = False
        except Exception as e:              # radio indisponible : la commande est perdue
            print(f"radio : {e}", flush=True)
            ok = False
        print(f"commande {name}={val} : {'ok' if ok else 'ECHEC'}", flush=True)

    fails, next_poll = 0, 0.0
    try:
        while True:
            try:
                name, val = cmds.get(timeout=max(0.0, next_poll - time.time()))
                handle(name, val)
                time.sleep(2.0)             # laisser le poele changer d'etat
            except queue.Empty:
                pass
            if not cmds.empty():
                continue
            try:
                st = stove.read_state()
            except Exception as e:          # radio indisponible : on reessaie au tour suivant
                print(f"radio : {e}", flush=True)
                st = None
            next_poll = time.time() + a.interval
            if st is None:
                fails += 1
                if fails == 3:
                    cli.publish(f"{base}/available", "offline", retain=True)
                continue
            fails = 0
            cli.publish(f"{base}/state", json.dumps(st), retain=True)
            cli.publish(f"{base}/available", "online", retain=True)
    except KeyboardInterrupt:
        pass
    finally:
        cli.publish(f"{base}/available", "offline", retain=True).wait_for_publish(2)
        cli.loop_stop()
        cli.disconnect()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=("sdr", "usb"), default="sdr")
    ap.add_argument("--serial", help="port serie du Pico (backend usb)")
    ap.add_argument("--host", help="broker MQTT")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--user")
    ap.add_argument("--base", default="ravelli", help="prefixe des topics")
    ap.add_argument("--interval", type=float, default=30.0, help="periode de lecture (s)")
    ap.add_argument("--once", action="store_true", help="lit l'etat, l'affiche et sort")
    a = ap.parse_args()
    if a.backend == "usb" and not a.serial:
        ap.error("--serial requis avec --backend usb")
    stove = Stove(UsbBackend(a.serial) if a.backend == "usb" else SdrBackend())
    if a.once:
        print(json.dumps(stove.read_state(), ensure_ascii=False, indent=1))
        return
    if not a.host:
        ap.error("--host requis (ou --once)")
    run(a, stove)


if __name__ == "__main__":
    main()
