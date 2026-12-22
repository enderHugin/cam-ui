# ui_linux_tray.py
"""El icono de la bandeja en Linux (pack 67), como en XFCE: en la aplicación de verdad (CamApp con su
ventana Tk; hace falta un display: xvfb-run -a python3 tests/ui_linux_tray.py) y con una bandeja de
verdad (stalonetray, el mismo tipo de bandeja que el «área de notificación» del panel de XFCE).

pystray, sin GTK (el Python de cam-ui no lo tiene), dibuja el icono con X11 a pelo, que no sabe poner
menús: al pulsar el icono, cam-ui saca su propio menú (de Tk) junto al ratón.

1) sin bandeja en el escritorio: no se pone el icono (ni se queda un hilo que impida cerrar), y se
   vuelve a mirar (al entrar en la sesión cam-ui puede arrancar antes que el panel);
2) con bandeja: aparece el icono;
3) clic en el icono -> el menú de cam-ui junto al ratón, con lo mismo que en Windows (modos, grabar,
   en la red, «Iniciar con Linux», salir…);
4) «Iniciar con Linux» desde ese menú crea ~/.config/autostart/cam-ui.desktop."""
import os
import sys
import time
import shutil
import subprocess

import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import camui  # noqa: E402

HOME = os.path.join(HERE, "_ui_linux_tray_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, "config")
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.list_devices = lambda: ([], [])
assert camui.import_pystray() is not None, "hace falta pystray y python-xlib"
assert shutil.which("stalonetray") and shutil.which("xdotool"), "hace falta stalonetray y xdotool"

root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)
tray = None


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


try:
    # 1) sin bandeja
    assert camui.x11_tray_present() is False
    assert pump(lambda: getattr(app, "_tray_tries", 0) >= 1, 5), getattr(app, "_tray_tries", None)
    assert app._tray is None and app._tray_none
    assert not [t for t in __import__("threading").enumerate() if t.name == "bandeja"]
    print("1) sin bandeja en el escritorio: no se pone el icono ni queda ningún hilo; se volverá a "
          "mirar dentro de 5 s OK")

    # 2) con bandeja
    tray = subprocess.Popen(["stalonetray", "--geometry", "1x1+0+0", "--icon-size", "24",
                             "--kludges", "force_icons_size"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    assert pump(lambda: camui.x11_tray_present(), 10)
    assert pump(lambda: app._tray is not None, 8), "no apareció el icono"
    time.sleep(1.0)
    print("2) con bandeja: aparece el icono (al volver a mirar, sin reiniciar cam-ui) OK")

    # 3) clic -> menú
    subprocess.run(["xdotool", "mousemove", "12", "12", "click", "1"])
    assert pump(lambda: getattr(app, "_tray_menu", None) is not None and
                app._tray_menu.winfo_ismapped(), 10), "no salió el menú"
    m = app._tray_menu
    labs = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
    for want in ("Mostrar cam-ui", "Modo normal", "●  Grabar", "Cámara virtual", "En la red", "Iniciar con Linux",
                 "Reiniciar cámaras (pánico)", "Buscar actualizaciones...", "Salir"):
        assert want in labs, (want, labs)
    x, y = m.winfo_rootx(), m.winfo_rooty()
    assert x < 200 and y < 200, (x, y)                    # junto al ratón (arriba a la izquierda)
    print("3) clic en el icono -> el menú de cam-ui junto al ratón: {0} OK".format(" · ".join(labs)))

    # 4) Iniciar con Linux
    m.invoke(labs.index("Iniciar con Linux") + sum(1 for i in range(labs.index("Iniciar con Linux") + 1)
                                                    if m.type(i) == "separator"))
    m.unpost()
    auto = os.path.join(HOME, "config", "autostart", "cam-ui.desktop")
    assert pump(lambda: os.path.isfile(auto) and app.startup_on, 5)
    print("4) «Iniciar con Linux» desde el menú de la bandeja crea ~/.config/autostart/cam-ui.desktop OK")
finally:
    try:
        if app._tray is not None:
            app._tray.stop()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    if tray is not None:
        tray.terminate()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_linux_tray")
