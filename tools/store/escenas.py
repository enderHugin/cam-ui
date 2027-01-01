# escenas.py
"""(capturas de la ficha de la tienda) Tres cámaras de mentira en la red, con dibujos propios que se mueven: un teclado, una
batería y una mesa de mezclas. Sin personas ni marcas.
    python escenas.py config.json     deja esas cámaras en los ajustes y las sirve en http://127.0.0.1:8701..8703/
    python escenas.py --foto          guarda una imagen de cada una"""
import http.server
import io
import json
import math
import os
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFilter

W, H, S = 1280, 720, 2


def fondo(a, b, cx, cy):
    """Una mesa iluminada: del color a (donde da la luz) al b (en las esquinas)."""
    im = Image.new("RGB", (64, 36))
    for y in range(36):
        for x in range(64):
            d = min(1, math.hypot((x / 64 - cx) * 1.3, y / 36 - cy) / .95)
            im.putpixel((x, y), tuple(round(p + (q - p) * d) for p, q in zip(a, b)))
    return im.resize((W * S, H * S), Image.BICUBIC)


def sombra(im, caja, r, fuerza=150, dy=18):
    s = Image.new("L", (W, H), 0)
    x0, y0, x1, y1 = caja
    ImageDraw.Draw(s).rounded_rectangle((x0, y0 + dy, x1, y1 + dy), r, fill=fuerza)
    s = s.filter(ImageFilter.GaussianBlur(16)).resize(im.size)
    im.paste((6, 6, 10), (0, 0), s)


def caja(d, c, r, **k):
    d.rounded_rectangle([v * S for v in c], r * S, width=k.pop("w", 1) * S, **k)


def disco(d, x, y, r, **k):
    d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], width=k.pop("w", 1) * S, **k)


