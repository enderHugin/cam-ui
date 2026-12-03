"""Otro cam-ui en la misma red (pack 61): aparece solo en la lista de cámaras, y su sonido se graba en
su propia pista, como el de un móvil. Dos cam-ui de verdad: «Omen» (otro proceso, este mismo
archivo con «--omen»; tiene un móvil de cámara, su micro y «En la red» encendida) y este, «ROG».
Hace falta un display: xvfb-run -a python3 tests/ui_lan_camui.py.

1) sin hacer nada, en ROG aparece «🖥 <nombre de Omen>» en la lista de cámaras, sin marcar (no
   entra en el mosaico él solo); si ya estaba añadido a mano (con su dirección), no sale repetido;
2) se marca: se ve, y llega también su sonido (lo que oye el micro de Omen; un tono de 900 Hz
   que solo oye él) -- «Audio» lo dice;
3) grabando, ese sonido va en su propia pista, «🖥 …», en estéreo, sin mezclarse con el
   principal (el tono de 900 Hz, solo en la suya);
4) «Sincronizar» lo mide con la claqueta como al de un móvil: en la grabación siguiente, la
   claqueta se ve y se oye a la vez en el vídeo de Omen, en el sonido principal y en el de Omen;
5) se desmarca y Omen se cierra: al dejar de oírse, desaparece de la lista."""
import io
import os
import sys
import json
import time
import shutil
import socket
import threading
import subprocess

import numpy as np
import tkinter as tk
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROLE = "omen" if "--omen" in sys.argv else "rog"
HOME = os.path.join(HERE, "_ui_lan_camui_" + ROLE + "_home")
SIG = os.path.join(HERE, "_ui_lan_camui_sig")
if ROLE == "rog":
    for d_ in (HOME, SIG, os.path.join(HERE, "_ui_lan_camui_omen_home")):
        shutil.rmtree(d_, ignore_errors=True)
os.makedirs(HOME, exist_ok=True)
os.makedirs(SIG, exist_ok=True)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.LAN_PORT = int(os.environ.get("CAMUI_TEST_LAN_PORT", "0")) or camui.LAN_PORT
CODE = camui.SYNC_CODE
BIT = camui.SYNC_BIT_S
SR = 48000
FFPROBE = shutil.which("ffprobe")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sig(name):
    return os.path.join(SIG, name)


