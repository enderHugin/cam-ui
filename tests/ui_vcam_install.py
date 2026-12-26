"""Cámara virtual sin OBS: cam-ui ofrece instalarlo (o registrar su cámara) en vez de un mensaje con una
dirección que no se puede pulsar (pack 65). En la aplicación de verdad (CamApp con su ventana Tk; hace
falta un display: xvfb-run -a python3 tests/ui_vcam_install.py). Windows no está aquí: winget, el
registro de Windows y el permiso de administrador se simulan; pyvirtualcam, uno de mentira que falla
como en la captura del usuario.

Captura real (pack 64): «No se pudo abrir la cámara virtual. 'obs' backend: OBS Virtual Camera device
not found! Did you install OBS? 'unitycapture' backend: No camera registered. Did you install any
camera? Hace falta OBS Studio instalado (gratis, obsproject.com)…», con solo «Aceptar».

1) OBS sin instalar: «Instalar OBS Studio» (y «Abrir la página de descarga»); al pulsarlo (pack 83), se
   descarga a la vista (barra, MB, velocidad y lo que falta; de un servidor de verdad en este PC), se
   puede cancelar y seguir por donde iba, se pide el permiso, se instala y, hecho, la cámara virtual se
   vuelve a abrir sola y queda activa. Si se dice que no al permiso, no hay que descargarlo otra vez;
2) si no se puede mirar la página de OBS, con winget (id OBSProject.OBSStudio), diciendo que así no se
   ve cuánto lleva; y «Abrir la página de descarga» abre obsproject.com en el navegador;
3) OBS instalado pero su cámara sin registrar: «Registrar la cámara virtual», que ejecuta su
   virtualcam-install.bat como administrador; hecho, se vuelve a abrir sola;
4) si después sigue sin aparecer, ya no se ofrece lo mismo otra vez: se dice que se reinicie el PC;
   otro error (p. ej. en uso por OBS), lo que pasa y qué hacer;
5) si falla al instalar, se dice por qué y se puede volver a intentar."""
import hashlib
import http.server
import os
import sys
import json
import time
import shutil
import socket
import tempfile
import threading

import tkinter as tk
from tkinter import ttk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402
camui.DEV_OS = "windows"   # (pack 68) esto es lo de OBS, de Windows (en Linux: ui_linux_vcam)

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_vcam_install_home")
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

USER_ERR = ("'obs' backend: OBS Virtual Camera device not found! Did you install OBS?\n"
            "'unitycapture' backend: No camera registered. Did you install any camera?")


class FakeVcam:
    """pyvirtualcam de mentira: sin «la cámara de OBS», falla como en la captura."""
    installed = False
    err = USER_ERR

    class PixelFormat:
        RGB, BGR, RGBA = "RGB", "BGR", "RGBA"

    class Camera:
        def __init__(self, w, h, fps, fmt=None):
            if not FakeVcam.installed:
                raise RuntimeError(FakeVcam.err)
            self.device = "OBS Virtual Camera"

        def send(self, frame):
            pass

        def sleep_until_next_frame(self):
            time.sleep(0.03)

        def close(self):
            pass


CALLS = []
OBS = {"dir": None}
camui.obs_install_dir = lambda: OBS["dir"]
camui.winget_exe = lambda: "C:/Windows/winget.exe"
WINGET = {"ok": True}


def fake_winget():
    CALLS.append(("winget", camui.OBS_WINGET_ID))
    time.sleep(2)
    if WINGET["ok"]:
        FakeVcam.installed = True
        return True, "Instalado correctamente"
    return False, "El instalador devolvió 1602 (cancelado)"


camui.winget_install_obs = fake_winget
INSTALLER = os.urandom(1 << 20) * 5
NET = {"down": False}
GETS = []


class ObsSite(http.server.BaseHTTPRequestHandler):
    """La página de OBS en GitHub: la última versión y su instalador, que tarda unos segundos en bajar."""
    def log_message(self, *a):
        pass

    def do_GET(self):
        if NET["down"]:
            return self.send_error(403)
        body, a = INSTALLER, 0
        if self.path == "/api":
            name = "OBS-Studio-33.0.1-Windows-x64-Installer.exe"
            body = json.dumps({"assets": [{
                "name": name, "size": len(INSTALLER), "digest": "sha256:" + hashlib.sha256(INSTALLER).hexdigest(),
                "browser_download_url": camui.OBS_RELEASE_FILES + "33.0.1/" + name}]}).encode()
        else:
            GETS.append(self.headers.get("Range"))
            a = int((GETS[-1] or "bytes=0-").split("=")[1][:-1])
        self.send_response(206 if a else 200)
        self.send_header("Content-Length", str(len(body) - a))
        self.end_headers()
        try:
            for i in range(a, len(body), 65536):
                self.wfile.write(body[i:i + 65536])
                time.sleep(0.04)
        except OSError:
            pass


