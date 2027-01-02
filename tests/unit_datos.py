# unit_datos.py
"""(pack 85) Los datos, en la carpeta del usuario: lo que había junto al programa se trae la primera vez, y solo una.
Y la versión de la tienda (store.txt): ni se actualiza sola, ni instala paquetes, ni descarga programas."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="camui_datos_")
WIN = os.name == "nt"


def run(code, prog, **env):
    e = dict(os.environ, PYTHONPATH=prog, PYTHONUTF8="1", **env)
    for k in ("CAMUI_DEV_OS",):
        e.pop(k, None)
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, {0!r}); import camui, os, json\n".format(prog) + code],
                       capture_output=True, text=True, env=e, cwd=T, timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


try:
    prog, data = os.path.join(T, "programa"), os.path.join(T, "casa", "cam-ui")
    os.makedirs(prog)
    shutil.copy(os.path.join(ROOT, "camui.py"), prog)
    cfg = {"version": 3, "fps": 25, "dir": os.path.join(prog, "Capturas"), "order": ["X"]}
    for n, body in (("config.json", json.dumps(cfg)), ("phonecam_ca_key.pem", "clave"), ("phonecam_ca_cert.pem", "certificado"),
                    ("phonecam_devices.json", "{}"), ("otra.txt", "no es mío")):
        with open(os.path.join(prog, n), "w") as f:
            f.write(body)
    # 1) se trae, una vez, y lo de antes se queda
    out = run("print(camui.DATA); print(camui.bring_data()); print(camui.bring_data()); print(camui.rec_dir({0!r}) == camui.DEF_DIR, "
              "camui.rec_dir({1!r}))".format(cfg["dir"], os.path.join(T, "mios")), prog, CAMUI_DATA=data).splitlines()
    assert out[0] == data and out[1] == prog and out[2] == "None", out
    assert out[3] == "True " + os.path.join(T, "mios"), out
    assert sorted(os.listdir(data)) == ["config.json", "phonecam_ca_cert.pem", "phonecam_ca_key.pem", "phonecam_devices.json"]
    assert json.load(open(os.path.join(data, "config.json"))) == cfg and os.path.isfile(os.path.join(prog, "config.json"))
    print("1) ajustes, móviles y certificados, a la carpeta de datos (los de antes se quedan); solo la primera vez OK")
    # 2) los ajustes nuevos mandan
    with open(os.path.join(data, "config.json"), "w") as f:
        f.write("{}")
    assert run("print(camui.bring_data())", prog, CAMUI_DATA=data) == "None"
    assert open(os.path.join(data, "config.json")).read() == "{}"
    # 3) dónde va todo
    out = run("print(all(os.path.dirname(p) == camui.DATA for p in (camui.CONFIG, camui.LOGFILE, camui.UPDATE_STATE, camui.UPDATE_BACKUPS, "
              "camui.PHONECAM_DEVICES_FILE, camui.PHONECAM_CERT_FILE, camui.PHONECAM_KEY_FILE, camui.PHONECAM_CA_CERT_FILE, "
              "camui.PHONECAM_CA_KEY_FILE)), camui.STORE); print(camui.DEF_DIR)", prog, CAMUI_DATA=data).splitlines()
    assert out[0] == "True False", out
    if WIN:
        assert out[1].endswith("\\cam-ui") and not out[1].startswith(prog), out
        home = run("print(camui.DATA)", prog)
        assert home == os.path.join(os.path.expanduser("~"), "cam-ui"), home
    print("2) lo que ya hay no se toca; registro, ajustes, copias y certificados, todo en la misma carpeta OK")
    # 4) la de la tienda
    with open(os.path.join(prog, "store.txt"), "w") as f:
        f.write("x")
    out = run("""
camui.subprocess.run = None
assert camui.STORE
ok, why = camui.pip_install("pystray")
assert not ok and "dentro del programa" in why, why
try:
    camui.uxplay_download()
    raise SystemExit("ha descargado")
except ValueError as e:
    assert "va sin" in str(e) and not camui.airplay_possible()       # (sin «Duplicar pantalla»)
class App:
    asked = []
    def _bg(self, *a): App.asked.append("actualizar")
    def show_news(self): App.asked.append("novedades")
    def _store_watch(self): App.asked.append("preguntar a la tienda")
camui.CamApp._updates_boot(App())
import time; time.sleep(0.5)
camui.CamApp.show_updates(App())
print(App.asked)
""", prog, CAMUI_DATA=data)
    assert out == "['preguntar a la tienda', 'novedades']", out
    print("3) en la tienda: ni se actualiza sola, ni instala paquetes, ni descarga «Duplicar pantalla»; enseña las novedades OK")
    # 5) las novedades
    txt = open(os.path.join(ROOT, "NOVEDADES.md"), encoding="utf-8").read()
    with open(os.path.join(T, "n.md"), "w", encoding="utf-8") as f:
        f.write(txt)
    out = json.loads(run("print(json.dumps(camui.news_lines(open('n.md', encoding='utf-8').read(), 3)))", prog, CAMUI_DATA=data))
    assert [k for k, _l in out].count("h") == 3 and out[0][1].startswith("pack ") and all("\n" not in x for _k, x in out)
    assert any(k == "li" and x.startswith("• ") for k, x in out)
    print("4) las novedades, legibles: «{0}» y {1} puntos OK".format(out[0][1], sum(k != "h" for k, _l in out)))
finally:
    shutil.rmtree(T, ignore_errors=True)
print("TODO OK unit_datos")
