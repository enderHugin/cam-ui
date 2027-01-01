# prueba_emulador.py
"""La app de Android de verdad (el APK) en un emulador, contra el cam-ui de verdad (su servidor de móviles).
La ejecuta GitHub (.github/workflows/android.yml), que tiene aceleración para el emulador; en un PC, con
un emulador o un móvil conectado por adb:
   python3 android/prueba_emulador.py esta.apk nueva.apk otra.apk play.apk
(nueva: la 900, con la misma clave; otra: la 901, con otra clave; play: la que sale del paquete de Google Play
--play.aab--. Las tres primeras, construidas con WEB=http://10.0.2.2:8600/, que es donde esta prueba hace de web de cam-ui.)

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
8) si el PC ya no se acuerda del móvil: «Conectar», el mismo código en los dos, y ya puede compartir;
9) (app 1.3) hay versión nueva: la app lo dice; si lo descargado está mal, no se instala;
10) desde Android 12: con el permiso dado una vez, se actualiza sola, sin tocar nada, al dejar de usarla; nunca
   mientras se está viendo o compartiendo, ni si la firma otro. En los anteriores, con el botón y el «sí» de
   Android. Y la nueva sigue conectada a cam-ui, sin repetir nada;
11) (app 1.6) la de Google Play: se instala, comparte la pantalla y la cámara está en la lista; no lleva nada para
   actualizarse sola ni pide permiso para instalar."""
import io
import os
import html
import re
import socket
import sys
import time
import tempfile
import threading
import subprocess
import http.server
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


WEB = {}                                         # lo que hay en «la web de cam-ui»


class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        d = WEB.get(self.path.split("?")[0])
        self.send_response(200 if d else 404)
        self.send_header("Content-Length", str(len(d or b"")))
        self.end_headers()
        self.wfile.write(d or b"")

    def log_message(self, *a):
        pass


threading.Thread(target=http.server.ThreadingHTTPServer(("0.0.0.0", 8600), Web).serve_forever, daemon=True).start()


def publish(apk, spoil=False):
    """Pone esa versión en la web (spoil: con un byte cambiado)."""
    with open(apk, "rb") as f:
        d = f.read()
    with open(apk[:-4] + ".json", "rb") as f:
        WEB["/cam-ui-pantalla.json"] = f.read()
    WEB["/cam-ui-pantalla.apk"] = d[:-1] + bytes([d[-1] ^ 1]) if spoil else d


def installed():
    return int(re.search(r"versionCode=(\d+)", adb("shell", "dumpsys", "package", PKG)).group(1))


def job(k):
    """Que Android haga ahora lo que haría dentro de unas horas."""
    print("  ", adb("shell", "cmd", "jobscheduler", "run", "-f", PKG, str(k)).strip())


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


def find(w):
    """Como tap, pero subiendo y bajando la lista si no está a la vista."""
    for step in (None, "up", "up", "up", "down", "down", "down", "down"):
        if step:
            y = ("480", "200") if step == "up" else ("200", "480")
            adb("shell", "input", "swipe", "20", y[0], "20", y[1], "300")
            time.sleep(1)
        if tap(w, secs=3):
            return w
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


