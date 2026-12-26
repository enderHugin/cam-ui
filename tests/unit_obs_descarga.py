# unit_obs_descarga.py
"""La descarga de OBS Studio, a la vista (pack 83): cuánto lleva, a qué velocidad y cuánto falta. Con un servidor
de verdad (en este PC) que va despacio, se corta o miente.

1) las cuentas: velocidad de los últimos segundos, lo que falta, y qué se dice si no llega nada;
2) entera y comprobada; si ya estaba descargada, no se vuelve a descargar;
3) se corta a la mitad dos veces: sigue por donde iba, sin empezar de cero; y con un servidor que no sabe seguir,
   desde el principio;
4) cancelar: se para enseguida y lo descargado se queda para la próxima;
5) si no es lo que tenía que ser, o el servidor no lo da, no vale, y se dice;
6) cuál es el instalador, en la página de OBS: el de Windows de 64 bits, y solo de su dirección."""
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

DATA = os.urandom(1 << 20) * 6
SHA = hashlib.sha256(DATA).hexdigest()
CONF = {"cut": 0, "ranges": True, "pause": 0.0, "bad": False, "api": None}
SEEN = []


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/api":
            b = json.dumps(CONF["api"]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        if self.path == "/nada":
            return self.send_error(404)
        rng = self.headers.get("Range")
        SEEN.append(rng)
        a = int(rng.split("=")[1].split("-")[0]) if rng and CONF["ranges"] else 0
        self.send_response(206 if a else 200)
        self.send_header("Content-Length", str(len(DATA) - a))
        self.end_headers()
        end = len(DATA)
        if CONF["cut"]:
            CONF["cut"] -= 1
            end = a + len(DATA) // 3
        try:
            for i in range(a, end, 65536):
                b = DATA[i:min(end, i + 65536)]
                self.wfile.write(b[::-1] if CONF["bad"] else b)
                time.sleep(CONF["pause"])
        except OSError:
            pass
        self.close_connection = True


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:{0}".format(srv.server_port)
TMP = tempfile.mkdtemp(prefix="camui_obs_")
DEST = os.path.join(TMP, "sub", "OBS.exe")


def get(stop=None, prog=None, url="/f", patience=60.0, sha=SHA):
    prog = prog or camui.Progress()
    camui.download_file(BASE + url, DEST, len(DATA), sha, prog, stop or threading.Event(), patience)
    with open(DEST, "rb") as f:
        assert f.read() == DATA
    return prog


try:
    # 1) las cuentas, con un reloj de mentira
    now = [100.0]
    p = camui.Progress(200_000_000, clock=lambda: now[0])
    assert p.text() == "0 MB de 200 MB (0 %) · calculando lo que falta…", p.text()
    for k in range(1, 101):                                     # 10 s a 5 MB/s
        now[0] += 0.1
        p.add(k * 500_000)
    assert abs(p.rate() - 5e6) < 1e5 and abs(p.left() - 30) < 1, (p.rate(), p.left())
    assert p.text() in ("50 MB de 200 MB (25 %) · 5,0 MB/s · quedan unos 30 s",
                        "50 MB de 200 MB (25 %) · 5,0 MB/s · quedan unos 35 s"), p.text()
    for k in range(1, 151):                                     # se queda en 1 MB/s: a los 10 s, ya lo sabe
        now[0] += 0.1
        p.add(50_000_000 + k * 100_000)
    assert abs(p.rate() - 1e6) < 1e5 and abs(p.left() - 135) < 3, (p.rate(), p.left())
    assert p.text().endswith("1,0 MB/s · quedan unos 2 min"), p.text()
    now[0] += 6
    assert "no llega nada" in p.text(), p.text()
    p.start(150_000_000, 200_000_000)                           # sigue por donde iba: eso no es velocidad
    now[0] += 2
    p.add(151_000_000)
    assert abs(p.rate() - 5e5) < 1e4 and "75 %" in p.text(), (p.rate(), p.text())
    said = [camui.eta_text(x) for x in (2, 12, 58, 70, 90, 119, 600, 3599, 7200)]
    assert said == ["queda muy poco", "quedan unos 15 s", "queda 1 min", "queda 1 min", "queda 1 min y medio",
                    "quedan unos 2 min", "quedan unos 10 min", "quedan unas 1,0 h", "quedan unas 2,0 h"], said
    print("1) «{0}» OK".format("50 MB de 200 MB (25 %) · 5,0 MB/s · quedan unos 30 s"))

    # 2) entera
    p = get()
    assert p.fraction() == 1.0 and SEEN == [None] and os.listdir(os.path.dirname(DEST)) == ["OBS.exe"]
    get()
    assert len(SEEN) == 1
    print("2) entera y comprobada; si ya está descargada, no se vuelve a descargar OK")

    # 3) se corta
    os.remove(DEST)
    SEEN.clear()
    CONF["cut"] = 2
    get()
    third = len(DATA) // 3
    assert SEEN == [None, "bytes={0}-".format(third), "bytes={0}-".format(2 * third)], SEEN
    os.remove(DEST)
    SEEN.clear()
    CONF.update(cut=1, ranges=False)
    get()
    assert len(SEEN) == 2
    CONF["ranges"] = True
    print("3) si se corta, sigue por donde iba (y si el servidor no sabe, desde el principio) OK")

    # 4) cancelar
    os.remove(DEST)
    CONF["pause"] = 0.03
    stop, p, out = threading.Event(), camui.Progress(), []

    def run():
        try:
            get(stop, p)
        except camui.DownloadStopped:
            out.append(time.monotonic())
    th = threading.Thread(target=run)
    th.start()
    time.sleep(1.6)
    assert 0.1 < p.fraction() < 0.95 and "calculando" not in p.text() and "MB/s · queda" in p.text(), p.text()
    seen_text = p.text()
    t0 = time.monotonic()
    stop.set()
    th.join(5)
    assert out and out[0] - t0 < 1.0 and not os.path.exists(DEST)
    kept = os.path.getsize(DEST + ".parte")
    assert kept > 500_000
    SEEN.clear()
    CONF["pause"] = 0.0
    get()
    assert SEEN == ["bytes={0}-".format(kept)], SEEN
    print("4) por el camino, «{0}»; al cancelar se para en {1:.0f} ms y la próxima sigue por donde iba OK".format(
        seen_text, 1000 * (out[0] - t0)))

    # 5) no es lo que tenía que ser
    os.remove(DEST)
    CONF["bad"] = True
    try:
        get()
        raise SystemExit("dio por bueno algo que no lo era")
    except ValueError as e:
        assert "huella" in str(e)
    assert os.listdir(os.path.dirname(DEST)) == []
    CONF["bad"] = False
    for url, port, word in (("/nada", None, "404"), ("/f", 9, "cortado")):
        try:
            camui.download_file((BASE if port is None else "http://127.0.0.1:9") + url, DEST, len(DATA), SHA,
                                camui.Progress(), threading.Event(), 1.5)
            raise SystemExit("sin error")
        except ConnectionError as e:
            assert word in str(e), e
    print("5) si no coincide con su huella no vale; y si no se puede descargar, se dice por qué OK")

    # 6) cuál es
    good = "https://github.com/obsproject/obs-studio/releases/download/33.0.1/"

    def asset(name, base=good, sha="ab" * 32):
        return {"name": name, "size": 186662440, "digest": "sha256:" + sha, "browser_download_url": base + name}
    camui.OBS_RELEASE_API = BASE + "/api"
    camui.platform_arm = lambda: False
    names = ["OBS-Studio-33.0.1-macOS-Apple.dmg", "OBS-Studio-33.0.1-Windows-arm64.zip", "OBS-Studio-33.0.1-Windows-x64-PDBs.zip",
             "OBS-Studio-33.0.1-Windows-x64.zip", "OBS-Studio-33.0.1-Windows-x64-Installer.exe"]
    CONF["api"] = {"tag_name": "33.0.1", "assets": [asset(n) for n in names]}
    assert camui.obs_installer_info() == (names[-1], good + names[-1], 186662440, "ab" * 32)
    for bad in ([], [asset(names[-1], base="https://otra.example/")], [asset(names[-1], sha="x")], [asset(names[3])]):
        CONF["api"] = {"assets": bad}
        try:
            camui.obs_installer_info()
            raise SystemExit("aceptó " + str(bad))
        except ValueError:
            pass
    print("6) de la página de OBS, el instalador de Windows de 64 bits, y solo de su dirección OK")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print("TODO OK unit_obs_descarga")
