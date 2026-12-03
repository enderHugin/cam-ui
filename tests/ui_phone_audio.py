"""El sonido del micro de un móvil, en su propia pista de la grabación (pack 61). En la aplicación de
verdad (CamApp con su ventana Tk, ffmpeg de verdad; hace falta un display:
xvfb-run -a python3 tests/ui_phone_audio.py).

Un «móvil» (cámara y micro) manda sus fotogramas y, por HTTPS a /cam/audio/<sid> como la página de
verdad, su sonido a trozos de 0,15 s con la wifi a tirones (de 10 a 160 ms por trozo). Su micro oye
la claqueta y, además, un tono de 700 Hz que solo oye él. El PC tiene su micro (L/R) de siempre.

1) la grabación (MKV) tiene DOS pistas de sonido: la principal (las entradas de «Audio», la que
   suena de primeras) y «📱 Cam1» (no suena de primeras), cada una con su nombre;
2) no se mezclan: el tono de 700 Hz está en la del móvil y no en la principal; y la del móvil va
   seguida, sin huecos, aunque la wifi vaya a tirones;
3) y va a la par: la claqueta suena en la pista del móvil cuando sonó de verdad (± lo que tarda el
   trozo más rápido en llegar), igual que en la principal;
4) «Sincronizar» mide también la pista del móvil (la claqueta) y le pone lo suyo respecto a la
   principal: en la grabación siguiente, la claqueta se ve y se oye a la vez en el vídeo, en la
   principal y en la del móvil (sin eso, la del móvil iba por delante del vídeo lo que tarda la
   cámara en llegar);
5) en MP4 (se graba en MKV y se pasa a MP4 al parar), las dos pistas siguen ahí con sus nombres;
6) con la casilla de «Audio» desmarcada, o si el móvil no manda sonido, una sola pista (como
   antes)."""
import io
import os
import sys
import ssl
import json
import time
import shutil
import socket
import threading
import subprocess
import http.client

import numpy as np
import tkinter as tk
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_phone_audio_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
CODE = camui.SYNC_CODE
BIT = camui.SYNC_BIT_S
OUT = os.path.join(HOME, "grabaciones")
SR = 48000
FFPROBE = shutil.which("ffprobe")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "sync": "clock", "container": "mkv", "dir": OUT,
               "phonecam": {"port": free_port()},
               "audio": {"L": {"dev": "Micro de prueba", "chan": "mix", "gain": 0, "delay": 0},
                         "R": {"dev": camui.NO_AUDIO, "chan": "mix", "gain": 0, "delay": 0}}}, f)


