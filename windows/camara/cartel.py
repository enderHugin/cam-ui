# cartel.py
"""Dibuja el cartel de «no está enviando» y lo deja en sin_imagen.h (2 bits por punto).   python3 cartel.py"""
import os

from PIL import Image, ImageDraw, ImageFont

W, H = 720, 200
AQUI = os.path.dirname(os.path.abspath(__file__))
im = Image.new("L", (W, H), 0)
d = ImageDraw.Draw(im)
F = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf"
d.text((W // 2, 62), "cam-ui", font=ImageFont.truetype(F % "-Bold", 76), fill=255, anchor="mm")
d.text((W // 2, 152), "Enciende la cámara virtual en cam-ui", font=ImageFont.truetype(F % "", 32), fill=190, anchor="mm")
px = [round(v / 85) for v in im.tobytes()]
b = [px[k] | px[k + 1] << 2 | px[k + 2] << 4 | px[k + 3] << 6 for k in range(0, len(px), 4)]
with open(os.path.join(AQUI, "sin_imagen.h"), "w", encoding="utf-8") as f:
    f.write("// sin_imagen.h\n// (lo hace cartel.py)\nenum { CARTEL_W = %d, CARTEL_H = %d };\nstatic const unsigned char CARTEL[] = {\n" % (W, H))
    for k in range(0, len(b), 40):
        f.write(",".join(map(str, b[k:k + 40])) + ",\n")
    f.write("};\n")