site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ObsSite)
threading.Thread(target=site.serve_forever, daemon=True).start()
camui.OBS_RELEASE_API = "http://127.0.0.1:{0}/api".format(site.server_port)
camui.OBS_RELEASE_FILES = "http://127.0.0.1:{0}/".format(site.server_port)
camui.exe_signature_ok = lambda path: (True, "CN=de mentira")
OBS_TMP = tempfile.mkdtemp(prefix="obs_tmp_")
camui.tempfile.gettempdir = lambda: OBS_TMP
UAC = {"ok": True}


def fake_elevated(path, params="", cwd=None, timeout=300, started=None):
    CALLS.append(("runas", os.path.basename(path), cwd))
    if path.endswith("Installer.exe"):
        with open(path, "rb") as f:
            assert f.read() == INSTALLER and params == "/S"
        time.sleep(0.8)                                         # (la ventana de permiso)
        if not UAC["ok"]:
            return False, "no se dio permiso (o no se pudo ejecutar)"
        started()
        time.sleep(3)
        OBS["dir"] = "C:/Program Files/obs-studio"
    FakeVcam.installed = True
    return True, 0


camui.run_elevated_wait = fake_elevated
OPENED = []
camui.webbrowser.open = lambda url, *a, **k: OPENED.append(url) or True
camui.list_devices = lambda: ([], [])
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 0}}, f)

root = tk.Tk()
if not os.environ.get("CAMUI_SHOT"):
    root.withdraw()
app = camui.CamApp(root)
app._tray_asked = True
app.vcam._module = FakeVcam


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def dlg():
    return app._vcam_dlg_info


def press(text):
    for b in dlg()["acts"]:
        if str(b.cget("text")) == text:
            b.invoke()
            return
    raise AssertionError("sin «{0}»: {1}".format(text, dlg()["buttons"]))


def reset():
    if app.vcam_on:
        app._vcam_disable()
    FakeVcam.installed = False
    FakeVcam.err = USER_ERR
    app._vcam_fix_tried = False
    CALLS.clear()
    OPENED.clear()


