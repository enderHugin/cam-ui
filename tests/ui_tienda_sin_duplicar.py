# ui_tienda_sin_duplicar.py
"""El cam-ui de la Microsoft Store va sin «Duplicar pantalla» del iPhone (decidido por Jaime, 2/1/2027); el de la web, con
ella. En la aplicación de verdad:    CAMUI_DEV_OS=windows xvfb-run -a python3 tests/ui_tienda_sin_duplicar.py
1) la tienda: no está en los menús, no se enciende aunque los ajustes de la web la trajeran encendida y haya un UxPlay al
   lado, y no se puede descargar;
2) la página del móvil, en un iPhone: funciona sin errores (cámara, y la pantalla con Larix) y no la menciona;
3) los textos que lleva el paquete (novedades y licencias) tampoco, y los de la web siguen enteros;
4) la web: la opción y la página, como siempre."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(HERE)
sys.path[:0] = [RAIZ, os.path.join(RAIZ, "tools", "store")]
import camui  # noqa: E402
import hacer_msix  # noqa: E402

HOME = os.path.join(HERE, "_ui_tienda_sin_duplicar_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(os.path.join(HOME, "uxplay"))
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui.HERE = HOME
camui.APP_FILE = os.path.join(HOME, "camui.py")
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.list_devices = lambda: ([], [])
camui.SCREEN_CAPTURE = False
camui.store_has_update = lambda: False
with open(os.path.join(HOME, "uxplay", "uxplay.exe"), "w") as f:
    f.write("#!/bin/sh\ntouch \"$(dirname \"$0\")/abierto\"\nsleep 60\n")
os.chmod(os.path.join(HOME, "uxplay", "uxplay.exe"), 0o755)
with open(os.path.join(HOME, "uxplay", "huella.txt"), "w") as f:
    f.write(camui.UXPLAY_SHA)
ABIERTO = os.path.join(HOME, "uxplay", "abierto")
DICE = re.compile(r"duplicar\s+pantalla|dejar de duplicar|airplay|uxplay", re.I)


def free_port():
    s = socket.socket()
    s.bind(("", 0))
    p = s.getsockname()[1]
    s.close()
    return p


camui.RTMP_LISTEN_PORT = free_port()
JS = r"""
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch({args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']});
  const c = await b.newContext({ignoreHTTPSErrors: true, viewport: {width: 390, height: 780}, userAgent:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1'});
  const p = await c.newPage(), errores = [];
  p.on('pageerror', e => errores.push(String(e)));
  await p.addInitScript(() => { delete MediaDevices.prototype.getDisplayMedia; });
  await p.goto(process.argv[1]);
  await p.click('#start'); await p.waitForTimeout(3000);
  await p.click('#mtoscreen'); await p.waitForTimeout(4000);
  const out = {html: await p.content(), texto: await p.innerText('#mpanel'), url: await p.inputValue('#murl'), err: await p.textContent('#merr')};
  await p.screenshot({path: process.argv[2]});
  await p.click('#mclose'); await p.waitForTimeout(300);
  out.cerrado = await p.evaluate(() => !document.querySelector('#mpanel').offsetParent);
  out.errores = errores;
  console.log('RESULT ' + JSON.stringify(out));
  await b.close();
})().catch(e => { console.log('ERROR ' + e); process.exit(1); });
"""
WEB = shutil.which("node") and not subprocess.run(["node", "-e", "require('playwright')"], cwd=HERE, capture_output=True).returncode
FOTOS = os.environ.get("SHOTS") or HOME


def etiquetas(m):
    """Todo lo que se lee en un menú, con sus submenús."""
    out = []
    for k in range((m.index("end") if m.index("end") is not None else -1) + 1):
        if m.type(k) in ("command", "checkbutton", "radiobutton", "cascade"):
            out.append(m.entrycget(k, "label"))
        if m.type(k) == "cascade":
            out += etiquetas(m.nametowidget(m.entrycget(k, "menu")))
    return out


def prueba(tienda):
    camui.STORE = tienda
    with open(camui.CONFIG, "w", encoding="utf-8") as f:
        json.dump({"version": 3, "fps": 30, "phonecam": {"port": free_port()}, "airplay": {"on": True}}, f)
    root = tk.Tk()
    root.withdraw()
    app = camui.CamApp(root)
    app._tray_asked = True

    def pump(cond, secs):
        t_end = time.time() + secs
        while time.time() < t_end:
            root.update()
            if cond():
                return True
            time.sleep(0.03)
        return False
    try:
        pump(lambda: False, 3)
        todo = []
        for t in app._menus:
            app._menu_fill(t)
            todo += etiquetas(app._menus[t])
        dicho = [x for x in todo if DICE.search(x)]
        assert "Pantalla de este PC (no disponible aquí)" in todo or any("Pantalla de este PC" in x for x in todo), todo
        res = {}
        if WEB:
            hub = app.phonecam
            sid = hub.new_session("iPhone")
            url = "https://127.0.0.1:{0}/cam?t={1}&sid={2}".format(hub.port, hub.token, sid)
            threading.Thread(target=lambda: res.update(r=subprocess.run(
                ["node", "-e", JS, url, os.path.join(FOTOS, "iphone-%s.png" % ("tienda" if tienda else "web"))], cwd=HERE,
                capture_output=True, text=True, timeout=90)), daemon=True).start()
            assert pump(lambda: "r" in res, 95)
            m = re.search(r"^RESULT (.*)$", res["r"].stdout, re.M)
            assert m, res["r"].stdout + res["r"].stderr
            res = json.loads(m.group(1))
            assert any(l.startswith("📱") for l in app.order), ("la cámara del iPhone no entra", app.order)
        return dicho, app.airplay.on, res
    finally:
        try:
            app.airplay.stop()
            app.eng.release_devices()
            app._phonecam_disable()
        except Exception as e:
            print("   al cerrar:", repr(e))
        root.destroy()


# 1) y 2) la de la tienda
dicho, encendido, r = prueba(True)
assert not dicho, dicho
assert not encendido and not os.path.exists(ABIERTO)
assert not camui.airplay_possible() and not camui.airplay_available()
try:
    camui.uxplay_download()
    raise SystemExit("se ha podido descargar")
except ValueError as e:
    print("   descargarlo:", e)
print("1) el de la tienda: ni en los menús, ni encendido aunque los ajustes lo trajeran, ni se puede descargar OK")
if WEB:
    assert not DICE.search(r["html"]), DICE.search(r["html"])
    assert not r["errores"] and not r["err"] and r["cerrado"], (r["errores"], r["err"])
    assert r["url"].startswith("rtmp://") and "Larix" in r["texto"] and "Sin app" not in r["texto"], r["texto"]
    print("2) su página en un iPhone: la cámara entra en el mosaico; para la pantalla, Larix ({0}); sin errores y sin "
          "mencionar «Duplicar pantalla» OK".format(r["url"]))

# 3) los textos del paquete
with open(os.path.join(RAIZ, "NOVEDADES.md"), encoding="utf-8") as f:
    nov = f.read()
with open(os.path.join(RAIZ, "LICENCIAS.md"), encoding="utf-8") as f:
    lic = f.read()
n2, l2 = hacer_msix.novedades(nov), hacer_msix.licencias(lic)
assert DICE.search(nov) and DICE.search(lic)
assert not hacer_msix.FUERA.search(n2) and not DICE.search(l2), (hacer_msix.FUERA.search(n2), DICE.search(l2))
assert "| ffmpeg" in l2 and "## Marcas" in l2 and "| pystray" in l2
assert "## pack 86" in n2 and "## pack 85" in n2 and len(n2) > 0.9 * len(nov), (len(n2), len(nov))
# (un punto se va con lo que cuelga de él; uno de dentro, solo; una versión sin nada más, entera)
t = "# N\n\n## pack 3\n- uno\n  - Duplicar\n    pantalla\n  - dos\n- tres\n\n## pack 2\n- UxPlay\n  - va con él\n\n## pack 1\n- fin\n"
assert hacer_msix.novedades(t) == "# N\n\n## pack 3\n- uno\n  - dos\n- tres\n\n## pack 1\n- fin\n", hacer_msix.novedades(t)
print("3) novedades y licencias del paquete, sin mencionarlo ({0} letras menos); las de la web, enteras OK".format(len(nov) - len(n2)))

# 4) la de la web
dicho, encendido, r = prueba(False)
assert dicho == ["Pantalla de un iPhone/iPad («Duplicar pantalla»)…"], dicho
assert camui.airplay_possible() and encendido and os.path.exists(ABIERTO)
if WEB:
    assert 'id="mair"' in r["html"] and not r["errores"], r["errores"]
print("4) el de la web: la opción, la página y lo que estaba encendido, como siempre OK")
shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_tienda_sin_duplicar")
