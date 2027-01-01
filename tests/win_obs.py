# win_obs.py
"""Instalar OBS Studio en un Windows de verdad (el de GitHub, sin ventanas): lo mismo que hace el botón
«Instalar OBS Studio» (pack 83). Descarga el instalador de la página de OBS enseñando lo que lleva, comprueba su
huella y su firma, lo instala sin preguntar y mira que la cámara virtual ha quedado puesta."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

if sys.platform != "win32":
    print("solo en Windows (.github/workflows/instalar-obs.yml): nada que mirar aquí. OK")
    raise SystemExit
assert not camui.platform_arm()
assert camui.obs_install_dir() is None, "OBS ya estaba"
print("instalador:", camui.obs_installer_info(), flush=True)
SIGN = []
real_sign = camui.exe_signature_ok
camui.exe_signature_ok = lambda p: SIGN.append(real_sign(p)) or SIGN[-1]
state, stop, res = {"phase": "look"}, threading.Event(), []
th = threading.Thread(target=lambda: res.append(camui.obs_install(state, stop)), daemon=True)
t0 = time.time()
th.start()
seen, last = [], None
while th.is_alive() and time.time() - t0 < 900:
    ph = state["phase"]
    line = ph + (": " + state["prog"].text() if ph == "down" else "")
    if ph != last or ph == "down":
        print("{0:6.1f} s  {1}".format(time.time() - t0, line), flush=True)
    if ph != last:
        seen.append(ph)
        last = ph
    time.sleep(0.5)
print("resultado:", res, "firma:", SIGN, "en {0:.0f} s".format(time.time() - t0), flush=True)
assert res and res[0][0] is True, res
assert seen[-1] == "setup" and "down" in seen, seen
assert SIGN and SIGN[0][0] is True and "OBS" in SIGN[0][1], SIGN
d = camui.obs_install_dir()
print("OBS en", d)
for base, _dirs, files in os.walk(d):
    for n in files:
        if "virtualcam" in n.lower() or "win-dshow" in n.lower():
            print("   ", os.path.relpath(os.path.join(base, n), d), flush=True)
print("para registrarla:", camui.obs_vcam_register_cmd(d), flush=True)
# (pack 85) enviar a la cámara de OBS directamente, y otro programa que la abre y ve lo que se envía
import subprocess  # noqa: E402
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
env = dict(os.environ, PYTHONPATH=here, PYTHONUTF8="1")
assert camui.obs_vcam_registered()
snd = subprocess.Popen([sys.executable, "-u", os.path.join(here, "tools", "store", "prueba_camara.py")], env=env)
time.sleep(4)
r = subprocess.run([sys.executable, "-u", os.path.join(here, "tools", "store", "prueba_lee_camara.py")], env=env, timeout=90)
assert snd.wait(60) == 0 and r.returncode == 0
print("cámara virtual: lo que envía cam-ui es lo que ve otro programa OK", flush=True)
for base, _dirs, files in os.walk(d):
    for n in files:
        if "virtualcam" in n.lower() or "win-dshow" in n.lower():
            print("   ", os.path.relpath(os.path.join(base, n), d), flush=True)
print("para registrarla:", camui.obs_vcam_register_cmd(d), flush=True)
cam = camui.load_pyvirtualcam()
if cam:
    c = cam.Camera(1280, 720, 30, fmt=cam.PixelFormat.RGB)
    print("cámara virtual:", c.device)
    c.close()
assert camui.obs_vcam_register_cmd(d), d
print("TODO OK win_obs")
