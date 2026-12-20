# ui_screen_ddagrab_fallback.py
"""La pantalla de este PC cuando Windows no deja copiarla con ddagrab (pack 66). En la aplicación de
verdad (CamApp con su ventana Tk; hace falta un display: xvfb-run -a python3
tests/ui_screen_ddagrab_fallback.py).

Fallo real (registro de un usuario, pack 65): la «🖥 Pantalla de este PC» no salía nunca. ffmpeg
tiene ddagrab, pero en ese PC dice «[Parsed_ddagrab_0] Selected output not supported ... Error
opening input files: Generic error in an external library» (pasa en portátiles con dos tarjetas
gráficas, escritorio remoto...), y cam-ui reintentaba lo mismo cada dos segundos, para siempre.

Aquí no hay Windows: un «ffmpeg» que dice que tiene ddagrab, que falla con ese mismo mensaje al
usarlo, y que en vez de gdigrab (copiar el escritorio de Windows) usa x11grab (el de Xvfb), con el
mismo trozo de pantalla; lo demás, el ffmpeg de verdad.

1) un monitor: cam-ui prueba ddagrab una vez, ve que no va y usa gdigrab; la pantalla sale entera
   en el mosaico, sin pasar por «sin señal» y sin volver a probar ddagrab;
2) si la prueba pasa pero al usarlo de verdad falla: un solo intento y, enseguida, gdigrab;
3) con dos monitores, gdigrab copia solo el que toca (su trozo del escritorio);
4) a una pantalla no se le piden «modos» como a una cámara (antes: «-list_options ... video=pantalla:0»
   y «Malformed dshow input string» en el registro);
5) donde ddagrab sí va, se sigue usando (es lo que menos carga el PC)."""
import os
import sys
import json
import time
import shutil
import subprocess

import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_screen_ddagrab_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
REAL = camui.FFMPEG if os.path.isabs(camui.FFMPEG) else shutil.which(camui.FFMPEG)
FAKE = os.path.join(HOME, "ffmpeg")
CALLS = os.path.join(HOME, "llamadas.txt")
MODE = os.path.join(HOME, "modo.txt")          # "falla" | "prueba_ok" (la prueba pasa, lo demás no) | "va"
USER_ERR = ("[Parsed_ddagrab_0 @ 00000172ab668380] Selected output not supported\\n"
            "[Parsed_ddagrab_0 @ 00000172ab668380] Failed to configure output pad on Parsed_ddagrab_0\\n"
            "[in#0 @ 00000172ab6589c0] Error opening input: Generic error in an external library\\n"
            "Error opening input file %s.\\n"
            "Error opening input files: Generic error in an external library\\n")
with open(FAKE, "w") as f:
    f.write('''#!{py}
import os, sys
a = sys.argv[1:]
with open({calls!r}, "a") as f:
    f.write(" ".join(a) + "\\n")
if a[:3] == ["-hide_banner", "-h", "filter=ddagrab"]:
    print("Filter ddagrab\\n  Grab Windows Desktop images using Desktop Duplication API")
    sys.exit(0)
mode = open({mode!r}).read().strip()
for k, x in enumerate(a):
    if x.startswith("ddagrab="):
        probe = "-frames:v" in a
        if mode == "falla" or (mode == "prueba_ok" and not probe):
            sys.stderr.write({err!r} % x)
            sys.exit(251)
        disp = os.environ["DISPLAY"]
        a = a[:k - 3] + ["-f", "x11grab", "-framerate", "30", "-i", disp] + a[k + 1:]
        break
if "gdigrab" in a:
    k = a.index("gdigrab") - 1
    i = a.index("-i", k)
    o = dict(zip(a[k + 2:i:2], a[k + 3:i:2]))
    new = ["-f", "x11grab", "-framerate", o["-framerate"], "-draw_mouse", o["-draw_mouse"]]
    if "-video_size" in o:
        new += ["-video_size", o["-video_size"]]
    src = os.environ["DISPLAY"]
    if "-offset_x" in o:
        src += "+%s,%s" % (o["-offset_x"], o["-offset_y"])
    a = a[:k] + new + ["-i", src] + a[i + 2:]
os.execv({real!r}, [{real!r}] + a)
'''.format(py=sys.executable, real=REAL, calls=CALLS, mode=MODE, err=USER_ERR))
os.chmod(FAKE, 0o755)


def set_mode(m):
    with open(MODE, "w") as f:
        f.write(m)


def calls():
    try:
        return open(CALLS).read().splitlines()
    except OSError:
        return []


set_mode("falla")
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.FFMPEG = FAKE
camui.SCREEN_OS = "win32"                         # como en Windows (ddagrab / gdigrab)
camui.SCREEN_CAPTURE = True
camui.list_devices = lambda: ([], [])
camui.input_queue_opts = lambda ff, n=1024: []
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": 0}}, f)

root = tk.Tk()
root.withdraw()
W, H = root.winfo_screenwidth(), root.winfo_screenheight()
MONS = [(0, 0, W, H)]
camui._win_monitors = lambda: list(MONS)
app = camui.CamApp(root)
app._tray_asked = True


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def dda_calls(c):
    return [x for x in c if "ddagrab=" in x]


