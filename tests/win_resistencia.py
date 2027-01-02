# win_resistencia.py
"""(resistencia.yml, en Windows de verdad) La cámara virtual de cam-ui, horas seguidas, como en una llamada larga.
    python tests/win_resistencia.py todo MINUTOS seguido|ajetreo

El cam-ui de verdad recibe una cámara de red que enseña la hora en blanco y negro y la envía a su cámara virtual. Un
programa (OpenCV) y Chrome la tienen abierta todo el rato; otros, de 32 y 64 bits, entran y salen cada 40 s.
  seguido: nadie toca cam-ui. Se mira si la memoria crece, si la imagen se va retrasando y si se para.
  ajetreo: además, cada cierto rato cam-ui se cierra de golpe y se vuelve a abrir, o la persona prueba con la cámara de
           OBS y vuelve. Los que estaban mirando tienen que seguir solos, sin volver a abrir la cámara."""
import json
import os
import subprocess
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(HERE)
sys.path.insert(0, RAIZ)
SAL = os.environ.get("RESISTENCIA") or os.path.join(RAIZ, "resistencia")
PUERTO = 8765
W, H, N, LADO, ALTO = 1280, 720, 32, 40, 320            # 32 cuadros de 40 px, a 320 px de arriba


def ahora():
    return time.perf_counter_ns() // 1000000


def pinta(im, ms):
    ms &= 0xffffff
    v = ms << 8 | ((ms & 255) + (ms >> 8 & 255) + (ms >> 16)) & 255 ^ 0xA5
    for k in range(N):
        im[ALTO:ALTO + 80, k * LADO:(k + 1) * LADO] = 235 if v >> (N - 1 - k) & 1 else 20


def lee(gris):
    """La hora (ms, 24 bits) que enseña esa imagen, o None."""
    h, w = gris.shape[:2]
    y, e = gris[int(h * (ALTO + 25) / H):int(h * (ALTO + 55) / H)], w / float(N)
    v = 0
    for k in range(N):
        v = v << 1 | int(y[:, int((k + .3) * e):int((k + .7) * e)].mean() > 127)
    ms, c = v >> 8, v & 255
    return ms if c == ((ms & 255) + (ms >> 8 & 255) + (ms >> 16)) & 255 ^ 0xA5 else None


