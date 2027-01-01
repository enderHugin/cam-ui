# prueba_actualizar.py
"""Después de publicar: ¿la app que ya está en los móviles ofrece la versión nueva, y se la instala? Contra la web de
verdad, en un emulador (.github/workflows/actualizar.yml):    python3 android/prueba_actualizar.py
Instala la app publicada anterior (firmada con la clave de siempre, sale del historial), la abre y la deja en segundo
plano. Desde Android 12, con el permiso dado, se pone al día ella sola; antes de Android 12, con el botón y el «sí»."""
import html
import json
import os
import re
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = "io.github.enderhugin.camui.pantalla"
OUT = os.environ.get("CAPTURAS", ".")
os.makedirs(OUT, exist_ok=True)


def adb(*a, binary=False):
    r = subprocess.run(["adb"] + list(a), capture_output=True, timeout=120)
    return r.stdout if binary else (r.stdout + r.stderr).decode("utf-8", "replace")


def git(*a):
    return subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True, check=True).stdout


def screen():
    adb("shell", "uiautomator", "dump", "/sdcard/u.xml")
    return adb("shell", "cat", "/sdcard/u.xml")


def texts():
    return [html.unescape(t) for t in re.findall(r' text="([^"]+)"', screen())]


def tap(*names, secs=20):
    t = time.time() + secs
    while time.time() < t:
        x = screen()
        for w in names:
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
        time.sleep(1)
    return False


def shot(n):
    with open(os.path.join(OUT, n + ".png"), "wb") as f:
        f.write(adb("exec-out", "screencap", "-p", binary=True))


def installed():
    return int(re.search(r"versionCode=(\d+)", adb("shell", "dumpsys", "package", PKG)).group(1))


with open(os.path.join(ROOT, "site", "cam-ui-pantalla.json"), encoding="utf-8") as f:
    new = json.load(f)
for h in git("log", "--format=%H", "--", "site/cam-ui-pantalla.json").decode().split():
    old = json.loads(git("show", h + ":site/cam-ui-pantalla.json"))
    if old["version"] < new["version"]:
        break
else:
    raise SystemExit("no hay una anterior con la que probar")
with open("anterior.apk", "wb") as f:
    f.write(git("show", h + ":site/cam-ui-pantalla.apk"))
sdk = int(adb("shell", "getprop", "ro.build.version.sdk").strip())
print("Android API", sdk, "| de la", old["nombre"], "a la", new["nombre"], flush=True)
adb("uninstall", PKG)
r = adb("install", "anterior.apk")
assert "Success" in r, r
assert installed() == old["version"]
start = ("shell", "am", "start", "-n", PKG + "/.MainActivity")
adb(*start)
assert until(lambda: "Actualizar esta app" in texts(), 90), texts()
shot("1_la_ofrece")
print("la", old["nombre"], "dice que hay otra OK", flush=True)
t0 = time.time()
if sdk >= 31:
    adb("shell", "appops", "set", PKG, "REQUEST_INSTALL_PACKAGES", "allow")
    adb("shell", "input", "keyevent", "3")
    assert until(lambda: installed() == new["version"], 180), adb("shell", "dumpsys", "jobscheduler", PKG)[-3000:]
    how = "sola, {0:.0f} s después de salir de ella".format(time.time() - t0)
else:
    # (al dar el permiso, unos Android siguen con la instalación y otros vuelven a la app, y hay que tocar otra vez el botón.
    # El permiso es un interruptor: se toca una sola vez)
    todo = ["Settings", "Allow from this source", "Install", "Update", "Actualizar esta app"]
    for _i in range(14):
        w = tap(*todo, secs=10)
        print("   toca:", w, flush=True)
        if w == "Allow from this source":
            todo.remove(w)
            time.sleep(1)
            adb("shell", "input", "keyevent", "4")
        if until(lambda: installed() == new["version"], 6):
            break
    assert installed() == new["version"], texts()
    how = "con el botón y el «sí» de Android"
time.sleep(3)
adb(*start)
assert until(lambda: any("versión " + new["nombre"] in t for t in texts()), 40), texts()
time.sleep(5)
assert "Actualizar esta app" not in texts(), texts()
shot("2_ya_es_la_nueva")
print("instalada", how, "y abierta: ya es la", new["nombre"], "OK")
print("TODO OK prueba_actualizar")
