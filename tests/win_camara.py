# win_camara.py
"""(camara.yml, en Windows de verdad) La cámara virtual propia, con un usuario normal, sin permiso de administrador.
    python win_camara.py envia 30 1280 720    envía imagen: izquierda roja, derecha azul, y una franja clara que baja
    python win_camara.py mira foto.bin ancho alto formato     ¿es eso lo que ha recibido otro programa?
    python win_camara.py chrome canal          Chrome (o Edge) de verdad: la lista, la abre y mira lo que llega"""
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def envia(secs="30", w="1280", h="720", fps="30"):
    import camui
    w, h, fps = int(w), int(h), float(fps)
    cam = camui.CamuiCam(w, h, fps)
    try:
        r = camui.CamuiCam(w, h, fps)
        r.close()
        raise SystemExit("deja que envíen dos a la vez")       # (en el mismo proceso sí deja: es él mismo)
    except RuntimeError as e:
        print("dos a la vez, no:", e)
    except SystemExit:
        cam = camui.CamuiCam(w, h, fps)
    y, uv = np.zeros((h, w), np.uint8), np.zeros((h // 2, w // 2, 2), np.uint8)
    y[:, :w // 2], uv[:, :w // 4] = 81, (90, 240)
    y[:, w // 2:], uv[:, w // 4:] = 41, (240, 110)
    print("enviando a", cam.device, (w, h), flush=True)
    t0, n = time.perf_counter(), 0
    while time.perf_counter() - t0 < float(secs):
        f = np.concatenate([y, uv.reshape(h // 2, w)])
        b = (n * 6) % (h - 40)
        f[b:b + 40] = 235
        cam.send(f)
        n += 1
        time.sleep(max(0, t0 + n / fps - time.perf_counter()))
    cam.close()
    print("enviados", n, "FIN")


def cambia(secs="12"):
    """Cambia de tamaño cuatro veces por segundo, y envía a toda prisa: el programa que mira no se puede caer."""
    import camui
    t0, k, n = time.time(), 0, 0
    while time.time() - t0 < float(secs):
        w, h = ((1920, 1080), (320, 240), (1280, 720), (640, 1136))[k % 4]
        f = np.full((h * 3 // 2, w), 40 + 30 * (k % 4), np.uint8)
        cam, t1, k = camui.CamuiCam(w, h, 60), time.time(), k + 1
        while time.time() - t1 < 0.25:
            cam.send(f)
            n += 1
            time.sleep(0.004)
        cam.close()
    print("cambios de tamaño:", k, "| enviados", n)


def rojo_azul(rgb, name):
    """La izquierda roja, la derecha azul, arriba del todo lo mismo que abajo."""
    h, w = rgb.shape[:2]
    a, b = np.median(rgb[:, w // 8:w // 3], axis=(0, 1)), np.median(rgb[:, 2 * w // 3:7 * w // 8], axis=(0, 1))
    assert a[0] > 180 and a[2] < 90 and b[2] > 180 and b[0] < 90, (name, rgb.shape, a, b)


def yuv_rgb(y, u, v):
    y, u, v = y.astype(float) - 16, u.astype(float) - 128, v.astype(float) - 128
    return np.clip(np.stack([1.164 * y + 1.596 * v, 1.164 * y - 0.392 * u - 0.813 * v, 1.164 * y + 2.017 * u], -1), 0, 255)


def a_rgb(d, w, h, f):
    d = np.frombuffer(d, np.uint8)
    if f == "RGB":
        line = (w * 3 + 3) // 4 * 4
        return d[:line * h].reshape(h, line)[::-1, :w * 3].reshape(h, w, 3)[..., ::-1].astype(float)
    if f == "YUY2":
        p = d[:w * h * 2].reshape(h, w // 2, 4)
        return yuv_rgb(p[..., [0, 2]].reshape(h, w), np.repeat(p[..., 1], 2, 1), np.repeat(p[..., 3], 2, 1))
    y, c = d[:w * h].reshape(h, w), d[w * h:w * h * 3 // 2]
    u, v = (c.reshape(h // 2, w // 2, 2)[..., k] for k in (0, 1)) if f == "NV12" else c.reshape(2, h // 2, w // 2)
    return yuv_rgb(y, *(np.repeat(np.repeat(p, 2, 0), 2, 1) for p in (u, v)))


def mira(path, save=""):
    with open(path, "rb") as f:
        w, h, kind = f.readline().split()
        rgb = a_rgb(f.read(), int(w), int(h), kind.decode())
    if save:
        from PIL import Image
        Image.fromarray(rgb.astype(np.uint8)).save(save)
    return rgb, kind.decode()


PAGE = """<!doctype html><meta charset=utf-8><video id=v autoplay muted playsinline></video><script>
async function go(name) {
  const s0 = await navigator.mediaDevices.getUserMedia({video: true}); s0.getTracks().forEach(t => t.stop());
  const all = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind == "videoinput");
  const d = all.find(d => d.label.startsWith(name));
  const out = {names: all.map(d => d.label)};
  if (!d) return out;
  const s = await navigator.mediaDevices.getUserMedia({video: {deviceId: {exact: d.deviceId}, width: {ideal: 1280}, height: {ideal: 720}}});
  v.srcObject = s; await v.play();
  const st = s.getVideoTracks()[0].getSettings();
  let n = 0, t0 = 0, t1 = 0; const seen = new Set();
  const c = document.createElement("canvas"); c.width = 64; c.height = 36; const g = c.getContext("2d", {willReadFrequently: true});
  await new Promise(ok => { const f = t => { if (!n++) t0 = t; t1 = t; g.drawImage(v, 0, 0, 64, 36);
    const p = g.getImageData(0, 0, 64, 36).data; for (let y = 0; y < 36; y++) if (p[(y * 64 + 10) * 4 + 1] > 120) { seen.add(y); break; }
    t - t0 > 4000 ? ok() : v.requestVideoFrameCallback(f); }; v.requestVideoFrameCallback(f); setTimeout(ok, 15000); });
  c.width = v.videoWidth; c.height = v.videoHeight; g.drawImage(v, 0, 0);
  out.size = [v.videoWidth, v.videoHeight]; out.fps = (n - 1) * 1000 / (t1 - t0); out.bars = seen.size; out.rate = st.frameRate;
  out.png = c.toDataURL("image/png"); s.getTracks().forEach(t => t.stop()); return out;
}</script>"""


def chrome(channel="chrome", save="navegador.png"):
    import base64
    import http.server
    import io
    import threading
    from PIL import Image
    from playwright.sync_api import sync_playwright

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE.encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        b = p.chromium.launch(channel=channel, headless=True, args=["--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page()
        pg.on("console", lambda m: print("  consola:", m.text[:200]))
        pg.goto("http://127.0.0.1:{0}/".format(srv.server_address[1]))
        r = pg.evaluate("go('cam-ui')")
        v = b.version
        b.close()
    png = r.pop("png", None)
    print(channel, v, r, flush=True)
    im = Image.open(io.BytesIO(base64.b64decode(png.split(",")[1]))).convert("RGB")
    im.save(save)
    rojo_azul(np.asarray(im, float), channel)
    assert r["bars"] > 8 and r["fps"] > 20, r
    print(channel, "OK")


if __name__ == "__main__":
    if sys.platform != "win32":
        print("solo en Windows (.github/workflows/camara.yml): nada que mirar aquí. OK")
    elif sys.argv[1] == "mira":
        for p_ in sys.argv[2:]:
            rgb_, k_ = mira(p_, p_ + ".png")
            rojo_azul(rgb_, p_)
            print(p_, k_, rgb_.shape[1::-1], "roja y azul OK")
    else:
        {"envia": envia, "cambia": cambia, "chrome": chrome}[sys.argv[1]](*sys.argv[2:])
