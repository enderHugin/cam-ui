# prueba_actualizar.py
"""Después de publicar: ¿los cam-ui que ya están en los PC ofrecen la versión nueva, y se la instalan?
Va contra la web de verdad; lo ejecuta GitHub (.github/workflows/actualizar.yml), con todo el historial a mano.
    python prueba_actualizar.py espera              hasta que la web dé la versión de este código
    python prueba_actualizar.py varias              packs anteriores (los últimos y alguno antiguo): la ven y la instalan
    python prueba_actualizar.py anterior            dice el commit del pack anterior
    python prueba_actualizar.py sola carpeta        un cam-ui anterior ya instalado (Windows), con «actualizar al abrir»: se
                                                    abre, se pone al día él solo y se vuelve a abrir"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REAL = "https://enderhugin.github.io/cam-ui/dl/"
WEB = os.environ.get("PRUEBA_WEB", REAL)        # (antes de publicar: el sitio recién hecho, servido en este equipo)
PACK_RE = re.compile(r"^APP_PACK = (\d+)", re.M)
with open(os.path.join(ROOT, "camui.py"), encoding="utf-8") as f:
    PACK = int(PACK_RE.search(f.read()).group(1))


def web(name):
    return urllib.request.urlopen(WEB + name + "?t=" + str(time.time()), timeout=30).read()


def git(*a):
    return subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True, check=True).stdout


def viejo(h, n):
    """Un archivo como era en ese commit (y, en los ensayos, que mire el sitio de prueba)."""
    return git("show", h + ":" + n).replace(REAL.encode(), WEB.encode())


def packs():
    """{pack: su último commit}, de los que han estado en main."""
    out = {}
    for h in git("log", "--format=%H", "--", "camui.py").decode().split():
        m = PACK_RE.search(git("show", h + ":camui.py").decode("utf-8", "replace"))
        if m:
            out.setdefault(int(m.group(1)), h)
    return out


def espera():
    t = time.time()
    while True:
        try:
            p = json.loads(web("update.json"))["pack"]
        except Exception as e:
            p = repr(e)
        print("la web da el pack", p, flush=True)
        if p == PACK:
            return
        assert time.time() - t < 900, "la web no da el pack {0}".format(PACK)
        time.sleep(20)


ASK = """
import json, sys
import camui
r = camui.update_check()
assert r.get("ok") and r.get("state") == "newer", {k: v for k, v in r.items() if k != "info"}
camui.update_apply(r["info"])
print("ofrece la", r["info"]["pack"], "y la instala; antes la", camui.APP_PACK)
"""


def varias():
    want = hashlib.sha256(web("camui.py")).hexdigest()
    have = packs()
    old = sorted((p for p in have if p < PACK), reverse=True)
    for p in old[:4] + [x for x in old[4:] if x % 10 == 0]:
        d = tempfile.mkdtemp()
        for n in ("camui.py", "pyi_update.py"):
            try:
                with open(os.path.join(d, n), "wb") as f:
                    f.write(viejo(have[p], n))
            except subprocess.CalledProcessError:       # (antes del pack 52 o así no lo había: se lo baja él)
                os.remove(os.path.join(d, n))
        r = subprocess.run([sys.executable, "-c", ASK], cwd=d, capture_output=True, text=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONPATH=d, PYTHONUTF8="1", CAMUI_DATA=os.path.join(d, "datos")))
        with open(os.path.join(d, "camui.py"), "rb") as f:
            got = hashlib.sha256(f.read()).hexdigest()
        assert r.returncode == 0 and got == want, (p, r.stdout[-500:], r.stderr[-1500:])
        cz = "con" if os.path.isfile(os.path.join(d, "camara.zip")) else "sin"       # (si falta, cam-ui se la baja)
        v = subprocess.run([sys.executable, "camui.py", "--version"], cwd=d, capture_output=True, text=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONUTF8="1", CAMUI_DATA=os.path.join(d, "datos"))).stdout.strip()
        assert "pack {0} ".format(PACK) in v, v
        print("pack {0}: {1}; ahora dice «{2}», {3} camara.zip OK".format(p, r.stdout.strip().splitlines()[-1], v, cz), flush=True)
        shutil.rmtree(d, ignore_errors=True)


def anterior():
    have = packs()
    print(have[max(p for p in have if p < PACK)])


def sola(prog):
    py = os.path.join(prog, "venv", "Scripts", "python.exe")
    casa = os.path.join(os.environ["USERPROFILE"], "cam-ui")
    was = PACK_RE.search(open(os.path.join(prog, "camui.py"), encoding="utf-8").read()).group(1)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=prog)
    env.pop("CAMUI_OFFLINE", None)
    if WEB != REAL:
        p = os.path.join(prog, "camui.py")
        with open(p, encoding="utf-8", newline="") as f:
            s = f.read()
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(s.replace(REAL, WEB))
    # (sin preguntar aquí si hay otra: al abrirse no lo repetiría hasta pasado un minuto)
    subprocess.run([py, "-c", "import camui; u = camui._upd(); u.set_auto(True); u.set_auto_apply(True); print('antes:', "
                    "camui.APP_PACK)"], env=env, check=True, cwd=prog)
    subprocess.Popen([os.path.join(prog, "venv", "Scripts", "pythonw.exe"), os.path.join(prog, "camui.py")], cwd=prog, env=env)
    log, t = os.path.join(casa, "camui.log"), time.time()
    want = "pack {0} ".format(PACK)
    while time.time() - t < 240:
        time.sleep(3)
        txt = open(log, encoding="utf-8", errors="replace").read() if os.path.isfile(log) else ""
        if want in txt and "dispositivos:" in txt:
            break
    time.sleep(10)
    txt = open(log, encoding="utf-8", errors="replace").read() if os.path.isfile(log) else ""
    for w in txt.splitlines():
        if re.search(r"===|datos en|ajustes tra|dispositivos:|EXCEPCION|actualiz", w):
            print("  ", w[:200])
    now = PACK_RE.search(open(os.path.join(prog, "camui.py"), encoding="utf-8").read()).group(1)
    print("en el disco: antes el pack {0}, ahora el {1}; {2:.0f} s".format(was, now, time.time() - t))
    if not (int(now) == PACK and want in txt and "dispositivos:" in txt and "EXCEPCION" not in txt):
        for n in (os.path.join(prog, "camui.log"), log):
            if os.path.isfile(n):
                print("-----", n)
                print(open(n, encoding="utf-8", errors="replace").read()[-6000:])
        raise SystemExit("no se ha puesto al día sola")
    print("se ha puesto al día sola, y se ha vuelto a abrir OK")


if __name__ == "__main__":
    dict(espera=espera, varias=varias, anterior=anterior, sola=sola)[sys.argv[1]](*sys.argv[2:])
