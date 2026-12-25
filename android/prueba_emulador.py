# prueba_emulador.py
"""La app de Android de verdad (el APK) en un emulador, contra el cam-ui de verdad (su servidor de móviles).
La ejecuta GitHub (.github/workflows/android.yml), que tiene aceleración para el emulador; en un PC, con
un emulador o un móvil conectado por adb:   python3 android/prueba_emulador.py cam-ui-pantalla.apk

1) se instala y se abre con el enlace de la página; se aceptan los permisos y «compartir»;
2) llega la pantalla (la que se ve: se compara con una captura de adb), con su forma, y sonido;
3) con la app tapada por otra (Ajustes), sigue llegando, y es lo que hay ahora en la pantalla;
3b) reutiliza las conexiones (una segura nueva por imagen, por wifi, hunde los fotogramas);
4) al girar el móvil (varias veces), la imagen que llega también gira;
4b) si la app que se ve no gira la pantalla (videollamada), se gira según cómo se sujeta el móvil;
4c) si cam-ui se cierra y se vuelve a abrir, sigue solo;
5) «parar» deja de compartir;
6) (app 1.2) ese cam-ui ha quedado en la lista de la app, encendido: se comparte desde ahí con un toque;
7) con cam-ui cerrado, la app (cerrada y abierta otra vez) dice que no responde; al volver, con otro
   certificado, vuelve a salir encendido y se comparte sin repetir nada;
8) si el PC ya no se acuerda del móvil: «Conectar», el mismo código en los dos, y ya puede compartir."""
import io
import os
import html
import re
import sys
import time
import tempfile
import subprocess
from collections import deque

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

OUT = os.environ.get("CAPTURAS", tempfile.mkdtemp())
os.makedirs(OUT, exist_ok=True)
HOME = tempfile.mkdtemp()
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
PKG = camui.PHONE_APP_ID


def adb(*a, binary=False):
    r = subprocess.run(["adb"] + list(a), capture_output=True, timeout=120)
    return r.stdout if binary else (r.stdout + r.stderr).decode("utf-8", "replace")


def texts():
    """Lo que pone ahora en la pantalla del móvil."""
    adb("shell", "uiautomator", "dump", "/sdcard/u.xml")
    return [html.unescape(t) for t in re.findall(r' text="([^"]+)"', adb("shell", "cat", "/sdcard/u.xml"))]


def shot(name):
    im = Image.open(io.BytesIO(adb("exec-out", "screencap", "-p", binary=True))).convert("RGB")
    im.save(os.path.join(OUT, name + ".png"))
    return im


