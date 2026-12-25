# unit_nv21.py
"""(pack 80) La cámara del móvil en la app: girar la imagen y pasarla a un solo bloque (Nv21.java, el de verdad,
ejecutado con Java), comparado punto por punto con numpy; en los cuatro giros, con huecos entre filas y con el
color junto o separado. Y cuánto hay que girar, según cómo esté montada la cámara y cómo se sujete el móvil."""
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "android/src/io/github/enderhugin/camui/pantalla")
HOME = os.path.join(HERE, "_unit_nv21_home")
if not shutil.which("javac"):
    print("(sin javac: no se prueba) OK")
    sys.exit(0)
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
with open(os.path.join(HOME, "N.java"), "w", encoding="utf-8") as f:
    f.write('''import io.github.enderhugin.camui.pantalla.Nv21;
import java.nio.file.*;
public class N { public static void main(String[] a) throws Exception {
  String d = a[0] + "/"; int[] n = new int[6];
  for (int i = 0; i < 6; i++) n[i] = Integer.parseInt(a[i + 1]);
  byte[] y = Files.readAllBytes(Paths.get(d + "y")), u = Files.readAllBytes(Paths.get(d + "u")), v = Files.readAllBytes(Paths.get(d + "v"));
  byte[] o = new byte[n[3] * n[4] * 3 / 2];
  for (int k = 0; k < 30; k++) Nv21.girar(y, u, v, n[0], n[1], n[2], n[3], n[4], n[5], o);
  long t = System.nanoTime(); for (int k = 0; k < 20; k++) Nv21.girar(y, u, v, n[0], n[1], n[2], n[3], n[4], n[5], o);
  System.out.println((System.nanoTime() - t) / 20000);
  Files.write(Paths.get(d + "o"), o);
  StringBuilder s = new StringBuilder();
  for (boolean fr : new boolean[] { false, true }) for (int x : new int[] { 90, 270, 0 }) for (int q = 0; q < 360; q += 90) s.append(Nv21.giro(x, q, fr)).append(' ');
  System.out.println(s);
} }''')
subprocess.run(["javac", "-encoding", "UTF-8", "-d", HOME, os.path.join(SRC, "Nv21.java"), os.path.join(HOME, "N.java")],
               check=True, stderr=subprocess.DEVNULL)
rng, us, giros = np.random.default_rng(3), {}, ""
for w, h in ((64, 36), (1280, 720)):
    for pad, pu in ((0, 1), (32, 2), (6, 2)):
        for g in (0, 90, 180, 270):
            fy, fuv = w + pad, w // 2 * pu + pad
            y = rng.integers(0, 256, (h, fy), np.uint8)
            u, v = (rng.integers(0, 256, (h // 2, fuv), np.uint8) for _ in range(2))
            cut = lambda p: p.tobytes()[:(h // 2 - 1) * fuv + (w // 2 - 1) * pu + 1]   # (al último dato le falta el relleno)
            for n_, d_ in (("y", y.tobytes()[:(h - 1) * fy + w]), ("u", cut(u)), ("v", cut(v))):
                with open(os.path.join(HOME, n_), "wb") as f:
                    f.write(d_)
            out = subprocess.run(["java", "-cp", HOME, "N", HOME] + [str(x) for x in (fy, fuv, pu, w, h, g)], check=True,
                                 capture_output=True, text=True).stdout.split("\n")
            us[(w, g)], giros = int(out[0]), out[1]
            with open(os.path.join(HOME, "o"), "rb") as f:
                o = np.frombuffer(f.read(), np.uint8)
            k = -(g // 90)                       # (numpy gira a la izquierda)
            Y = np.rot90(y[:, :w], k)
            U, V = (np.rot90(p[:, :w // 2 * pu:pu], k) for p in (u, v))
            H, W = Y.shape
            assert (o[:w * h].reshape(H, W) == Y).all(), (w, h, pad, pu, g)
            vu = o[w * h:].reshape(H // 2, W // 2, 2)
            assert (vu[:, :, 0] == V).all() and (vu[:, :, 1] == U).all(), (w, h, pad, pu, g)
# lo de siempre: detrás a 90 y delante a 270; derecho, y tumbado a un lado (90), del revés y al otro (270)
assert [int(x) for x in giros.split()] == [90, 180, 270, 0, 270, 0, 90, 180, 0, 90, 180, 270,
                                           90, 0, 270, 180, 270, 180, 90, 0, 0, 270, 180, 90], giros
shutil.rmtree(HOME, ignore_errors=True)
print("girar 1280x720 tarda aquí {0}".format(", ".join("{0}°: {1:.1f} ms".format(g, us[(1280, g)] / 1000) for g in (0, 90, 180, 270))))
print("TODO OK unit_nv21")