class World:
    """Cuándo empieza el código (hora del PC) y si suena / se ve a cada hora."""
    epoch = None
    nbits = int(5.0 / BIT)

    @classmethod
    def on(cls, t):
        if cls.epoch is None:
            return False
        k = int((t - cls.epoch) // BIT)
        return 0 <= t - cls.epoch and k < cls.nbits and CODE[k] == 1


stop = threading.Event()
phone_mic = threading.Event()             # el móvil manda su sonido mientras esté puesto
phone_mic.set()
LAT, FPS = 0.15, 20                       # la cámara del móvil
A_LAT = 0.03                              # el micro del PC oye 0,03 s tarde
NET = (0.010, 0.160)                      # lo que tarda en llegar cada trozo del móvil
SID = {}


def jpeg(val):
    a = np.full((180, 320, 3), 70, np.uint8)
    if val is not None:
        a[50:130, 110:210] = val
    b = io.BytesIO()
    Image.fromarray(a).save(b, format="JPEG", quality=85)
    return b.getvalue()


def camera(app):
    k = 0
    t_next = time.time()
    while not stop.is_set():
        k += 1
        now = time.time()
        ts = np.linspace(now - LAT - 1.0 / FPS, now - LAT, 6, endpoint=False)
        lit = [World.on(t) for t in ts]
        val = int(15 + 225 * np.mean(lit)) if World.epoch is not None else None
        app.phonecam.feed(SID["sid"], jpeg(val), seq=k)
        t_next += 1.0 / FPS
        time.sleep(max(0.0, t_next - time.time()))


def phone_audio(app):
    """La página del móvil: trozos de 0,15 s (numerados por su primera muestra) en cuanto se oyen,
    y cada uno tarda lo suyo en llegar (uno detrás de otro, como la página)."""
    rng = np.random.default_rng(11)
    ctx = ssl._create_unverified_context()
    ch = int(SR * 0.15)
    frame = 0
    start = time.time()
    c = None
    while not stop.is_set():
        if not phone_mic.is_set():
            time.sleep(0.05)
            start = time.time() - frame / float(SR)     # (la cuenta sigue al reloj)
            continue
        t_end = start + (frame + ch) / float(SR)
        time.sleep(max(0.0, t_end - time.time()))
        tt = start + (frame + np.arange(ch)) / float(SR)
        x = 0.2 * np.sin(2 * np.pi * 700 * tt) + 0.003 * rng.standard_normal(ch)
        on = np.array([World.on(t) for t in tt[::24]]).repeat(24)[:ch]
        x += on * 0.4 * np.sin(2 * np.pi * camui.SYNC_TONE_HZ * tt)
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        time.sleep(NET[0] + (NET[1] - NET[0]) * rng.random() ** 2)
        try:
            if c is None:
                c = http.client.HTTPSConnection("127.0.0.1", app.phonecam.port, context=ctx,
                                                timeout=5)
            c.request("POST", "/cam/audio/" + SID["sid"], body=pcm,
                      headers={"X-Camui-Rate": str(SR), "X-Camui-AFrame": str(frame),
                               "Content-Type": "application/octet-stream"})
            r = c.getresponse()
            r.read()
        except Exception:
            c = None
        frame += ch


APORT = free_port()


def mic_server():
    """El micro del PC (L): oye la claqueta (A_LAT s tarde) y nada de 700 Hz."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", APORT))
    srv.listen(4)
    srv.settimeout(0.5)
    rng = np.random.default_rng(5)

    def feed(conn):
        n = 480
        t_next = time.time()
        pos = 0
        try:
            while not stop.is_set():
                tt = t_next - A_LAT + np.arange(n) / float(SR)
                x = 0.01 * rng.standard_normal(n)
                for i in range(0, n, 24):
                    if World.on(tt[i]):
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


_real_input = camui._dshow_input


def fake_input(kind, spec, opt=None, **kw):
    if kind == "audio":
        return ["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "tcp://127.0.0.1:{0}".format(APORT)]
    return _real_input(kind, spec, opt, **kw)


camui._dshow_input = fake_input
camui.list_devices = lambda: ([], camui.label_devices([{"name": "Micro de prueba", "alt": None}]))
threading.Thread(target=mic_server, daemon=True).start()

BUILT = []
_real_build = camui.build_command


def spy_build(plan, outfile=None, warmup=0.0, t0=None, *a, **kw):
    if outfile:
        BUILT.append({"t0": t0, "warmup": warmup, "outfile": outfile})
    return _real_build(plan, outfile, warmup, t0, *a, **kw)


camui.build_command = spy_build

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", path],
                       capture_output=True, text=True)
    return [s for s in json.loads(r.stdout)["streams"] if s["codec_type"] == "audio"]


def title(s):
    t = s.get("tags") or {}
    return t.get("title") or t.get("TITLE") or t.get("handler_name")


def record(secs_code=True):
    BUILT.clear()
    World.epoch = None
    app.toggle_rec()
    assert pump(lambda: app.recording and not app.busy and app.eng.frame_count > 5, 30), \
        app.status.cget("text")
    meta = dict(app.eng.meta)
    if secs_code:
        World.epoch = time.time() + 2.0
    pump(lambda: False, 2.0 + World.nbits * BIT + 2.0)
    app.toggle_rec()
    final = app.rec_final
    assert pump(lambda: not app.recording and not app.busy and os.path.isfile(final) and
                app.previewing, 60), app.status.cget("text")
    return final, dict(BUILT[-1], meta=meta)


def tone_level(x, hz, sr=16000, win=160):
    """Energía a «hz» en cada trozo de win muestras (10 ms a 16 kHz)."""
    n = len(x) // win * win
    t = np.arange(n) / float(sr)
    b = x[:n] * np.exp(-2j * np.pi * hz * t)
    return np.abs(b.reshape(-1, win).mean(axis=1)) * 2


try:
    assert pump(lambda: app.phonecam.active and not app.busy, 15)
    SID["sid"] = app.phonecam.new_session("Cam1")
    threading.Thread(target=camera, args=(app,), daemon=True).start()
    threading.Thread(target=phone_audio, args=(app,), daemon=True).start()
    assert pump(lambda: "📱 Cam1" in app.order and app.previewing and not app.busy and
                app.eng.frame_count > 30, 90), (app.order, app.eng.last_errors())
    assert app.v_hub.get() is True and app.v_xaudio.get() is True
    assert pump(lambda: app.phonecam.audio_active(SID["sid"]), 10)
    pump(lambda: False, 4.5)                       # (que se asiente: ver AudioFeed)
    assert "📱 Cam1" in app.v_xasum.get(), app.v_xasum.get()

    # 1) dos pistas
    path, b = record()
    st = probe(path)
    assert len(st) == 2, st
    assert title(st[0]) == "Sonido principal" and title(st[1]) == "📱 Cam1", [title(s) for s in st]
    assert st[0]["disposition"]["default"] == 1 and st[1]["disposition"]["default"] == 0, st
    assert int(st[1]["channels"]) == 1 and int(st[0]["channels"]) == 2
    print("1) la grabación tiene dos pistas de sonido: «{0}» (la que suena de primeras) y «{1}» OK"
          .format(title(st[0]), title(st[1])))

    # 2) sin mezclar, y la del móvil seguida
    _t0m, xm = camui.sync_read_audio(path, app.eng.ffmpeg)
    t0p, xp = camui.sync_read_audio(path, app.eng.ffmpeg, stream=1)
    lm, lp = tone_level(xm, 700), tone_level(xp, 700)
    sk = 150                                        # (el primer segundo y medio, fuera)
    print("   700 Hz: en la del móvil {0:.3f} (lo menos, en 10 ms: {1:.3f}); en la principal {2:.4f}"
          .format(np.median(lp[sk:-50]), lp[sk:-50].min(), np.median(lm[sk:-50])))
    assert np.median(lp[sk:-50]) > 0.15 and np.median(lm[sk:-50]) < 0.01
    holes = int((lp[sk:-50] < 0.1).sum())
    assert holes == 0, ("huecos en la pista del móvil", holes, np.nonzero(lp[sk:-50] < 0.1)[0][:20])
    print("2) no se mezclan: el tono que solo oye el móvil está en su pista y no en la principal; y "
          "su pista va seguida, sin un solo hueco de 10 ms, con la wifi a tirones OK")

    # 3) a la par: la claqueta, donde sonó de verdad
    want = World.epoch - b["t0"] - b["warmup"]      # en la hora de la grabación
    rp = camui.sync_audio_lag(t0p, xp, 16000, CODE[:World.nbits])
    rm = camui.sync_audio_lag(_t0m, xm, 16000, CODE[:World.nbits])
    assert rp is not None and rm is not None, (rp, rm)
    dp, dm = rp[0] - want, rm[0] - want
    print("   la claqueta suena en la pista del móvil {0:+.1f} ms y en la principal {1:+.1f} ms de "
          "cuando sonó de verdad".format(dp * 1000, dm * 1000))
    assert -0.005 <= dp <= NET[0] + 0.030, dp
    print("3) a la par: en la pista del móvil, la claqueta suena cuando sonó de verdad ({0:+.0f} ms; "
          "lo que tarda el trozo más rápido: {1:.0f} ms) OK".format(dp * 1000, NET[0] * 1000))

    # 4) «Sincronizar»: la pista del móvil también
    m = b["meta"]
    cam = "📱 Cam1"
    res = camui.analyze_sync(path, m["tiles"], m["W"], m["H"], [cam], True, app.eng.ffmpeg,
                             World.nbits, xaudio=[cam])
    assert res["xaudio"][cam] is not None and abs(res["xaudio"][cam][0] - rp[0]) < 0.002, res
    v0 = res["cams"][cam][0]
    print("   antes: vídeo {0:+.0f} ms, principal {1:+.0f} ms, móvil {2:+.0f} ms".format(
        (v0 - want) * 1000, (rm[0] - want) * 1000, (rp[0] - want) * 1000))
    assert v0 - rp[0] > 0.08, "la del móvil no iba por delante del vídeo: la prueba no prueba nada"
    s = {"labels": [cam], "delays": {cam: camui._geti(app.cams[cam].delay)},
         "av": camui._geti(app.v_avoff), "xaudio": {cam: 0}, "xorder": [cam]}
    txt = app._sync_apply_result(s, res)
    assert "Sonido de «📱 Cam1» (oído" in txt, txt
    assert app._xa_delay.get(cam) is not None and "respecto al principal" in app._xaudio_summary()
    with open(camui.CONFIG, encoding="utf-8") as f:
        assert json.load(f)["phone_audio_delay"][cam] == app._xa_delay[cam]
    assert pump(lambda: app.previewing and not app.busy and app.eng.frame_count > 10, 30)
    path2, b2 = record()
    m2 = b2["meta"]
    res2 = camui.analyze_sync(path2, m2["tiles"], m2["W"], m2["H"], [cam], True, app.eng.ffmpeg,
                              World.nbits, xaudio=[cam])
    v2, a2, p2 = res2["cams"][cam][0], res2["audio"][0], res2["xaudio"][cam][0]
    print("   después (Ajuste A/V {0} ms, el móvil {1:+d} ms más): vídeo y principal {2:+.0f} ms, "
          "vídeo y móvil {3:+.0f} ms".format(camui._geti(app.v_avoff), app._xa_delay[cam],
                                             (v2 - a2) * 1000, (v2 - p2) * 1000))
    assert abs(v2 - a2) <= 0.040 and abs(v2 - p2) <= 0.040, (v2, a2, p2)
    print("4) «Sincronizar» mide también la pista del móvil: después, la claqueta se ve y se oye a la "
          "vez en el vídeo, la principal y la del móvil ({0:+.0f} / {1:+.0f} ms) OK".format(
              (v2 - a2) * 1000, (v2 - p2) * 1000))

    # 5) en MP4
    app.v_container.set("mp4")
    path4, _b = record(secs_code=False)
    assert path4.endswith(".mp4"), path4
    st = probe(path4)
    assert len(st) == 2 and title(st[1]) == "📱 Cam1", [(title(s), s.get("tags")) for s in st]
    assert st[0]["disposition"]["default"] == 1 and st[1]["disposition"]["default"] == 0, st
    print("5) en MP4 (grabado en MKV y pasado a MP4 al parar) siguen las dos pistas, con sus nombres "
          "(«{0}», «{1}») OK".format(title(st[0]), title(st[1])))

    # 6) desmarcada, o el móvil sin sonido: una sola
    app.v_container.set("mkv")
    app.v_xaudio.set(False)
    app._xaudio_changed()
    path5, _b = record(secs_code=False)
    assert len(probe(path5)) == 1
    with open(camui.CONFIG, encoding="utf-8") as f:
        assert json.load(f)["phone_audio"] is False
    app.v_xaudio.set(True)
    app._xaudio_changed()
    phone_mic.clear()
    assert pump(lambda: not app.phonecam.audio_active(SID["sid"]), 10)
    path6, _b = record(secs_code=False)
    assert len(probe(path6)) == 1
    print("6) con la casilla de «Audio» desmarcada, o si el móvil no manda sonido, una sola pista "
          "(la principal) OK")
finally:
    stop.set()
    try:
        app.eng.release_devices()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_phone_audio")
