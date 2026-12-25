# ui_phone_screen.py
"""«Compartir la pantalla de este móvil» desde la misma página que su cámara (pack 69), en la aplicación de
verdad (CamApp; hace falta un display: xvfb-run -a python3 tests/ui_phone_screen.py) y con la página en
Chromium (Playwright) haciéndose pasar por un Android y por un iPhone. La app de Android de verdad se
prueba en un emulador, en GitHub (android/prueba_emulador.py); aquí, su código de envío (Envio.java, que
no tiene nada de Android), ejecutado con Java.

1) en un Android sale el botón; al tocarlo, los pasos y un enlace que abre la app con su conexión (otra,
   distinta de la de la cámara) y la huella del certificado de cam-ui; en un ordenador no sale;
2) si la app no está, el navegador vuelve a la página, que lo dice;
3) con ese enlace, el código de la app manda imagen y sonido: aparece «📱 Pantalla de …» sola en el
   mosaico, sin quitarle el sitio a la cámara, con su sonido;
4) con otra huella (no es ese cam-ui) no manda nada; y no se envía a equipos de fuera de la red;
5) en un iPhone: cam-ui se pone a esperar la emisión y la página da la dirección para Larix; una emisión
   de verdad (ffmpeg) a esa dirección se ve; pedirlo otra vez da la misma dirección."""
import io
import os
import re
import sys
import json
import time
import shutil
import socket
import threading
import subprocess
import urllib.parse

from PIL import Image
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import camui  # noqa: E402

HOME = os.path.join(HERE, "_ui_phone_screen_home")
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
camui.list_devices = lambda: ([], [])
camui.SCREEN_CAPTURE = False


def free_port():
    s = socket.socket()
    s.bind(("", 0))
    p = s.getsockname()[1]
    s.close()
    return p