def teclado():
    im = fondo((120, 84, 58), (38, 26, 22), .4, .25)
    sombra(im, (70, 150, 1210, 640), 18)
    d = ImageDraw.Draw(im)
    caja(d, (70, 150, 1210, 640), 18, fill=(30, 31, 36), outline=(58, 60, 68))
    for k in range(8):
        disco(d, 130 + k * 62, 205, 17, fill=(52, 54, 62), outline=(88, 91, 102), w=2)
        a = -2.2 + k * .55
        d.line([((130 + k * 62) * S, 205 * S), ((130 + k * 62 + 13 * math.cos(a)) * S, (205 + 13 * math.sin(a)) * S)],
               fill=(245, 176, 66), width=3 * S)
    caja(d, (660, 178, 900, 236), 6, fill=(18, 42, 48), outline=(70, 110, 118))
    for k in range(24):
        h = 8 + 30 * abs(math.sin(k * .7) * math.cos(k * .23))
        d.rectangle([(672 + k * 9) * S, (228 - h) * S, (677 + k * 9) * S, 228 * S], fill=(88, 214, 202))
    for k in range(8):
        caja(d, (930 + (k % 4) * 64, 176 + (k // 4) * 34, 984 + (k % 4) * 64, 202 + (k // 4) * 34), 4,
             fill=(200, 78, 62) if k == 2 else (66, 69, 80))

    def cuadro(t):
        f = im.copy()
        q = ImageDraw.Draw(f)
        toca = {(2, 4, 6, 9), (3, 5, 7, 10), (0, 2, 4, 11), (1, 4, 8, 11)}
        ahora = sorted(toca)[int(t * 1.4) % 4]
        for n in range(15):
            x, on = 92 + n * 73.1, n in ahora
            caja(q, (x, 270, x + 70, 618 if not on else 624), 5, fill=(206, 222, 240) if on else (244, 241, 234),
                 outline=(150, 148, 142))
            q.rectangle([(x + 3) * S, (608 if not on else 618) * S, (x + 67) * S, (616 if not on else 622) * S], fill=(206, 202, 192))
        for n in range(14):
            if n % 7 in (0, 1, 3, 4, 5):
                x = 92 + n * 73.1 + 49
                caja(q, (x, 268, x + 44, 480), 4, fill=(22, 22, 26))
                caja(q, (x + 6, 270, x + 38, 462), 4, fill=(48, 48, 54))
        return f
    return cuadro


def bateria():
    im = fondo((92, 96, 116), (22, 23, 34), .5, .45)
    d = ImageDraw.Draw(im)
    for k in range(7):                                                             # alfombra
        caja(d, (150 + k * 14, 50 + k * 14, 1130 - k * 14, 690 - k * 14), 30, fill=(128 - k * 7, 44 + k * 3, 48 + k * 2))
    TAMBOR = ((640, 420, 150), (430, 420, 92), (520, 232, 78), (720, 222, 84), (880, 440, 108))
    PLATO = ((300, 250, 128), (960, 205, 138), (262, 480, 84))
    for x, y, r in TAMBOR:
        sombra(im, (x - r, y - r, x + r, y + r), r, 170)
        d = ImageDraw.Draw(im)
        disco(d, x, y, r + 8, fill=(150, 28, 38))
        disco(d, x, y, r + 8, outline=(222, 224, 230), w=5)
        disco(d, x, y, r - 4, fill=(236, 233, 224), outline=(196, 193, 184), w=2)
        for a in range(8):
            disco(d, x + (r + 5) * math.cos(a * math.pi / 4), y + (r + 5) * math.sin(a * math.pi / 4), 6, fill=(204, 206, 214))

    def cuadro(t):
        f = im.copy()
        q = ImageDraw.Draw(f)
        golpe = [max(0, 1 - ((t * 2 + k * .37) % 1) * 3) for k in range(5)]
        for (x, y, r), g in zip(TAMBOR, golpe):
            if g > .05:
                v = round(236 + 19 * g)
                disco(q, x, y, (r - 4) * (.45 + .3 * (1 - g)), outline=(v, v - 6, v - 26), w=3)
        for k, (x, y, r) in enumerate(PLATO):
            dx, dy = 5 * math.sin(t * 7 + k), 4 * math.cos(t * 6 + 2 * k)
            for n in range(r, 8, -4):
                v = .78 + .2 * math.sin(n * .8)
                disco(q, x + dx, y + dy, n, fill=(round(226 * v), round(178 * v), round(78 * v)))
            disco(q, x + dx, y + dy, r // 5, fill=(238, 200, 112), outline=(160, 118, 40), w=2)
            disco(q, x + dx, y + dy, 5, fill=(40, 40, 44))
        for x0, y0, x1, y1 in ((560, 690, 655 + 20 * golpe[0], 470 - 20 * golpe[0]), (780, 690, 740 - 15 * golpe[3], 300 - 30 * golpe[3])):
            q.line([x0 * S, y0 * S, x1 * S, y1 * S], fill=(206, 166, 108), width=11 * S)
            disco(q, x1, y1, 9, fill=(226, 190, 134))
        return f
    return cuadro


def mezclas():
    im = fondo((70, 92, 110), (16, 20, 28), .65, .2)
    sombra(im, (60, 60, 1220, 690), 16)
    d = ImageDraw.Draw(im)
    caja(d, (60, 60, 1220, 690), 16, fill=(44, 48, 56), outline=(84, 90, 102), w=2)
    for c in range(12):
        x = 92 + c * 92
        caja(d, (x, 80, x + 80, 672), 6, fill=(52, 57, 66))
        for k, col in enumerate(((94, 190, 222), (238, 170, 70), (226, 92, 82), (150, 206, 110))):
            disco(d, x + 30, 116 + k * 58, 19, fill=(28, 30, 36), outline=(12, 12, 14), w=2)
            a = 2.4 + ((c * 5 + k * 3) % 9) * .52
            d.line([(x + 30) * S, (116 + k * 58) * S, (x + 30 + 15 * math.cos(a)) * S, (116 + k * 58 + 15 * math.sin(a)) * S],
                   fill=col, width=4 * S)
        caja(d, (x + 10, 338, x + 50, 356), 4, fill=(222, 74, 66) if c in (3, 8) else (86, 92, 104))
        d.rectangle([(x + 28) * S, 380 * S, (x + 33) * S, 648 * S], fill=(14, 15, 18))

    def cuadro(t):
        f = im.copy()
        q = ImageDraw.Draw(f)
        for c in range(12):
            x = 92 + c * 92
            n = 13 * abs(math.sin(t * (2.1 + c * .23) + c)) * (.55 + .45 * math.sin(c * 1.7) ** 2)
            for k in range(14):
                on = k < n and c not in (3, 8)
                col = (236, 72, 60) if k > 11 else (244, 190, 64) if k > 8 else (72, 212, 120)
                q.rectangle([(x + 58) * S, (636 - k * 19) * S, (x + 70) * S, (649 - k * 19) * S], fill=col if on else tuple(v // 5 for v in col))
            y = 560 - 130 * (.5 + .4 * math.sin(c * 2.3 + .12 * t))
            caja(q, (x + 12, y - 20, x + 49, y + 20), 4, fill=(216, 220, 228), outline=(20, 20, 24))
            q.rectangle([(x + 14) * S, (y - 1.5) * S, (x + 47) * S, (y + 1.5) * S], fill=(210, 60, 54))
        return f
    return cuadro


ESCENAS = (("Teclado", teclado), ("Batería", bateria), ("Mesa de mezclas", mezclas))


FPS = 30


def cuadros(hace, n=2 * FPS):
    """Dos segundos de esa escena, en JPEG (se repiten)."""
    c, out = hace(), []
    for k in range(n):
        b = io.BytesIO()
        c(k / FPS).resize((W, H), Image.LANCZOS).save(b, "JPEG", quality=88)
        out.append(b.getvalue())
    return out


def sirve(puerto, jpgs):
    class H_(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=c")
            self.end_headers()
            try:
                while True:
                    k = time.time() * FPS
                    j = jpgs[int(k) % len(jpgs)]
                    self.wfile.write(b"--c\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(j) + j + b"\r\n")
                    time.sleep(max(.001, (int(k) + 1) / FPS - time.time()))
            except OSError:
                pass

        def log_message(self, *a):
            pass
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", puerto), H_).serve_forever, daemon=True).start()


def main():
    if sys.argv[1] == "--foto":
        for k, (_n, hace) in enumerate(ESCENAS):
            hace()(.4).resize((W, H), Image.LANCZOS).save("escena-%d.png" % (k + 1))
        return
    try:
        with open(sys.argv[1], encoding="utf-8") as f:
            cfg = json.load(f)
    except OSError:
        cfg = {"version": 3, "ui": {"v": 2, "mode": "normal", "tray_asked": True}}
    redes, orden = {}, []
    for k, (nombre, hace) in enumerate(ESCENAS):
        sirve(8701 + k, cuadros(hace))
        lab = "\U0001f310 " + nombre
        redes[lab] = {"name": nombre, "alt": None, "label": lab, "spec": "http://127.0.0.1:%d/" % (8701 + k), "net": True}
        orden.append(lab)
    cams = dict((lab, dict(cfg.get("cams", {}).get(lab) or {}, use=True)) for lab in orden)
    for lab, c in (cfg.get("cams") or {}).items():
        cams.setdefault(lab, dict(c, use=False))
    cfg.update(net_cams=redes, order=orden, cams=cams, layouts=[], airplay={"on": False}, fps=30)
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    print("escenas listas", flush=True)
    time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 600)


if __name__ == "__main__":
    main()