def gdi_calls(c):
    return [x for x in c if "gdigrab" in x]


def screen_source(lab):
    return app.hub.sources.get(camui.CamHub.source_key({"spec": app.vdev[lab]["spec"]}))


def restart():
    app._stop_preview()
    app.eng.release_devices()
    pump(lambda: not app.busy, 10)
    app._start_preview()


try:
    assert app.eng.ffmpeg == FAKE, app.eng.ffmpeg
    lab = "🖥 Pantalla de este PC"
    assert pump(lambda: lab in app.vdev and not app.busy, 30), sorted(app.vdev)
    assert app.vdev[lab]["spec"] == "pantalla:0", app.vdev[lab]

    # 1) un monitor, ddagrab no va
    open(CALLS, "w").close()
    app._use_cam(lab)
    assert pump(lambda: app.previewing and not app.busy and lab in app._run_labels, 60), \
        app.status.cget("text")
    src = screen_source(lab)
    assert pump(lambda: src is not None and src.size == (W, H) and src.frames > 10, 30), \
        (src and src.size, src and src.err, calls()[-3:])
    c = calls()
    assert len(dda_calls(c)) == 1 and "-frames:v" in dda_calls(c)[0], dda_calls(c)
    assert gdi_calls(c) and "-offset_x" not in gdi_calls(c)[0], gdi_calls(c)
    assert not src._down_told and src.state == "live", (src.state, src.err)
    pump(lambda: False, 3.0)
    assert len(dda_calls(calls())) == 1 and src.state == "live"
    print("1) un monitor: ddagrab se prueba una vez («Selected output not supported»), se pasa a "
          "gdigrab y la pantalla sale entera ({0}x{1}, {2} fotogramas), sin «sin señal» ni más "
          "intentos con ddagrab OK".format(W, H, src.frames))

    # 4) sin «modos» para una pantalla
    assert not [x for x in c if "-list_options" in x and "pantalla" in x], \
        [x for x in c if "-list_options" in x]
    assert camui.list_camera_modes("pantalla:0") == []
    print("4) a la pantalla no se le piden modos de cámara (nada de «video=pantalla:0») OK")

    # 2) la prueba pasa, al usarlo falla
    camui._DDA_OK.clear()
    set_mode("prueba_ok")
    open(CALLS, "w").close()
    restart()
    assert pump(lambda: app.previewing and not app.busy, 60), app.status.cget("text")
    src = screen_source(lab)
    assert pump(lambda: src is not None and src.size == (W, H) and src.frames > 10, 30), \
        (src and src.size, src and src.err)
    c = calls()
    real = [x for x in dda_calls(c) if "-frames:v" not in x]
    assert len(real) == 1 and gdi_calls(c), (dda_calls(c), gdi_calls(c))
    assert c.index(real[0]) < c.index(gdi_calls(c)[0])
    assert not src._down_told
    print("2) si la prueba pasa pero al usarlo falla: un solo intento con ddagrab y enseguida "
          "gdigrab; la pantalla sale OK")

    # 3) dos monitores: gdigrab, solo el que toca
    app._stop_preview()
    app.eng.release_devices()
    camui._DDA_OK.clear()
    set_mode("falla")
    half = (W // 2) - (W // 2) % 2
    MONS[:] = [(0, 0, half, H), (half, 0, W - half, H)]
    args = camui._screen_input("pantalla:1")
    assert args == ["-f", "gdigrab", "-framerate", "30", "-draw_mouse", "1", "-offset_x", str(half),
                    "-offset_y", "0", "-video_size", "{0}x{1}".format(W - half, H), "-i", "desktop"], args
    r = subprocess.run([FAKE, "-hide_banner", "-loglevel", "error"] + args +
                       ["-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "yuv4mpegpipe", "pipe:1"],
                       capture_output=True, timeout=30)
    head = r.stdout.split(b"\n", 1)[0].decode()
    assert " W{0} H{1} ".format(W - half, H) in head + " ", (head, r.stderr[-300:])
    names = [d["label"] for d in camui.list_screens(FAKE)]
    assert names == ["🖥 Pantalla 1", "🖥 Pantalla 2"], names
    print("3) con dos monitores, gdigrab copia solo el que toca: «Pantalla 2» -> su trozo "
          "({0}x{1} desde x={2}) OK".format(W - half, H, half))

    # 5) donde ddagrab va, se sigue usando
    camui._DDA_OK.clear()
    set_mode("va")
    MONS[:] = [(0, 0, W, H)]
    args = camui._screen_input("pantalla:0")
    assert args[:3] == ["-f", "lavfi", "-i"] and args[3].startswith("ddagrab=output_idx=0:"), args
    assert camui._DDA_OK == {(FAKE, "0"): True}
    print("5) donde ddagrab sí va, se sigue usando OK")
finally:
    try:
        app.eng.release_devices()
    except Exception:
        pass
    try:
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_screen_ddagrab_fallback")