def linea(nombre, d):
    with open(os.path.join(SAL, nombre + ".jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(d) + "\n")


def lineas(nombre):
    try:
        with open(os.path.join(SAL, nombre + ".jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.endswith("\n")]
    except OSError:
        return []


def reloj():
    """La cámara de red: la hora, sobre un fondo que se mueve."""
    import http.server
    import cv2
    yy, xx = np.mgrid[0:H, 0:W]
    fondo = np.stack([(xx // 5) % 256, (yy // 3) % 256, (xx + yy) // 8 % 256], -1).astype(np.uint8)

    class Mano(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=x")
            self.end_headers()
            t0, n = time.perf_counter(), 0
            try:
                while True:
                    im = np.roll(fondo, n * 4 % W, axis=1)
                    pinta(im, ahora())
                    j = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
                    self.wfile.write(b"--x\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(j) + j + b"\r\n")
                    n += 1
                    time.sleep(max(0, t0 + n / 30.0 - time.perf_counter()))
            except OSError:
                pass
    http.server.ThreadingHTTPServer(("127.0.0.1", PUERTO), Mano).serve_forever()


class Cuenta:
    """Lo que ve un programa en cada minuto: imágenes, retraso, y lo más que ha estado sin una hora nueva."""

    def __init__(self, nombre):
        self.nombre, self.ult, self.t_ult = nombre, None, time.perf_counter()
        self.cero()

    def cero(self):
        self.t0, self.n, self.raras, self.malas, self.ret, self.parada = time.perf_counter(), 0, 0, 0, [], 0.0

    def una(self, gris):
        t = time.perf_counter()
        self.parada = max(self.parada, t - self.t_ult)
        if gris is None:
            self.malas += 1
        else:
            ms = lee(gris)
            if ms is None:
                self.raras += 1
            elif ms != self.ult:
                self.ult, self.t_ult = ms, t
                self.n += 1
                self.ret.append((ahora() - ms) & 0xffffff)
        if t - self.t0 >= 60:
            r = sorted(self.ret) or [0]
            linea(self.nombre, {"t": time.time(), "fps": round(self.n / (t - self.t0), 1), "ret": r[len(r) // 2], "ret95": r[len(r) * 95 // 100],
                                "parada": round(self.parada, 2), "cartel": self.raras, "malas": self.malas})
            self.cero()


def lector():
    """Un programa que abre la cámara una vez y no la suelta en toda la prueba."""
    import cv2
    from pygrabber.dshow_graph import FilterGraph
    c = cv2.VideoCapture(FilterGraph().get_input_devices().index("cam-ui"), cv2.CAP_DSHOW)
    c.set(cv2.CAP_PROP_FRAME_WIDTH, W)
    c.set(cv2.CAP_PROP_FRAME_HEIGHT, H)
    q = Cuenta("lector")
    while True:
        ok, f = c.read()
        q.una(f[..., 1] if ok else None)
        if not ok:
            time.sleep(0.05)


PAGINA = """<!doctype html><meta charset=utf-8><video id=v autoplay muted playsinline></video><script>
let n = 0, raras = 0, parada = 0, ult = -1, tult = 0, ret = [], t0 = 0, fin = "";
async function go() {
  (await navigator.mediaDevices.getUserMedia({video: true})).getTracks().forEach(t => t.stop());
  const d = (await navigator.mediaDevices.enumerateDevices()).find(d => d.kind == "videoinput" && d.label.startsWith("cam-ui"));
  const s = await navigator.mediaDevices.getUserMedia({video: {deviceId: {exact: d.deviceId}, width: {ideal: 1280}, height: {ideal: 720}}});
  s.getVideoTracks()[0].onended = () => { fin = "la cámara se ha cortado"; };
  v.srcObject = s; await v.play();
  const c = document.createElement("canvas"); c.width = 640; c.height = 360; const g = c.getContext("2d", {willReadFrequently: true});
  t0 = tult = performance.now();
  const f = () => {
    const t = performance.now(); g.drawImage(v, 0, 0, 640, 360);
    const p = g.getImageData(0, 176, 640, 8).data; let x = [0, 0, 0, 0];
    for (let k = 0; k < 32; k++) { let m = 0; for (let y = 0; y < 8; y++) for (let i = 7; i < 13; i++) m += p[(y * 640 + k * 20 + i) * 4 + 1]; if (m / 48 > 127) x[k >> 3] |= 128 >> (k & 7); }
    const ms = x[0] * 65536 + x[1] * 256 + x[2]; parada = Math.max(parada, t - tult);
    if (x[3] != (((x[0] + x[1] + x[2]) & 255) ^ 0xA5)) raras++;
    else if (ms != ult) { ult = ms; tult = t; n++; ret.push((Math.round(t) - ms) & 0xffffff); }
    v.requestVideoFrameCallback(f);
  };
  v.requestVideoFrameCallback(f);
}
function dame() {
  const t = performance.now(); parada = Math.max(parada, t - tult); ret.sort((a, b) => a - b);
  const o = {fps: +(n * 1000 / (t - t0)).toFixed(1), ret: ret[ret.length >> 1] || 0, parada: +(parada / 1000).toFixed(2), cartel: raras, fin: fin};
  n = raras = parada = 0; ret = []; t0 = t; return o;
}</script>"""


def chrome():
    """Una videollamada: la página tiene la cámara abierta toda la prueba."""
    import http.server
    from playwright.sync_api import sync_playwright

    class Mano(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGINA.encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mano)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True, args=["--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page()
        pg.goto("http://127.0.0.1:{0}/".format(srv.server_address[1]))
        pg.evaluate("go()")
        base = None
        while True:
            pg.wait_for_timeout(60000)
            o = pg.evaluate("dame()")
            base = o["ret"] if base is None else base          # (su reloj es otro: cuenta lo que se mueve desde el principio)
            o["ret"] = (o["ret"] - base + 0x800000 & 0xffffff) - 0x800000
            linea("chrome", dict(o, t=time.time()))


def app():
    """El cam-ui de verdad, con su ventana. Hace lo que diga orden.txt y cuenta cómo va."""
    import tkinter as tk
    import camui
    os.makedirs(camui.DATA, exist_ok=True)
    camui.setup_logging()
    lab = "\U0001f310 Reloj"
    cfg = {}
    try:
        with open(camui.CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {"version": 3, "fps": 30, "order": [lab], "cams": {lab: {"use": True}}, "vcam": {"on": True, "size": [W, H]}, "cam_told": True,
               "net_cams": {lab: {"name": "Reloj", "alt": None, "label": lab, "spec": "http://127.0.0.1:%d/" % PUERTO, "net": True}},
               "ui": {"v": 2, "mode": "normal", "tray_asked": True}}
    with open(camui.CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    root = tk.Tk()
    a = camui.CamApp(root)
    a._tray_asked = True
    orden, last = os.path.join(SAL, "orden.txt"), [0.0]

    def mira():
        try:
            with open(orden) as f:
                o = f.read().strip()
            os.remove(orden)
            if o in ("obs", "camui"):
                a._vcam_use(o == "obs")
        except OSError:
            pass
        if time.time() - last[0] > 20:
            last[0] = time.time()
            v = a.vcam
            linea("app", {"t": time.time(), "on": a.vcam_on, "dev": v.device, "env": v.sent, "desc": v.dropped, "err": v.errors, "vista": a.previewing,
                          "dice": a.status.cget("text").strip()[:90]})
        root.after(500, mira)
    root.after(500, mira)
    root.mainloop()


def proceso(p):
    """Memoria propia (MB), «handles» e hilos de un proceso y de los que ha abierto."""
    import psutil
    try:
        r = [0.0, 0, 0]
        for q in [p] + p.children(recursive=True):
            try:
                r[0] += q.memory_info().private / 1e6
                r[1] += q.num_handles()
                r[2] += q.num_threads()
            except psutil.Error:
                pass
        return [round(r[0], 1), r[1], r[2]]
    except psutil.Error:
        return None


def sube(xs, ts):
    """Cuánto crece por hora (recta por mínimos cuadrados), sin el primer cuarto: ahí aún se está asentando."""
    k = len(xs) // 4
    return float(np.polyfit((np.array(ts[k:]) - ts[k]) / 3600.0, xs[k:], 1)[0]) if len(xs) - k > 3 else 0.0


def todo(minutos="8", modo="seguido"):
    import psutil
    import shutil
    minutos = float(minutos)
    shutil.rmtree(SAL, ignore_errors=True)
    os.makedirs(SAL)
    os.environ.update(RESISTENCIA=SAL, CAMUI_DATA=os.path.join(SAL, "datos"), PYTHONUTF8="1")
    import camui
    camui.camara_put()
    obs = camui.obs_vcam_registered()
    print("Windows", sys.getwindowsversion()[:3], "|", modo, "|", minutos, "min | la de OBS está:", obs, "| ffmpeg", camui.FFMPEG, flush=True)

    def abre(papel):
        return psutil.Process(subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), papel], cwd=RAIZ,
                                               stdout=open(os.path.join(SAL, papel + ".txt"), "a"), stderr=subprocess.STDOUT).pid)
    ps = {"reloj": abre("reloj")}
    time.sleep(2)
    ps["app"] = abre("app")
    time.sleep(25)
    ps["lector"], ps["chrome"] = abre("lector"), abre("chrome")
    mem, visitas, mal, sustos = {}, [], [], []
    t0 = prox = time.time()
    fin, prox_v, prox_s, turno = t0 + minutos * 60, t0 + 20, t0 + (900 if minutos > 60 else 150), 0
    ff = camui.FFMPEG

    def visita(k):
        """Un programa que entra, mira tres segundos y se va."""
        prog = [[ff, "-hide_banner", "-nostats", "-f", "dshow", "-i", "video=cam-ui", "-t", "3", "-f", "null", "-"],
                [os.path.join(RAIZ, "camara", "prueba32.exe"), "cam-ui", "1280", "720", "YUY2", "3"],
                [os.path.join(RAIZ, "camara", "prueba64.exe"), "cam-ui", "0", "0", "-", "3"]][k % 3]
        try:
            r = subprocess.run(prog, capture_output=True, text=True, errors="replace", timeout=40)
            ok, dice = r.returncode == 0, (r.stdout + r.stderr)[-500:]
        except subprocess.TimeoutExpired:
            ok, dice = False, "no contesta en 40 s"
        visitas.append(ok)
        if not ok:
            mal.append("visita {0} ({1}): {2}".format(k, os.path.basename(prog[0]), dice))
    while time.time() < fin:
        time.sleep(1)
        now = time.time()
        for n in ("lector", "chrome", "reloj", "app"):
            if not ps[n].is_running() or ps[n].status() == psutil.STATUS_ZOMBIE:
                mal.append("{0} se ha cerrado a los {1:.0f} min".format(n, (now - t0) / 60))
                ps[n] = abre(n)
        if now >= prox_v:
            prox_v += 40
            threading.Thread(target=visita, args=(len(visitas),), daemon=True).start()
        if modo == "ajetreo" and now >= prox_s and now < fin - 120:
            prox_s, turno = now + (900 if minutos > 60 else 150), turno + 1
            if turno % 2 or not obs:
                for q in ps["app"].children(recursive=True) + [ps["app"]]:
                    try:
                        q.kill()
                    except psutil.Error:
                        pass
                time.sleep(8)
                ps["app"] = abre("app")
                sustos.append([now, time.time(), "cerrado de golpe y vuelto a abrir"])
            else:
                with open(os.path.join(SAL, "orden.txt"), "w") as f:
                    f.write("obs")
                time.sleep(20)
                r = subprocess.run([ff, "-hide_banner", "-nostats", "-y", "-f", "dshow", "-i", "video=OBS Virtual Camera", "-ss", "2",
                                    "-frames:v", "1", os.path.join(SAL, "obs.png")], capture_output=True, text=True, errors="replace", timeout=60)
                import cv2
                im = cv2.imread(os.path.join(SAL, "obs.png"))
                ms = None if im is None else lee(im[..., 1])
                print("   con la de OBS: su hora,", ms, flush=True)
                if ms is None:
                    mal.append("con la de OBS no llega la imagen: " + r.stderr[-300:])
                with open(os.path.join(SAL, "orden.txt"), "w") as f:
                    f.write("camui")
                time.sleep(5)
                sustos.append([now, time.time(), "a la de OBS y vuelta"])
        if now >= prox:
            prox += 60
            m = dict((n, proceso(p)) for n, p in ps.items())
            for n, x in m.items():
                if x:
                    mem.setdefault(n, []).append([now] + x)
            if int((now - t0) / 60) % (10 if minutos > 60 else 2) == 0:
                u = dict((n, (lineas(n) or [{}])[-1]) for n in ("lector", "chrome", "app"))
                print("{0:4.0f} min | {1} | lector {2} | chrome {3} | enviadas {4} err {5} | visitas {6}/{7}".format(
                    (now - t0) / 60, " ".join("{0} {1}".format(n, x) for n, x in m.items()), [u["lector"].get(k) for k in ("fps", "ret", "parada")],
                    [u["chrome"].get(k) for k in ("fps", "ret", "parada")], u["app"].get("env"), u["app"].get("err"), sum(visitas), len(visitas)), flush=True)

    # ---- el resumen
    def tranquilo(t):                                          # (los minutos en los que no se ha hecho nada a propósito)
        return t - t0 > 90 and not any(a - 2 < t < b + 130 for a, b, _q in sustos)
    print("\n== resumen:", modo, round((time.time() - t0) / 60), "min; visitas", sum(visitas), "de", len(visitas), "; sustos", len(sustos))
    for n in ("lector", "chrome"):
        d = [x for x in lineas(n) if tranquilo(x["t"])]
        if len(d) < 2:
            if minutos > 60:
                mal.append(n + ": no ha mirado")
            continue
        k = max(1, len(d) // 6)
        ini, fi = np.median([x["ret"] for x in d[:k]]), np.median([x["ret"] for x in d[-k:]])
        par = sorted((x["parada"] for x in d), reverse=True)
        print("{0}: {1} min; {2} imágenes por segundo de media (el peor minuto, {3}); retraso {4:.0f} ms al principio y {5:.0f} al final; "
              "lo más parada, {6} s".format(n, len(d), round(np.mean([x["fps"] for x in d]), 1), min(x["fps"] for x in d), ini, fi, par[:3]))
        if np.median([x["fps"] for x in d]) < 24:
            mal.append("{0}: pocas imágenes".format(n))
        if abs(fi - ini) > 120:
            mal.append("{0}: el retraso cambia de {1:.0f} a {2:.0f} ms".format(n, ini, fi))
        if par[0] > 5:
            mal.append("{0}: parada {1} s sin que nadie hiciera nada".format(n, par[0]))
        if [x for x in d if x.get("fin")]:
            mal.append(n + ": " + d[-1]["fin"])
        for a, b, q in sustos:
            if not [x for x in lineas(n) if b + 60 < x["t"] < b + 200 and x["fps"] > 20]:
                mal.append("{0}: no vuelve tras «{1}»".format(n, q))
    for n, d in mem.items():
        if n == "app" and modo == "ajetreo":
            continue
        ts = [x[0] for x in d]
        s = [sube([x[k] for x in d], ts) for k in (1, 2, 3)]
        print("{0}: memoria {1} MB al cuarto de la prueba, {2} al final ({3:+.1f} MB por hora); «handles» {4} → {5} ({6:+.0f} por hora); hilos {7} → {8}".format(
            n, d[len(d) // 4][1], d[-1][1], s[0], d[len(d) // 4][2], d[-1][2], s[1], d[len(d) // 4][3], d[-1][3]))
        if minutos > 60 and (s[0] > (40 if n in ("app", "chrome") else 10) or s[1] > 100):
            mal.append("{0}: crece {1:.0f} MB y {2:.0f} «handles» por hora".format(n, s[0], s[1]))
    ap = lineas("app")
    print("cam-ui: última cuenta", ap[-1] if ap else None)
    if ap and max(x["err"] for x in ap):
        mal.append("errores al enviar: %d" % max(x["err"] for x in ap))
    regs = [os.path.join(d, f) for d, _s, fs in os.walk(camui.DATA) for f in fs if f.endswith(".log")]
    print("registros:", len(regs))
    if not regs:
        mal.append("cam-ui no ha dejado registro")
    for p in regs:                                             # (uno por cada vez que se ha abierto cam-ui)
        with open(p, encoding="utf-8", errors="replace") as f:
            t = f.read()
        if "Traceback" in t or "EXCEPCION" in t:
            mal.append("hay una excepción en " + os.path.basename(p) + ": " + t[max(0, t.find("Traceback") - 200):][:900])
    for p in ps.values():
        for q in p.children(recursive=True) + [p]:
            try:
                q.kill()
            except psutil.Error:
                pass
    print("\n".join("FALLO " + x for x in mal) or "sin fallos")
    print("fallos:", len(mal), flush=True)
    os._exit(1 if mal else 0)


if __name__ == "__main__":
    if sys.platform != "win32":
        im_ = np.zeros((H, W), np.uint8)
        pinta(im_, 0x123456)
        assert lee(im_) == 0x123456 and lee(im_[::2, ::2]) == 0x123456 and lee(np.zeros((H, W))) is None
        print("solo en Windows (.github/workflows/resistencia.yml): aquí solo se mira el reloj. OK")
    else:
        {"todo": todo, "reloj": reloj, "lector": lector, "chrome": chrome, "app": app}[sys.argv[1]](*sys.argv[2:])