def tap(*texts, secs=20):
    """Toca el botón con uno de esos textos."""
    t = time.time() + secs
    while time.time() < t:
        adb("shell", "uiautomator", "dump", "/sdcard/u.xml")
        x = adb("shell", "cat", "/sdcard/u.xml")
        for w in texts:
            m = re.search(r'<node[^>]*text="' + w + r'"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x, re.I)
            if m:
                a = [int(v) for v in m.groups()]
                adb("shell", "input", "tap", str((a[0] + a[2]) // 2), str((a[1] + a[3]) // 2))
                time.sleep(1)
                return w
        time.sleep(1)
    return None


def until(cond, secs):
    t = time.time() + secs
    while time.time() < t:
        if cond():
            return True
        time.sleep(0.2)
    return False


CONEX = []                                       # cada conexión nueva que abre la app
_setup = camui._PhoneCamHandler.setup


def setup(self):
    CONEX.append(time.time())
    _setup(self)


camui._PhoneCamHandler.setup = setup
hub = camui.PhoneCamHub(deque(), deque())
hub.start(8555)
lan = camui.LanFinder()                          # para que la app lo encuentre
lan.app = lambda: hub.app_info()
lan.start()
KEY = "clave-de-este-movil-0123456789"           # la que la página guarda en ese móvil
hub.add_device(KEY, "Android")
sid = hub.new_session("Android")
s2 = hub.screen_session(sid, "Pantalla de Android", "127.0.0.1")
frame = lambda: Image.open(io.BytesIO(hub.latest(s2)[0])).convert("RGB")


def like(a, b):
    """Diferencia media (0-255) entre dos imágenes, a tamaño pequeño."""
    k = (90, 160)
    return float(np.abs(np.asarray(a.resize(k), float) - np.asarray(b.resize(k), float)).mean())


def accept(cond):
    """Dice que sí a lo que pregunta Android."""
    while True:
        w = tap("While using the app", "Allow", "Start now", "Start", "Share screen", "Next", "A single app", secs=12)
        print("   toca:", w)
        if w == "A single app":                 # Android 14: elegir la pantalla entera
            tap("Entire screen", "Share entire screen")
        if w is None or cond():
            return


def from_list(name):
    """«Compartir la pantalla» en la lista de la app. Devuelve la conexión nueva, con la imagen llegando."""
    had = set(hub._sessions)
    assert tap("Compartir la pantalla", secs=30), texts()
    new = lambda: [k for k in hub._sessions if k not in had and hub.latest(k)[1] > 5]
    accept(new)
    assert until(new, 30), "no llega nada desde la lista"
    for _i in range(8):                          # (la wifi del emulador se corta a ratos)
        time.sleep(3)
        a, b = shot(name + "_adb"), Image.open(io.BytesIO(hub.latest(new()[0])[0])).convert("RGB")
        b.save(os.path.join(OUT, name + "_llega.png"))
        if like(a, b) < 12:
            return new()[0]
    raise AssertionError(like(a, b))


def stop_share():
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    assert tap("Detener"), "sin botón Detener"


try:
    sdk = int(adb("shell", "getprop", "ro.build.version.sdk").strip())
    print("Android API", sdk)
    adb("uninstall", PKG)
    r = adb("install", sys.argv[1])
    assert "Success" in r, r
    link = "camui://pantalla?b=https%3A%2F%2F10.0.2.2%3A8555&s={0}&f={1}&n=PC&q=auto&v=1&k={2}".format(
        s2, hub.cert_fp, KEY)
    print(adb("shell", "am start -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d '" + link + "'"))
    accept(lambda: hub.latest(s2)[1] > 0)
    shot("1_app")
    assert until(lambda: hub.latest(s2)[1] > 5, 30), "no llega nada"
    print("1) instalada, abierta con el enlace, permisos dados y compartiendo OK")

    time.sleep(3)
    a, b = shot("2_adb"), frame()
    b.save(os.path.join(OUT, "2_llega.png"))
    assert abs(a.width / a.height - b.width / b.height) < 0.02 and like(a, b) < 12, (a.size, b.size, like(a, b))
    n0, t0 = hub.latest(s2)[1], time.time()
    snd = hub._sessions[s2].get("audio")
    assert sdk < 29 or snd is not None, "sin sonido"
    print("2) llega lo que se ve en la pantalla ({0}x{1}; diferencia {2:.1f}){3} OK".format(
        b.width, b.height, like(a, b), ", y el sonido" if snd else ""))

    adb("shell", "am", "start", "-a", "android.settings.SETTINGS")
    time.sleep(3)
    for _i in range(6):                          # moviéndose, para contar fotogramas
        adb("shell", "input", "swipe", "300", "1000", "300", "300", "400")
        adb("shell", "input", "swipe", "300", "300", "300", "1000", "400")
    n1, t1 = hub.latest(s2)[1], time.time()
    time.sleep(3)
    a, b = shot("3_adb"), frame()
    b.save(os.path.join(OUT, "3_llega.png"))
    assert like(a, b) < 12, like(a, b)
    print("3) con la app tapada, sigue llegando lo que hay en la pantalla ({0:.1f} fotogramas/s en el emulador) "
          "OK".format((n1 - n0) / (t1 - t0)))

    n = hub._sessions[s2]["gen"]
    assert n > 60 and len(CONEX) < 20, (n, len(CONEX))      # (3 a la vez y la del sonido, y se reutilizan)
    print("3b) {0} imágenes por {1} conexiones: se reutilizan OK".format(n, len(CONEX)))

    adb("shell", "settings", "put", "system", "accelerometer_rotation", "0")
    adb("shell", "settings", "put", "system", "user_rotation", "1")
    for k in range(6):                           # girar, volver, girar...
        rot = (k + 1) % 2
        adb("shell", "settings", "put", "system", "user_rotation", str(rot))
        assert until(lambda: (frame().width > frame().height) == bool(rot), 20), (k, frame().size)
        time.sleep(3)
        a, b = shot("4_adb"), frame()
        b.save(os.path.join(OUT, "4_llega.png"))
        assert abs(a.width / a.height - b.width / b.height) < 0.02 and like(a, b) < 15, \
            (k, a.size, b.size, like(a, b))
    print("4) girado y vuelto a girar, 6 veces: llega como se ve OK")

    # la pantalla sigue en vertical (como en una videollamada), pero el móvil se sujeta tumbado
    adb("shell", "settings", "put", "system", "user_rotation", "0")
    assert until(lambda: frame().height > frame().width, 20)
    for g, cuarto in (("9.81:0:0", Image.ROTATE_90), ("-9.81:0:0", Image.ROTATE_270), ("0:9.81:0", None)):
        adb("emu", "sensor", "set", "acceleration", g)
        assert until(lambda: (frame().width > frame().height) == (cuarto is not None), 20), (g, frame().size)
        time.sleep(4)
        a, b = shot("4b_adb"), frame()
        b.save(os.path.join(OUT, "4b_llega.png"))
        a = a.transpose(cuarto) if cuarto is not None else a
        assert like(a, b) < 15, (g, a.size, b.size, like(a, b))
    print("4b) pantalla en vertical y móvil tumbado (a un lado y al otro): llega derecha OK")

    port = hub.port                              # se cierra cam-ui y se vuelve a abrir
    hub.stop()
    time.sleep(8)
    hub = camui.PhoneCamHub(deque(), deque())
    hub.start(port)
    assert until(lambda: hub.latest(s2) is not None and hub.latest(s2)[1] > 3, 20), "no vuelve"
    assert hub._new_cam_q, "no se vuelve a añadir"
    print("4c) cam-ui se cierra y se abre otra vez: el móvil sigue solo OK")

    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    assert tap("Detener"), "sin botón Detener"
    time.sleep(8)                                # (alguna imagen puede ir de camino)
    n = hub.latest(s2)[1]
    time.sleep(3)
    assert hub.latest(s2)[1] == n, "sigue mandando"
    shot("5_parado")
    print("5) «Detener» deja de compartir OK")

    me = lan.app()["name"]
    ok = lambda: (lambda t: me in t and "● Encendido" in t and "Compartir la pantalla" in t)(texts())
    assert until(ok, 30), texts()
    shot("6_lista")
    sid6 = from_list("6")
    assert hub.session_name(sid6).startswith("Pantalla de Android"), hub.session_name(sid6)
    stop_share()
    print("6) «{0}» sale en la lista, encendido, y se comparte desde ahí con un toque OK".format(me))

    adb("shell", "am", "force-stop", PKG)
    hub.stop()
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    off = lambda: any(t.startswith("○ No responde") for t in texts())
    assert until(lambda: me in texts() and off(), 40), texts()
    shot("7_apagado")
    fp = hub.cert_fp
    os.remove(camui.PHONECAM_CERT_FILE)          # (como si el PC tuviera otra IP)
    hub = camui.PhoneCamHub(deque(), deque())
    hub.start(port)
    assert hub.cert_fp != fp
    assert until(ok, 40), texts()
    from_list("7")
    stop_share()
    print("7) cam-ui cerrado: no responde; abierto con otro certificado: encendido, y comparte sin repetir "
          "nada OK")

    hub.forget_device(KEY)
    assert tap("Compartir la pantalla"), texts()
    assert tap("Conectar", secs=30), texts()
    assert until(lambda: hub.app_q, 20), "no pide permiso"
    p = hub.app_q.popleft()
    code = p["code"][:3] + " " + p["code"][3:]
    assert until(lambda: code in texts(), 20), (code, texts())
    shot("8_codigo")
    assert hub.app_answer(p, True)
    assert until(ok, 30), texts()
    assert len(hub.list_devices()) == 1 and hub.list_devices()[0][1]["name"].startswith("Android · "), \
        hub.list_devices()
    from_list("8")
    stop_share()
    print("8) olvidado en el PC: «Conectar», el mismo código en los dos ({0}), y ya comparte OK".format(code))
    print("TODO OK prueba_emulador")
finally:
    try:
        shot("9_final")
    except Exception:
        pass
    with open(os.path.join(OUT, "logcat.txt"), "w") as f:
        f.write(adb("logcat", "-d", "-t", "3000"))