camui.RTMP_LISTEN_PORT = free_port()
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": free_port()}}, f)

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, kind] = process.argv.slice(1);
  const ua = {android: 'Mozilla/5.0 (Linux; Android 14; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Mobile Safari/537.36',
              ios: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1',
              trae: 'Mozilla/5.0 (Android 14; Mobile; rv:150.0) Gecko/150.0 Firefox/150.0',
              ordenador: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Safari/537.36',
              pc: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/150.0 Safari/537.36'}[kind];
  const b = await chromium.launch({args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']});
  const c = await b.newContext({ignoreHTTPSErrors: true, userAgent: ua, viewport: {width: 390, height: 780},
                                     ...(kind === 'ordenador' ? {isMobile: true, hasTouch: true} : {})});
  const p = await c.newPage();
  if (kind === 'android' || kind === 'ios') { await p.addInitScript(() => { delete MediaDevices.prototype.getDisplayMedia; }); }
  await p.goto(url);
  const vis = s => p.evaluate(x => !!document.querySelector(x).offsetParent, s);
  const out = {button: await vis('#mscrwrap'), pcb: await vis('#scrwrap'),
               touch: await p.evaluate(() => navigator.maxTouchPoints)};
  if (kind === 'android' || kind === 'ios') {
    await p.click('#start');
    await p.waitForTimeout(2500);
    out.bar = await vis('#mtoscreen');
    await p.click('#mtoscreen');
    await p.waitForTimeout(6500);
    out.shotOk = await p.screenshot({path: process.argv[3]}).then(() => true);
    if (kind === 'android') {
      out.href = await p.getAttribute('#mgo', 'href');
      out.apk = await p.getAttribute('#mapk', 'href');
      out.faltaAntes = await vis('#mfalta');
      await p.evaluate(() => { location.hash = '#falta'; });
      await p.waitForTimeout(800);
      out.falta = await vis('#mfalta');
      out.href = await p.getAttribute('#mgo', 'href');
    } else {
      out.url = await p.inputValue('#murl');
      await p.click('#mclose'); await p.click('#mtoscreen'); await p.waitForTimeout(1500);
      out.url2 = await p.inputValue('#murl');
    }
    out.err = await p.textContent('#merr');
  }
  console.log('RESULT ' + JSON.stringify(out));
  await b.close();
})().catch(e => { console.log('ERROR ' + e); process.exit(1); });
"""
if not shutil.which("node") or subprocess.run(["node", "-e", "require('playwright')"], cwd=HERE,
                                              capture_output=True).returncode:
    print("(sin Playwright: no se prueba nada) TODO OK ui_phone_screen")
    sys.exit(0)

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
stop = threading.Event()


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def page(kind):
    """La página, en un hilo (cam-ui tiene que seguir atendiendo)."""
    hub = app.phonecam
    sid = hub.new_session({"android": "Galaxy", "ios": "iPhone", "pc": "PC Windows"}.get(kind, "Otro"))
    url = "https://127.0.0.1:{0}/cam?t={1}&sid={2}".format(hub.port, hub.token, sid)
    res = {}

    def run():
        res["r"] = subprocess.run(["node", "-e", JS, url, kind, os.path.join(SHOTS, kind + ".png")], cwd=HERE,
                                  capture_output=True, text=True, timeout=90)
    threading.Thread(target=run, daemon=True).start()
    assert pump(lambda: "r" in res, 95)
    m = re.search(r"^RESULT (.*)$", res["r"].stdout, re.M)
    assert m, res["r"].stdout + res["r"].stderr
    return json.loads(m.group(1)), sid


SHOTS = os.environ.get("SHOTS", HOME)
push = None
try:
    assert pump(lambda: app.phonecam.active and not app.busy, 30)
    hub = app.phonecam

    # 1) y 2)
    pc, _s = page("pc")
    assert not pc["button"] and pc["pcb"], pc
    # (pack 71) navegador que trae getDisplayMedia aunque no funcione, y «sitio de ordenador»
    for k in ("trae", "ordenador"):
        o, _s = page(k)
        assert o["button"] and not o["pcb"], (k, o)
    r, cam_sid = page("android")
    assert r["button"] and r["bar"] and not r["err"], r
    assert r["apk"] == camui.PHONE_APP_URL
    assert r["href"].startswith("intent://pantalla?") and ";package=" + camui.PHONE_APP_ID + ";" in r["href"]
    q = dict(urllib.parse.parse_qsl(r["href"].split("?", 1)[1].split("#Intent")[0]))
    assert q["b"] == "https://127.0.0.1:{0}".format(hub.port) and q["f"] == hub.cert_fp and len(q["f"]) == 64
    assert q["s"] != cam_sid and hub.session_name(q["s"]) == "Pantalla de Galaxy", hub.session_name(q["s"])
    print("1) en un Android, el botón (antes de empezar y con la cámara en marcha) y el enlace a la app con "
          "su propia conexión y la huella del certificado; en un ordenador no sale OK")
    assert not r["faltaAntes"] and r["falta"]
    print("2) si la app no está instalada, el navegador vuelve a la página y esta lo dice OK")

    # 3) el código de envío de la app
    src = os.path.join(os.path.dirname(HERE), "android", "src", "io", "github", "enderhugin", "camui",
                       "pantalla")
    with open(os.path.join(HOME, "P.java"), "w") as f:
        f.write('''import io.github.enderhugin.camui.pantalla.Envio;
import java.nio.file.*;
public class P { public static void main(String[] a) throws Exception {
  Envio e = new Envio(a[0], a[1], a[2]);
  if (a[3].equals("local")) { System.out.println("local " + e.esLocal()); return; }
  byte[] j = Files.readAllBytes(Paths.get(a[3])); byte[] s = new byte[14400]; long n = 5000000;
  for (int i = 0; i < s.length / 2; i++) { short v = (short) (8000 * Math.sin(i * 2 * Math.PI / 48)); s[2*i] = (byte) v; s[2*i+1] = (byte) (v >> 8); }
  long t0 = System.nanoTime(); int ok = 0;
  for (int i = 1; i <= 100; i++) { if (e.fotograma(j, 1000 + i, "enc=1;app=1") == 200) ok++; if (i %% 3 == 0) { if (e.sonido(s, 48000, n) != 200) throw new Exception("sonido"); n += 7200; } long w = i * 50L - (System.nanoTime() - t0) / 1000000; if (w > 0) Thread.sleep(w); }
  System.out.println("bien " + ok);
} }'''.replace("%%", "%"))
    subprocess.run(["javac", "-d", HOME, os.path.join(src, "Envio.java"), os.path.join(src, "Confianza.java"),
                    os.path.join(HOME, "P.java")], check=True, capture_output=True)
    jpg = os.path.join(HOME, "p.jpg")
    Image.new("RGB", (480, 1040), (20, 160, 60)).save(jpg)

    def java(*a):
        return subprocess.Popen(["java", "-cp", HOME, "P"] + list(a), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
    p = java(q["b"], q["s"], q["f"], jpg)
    lab = "📱 Pantalla de Galaxy"
    assert pump(lambda: lab in app.order, 20), app.order
    assert "📱 Galaxy" in app.order, app.order
    assert pump(lambda: p.poll() is not None, 20)
    o, e = p.communicate()
    assert "bien 100" in o, (o, e[-500:])
    ses = hub._sessions[q["s"]]
    assert ses.get("audio") is not None and Image.open(io.BytesIO(ses["jpeg"])).size == (480, 1040)
    print("3) con ese enlace, el código de la app manda 100 fotogramas y su sonido: «{0}» aparece sola en el "
          "mosaico, junto a la cámara OK".format(lab))

    # 4)
    p = java(q["b"], q["s"], "0" * 64, jpg)
    assert pump(lambda: p.poll() is not None, 20)
    assert "no es ese cam-ui" in p.communicate()[1]
    for host, want in (("127.0.0.1", "true"), ("192.168.1.7:8555", "true"), ("100.100.1.2", "true"),
                       ("8.8.8.8", "false")):
        assert java("https://" + host, q["s"], q["f"], "local").communicate()[0].strip() == "local " + want, host
    print("4) con otra huella no manda nada; y distingue un equipo de la red de uno de fuera OK")

    # 5) iPhone
    r, _s = page("ios")
    assert r["button"] and r["bar"] and not r["err"], r
    assert r["url"] == "rtmp://127.0.0.1:{0}/live/pantalla".format(camui.RTMP_LISTEN_PORT) == r["url2"], r
    lab = "📡 Pantalla de iPhone"
    assert lab in app.order and len([x for x in app.order if "Pantalla de iPhone" in x]) == 1, app.order
    assert pump(lambda: app.previewing and not app.busy, 60)

    def emit():
        global push
        while not stop.is_set():                # como Larix: insiste
            push = subprocess.Popen([camui.FFMPEG, "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi", "-i",
                                     "testsrc=size=360x640:rate=15", "-c:v", "libx264", "-preset", "ultrafast",
                                     "-tune", "zerolatency", "-g", "15", "-pix_fmt", "yuv420p", "-f", "flv", r["url"]],
                                    stderr=subprocess.DEVNULL)
            push.wait()
            time.sleep(1)
    threading.Thread(target=emit, daemon=True).start()
    src = [x for x in app.hub.sources.values() if camui._is_listen_spec(x.spec)][0]
    assert pump(lambda: src.size == (360, 640) and src.frames > 15, 40), (src.size, src.err)
    print("5) iPhone: cam-ui espera la emisión y da la dirección para Larix (la misma si se pide otra vez); "
          "una emisión a ella se ve OK")
finally:
    stop.set()
    if push is not None:
        push.kill()
    try:
        app._stop_preview()
        pump(lambda: not app.busy, 10)
        app.eng.release_devices()
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_phone_screen")