try:
    assert pump(lambda: not app.busy, 15)
    assert camui.vcam_missing_error(USER_ERR)
    assert not camui.vcam_missing_error("Virtual camera output is already in use")

    # 1) sin OBS
    reset()
    app.toggle_vcam()
    root.update()
    d = dlg()
    assert d["kind"] == "install" and d["top"].winfo_exists(), d
    assert d["buttons"] == ["Instalar OBS Studio", "Abrir la página de descarga"], d["buttons"]
    assert "no está instalado" in d["text"] and "obs-studio\\data" not in d["text"]
    assert not app.vcam_on
    says = lambda w: lambda: w in d["prog"].cget("text")
    press("Instalar OBS Studio")
    root.update()
    assert all(b.instate(["disabled"]) for b in d["acts"])
    assert pump(says("MB/s · queda"), 10), d["prog"].cget("text")
    seen = d["prog"].cget("text")
    v0 = float(d["bar"].cget("value"))
    assert "Descargando OBS Studio" in seen and "MB de 5 MB (" in seen and 100 < v0 < 950, (seen, v0)
    assert d["bar"].winfo_manager() and str(d["bar"].cget("mode")) == "determinate"
    assert "Descargando OBS Studio… " in app.status.cget("text") and "%" in app.status.cget("text")
    if os.environ.get("CAMUI_SHOT"):
        import subprocess
        subprocess.Popen(["import", "-window", "root", os.environ["CAMUI_SHOT"]])
    # cancelar: la ventana se queda, y al volver a pulsar sigue por donde iba
    assert d["close"].cget("text") == "Cancelar"
    d["close"].invoke()
    assert pump(says("Cancelado"), 5) and d["top"].winfo_exists() and not d["bar"].winfo_manager()
    assert d["close"].cget("text") == "Cerrar" and d["close"].instate(["!disabled"]) and CALLS == []
    assert all(b.instate(["!disabled"]) for b in d["acts"])
    # ... y sin dar el permiso, se dice, y no se descarga otra vez
    UAC["ok"] = False
    press("Instalar OBS Studio")
    assert pump(says("Windows te pide permiso"), 10), d["prog"].cget("text")
    assert str(d["bar"].cget("mode")) == "indeterminate" and d["close"].cget("text") == "Cerrar"
    assert pump(says("no se dio permiso"), 5)
    assert GETS[0] is None and int(GETS[1][6:-1]) > 500_000 and len(GETS) == 2, GETS
    UAC["ok"] = True
    press("Instalar OBS Studio")
    assert pump(says("Instalando OBS Studio… 1 s"), 10), d["prog"].cget("text")
    assert pump(lambda: app.vcam_on, 10), app.status.cget("text")
    assert len(GETS) == 2 and [c[1] for c in CALLS] == ["OBS-Studio-33.0.1-Windows-x64-Installer.exe"] * 2, (GETS, CALLS)
    assert not d["top"].winfo_exists() and os.listdir(OBS_TMP) == []
    print("1) sin OBS: «Instalar OBS Studio» lo descarga a la vista («{0}»); se puede cancelar y seguir; pide "
          "permiso, lo instala y la cámara virtual se vuelve a abrir sola: activa («{1}») OK".format(
              seen.replace("\n", ": "), app.status.cget("text").strip()))

    # 2) sin poder mirar la página de OBS: winget
    reset()
    OBS["dir"] = None
    NET["down"] = True
    app.toggle_vcam()
    root.update()
    d = dlg()
    press("Abrir la página de descarga")
    assert OPENED == [camui.OBS_DOWNLOAD_URL], OPENED
    press("Instalar OBS Studio")
    assert pump(says("con winget: así no se puede ver cuánto lleva"), 5), d["prog"].cget("text")
    assert pump(lambda: app.vcam_on, 10), app.status.cget("text")
    assert CALLS == [("winget", "OBSProject.OBSStudio")], CALLS
    # ... y si tampoco hay winget, se dice por qué
    reset()
    camui.winget_exe = lambda: None
    app.toggle_vcam()
    root.update()
    d = dlg()
    press("Instalar OBS Studio")
    assert pump(says("no se puede mirar la página de OBS"), 5), d["prog"].cget("text")
    d["top"].destroy()
    camui.winget_exe = lambda: "C:/Windows/winget.exe"
    print("2) sin poder mirar la página de OBS, con winget (y lo dice); «Abrir la página de descarga» abre {0} "
          "OK".format(OPENED[0] if OPENED else camui.OBS_DOWNLOAD_URL))

    # 3) OBS instalado, su cámara sin registrar
    reset()
    obs = tempfile.mkdtemp(prefix="obs_")
    wd = os.path.join(obs, "data", "obs-plugins", "win-dshow")
    os.makedirs(wd)
    open(os.path.join(wd, "virtualcam-install.bat"), "w").close()
    OBS["dir"] = obs
    app.toggle_vcam()
    root.update()
    assert dlg()["kind"] == "register" and dlg()["buttons"] == ["Registrar la cámara virtual"], dlg()
    assert "administrador" in dlg()["text"]
    press("Registrar la cámara virtual")
    assert pump(lambda: app.vcam_on, 10)
    assert CALLS == [("runas", "virtualcam-install.bat", wd)], CALLS
    print("3) OBS instalado sin su cámara registrada: «Registrar la cámara virtual» ejecuta su "
          "virtualcam-install.bat como administrador y vuelve a abrirse sola OK")
    # sin el .bat: regsvr32 de sus DLL
    os.remove(os.path.join(wd, "virtualcam-install.bat"))
    open(os.path.join(wd, "obs-virtualcam-module64.dll"), "w").close()
    prog, params, cwd = camui.obs_vcam_register_cmd(obs)
    assert prog == "cmd.exe" and "regsvr32 /s" in params and "module64.dll" in params, params
    # desde OBS 33, en otra carpeta
    wd33 = os.path.join(obs, "core", "win-dshow", "data")
    os.makedirs(wd33)
    open(os.path.join(wd33, "virtualcam-install.bat"), "w").close()
    assert camui.obs_vcam_register_cmd(obs) == (os.path.join(wd33, "virtualcam-install.bat"), "", wd33)

    # 4) sigue sin aparecer; y otro error
    reset()
    app._vcam_fix_tried = True
    app.toggle_vcam()
    root.update()
    assert dlg()["kind"] == "other" and "reiniciar el PC" in dlg()["text"], dlg()["text"]
    assert dlg()["buttons"] == ["Página de OBS Studio"]
    dlg()["top"].destroy()
    reset()
    FakeVcam.err = "Virtual camera output is already in use by another program"
    app.toggle_vcam()
    root.update()
    assert dlg()["kind"] == "other" and "already in use" in dlg()["text"] and \
        "solo puede usarla un programa" in dlg()["text"], dlg()["text"]
    dlg()["top"].destroy()
    print("4) si tras registrarla sigue sin aparecer, se dice que se reinicie el PC (no lo mismo otra "
          "vez); otro error (en uso), lo que pasa y qué hacer OK")

    # 5) falla al instalar
    reset()
    OBS["dir"] = None
    WINGET["ok"] = False
    app.toggle_vcam()
    root.update()
    press("Instalar OBS Studio")
    assert pump(lambda: "No se pudo" in dlg()["prog"].cget("text"), 10)
    assert "1602" in dlg()["prog"].cget("text") and not app.vcam_on
    assert all(b.instate(["!disabled"]) for b in dlg()["acts"])
    WINGET["ok"] = True
    press("Instalar OBS Studio")
    assert pump(lambda: app.vcam_on, 10)
    print("5) si falla al instalar, se dice por qué («{0}») y se puede volver a intentar OK".format(
        "El instalador devolvió 1602 (cancelado)"))
finally:
    try:
        app._vcam_disable()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(OBS_TMP, ignore_errors=True)
print("TODO OK ui_vcam_install")