class World:
    """La claqueta: cuándo empieza (hora del PC, la misma en los dos procesos) y si suena."""
    nbits = int(5.0 / BIT)

    @classmethod
    def epoch(cls):
        try:
            with open(sig("EPOCA")) as f:
                return float(f.read().strip())
        except Exception:
            return None

    @classmethod
    def on(cls, t, ep):
        if ep is None:
            return False
        k = int((t - ep) // BIT)
        return 0 <= t - ep and k < cls.nbits and CODE[k] == 1


stop = threading.Event()


def mic_server(port, extra_hz, lat):
    """Un micro (ffmpeg se conecta aquí): oye la claqueta lat s tarde y, si extra_hz, ese tono."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(4)
    srv.settimeout(0.5)
    rng = np.random.default_rng(5)

    def feed(conn):
        n = 480
        t_next = time.time()
        pos = 0
        ep, ep_t = None, 0.0
        try:
            while not stop.is_set():
                if time.time() - ep_t > 0.2:
                    ep, ep_t = World.epoch(), time.time()
                tt = t_next - lat + np.arange(n) / float(SR)
                x = 0.01 * rng.standard_normal(n)
                if extra_hz:
                    x += 0.2 * np.sin(2 * np.pi * extra_hz * tt)
                for i in range(0, n, 24):
                    if World.on(tt[i], ep):
                        x[i:i + 24] += 0.3 * np.sin(2 * np.pi * camui.SYNC_TONE_HZ *
                                                    (pos + i + np.arange(24)) / float(SR))
                pos += n
                pcm = (np.clip(x, -1, 1) * 32000).astype("<i2")
                conn.sendall(np.repeat(pcm, 2).tobytes())
                t_next += n / float(SR)
                time.sleep(max(0.0, t_next - time.time()))
        except OSError:
            pass
        finally:
            conn.close()
    while not stop.is_set():
        try:
            c, _a = srv.accept()
        except socket.timeout:
            continue
        threading.Thread(target=feed, args=(c,), daemon=True).start()
    srv.close()


APORT = free_port()
_real_input = camui._dshow_input


def fake_input(kind, spec, opt=None, **kw):
    if kind == "audio":
        return ["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "tcp://127.0.0.1:{0}".format(APORT)]
    return _real_input(kind, spec, opt, **kw)


camui._dshow_input = fake_input
camui.list_devices = lambda: ([], camui.label_devices([{"name": "Micro de prueba", "alt": None}]))
root = tk.Tk()
root.withdraw()


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def jpeg(val):
    a = np.full((180, 320, 3), 70, np.uint8)
    if val is not None:
        a[50:130, 110:210] = val
    b = io.BytesIO()
    Image.fromarray(a).save(b, format="JPEG", quality=85)
    return b.getvalue()


AUDIO_CFG = {"L": {"dev": "Micro de prueba", "chan": "mix", "gain": 0, "delay": 0},
             "R": {"dev": camui.NO_AUDIO, "chan": "mix", "gain": 0, "delay": 0}}

if ROLE == "omen":
    IPPORT = int(sys.argv[sys.argv.index("--omen") + 1])
    threading.Thread(target=mic_server, args=(APORT, 900, 0.02), daemon=True).start()
    with open(camui.CONFIG, "w", encoding="utf-8") as f:
        json.dump({"version": 3, "fps": 30, "phonecam": {"port": free_port()}, "audio": AUDIO_CFG,
                   "ipout": {"on": False, "port": IPPORT, "size": [640, 360]}}, f)
    app = camui.CamApp(root)
    app._tray_asked = True
    app.lan.name = "Omen"
    pump(lambda: False, 1)
    app._ip_enable(quiet=True)
    sid = app.phonecam.new_session("Cam")

    def camera():
        k = 0
        t_next = time.time()
        ep, ep_t = None, 0.0
        while not stop.is_set():
            k += 1
            if time.time() - ep_t > 0.2:
                ep, ep_t = World.epoch(), time.time()
            now = time.time()
            ts = np.linspace(now - 0.1 - 1 / 20.0, now - 0.1, 6, endpoint=False)
            val = int(15 + 225 * np.mean([World.on(t, ep) for t in ts])) if ep else None
            app.phonecam.feed(sid, jpeg(val), seq=k)
            t_next += 1 / 20.0
            time.sleep(max(0.0, t_next - time.time()))
    threading.Thread(target=camera, daemon=True).start()
    t0 = time.time()
    while time.time() - t0 < 400 and not os.path.exists(sig("FIN")):
        pump(lambda: False, 0.3)
        if app.previewing and app.ipout_on and not app.busy and app.eng.frame_count > 10:
            open(sig("OMEN_LISTO"), "w").close()
    stop.set()
    app.eng.release_devices()
    app._ip_disable()
    app._phonecam_disable()
    app.lan.stop()
    root.destroy()
    sys.exit(0)

# ---------------------------------------------------------------- ROG
threading.Thread(target=mic_server, args=(APORT, 0, 0.03), daemon=True).start()
IPPORT = free_port()
omen = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--omen", str(IPPORT)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
OUT = os.path.join(HOME, "grabaciones")
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "sync": "clock", "container": "mkv", "dir": OUT,
               "phonecam": {"port": free_port()}, "audio": AUDIO_CFG}, f)
BUILT = []
_real_build = camui.build_command


def spy_build(plan, outfile=None, warmup=0.0, t0=None, *a, **kw):
    if outfile:
        BUILT.append({"t0": t0, "warmup": warmup})
    return _real_build(plan, outfile, warmup, t0, *a, **kw)


camui.build_command = spy_build
app = camui.CamApp(root)
app._tray_asked = True
LAB = "🖥 Omen"


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", path],
                       capture_output=True, text=True)
    return [s for s in json.loads(r.stdout)["streams"] if s["codec_type"] == "audio"]


def title(s):
    t = s.get("tags") or {}
    return t.get("title") or t.get("TITLE") or t.get("handler_name")


def tone_level(x, hz, sr=16000, win=160):
    n = len(x) // win * win
    t = np.arange(n) / float(sr)
    return np.abs((x[:n] * np.exp(-2j * np.pi * hz * t)).reshape(-1, win).mean(axis=1)) * 2


def record(code=True):
    BUILT.clear()
    if os.path.exists(sig("EPOCA")):
        os.remove(sig("EPOCA"))
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy and app.eng.frame_count > 5, 30), \
        app.status.cget("text")
    meta = dict(app.eng.meta)
    ep = None
    if code:
        ep = time.time() + 2.0
        with open(sig("EPOCA") + ".tmp", "w") as f:
            f.write(repr(ep))
        os.replace(sig("EPOCA") + ".tmp", sig("EPOCA"))
    pump(lambda: False, 2.0 + World.nbits * BIT + 2.5)
    app.toggle_rec()
    final = app.rec_final
    assert pump(lambda: not app.recording and not app.busy and os.path.isfile(final) and
                app.previewing, 60), app.status.cget("text")
    return final, dict(BUILT[-1], meta=meta, epoch=ep)


try:
    t_end = time.time() + 90
    while not os.path.exists(sig("OMEN_LISTO")) and time.time() < t_end:
        root.update()
        time.sleep(0.2)
    assert os.path.exists(sig("OMEN_LISTO")), "Omen no arrancó"

    # 1) aparece solo, sin marcar; y no repetido si ya estaba a mano
    assert pump(lambda: LAB in app.vdev, 15), sorted(app.vdev)
    url = app.vdev[LAB]["spec"]
    assert url.endswith(":{0}/stream.mjpg".format(IPPORT)) and LAB not in app.order, (url, app.order)
    assert app.tree.exists(LAB)
    vals = app.tree.item(LAB, "values")
    assert vals[0] == "☐", vals
    app.save_config()
    with open(camui.CONFIG, encoding="utf-8") as f:
        assert LAB not in (json.load(f).get("net_cams") or {})
    hand = "🌐 Omen a mano"
    app.net_cams[hand] = {"name": "Omen a mano", "alt": None, "label": hand, "net": True,
                          "spec": "http://127.0.0.1:{0}/stream.mjpg".format(IPPORT)}
    app._refresh_devices()
    assert pump(lambda: hand in app.vdev and LAB not in app.vdev and not app.busy, 10), \
        sorted(app.vdev)
    pump(lambda: False, 3)
    assert LAB not in app.vdev
    del app.net_cams[hand]
    app._refresh_devices()
    assert pump(lambda: LAB in app.vdev and hand not in app.vdev and not app.busy, 10)
    print("1) «{0}» aparece solo en la lista de cámaras ({1}), sin marcar; no se guarda en la "
          "configuración; y si ya estaba añadido a mano, no sale repetido OK".format(LAB, url))

    # 2) se marca: imagen y sonido
    app.cams[LAB].use = True
    app.order.append(LAB)
    app._fill_tree()
    app._on_change()
    assert pump(lambda: app.previewing and not app.busy and app.eng.frame_count > 20 and
                LAB in app._run_labels, 60), app.status.cget("text")
    src = app._xaudio_src(url)
    assert pump(lambda: app.hub.audio_feed(src) is not None and
                time.time() - app.hub.audio_feed(src).last < 1.0, 30), "no llega su sonido"
    pump(lambda: False, 5)                         # que se asiente
    assert LAB in app._xaudio_summary(), app._xaudio_summary()
    print("2) se marca: se ve en el mosaico y llega también su sonido («{0}») OK".format(
        app._xaudio_summary()))

    # 3) su propia pista
    path, b = record()
    st = probe(path)
    assert len(st) == 2 and title(st[1]) == LAB and int(st[1]["channels"]) == 2, \
        [(title(s), s.get("channels")) for s in st]
    t0m, xm = camui.sync_read_audio(path, app.eng.ffmpeg)
    t0o, xo = camui.sync_read_audio(path, app.eng.ffmpeg, stream=1)
    lm, lo = tone_level(xm, 900), tone_level(xo, 900)
    print("   900 Hz: en la de Omen {0:.3f} (lo menos, en 10 ms: {1:.3f}); en la principal {2:.4f}"
          .format(np.median(lo[150:-50]), lo[150:-50].min(), np.median(lm[150:-50])))
    assert np.median(lo[150:-50]) > 0.1 and np.median(lm[150:-50]) < 0.01
    assert int((lo[150:-50] < 0.05).sum()) <= 2, int((lo[150:-50] < 0.05).sum())
    print("3) grabando, el sonido de Omen va en su propia pista «{0}» (estéreo), sin mezclarse con "
          "el principal, y seguido OK".format(title(st[1])))

    # 4) «Sincronizar»
    m = b["meta"]
    res = camui.analyze_sync(path, m["tiles"], m["W"], m["H"], [LAB], True, app.eng.ffmpeg,
                             World.nbits, xaudio=[LAB])
    assert res["cams"][LAB] and res["audio"] and res["xaudio"][LAB], res
    v, a, o = res["cams"][LAB][0], res["audio"][0], res["xaudio"][LAB][0]
    print("   antes: el vídeo de Omen {0:+.0f} ms respecto al sonido principal; el sonido de Omen "
          "{1:+.0f} ms".format((v - a) * 1000, (o - a) * 1000))
    s = {"labels": [LAB], "delays": {LAB: camui._geti(app.cams[LAB].delay)},
         "av": camui._geti(app.v_avoff), "xaudio": {LAB: 0}, "xorder": [LAB]}
    txt = app._sync_apply_result(s, res)
    assert "Sonido de «{0}» (oído".format(LAB) in txt, txt
    assert pump(lambda: app.previewing and not app.busy and app.eng.frame_count > 10, 30)
    pump(lambda: False, 2)
    path2, b2 = record()
    m2 = b2["meta"]
    res2 = camui.analyze_sync(path2, m2["tiles"], m2["W"], m2["H"], [LAB], True, app.eng.ffmpeg,
                              World.nbits, xaudio=[LAB])
    v2, a2, o2 = res2["cams"][LAB][0], res2["audio"][0], res2["xaudio"][LAB][0]
    print("   después: vídeo y principal {0:+.0f} ms, vídeo y sonido de Omen {1:+.0f} ms".format(
        (v2 - a2) * 1000, (v2 - o2) * 1000))
    assert abs(v2 - a2) <= 0.045 and abs(v2 - o2) <= 0.045, (v2, a2, o2)
    print("4) «Sincronizar» mide también el sonido de Omen: después, la claqueta se ve y se oye a "
          "la vez en el vídeo de Omen, el principal y el de Omen OK")

    # 5) se desmarca y Omen se cierra
    app.cams[LAB].use = False
    app.order.remove(LAB)
    app._fill_tree()
    app._on_change()
    open(sig("FIN"), "w").close()
    omen.wait(60)
    assert pump(lambda: LAB not in app.vdev and not app.tree.exists(LAB),
                camui.LAN_FORGET + 8), sorted(app.vdev)
    print("5) se desmarca y Omen se cierra: deja de oírse y desaparece de la lista OK")
finally:
    stop.set()
    open(sig("FIN"), "w").close()
    try:
        omen.wait(30)
    except Exception:
        omen.kill()
    try:
        app.eng.release_devices()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    for d_ in (HOME, SIG, os.path.join(HERE, "_ui_lan_camui_omen_home")):
        shutil.rmtree(d_, ignore_errors=True)
print("TODO OK ui_lan_camui")