def wifi_watch():
    """La wifi de algún emulador (el de Android 12) se queda muda a mitad de prueba: no abre ni una conexión más
    con el PC, que contesta bien a los demás. Como haría cualquiera: apagarla y encenderla."""
    bad = 0
    while True:
        time.sleep(6)
        try:
            with socket.create_connection(("127.0.0.1", 8555), 2):
                pass
        except OSError:
            bad = 0                              # (es cam-ui el que está cerrado)
            continue
        try:
            out = adb("shell", "toybox nc -w 4 10.0.2.2 8555 </dev/null >/dev/null 2>&1; echo r=$?")
        except Exception:
            continue
        bad = bad + 1 if "r=1" in out else 0
        if bad >= 2:
            print("   (la wifi del emulador se ha quedado muda: se apaga y se enciende)", flush=True)
            adb("shell", "svc", "wifi", "disable")
            time.sleep(2)
            adb("shell", "svc", "wifi", "enable")
            time.sleep(12)
            bad = 0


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
    if not until(new, 30):                       # (la wifi del emulador se corta a ratos: como haría cualquiera)
        shot(name + "_otra_vez")
        print("   no llega nada; pone:", texts()[:4])
        assert tap("Compartir la pantalla", secs=30), texts()
        accept(new)
    assert until(new, 30), ("no llega nada desde la lista", texts())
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
    threading.Thread(target=wifi_watch, daemon=True).start()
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
    sdk < 29 or until(lambda: hub._sessions[s2].get("audio") is not None, 20)     # (en el emulador a veces tarda)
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

    w = adb("shell", "dumpsys", "wifi")
    held = "WifiLock{cam-ui" in w                # (en «Locks held:»; también hay «Multicast Locks held:»)
    port = hub.port                              # se cierra cam-ui y se vuelve a abrir
    hub.stop()
    time.sleep(8)
    hub = camui.PhoneCamHub(deque(), deque())
    hub.start(port)
    assert until(lambda: hub.latest(s2) is not None and hub.latest(s2)[1] > 3, 20), "no vuelve"
    assert hub._new_cam_q, "no se vuelve a añadir"
    print("4c) cam-ui se cierra y se abre otra vez: el móvil sigue solo OK")

    # el móvil no se apaga solo mientras comparte
    awake = lambda: "mWakefulness=Awake" in adb("shell", "dumpsys", "power")
    adb("shell", "settings", "put", "global", "stay_on_while_plugged_in", "0")
    adb("shell", "settings", "put", "system", "screen_off_timeout", "5000")
    n = hub.latest(s2)[1]
    time.sleep(25)
    assert awake() and until(lambda: hub.latest(s2)[1] > n + 10, 40), (awake(), hub.latest(s2)[1] - n)
    print("4d) con el apagado automático a los 5 s, a los 25 s sigue encendido y mandando OK")
    adb("shell", "settings", "put", "system", "screen_off_timeout", "1800000")
    adb("shell", "input", "keyevent", "223")     # se apaga con el botón, y se enciende un rato después
    time.sleep(3)
    n = hub.latest(s2)[1]
    time.sleep(12)
    print("   apagado con el botón: sigue mandando" if hub.latest(s2)[1] > n + 5 else "   apagado con el botón: no manda")
    assert not awake()
    adb("shell", "input", "keyevent", "224")
    adb("shell", "wm", "dismiss-keyguard")
    time.sleep(3)
    n = hub.latest(s2)[1]
    if until(lambda: hub.latest(s2)[1] > n + 5, 15) or (
            "PantallaService" in adb("shell", "dumpsys", "activity", "services", PKG)      # (no se ha cortado)
            and until(lambda: hub.latest(s2)[1] > n + 5, 60)):
        adb("shell", "am", "start", "-a", "android.settings.SETTINGS")
        time.sleep(5)
        assert like(shot("4e_adb"), frame()) < 15, like(shot("4e_adb"), frame())
        how = "sigue solo"
    else:                                        # Android 15 (los nuevos) y 16 lo cortan ellos
        adb("shell", "cmd", "statusbar", "expand-notifications")
        time.sleep(2)
        shot("4e_aviso")
        had = set(hub._sessions)
        assert tap("Toca para seguir compartiendo la pantalla"), texts()
        new = lambda: [k for k in hub._sessions if k not in had and hub.latest(k)[1] > 5]
        accept(new)
        assert until(new, 30), texts()
        s2 = new()[0]
        how = "Android lo corta, y con tocar el aviso y decir que sí sigue"
    print("4e) apagado con el botón y encendido: {0} OK".format(how))

    if sdk >= 34:                                # con PIN, los Android más nuevos lo cortan al bloquearse
        print("  ", adb("shell", "locksettings", "set-pin", "1234").strip())
        adb("shell", "input", "keyevent", "223")
        time.sleep(10)
        adb("shell", "input", "keyevent", "224")
        adb("shell", "wm", "dismiss-keyguard")
        time.sleep(3)
        shot("4f_pin")
        adb("shell", "input", "text", "1234")
        adb("shell", "input", "keyevent", "66")
        time.sleep(4)
        print("  ", adb("shell", "locksettings", "clear", "--old", "1234").strip())
        n = hub.latest(s2)[1]
        if until(lambda: hub.latest(s2)[1] > n + 5, 15):
            how = "sigue solo"
        else:
            adb("shell", "cmd", "statusbar", "expand-notifications")
            time.sleep(2)
            shot("4f_aviso")
            had = set(hub._sessions)
            assert tap("Toca para seguir compartiendo la pantalla"), texts()
            new = lambda: [k for k in hub._sessions if k not in had and hub.latest(k)[1] > 5]
            accept(new)
            assert until(new, 30), texts()
            s2 = new()[0]
            how = "Android lo corta, y con tocar el aviso y decir que sí sigue"
        print("4f) lo mismo, con PIN: {0} OK".format(how))

    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    assert tap("Detener"), "sin botón Detener"
    time.sleep(8)                                # (alguna imagen puede ir de camino)
    n = hub.latest(s2)[1]
    time.sleep(3)
    assert hub.latest(s2)[1] == n, "sigue mandando"
    shot("5_parado")
    w = adb("shell", "dumpsys", "wifi")
    print("   wifi despierta mientras se compartía:", held, "| ahora:", "WifiLock{cam-ui" in w)
    assert held and "WifiLock{cam-ui" not in w, [x for x in w.splitlines() if "ocks held" in x or "WifiLock{" in x]
    assert "Seguir compartiendo" not in " ".join(texts()), texts()
    adb("shell", "settings", "put", "system", "screen_off_timeout", "5000")
    assert until(lambda: not awake(), 40), "ya sin compartir, el móvil no se apaga"
    adb("shell", "input", "keyevent", "224")
    adb("shell", "wm", "dismiss-keyguard")
    adb("shell", "settings", "put", "system", "screen_off_timeout", "1800000")
    time.sleep(2)
    print("5) «Detener» deja de compartir (y el móvil vuelve a poder apagarse) OK")

    # si algo cierra la app a medias, al abrirla se ofrece seguir
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    sid5 = from_list("5b")
    n5 = hub.latest(sid5)[1]
    adb("shell", "am", "force-stop", PKG)
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    had = set(hub._sessions)
    assert tap("Seguir compartiendo con .*?"), texts()
    new = lambda: [k for k in hub._sessions if (k not in had and hub.latest(k)[1] > 5) or
                   (k == sid5 and hub.latest(k)[1] > n5 + 8)]
    accept(new)
    assert until(new, 30), texts()
    stop_share()
    print("5b) cerrada a medias: al abrirla, «Seguir compartiendo con …» sigue OK")

    me = lan.app()["name"]
    ok = lambda: (lambda t: me in t and "● Encendido · pack {0}".format(camui.APP_PACK) in t and "Compartir la pantalla" in t)(texts())
    assert until(ok, 30), texts()
    assert any(re.match(r"cam-ui pantalla · versión \d", t) for t in texts()), texts()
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
    for _i in range(3):                          # (al dejar de compartir, la lista se recoloca: se puede fallar el toque)
        time.sleep(2)
        assert tap("Compartir la pantalla"), texts()
        if tap("Conectar", secs=15):
            break
    else:
        raise AssertionError(texts())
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
    # (app 1.3) si el PC no contesta a lo que va para todos: «Refrescar» lo encuentra uno a uno, y a mano también
    adb("shell", "am", "force-stop", PKG)
    adb("shell", "pm", "clear", PKG)
    real_app, lan.app = lan.app, lambda: None
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    assert until(lambda: any(t.startswith("No se ve ninguno") for t in texts()), 30), texts()
    if "10.0.2." in adb("shell", "ip", "-4", "addr", "show", "wlan0") + adb("shell", "ip", "-4", "addr", "show", "eth0"):
        # (en el emulador de Android 9 el móvil está en otra red, detrás de un router: uno a uno no llega)
        for _i in range(3):                      # (la wifi del emulador se corta a ratos)
            assert tap("↻ Refrescar"), texts()
            if until(lambda: me in texts() and "Conectar" in texts(), 45):
                break
        assert me in texts() and "Conectar" in texts(), texts()
        shot("8b_refrescar")
        adb("shell", "am", "force-stop", PKG)
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        assert until(lambda: any(t.startswith("No se ve ninguno") for t in texts()), 30), texts()
    else:
        print("   (este emulador no está en la red del PC: «Refrescar» no se prueba)")
    assert tap("Añadir a mano"), texts()
    time.sleep(1)
    addr = "10.0.2.2:{0}".format(port)
    adb("shell", "input", "text", addr)
    for _i in range(3):                          # (el emulador a veces baila las teclas: se borra y se escribe otra vez)
        time.sleep(1)
        if addr in texts():
            break
        print("   mal escrito:", texts()[:4])
        adb("shell", "input", "keyevent", *(["67"] * 30))
        adb("shell", "input", "text", addr)
    assert tap("Buscar"), texts()
    assert until(lambda: me in texts() and "Conectar" in texts(), 30), texts()
    time.sleep(12)                               # (y sigue ahí, aunque no conteste a la red)
    assert me in texts(), texts()
    lan.app = real_app
    hub.forget_device(hub.list_devices()[0][0])
    assert tap("Conectar"), texts()
    assert until(lambda: hub.app_q, 20), "no pide permiso"
    assert hub.app_answer(hub.app_q.popleft(), True)
    assert until(ok, 30), texts()
    from_list("8c")

    # (app 1.4) «Sincronizar»: la claqueta dentro de la app, mientras se comparte la pantalla (sale en ella)
    def pc():                                    # (lo que hace CamApp en el PC)
        while True:
            while hub.sync_q:
                w = hub.sync_q.popleft()
                hub.sync.open()
                hub.sync.set("esperando")
                w["done"].set()
            time.sleep(0.1)
    threading.Thread(target=pc, daemon=True).start()
    vol = lambda: int((re.search(r"volume is (\d+)", adb("shell", "cmd", "media_session", "volume", "--stream", "3", "--get")) or
                       re.search(r"(\d+)", "0")).group(1))
    adb("shell", "cmd", "media_session", "volume", "--stream", "3", "--set", "2")
    v0 = vol()
    assert tap("Sincronizar"), texts()
    assert until(lambda: hub.sync.seen_t > time.time() - 2, 40), ("la claqueta no pregunta al PC", texts())
    time.sleep(2)
    shot("8d_claqueta")
    v1 = vol()
    assert tap("Empezar"), texts()
    assert until(lambda: any(e[0] == "go" for e in hub.sync.take()), 20), "«Empezar» no llega al PC"
    run = hub.sync.set("grabando", new_run=True)
    assert until(lambda: any(e[0] == "started" for e in hub.sync.take()), 20), "no empieza a parpadear"
    k8 = max((k for k in hub._sessions if hub._sessions[k]["ts"]), key=lambda k: hub._sessions[k]["ts"])
    lights = []
    t = time.time() + 6
    while time.time() < t:                       # y ese parpadeo se ve en la pantalla que se comparte
        im = Image.open(io.BytesIO(hub.latest(k8)[0])).convert("L")
        lights.append(float(np.asarray(im).mean()))
        time.sleep(0.03)
    assert min(lights) < 60 and max(lights) > 190, (min(lights), max(lights))
    assert "clk" in hub._sessions[k8] and hub._sessions[k8]["cap"], "la app no dice la hora de las imágenes"
    hub.sync.set("hecho", "Hecho.")
    time.sleep(3)
    shot("8d_hecho")
    for _i in range(3):                          # (en el emulador se pierde algún toque: como haría cualquiera)
        assert tap("Volver"), texts()
        if until(lambda: "Los cam-ui de tu red" in texts(), 10):
            break
        print("   «Volver» no ha hecho nada a la primera")
    assert "Los cam-ui de tu red" in texts(), texts()
    time.sleep(1)
    print("   volumen: {0}, en la claqueta {1}, después {2}".format(v0, v1, vol()))
    assert v1 > v0 == vol() or v0 == v1 == 0
    hub.sync.close()
    print("8d) «Sincronizar» en la app: la claqueta parpadea (de {0:.0f} a {1:.0f}), se ve en la pantalla que se "
          "comparte, y «Volver» OK".format(min(lights), max(lights)))
    stop_share()
    # (app 1.5) la cámara del móvil, desde la app. (En el emulador de Android 9 abrir la cámara tumba el propio
    # emulador -- «FATAL | Unknown format: 0x18» --: ahí no se puede probar)
    if sdk >= 31:
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        grows = lambda k, by=5, secs=20: (lambda n: until(lambda: hub.latest(k)[1] > n + by, secs))(hub.latest(k)[1])
        still = lambda k: (time.sleep(4), hub.latest(k)[1])[1] == (time.sleep(4), hub.latest(k)[1])[1]
        cams = lambda: [k for k in hub._sessions if hub._sessions[k].get("app") and not hub.is_screen(k) and hub.latest(k)[1] > 5]
        pic = lambda k: Image.open(io.BytesIO(hub.latest(k)[0])).convert("RGB")
        adb("emu", "sensor", "set", "acceleration", "0:9.81:0")
        assert find("Compartir la cámara"), texts()
        accept(cams)
        assert until(cams, 40), ("no llega la cámara", texts())
        kc = cams()[0]
        assert hub.session_name(kc).startswith("Android"), hub.session_name(kc)
        assert until(lambda: pic(kc).height > pic(kc).width, 10), pic(kc).size
        n, t = hub.latest(kc)[1], time.time()
        time.sleep(5)
        fps = (hub.latest(kc)[1] - n) / (time.time() - t)
        pic(kc).save(os.path.join(OUT, "8e_derecho.png"))
        shot("8e_camara")
        assert np.asarray(pic(kc)).std() > 5 and hub._sessions[kc].get("cap"), "no se ve nada"
        adb("emu", "sensor", "set", "acceleration", "9.81:0:0")
        assert until(lambda: pic(kc).width > pic(kc).height, 15), pic(kc).size
        pic(kc).save(os.path.join(OUT, "8e_tumbado.png"))
        adb("emu", "sensor", "set", "acceleration", "0:9.81:0")
        assert until(lambda: pic(kc).height > pic(kc).width, 15), pic(kc).size
        print("8e) «Compartir la cámara»: llega derecha, y girada al girar el móvil ({0:.0f} por segundo) OK".format(fps))
        adb("shell", "am", "start", "-a", "android.settings.SETTINGS")
        time.sleep(3)
        assert grows(kc), "al cambiar de app se corta"
        adb("shell", "input", "keyevent", "223")
        time.sleep(12)
        assert grows(kc), "con el móvil apagado se corta"
        adb("shell", "input", "keyevent", "224")
        adb("shell", "wm", "dismiss-keyguard")
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        print("8f) sigue al cambiar de app, y con el móvil apagado OK")
        had, find_ = set(hub._sessions), find("Compartir la pantalla")
        assert find_, texts()
        new = lambda: [k for k in hub._sessions if k not in had and hub.latest(k)[1] > 5]
        accept(new)
        assert until(new, 40), texts()
        ks = new()[0]
        assert hub.is_screen(ks) and grows(ks, 3, 30) and grows(kc), "la pantalla y la cámara a la vez"
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        assert find("Cambiar de cámara"), texts()
        time.sleep(3)
        assert grows(kc, 5, 30), "al cambiar de cámara no sigue"
        assert "camui-camara" in adb("logcat", "-d", "-s", "camui-camara"), "sin registro"
        print("8g) la cámara y la pantalla a la vez, y cambiar de cámara OK")
        adb("shell", "am", "start", "-a", "android.media.action.STILL_IMAGE_CAMERA")
        time.sleep(3)
        for _i in range(3):                          # (lo que pregunte la primera vez)
            tap("While using the app", "Allow", "NEXT", "Next", "Only this time", secs=3)
        lost = still(kc)
        shot("8h_otra_app")
        adb("shell", "input", "keyevent", "3")
        for x in ("com.android.camera2", "com.google.android.GoogleCamera"):
            adb("shell", "am", "force-stop", x)
        assert grows(kc, 5, 40), "al soltar la cámara la otra app, no vuelve"
        print("8h) otra app {0}; al salir de ella, sigue sola OK".format(
            "se queda la cámara: se le deja" if lost else "abre la cámara (aquí no se la quita)"))
        adb("shell", "am", "force-stop", PKG)
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        had = set(hub._sessions)
        new = lambda: [k for k in cams() if k not in had]
        assert until(new, 40), ("cerrada a medias, al abrirla no sigue", texts())
        kc = new()[0]
        assert find("Detener la cámara"), texts()
        time.sleep(3)
        assert still(kc), "sigue mandando"
        print("8i) cerrada a medias: al abrirla sigue sola; «Detener la cámara», para OK")
        adb("shell", "am", "force-stop", PKG)
        adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
        time.sleep(3)
    print("8b) si no sale solo: «Refrescar» y «Añadir a mano» lo encuentran OK")
    print("8) olvidado en el PC: «Conectar», el mismo código en los dos ({0}), y ya comparte OK".format(code))

    # 9)
    first, HOMEKEY = installed(), ("shell", "input", "keyevent", "3")
    start = ("shell", "am", "start", "-n", PKG + "/.MainActivity")
    publish(sys.argv[2], spoil=True)
    adb(*HOMEKEY)
    time.sleep(2)
    adb(*start)
    assert until(lambda: "Actualizar esta app" in texts(), 30), texts()
    shot("9_hay_otra")
    assert tap("Actualizar esta app")
    assert until(lambda: any("no coincide con su huella" in t for t in texts()), 30), texts()
    assert installed() == first < 900
    print("9) la app dice que hay otra versión; si lo descargado está mal, no la instala OK")

    # 10)
    if sdk >= 31:
        assert tap("Dar permiso para actualizarse sola"), texts()
        time.sleep(2)
        shot("10_permiso")
        assert tap("Allow from this source"), texts()
        adb("shell", "input", "keyevent", "4")
        assert until(lambda: me in texts() and "Dar permiso para actualizarse sola" not in texts(), 20), texts()
        publish(sys.argv[3])                     # la de otro
        assert tap("Actualizar esta app"), texts()
        assert until(lambda: any("no reconoce la versión descargada" in t for t in texts()), 60), texts()
        assert installed() == first
        publish(sys.argv[2])
        adb(*HOMEKEY)
        adb(*start)
        assert until(ok, 30), texts()
        job(1)                                   # se está viendo: no
        time.sleep(10)
        assert installed() == first
        from_list("10a")
        adb(*HOMEKEY)
        job(1)                                   # se está compartiendo: tampoco
        time.sleep(10)
        assert installed() == first
        stop_share()
        time.sleep(1)
        adb(*HOMEKEY)
        t0 = time.time()                         # ni se ve ni se comparte: sola, sin tocar nada
        assert until(lambda: installed() == 900, 150), adb("shell", "dumpsys", "jobscheduler", PKG)[-3000:]
        how = "sola, {0:.0f} s después de salir".format(time.time() - t0)
    else:
        publish(sys.argv[2])
        assert tap("Actualizar esta app"), texts()
        for _i in range(8):
            w = tap("Settings", "Allow from this source", "Install", "Update", secs=8)
            print("   toca:", w)
            if w == "Allow from this source":
                adb("shell", "input", "keyevent", "4")
            if until(lambda: installed() == 900, 3):
                break
        assert installed() == 900, texts()
        how = "con el botón"
    time.sleep(3)
    adb("shell", "cmd", "statusbar", "expand-notifications")
    time.sleep(2)
    shot("10_aviso")
    adb("shell", "cmd", "statusbar", "collapse")
    adb(*start)
    assert until(ok, 40), texts()
    assert "Actualizar esta app" not in texts()
    from_list("10b")
    stop_share()
    assert len(hub.list_devices()) == 1
    print("10) actualizada a la 900 ({0}); sigue conectada a cam-ui sin repetir nada OK".format(how))
    # 11) la de la tienda: el mismo programa, sin nada de actualizarse solo
    adb("uninstall", PKG)
    r = adb("install", sys.argv[4])
    assert "Success" in r, r
    hub.add_device(KEY, "Android")
    s11 = hub.screen_session(hub.new_session("Android"), "Pantalla de Android", "127.0.0.1")
    link = "camui://pantalla?b=https%3A%2F%2F10.0.2.2%3A8555&s={0}&f={1}&n=PC&q=auto&v=1&k={2}".format(s11, hub.cert_fp, KEY)
    adb("shell", "am start -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d '" + link + "'")
    accept(lambda: hub.latest(s11)[1] > 0)
    assert until(lambda: hub.latest(s11)[1] > 5, 40), ("la de Google Play no manda nada", texts())
    shot("11_tienda")
    t = texts()
    assert tap("Detener"), t
    for _i in range(4):
        adb("shell", "input", "swipe", "300", "900", "300", "200", "300")
    time.sleep(1)
    shot("11_tienda_abajo")
    t += texts()
    assert "Privacidad" in t, t
    assert not any("actualic" in w.lower() or "actualiz" in w.lower() for w in t), t
    dump = adb("shell", "dumpsys", "package", PKG)
    assert "REQUEST_INSTALL_PACKAGES" not in dump and "UPDATE_PACKAGES" not in dump, dump[:3000]
    jobs = [w for w in adb("shell", "dumpsys", "jobscheduler").splitlines() if w.strip().startswith("JOB #") and PKG in w]
    assert not jobs, ("ha dejado algo programado", jobs)
    # y avisa: cuando la hay en Google Play (no cuando solo la hay en la web), con un botón que abre su ficha
    banner = lambda: [w for w in texts() if w.startswith("Hay una versión nueva")]

    def reopen():
        adb(*HOMEKEY)
        time.sleep(2)
        adb(*start)
        assert until(lambda: me in texts(), 30), texts()
    publish(sys.argv[2])
    WEB["/cam-ui-google-play.json"] = b'{"version": 0, "nombre": ""}'
    camui.PHONE_APP_VERSION = 900
    reopen()
    time.sleep(8)
    assert not banner(), texts()
    WEB["/cam-ui-google-play.json"] = b'{"version": 901, "nombre": "9.9"}'
    reopen()
    assert until(banner, 30), texts()
    shot("11_aviso")
    assert banner() == ["Hay una versión nueva (9.9): abrir Google Play"], texts()
    assert tap("Hay una versión nueva.*?")
    time.sleep(4)
    shot("11_ficha")
    assert me not in texts(), "el botón no abre nada"
    print("11) la de Google Play: comparte, no lleva nada para actualizarse por su cuenta, y avisa si allí hay otra OK")
    print("TODO OK prueba_emulador")
finally:
    try:
        shot("9_final")
    except Exception:
        pass
    with open(os.path.join(OUT, "logcat.txt"), "w") as f:
        f.write(adb("logcat", "-d", "-s", "camui:V", "camui-pantalla:V", "AndroidRuntime:E") + "\n=====\n" +
                adb("logcat", "-d", "-t", "3000"))
