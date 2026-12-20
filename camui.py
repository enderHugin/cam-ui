# -*- coding: utf-8 -*-
"""
CamWin32 GUI v2 - cámaras / multivista para Windows.
Backend FFmpeg (DirectShow) + GUI Tkinter.

Novedades respecto a la v1
--------------------------
SINCRONÍA
  * Todas las entradas (cámaras y audio) se sellan con el MISMO reloj de pared y se
    reubican en una línea de tiempo común (T0 = instante de lanzamiento), así el vídeo
    de cada cámara y el audio quedan alineados aunque cada dispositivo tarde distinto
    en arrancar. Modo alternativo: "marcas del dispositivo".
  * Audio con aresample async (corrige la deriva entre relojes de dispositivos).
  * Ajustes finos: retardo por cámara (ms), ajuste general audio<->vídeo (ms) y
    retardo por canal de audio.
  * Los primeros segundos de "arranque" (dispositivos abriéndose) se recortan del MP4.
RECORTE / FORMATO
  * Por cámara: voltear H/V, girar 90/180/270, recorte por lados (%), ajuste a la
    celda (barras / rellenar recortando / estirar), modo de captura (resolución, fps,
    MJPEG...) detectado desde el propio dispositivo.
  * Formato de celda: 16:9, 4:3, 3:2, 1:1, 9:16 (vertical), 21:9 + ancho elegible.
AUDIO L/R
  * Cada canal de salida (Izquierdo / Derecho) se alimenta de CUALQUIER dispositivo y
    de cualquier canal de origen (izq / der / mezcla), con ganancia y retardo propios.
    Ejemplo: micro A -> canal izquierdo, micro B -> canal derecho.
  * Vúmetro L/R en vivo.
INTERFAZ
  * La vista previa NO se corta al grabar (un único proceso ffmpeg con doble salida).
  * Cambios en vivo: al tocar un ajuste la vista previa se reinicia sola.
  * Mapa del mosaico: clic para elegir cámara, arrastrar para reordenar.
  * Temporizador/tamaño de la grabación, foto de la vista previa, atajos F5/F8/F9.
  * Detecta cámaras duplicadas (mismo nombre) usando el nombre alternativo de DirectShow.
CÁMARA VIRTUAL (opcional)
  * El mosaico se ofrece como cámara a Teams / Zoom / Meet: ffmpeg lo envía en RGB por un
    socket local y pyvirtualcam lo pasa a la cámara virtual de OBS Studio (hay que tener OBS
    instalado y «pip install pyvirtualcam»; la aplicación ofrece instalarlo). Solo vídeo.

Uso:  python camui.py  |  pythonw camui.py  |  python camui.py list  |  python camui.py multi -h
"""
import os
import io
import re
import sys
import json
import ssl
import base64
import math
import time
import secrets
import hmac
import argparse
import queue
import socket
import hashlib
import html
import http.server
import http.client
import urllib.parse
import shutil
import tempfile
import webbrowser
import threading
import subprocess
import datetime
import logging
import faulthandler
import traceback
from collections import deque

import numpy as np

try:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from PIL import Image, ImageTk
except ImportError:          # sin Tk: solo funciona la consola (y los tests)
    tk = ttk = filedialog = messagebox = ImageTk = None
    from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
DEF_DIR = os.path.join(HERE, "Capturas")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# ---- actualizaciones: mismo sistema que widget-arena (huella sha256, copia de seguridad,
# vuelta atrás, reinicio solo), adaptado a un único archivo -----------------------------
APP_VERSION = "2026.12.20"            # ha de coincidir con el archivo VERSION del repositorio
APP_PACK = 66                         # crece en cada actualización publicada: así se sabe qué es más nuevo
UPDATE_BASE = "https://enderhugin.github.io/cam-ui/dl/"
UPDATE_STATE = os.path.join(HERE, "actualizacion.json")
UPDATE_BACKUPS = os.path.join(HERE, "backups_programa")
APP_FILE = os.path.abspath(__file__)
# «vigilar sola, sin avisos» (casilla oculta del actualizador común): cada cuánto mira
SILENT_WATCH_INTERVAL_MS = 60000


def _resolve_tool(name, env_var, default):
    """Busca una herramienta: variable de entorno > bin\\ junto al script > carpeta
    del script > ruta por defecto > PATH. Así el kit se puede mover/copiar."""
    if os.name != "nt":
        name = name.replace(".exe", "")
    for cand in (os.environ.get(env_var), os.path.join(HERE, "bin", name),
                 os.path.join(HERE, name), default):
        if cand and os.path.isfile(cand):
            return cand
    return name  # confía en el PATH del sistema


LOGFILE = os.path.join(HERE, "camui.log")
# Cada registro guarda solo un tramo: al arrancar (lo que incluye cada actualización, que
# reinicia el programa) y al cambiar de día, camui.log se mueve a la carpeta «registros» con
# el nombre del rango de horas que cubre y el pack que lo escribió -- p. ej.
# «camui 2026-11-17 14.53 a 15.32 (pack 43).log» -- y se empieza uno nuevo. Antes, un único
# archivo que se vaciaba sin más al pasar de 1,5 MB.
LOG_ARCHIVE_DIR = "registros"
LOG_MAX_BYTES = 20 * 1024 * 1024       # por si un día da para tanto: también se parte (no se borra)
log = logging.getLogger("camui")
log.addHandler(logging.NullHandler())
log.propagate = False
_hang_fh = None
_log_ready = False
_log_handler = None
_log_day = None
_LOG_TS_RE = re.compile(rb"^(\d{4}-\d\d-\d\d) (\d\d):(\d\d):\d\d")
_LOG_PACK_RE = re.compile(rb"=== CamWin32[^\n]*?pack (\d+)")


def _log_archive_name(path):
    """«camui <primera hora> a <última> (pack N)» según las marcas de tiempo del propio
    registro (si no tiene ninguna, la fecha del archivo)."""
    with open(path, "rb") as f:
        head = f.read(65536)
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 65536))
        tail = f.read()
    first = last = None
    for line in head.splitlines():
        m = _LOG_TS_RE.match(line)
        if m:
            first = m
            break
    for line in reversed(tail.splitlines()):
        m = _LOG_TS_RE.match(line)
        if m:
            last = m
            break
    if first is None or last is None:
        t = time.localtime(os.path.getmtime(path))
        d0 = d1 = time.strftime("%Y-%m-%d", t)
        h0 = h1 = time.strftime("%H.%M", t)
    else:
        d0, h0 = first.group(1).decode(), "{0}.{1}".format(first.group(2).decode(), first.group(3).decode())
        d1, h1 = last.group(1).decode(), "{0}.{1}".format(last.group(2).decode(), last.group(3).decode())
    rng = "{0} {1} a {2}".format(d0, h0, h1 if d1 == d0 else "{0} {1}".format(d1, h1))
    pk = _LOG_PACK_RE.search(head)
    return "camui {0}{1}".format(rng, " (pack {0})".format(pk.group(1).decode()) if pk else "")


def _archive_log():
    """Mueve camui.log (si tiene algo) a «registros» con el nombre de su rango. Si no se puede
    mover porque otro proceso aún lo tiene abierto -- el cam-ui anterior terminando de cerrarse
    tras actualizarse --, se copia y se vacía. Devuelve la ruta del guardado, o None."""
    try:
        if not os.path.isfile(LOGFILE) or os.path.getsize(LOGFILE) == 0:
            return None
        d = os.path.join(os.path.dirname(LOGFILE), LOG_ARCHIVE_DIR)
        os.makedirs(d, exist_ok=True)
        base = _log_archive_name(LOGFILE)
        dst, n = os.path.join(d, base + ".log"), 2
        while os.path.exists(dst):
            dst, n = os.path.join(d, "{0} ({1}).log".format(base, n)), n + 1
        try:
            os.replace(LOGFILE, dst)
        except OSError:
            shutil.copyfile(LOGFILE, dst)
            with open(LOGFILE, "r+b") as f:
                f.truncate(0)
        return dst
    except Exception:
        return None


def log_rotate_if_needed(now=None):
    """(hilo de Tk, cada poco) Día nuevo -- o un registro ya enorme --: registro nuevo, sin
    cerrar el programa. True si se ha cambiado."""
    global _log_day, _hang_fh
    h = _log_handler
    if not _log_ready or h is None:
        return False
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    try:
        big = os.path.getsize(LOGFILE) > LOG_MAX_BYTES
    except OSError:
        big = False
    if day == _log_day and not big:
        return False
    reason = "día nuevo" if day != _log_day else "ya ocupaba más de {0} MB".format(LOG_MAX_BYTES >> 20)
    prev = None
    h.acquire()
    try:
        # faulthandler (pilas si la interfaz se cuelga) escribe por su cuenta en el mismo
        # archivo: fuera mientras se cambia (el vigilante de CamApp lo vuelve a armar solo)
        try:
            faulthandler.cancel_dump_traceback_later()
            faulthandler.disable()
        except Exception:
            pass
        old, _hang_fh = _hang_fh, None
        try:
            if old is not None:
                old.close()
            if h.stream is not None:
                h.stream.close()
                h.stream = None
        except Exception:
            pass
        prev = _archive_log()
        try:
            h.stream = h._open()
            _hang_fh = open(LOGFILE, "a", encoding="utf-8")
            faulthandler.enable(file=_hang_fh, all_threads=True)
        except Exception:
            pass
        _log_day = day
    finally:
        h.release()
    log.info("=== CamWin32 v2 · pack %s | registro nuevo (%s); el anterior: %s", APP_PACK, reason,
             prev or "-")
    return True


def setup_logging():
    """Registro en camui.log (junto al script) + volcado de pilas de TODOS los hilos si la
    interfaz se queda colgada (vigilante en CamApp._tick) o el proceso falla."""
    global _hang_fh, _log_ready, _log_handler, _log_day
    if _log_ready:
        return
    prev = None
    try:
        prev = _archive_log()                 # arranque (y, con él, cada actualización): nuevo
        h = logging.FileHandler(LOGFILE, mode="a", encoding="utf-8")
        h.setFormatter(logging.Formatter(
            "%(asctime)s.%(msecs)03d [%(threadName)s] %(levelname)s %(message)s",
            "%Y-%m-%d %H:%M:%S"))
        log.addHandler(h)
        log.setLevel(logging.DEBUG)
        _log_handler, _log_day = h, time.strftime("%Y-%m-%d")
        _hang_fh = open(LOGFILE, "a", encoding="utf-8")
        faulthandler.enable(file=_hang_fh, all_threads=True)
    except Exception:
        return
    _log_ready = True

    def hook(et, ev, tb):
        log.error("EXCEPCION no controlada:\n%s", "".join(traceback.format_exception(et, ev, tb)))
    sys.excepthook = hook
    threading.excepthook = lambda a: log.error(
        "EXCEPCION en hilo %s:\n%s", a.thread.name if a.thread else "?",
        "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
    log.info("=== CamWin32 v2 · pack %s | Python %s | %s | ffmpeg=%s | tk=%s | exe=%s", APP_PACK,
             sys.version.split()[0], sys.platform, FFMPEG, getattr(tk, "TkVersion", None),
             sys.executable)
    if prev:
        log.info("registro anterior guardado en %s", prev)


FFMPEG = _resolve_tool("ffmpeg.exe", "CAMWIN32_FFMPEG", r"C:\io\Tools\ffmpeg.exe")
FFPLAY = _resolve_tool("ffplay.exe", "CAMWIN32_FFPLAY", r"C:\io\Tools\ffplay.exe")
# fuente para el aviso «Sin señal» (ver _offline_lavfi): de serie en Windows desde siempre,
# no depende de que haya fontconfig en el ffmpeg instalado. En pruebas (Linux) se sustituye
# por una fuente real del sistema.
PLACEHOLDER_FONT = os.path.join(os.environ.get("WINDIR", r"C:\Windows"),
                                "Fonts", "arial.ttf").replace("\\", "/")

ASPECTS = [("16:9", 16, 9), ("4:3", 4, 3), ("3:2", 3, 2), ("5:4", 5, 4), ("1:1", 1, 1),
           ("4:5 (vertical)", 4, 5), ("9:16 (vertical)", 9, 16), ("21:9", 21, 9), ("2:1", 2, 1)]
ADAPT = "Adaptado al contenido"
CANVASES = [ADAPT] + [a[0] for a in ASPECTS]
TILES = [("Como la cámara (sin recorte)", "auto"), ("4:3", "4:3"), ("3:4 (vertical)", "3:4"),
         ("16:9", "16:9"), ("9:16 (vertical)", "9:16"), ("3:2", "3:2"),
         ("2:3 (vertical)", "2:3"), ("5:4", "5:4"), ("4:5 (vertical)", "4:5"), ("1:1", "1:1"),
         ("21:9", "21:9"), ("2:1", "2:1"), ("2.39:1 (cine)", "2.39:1")]
COLOR_KEYS = ("bri", "con", "sat", "gam", "temp")
COLOR_LABELS = (("bri", "Brillo"), ("con", "Contraste"), ("sat", "Saturación"),
                ("gam", "Gamma"), ("temp", "Temperatura"))
AUTO = "Auto"
CHANS = [("Canal izquierdo", "left"), ("Canal derecho", "right"), ("Mezcla L+R", "mix")]
QUALITIES = [("Alta (archivo grande)", 18), ("Media", 23), ("Baja (archivo pequeño)", 28)]
PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "medium"]
SYNCS = [("Reloj común (recomendado)", "clock"), ("Marcas del dispositivo", "device")]
ROTS = ["0°", "90°", "180°", "270°"]
NO_AUDIO = "(Silencio)"


# =====================================================================
#  Dispositivos
# =====================================================================
def _run_ffmpeg(args, ffmpeg=None):
    cmd = [ffmpeg or FFMPEG, "-hide_banner"] + args
    t = time.time()
    log.info("run_ffmpeg: %s", subprocess.list2cmdline(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=CREATE_NO_WINDOW, timeout=20,
                           stdin=subprocess.DEVNULL)
        txt = (r.stderr or "") + (r.stdout or "")
        log.info("run_ffmpeg: rc=%s en %.2fs, %d lineas", r.returncode, time.time() - t,
                 len(txt.splitlines()))
        log.debug("salida de ffmpeg:\n%s", txt[:6000])
        return txt
    except Exception as e:
        log.error("run_ffmpeg fallo tras %.2fs: %r", time.time() - t, e)
        return ""


_DEV_RE = re.compile(r'"(.+?)"\s+\(([^)]*)\)\s*$')
_ALT_RE = re.compile(r'Alternative name\s+"(.+?)"')


def parse_dshow_devices(txt):
    """Devuelve (videos, audios): listas de dicts {name, alt}."""
    entries, last = [], None
    for line in txt.splitlines():
        m = _DEV_RE.search(line)
        if m:
            kinds = [k.strip() for k in m.group(2).split(",")]
            last = {"name": m.group(1), "alt": None, "kinds": kinds}
            entries.append(last)
            continue
        m = _ALT_RE.search(line)
        if m and last is not None and last["alt"] is None:
            last["alt"] = m.group(1)
    video = [{"name": e["name"], "alt": e["alt"]} for e in entries if "video" in e["kinds"]]
    audio = [{"name": e["name"], "alt": e["alt"]} for e in entries if "audio" in e["kinds"]]
    return video, audio


def label_devices(devs, known=None):
    """Añade label (único para la UI) y spec (cadena que se pasa a ffmpeg).
    Si hay dos dispositivos con el mismo nombre se usa el nombre alternativo, y se numeran
    («Cámara #1», «#2»...). known: {nombre alternativo: etiqueta} de las veces anteriores (pack
    51) -- con dos cámaras iguales, cada una conserva su número (y con él su sitio en el mosaico
    y sus ajustes) aunque Windows las liste en otro orden; el nombre alternativo va con el puerto
    USB donde está enchufada. Sin known (o las que no conoce), en el orden de la lista."""
    known = known or {}
    total = {}
    for d in devs:
        total[d["name"]] = total.get(d["name"], 0) + 1
    taken = set()
    for d in devs:
        d["dup"] = total[d["name"]] > 1
        d["label"] = None
        lab = known.get(d.get("alt")) if d["dup"] and d.get("alt") else None
        if lab and lab not in taken and re.match(re.escape(d["name"]) + r" #\d+$", lab):
            d["label"] = lab
            taken.add(lab)
    seen = {}
    for d in devs:
        n = d["name"]
        if not d["dup"]:
            d["label"] = n
        elif d["label"] is None:
            k = seen.get(n, 0) + 1
            while "{0} #{1}".format(n, k) in taken:
                k += 1
            seen[n] = k
            d["label"] = "{0} #{1}".format(n, k)
            taken.add(d["label"])
        d["spec"] = d["alt"] if (d["dup"] and d.get("alt")) else n
    return devs


def list_devices():
    txt = _run_ffmpeg(["-list_devices", "true", "-f", "dshow", "-i", "dummy"])
    video, audio = parse_dshow_devices(txt)
    log.info("dispositivos: %d video, %d audio", len(video), len(audio))
    return label_devices(video), label_devices(audio)


def list_video_pygrabber():
    """Plan B (COM): llamar SOLO desde el hilo principal."""
    try:
        from pygrabber.dshow_graph import FilterGraph
        return [{"name": n, "alt": None} for n in FilterGraph().get_input_devices()]
    except Exception as e:
        log.error("pygrabber fallo: %r", e)
        return []


_MODE_RE = re.compile(r'(?:pixel_format|vcodec)=(\S+)\s+min s=(\d+)x(\d+) fps=([\d.]+) '
                      r'max s=(\d+)x(\d+) fps=([\d.]+)')
_MODE_PARSE = re.compile(r'^\s*(\d+x\d+)\s*@\s*([\d.]+)\s*fps\s*\[(\w+)\]')
STD_SIZES = [(160, 120), (176, 144), (320, 240), (352, 288), (640, 360), (640, 480), (800, 600),
             (960, 540), (1024, 768), (1280, 720), (1280, 960), (1280, 1024), (1600, 1200),
             (1920, 1080), (2560, 1440), (3840, 2160)]
STD_FPS = (60, 30, 25, 20, 15, 10, 5)


def _fps_steps(lo, hi):
    """fps que ofrecer dentro de [lo, hi]: el máximo y los habituales por debajo (una cámara con
    poca luz alarga la exposición a 30 fps; a 15 o 10 suele dar una imagen fluida)."""
    out = [hi]
    for f in STD_FPS:
        if lo - 0.6 <= f < hi - 0.6 and all(abs(f - o) > 0.6 for o in out):
            out.append(f)
    return out


def parse_camera_modes(txt):
    """Modos «WxH @ F fps [formato]» a partir de `-list_options`. Cada línea de DirectShow es
    un RANGO (tamaño mín–máx y fps mín–máx): se ofrecen todos los fps habituales de ese rango y,
    si el tamaño también es un rango, los tamaños estándar que caben en él."""
    modes = []
    for line in txt.splitlines():
        m = _MODE_RE.search(line)
        if not m:
            continue
        codec = m.group(1)
        minw, minh, maxw, maxh = int(m.group(2)), int(m.group(3)), int(m.group(5)), int(m.group(6))
        f1, f2 = float(m.group(4)), float(m.group(7))
        lo, hi = min(f1, f2), max(f1, f2)
        if hi <= 0 or maxw <= 0 or maxh <= 0:
            continue
        sizes = [(maxw, maxh)]
        steps = _fps_steps(lo, hi)
        if (minw, minh) != (maxw, maxh):
            sizes += [(w, h) for (w, h) in STD_SIZES
                      if minw <= w <= maxw and minh <= h <= maxh and (w, h) != (maxw, maxh)]
            steps = steps[:3]
        for w, h in sizes:
            for f in steps:
                sm = "{0}x{1} @ {2:g} fps [{3}]".format(w, h, f, codec)
                if sm not in modes:
                    modes.append(sm)

    def key(sm):
        mm = _MODE_PARSE.match(sm)
        w, h = (int(x) for x in mm.group(1).split("x"))
        return (-(w * h), -float(mm.group(2)))
    return sorted(modes, key=key)


def mode_key(mode):
    """'640x480 @ 30 fps [yuyv422]' -> '640x480|yuyv422' (tamaño + formato, sin fps)."""
    mm = _MODE_PARSE.match(mode or "")
    return "{0}|{1}".format(mm.group(1), mm.group(3)) if mm else ""


def list_camera_modes(spec):
    if _is_net_spec(spec) or _is_screen_spec(spec):
        return []                          # una URL o una pantalla no anuncian modos DirectShow
    return parse_camera_modes(_run_ffmpeg(["-list_options", "true", "-f", "dshow",
                                           "-i", "video=" + spec]))


def pick_auto_mode(modes, fps=30, max_pixels=1280 * 720, ok=None):
    """Mejor modo cuando la cámara está en «Auto». Sin opciones, DirectShow abre el que el driver
    tiene por defecto (una de tus cámaras abre en 320×240 a 4 fps). Se prefiere: llegar a los fps
    pedidos, la mayor resolución hasta 720p y, a igual tamaño, MJPEG (gasta mucho menos USB).
    ok = {modo: fps medidos} de «Probar modos»: con ellos solo se consideran modos que funcionan
    y se cuenta lo que la cámara entrega de verdad."""
    cand = []
    for m in modes or []:
        mm = _MODE_PARSE.match(m)
        if not mm:
            continue
        w, h = (int(x) for x in mm.group(1).split("x"))
        cand.append((w * h, float(mm.group(2)), mm.group(3), m))
    if not cand:
        return None
    if ok:
        works = {mode_key(m) for m, f in ok.items() if f > 0}
        c2 = []
        for px, f, codec, m in cand:
            if m in ok:
                c2.append((px, float(ok[m]), codec, m))
            elif mode_key(m) in works:
                # fps sin probar de un tamaño que sí funciona: si el modo probado inmediatamente por
                # encima ya iba justo de luz (entregaba menos de lo que pedía), este tampoco llega
                eff = f
                higher = [(c[1], ok[c[3]]) for c in cand
                          if mode_key(c[3]) == mode_key(m) and c[3] in ok and c[1] > f]
                if higher:
                    hf, hx = min(higher)
                    if hx < 0.9 * hf:
                        eff = min(f, hx)
                c2.append((px, eff, codec, m))
        if c2:
            target = 0.8 * min(float(fps), 30.0)
            fast = ([c for c in c2 if c[1] >= target] or [c for c in c2 if c[1] >= 12]
                    or [max(c2, key=lambda c: (c[1], c[0]))])
            small = [c for c in fast if c[0] <= max_pixels] or [min(fast, key=lambda c: c[0])]
            return max(small, key=lambda c: (c[0], c[2] in ("mjpeg", "h264"), c[1]))[3]
    want = min(float(fps), 30.0) - 1.0
    fast = [c for c in cand if c[1] >= want] or [max(cand, key=lambda c: (c[1], c[0]))]
    small = [c for c in fast if c[0] <= max_pixels] or [min(fast, key=lambda c: c[0])]
    best = max(small, key=lambda c: (c[0], c[2] in ("mjpeg", "h264"), c[1]))
    return best[3]


def probe_modes(ffmpeg, spec, modes, secs=3.0, input_fn=None, progress=None, runner=None,
                max_pixels=1280 * 720):
    """Abre de verdad los modos de una cámara y mide los fps que entrega. Devuelve
    [{'mode', 'fps', 'err'}]. Etapa 1: el modo de más fps de cada tamaño/formato. Etapa 2: si el
    mejor tamaño (hasta 720p) no llega a sus fps, prueba sus fps más bajos."""
    parsed = []
    for m in modes or []:
        mm = _MODE_PARSE.match(m)
        if mm:
            w, h = (int(x) for x in mm.group(1).split("x"))
            parsed.append((w * h, float(mm.group(2)), mm.group(3), m))
    base = {}
    for t in parsed:
        k = mode_key(t[3])
        if k not in base or t[1] > base[k][1]:
            base[k] = t
    order = sorted(base.values(), key=lambda t: (-t[0], -t[1]))[:8]
    results = []
    total = len(order)

    def run_one(m):
        cmd = _probe_cmd(ffmpeg, "video", spec, m, secs, input_fn)
        log.info("probar modo %s: %s", m, subprocess.list2cmdline(cmd))
        if runner:
            err = runner(cmd)
        else:
            try:
                r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
                                   timeout=secs + 25)
                err = r.stderr.decode("utf-8", "ignore")
            except Exception as e:
                err = "tiempo agotado ({0!r})".format(e)
        pr = _parse_probe("video", err, secs)
        ok = pr.get("frames", 0) > 0
        res = {"mode": m, "fps": pr["fps"] if ok else 0.0, "err": "" if ok else pr["err"]}
        results.append(res)
        if progress:
            progress(len(results), total, m)
        return res
    for t in order:
        run_one(t[3])
    good = [r for r in results if r["fps"] > 0 and mode_size(r["mode"])
            and mode_size(r["mode"])[0] * mode_size(r["mode"])[1] <= max_pixels]
    if good:
        best = max(good, key=lambda r: (mode_size(r["mode"])[0] * mode_size(r["mode"])[1], r["fps"]))
        nominal = float(_MODE_PARSE.match(best["mode"]).group(2))
        if best["fps"] < 0.85 * nominal:
            k = mode_key(best["mode"])
            lower = sorted((t for t in parsed if mode_key(t[3]) == k and t[3] != best["mode"]),
                           key=lambda t: -t[1])[:3]
            for t in lower:
                r = run_one(t[3])
                if r["fps"] >= 0.85 * t[1]:
                    break
    return results


def detect_bars(ffmpeg, spec, mode, secs=3, input_fn=None):
    """Mide las barras negras que la propia cámara mete en la imagen (cropdetect, el área más
    grande vista durante unos segundos). Devuelve (x, y, ancho, alto, ancho_img, alto_img) o None."""
    input_fn = input_fn or _dshow_input
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "info", "-y"] + input_fn("video", spec, mode)
    cmd += ["-t", str(secs), "-an", "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"]
    log.info("barras: %s", subprocess.list2cmdline(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, timeout=secs + 40)
    txt = (r.stderr or "").replace("\r", "\n")
    crops = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", txt)
    m = re.search(r"Stream #0:0.*?Video:.*?, (\d{2,5})x(\d{2,5})", txt)
    if not crops or not m:
        log.info("barras: sin resultado:\n%s", txt[-400:])
        return None
    w, h, x, y = (int(v) for v in crops[-1])
    return x, y, w, h, int(m.group(1)), int(m.group(2))


def bars_to_frame(rect, h=False, v=False, rot=0):
    """Rectángulo de contenido (en la imagen original) -> (ratio 'ancho:alto', zoom %, cx %, cy %)
    para el modelo de encuadre, que actúa DESPUÉS de voltear y girar. None si no hay barras."""
    x, y, w, hh, iw, ih = rect
    if h:
        x = iw - x - w
    if v:
        y = ih - y - hh
    if rot == 90:
        x, y, w, hh, iw, ih = ih - (y + hh), x, hh, w, ih, iw
    elif rot == 180:
        x, y = iw - x - w, ih - y - hh
    elif rot == 270:
        x, y, w, hh, iw, ih = y, iw - (x + w), hh, w, ih, iw
    if w >= iw * 0.98 and hh >= ih * 0.98:
        return None
    S, T = iw / float(ih), w / float(hh)
    fw0 = min(1.0, T / S)
    zoom = max(100.0, min(600.0, 100.0 * fw0 / (w / float(iw))))
    return ("{0}:{1}".format(w, hh), zoom, 100.0 * (x + w / 2.0) / iw, 100.0 * (y + hh / 2.0) / ih)


def capture_args(mode):
    m = _MODE_PARSE.match(mode or "")
    if not m:
        return []
    size, fps, codec = m.groups()
    a = ["-video_size", size, "-framerate", fps]
    a += ["-vcodec", codec] if codec in ("mjpeg", "h264") else ["-pixel_format", codec]
    return a


# =====================================================================
#  Geometría
# =====================================================================
def _even(n):
    n = int(round(n))
    return max(2, n - (n % 2))


def grid_for(n, cols=0, rows=0):
    n = max(1, n)
    if cols <= 0 or rows <= 0:
        c = int(math.ceil(math.sqrt(n)))
        return c, int(math.ceil(n / float(c)))
    return cols, max(rows, int(math.ceil(n / float(cols))))


def cell_size(aw, ah, width):
    w = _even(width)
    return w, _even(w * ah / float(aw))


def prev_size(W, H, max_w=880.0, max_h=560.0):
    s = min(1.0, max_w / W, max_h / H)
    return _even(W * s), _even(H * s)


def fit_size(w, h, vw, vh, grow=False):
    """Tamaño en pantalla de un fotograma w×h dentro de una vista vw×vh. Nunca se amplía
    (ampliar en Python y pasarle megas a Tk en cada fotograma es lo que más cuesta) -- salvo
    con grow (pantalla completa grabando: la vista previa no se puede pedir más grande sin cortar
    la grabación, y mejor ampliada que en un sello en mitad de la pantalla)."""
    s = min(max(1, vw) / float(w), max(1, vh) / float(h))
    if not grow:
        s = min(1.0, s)
    return max(2, int(w * s)), max(2, int(h * s))


def _near_even(v):
    return int(round(v / 2.0)) * 2


def parse_ratio(s):
    """'4:3' -> 1.333; 'auto' / texto no válido -> None."""
    m = re.match(r"^\s*(\d+(?:[.,]\d+)?)\s*[:x/]\s*(\d+(?:[.,]\d+)?)", s or "")
    if not m:
        return None
    a, b = float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", "."))
    return a / b if a > 0 and b > 0 else None


def mode_size(mode):
    """'1280x720 @ 30 fps [mjpeg]' -> (1280, 720); sin modo -> None."""
    m = _MODE_PARSE.match(mode or "")
    if not m:
        return None
    w, h = (int(x) for x in m.group(1).split("x"))
    return (w, h)


def compositions(n, max_rows=4):
    """Todas las formas de repartir n cámaras en filas: (2, 1) = 2 arriba y 1 abajo."""
    out = []

    def rec(left, cur):
        if left == 0:
            out.append(tuple(cur))
            return
        if len(cur) >= max_rows:
            return
        for k in range(1, left + 1):
            rec(left - k, cur + [k])
    rec(max(1, n), [])
    out.sort(key=lambda c: (len(c), tuple(-x for x in c)))
    return out


def structure_label(rows):
    return " + ".join(str(r) for r in rows)


def parse_structure(s, n):
    """'2 + 1' -> (2, 1) si suma n; 'Auto' o inválido -> None."""
    try:
        rows = tuple(int(x) for x in re.split(r"[+,\s]+", (s or "").strip()) if x)
    except ValueError:
        return None
    return rows if rows and all(r > 0 for r in rows) and sum(rows) == n else None


# Memoria de colocación (pack 51). Cada combinación de cámaras recuerda cómo se dejó la última vez
# (orden, disposición, por filas o por columnas): cuando vuelve a juntarse -- al arrancar, al
# enchufar una cámara, al volver un móvil, al marcarla en la lista --, el mosaico queda igual que
# entonces, aunque haya pasado un año. Si esa combinación no se ha visto nunca, las demás no se
# mueven y la que llega se pone junto a la que tenía al lado la última vez. Los ajustes de cada
# cámara (resolución, encuadre y zoom, giro, color, ★...) también se guardan aunque no esté
# conectada (antes se perdían al guardar sin ella).
LAYOUT_MEMORY_MAX = 60       # combinaciones recordadas (las más recientes)
CAM_MEMORY_MAX = 200         # cámaras recordadas (las vistas más recientemente; las conectadas, siempre)


def read_layouts(v):
    """Las colocaciones guardadas en config.json («layouts»), validadas, la más reciente primero."""
    out = []
    for e in v if isinstance(v, list) else []:
        if not isinstance(e, dict):
            continue
        o = e.get("order")
        if (not isinstance(o, list) or not o or not all(isinstance(x, str) for x in o)
                or len(set(o)) != len(o)):
            continue
        try:
            t = float(e.get("t") or 0)
        except (TypeError, ValueError):
            t = 0.0
        out.append({"order": list(o), "structure": str(e.get("structure") or AUTO),
                    "transpose": bool(e.get("transpose")), "t": t})
    out.sort(key=lambda e: -e["t"])
    return out[:LAYOUT_MEMORY_MAX]


def layout_find(layouts, cams):
    """La colocación recordada para exactamente ese conjunto de cámaras, o None."""
    s = frozenset(cams)
    for e in layouts:
        if frozenset(e["order"]) == s:
            return e
    return None


def layout_remember(layouts, order, structure, transpose, now):
    """layouts con la colocación de este conjunto de cámaras puesta al día (y la primera)."""
    s = frozenset(order)
    out = [e for e in layouts if frozenset(e["order"]) != s]
    out.insert(0, {"order": list(order), "structure": structure, "transpose": bool(transpose),
                   "t": round(float(now), 1)})
    return out[:LAYOUT_MEMORY_MAX]


def layout_place(order, newcomers, layouts):
    """order con cada cámara de newcomers puesta junto a la que tenía al lado (detrás de la
    anterior, o si no delante de la siguiente) en la colocación recordada que más se parece a la
    de ahora (la que tiene más de estas cámaras; a igualdad, la más reciente). Las demás no se
    mueven; una que no se recuerda con ninguna de las otras se queda donde está."""
    order = list(order)
    for n in [l for l in order if l in newcomers]:
        others = [l for l in order if l != n]
        best, anchor = 0, None
        for e in layouts:                      # la más reciente primero
            o = e["order"]
            if n not in o:
                continue
            common = sum(1 for p in o if p in others)
            if common <= best:
                continue
            i = o.index(n)
            before = [p for p in o[:i] if p in others]
            after = [p for p in o[i + 1:] if p in others]
            best, anchor = common, (before[-1], 1) if before else (after[0], 0)
        if anchor is None:
            continue
        others.insert(others.index(anchor[0]) + anchor[1], n)
        order = others
    return order


def layout_tiles(aspects, rows, width, transpose=False, canvas=None):
    """Reparte las celdas SIN perder nada de ninguna imagen.

    aspects: ancho/alto de cada celda, en orden. rows: cámaras por fila (o por columna si
    transpose). Todas las filas ocupan el mismo ancho, así que la altura de cada una se
    adapta: una fila con dos 4:3 y otra con un 16:9 dan filas de distinta altura.
    canvas None = el lienzo es el contenido; (aw, ah) = lienzo fijo y el contenido se
    centra con barras negras. Devuelve {"W", "H", "tiles": [(x, y, w, h)]}."""
    rects, uw, uh = _unit_rects(aspects, rows, transpose)
    return _place_rects(rects, uw, uh, width, canvas)


def _unit_rects(aspects, rows, transpose=False):
    """Las celdas de layout_tiles en unidades sin escalar: (rects, ancho, alto)."""
    asp = [max(0.05, min(20.0, float(a))) for a in aspects]
    if transpose:
        asp = [1.0 / a for a in asp]
    rects, y, k = [], 0.0, 0
    for cnt in rows:
        grp = asp[k:k + cnt]
        k += cnt
        hr = 1.0 / sum(grp)
        x = 0.0
        for a in grp:
            rects.append((x, y, a * hr, hr))
            x += a * hr
        y += hr
    uw, uh = 1.0, y
    if transpose:
        rects = [(ry, rx, rh, rw) for (rx, ry, rw, rh) in rects]
        uw, uh = uh, uw
    return rects, uw, uh


def _place_rects(rects, uw, uh, width, canvas=None):
    """Celdas en unidades -> píxeles del lienzo (ver layout_tiles)."""
    W = _even(width)
    if canvas is None:
        s = W / uw
        H = max(2, _near_even(uh * s))
        ox = oy = 0.0
    else:
        H = max(2, _near_even(W * canvas[1] / float(canvas[0])))
        s = min(W / uw, H / uh)
        ox, oy = (W - uw * s) / 2.0, (H - uh * s) / 2.0
    tiles = []
    for (rx, ry, rw, rh) in rects:
        x0, y0 = _near_even(ox + rx * s), _near_even(oy + ry * s)
        x1 = min(W, _near_even(ox + (rx + rw) * s))
        y1 = min(H, _near_even(oy + (ry + rh) * s))
        tiles.append((x0, y0, max(2, x1 - x0), max(2, y1 - y0)))
    return {"W": W, "H": H, "tiles": tiles}


def best_structure(aspects, width, transpose=False, canvas=None):
    """Elige el reparto que mejor encaja: con lienzo libre, el más cercano a 16:9; con
    lienzo fijo, el que menos barras negras deja. A igualdad, el de menos filas."""
    best, best_key = None, None
    for comp in compositions(len(aspects)):
        g = layout_tiles(aspects, comp, width, transpose, canvas)
        if canvas is None:
            score = abs(math.log((g["W"] / float(g["H"])) / (16 / 9.0)))
        else:
            used = sum(w * h for (_x, _y, w, h) in g["tiles"])
            score = 1.0 - used / float(g["W"] * g["H"])
        key = (round(score, 2), len(comp))
        if best_key is None or key < best_key:
            best, best_key = comp, key
    return best


def _layout_score(g, canvas):
    if canvas is None:
        return abs(math.log((g["W"] / float(g["H"])) / (16 / 9.0)))
    used = sum(w * h for (_x, _y, w, h) in g["tiles"])
    return 1.0 - used / float(g["W"] * g["H"])


def layout_options(aspects, width, canvas=None, limit=24):
    """Todas las disposiciones distintas: [(comp, transpose, geometría)], filas y columnas.
    Con muchas cámaras se quedan las `limit` que mejor encajan."""
    out, seen = [], set()
    for comp in compositions(len(aspects)):
        for trans in (False, True):
            g = layout_tiles(aspects, comp, width, trans, canvas)
            key = tuple(g["tiles"])
            if key in seen:
                continue
            seen.add(key)
            out.append((comp, trans, g))
    if len(out) > limit:
        out = sorted(out, key=lambda o: _layout_score(o[2], canvas))[:limit]
    return out


# Cámaras «destacadas» (hasta 2, Cámaras → Ajustes de la cámara): con la disposición «Auto»,
# cada una debe quedar al menos así de grande (en superficie) que la mayor de las demás.
FEAT_MAX = 2
FEAT_MIN_RATIO = 2.0


def layout_featured(aspects, nfeat, width, canvas=None):
    """Disposición «Auto» con las nfeat primeras cámaras destacadas (las demás, detrás). Las
    destacadas juntas (en fila o en columna) en un bloque, y las demás repartidas en filas o
    columnas a su derecha o debajo; si así ninguna forma deja las destacadas bastante más grandes
    (con dos o tres cámaras en total pasa: un bloque solo ocupa todo el alto o el ancho), las
    demás se encogen y queda un hueco negro. Entre las que dejan cada destacada al menos
    FEAT_MIN_RATIO veces mayor que la mayor de las demás: la que menos encoge, luego la que mejor
    encaja (como best_layout, contando los huecos negros) y, a igualdad, la que más grandes las
    deja. Devuelve la geometría de layout_tiles más "rows"."""
    n = len(aspects)
    nfeat = max(0, min(int(nfeat), n))
    if nfeat == 0 or nfeat >= n:
        rows, trans = best_layout(aspects, width, canvas)
        g = layout_tiles(aspects, rows, width, trans, canvas)
        g.update(rows=rows, transpose=trans)
        return g
    fa, oa = aspects[:nfeat], aspects[nfeat:]
    best, best_key = None, None
    for f_col in (False, True):                      # destacadas en fila / en columna
        fr, fw, fh = _unit_rects(fa, (nfeat,), f_col)
        for comp in compositions(len(oa)):
            for o_tr in (False, True):
                orr, ow, oh = _unit_rects(oa, comp, o_tr)
                for side in ("right", "below"):
                    fit = fh / oh if side == "right" else fw / ow
                    for shrink in (1.0, 0.75, 0.5, 1 / 3.0):
                        s = fit * shrink
                        if side == "right":
                            rects = fr + [(fw + x * s, y * s, w * s, h * s) for (x, y, w, h) in orr]
                            uw, uh = fw + ow * s, fh
                        else:
                            rects = fr + [(x * s, fh + y * s, w * s, h * s) for (x, y, w, h) in orr]
                            uw, uh = fw, fh + oh * s
                        g = _place_rects(rects, uw, uh, width, canvas)
                        areas = [w * h for (_x, _y, w, h) in g["tiles"]]
                        ratio = min(areas[:nfeat]) / float(max(areas[nfeat:]))
                        hole = 1.0 - sum(areas) / float(g["W"] * g["H"])
                        ok = ratio >= FEAT_MIN_RATIO
                        share = sum(areas[:nfeat]) / float(sum(areas))
                        # y las demás, parecidas entre sí (no unas enormes y otras diminutas)
                        spread = math.log(max(areas[nfeat:]) / float(max(1, min(areas[nfeat:]))))
                        fitk = round(_layout_score(g, canvas) + hole + 0.15 * spread, 2)
                        if ok:                       # sin encoger si se puede (sin huecos)
                            key = (0, -shrink, fitk, -round(share, 2), len(comp))
                        else:
                            key = (1, -round(ratio, 2), fitk)
                        if best_key is None or key < best_key:
                            g.update(rows=(nfeat,) + tuple(comp), transpose=bool(o_tr),
                                     feat=(nfeat, "columna" if f_col else "fila", side, shrink))
                            best, best_key = g, key
    return best


def best_layout(aspects, width, canvas=None):
    """(comp, transpose) que mejor encaja mirando filas Y columnas; a igualdad, filas y menos líneas."""
    best, best_key = None, None
    for comp in compositions(len(aspects)):
        for trans in (False, True):
            g = layout_tiles(aspects, comp, width, trans, canvas)
            key = (round(_layout_score(g, canvas), 2), trans, len(comp))
            if best_key is None or key < best_key:
                best, best_key = (comp, trans), key
    return best


def window_rect(S, T, zoom, cx, cy):
    """Zona de la imagen que se ve en la celda (coordenadas 0..1).
    S: aspecto de la imagen (ya girada); T: aspecto de la celda; zoom en % (>=100);
    cx, cy: centro en % (50 = centrado). Devuelve (x0, y0, ancho, alto)."""
    z = max(1.0, zoom / 100.0)
    fw0 = min(1.0, T / S)
    fh0 = fw0 * S / T
    fw, fh = fw0 / z, fh0 / z
    x0 = min(max(cx / 100.0 - fw / 2.0, 0.0), 1.0 - fw)
    y0 = min(max(cy / 100.0 - fh / 2.0, 0.0), 1.0 - fh)
    return x0, y0, fw, fh


def color_params(c):
    """Ajustes -100..100 de la interfaz -> parámetros de ffmpeg (eq / colortemperature)."""
    def g(k):
        try:
            return max(-100.0, min(100.0, float((c or {}).get(k, 0))))
        except (TypeError, ValueError):
            return 0.0
    return {"brightness": g("bri") / 200.0,
            "contrast": 1.0 + g("con") / 100.0,
            "saturation": 1.0 + g("sat") / 100.0,
            "gamma": 2.0 ** (g("gam") / 50.0),
            "temperature": int(round(6500.0 * 0.5 ** (g("temp") / 100.0))),
            "temp_on": abs(g("temp")) > 0.5}


def plan_geometry(plan):
    """(W, H, tiles) de un plan: usa plan['geom'] o, si no, una cuadrícula uniforme."""
    g = plan.get("geom")
    if g:
        return g["W"], g["H"], [tuple(t) for t in g["tiles"]]
    n = len(plan["cams"])
    cols, rows, cw, ch = plan["cols"], plan["rows"], plan["cw"], plan["ch"]
    tiles = [((i % cols) * cw, (i // cols) * ch, cw, ch) for i in range(n)]
    return cols * cw, rows * ch, tiles


# =====================================================================
#  Construcción del comando ffmpeg (puro: se puede probar sin cámaras)
# =====================================================================
_NET_SCHEMES = ("http://", "https://", "rtsp://", "rtsps://", "rtmp://", "srt://")
# (pack 63) «Recibir una emisión»: una «cámara de red» rtmp://0.0.0.0:<puerto>/... no se lee de
# ningún sitio, sino que cam-ui la ESPERA: ffmpeg escucha en ese puerto y el aparato emite hacia
# él (un iPhone/iPad con Larix Screencaster, su pantalla; OBS; cualquier emisor RTMP)
RTMP_LISTEN_PORT = 1935
# (pack 63) Dónde suele estar la imagen MJPEG de las apps de móvil y cámaras más comunes, si se da
# solo la dirección de su página (http://192.168.1.50:8080): ScreenStream (la pantalla de Android),
# IP Webcam, mjpg-streamer, ESP32-CAM, cámaras IP...
MJPEG_GUESS_PATHS = ("/mjpeg", "/video", "/stream.mjpg", "/stream", "/?action=stream",
                     "/mjpg/video.mjpg", "/videostream.cgi")


def _is_listen_spec(spec):
    """¿Es una emisión que se recibe (rtmp://0.0.0.0:puerto/...) en vez de una cámara a la que se
    llama? Ver RTMP_LISTEN_PORT."""
    try:
        u = urllib.parse.urlsplit((spec or "").strip())
    except ValueError:
        return False
    return u.scheme.lower() == "rtmp" and (u.hostname or "") in ("0.0.0.0", "")


def listen_push_url(spec, host):
    """Lo que hay que poner en el emisor (Larix Screencaster, OBS...) para mandar a esa emisión
    que espera cam-ui: la misma dirección con la IP de este PC."""
    u = urllib.parse.urlsplit(spec.strip())
    return "rtmp://{0}:{1}{2}".format(host, u.port or RTMP_LISTEN_PORT, u.path or "/live/cam")

# Tope de conexión/lectura (microsegundos) para una cámara de red, con -rw_timeout (genérico,
# vale para http/https) y, en rtsp, también con el -timeout propio del demuxer. Sin esto, una
# fuente que acepta la conexión pero deja de contestar (wifi, cámara apagada, un móvil que se
# bloquea...) puede colgar a ffmpeg bastante más de lo que tarda en desbordarse el búfer en
# tiempo real de OTRA cámara del mismo proceso (-rtbufsize, ver _dshow_input): comprobado de
# verdad, sin -rw_timeout un servidor que acepta la conexión y no manda nada deja a ffmpeg
# colgado más de 8s sin más; con -rw_timeout falla sola, limpia, al momento. 5s deja margen para
# un bache de wifi normal sin arriesgarse a tanto (una EOS Webcam Utility real, 1280x720 sin
# comprimir a 30fps, llena sus 512 MB en unos 9s si nadie la vacía).
NET_IO_TIMEOUT_US = 5_000_000
# Igual, pero para la prueba de red previa (ver CamApp._preflight_net_cams): ahí interesa fallar
# pronto, no esperar lo mismo que ya se tolera una vez integrada de verdad en el mosaico.
NET_PREFLIGHT_TIMEOUT_US = 2_000_000
NET_PREFLIGHT_SECS = 1.5
# motor de siempre: cada cuánto se vuelve a probar una cámara de red que está «sin señal» (no
# respondía al arrancar, o se cortó con el mosaico en marcha); si responde, se reinicia el mosaico
# para meterla (ver CamApp._net_watch). Con el motor nuevo no hace falta: se reconecta ella sola.
NET_RETRY_SECONDS = 10.0


def _is_net_spec(spec):
    """True si «spec» es una URL (cámara de red: el móvil con una app como IP Webcam) en vez de
    un nombre de dispositivo DirectShow."""
    return (spec or "").strip().lower().startswith(_NET_SCHEMES)


def _net_video_input(spec, opt=None, timeout_us=None):
    """Entrada de vídeo por red (http/https MJPEG o rtsp): spec es la URL completa. opt se
    ignora (no hay «modo de captura» que elegir en una URL). timeout_us: ver NET_IO_TIMEOUT_US
    (None = el de siempre; CamApp._preflight_net_cams pasa el suyo, más corto). En pruebas: sin
    cámara real que probar desde aquí, validado contra servidores locales de prueba (incluida una
    fuente que acepta la conexión y no contesta nada, para el propio -rw_timeout)."""
    spec = spec.strip()
    t = str(NET_IO_TIMEOUT_US if timeout_us is None else timeout_us)
    pre = ["-rw_timeout", t]
    if _is_listen_spec(spec):
        # se espera a que alguien emita (sin tope); si deja de mandar, -rw_timeout lo da por
        # acabado y se vuelve a esperar
        return pre + ["-listen", "1", "-i", spec]
    if spec.lower().startswith(("rtsp://", "rtsps://")):
        pre += ["-rtsp_transport", "tcp", "-timeout", t]   # evita paquetes perdidos por UDP en wifi
    return pre + ["-i", spec]


def _dt_escape(s):
    """Escapa texto para el valor text= de drawtext dentro de una entrada «-f lavfi -i ...»
    (ver _offline_lavfi). Probado de verdad con acentos, emoji, comillas, dos puntos, % y
    corchetes -- todo lo que un nombre de cámara puesto a mano podría llevar."""
    s = (s or "").replace("\\", "\\\\")
    for ch in (":", "'", "%", "[", "]", ",", ";"):
        s = s.replace(ch, "\\" + ch)
    return s


def _offline_lavfi(w, h, fps, label):
    """Entrada sintética (fondo + «Sin señal: <nombre>») para poner en el sitio de una cámara
    que ffmpeg no pudo abrir, en vez de dejar que todo el proceso (vista previa + grabación,
    que comparten uno solo) se caiga por una sola cámara. Con fontfile= de verdad (no depende
    de que el ffmpeg instalado traiga fontconfig, solo libfreetype -- lo trae hasta el build
    «essentials» de gyan.dev que usa el instalador)."""
    w, h = max(16, int(w)), max(16, int(h))
    fs = max(11, min(26, h // 11))
    text = _dt_escape("Sin señal: {0}".format(label or "cámara"))
    font = "fontfile='{0}':".format(PLACEHOLDER_FONT.replace("\\", "/").replace(":", "\\:")) \
        if PLACEHOLDER_FONT else ""
    return ("color=c=0x303030:s={0}x{1}:r={2},"
           "drawtext={3}text='{4}':fontcolor=0xdddddd:fontsize={5}:"
           "x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=0x000000a0:boxborderw=10".format(
               w, h, fps, font, text, fs))


# ---- La pantalla de este PC como una cámara más (pack 64) ----
# «pantalla:N» es el monitor N (0, 1...): en Windows con ddagrab (ffmpeg 6 o más nuevo: copia lo
# que hay en la tarjeta gráfica, sin cargar el PC); sin él, gdigrab, todo el escritorio junto
# («pantalla:»). En Linux, x11grab (lo que usan las pruebas, con SCREEN_CAPTURE = True).
# (pack 66) Hay PCs en los que ddagrab está pero Windows no le deja copiar la pantalla («Selected
# output not supported»: portátiles con dos tarjetas gráficas, escritorio remoto...). Antes se
# reintentaba lo mismo una y otra vez y la pantalla no salía nunca; ahora se prueba una vez y, si
# no va, gdigrab (copia lo que se ve con la CPU: algo más de trabajo, pero va en todos).
SCREEN_OS = sys.platform
SCREEN_CAPTURE = SCREEN_OS == "win32"
SCREEN_FPS = 30
SCREEN_SPEC = "pantalla:"
_DDAGRAB = {}
_DDA_OK = {}                    # (ffmpeg, monitor) -> ¿ddagrab copia de verdad esa pantalla?


def _is_screen_spec(spec):
    return (spec or "").startswith(SCREEN_SPEC)


def _has_ddagrab(ffmpeg=None):
    """¿Este ffmpeg tiene ddagrab (Windows, ffmpeg 6+)? Se mira una vez."""
    ff = ffmpeg or FFMPEG
    if ff not in _DDAGRAB:
        ok = False
        if SCREEN_OS == "win32":
            try:
                r = subprocess.run([ff, "-hide_banner", "-h", "filter=ddagrab"],
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                                   creationflags=CREATE_NO_WINDOW)
                ok = b"Filter ddagrab" in r.stdout
            except Exception:
                ok = False
        _DDAGRAB[ff] = ok
    return _DDAGRAB[ff]


def _ddagrab_works(idx, ffmpeg=None):
    """¿ddagrab llega a dar un fotograma del monitor idx en este PC? Se prueba una vez (menos de
    un segundo) y se recuerda mientras cam-ui siga abierto."""
    ff = ffmpeg or FFMPEG
    key = (ff, str(idx))
    if key not in _DDA_OK:
        err = ""
        try:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "ddagrab=output_idx={0}:framerate=5,hwdownload,format=bgra".format(idx),
                                "-frames:v", "1", "-f", "null", "-"],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
                               creationflags=CREATE_NO_WINDOW)
            ok = r.returncode == 0
            err = (r.stderr or b"").decode("utf-8", "replace").strip()
        except Exception as e:
            ok, err = False, repr(e)
        _DDA_OK[key] = ok
        if ok:
            log.info("pantalla %s: se copia con ddagrab", idx)
        else:
            log.warning("pantalla %s: este PC no deja copiarla con ddagrab; se usa gdigrab:\n%s",
                        idx, err[-400:])
    return _DDA_OK[key]


def ddagrab_failed(err, ffmpeg=None):
    """Una pantalla que iba con ddagrab no arrancó (err: lo que dijo ffmpeg): desde ahora, gdigrab
    para todas. True si era eso (y hay que reintentar ya, con gdigrab)."""
    if "ddagrab" not in (err or ""):
        return False
    ff = ffmpeg or FFMPEG
    changed = False
    for i in range(max(1, len(_win_monitors()))):
        if _DDA_OK.get((ff, str(i))) is not False:
            changed = True
        _DDA_OK[(ff, str(i))] = False
    if changed:
        log.warning("la pantalla no arranca con ddagrab; se usa gdigrab:\n%s", (err or "")[-400:])
    return changed


def _win_monitors():
    """[(x, y, ancho, alto)] de cada monitor (Windows), o []."""
    if SCREEN_OS != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes
        out = []
        proc = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                  ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def cb(_h, _dc, r, _lp):
            rr = r.contents
            out.append((rr.left, rr.top, rr.right - rr.left, rr.bottom - rr.top))
            return 1
        ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(cb), 0)
        return out
    except Exception as e:
        log.info("no se pudieron contar los monitores: %r", e)
        return []


def list_screens(ffmpeg=None):
    """Las pantallas de este PC que se pueden poner en el mosaico, como dispositivos de la lista
    de cámaras (con "screen": True)."""
    if not SCREEN_CAPTURE:
        return []

    def dev(spec, name):
        return {"name": name, "alt": None, "label": "🖥 " + name, "spec": spec, "screen": True}
    if SCREEN_OS == "win32":
        mons = _win_monitors()
        if _has_ddagrab(ffmpeg):
            if len(mons) <= 1:
                return [dev(SCREEN_SPEC + "0", "Pantalla de este PC")]
            return [dev(SCREEN_SPEC + str(i), "Pantalla {0}".format(i + 1)) for i in range(len(mons))]
        return [dev(SCREEN_SPEC, "Pantalla de este PC")]
    if os.environ.get("DISPLAY"):
        return [dev(SCREEN_SPEC, "Pantalla de este PC")]
    return []


def _screen_input(spec):
    idx = spec[len(SCREEN_SPEC):]
    fps = str(SCREEN_FPS)
    if SCREEN_OS == "win32":
        if idx.isdigit() and _has_ddagrab() and _ddagrab_works(idx):
            return ["-f", "lavfi", "-i",
                    "ddagrab=output_idx={0}:framerate={1}:draw_mouse=1,hwdownload,format=bgra"
                    .format(idx, fps)]
        g = ["-f", "gdigrab", "-framerate", fps, "-draw_mouse", "1"]
        mons = _win_monitors() if idx.isdigit() else []
        if len(mons) > 1 and int(idx) < len(mons):
            # con varios monitores, solo el suyo (gdigrab copia de un trozo del escritorio)
            x, y, w, h = mons[int(idx)]
            g += ["-offset_x", str(x), "-offset_y", str(y),
                  "-video_size", "{0}x{1}".format(w - w % 2, h - h % 2)]
        return g + ["-i", "desktop"]
    return ["-f", "x11grab", "-framerate", fps, "-draw_mouse", "1",
            "-i", os.environ.get("DISPLAY", ":0")]


def _dshow_input(kind, spec, opt=None, timeout_us=None):
    """opt: modo de captura (vídeo) o tamaño del búfer en ms (audio; 0 = el del dispositivo).
    timeout_us: solo para una cámara de red (ver _net_video_input) -- se ignora en una
    DirectShow local, que no tiene «conexión» que pueda quedarse colgada igual."""
    if kind == "video":
        if _is_net_spec(spec):
            return _net_video_input(spec, opt, timeout_us)
        if _is_screen_spec(spec):
            return _screen_input(spec)
        return (["-f", "dshow", "-rtbufsize", "512M"] + capture_args(opt) +
                ["-i", "video=" + spec])
    buf = 50 if opt is None else int(opt)
    return (["-f", "dshow", "-rtbufsize", "64M"] +
            (["-audio_buffer_size", str(buf)] if buf > 0 else []) + ["-i", "audio=" + spec])


def _rebase(clock, t0, offset_s, audio=False, net=False):
    """Expresión setpts/asetpts. clock: línea de tiempo común (T0); device: cada
    flujo empieza en 0. offset_s>0 retrasa el flujo.
    net=True (solo vídeo, ver video_chain): "-use_wallclock_as_timestamps" -- con el que esto
    normalmente convierte PTS en la hora real de llegada -- no lo hacen todos los demuxers.
    Comprobado de verdad: el de «mpjpeg» (una cámara de red MJPEG, sea un móvil o la propia
    salida en red de otra instancia de cam-ui) ignora esa opción y numera los fotogramas 0,1,2...
    como si fuera un archivo, así que PTS-T0/TB da un número enorme y negativo y el filtro "fps"
    de más abajo los descarta TODOS (0 fotogramas de salida, probado con ffmpeg real). Para estas
    fuentes se usa en su lugar RTCTIME -- la hora real del reloj del sistema en el momento en que
    el propio filtro procesa cada fotograma, no la que diga el demuxer -- que no depende de que el
    demuxer de turno sepa hacerlo bien."""
    if clock and audio:
        # Audio: línea de tiempo CONTINUA contando muestras, anclada solo a la hora de la primera.
        # Con la hora de llegada de cada paquete (reloj de pared) cualquier parón de ffmpeg
        # desordena las marcas y aresample rellena con silencio / descarta audio.
        return "STARTPTS-({0:.6f}-{1:.6f})/TB+NB_CONSUMED_SAMPLES/SR/TB".format(t0, offset_s)
    if clock and net:
        return "(RTCTIME/1000000-({0:.6f}-{1:.6f}))/TB".format(t0, offset_s)
    if clock:
        return "PTS-({0:.6f}-{1:.6f})/TB".format(t0, offset_s)
    if net:
        # «Marcas del dispositivo» (cada flujo empieza en 0 en su primer fotograma): con
        # PTS-STARTPTS, los 0,1,2... a 25 fps supuestos de «mpjpeg» hacían que una cámara de red
        # (o la del móvil) a 12 fps marcara media velocidad para TODO el mosaico -- comprobado
        # con ffmpeg 6 y 9: salían 10 fotogramas por segundo en vez de 20, y las cámaras locales,
        # leídas a ese medio ritmo, acumulaban retraso sin parar hasta llenar su búfer y tirar
        # fotogramas (camui.log real: la EOS al 63-87 % de sus 512 MB, horas después la vista
        # previa casi parada). Aquí: la hora real de llegada, contada desde la de su primer
        # fotograma (st/ld la guardan entre uno y otro).
        return "'(RTCTIME-if(eq(N,0),st(0,RTCTIME),ld(0)))/1000000/TB+{0:.6f}/TB'".format(offset_s)
    return "PTS-STARTPTS+{0:.6f}/TB".format(offset_s)


def _src_matches_tile(cam, cw, ch):
    """True si se conoce el tamaño de la cámara (tras girar) y su forma coincide con la celda."""
    src = cam.get("src")
    if not src or not src[0] or not src[1]:
        return False
    a = src[0] / float(src[1])
    if int(cam.get("rot", 0)) % 180 == 90:
        a = 1.0 / a
    return abs(a / (cw / float(ch)) - 1.0) < 0.03


def _same_shape(a, b):
    """True si dos tamaños (ancho, alto) tienen prácticamente el mismo aspecto (<3%, la misma
    tolerancia que _src_matches_tile) -- aunque los píxeles exactos no coincidan. Una cámara de
    red (el móvil, otro PC encadenado, una app tipo IP Webcam...) puede anunciar un tamaño
    ligeramente distinto de una conexión a otra (redondeo de bloque del propio códec MJPEG,
    getUserMedia con «ideal» en vez de un tamaño exacto, etc.) sin que de verdad haya cambiado
    nada que afecte al mosaico -- ver _check_sources, que usa esto para no reiniciar por esto."""
    if not a or not b or not a[0] or not a[1] or not b[0] or not b[1]:
        return False
    return abs((a[0] / float(a[1])) / (b[0] / float(b[1])) - 1.0) < 0.03


def video_chain(i, cam, cw, ch, fps, clock, t0):
    # el marcador «sin señal» (ver _offline_lavfi, build_command) es, igual que una cámara de
    # red, una fuente que no se puede fiar de "-use_wallclock_as_timestamps" (es "lavfi", que
    # numera sus propios fotogramas igual que hacía "mpjpeg" -- el mismo fallo ya arreglado
    # antes para las cámaras de red, ver _rebase): necesita el mismo rebase por RTCTIME.
    net = _is_net_spec(cam.get("spec")) or bool(cam.get("_offline"))
    if cam.get("_hub"):
        # del concentrador: ya llega a los fps del mosaico, numerada desde el tic 0 y con su
        # «Retardo ms» aplicado (ver _HubSession) -- aquí no se toca su tiempo
        f = ["setpts=PTS-STARTPTS", "fps=fps={0}:start_time=0".format(fps)]
    else:
        f = ["setpts=" + _rebase(clock, t0, cam.get("delay", 0) / 1000.0, net=net),
             "fps=fps={0}:start_time=0".format(fps)]
    if cam.get("h"):
        f.append("hflip")
    if cam.get("v"):
        f.append("vflip")
    rot = int(cam.get("rot", 0)) % 360
    if rot == 90:
        f.append("transpose=1")
    elif rot == 180:
        f.append("hflip,vflip")
    elif rot == 270:
        f.append("transpose=2")
    zoom = max(100.0, float(cam.get("zoom", 100) or 100))
    framed = cam.get("tile", "auto") != "auto" or zoom > 100.5 or cam.get("fit") == "fill"
    if framed:
        # Ventana que cubre la celda (aspecto cw:ch), con zoom y centro elegidos. Se calcula
        # en ffmpeg con iw/ih, así que vale aunque no se conozca el tamaño real de la cámara.
        T = cw / float(ch)
        cx = max(0.0, min(100.0, float(cam.get("cx", 50)))) / 100.0
        cy = max(0.0, min(100.0, float(cam.get("cy", 50)))) / 100.0
        w0 = "min(iw,{0:.6f}*ih)/{1:.5f}".format(T, zoom / 100.0)
        f.append("crop=w='floor({w}+0.001)':h='floor({w}/{T:.6f}+0.001)':"
                 "x='max(0,min(iw-out_w,{cx:.5f}*iw-out_w/2))':"
                 "y='max(0,min(ih-out_h,{cy:.5f}*ih-out_h/2))'".format(
                     w=w0, T=T, cx=cx, cy=cy))
        f.append("scale={0}:{1}".format(cw, ch))
    elif cam.get("fit") == "stretch" or _src_matches_tile(cam, cw, ch):
        f.append("scale={0}:{1}".format(cw, ch))      # misma forma (±3 %): sin franjas por redondeo
    else:       # forma desconocida o distinta: se ve todo, con barras
        f.append("scale={0}:{1}:force_original_aspect_ratio=decrease,"
                 "pad={0}:{1}:(ow-iw)/2:(oh-ih)/2:color=black".format(cw, ch))
    cp = color_params(cam.get("color"))
    f.append("format=yuv420p")
    f.append("eq@c{0}=brightness={1:.4f}:contrast={2:.4f}:saturation={3:.4f}:gamma={4:.4f}".format(
        i, cp["brightness"], cp["contrast"], cp["saturation"], cp["gamma"]))
    if cp["temp_on"]:
        f += ["format=gbrp", "colortemperature@t{0}=temperature={1}".format(i, cp["temperature"]),
              "format=yuv420p"]
    f.append("setsar=1")
    return "[{0}:v]{1}[v{0}]".format(i, ",".join(f))


_TQS = {}


def input_queue_opts(ffmpeg, n=1024):
    """Lo que va delante de cada «-i» para que ffmpeg guarde hasta n paquetes de esa entrada:
    ["-thread_queue_size", "n"]... o nada, si este ffmpeg ya no lo admite ahí. En los de finales
    de 2026, «-thread_queue_size» pasó a ser solo de las salidas («...per stream on the muxer»), y
    puesto delante de una entrada es un error que no deja ni arrancar la vista previa («cannot be
    applied to input url... Invalid argument»; camui.log de un usuario, pack 61). Se mira una vez
    por ffmpeg (sin abrir nada: con una entrada que no existe, el fallo de la opción sale antes)."""
    try:
        key = (ffmpeg, os.path.getmtime(ffmpeg) if os.path.isfile(ffmpeg) else 0)
    except OSError:
        key = (ffmpeg, 0)
    ok = _TQS.get(key)
    if ok is None:
        ok = True
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-thread_queue_size", "8",
                                "-i", "camui-prueba-que-no-existe.invalid"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=15, creationflags=CREATE_NO_WINDOW)
            err = r.stderr.decode("utf-8", "replace")
            if "cannot be applied to input" in err or "Unrecognized option 'thread_queue_size'" in err:
                ok = False
                log.info("este ffmpeg no admite «-thread_queue_size» en las entradas: se quita")
        except Exception:
            pass                                  # (sin poder mirarlo, como siempre)
        _TQS[key] = ok
    return ["-thread_queue_size", str(int(n))] if ok else []


def build_command(plan, outfile=None, warmup=0.0, t0=None, preview=True,
                  input_fn=None, ffmpeg=None):
    """plan = {cams:[{spec,mode,h,v,rot,delay,tile,zoom,cx,cy,color}],
               geom:{W,H,tiles:[(x,y,w,h)]}  (o bien cols, rows, cw, ch = cuadrícula uniforme),
               fps, sync, crf, preset, duration,
               audio:{L:{spec,chan,gain,delay}|None, R:..., offset}}
    Devuelve (cmd, meta)."""
    ffmpeg = ffmpeg or FFMPEG
    input_fn = input_fn or _dshow_input
    t0 = time.time() if t0 is None else t0
    cams = plan["cams"]
    n = len(cams)
    hub = plan.get("hub") if isinstance(plan.get("hub"), dict) and plan["hub"].get("ports") else None
    # Con el concentrador (motor nuevo), el vídeo YA va por la hora del reloj del PC (cada tic es
    # «lo que había D s antes», ver _HubSession), así que el sonido tiene que ir también por ella,
    # sea cual sea «Sincronía». Con «Marcas del dispositivo» empezaba en el 0 del vídeo, pero el
    # micrófono se abre cuando arranca ffmpeg -- unas décimas después y cada vez distinto -- y el
    # desfase cambiaba de una grabación a otra: «Sincronizar» lo medía en su prueba (+1270 ms de
    # «Ajuste A/V» en el camui.log de un usuario) y en la siguiente grabación ya era otro.
    # Probado: con el micro abriéndose 0,1 s o 1 s tarde, la imagen salía +370 / +1261 ms detrás
    # del sonido; por el reloj, igual en las dos (tests/ui_hub_audio_device.py).
    clock = plan.get("sync", "clock") == "clock" or hub is not None
    fps = int(plan["fps"])
    W, H, tiles = plan_geometry(plan)
    if plan.get("pv_max"):                        # pantalla completa (ver PREVIEW_FULL_MAX)
        pw, ph = prev_size(W, H, float(plan["pv_max"][0]), float(plan["pv_max"][1]))
    else:
        pw, ph = prev_size(W, H, 640.0, 440.0) if outfile else prev_size(W, H)

    cmd = [ffmpeg, "-hide_banner", "-y"]
    cmd += ["-loglevel", "info", "-nostats"] if preview else ["-loglevel", "warning"]
    if clock:
        cmd.append("-copyts")
    tqs = input_queue_opts(ffmpeg)
    pre = list(tqs)
    if clock:
        pre += ["-use_wallclock_as_timestamps", "1"]

    labels = plan.get("labels") or []
    fc = []
    # ---- vídeo ----
    for i, c in enumerate(cams):
        if hub is not None:
            # motor nuevo: cada cámara llega del concentrador (ver CamHub) como vídeo crudo
            # a ritmo fijo por un socket local -- ffmpeg ya no abre ni espera a ninguna cámara
            hw, hh = hub["sizes"][i]
            cmd += tqs + ["-f", "rawvideo", "-pix_fmt", hub.get("pix", HUB_PIX),
                    "-s", "{0}x{1}".format(hw, hh), "-framerate", str(fps),
                    "-i", "tcp://127.0.0.1:{0}".format(hub["ports"][i])]
        elif c.get("_offline"):
            # la cámara no se pudo abrir en un intento anterior (ver _engine_start /
            # failing_cam_index): se sustituye por un marcador «sin señal» para que el resto
            # del mosaico siga funcionando en vez de que todo el proceso se caiga por ella.
            lab = labels[i] if i < len(labels) else None
            cmd += ["-f", "lavfi", "-i", _offline_lavfi(tiles[i][2], tiles[i][3], fps, lab)]
        else:
            cmd += pre + input_fn("video", c["spec"], c.get("mode"))
        fc.append(video_chain(i, c, tiles[i][2], tiles[i][3], fps, clock, t0))
    if n == 1:
        fc.append("[v0]null[mix0]")
        fc.append("[mix0]pad={0}:{1}:{2}:{3}:color=black[mix]".format(W, H, tiles[0][0], tiles[0][1]))
    else:
        layout = "|".join("{0}_{1}".format(t[0], t[1]) for t in tiles[:n])
        fc.append("{0}xstack=inputs={1}:layout={2}:fill=black[mix0]".format(
            "".join("[v{0}]".format(i) for i in range(n)), n, layout))
        fc.append("[mix0]pad={0}:{1}:0:0:color=black[mix]".format(W, H))   # márgenes / huecos

    # ---- audio ----
    ip = plan.get("ipout")
    if ip and not ip.get("port"):
        ip = None                                  # sin socket de vídeo no hay salida en red
    ipa_map = None                                  # etiqueta del filtro con el audio para la red (si hace falta)
    audio = plan.get("audio") or {}
    arows = [audio.get("L"), audio.get("R")]
    act = [r for r in arows if r and r.get("spec")]
    if len(act) == 1:
        # Un canal en silencio: se deriva del mismo dispositivo con ganancia 0 (así
        # comparte reloj; un generador de silencio libre bloquea el grafo de ffmpeg).
        arows[0 if arows[0] is not act[0] else 1] = {
            "spec": act[0]["spec"], "chan": "left", "gain": 0, "delay": 0, "mute": True}
    specs = []
    for r in arows:
        if r and r.get("spec") and r["spec"] not in specs:
            specs.append(r["spec"])
    has_audio = bool(specs)
    # ip con puerto de audio armado Y de verdad hay micrófono: solo entonces se oye en la red
    need_ip_audio = bool(ip and ip.get("aport") and has_audio)
    if has_audio:
        off = audio.get("offset", 0) / 1000.0
        uses = dict((s, sum(1 for r in arows if r and r.get("spec") == s)) for s in specs)
        for pos, s in enumerate(specs):
            cmd += pre + input_fn("audio", s, audio.get("buf", 50))
            chain = ("[{0}:a]asetpts={1},aresample=48000:first_pts=0,"
                     "aformat=sample_fmts=fltp:channel_layouts=stereo".format(
                         n + pos, _rebase(clock, t0, off, True)))
            if uses[s] == 1:
                chain += "[d{0}u0]".format(pos)
            else:
                chain += ",asplit=2[d{0}u0][d{0}u1]".format(pos)
            fc.append(chain)
        used = dict((s, 0) for s in specs)
        for ri, r in enumerate(arows):
            lab = "ar{0}".format(ri)
            if r and r.get("spec"):
                s = r["spec"]
                u = used[s]
                used[s] += 1
                g = 10 ** (float(r.get("gain", 0)) / 20.0)
                chan = r.get("chan", "mix")
                if r.get("mute"):
                    ex = "0*c0"
                elif chan == "left":
                    ex = "{0:.4f}*c0".format(g)
                elif chan == "right":
                    ex = "{0:.4f}*c1".format(g)
                else:
                    ex = "{0:.4f}*c0+{0:.4f}*c1".format(g / 2.0)
                chain = "[d{0}u{1}]pan=mono|c0={2}".format(specs.index(s), u, ex)
                dl = int(r.get("delay", 0))
                if dl > 0:
                    chain += ",adelay={0}".format(dl)
                fc.append(chain + "[{0}]".format(lab))
        fc.append("[ar0][ar1]join=inputs=2:channel_layout=stereo:map=0.0-FL|1.0-FR[aoutJ]")

    # ---- pistas de sonido aparte (pack 61): el micro de cada móvil, solo en la grabación. Llegan
    # del concentrador como PCM continuo, la muestra n en t0 + n/48000 -- como el vídeo, cuyo
    # fotograma j es t0 + j/fps (ver _HubSession) --, y se recortan igual que el sonido principal
    xa_names = []
    if hub is not None and outfile and hub.get("aports"):
        for k, port in enumerate(hub["aports"]):
            chans = hub.get("achans") or []
            cmd += tqs + ["-f", "s16le", "-ar", str(PHONE_AUDIO_RATE),
                    "-ac", str(chans[k] if k < len(chans) else 1),
                    "-i", "tcp://127.0.0.1:{0}".format(port)]
            fc.append("[{0}:a]asetpts=N/SR/TB,atrim=start={1:.3f},asetpts=PTS-STARTPTS[xa{2}]".format(
                n + len(specs) + k, warmup, k))
            names = hub.get("anames") or []
            xa_names.append(names[k] if k < len(names) else "Sonido {0}".format(k + 2))

    use_meter = preview and plan.get("meter", True)
    null_meter = plan.get("meter_mode", "null") == "null"
    meter = ("asetnsamples=n=4800:p=0,astats=metadata=1:reset=1,"
             "ametadata=mode=print:key=lavfi.astats.1.Peak_level,"
             "ametadata=mode=print:key=lavfi.astats.2.Peak_level" +
             ("[ameter]" if null_meter else ",anullsink"))
    if has_audio:
        # el audio final ([aoutJ]) puede tener varios consumidores a la vez (grabación, vúmetro,
        # salida en red): igual que con el vídeo, solo se reparte con asplit entre los que hagan
        # falta -- así nunca queda una salida de asplit sin usar (ffmpeg no lo permite)
        a_outs = [k for k, on in (("rec", bool(outfile)), ("meter", use_meter),
                                  ("ip", need_ip_audio)) if on]
        a_names = {"rec": "aout_rec", "meter": "aout_meter", "ip": "aout_ip"}
        if len(a_outs) > 1:
            fc.append("[aoutJ]asplit={0}{1}".format(
                len(a_outs), "".join("[{0}]".format(a_names[k]) for k in a_outs)))
            a_src = dict((k, "[{0}]".format(a_names[k])) for k in a_outs)
        elif len(a_outs) == 1:
            a_src = {a_outs[0]: "[aoutJ]"}
        else:
            a_src = {}                   # nadie quiere el audio (plan sin grabar/medir/red): no se usa
        if "rec" in a_src:
            fc.append("{0}atrim=start={1:.3f},asetpts=PTS-STARTPTS[arec]".format(a_src["rec"], warmup))
        if "meter" in a_src:
            fc.append(a_src["meter"] + meter)
        if "ip" in a_src:
            ipa_map = a_src["ip"]        # "[aout_ip]" si se repartió, o "[aoutJ]" si era el único

    # ---- salidas de vídeo ----
    vc = plan.get("vcam")
    if vc and not vc.get("port"):
        vc = None                                  # sin socket de destino no hay cámara virtual
    outs = [k for k, on in (("rec", bool(outfile)), ("pv", bool(preview)), ("vc", bool(vc)),
                            ("ip", bool(ip))) if on]
    names = {"rec": "mrec0", "pv": "mp0", "vc": "mvc0", "ip": "mip0"}
    if len(outs) > 1:
        fc.append("[mix]split={0}{1}".format(len(outs), "".join("[{0}]".format(names[k]) for k in outs)))
        src = dict((k, "[{0}]".format(names[k])) for k in outs)
    else:
        src = dict((k, "[mix]") for k in outs)
    if outfile:
        fc.append("{0}trim=start={1:.3f},setpts=PTS-STARTPTS[mrec]".format(src["rec"], warmup))
    if preview:
        pv_fps = min(fps, 12 if outfile else 20)
        # ffmpeg 7/8 saca los fotogramas de TODAS las salidas al ritmo de la más lenta: con la
        # vista previa a 20 (o a 12 grabando), «En la red» y la cámara virtual salían a trompicones
        # (de dos en dos o de tres en tres, 33-67 % de huecos de 0 ms; medido) y el emisor
        # perdía fotogramas al codificar. Con ellas activas, la vista previa va a su ritmo.
        side = [int(o.get("fps") or 0) for o in (vc, ip) if o]
        if side:
            pv_fps = max(pv_fps, min(fps, max(side)))
        if plan.get("pv_fps"):                    # «Sincronizar»: la vista previa a todos los fps
            pv_fps = max(pv_fps, min(fps, int(plan["pv_fps"])))
        fc.append("{0}fps={1},scale={2}:{3}:flags=fast_bilinear[pv]".format(
            src["pv"], pv_fps, pw, ph))
    if vc:
        vw, vh = int(vc["w"]), int(vc["h"])
        fc.append("{0}fps={1},scale={2}:{3}:force_original_aspect_ratio=decrease:flags=bilinear,"
                  "pad={2}:{3}:(ow-iw)/2:(oh-ih)/2:color=black,format={4}[vc]".format(
                      src["vc"], max(1, min(fps, int(vc.get("fps", 30)))), vw, vh,
                      vc.get("pix", "rgb24")))
    if ip:
        # w×h ya trae la forma del propio mosaico (CamApp._plan -> ip_fit_size): se escala tal
        # cual, sin rellenar con negro hasta otro formato (antes se encajaba siempre en el tamaño
        # fijo elegido, con bandas negras a los lados o arriba/abajo según la forma del mosaico)
        iw, ih = int(ip["w"]), int(ip["h"])
        fc.append("{0}fps={1},scale={2}:{3}:flags=bilinear,setsar=1,format={4}[ip]".format(
                      src["ip"], max(1, min(fps, int(ip.get("fps", IP_FPS)))), iw, ih,
                      ip.get("pix", "rgb24")))

    cmd += ["-filter_complex", ";".join(fc)]
    if outfile:
        cmd += ["-map", "[mrec]"]
        if has_audio:
            cmd += ["-map", "[arec]"]
        for k in range(len(xa_names)):
            cmd += ["-map", "[xa{0}]".format(k)]
        cmd += ["-c:v", "libx264", "-preset", plan.get("preset", "veryfast"),
                "-crf", str(plan.get("crf", 23)), "-pix_fmt", "yuv420p",
                "-g", str(max(1, fps * 2))]
        if has_audio or xa_names:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
        if xa_names:
            # cada una con el nombre del móvil (lo que enseña el reproductor/editor al elegir
            # pista); la que suena de primeras, la principal (la de las entradas de «Audio»)
            first = 1 if has_audio else 0
            if has_audio:
                cmd += ["-metadata:s:a:0", "title=Sonido principal",
                        "-metadata:s:a:0", "handler_name=Sonido principal"]
            for k, nm in enumerate(xa_names):
                ai = first + k
                cmd += ["-metadata:s:a:{0}".format(ai), "title={0}".format(nm),
                        "-metadata:s:a:{0}".format(ai), "handler_name={0}".format(nm),
                        "-b:a:{0}".format(ai), "128k"]
            for ai in range(first + len(xa_names)):
                cmd += ["-disposition:a:{0}".format(ai), "default" if ai == 0 else "0"]
        if outfile.lower().endswith(".mp4"):
            cmd += ["-movflags", "+faststart"]
        if plan.get("duration"):
            cmd += ["-t", str(plan["duration"])]
        cmd.append(outfile)
    if preview:
        cmd += ["-map", "[pv]", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
    if vc:
        # la cámara virtual recibe RGB por un socket local (el único «pipe» libre es el de la vista previa)
        cmd += ["-map", "[vc]", "-f", "rawvideo", "-pix_fmt", vc.get("pix", "rgb24"),
                "tcp://127.0.0.1:{0}".format(int(vc["port"]))]
    if ip:
        # la salida en red recibe RGB por un socket local; nuestro propio servidor HTTP lo
        # convierte en MJPEG (así un visor que se cuelga o se desconecta no afecta a ffmpeg)
        cmd += ["-map", "[ip]", "-f", "rawvideo", "-pix_fmt", ip.get("pix", "rgb24"),
                "tcp://127.0.0.1:{0}".format(int(ip["port"]))]
    if ipa_map:
        # el audio de la salida en red sí lo codifica ffmpeg (a MP3: lo entiende cualquier
        # navegador directamente, sin plugins) y va por su propio socket local, hasta nuestro
        # servidor HTTP, que simplemente reenvía los bytes tal cual a quien esté escuchando
        cmd += ["-map", ipa_map, "-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3",
                "tcp://127.0.0.1:{0}".format(int(ip["aport"]))]
    if has_audio and use_meter and null_meter:
        cmd += ["-map", "[ameter]", "-f", "null", "-"]
    meta = {"pw": pw, "ph": ph, "W": W, "H": H, "has_audio": has_audio, "tiles": tiles[:n],
            "xaudio": list(xa_names),
            "temp_on": [color_params(c.get("color"))["temp_on"] for c in cams]}
    return cmd, meta


def remux_recording(src, dst, ffmpeg=None):
    """Copia sin recodificar (-c copy) src -> dst. Se graba en MKV (resiste cortes y fallos de
    ffmpeg) y al terminar se pasa a MP4 con el índice al principio. Devuelve (ok, mensaje)."""
    cmd = [ffmpeg or FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
           "-map", "0", "-c", "copy"]
    if dst.lower().endswith(".mp4"):
        cmd += ["-movflags", "+faststart"]
    cmd.append(dst)
    log.info("remux: %s", subprocess.list2cmdline(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=CREATE_NO_WINDOW, timeout=900,
                           stdin=subprocess.DEVNULL)
    except Exception as e:
        log.error("remux fallo: %r", e)
        return False, str(e)
    ok = r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0
    log.info("remux: rc=%s ok=%s %s", r.returncode, ok, (r.stderr or "")[-300:])
    if ok:
        try:
            os.remove(src)
        except Exception:
            pass
    return ok, (r.stderr or "")[-300:]


# =====================================================================
#  Cámara virtual (para videollamadas): ffmpeg -> socket local -> pyvirtualcam -> cámara de OBS
# =====================================================================
VCAM_SIZES = (("1280×720  (recomendado)", (1280, 720)), ("1920×1080", (1920, 1080)),
              ("854×480", (854, 480)))
# formatos que se prueban, en orden: (nombre en pyvirtualcam, pix_fmt de ffmpeg, bytes por píxel).
# RGB es el de por defecto de pyvirtualcam y el que admite el backend de OBS; RGBA lo rechaza
# con «Unsupported image format», así que va el último (Unity Capture sí lo admite).
VCAM_FORMATS = (("RGB", "rgb24", 3), ("BGR", "bgr24", 3), ("RGBA", "rgba", 4))
VCAM_INSTALL_HELP = ("Hace falta OBS Studio instalado (gratis, obsproject.com): se usa su "
                     "cámara virtual, no hay que abrir OBS. Si ya lo tienes y falla, cierra la "
                     "cámara virtual de OBS si la tenías iniciada (solo puede usarla un programa) "
                     "y, si no aparece, ejecuta como administrador "
                     "«obs-studio\\data\\obs-plugins\\win-dshow\\virtualcam-install.bat».")


# ---- (pack 65) Si falta la cámara virtual de OBS, se ofrece ponerla (en vez de solo decirlo) ----
OBS_WINGET_ID = "OBSProject.OBSStudio"
OBS_DOWNLOAD_URL = "https://obsproject.com/download"


def vcam_missing_error(err):
    """¿Ese error de pyvirtualcam es «no hay cámara virtual» (OBS sin instalar, o su cámara sin
    registrar), y no otra cosa (en uso, formato...)?"""
    t = str(err).lower()
    return ("not found" in t or "no camera registered" in t or "did you install" in t) and \
        "in use" not in t


def obs_install_dir():
    """La carpeta de OBS Studio en este PC (Windows), o None."""
    if sys.platform != "win32":
        return None
    cands = []
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0)):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\OBS Studio", 0, winreg.KEY_READ | view) as k:
                        v, _t = winreg.QueryValueEx(k, "")
                        if v:
                            cands.append(v)
                except OSError:
                    pass
    except ImportError:
        pass
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if os.environ.get(env):
            cands.append(os.path.join(os.environ[env], "obs-studio"))
    for c in cands:
        if os.path.isfile(os.path.join(c, "bin", "64bit", "obs64.exe")):
            return c
    return None


def obs_vcam_register_cmd(obs_dir):
    """(programa, parámetros, carpeta) para registrar la cámara virtual de OBS (como
    administrador): su «virtualcam-install.bat» o, si no está, regsvr32 de sus DLL. None si no
    hay nada que ejecutar."""
    d = os.path.join(obs_dir, "data", "obs-plugins", "win-dshow")
    bat = os.path.join(d, "virtualcam-install.bat")
    if os.path.isfile(bat):
        return bat, "", d
    dlls = [os.path.join(d, n) for n in ("obs-virtualcam-module64.dll", "obs-virtualcam-module32.dll")
            if os.path.isfile(os.path.join(d, n))]
    if dlls:
        return "cmd.exe", "/c " + " & ".join('regsvr32 /s "{0}"'.format(x) for x in dlls), d
    return None


def winget_exe():
    w = shutil.which("winget")
    if w:
        return w
    la = os.environ.get("LOCALAPPDATA")
    if la and os.path.isfile(os.path.join(la, "Microsoft", "WindowsApps", "winget.exe")):
        return os.path.join(la, "Microsoft", "WindowsApps", "winget.exe")
    return None


def run_elevated_wait(path, params="", cwd=None, timeout=300):
    """Ejecuta como administrador (Windows enseña su ventana de permiso) y espera a que acabe.
    (True, código de salida) o (False, por qué)."""
    if sys.platform != "win32":
        return False, "solo en Windows"
    try:
        import ctypes
        from ctypes import wintypes

        class SEI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong),
                        ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                        ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                        ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                        ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                        ("hProcess", wintypes.HANDLE)]
        sei = SEI()
        sei.cbSize = ctypes.sizeof(sei)
        sei.fMask = 0x40                              # SEE_MASK_NOCLOSEPROCESS
        sei.lpVerb, sei.lpFile, sei.lpParameters = "runas", path, params or None
        sei.lpDirectory, sei.nShow = cwd, 0
        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
            return False, "no se dio permiso (o no se pudo ejecutar)"
        if not sei.hProcess:
            return True, 0
        ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, int(timeout * 1000))
        code = wintypes.DWORD()
        ctypes.windll.kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(sei.hProcess)
        return True, int(code.value)
    except Exception as e:
        return False, repr(e)


def winget_install_obs(timeout=1800):
    """Instala OBS Studio con winget (Windows pide permiso). (True, texto) o (False, por qué)."""
    w = winget_exe()
    if not w:
        return False, "winget no está en este Windows"
    try:
        r = subprocess.run([w, "install", "-e", "--id", OBS_WINGET_ID, "--silent",
                            "--accept-package-agreements", "--accept-source-agreements"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
        # 0: instalado; 0x8A150061: ya estaba; 0x8A15002B: ya estaba y al día (Windows puede
        # dar el código con o sin signo)
        codes = (0x8A150061, 0x8A15002B)
        ok = r.returncode == 0 or r.returncode in codes or (r.returncode + (1 << 32)) in codes
        return ok, out.strip()[-600:]
    except Exception as e:
        return False, repr(e)


def vcam_size_label(size):
    for lab, s in VCAM_SIZES:
        if tuple(s) == tuple(size):
            return lab
    return VCAM_SIZES[0][0]


def vcam_size_value(label):
    for lab, s in VCAM_SIZES:
        if lab == label:
            return s
    return VCAM_SIZES[0][1]


def load_pyvirtualcam():
    """El módulo pyvirtualcam o None (no instalado / sin su parte nativa)."""
    try:
        import pyvirtualcam
        return pyvirtualcam
    except Exception as e:
        log.info("pyvirtualcam no disponible: %r", e)
        return None


class VirtualCam:
    """Recibe de ffmpeg fotogramas RGB por un socket local y los envía a la cámara virtual.
    Tres hilos como mucho: aceptar la conexión, leer (SIEMPRE vacía el socket, para que ffmpeg
    nunca se bloquee y arrastre la grabación) y enviar (solo el último fotograma; si va lento
    se descartan los anteriores). La cámara virtual se queda abierta aunque ffmpeg se reinicie."""

    def __init__(self, module=None):
        self._module = module                 # pyvirtualcam (o un sustituto en las pruebas)
        self.cam = None
        self.w = self.h = 0
        self.fps = 30
        self.pix, self.bpp = "rgb24", 3        # formato que se pide a ffmpeg (según lo que acepte el backend)
        self.device = ""
        self.sent = self.dropped = self.received = 0
        self.errors = 0
        self._gen = 0
        self._srv = None
        self._latest = None
        self._lk = threading.Lock()
        self._ev = threading.Event()
        self._closed = False
        self._sender = None

    @property
    def active(self):
        return self.cam is not None

    def open(self, w, h, fps=30):
        """Abre la cámara virtual (w×h fijo). Lanza RuntimeError con un texto claro si no se puede."""
        self.release()
        mod = self._module or load_pyvirtualcam()
        if mod is None:
            raise ImportError("pyvirtualcam")
        cam, first = None, None
        for name, pix, bpp in VCAM_FORMATS:
            fmt = getattr(mod.PixelFormat, name, None)
            if fmt is None:
                continue
            try:
                cam = mod.Camera(int(w), int(h), float(fps), fmt=fmt)
            except Exception as e:
                log.warning("cámara virtual: formato %s rechazado: %s", name, e)
                first = first or e
                continue
            self.pix, self.bpp = pix, bpp
            break
        if cam is None:
            raise RuntimeError(str(first or "sin formato de imagen compatible"))
        self.cam, self.w, self.h, self.fps = cam, int(w), int(h), int(fps)
        self.device = str(getattr(cam, "device", "") or "")
        self.sent = self.dropped = self.received = self.errors = 0
        self._closed = False
        self._latest = None
        self._ev.clear()
        self._sender = threading.Thread(target=self._send_loop, args=(cam,), daemon=True)
        self._sender.start()
        log.info("cámara virtual abierta: %s %dx%d @%d (%s)", self.device, self.w, self.h, self.fps, self.pix)

    def arm(self):
        """Prepara un socket de escucha para la próxima conexión de ffmpeg; devuelve su puerto."""
        self._drop_srv()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(0.4)
        self._srv = srv
        self._gen += 1
        threading.Thread(target=self._serve, args=(srv, self._gen), daemon=True).start()
        return srv.getsockname()[1]

    def _drop_srv(self):
        srv, self._srv = self._srv, None
        self._gen += 1                       # el hilo que esperaba conexión termina solo
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass

    def _serve(self, srv, gen):
        conn = None
        t_end = time.time() + 30
        while gen == self._gen and not self._closed and time.time() < t_end:
            try:
                conn, _a = srv.accept()
                break
            except socket.timeout:
                continue
            except OSError:
                break
        try:
            srv.close()
        except Exception:
            pass
        if conn is None:
            return
        conn.settimeout(None)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        log.info("cámara virtual: ffmpeg conectado")
        try:
            self._read(conn)
        finally:
            try:
                conn.close()
            except Exception:
                pass
            log.info("cámara virtual: ffmpeg desconectado (%d recibidos, %d enviados, %d descartados)",
                     self.received, self.sent, self.dropped)

    def _read(self, conn):
        w, h, bpp = self.w, self.h, self.bpp
        fb = w * h * bpp
        while not self._closed:
            buf = bytearray(fb)
            mv = memoryview(buf)
            pos = 0
            while pos < fb:
                try:
                    n = conn.recv_into(mv[pos:])
                except Exception:
                    return
                if not n:
                    return
                pos += n
            self.received += 1
            if self.cam is None:
                continue                       # cerrada: solo se vacía el socket
            arr = np.frombuffer(buf, np.uint8).reshape((h, w, bpp))
            with self._lk:
                if self._latest is not None:
                    self.dropped += 1          # el anterior no llegó a enviarse
                self._latest = arr
            self._ev.set()

    def _send_loop(self, cam):
        while not self._closed and self.cam is cam:
            if not self._ev.wait(0.5):
                continue
            self._ev.clear()
            with self._lk:
                arr, self._latest = self._latest, None
            if arr is None or arr.shape[0] != self.h or arr.shape[1] != self.w or arr.shape[2] != self.bpp:
                continue
            try:
                cam.send(arr)
                self.sent += 1
            except Exception:
                self.errors += 1
                if self.errors <= 3:
                    log.warning("cámara virtual: error al enviar:\n%s", traceback.format_exc())
                time.sleep(0.05)

    def release(self):
        """Cierra la cámara (los fotogramas que sigan llegando se descartan sin bloquear ffmpeg)."""
        cam, self.cam = self.cam, None
        self._ev.set()
        if cam is not None:
            t = self._sender
            if t is not None and t is not threading.current_thread():
                t.join(1.0)
            try:
                cam.close()
            except Exception:
                log.warning("cámara virtual: al cerrar: %r", sys.exc_info()[1])
            log.info("cámara virtual cerrada")

    def close(self):
        self._closed = True
        self._drop_srv()
        self.release()


# =====================================================================
#  Salida en red (ver el mosaico desde otro equipo/móvil de la misma wifi): ffmpeg -> socket
#  local (igual mecanismo que la cámara virtual) -> servidor HTTP MJPEG propio, no ffmpeg, para
#  que un visor que se cuelga o se desconecta nunca afecte a ffmpeg ni a la grabación.
# =====================================================================
# Tamaño MÁXIMO de la salida en red: se manda con la forma real del mosaico (ver ip_fit_size), lo
# más grande que quepa aquí -- nunca rellenando con negro hasta este formato (antes sí: un mosaico
# 4:3 llegaba a quien lo viera, o a otro cam-ui que lo usara como cámara de red, con bandas negras a
# los lados, y uno apaisado con bandas arriba y abajo).
IP_SIZES = (("hasta 640×360  (recomendado)", (640, 360)), ("hasta 960×540", (960, 540)),
           ("hasta 1280×720", (1280, 720)), ("hasta 1920×1080", (1920, 1080)))
# Fluidez de la salida en red: los mismos fps que el mosaico, con este tope (antes iba siempre a 10,
# para ahorrar wifi -- pero así otro cam-ui que la encadenara recibía un vídeo de 30 fps a 10).
IP_FPS = 30
IP_PORT_DEFAULT = 8554
CHAIN_CLOCK_PATH = "/camui/clock"     # reloj de este PC para otro cam-ui que lo encadene
# Medido con una grabación real de cam-ui: calidad 70 se parece al original un 0,84 (SSIM), 85 un
# 0,94 y 92 un 0,95 -- de 70 a 85 se gana mucho por un 58 % más de datos; de 85 a 92, casi nada
# por otro 45 %. Codificar apenas cuesta (1920×1800 a 92: 14 ms por fotograma en un núcleo lento).
IP_JPEG_QUALITY = 85

# ---- HLS para el botón nativo de Chromecast («En la red»): un segundo ffmpeg, aparte del
# MJPEG de siempre (que sigue igual), solo se enciende mientras alguien lo está viendo en una
# tele -- ver IpServer.hls_start()/_hls_stop()/hls_idle_check(). Sin sonido de verdad (como las
# cámaras de red): mezclar el micrófono de verdad metía riesgo de que ffmpeg se quedara colgado
# si alguna vez no llega sonido real. Pero SÍ lleva una pista de audio muda (silencio puro,
# generado por el propio ffmpeg con «anullsrc», sin depender de ningún micrófono) -- algunos
# receptores de Chromecast (sobre todo los más antiguos, como el de 1.ª generación) se quedan en
# blanco, sin avisar de ningún error, ante un HLS que no trae NINGUNA pista de audio.
HLS_SEGMENT_SECONDS = 2
HLS_LIST_SIZE = 6
HLS_BITRATE = "2500k"
HLS_IDLE_SECONDS = 25         # sin pedir ni un trozo en todo este tiempo -> se para solo


def ip_fit_size(W, H, box):
    """Tamaño real de la salida en red para un mosaico de W×H: la MISMA forma que el mosaico
    (sin barras negras añadidas), lo más grande que quepa en box=(ancho, alto) máximos, y nunca
    mayor que el propio mosaico. Pares (los pide el H.264 del Chromecast y el receptor)."""
    W, H = max(2, int(W)), max(2, int(H))
    bw, bh = max(2, int(box[0])), max(2, int(box[1]))
    s = min(1.0, bw / float(W), bh / float(H))
    w = max(2, min(bw - bw % 2, int(round(W * s / 2.0)) * 2))
    h = max(2, min(bh - bh % 2, int(round(H * s / 2.0)) * 2))
    return w, h


def ip_size_label(size):
    for lab, s in IP_SIZES:
        if tuple(s) == tuple(size):
            return lab
    return IP_SIZES[0][0]


def ip_size_value(label):
    for lab, s in IP_SIZES:
        if lab == label:
            return s
    return IP_SIZES[0][1]


def _local_ips():
    """IPs de este equipo en la(s) red(es) local(es) (las que verían otros dispositivos de la
    misma wifi). La primera es la mejor suposición; puede haber más de una tarjeta de red."""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))           # no llega a enviar nada: solo elige la ruta/tarjeta
            ips.append(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    return ips


_LOCAL_IPS_C = [0.0, []]


def _local_ips_cached(max_age=30.0):
    """_local_ips(), recordada unos segundos (se mira cada segundo: ver CamApp._lan_sync)."""
    if time.time() - _LOCAL_IPS_C[0] > max_age:
        _LOCAL_IPS_C[:] = [time.time(), _local_ips()]
    return _LOCAL_IPS_C[1]


def _find_vlc():
    """Ruta a vlc(.exe) si está instalado (PATH, o las rutas típicas de instalación en Windows
    cuando no se añadió al PATH); None si no se encuentra. Se usa para el botón «Abrir en VLC»
    de «En la red»: VLC decodifica MJPEG de toda la vida y, desde su propio menú Reproducción ->
    Renderizador, ya sabe enviarlo a un Chromecast sin que cam-ui tenga que programar nada de
    eso (comprobado con un flujo MJPEG real de cam-ui: VLC decodifica cada fotograma JPEG tal
    cual)."""
    exe = shutil.which("vlc") or shutil.which("vlc.exe")
    if exe:
        return exe
    if os.name == "nt":
        for env_var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            base = os.environ.get(env_var)
            if not base:
                continue
            p = os.path.join(base, "VideoLAN", "VLC", "vlc.exe")
            if os.path.isfile(p):
                return p
    return None


_VIEWER_HTML = """<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__CAM_UI_LABEL__</title>
<style>
html,body{margin:0;height:100%;background:#000;color:#ddd;font-family:system-ui,sans-serif;overflow:hidden}
/* 100vh en el móvil cuenta el hueco de la barra del navegador aunque esté oculta en ese
   momento -- la barra de abajo (#bar), pegada al fondo de #stage, quedaba por debajo de lo
   que se ve de verdad. 100dvh (el alto real visible) corrige eso; vh se deja antes como
   repuesto para un navegador que no conozca dvh todavía. */
#stage{position:relative;width:100%;height:100vh;height:100dvh;display:flex;align-items:center;
       justify-content:center;background:#000}
#v{width:100%;height:100%;object-fit:contain}
#bar{position:absolute;left:0;right:0;bottom:0;display:flex;flex-wrap:wrap;gap:10px;
     justify-content:center;padding:12px;padding-bottom:calc(12px + env(safe-area-inset-bottom));
     background:linear-gradient(transparent,rgba(0,0,0,.65))}
button{background:#2b2f36;color:#eee;border:1px solid #4a4f58;border-radius:7px;
       padding:9px 16px;font-size:15px;cursor:pointer}
button:active{background:#3a3f48}
button:disabled{opacity:.6}
#mute{display:none;padding:9px 12px}
#vol{display:none;width:90px;vertical-align:middle;accent-color:#6aa0ff}
#casthelp{display:none;position:absolute;left:50%;bottom:64px;transform:translateX(-50%);
  max-width:320px;background:#20242b;border:1px solid #4a4f58;border-radius:8px;
  padding:10px 14px;font-size:13px;line-height:1.45;color:#ddd;text-align:left;z-index:2}
#casthelp.show{display:block}
#casterr{display:none;position:absolute;left:50%;bottom:64px;transform:translateX(-50%);
  max-width:320px;background:#4a1f24;border:1px solid #8a3038;border-radius:8px;
  padding:10px 14px;font-size:13px;line-height:1.45;color:#ffd9dc;text-align:left;z-index:3}
#casterr.show{display:block}
google-cast-launcher{display:none;width:34px;height:34px;vertical-align:middle;cursor:pointer;
  --connected-color:#6aa0ff;--disconnected-color:#eee}
</style></head>
<body>
<div id="stage">
  <img id="v" src="/stream.mjpg" alt="cam-ui">
  <div id="bar">
    <button id="snd">&#128266; Activar sonido</button>
    <button id="mute">&#128266;</button>
    <input id="vol" type="range" min="0" max="1" step="0.05" value="1">
    <button id="full">&#10021; Pantalla completa</button>
    <button id="castBtn">&#128250; Chromecast</button>
    <google-cast-launcher id="castLauncher"></google-cast-launcher>
    <button id="addcam">&#128241; A&ntilde;adir c&aacute;mara del m&oacute;vil</button>
  </div>
  <div id="casthelp">Usa el icono <b>&laquo;Convertir en Chromecast&raquo;</b> de tu propio
    navegador &mdash; cam-ui no necesita nada más, le pasa esta misma pantalla. Lo traen
    Chrome y Edge, en el men&uacute; &#8942; (en el PC, dentro de «Guardar y compartir»).
    <b>Muchos navegadores NO lo traen</b> &mdash; Firefox, Safari, y tambi&eacute;n el propio
    de algunos m&oacute;viles (como el de Xiaomi/MIUI). Si el tuyo no lo tiene: abre esta
    misma direcci&oacute;n con Chrome, o hazlo desde el PC con cam-ui (&laquo;Abrir en
    VLC&raquo; &rarr; Renderizador).</div>
  <div id="casterr"></div>
</div>
<audio id="a" src="/audio.mp3" preload="none"></audio>
<script>
var a = document.getElementById("a"), snd = document.getElementById("snd");
var mute = document.getElementById("mute"), vol = document.getElementById("vol");
function setMuteIcon() {
  mute.innerHTML = (a.muted || a.volume === 0) ? "&#128263;" : "&#128266;";
}
snd.onclick = function () {
  a.play().then(function () {
    snd.style.display = "none";
    // "" no basta: #mute/#vol se ocultan por una regla de la hoja de estilos (#mute{display:
    // none}), no por un estilo en línea, así que vaciar el estilo en línea no la quita -- hace
    // falta un valor de verdad que pese más (comprobado con un navegador real, ver el mismo
    // arreglo en el botón «Añadir cámara del móvil» de más abajo)
    mute.style.display = "inline-block";
    vol.style.display = "inline-block";
    setMuteIcon();
  }).catch(function () {
    snd.textContent = "\\u26A0 Sin sonido (reinicia la pagina)";
  });
};
mute.onclick = function () {
  a.muted = !a.muted;
  setMuteIcon();
};
vol.oninput = function () {
  a.volume = parseFloat(vol.value);
  if (a.volume > 0 && a.muted) { a.muted = false; }
  setMuteIcon();
};
var stage = document.getElementById("stage"), full = document.getElementById("full");
function inFs() { return !!(document.fullscreenElement || document.webkitFullscreenElement); }
full.onclick = function () {
  if (inFs()) {
    (document.exitFullscreen || document.webkitExitFullscreen).call(document);
  } else {
    (stage.requestFullscreen || stage.webkitRequestFullscreen).call(stage);
  }
};
document.addEventListener("fullscreenchange", function () {
  full.textContent = inFs() ? "\\u2715 Salir de pantalla completa" : "\\u2721 Pantalla completa";
});
document.addEventListener("webkitfullscreenchange", function () {
  full.textContent = inFs() ? "\\u2715 Salir de pantalla completa" : "\\u2721 Pantalla completa";
});
var castBtn = document.getElementById("castBtn"), casthelp = document.getElementById("casthelp");
castBtn.onclick = function (e) {
  e.stopPropagation();
  casthelp.classList.toggle("show");
};
document.addEventListener("click", function (e) {
  if (e.target !== castBtn && !casthelp.contains(e.target)) { casthelp.classList.remove("show"); }
});
// Si el navegador trae de verdad el SDK de Cast (Chrome/Edge con internet), se cambia el botón
// de ayuda de arriba por el icono nativo de Chromecast -- un clic, sin menús. Si no llega a
// cargar (sin internet, u otro navegador que no lo trae), se queda tal cual el botón de ayuda
// de siempre: no hace falta nada más para eso, es lo que ya había.
var castErr = document.getElementById("casterr");
function showCastErr(msg) {
  castErr.textContent = "Chromecast: " + msg;
  castErr.classList.add("show");
  casthelp.classList.remove("show");
}
document.addEventListener("click", function (e) {
  if (!castErr.contains(e.target)) { castErr.classList.remove("show"); }
});
// botón «Añadir cámara del móvil»: siempre a la vista -- si la función ya está encendida (ver
// _serve_page), lleva directo a la dirección de «/add»; si no, le pide al propio PC que se
// encienda sola (/addcam/start) y, en cuanto está lista, lleva igualmente a esa dirección --
// nunca hace falta ir antes a Ajustes a mano
var addcam = document.getElementById("addcam"), addCamUrl = "__PHONECAM_ADD_URL__";
var addcamLabel = addcam.textContent;
addcam.onclick = function () {
  if (addCamUrl) {
    location.href = addCamUrl;
    return;
  }
  addcam.disabled = true;
  addcam.textContent = "Encendiendo…";
  // la primera vez que se enciende en todo el PC (o si cambió de red) hace falta generar un
  // certificado propio nuevo, y eso sí puede tardar unos segundos de verdad -- si se alarga,
  // que el botón lo diga, en vez de parecer que se ha quedado colgado sin más
  var tardando = setTimeout(function () {
    addcam.textContent = "Encendiendo… (la primera vez puede tardar un poco)";
  }, 3000);
  fetch("/addcam/start", {method: "POST"}).then(function (r) {
    return r.json();
  }).then(function (data) {
    clearTimeout(tardando);
    if (!data || !data.url) { throw new Error("sin url"); }
    location.href = data.url;
  }).catch(function () {
    clearTimeout(tardando);
    addcam.disabled = false;
    addcam.textContent = "No se pudo encender. Reintentar";
    setTimeout(function () { addcam.textContent = addcamLabel; }, 3000);
  });
};
window["__onGCastApiAvailable"] = function (isAvailable) {
  if (!isAvailable || typeof cast === "undefined") { return; }
  try {
    var ctx = cast.framework.CastContext.getInstance();
    ctx.setOptions({
      receiverApplicationId: chrome.cast.media.DEFAULT_MEDIA_RECEIVER_APP_ID,
      autoJoinPolicy: chrome.cast.AutoJoinPolicy.ORIGIN_SCOPED
    });
    document.getElementById("castLauncher").style.display = "inline-block";
    castBtn.style.display = "none";
    ctx.addEventListener(cast.framework.CastContextEventType.SESSION_STATE_CHANGED,
      function (ev) {
        var st = ev.sessionState;
        if (st !== cast.framework.SessionState.SESSION_STARTED &&
            st !== cast.framework.SessionState.SESSION_RESUMED) {
          return;
        }
        var session = ctx.getCurrentSession();
        if (!session) { return; }
        var info = new chrome.cast.media.MediaInfo("__CAM_CAST_URL__", "application/x-mpegURL");
        info.streamType = chrome.cast.media.StreamType.LIVE;
        // para que la propia tele diga DE QUÉ PC es (si hay más de uno en la wifi, "En la red"
        // a secas no lo decía); location.hostname es el mismo que ya llevaba la propia dirección
        info.metadata = new chrome.cast.media.GenericMediaMetadata();
        info.metadata.title = "cam-ui@" + location.hostname;
        session.loadMedia(new chrome.cast.media.LoadRequest(info)).then(function () {
          // la tele aceptó la orden -- de todas formas, si falla DESPUÉS (p. ej. no consigue
          // reproducir ese formato), que no se quede callado sin más
          var media = session.getMediaSession();
          if (!media) { return; }
          media.addUpdateListener(function (isAlive) {
            if (!isAlive) { return; }
            if (media.playerState === chrome.cast.media.PlayerState.IDLE &&
                media.idleReason === chrome.cast.media.IdleReason.ERROR) {
              showCastErr("la tele no pudo reproducirlo (fallo al reproducir)");
            }
          });
        }).catch(function (err) {
          showCastErr("no se pudo empezar a reproducir (" + err + ")");
        });
      });
  } catch (e) {
    // sin SDK de verdad disponible pese a todo: se queda el botón de ayuda de siempre
  }
};
</script>
<script async src="https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1"></script>
</body></html>
""".encode("utf-8")


class _MjpegHandler(http.server.BaseHTTPRequestHandler):
    """Página sencilla (vídeo + sonido + pantalla completa) en «/», el vídeo en vivo como
    multipart/x-mixed-replace en «/stream.mjpg» (lo que entiende un navegador sin más) y, si hay
    micrófono, el sonido como MP3 en «/audio.mp3». Cada petición va en su propio hilo
    (ThreadingHTTPServer); un visor lento o colgado solo se queda sin fotogramas o sonido nuevos,
    nunca bloquea a los demás ni a ffmpeg."""

    def log_message(self, *_a):
        pass                                      # no ensuciar el registro con cada petición

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._serve_page()
        elif path == "/stream.mjpg":
            self._serve_video()
        elif path == "/audio.mp3":
            self._serve_audio()
        elif path == "/cast.m3u8":
            self._serve_hls_playlist()
        elif path.startswith("/cast/"):
            self._serve_hls_segment(path[len("/cast/"):])
        elif path == CHAIN_CLOCK_PATH:
            # el reloj de este PC, para que otro cam-ui que lo encadene calcule la diferencia
            # entre los dos (ver ChainClock); solo la hora, nada más de este equipo
            self._send_json(200, {"camui": 1, "t": time.time()})
        else:
            self._send_404()

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/addcam/start":
            self._addcam_start()
        else:
            try:
                self.send_response(404)
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    def _this_host(self):
        ips = _local_ips()
        host = ips[0] if ips else (self.server.server_address[0] or "127.0.0.1")
        return "127.0.0.1" if host in ("0.0.0.0", "") else host

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _addcam_start(self):
        """El propio botón «Añadir cámara del móvil» de esta página, cuando «Cámara del
        móvil» todavía no está encendida en el PC: en vez de decir «actívala a mano en
        Ajustes», pide aquí que se encienda ella sola. Este hilo (uno por petición, igual que
        el resto de _MjpegHandler) no puede tocar Tk directamente -- solo deja el aviso en
        phonecam_remote_q, que _tick() recoge en el hilo de Tk (mismo mecanismo que
        _phonecam_q/_phonecam_pair_q) -- y aquí se espera a que ese encendido termine para
        poder devolver ya mismo la dirección real de «/add» a la que el móvil debe ir. Casi
        siempre es instantáneo (solo abrir dos sockets), PERO la primera vez que se activa en
        todo el equipo (o si cambia la IP detectada) hace falta generar antes un certificado
        propio nuevo (clave RSA de verdad, ver _phonecam_ensure_cert) -- eso sí puede tardar
        unos segundos de verdad en un PC más lento, así que se le da un margen generoso antes
        de rendirse. El emparejamiento en sí sigue protegido igual que siempre: aunque
        cualquiera de la wifi pueda encenderla así, el QR para emparejarse solo aparece en la
        propia pantalla del PC (ver PhoneCamQrDialog), así que sigue haciendo falta estar
        delante de ella para leerlo."""
        owner = self.server.owner
        q = getattr(owner, "phonecam_remote_q", None)
        phonecam = getattr(owner, "phonecam", None)
        if q is None or phonecam is None:
            self._send_json(503, {"error": "No disponible."})
            return
        if not phonecam.active:
            q.append(True)
        deadline = time.time() + 15.0
        while not phonecam.active and time.time() < deadline:
            time.sleep(0.05)
        if not phonecam.active:
            self._send_json(503, {"error": "No se pudo encender la cámara del móvil."})
            return
        url = _https_url(self._this_host(), phonecam.port, _add_path())
        self._send_json(200, {"url": url})

    def _send_404(self):
        # antes esto no llevaba ni Content-Type ni cuerpo -- un navegador de móvil (Safari o
        # Chrome en iOS, p. ej. al escribir «/add» aquí por error, pensando en el puerto de la
        # cámara del móvil y no en este) no sabe qué hacer con eso y ofrece «descargar» un
        # archivo vacío con un nombre inventado, en vez de avisar sin más de que esa dirección
        # no existe -- de ahí este HTML mínimo, con enlace de vuelta a «/».
        label = "cam-ui@{0}".format(self._this_host())
        body = ("<!doctype html><html><head><meta charset=\"utf-8\">"
                "<title>cam-ui</title></head><body style=\"background:#000;color:#ddd;"
                "font-family:system-ui,sans-serif;text-align:center;padding:18vh 16px\">"
                "<p>Esta dirección no existe aquí.</p>"
                "<p><a href=\"/\" style=\"color:#6aa0ff\">Ir a «{0}»</a></p>"
                "</body></html>").format(label).encode("utf-8")
        try:
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_OPTIONS(self):
        # El propio Chromecast (su receptor «de serie») es quien pide /cast.m3u8 y /cast/*.ts
        # directamente -- no pasa por el navegador del visor -- y por eso cuentan como petición
        # «de otro origen» (CORS) a ojos de Google: sin estas cabeceras, la tele puede llegar a
        # aceptar la orden de reproducir y aun así quedarse sin imagen ni sonido, sin avisar de
        # ningún error, porque el propio receptor no consigue bajarse ni la lista ni los trozos.
        path = self.path.split("?", 1)[0]
        try:
            if path == "/cast.m3u8" or path.startswith("/cast/"):
                self.send_response(204)
                self._send_cors_headers()
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()
        except Exception:
            pass

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")

    def _serve_page(self):
        try:
            owner = self.server.owner
            host = self._this_host()
            cast_url = "http://{0}:{1}/cast.m3u8".format(host, owner.port)
            # un nombre que de verdad dice QUÉ PC es (si hay más de uno en la wifi, "en la red"
            # a secas no distingue nada) -- se usa aquí (título de la pestaña) y en la propia tele
            # al enviar a Chromecast (ver __onGCastApiAvailable, con location.hostname)
            label = "cam-ui@{0}".format(host)
            # el botón «Añadir cámara del móvil» solo trae aquí la dirección final si esa función
            # ya está encendida; si no, se deja vacío y es el propio botón, al pulsarlo, quien
            # pide por su cuenta que se encienda sola (ver /addcam/start, _addcam_start) en vez
            # de decir que hay que ir antes a Ajustes a mano
            phonecam = getattr(owner, "phonecam", None)
            add_url = (_https_url(host, phonecam.port, _add_path())
                       if phonecam is not None and phonecam.active else "")
            body = (_VIEWER_HTML.replace(b"__CAM_UI_LABEL__", label.encode("utf-8"))
                                 .replace(b"__CAM_CAST_URL__", cast_url.encode("utf-8"))
                                 .replace(b"__PHONECAM_ADD_URL__", add_url.encode("utf-8")))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache, private")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_hls_playlist(self):
        """El botón nativo de Chromecast manda al propio Chromecast a pedir esto directamente
        (no pasa por el navegador) -- si nadie lo había pedido antes, arranca aquí mismo el
        ffmpeg de HLS y espera un poco a que haya trozos de verdad antes de contestar."""
        owner = self.server.owner
        if not owner.hls_start():
            try:
                self.send_response(503)
                self.send_header("Retry-After", "2")
                self._send_cors_headers()
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            return
        owner._hls_ready_ev.wait(10)
        owner.hls_touch()
        d = owner._hls_dir
        play_path = d and os.path.join(d, "cast.m3u8")
        try:
            if not play_path or not os.path.isfile(play_path):
                self.send_response(503)
                self.send_header("Retry-After", "2")
                self._send_cors_headers()
                self.end_headers()
                return
            with open(play_path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            # El propio Chromecast pide esto directamente (CORS) -- ver do_OPTIONS más arriba
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_hls_segment(self, name):
        owner = self.server.owner
        owner.hls_touch()
        d = owner._hls_dir
        if not d or not name or "/" in name or "\\" in name or ".." in name:
            try:
                self.send_response(404)
                self._send_cors_headers()
                self.end_headers()
            except Exception:
                pass
            return
        try:
            with open(os.path.join(d, name), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            # El propio Chromecast pide esto directamente (CORS) -- ver do_OPTIONS más arriba
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(body)
        except FileNotFoundError:
            try:
                self.send_response(404)
                self._send_cors_headers()
                self.end_headers()
            except Exception:
                pass
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_video(self):
        owner = self.server.owner
        boundary = "camui"
        try:
            self.send_response(200)
            self.send_header("Age", "0")
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=" + boundary)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        owner._client_delta(1)
        last = None
        try:
            while not owner._closed:
                with owner._lk:
                    frame, gen, ft = owner._jpeg, owner._jgen, owner._jpeg_t
                if frame is None or gen == last:
                    with owner._jcond:          # se despierta en cuanto haya uno nuevo
                        owner._jcond.wait_for(lambda: owner._jgen != last or owner._closed, 0.5)
                    continue
                last = gen
                self.wfile.write(b"--" + boundary.encode() + b"\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n")
                # hora de este PC a la que salió de su ffmpeg: con ella otro cam-ui que lo
                # encadene lo alinea con sus propias cámaras (ver ChainClock); el resto la ignora
                self.wfile.write(("X-Camui-T: {0:.6f}\r\n".format(ft)).encode())
                lag = owner.content_lag
                if lag is not None:
                    # con el concentrador se sabe cuánto antes se captó lo que se ve: el cam-ui
                    # que encadene esta salida lo usa para alinearla (ver _NetSource)
                    self.wfile.write(("X-Camui-Lag: {0:.4f}\r\n".format(lag)).encode())
                self.wfile.write(("Content-Length: " + str(len(frame)) + "\r\n\r\n").encode())
                self.wfile.write(frame)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            pass
        finally:
            owner._client_delta(-1)

    def _serve_audio(self):
        """Reenvía tal cual los bytes MP3 que manda ffmpeg (nuestro servidor no los toca ni los
        decodifica): cada visor tiene su propia cola pequeña, así que uno lento o colgado se
        queda sin trozos de sonido sin afectar a los demás ni a ffmpeg."""
        owner = self.server.owner
        q = queue.Queue(maxsize=200)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Cache-Control", "no-cache, private")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        owner._aclient_add(q)
        try:
            while not owner._closed:
                try:
                    chunk = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if chunk:
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            pass
        finally:
            owner._aclient_remove(q)


class _MjpegHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ---- Direcciones sin número de puerto (pack 39): «http://ender-rog.local/» en vez de
# «http://ender-rog.local:8554/», «https://…/movil» en vez de «https://…:8555/add»,
# «http://…/certificado» en vez de un puerto que cambiaba cada vez. Los navegadores solo omiten
# el número con los puertos estándar (80 para http, 443 para https), así que FrontDoor escucha en
# ellos y pasa cada conexión, tal cual, al servidor de siempre que le toca: por http, según la
# dirección pedida (/certificado → el del certificado; lo demás → «En la red»); por https, todo a
# «Cámara del móvil» (sin descifrar nada: su certificado es el mismo de siempre). Los puertos de
# siempre siguen funcionando igual (otros PCs encadenados, enlaces guardados). Si 80 o 443 ya
# los usa otro programa de este PC, esa parte no se enciende y todo sigue con su número.
FRONT_HTTP_PORT = 80
FRONT_HTTPS_PORT = 443


class FrontDoor:
    def __init__(self, http_port=FRONT_HTTP_PORT, https_port=FRONT_HTTPS_PORT):
        self.http_port, self.https_port = http_port, https_port
        self.http_ok = self.https_ok = False
        self.http_route = None        # f(ruta) -> puerto local del servidor que la atiende, o None
        self.https_target = None      # f() -> puerto local de «Cámara del móvil», o None
        self._socks = []
        self._closed = False

    def start(self):
        self._closed = False
        for port, kind in ((self.http_port, "http"), (self.https_port, "https")):
            if not port or getattr(self, kind + "_ok"):
                continue
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("0.0.0.0", port))
                s.listen(64)
            except OSError as e:
                s.close()
                log.info("direcciones sin puerto: el %d (%s) no está libre (%r); se sigue con "
                         "los números de siempre", port, kind, e)
                continue
            self._socks.append(s)
            setattr(self, kind + "_ok", True)
            threading.Thread(target=self._accept, args=(s, kind), daemon=True).start()
        log.info("direcciones sin puerto: http %s, https %s",
                 "sí ({0})".format(self.http_port) if self.http_ok else "no",
                 "sí ({0})".format(self.https_port) if self.https_ok else "no")

    def stop(self):
        self._closed = True
        for s in self._socks:
            try:
                s.close()
            except OSError:
                pass
        self._socks = []
        self.http_ok = self.https_ok = False

    def suffix(self, kind):
        """":puerto" si hace falta en la dirección (no es el estándar), o ""."""
        port = self.http_port if kind == "http" else self.https_port
        return "" if port == (80 if kind == "http" else 443) else ":{0}".format(port)

    def _accept(self, ls, kind):
        while not self._closed:
            try:
                c, _a = ls.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c, kind), daemon=True).start()

    def _handle(self, c, kind):
        head = b""
        try:
            if kind == "https":
                port = self.https_target() if self.https_target else None
            else:
                c.settimeout(10.0)
                while b"\r\n\r\n" not in head and len(head) < 16384:
                    d = c.recv(4096)
                    if not d:
                        break
                    head += d
                parts = head.split(b"\r\n", 1)[0].split(b" ")
                path = parts[1].decode("latin-1") if len(parts) >= 2 else "/"
                port = self.http_route(path) if self.http_route else None
                if port == "https" and self.https_ok:
                    # «ender-rog.local/movil» escrito a mano llega por http: se manda a https
                    m = re.search(rb"(?im)^host:\s*([^\r\n]+)", head)
                    host = m.group(1).decode("latin-1").strip() if m else ""
                    host = host[:host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
                    loc = "https://{0}{1}{2}".format(host, self.suffix("https"), path)
                    c.sendall(("HTTP/1.0 302 Found\r\nLocation: {0}\r\nContent-Length: 0\r\n"
                               "Connection: close\r\n\r\n").format(loc).encode("latin-1"))
                    port = None
                elif port == "https":
                    port = None
                elif port is None:
                    body = ("<!doctype html><meta charset='utf-8'><meta name='viewport' "
                            "content='width=device-width'><p style='font:16px sans-serif'>Esto "
                            "es cam-ui, pero esta parte está apagada ahora mismo en el PC.</p>"
                            ).encode("utf-8")
                    c.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: text/html; "
                              b"charset=utf-8\r\nContent-Length: " + str(len(body)).encode() +
                              b"\r\nConnection: close\r\n\r\n" + body)
            if port is None:
                c.close()
                return
            b = socket.create_connection(("127.0.0.1", port), timeout=5.0)
            c.settimeout(None)
            b.settimeout(None)
            if head:
                b.sendall(head)
        except OSError:
            try:
                c.close()
            except OSError:
                pass
            return
        _pipe_both(c, b)


def _pipe_both(a, b):
    """Copia a<->b hasta que los dos lados terminen (o, cuando uno termina, el otro tarda >10 s)."""
    done = threading.Event()

    def one(src, dst):
        try:
            while True:
                d = src.recv(65536)
                if not d:
                    break
                dst.sendall(d)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            done.set()

    t = threading.Thread(target=one, args=(b, a), daemon=True)
    t.start()
    t2 = threading.Thread(target=one, args=(a, b), daemon=True)
    t2.start()
    done.wait()
    t.join(10.0)
    t2.join(10.0)
    for s_ in (a, b):
        try:
            s_.close()
        except OSError:
            pass


FRONT = FrontDoor()                   # lo arranca CamApp; sin arrancar, todo lleva su número


def _http_url(host, port, path="/"):
    if FRONT.http_ok:
        return "http://{0}{1}{2}".format(host, FRONT.suffix("http"), path)
    return "http://{0}:{1}{2}".format(host, port, path)


def _https_url(host, port, path):
    if FRONT.https_ok:
        return "https://{0}{1}{2}".format(host, FRONT.suffix("https"), path)
    return "https://{0}:{1}{2}".format(host, port, path)


def _add_path():
    """La página para añadir un móvil: «/movil» sin número de puerto; «/add» con él (las dos
    valen siempre)."""
    return "/movil" if FRONT.https_ok else "/add"


def _host_local():
    """«nombre-del-pc.local»: el nombre que iPhone/iPad (y muchos otros) resuelven solos."""
    name = re.sub(r"[^a-z0-9\-]", "", (socket.gethostname() or "").split(".")[0].lower())
    return (name + ".local") if name else ""


# ---- Los otros cam-ui de la misma red (pack 61): cada cam-ui con «En la red» encendida se anuncia
# cada LAN_EVERY s por UDP (difusión a toda la red local, en LAN_PORT) con su nombre y el puerto de
# «En la red»; todos escuchan ahí, y los que oyen aparecen solos en la lista de cámaras (sin
# marcar), como si se hubieran añadido a mano con su dirección. Solo el nombre y el puerto: nada
# más de este equipo. Windows puede preguntar si se deja a Python usar la red (redes privadas: sí).
LAN_PORT = 8557
LAN_EVERY = 2.0
LAN_FORGET = 9.0                       # sin oír a uno en este tiempo, se da por ido


class LanFinder:
    """Anuncia este cam-ui (si offer: «En la red» encendida) y oye a los demás (ver LAN_PORT).
    peers(): [{"id", "name", "ip", "port"}] de los oídos hace menos de LAN_FORGET s."""

    def __init__(self, port=LAN_PORT, targets=None):
        self.port = int(port)
        self.id = secrets.token_hex(6)
        self.name = (socket.gethostname() or "PC").split(".")[0][:40]
        self.offer = None               # puerto de «En la red» que se anuncia (None: nada)
        self.targets = targets          # a dónde se manda (None: difusión, ver _targets)
        self._peers = {}
        self._lk = threading.Lock()
        self._stop = threading.Event()
        self._sock = None
        self.listening = False

    def start(self):
        s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s_.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s_.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s_.bind(("", self.port))
            self.listening = True
        except OSError as e:
            log.warning("buscar otros cam-ui en la red: no se puede escuchar en el puerto UDP %d "
                        "(%s); este PC se anuncia igual, pero no verá a los demás", self.port, e)
        s_.settimeout(0.5)
        self._sock = s_
        if self.listening:
            threading.Thread(target=self._recv, daemon=True).start()
        threading.Thread(target=self._beacon, daemon=True).start()
        self._send({"camui": 1, "id": self.id, "q": 1})       # ¿quién hay? (contestan ya)

    def stop(self):
        self._stop.set()
        s_, self._sock = self._sock, None
        if s_ is not None:
            try:
                s_.close()
            except OSError:
                pass

    def _targets(self):
        if self.targets is not None:
            return list(self.targets)
        out = [("255.255.255.255", self.port)]
        for ip in _local_ips_cached():   # y la de cada red de este PC (Windows solo usa una tarjeta
            p_ = ip.split(".")           # para 255.255.255.255)
            if len(p_) == 4 and not ip.startswith("127."):
                out.append((".".join(p_[:3] + ["255"]), self.port))
        return out

    def _msg(self):
        return {"camui": 1, "id": self.id, "name": self.name, "port": int(self.offer),
                "pack": APP_PACK}

    def _send(self, msg, to=None):
        s_ = self._sock
        if s_ is None:
            return
        data = json.dumps(msg).encode("utf-8")
        for t in ([to] if to else self._targets()):
            try:
                s_.sendto(data, t)
            except OSError:
                pass

    def _beacon(self):
        while not self._stop.is_set():
            if self.offer:
                self._send(self._msg())
            if self._stop.wait(LAN_EVERY):
                return

    def _recv(self):
        while not self._stop.is_set():
            s_ = self._sock
            if s_ is None:
                return
            try:
                data, addr = s_.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.wait(0.5):
                    return
                continue
            try:
                m = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(m, dict) or m.get("camui") != 1 or m.get("id") == self.id:
                continue
            if m.get("q"):
                if self.offer:
                    self._send(self._msg())           # alguien acaba de llegar: que nos vea ya
                continue
            try:
                port = int(m.get("port"))
            except (TypeError, ValueError):
                continue
            if not 0 < port < 65536:
                continue
            name = re.sub(r"[\x00-\x1f<>\"]", "", str(m.get("name") or "PC"))[:40] or "PC"
            with self._lk:
                new = m["id"] not in self._peers
                self._peers[str(m["id"])] = {"id": str(m["id"]), "name": name, "ip": addr[0],
                                            "port": port, "t": time.time()}
            if new:
                log.info("en la red: hay otro cam-ui, «%s» (%s:%d)", name, addr[0], port)

    def peers(self):
        now = time.time()
        with self._lk:
            for k in [k for k, v in self._peers.items() if now - v["t"] > LAN_FORGET]:
                del self._peers[k]
            return [dict(v) for v in self._peers.values()]


class IpServer:
    """Recibe de ffmpeg fotogramas RGB por un socket local (igual mecanismo que la cámara
    virtual) y los ofrece como MJPEG por HTTP a cualquier navegador de la misma red. El servidor
    HTTP es propio, no ffmpeg: un visor que se cuelga o se desconecta no afecta ni a ffmpeg ni a
    la grabación, solo se queda sin imagen ese visor. El servidor HTTP se mantiene entre
    reinicios de ffmpeg (p. ej. al empezar/parar una grabación), igual que la cámara virtual."""

    def __init__(self):
        self.w = self.h = 0
        self.fps = IP_FPS
        self.pix, self.bpp = "rgb24", 3
        self.port = IP_PORT_DEFAULT
        self.sent = self.dropped = self.received = 0
        self.errors = 0
        self.clients = 0
        self._gen = 0
        self._srv = None
        self._http = None
        self._encoder = None
        self._latest = None
        self._lk = threading.Lock()
        self._ev = threading.Event()
        self._jpeg = None
        self._jpeg_t = 0.0            # hora de este PC a la que ese fotograma salió de ffmpeg
        self._latest_t = 0.0
        self.content_lag = None       # antigüedad (s) de lo que se ve en él, si se sabe (X-Camui-Lag)
        self.content_t0 = None        # con el concentrador: hora del fotograma 0 de cada conexión
        self.content_fps = None       # ... y su ritmo (ver _read)
        self._jgen = 0
        # avisa al instante a quien lo esté viendo de que hay un JPEG nuevo (antes cada visor
        # miraba cada 40 ms: con 30 fps solo llegaban ~22, a saltos, y a 10 fps a trompicones)
        self._jcond = threading.Condition()
        self._closed = False
        self.phonecam = None         # PhoneCamHub, si CamApp lo enlaza (ver CamApp.__init__) --
                                      # para el botón «Añadir cámara del móvil» de esta página
        self.phonecam_remote_q = None   # cola para encenderla sola al pulsar ese botón sin
                                         # tenerla ya encendida (ver _MjpegHandler._addcam_start)
        # ---- sonido (opcional: solo si hay micrófono en el plan) --------------------------
        self.aport = 0
        self.a_received = self.a_dropped = 0
        self._agen = 0
        self._asrv = None
        self._aclients = []
        self._aclients_lk = threading.Lock()
        # ---- HLS para Chromecast nativo (aparte del MJPEG de siempre; ver constantes HLS_*) --
        self._hls_lock = threading.Lock()
        self._hls_proc = None
        self._hls_dir = None
        self._hls_q = None
        self._hls_gen = 0
        self._hls_ready_ev = threading.Event()
        self._hls_last_req = 0.0

    @property
    def active(self):
        return self._http is not None

    def open(self, w, h, fps=IP_FPS, port=IP_PORT_DEFAULT):
        """Abre el servidor HTTP (w×h fijo). Lanza OSError (puerto ocupado) u otra excepción con
        un texto claro si no se puede."""
        self.release()
        http_srv = _MjpegHTTPServer(("0.0.0.0", int(port)), _MjpegHandler)
        http_srv.owner = self
        self.w, self.h, self.fps, self.port = int(w), int(h), int(fps), int(port)
        self.box = (self.w, self.h)   # el máximo elegido; w/h es lo que de verdad llega (ver arm)
        self.sent = self.dropped = self.received = self.errors = self.clients = 0
        self.a_received = self.a_dropped = 0
        self._closed = False
        self._latest = None
        self._jpeg, self._jgen = None, 0
        self._ev.clear()
        self._http = http_srv
        threading.Thread(target=http_srv.serve_forever, daemon=True).start()
        self._encoder = threading.Thread(target=self._encode_loop, daemon=True)
        self._encoder.start()
        log.info("salida en red abierta: puerto %d, %dx%d @%d", self.port, self.w, self.h, self.fps)

    def arm(self, w=None, h=None, fps=None):
        """Prepara un socket de escucha para la próxima conexión de ffmpeg; devuelve su puerto.
        w, h: tamaño de los fotogramas que mandará ESE ffmpeg (la forma real del mosaico, ver
        ip_fit_size); fps: los suyos (los del mosaico, con tope IP_FPS) -- pueden cambiar de un
        arranque a otro. Si cambian con el HLS de Chromecast en marcha, ese se para (lleva tamaño
        y fps fijados al arrancar); se vuelve a encender solo con la siguiente petición de la tele."""
        changed = False
        if w and h and (int(w), int(h)) != (self.w, self.h):
            self.w, self.h = int(w), int(h)
            changed = True
        if fps and int(fps) != self.fps:
            self.fps = int(fps)
            changed = True
        if changed:
            log.info("salida en red: %dx%d a %d fps (forma y fluidez del mosaico)",
                     self.w, self.h, self.fps)
            if self._hls_proc is not None:
                self._hls_stop()
        self._drop_srv()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(0.4)
        self._srv = srv
        self._gen += 1
        threading.Thread(target=self._serve, args=(srv, self._gen), daemon=True).start()
        return srv.getsockname()[1]

    def _drop_srv(self):
        srv, self._srv = self._srv, None
        self._gen += 1                       # el hilo que esperaba conexión termina solo
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass

    def arm_audio(self):
        """Igual que arm(), pero para el socket del sonido (puerto distinto, independiente del
        de vídeo: a ffmpeg no le hace falta tener micrófono para que el vídeo funcione)."""
        self._drop_asrv()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(0.4)
        self._asrv = srv
        self._agen += 1
        threading.Thread(target=self._aserve, args=(srv, self._agen), daemon=True).start()
        self.aport = srv.getsockname()[1]
        return self.aport

    def _drop_asrv(self):
        srv, self._asrv = self._asrv, None
        self._agen += 1
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass

    def _aserve(self, srv, gen):
        conn = None
        t_end = time.time() + 30
        while gen == self._agen and not self._closed and time.time() < t_end:
            try:
                conn, _a = srv.accept()
                break
            except socket.timeout:
                continue
            except OSError:
                break
        try:
            srv.close()
        except Exception:
            pass
        if conn is None:
            return
        conn.settimeout(None)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        log.info("salida en red: audio conectado")
        try:
            self._aread(conn)
        finally:
            try:
                conn.close()
            except Exception:
                pass
            log.info("salida en red: audio desconectado (%d recibidos, %d descartados)",
                     self.a_received, self.a_dropped)

    def _aread(self, conn):
        """Reenvía tal cual (sin decodificar) cada trozo de MP3 que llega a cada oyente conectado
        a /audio.mp3; nunca espera a que alguno lo recoja, así que ffmpeg no se bloquea."""
        while not self._closed:
            try:
                chunk = conn.recv(4096)
            except Exception:
                return
            if not chunk:
                return
            self.a_received += 1
            if self._http is None:
                continue                      # cerrada: solo se vacía el socket
            with self._aclients_lk:
                qs = list(self._aclients)
            for q in qs:
                try:
                    q.put_nowait(chunk)
                except queue.Full:
                    self.a_dropped += 1       # ese oyente se queda sin este trozo; no bloquea a nadie

    def _aclient_add(self, q):
        with self._aclients_lk:
            self._aclients.append(q)

    def _aclient_remove(self, q):
        with self._aclients_lk:
            try:
                self._aclients.remove(q)
            except ValueError:
                pass

    def _serve(self, srv, gen):
        conn = None
        t_end = time.time() + 30
        while gen == self._gen and not self._closed and time.time() < t_end:
            try:
                conn, _a = srv.accept()
                break
            except socket.timeout:
                continue
            except OSError:
                break
        try:
            srv.close()
        except Exception:
            pass
        if conn is None:
            return
        conn.settimeout(None)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        log.info("salida en red: ffmpeg conectado")
        try:
            self._read(conn)
        finally:
            try:
                conn.close()
            except Exception:
                pass
            log.info("salida en red: ffmpeg desconectado (%d recibidos, %d codificados, %d descartados)",
                     self.received, self.sent, self.dropped)

    def _read(self, conn):
        w, h, bpp = self.w, self.h, self.bpp
        fb = w * h * bpp
        # con el concentrador, el fotograma k de esta conexión es exactamente el de la hora
        # content_t0 + k/content_fps (ver FFmpegEngine.start): esa es su hora, sin depender de
        # a qué ritmo los suelte ffmpeg (el 7/8 los entrega de dos en dos a ratos)
        t0c, fpsc, k = self.content_t0, self.content_fps, 0
        while not self._closed:
            buf = bytearray(fb)
            mv = memoryview(buf)
            pos = 0
            while pos < fb:
                try:
                    n = conn.recv_into(mv[pos:])
                except Exception:
                    return
                if not n:
                    return
                pos += n
            self.received += 1
            k += 1
            if self._http is None:
                continue                       # cerrada: solo se vacía el socket
            # hora (de ESTE PC) de lo que se ve: la de su captura con el concentrador, o a la que
            # salió de ffmpeg con el motor de siempre -- ver X-Camui-T, _NetSource, ChainClock
            t_arr = time.time() if t0c is None else t0c + (k - 1) / float(fpsc)
            arr = np.frombuffer(buf, np.uint8).reshape((h, w, bpp))
            with self._lk:
                if self._latest is not None:
                    self.dropped += 1          # el anterior no llegó a codificarse
                self._latest = arr
                self._latest_t = t_arr
            self._ev.set()

    def _encode_loop(self):
        http_srv = self._http
        while not self._closed and self._http is http_srv:
            if not self._ev.wait(0.5):
                continue
            self._ev.clear()
            with self._lk:
                arr, self._latest = self._latest, None
                t_arr = self._latest_t
            if arr is None or arr.shape[0] != self.h or arr.shape[1] != self.w or arr.shape[2] != self.bpp:
                continue
            try:
                buf = io.BytesIO()
                Image.fromarray(arr, "RGB").save(buf, format="JPEG", quality=IP_JPEG_QUALITY)
                data = buf.getvalue()
                with self._lk:
                    self._jpeg = data
                    self._jpeg_t = t_arr
                    self._jgen += 1
                with self._jcond:
                    self._jcond.notify_all()
                self.sent += 1
            except Exception:
                self.errors += 1
                if self.errors <= 3:
                    log.warning("salida en red: error al codificar:\n%s", traceback.format_exc())
            # ---- de paso, si hay alguien viéndolo por Chromecast (HLS armado), le pasamos el
            # mismo fotograma crudo -- sin bloquear nunca esto: si va con retraso, se descarta
            # (igual que con el audio en _aread) y ya le tocará con el siguiente.
            q = self._hls_q
            if q is not None:
                try:
                    q.put_nowait(arr.tobytes())
                except queue.Full:
                    pass

    def _client_delta(self, d):
        with self._lk:
            self.clients = max(0, self.clients + d)

    # ---- HLS / Chromecast nativo ------------------------------------------------------------
    def hls_touch(self):
        """Alguien acaba de pedir la lista o un trozo: se sigue necesitando, no apagar por
        inactividad todavía."""
        self._hls_last_req = time.time()

    def hls_idle_check(self):
        """Llamar de vez en cuando (desde _tick de la app): si nadie pide trozos nuevos desde
        hace rato, es que se dejó de emitir a la tele (o nunca llegó a verse), así que se apaga
        solo -- si no, ese ffmpeg de más se quedaría encendido para siempre de fondo."""
        if self._hls_proc is not None and time.time() - self._hls_last_req > HLS_IDLE_SECONDS:
            log.info("salida en red: HLS de Chromecast parado por inactividad")
            self._hls_stop()

    def hls_start(self):
        """Arranca (si no lo estaba ya) un segundo ffmpeg que convierte el mosaico a H.264/HLS
        para el botón nativo de Chromecast -- el MJPEG de siempre sigue exactamente igual, esto
        es solo un añadido. Se alimenta de los mismos fotogramas crudos que ya se reciben por el
        socket (no del MJPEG ya comprimido, para no perder calidad ni CPU recodificando dos
        veces). Devuelve True si queda en marcha (ya lo estaba, o se acaba de lanzar)."""
        self.hls_touch()
        with self._hls_lock:
            if self._hls_proc is not None and self._hls_proc.poll() is None:
                return True
            if not self.active or self.w <= 0 or self.h <= 0:
                return False
            self._hls_cleanup_dir()
            try:
                self._hls_dir = tempfile.mkdtemp(prefix="camui_hls_")
            except Exception:
                log.warning("salida en red: no se pudo crear la carpeta temporal para HLS:\n%s",
                           traceback.format_exc())
                return False
            cmd = [FFMPEG, "-nostdin", "-loglevel", "error",
                  "-f", "rawvideo", "-pix_fmt", "rgb24",
                  "-s", "{0}x{1}".format(self.w, self.h), "-r", str(self.fps), "-i", "-",
                  # pista de audio muda (silencio generado por ffmpeg, no un micrófono real) --
                  # ver el comentario junto a HLS_SEGMENT_SECONDS sobre por qué hace falta
                  "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                  "-map", "0:v", "-map", "1:a",
                  "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
                  "-profile:v", "baseline", "-pix_fmt", "yuv420p",
                  "-force_key_frames", "expr:gte(t,n_forced*{0})".format(HLS_SEGMENT_SECONDS),
                  "-b:v", HLS_BITRATE, "-maxrate", HLS_BITRATE, "-bufsize", "4000k",
                  "-c:a", "aac", "-b:a", "64k", "-ar", "44100",
                  "-f", "hls", "-hls_time", str(HLS_SEGMENT_SECONDS),
                  "-hls_list_size", str(HLS_LIST_SIZE),
                  "-hls_flags", "delete_segments+independent_segments+append_list",
                  "-hls_base_url", "/cast/",
                  "-hls_segment_filename", "seg_%05d.ts", "cast.m3u8"]
            try:
                proc = subprocess.Popen(cmd, cwd=self._hls_dir, stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=CREATE_NO_WINDOW)
            except Exception:
                log.warning("salida en red: no se pudo lanzar ffmpeg para HLS (Chromecast):\n%s",
                           traceback.format_exc())
                self._hls_cleanup_dir()
                return False
            self._hls_proc = proc
            self._hls_q = queue.Queue(maxsize=2)
            self._hls_ready_ev = threading.Event()
            self._hls_gen += 1
            gen = self._hls_gen
            threading.Thread(target=self._hls_feed, args=(proc, self._hls_q, gen),
                             daemon=True).start()
            threading.Thread(target=self._hls_wait_ready, args=(gen,), daemon=True).start()
            log.info("salida en red: HLS de Chromecast arrancado (%dx%d @%d)",
                    self.w, self.h, self.fps)
            return True

    def _hls_feed(self, proc, q, gen):
        """Pasa cada fotograma crudo a la entrada de ese ffmpeg; si se queda sin aire (CPU lenta)
        se descartan los que lleguen de más, nunca se bloquea _encode_loop por esto."""
        try:
            while gen == self._hls_gen and proc.poll() is None:
                try:
                    data = q.get(timeout=1.0)
                except queue.Empty:
                    continue
                try:
                    proc.stdin.write(data)
                except Exception:
                    break
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

    def _hls_wait_ready(self, gen):
        """Hasta que la lista de reproducción tenga ya un par de trozos de verdad escritos (o
        se agote el tiempo): así el primer visor no se encuentra con una lista vacía."""
        t_end = time.time() + 10
        while gen == self._hls_gen and time.time() < t_end:
            d = self._hls_dir
            play_path = d and os.path.join(d, "cast.m3u8")
            try:
                if play_path and os.path.isfile(play_path):
                    with open(play_path, "r", encoding="utf-8", errors="ignore") as f:
                        txt = f.read()
                    if txt.count("#EXTINF") >= 2:
                        self._hls_ready_ev.set()
                        return
            except Exception:
                pass
            time.sleep(0.25)

    def _hls_stop(self, wait=False):
        """Para el ffmpeg de HLS (si lo hay) y borra su carpeta temporal. Por defecto no espera
        -- se limpia en un hilo aparte -- porque normalmente se llama desde hls_idle_check() y
        no debe retrasar nada. release() sí espera (acotado: como mucho ~1.5s) para que, al
        apagar «En la red» del todo, no quede un ffmpeg de más de fondo ni a medio cerrar."""
        with self._hls_lock:
            self._hls_gen += 1                  # los hilos de la tanda anterior se paran solos
            proc, self._hls_proc = self._hls_proc, None
            self._hls_q = None
            old_dir, self._hls_dir = self._hls_dir, None
        if proc is None:
            if old_dir:
                shutil.rmtree(old_dir, ignore_errors=True)
            return
        try:
            proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        if wait:
            self._hls_reap(proc, old_dir, timeout=1.5)
        else:
            threading.Thread(target=self._hls_reap, args=(proc, old_dir), daemon=True).start()

    @staticmethod
    def _hls_reap(proc, old_dir, timeout=5):
        """Espera (acotado) a que ese ffmpeg termine de verdad -- y si no, lo mata -- antes de
        borrar su carpeta: borrarla mientras todavía escribe en ella es una carrera que puede
        dejar restos (shutil.rmtree con ignore_errors se calla el error y listo, sin limpiar)."""
        try:
            proc.wait(timeout=timeout)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
        if old_dir:
            shutil.rmtree(old_dir, ignore_errors=True)

    def _hls_cleanup_dir(self):
        """Solo para el arranque: por si quedó algo suelto de una tanda anterior que no pasó por
        _hls_stop() (no debería ocurrir, pero mejor no dejar basura)."""
        d, self._hls_dir = self._hls_dir, None
        if d:
            shutil.rmtree(d, ignore_errors=True)

    def release(self):
        """Para el servidor HTTP (los fotogramas que sigan llegando se descartan sin bloquear
        ffmpeg)."""
        self._hls_stop(wait=True)
        http_srv, self._http = self._http, None
        self._ev.set()
        if http_srv is not None:
            try:
                http_srv.shutdown()
                http_srv.server_close()
            except Exception:
                pass
            log.info("salida en red cerrada")
        t = self._encoder
        if t is not None and t is not threading.current_thread():
            t.join(1.0)

    def close(self):
        self._closed = True
        with self._jcond:
            self._jcond.notify_all()
        self._drop_srv()
        self._drop_asrv()
        self.release()


# ---- «Reloj común» entre PCs encadenados (la salida «En la red» de otro cam-ui usada aquí como
# cámara de red). Con «reloj común», cada fotograma de una cámara de red se marca con la hora a
# la que llega a ESTE PC, así que la encadenada carga con todo su viaje (procesado en el otro
# PC, JPEG, wifi) y se ve más tarde que las cámaras de aquí -- medido: de +68 a +236 ms con la
# salida en red a 10 fps, de +1 a +69 a 30, más lo que añada la wifi, y variable. Para
# alinearla: el emisor marca cada fotograma con SU hora (cabecera X-Camui-T) y enseña su reloj
# (CHAIN_CLOCK_PATH); aquí, ChainClock calcula la diferencia entre los dos relojes, mide cuánto
# tarda cada fotograma, y se lo entrega a ffmpeg siempre con el mismo retraso fijo (absorbiendo
# los altibajos de la wifi) -- que luego se descuenta a esa cámara (CamApp._chain_net_cams).
CHAIN_LATENCY_DEFAULT_MS = 150      # hasta tener medidas de cuánto tarda en llegar
CHAIN_LATENCY_MIN_MS = 60
CHAIN_LATENCY_MAX_MS = 600
CHAIN_LATENCY_MARGIN_MS = 40        # por encima de lo que tardan casi todos (percentil 95)
CHAIN_HOLD_SECONDS = 8              # el emisor deja de mandar (p. ej. se reinicia): se repite el
                                    # último fotograma como mucho esto, y luego «Sin señal»
# Lo que no se puede medir desde aquí: lo que tarda el ffmpeg del emisor de su cámara a su salida
# en red. Va en fotogramas, no en ms (sus filtros de fps y el mosaico retienen cada uno ~1):
# medido con ffmpeg real, cámara local + encadenada en el mismo mosaico, ~105 ms a 30 fps y ~218
# a 15 -- unos 3,2 fotogramas del emisor en los dos casos.
CHAIN_PIPE_FRAMES = 3.2
# DESACTIVADO (pack 33). Validado con ffmpeg 6.1, que lee cada cámara en cuanto tiene un fotograma;
# pero ffmpeg 7/8 (el que instala cam-ui en Windows) solo lee de cada cámara cuando el mosaico lo
# pide, y la hora del «reloj común» se pone al LEER el fotograma, no al capturarlo. Al adelantar la
# cámara encadenada, el mosaico se queda esperándola y deja de leer las de aquí: sus fotogramas se
# acumulan en el búfer del driver y se marcan tarde. Visto en un equipo real con ffmpeg 8: el búfer
# de una EOS Webcam Utility no bajó del 62-79 % en toda la grabación (frente a vaciarse en 2-3 s
# sin esto) y la EOS quedó grabada a 1,6 imágenes por segundo, a saltos de ~600 ms. Hasta tener una
# forma de alinear que funcione con ffmpeg 7/8 (y probada con él), no se reescribe nada: una cámara
# encadenada va como en el pack 31. El emisor sigue mandando su hora (X-Camui-T), que no molesta.
CHAIN_SYNC_ENABLED = False


def chain_clock_url(spec):
    """(host, puerto, ruta del reloj) del cam-ui que serviría esta cámara de red, o None."""
    try:
        u = urllib.parse.urlsplit((spec or "").strip())
        if u.scheme != "http" or not u.hostname:
            return None
        return u.hostname, u.port or 80, CHAIN_CLOCK_PATH
    except ValueError:
        return None


def chain_probe_clock(spec, timeout=1.0):
    """Una muestra del reloj del cam-ui que sirve esta cámara: (diferencia, ida y vuelta) en
    segundos, con diferencia = su reloj - el de este PC; o None si no es un cam-ui (o no
    contesta). Con http.client a pelo: nada de proxies del sistema para algo de la propia red."""
    hp = chain_clock_url(spec)
    if not hp:
        return None
    c = None
    try:
        c = http.client.HTTPConnection(hp[0], hp[1], timeout=timeout)
        t0 = time.time()
        c.request("GET", hp[2])
        r = c.getresponse()
        body = r.read(4096)
        t1 = time.time()
        if r.status != 200:
            return None
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict) or data.get("camui") != 1:
            return None
        return float(data["t"]) - (t0 + t1) / 2.0, t1 - t0
    except Exception:
        return None
    finally:
        if c is not None:
            try:
                c.close()
            except Exception:
                pass


class _ChainLocalHandler(http.server.BaseHTTPRequestHandler):
    """Solo en 127.0.0.1: aquí lee ffmpeg la cámara encadenada, ya con el retraso fijo."""

    def log_message(self, *_a):
        pass

    def do_GET(self):
        ch = self.server.chain
        if self.path.split("?", 1)[0] != "/chain.mjpg":
            try:
                self.send_response(404)
                self.end_headers()
            except Exception:
                pass
            return
        try:
            self.send_response(200)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=camuichain")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        last = 0
        try:
            while not ch._closed:
                with ch._cond:
                    ch._cond.wait_for(lambda: ch._cur_gen != last or ch._closed, 1.0)
                    jpeg, gen, t_cur = ch._cur, ch._cur_gen, ch._cur_t
                if jpeg is None:
                    continue
                if gen == last:
                    # nada nuevo en 1 s (el emisor se está reiniciando, p. ej.): se repite el último
                    # para que el ffmpeg de aquí no se rinda -- pero solo un rato
                    if time.time() - t_cur > CHAIN_HOLD_SECONDS:
                        break
                last = gen
                self.wfile.write(b"--camuichain\r\nContent-Type: image/jpeg\r\n")
                self.wfile.write(("Content-Length: " + str(len(jpeg)) + "\r\n\r\n").encode())
                self.wfile.write(jpeg)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            pass


class ChainClock:
    """Intermediario local para una cámara de red que es otro cam-ui (ver el comentario de
    CHAIN_LATENCY_DEFAULT_MS): lee su MJPEG con la hora de cada fotograma, mantiene la
    diferencia entre los dos relojes, y sirve en local_url cada fotograma justo cuando le toca
    (su hora + latency, en el reloj de este PC). Si el emisor no marca la hora (un cam-ui
    anterior), los pasa tal cual (synced queda en False y no se compensa nada)."""

    def __init__(self, spec):
        self.spec = spec.strip()
        self.offset = None                     # reloj del emisor - el de aquí
        self._samples = deque(maxlen=20)       # (ida y vuelta, diferencia)
        self._transit = deque(maxlen=300)      # cuánto tardó cada fotograma (s)
        self._gaps = deque(maxlen=120)         # entre fotogramas seguidos, según SU reloj (s)
        self._last_ts = None
        self.latency = CHAIN_LATENCY_DEFAULT_MS / 1000.0
        self.stamped = False
        self.frames = self.late = 0
        self._q = deque()                      # (cuándo entregarlo, jpeg)
        self._cur, self._cur_gen, self._cur_t = None, 0, 0.0
        self._cond = threading.Condition()
        self._closed = False
        self._srv = _MjpegHTTPServer(("127.0.0.1", 0), _ChainLocalHandler)
        self._srv.chain = self
        self.port = self._srv.server_address[1]
        for fn in (self._srv.serve_forever, self._clock_loop, self._upstream_loop,
                   self._release_loop):
            threading.Thread(target=fn, daemon=True).start()

    @property
    def local_url(self):
        return "http://127.0.0.1:{0}/chain.mjpg".format(self.port)

    @property
    def synced(self):
        return self.stamped and self.offset is not None

    def wait_ready(self, timeout):
        """True en cuanto hay diferencia de relojes y fotogramas con hora (o False al agotarse)."""
        t_end = time.time() + timeout
        while time.time() < t_end and not self._closed:
            with self._cond:
                if self.synced and len(self._transit) >= 5:
                    return True
            time.sleep(0.05)
        return self.synced

    def plan_latency(self):
        """Retraso fijo (ms) para el próximo arranque: lo que tardan en llegar casi todos los
        fotogramas (percentil 95) más un margen. Se fija aquí y no cambia hasta el siguiente."""
        with self._cond:
            tr = sorted(self._transit)
        if len(tr) >= 15:
            p95 = tr[int(0.95 * (len(tr) - 1))] * 1000.0
            ms = max(CHAIN_LATENCY_MIN_MS, min(CHAIN_LATENCY_MAX_MS, p95 + CHAIN_LATENCY_MARGIN_MS))
        else:
            ms = CHAIN_LATENCY_DEFAULT_MS
        ms = int(round(ms / 10.0)) * 10
        with self._cond:
            self.latency = ms / 1000.0
        return ms

    def pipe_ms(self):
        """Lo que tarda el ffmpeg del emisor de su cámara a su salida en red (CHAIN_PIPE_FRAMES
        fotogramas al ritmo al que de verdad los manda, medido con sus propias horas)."""
        with self._cond:
            g = sorted(self._gaps)
        frame = g[len(g) // 2] if len(g) >= 10 else 1.0 / 30
        frame = max(1.0 / 60, min(1.0, frame))
        return int(round(CHAIN_PIPE_FRAMES * frame * 1000))

    def compensation_ms(self):
        """(retraso fijo de entrega, tramo del emisor): lo que hay que adelantar esta cámara
        respecto a las de aquí (su «Retardo ms» se rebaja en la suma) -- fija el retraso fijo."""
        lat = self.plan_latency()
        return lat, self.pipe_ms()

    def close(self):
        self._closed = True
        with self._cond:
            self._cond.notify_all()
        try:
            self._srv.shutdown()
            self._srv.server_close()
        except Exception:
            pass

    # -- reloj: como NTP, la muestra con menos ida y vuelta de las últimas es la más fiable
    def _clock_loop(self):
        n = 0
        while not self._closed:
            r = chain_probe_clock(self.spec, timeout=1.0)
            if r is not None:
                with self._cond:
                    self._samples.append((r[1], r[0]))
                    self.offset = min(self._samples)[1]
            n += 1
            time.sleep(0.1 if n < 8 else 2.0)

    # -- lectura del emisor (se reconecta sola si se corta, p. ej. al reiniciarse su ffmpeg)
    def _upstream_loop(self):
        u = urllib.parse.urlsplit(self.spec)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        while not self._closed:
            c = None
            try:
                c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=NET_IO_TIMEOUT_US / 1e6)
                c.request("GET", path)
                r = c.getresponse()
                if r.status == 200:
                    self._read_parts(r.fp)
            except Exception:
                pass
            finally:
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        pass
            if not self._closed:
                time.sleep(0.5)

    def _read_parts(self, fp):
        while not self._closed:
            line = fp.readline(4096)
            if not line:
                return
            if not line.startswith(b"--"):
                continue
            hdr = {}
            while True:
                h = fp.readline(4096)
                if not h:
                    return
                h = h.strip()
                if not h:
                    break
                k, _, v = h.partition(b":")
                hdr[k.strip().lower()] = v.strip()
            try:
                n = int(hdr.get(b"content-length", b"0"))
            except ValueError:
                continue
            if n <= 0 or n > 32 * 1024 * 1024:
                continue
            data = fp.read(n)
            if len(data) < n:
                return
            self._push(data, hdr.get(b"x-camui-t"), time.time())

    def _push(self, jpeg, t_hdr, arrival):
        ts = None
        if t_hdr:
            try:
                ts = float(t_hdr)
            except ValueError:
                ts = None
        with self._cond:
            self.frames += 1
            if ts is not None and ts > 0:
                if self._last_ts is not None and 0 < ts - self._last_ts < 1.0:
                    self._gaps.append(ts - self._last_ts)
                self._last_ts = ts
            if ts is not None and ts > 0 and self.offset is not None:
                self.stamped = True
                t_here = ts - self.offset              # su hora, en el reloj de este PC
                self._transit.append(arrival - t_here)
                due = t_here + self.latency
                if due < arrival:
                    self.late += 1                     # llegó tarde: se entrega ya
                    due = arrival
            else:
                due = arrival
            self._q.append((due, jpeg))
            while len(self._q) > 120:
                self._q.popleft()
            self._cond.notify_all()

    def _release_loop(self):
        while not self._closed:
            with self._cond:
                if not self._q:
                    self._cond.wait(0.2)
                    continue
                due, jpeg = self._q[0]
                wait = due - time.time()
                if wait > 0.001:
                    self._cond.wait(min(wait, 0.2))
                    continue
                self._q.popleft()
                self._cur, self._cur_t = jpeg, time.time()
                self._cur_gen += 1
                self._cond.notify_all()


_METER_RE = re.compile(r"lavfi\.astats\.(\d)\.Peak_level=(\S+)")
_INPUT_RE = re.compile(r"^Input #(\d+),")
_OUTPUT_RE = re.compile(r"^Output #\d+,")
_VFPS_RE = re.compile(r", ([\d.]+) fps")
# una entrada que se corta con ffmpeg ya en marcha (p. ej. una cámara de red): ffmpeg sigue, con su
# casilla congelada en la última imagen para siempre (comprobado con ffmpeg 6 y 9)
_DEAD_IN_RE = re.compile(r"^\[in#(\d+)/[^\]]*\] Error during demuxing")
# DirectShow avisa una vez por CADA fotograma que tira por tener lleno su búfer: cientos por
# minuto, que se comían las 400 líneas de ffmpeg que se apuntan en camui.log en el primer minuto
# (y lo que pasara después ya no se veía). Se resumen: la primera, y luego una cada minuto.
_RTBUF_RE = re.compile(r"real-time buffer \[(.*?)\] \[(?:video|audio) input\] too full or near "
                       r"too full \((\d+)%")
_REPEAT_RE = re.compile(r"^\s*Last message repeated (\d+) times")
RTBUF_LOG_SECONDS = 60.0
_VSTREAM_RE = re.compile(r"^\s*Stream #(\d+):\d+.*?: Video: .*?, (\d{2,5})x(\d{2,5})(?:[ ,\[]|$)")


PIPE_BYTES = 8 * 1024 * 1024     # búfer de las tuberías de ffmpeg (Windows: 4 KB por defecto)


def _popen_big(cmd):
    """Lanza ffmpeg con stdout/stderr por tuberías de 8 MB. Con las de 4 KB que crea subprocess,
    ffmpeg se queda bloqueado escribiendo la vista previa cada vez que Python tarda unos ms en
    leer, y eso congela TODO el grafo (vídeo repetido, huecos de audio, grabación entrecortada)."""
    kw = dict(stdin=subprocess.PIPE, bufsize=0, creationflags=CREATE_NO_WINDOW)
    if os.name == "nt" and not os.environ.get("CAMWIN32_SMALLPIPE"):
        fds = []
        try:
            import _winapi
            import msvcrt
            ends = []
            for _ in range(2):
                rh, wh = _winapi.CreatePipe(None, PIPE_BYTES)
                rfd = msvcrt.open_osfhandle(rh, os.O_RDONLY)
                wfd = msvcrt.open_osfhandle(wh, 0)
                fds.append((rfd, wfd))
                ends.append((rfd, wfd))
            p = subprocess.Popen(cmd, stdout=ends[0][1], stderr=ends[1][1], **kw)
            for _r, w in ends:
                os.close(w)                   # la copia del hijo ya está heredada
            p.stdout = os.fdopen(ends[0][0], "rb", buffering=0)
            p.stderr = os.fdopen(ends[1][0], "rb", buffering=0)
            log.info("tuberías grandes (%d MB) activas", PIPE_BYTES >> 20)
            return p
        except Exception as e:
            log.warning("no se pudieron crear tuberías grandes (%r); uso las normales", e)
            for r, w in fds:
                for fd in (r, w):
                    try:
                        os.close(fd)
                    except Exception:
                        pass
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


BUSY_PAT = re.compile(r"could not run graph|already in use|device or resource busy|"
                      r"i/o error|could not (?:open|find)|error opening input|"
                      r"cannot open|permission denied", re.I)
MODE_ERR_PAT = re.compile(r"could not set (?:video|audio) options", re.I)
BUSY_WAITS = (0.8, 1.5, 2.5, 3.5)     # pausa entre intentos (los USB tardan en soltar la cámara)
RELEASE_GAP = 1.0                      # mínimo entre cerrar ffmpeg y volver a abrir las cámaras
# FFmpegEngine.start() solo espera 1.6s a que ffmpeg NO se caiga para darlo por arrancado (ver
# "if p.poll() is None: return True" más abajo) -- eso basta para detectar un fallo inmediato
# (cámara ocupada, modo rechazado...), pero no para detectar un ffmpeg que se queda colgado sin
# llegar a entregar ni un fotograma (p.ej. negociando con una cámara lenta en iniciar, como el
# software de una réflex/EOS, o atascado con otra del mosaico): is_running() solo mira si el
# proceso sigue vivo, no si de verdad está produciendo algo, así que ese caso se queda sin
# detectar -- ver CamApp._on_stuck. Generoso a propósito: más vale tarde que un falso aviso con
# un mosaico de verdad grande que solo tarda en arrancar.
STUCK_PREVIEW_SECONDS = 15.0


def is_mode_error(text):
    """La cámara rechaza el modo pedido (tamaño/fps/formato): no es que esté ocupada."""
    return bool(MODE_ERR_PAT.search(text or ""))


def is_busy_error(text):
    return bool(BUSY_PAT.search(text or "")) and not is_mode_error(text)


def kill_pid(pid):
    """Termina un proceso (y sus hijos) a la fuerza. True si se pudo."""
    try:
        if os.name == "nt":
            r = subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                               timeout=8, creationflags=CREATE_NO_WINDOW)
            return r.returncode == 0
        os.kill(int(pid), 9)
        return True
    except Exception as e:
        log.warning("kill %s: %r", pid, e)
        return False


def failing_spec(text):
    """Dispositivo de vídeo/audio que ffmpeg no pudo abrir, a partir de su mensaje de error."""
    m = re.findall(r"Error opening input file (video|audio)=(.+?)\.\s*$", text or "", re.M)
    return (m[-1][0], m[-1][1].strip()) if m else (None, None)


def failing_net_spec(text):
    """URL de una cámara de red que ffmpeg no pudo abrir (p. ej. «Connection ... failed» o
    «Error opening input file http://host:puerto/ruta.»): a diferencia de failing_spec (las
    DirectShow locales, con el prefijo video=/audio=), aquí ffmpeg pone la URL tal cual."""
    m = re.findall(r"Error opening input file ((?:https?|rtsps?)://\S+?)\.\s*$", text or "", re.M)
    return m[-1].strip() if m else None


def failing_cam_index(cams, text):
    """Índice (en la lista de cámaras del plan) de la que ffmpeg no pudo abrir, según su
    mensaje de error -- tanto una DirectShow local (video=NOMBRE) como una de red (la URL
    tal cual, sin el prefijo video=). None si no se identifica ninguna."""
    kind, spec = failing_spec(text)
    if kind == "video" and spec:
        for i, c in enumerate(cams):
            if c.get("spec") == spec:
                return i
    url = failing_net_spec(text)
    if url:
        for i, c in enumerate(cams):
            if c.get("spec") == url:
                return i
    return None


def ffmpeg_pids():
    """PIDs de todos los ffmpeg.exe del sistema (Windows)."""
    if os.name != "nt":
        return []
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ffmpeg.exe", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, timeout=8,
                           creationflags=CREATE_NO_WINDOW)
    except Exception:
        return []
    out = []
    for line in r.stdout.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) > 1 and parts[0].lower().startswith("ffmpeg"):
            try:
                out.append(int(parts[1]))
            except ValueError:
                pass
    return out


# =====================================================================
#  Diagnóstico de rendimiento: cámaras y micro, solos y a la vez
# =====================================================================
_DV_RE = re.compile(r"Stream #0:0.*?Video: (\w+).*?, (\d{2,5})x(\d{2,5}).*?, ([\d.]+) fps")
_FRAMES_RE = re.compile(r"frame=\s*(\d+)")
_TIME_RE = re.compile(r"time=(\d+):(\d+):([\d.]+)")
_SIL_RE = re.compile(r"silence_duration: ([\d.]+)")


def _probe_cmd(ffmpeg, kind, spec, opt, secs, input_fn=None):
    input_fn = input_fn or _dshow_input
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "info", "-stats", "-y"]
    cmd += input_fn(kind, spec, opt)
    if not _probe_wallclock(kind, spec):
        cmd += ["-t", str(secs)]
    if kind == "video":
        cmd += ["-an", "-fps_mode", "passthrough", "-f", "null", "-"]
    else:
        cmd += ["-vn", "-af", "silencedetect=noise=-90dB:d=0.02", "-f", "null", "-"]
    return cmd


def _probe_wallclock(kind, spec):
    """Un MJPEG por red no lleva tiempos: ffmpeg supone 25 fps y «-t» contaría fotogramas, no
    segundos (un móvil a 3 fps tardaba 12 s en «-t 1.5»: la prueba previa daba «tiempo agotado»
    y salía «Sin señal» aunque la imagen sí llegaba -- camui.log real). Con estas, el plazo lo
    pone el reloj: ffmpeg se para a los segundos justos (_probe_popen) y cuenta lo que llegó
    (-stats_period corto: su último recuento es de hace muy poco)."""
    return kind == "video" and _is_net_spec(spec)


def _probe_popen(cmd, kind, spec, secs):
    wall = _probe_wallclock(kind, spec)
    if wall:
        cmd = cmd[:1] + ["-stats_period", "0.1"] + cmd[1:]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    if wall:
        def _stop():
            try:
                if p.poll() is None:
                    p.terminate()
            except Exception:
                pass
        t = threading.Timer(secs, _stop)
        t.daemon = True
        t.start()
    return p


def _parse_probe(kind, text, secs):
    r = {"kind": kind, "warn": len(re.findall(r"real-time buffer|dropped|too full", text, re.I)),
         "err": ""}
    txt = text.replace("\r", "\n")
    if kind == "video":
        m = _DV_RE.search(txt)
        if m:
            r.update(codec=m.group(1), size=(int(m.group(2)), int(m.group(3))), nominal=float(m.group(4)))
        fr = _FRAMES_RE.findall(txt)
        n = int(fr[-1]) if fr else 0
        r["frames"] = n
        r["fps"] = n / float(secs)
    else:
        tm = _TIME_RE.findall(txt)
        got = (int(tm[-1][0]) * 3600 + int(tm[-1][1]) * 60 + float(tm[-1][2])) if tm else 0.0
        sil = [float(x) for x in _SIL_RE.findall(txt)]
        r.update(got=got, silences=len(sil), sil_s=sum(sil), pct=100.0 * sum(sil) / max(0.1, got))
    if not (r.get("frames") or r.get("got")):
        r["err"] = " | ".join([l.strip() for l in txt.split("\n") if l.strip()][-3:])
        r["raw"] = txt[-1500:]
    return r


def _run_probes(jobs, secs, ffmpeg, input_fn=None):
    """jobs: [(clave, kind, spec, opt)] → se lanzan TODOS a la vez; devuelve {clave: resultado}."""
    procs = []
    for key, kind, spec, opt in jobs:
        cmd = _probe_cmd(ffmpeg, kind, spec, opt, secs, input_fn)
        log.info("diag %s: %s", key, subprocess.list2cmdline(cmd))
        procs.append((key, kind, _probe_popen(cmd, kind, spec, secs)))
    out = {}
    for key, kind, p in procs:
        try:
            err = p.communicate(timeout=secs + 25)[1].decode("utf-8", "ignore")
        except Exception:
            p.kill()
            err = "tiempo agotado"
        out[key] = _parse_probe(kind, err, secs)
    return out


def _preflight_probe(jobs, ffmpeg, secs=None):
    """Como _run_probes, pero para la prueba de red RÁPIDA antes de integrar una cámara nueva en
    el mosaico de verdad (ver CamApp._preflight_net_cams): aquí interesa fallar pronto, así que
    el margen de guarda tras el propio plazo es mucho más corto que los +25s de _run_probes (esos
    pensados para el botón «Diagnóstico» a mano, donde esperar un poco más no cuesta nada) -- el
    límite real lo pone el -rw_timeout, más corto, de la propia cámara (ver NET_PREFLIGHT_TIMEOUT_US
    e input_fn); este margen solo cubre que, por lo que sea (versión de ffmpeg rara...), no lo
    respetara."""
    secs = NET_PREFLIGHT_SECS if secs is None else secs
    input_fn = lambda k, s, o: _dshow_input(k, s, o, timeout_us=NET_PREFLIGHT_TIMEOUT_US)
    procs = []
    for key, kind, spec, opt in jobs:
        cmd = _probe_cmd(ffmpeg, kind, spec, opt, secs, input_fn)
        log.info("prueba de red %s: %s", key, subprocess.list2cmdline(cmd))
        procs.append((key, kind, _probe_popen(cmd, kind, spec, secs)))
    out = {}
    for key, kind, p in procs:
        try:
            err = p.communicate(timeout=secs + 3.0)[1].decode("utf-8", "ignore")
        except Exception:
            p.kill()
            try:
                p.communicate(timeout=3.0)
            except Exception:
                pass
            err = "tiempo agotado"
        out[key] = _parse_probe(kind, err, secs)
    return out


def run_diagnostics(ffmpeg, cams, audios, input_fn=None, secs=6, solo_secs=4):
    """cams: [(etiqueta, spec, modo)], audios: [(etiqueta, spec, búfer_ms)]. Devuelve el informe (texto)."""
    jobs_all = [(("v", i), "video", c[1], c[2]) for i, c in enumerate(cams)]
    jobs_all += [(("a", i), "audio", a[1], a[2]) for i, a in enumerate(audios)]
    together = _run_probes(jobs_all, secs, ffmpeg, input_fn) if len(jobs_all) > 1 else {}
    solo = {}
    for j in jobs_all:
        solo.update(_run_probes([j], solo_secs, ffmpeg, input_fn))
    notes = {}
    for i, c in enumerate(cams):             # modo que la cámara rechaza: se mide con el de fábrica
        k = ("v", i)
        if c[2] and is_mode_error(solo[k].get("raw", "")):
            notes[k] = c[2]
            solo[k] = _run_probes([(k, "video", c[1], None)], solo_secs, ffmpeg, input_fn)[k]
            if k in together:
                together[k] = solo[k]
    if len(jobs_all) == 1:
        together = solo
    L = ["DIAGNÓSTICO  ·  cada dispositivo solo ({0} s) y todos a la vez ({1} s)".format(solo_secs, secs), ""]
    verdict = []
    for i, c in enumerate(cams):
        k = ("v", i)
        s_, t_ = solo[k], together.get(k, solo[k])
        fmt = "{0} {1}x{2}".format(s_.get("codec", "?"), *s_.get("size", (0, 0))) if s_.get("size") else "formato desconocido"
        L.append("CÁMARA «{0}»  ({1}, anuncia {2:g} fps)".format(c[0], fmt, s_.get("nominal", 0)))
        L.append("    sola: {0:5.1f} fps     a la vez: {1:5.1f} fps     avisos de búfer: {2}".format(
            s_["fps"], t_["fps"], t_["warn"]))
        if k in notes:
            L.append("    (la cámara no admite el modo «{0}»: medida con el modo de fábrica del driver)".format(notes[k]))
            verdict.append("«{0}» rechaza el modo «{1}»: ponla en «Auto» o pulsa «Probar modos».".format(
                c[0], notes[k]))
        if s_["err"]:
            L.append("    ERROR: " + s_["err"])
            verdict.append("«{0}» no se pudo abrir ({1}).".format(c[0], s_["err"][:120]))
            continue
        nom = s_.get("nominal") or 30.0
        if s_["fps"] < 0.75 * nom:
            verdict.append("«{0}» solo da {1:.0f} fps incluso sola (anuncia {2:g}): la propia cámara "
                           "(poca luz → exposición larga, o el modo elegido). Prueba más luz, desactivar "
                           "la exposición automática en «Propiedades del driver» o elegir otro modo.".format(
                               c[0], s_["fps"], nom))
        elif t_["fps"] < 0.75 * s_["fps"]:
            verdict.append("«{0}» pasa de {1:.0f} a {2:.0f} fps cuando todo funciona a la vez: se comparte "
                           "ancho de banda USB o CPU.".format(c[0], s_["fps"], t_["fps"]))
    for i, a in enumerate(audios):
        k = ("a", i)
        s_, t_ = solo[k], together.get(k, solo[k])
        L.append("AUDIO «{0}»".format(a[0]))
        L.append("    solo: {0:.1f}% en silencio digital ({1} cortes)     a la vez: {2:.1f}% ({3} cortes)".format(
            s_.get("pct", 0), s_.get("silences", 0), t_.get("pct", 0), t_.get("silences", 0)))
        L.append("    recibido: {0:.1f} s de {1} s (solo) · {2:.1f} s de {3} s (a la vez)".format(
            s_.get("got", 0), solo_secs, t_.get("got", 0), secs))
        if s_["err"]:
            L.append("    ERROR: " + s_["err"])
            verdict.append("El audio «{0}» no se pudo abrir.".format(a[0]))
        elif s_.get("pct", 0) > 1.0:
            verdict.append("El micro «{0}» ya pierde audio SOLO ({1:.0f}% en silencio): es el driver o el "
                           "búfer; sube «Búfer de audio» o cambia de dispositivo/puerto.".format(a[0], s_["pct"]))
        elif t_.get("pct", 0) > s_.get("pct", 0) + 1.0 or t_.get("got", 0) < 0.9 * secs:
            verdict.append("El micro «{0}» solo falla cuando las cámaras trabajan a la vez ({1:.0f}% en "
                           "silencio): el sistema no da abasto abriendo todo a la vez.".format(a[0], t_.get("pct", 0)))
    L.append("")
    L.append("CONCLUSIÓN")
    if verdict:
        L.extend("  • " + v for v in verdict)
    else:
        L.append("  • Nada anómalo en los dispositivos: el problema estaría en el proceso de mezcla/codificación.")
    return "\n".join(L)


# ---- Cámara del móvil, por el navegador (sin instalar nada): el móvil abre una página HTTPS
# que sirve el propio cam-ui, da permiso de cámara y manda fotogramas sueltos (JPEG, uno tras
# otro -- no un vídeo contenedor como WebM: una foto suelta que se pierde no rompe nada, con
# una wifi real de por medio es mucho más robusto que depender de un flujo continuo sin huecos).
# cam-ui los vuelve a publicar en un segundo servidor, este SOLO en 127.0.0.1 (invisible desde
# la wifi: nadie más que el propio ffmpeg de este equipo puede pedirlo), como si fuera una
# cámara de red MJPEG de toda la vida -- el resto del programa (mosaico, grabación, el aviso
# «Sin señal» si se cae…) no sabe ni le importa que el origen sea un móvil y no una app como
# IP Webcam: es literalmente el mismo camino de siempre (ver _is_net_spec/_net_video_input).
#
# El servidor que SÍ mira hacia la wifi (el que sirve la página y recibe las fotos) va por
# HTTPS con un certificado autofirmado -- no es capricho: los navegadores no dejan usar
# getUserMedia() (la cámara) desde una página servida por http:// normal salvo que sea
# "localhost", así que no hay otra forma de que esto funcione desde el móvil. La primera vez
# el navegador avisará de que la conexión "no es privada" (un clic en Avanzado -> Continuar),
# pero solo esa vez por aparato mientras el certificado no cambie -- por eso se genera una sola
# vez y se reutiliza, en vez de uno nuevo cada arranque. Además hace falta saber la dirección
# exacta (con un token largo al final) para poder entrar: no es un sitio abierto a cualquiera
# en la wifi que se la encuentre por casualidad, porque aquí sí que añadiría una cámara de
# verdad al mosaico (a diferencia de «En la red», que solo deja ver).
PHONECAM_PORT_DEFAULT = 8555
# 8fps/720p/calidad 0.75 se quedaba corto para verlo fluido -- la propia página ya se autolimita
# sola (sendFrame() no manda el siguiente fotograma hasta que el anterior termina de subir, ver
# la variable "sending"), así que pedir más aquí no puede desbordar nada: en una wifi floja o un
# móvil lento, se queda corto de este número solo, igual que antes; en una buena, ahora sí llega
# más cerca de fluido y con más detalle.
PHONECAM_FPS = 20
PHONECAM_JPEG_QUALITY = 0.82
PHONECAM_JPEG_MAX = 6 * 1024 * 1024    # tope de tamaño por fotograma recibido, contra abusos
PHONECAM_STALE_SECONDS = 8             # sin fotogramas nuevos este tiempo: la cámara se da por caída
PHONECAM_STATS_SECONDS = 5.0           # cada cuánto se anota en camui.log cómo llega cada móvil
PHONECAM_INFLIGHT = 2                  # fotogramas que el móvil puede estar enviando a la vez
PHONECAM_SLOW_FPS = 10                 # por debajo, la página del móvil avisa de que va lenta
# ---- el sonido de los móviles (pack 61): cada uno, en su propia pista de la grabación ----
PHONE_AUDIO_CHUNK_S = 0.15             # el móvil lo manda a trozos de esto (más o menos)
PHONE_AUDIO_MAX = 1024 * 1024          # tope de tamaño por trozo recibido (~10 s a 48 kHz)
PHONE_AUDIO_RATE = 48000               # las pistas aparte de la grabación
PHONE_AUDIO_KEEP = 6.0                 # (s) sonido de cada móvil que se guarda en memoria
PHONE_AUDIO_LAG = 0.5                  # (s) ffmpeg recibe ese sonido con este retraso: lo que
                                       # tarda en llegar un trozo, con margen para la wifi
PHONE_AUDIO_WINDOW = 4.0               # (s) ver AudioFeed: lo menos que han tardado los trozos
PHONE_AUDIO_STRETCH = 0.005            # ver AudioFeed: lo más que se estira/encoge para seguir
PHONE_AUDIO_JUMP = 0.08                # (s) un desfase mayor se corrige de golpe
PHONE_AUDIO_ACTIVE_S = 3.0             # un móvil «tiene sonido» si llegó algo en estos segundos
PHONECAM_AUTO_LOW_FPS = 14             # «Auto»: por debajo, baja un escalón de resolución
PHONECAM_KEEPALIVE_S = 20              # una conexión del móvil sin usar se cierra tras esto
PHONECAM_SESSION_MAX_AGE = 120         # sesiones así de caducadas se olvidan del todo (no acumular)
PHONECAM_REUSE_STALE = 3.0             # (s) un móvil que vuelve a conectarse ocupa la casilla de su
                                       # conexión anterior si esa ya no manda nada desde hace esto
# Contraseña (opcional, Salida → Cámara del móvil): alternativa a leer el QR en «/add». Se prueba
# por HTTPS en el cuerpo de la petición (nunca en la dirección). Contra quien intente adivinarla
# desde la wifi: 5 intentos fallidos libres por móvil (dirección IP); después, espera de 30 s que
# se dobla en cada fallo (hasta 15 min); y, entre todos, más de 20 fallos en 10 min cierran la
# puerta de la contraseña a todo el mundo hasta que pasen (el QR sigue funcionando).
PHONECAM_PW_FREE = 5
PHONECAM_PW_LOCK_S = 30.0
PHONECAM_PW_LOCK_MAX = 900.0
PHONECAM_PW_GLOBAL_MAX = 20
PHONECAM_PW_GLOBAL_WINDOW = 600.0
PHONECAM_PAIR_TIMEOUT = 90             # sin escanear este QR de emparejamiento en este tiempo, se retira solo
# Dispositivos ya emparejados antes (ver PhoneCamHub.add_device/known_device y PhoneCamDevicesDialog):
# un móvil que ya haya pasado una vez por el QR de «/add» guarda un secreto propio (distinto del
# token de la sesión, que cambia cada vez que se enciende «Cámara del móvil») en su propio
# localStorage; la próxima vez que abra «/add», lo manda solo y entra directo, sin que nadie
# tenga que mirar la pantalla del PC otra vez. Se guarda aparte del resto de la configuración
# (no en config.json) para poder "olvidar" uno sin tocar nada más.
PHONECAM_DEVICES_FILE = os.path.join(HERE, "phonecam_devices.json")
PHONECAM_CERT_FILE = os.path.join(HERE, "phonecam_cert.pem")
PHONECAM_KEY_FILE = os.path.join(HERE, "phonecam_key.pem")
# CA local (ver _phonecam_ensure_ca): firma el certificado de arriba en vez de que se firme a sí
# mismo -- eso es lo único que permite que un iPhone/iPad llegue a confiar en él de verdad (ver
# el comentario junto a PhoneCamCertDialog). Se genera una sola vez y, a diferencia del
# certificado de arriba, nunca se regenera sola (si cambiara, cualquiera que ya la hubiera
# instalado en un móvil tendría que repetirlo -- por eso se guarda aparte y para siempre).
PHONECAM_CA_CERT_FILE = os.path.join(HERE, "phonecam_ca_cert.pem")
PHONECAM_CA_KEY_FILE = os.path.join(HERE, "phonecam_ca_key.pem")
PHONECAM_CA_DAYS = 3650        # la CA no tiene límite de validez según Apple -- solo el de abajo
PHONECAM_LEAF_DAYS = 800       # <= 825 días: lo que exige iOS 13+/macOS 10.15+ en un cert de servidor
                                # (soporte.apple.com/103769), o Safari deja de confiar en él sin más


def _phonecam_host_names():
    """Nombres de este PC que también debe cubrir el certificado (para entrar por nombre, p. ej.
    «https://ender-rog.local/movil», y que un iPhone/iPad con la CA instalada se fíe igual)."""
    base = re.sub(r"[^a-z0-9\-]", "", (socket.gethostname() or "").split(".")[0].lower())
    return [base, base + ".local"] if base else []


def _phonecam_cert_covers(cert_path, ips, names=()):
    """True si el certificado ya guardado cubre (en su SAN) todas las IPs dadas -- si el
    equipo cambió de red/IP desde que se generó, hay que rehacerlo o el navegador se queja de
    un fallo distinto (nombre no coincide) en vez del aviso normal de "no privada"."""
    try:
        from cryptography import x509
        with open(cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = set(str(ip) for ip in san.get_values_for_type(x509.IPAddress))
        have_n = set(n.lower() for n in san.get_values_for_type(x509.DNSName))
        return all(ip in have for ip in ips) and all(n in have_n for n in names)
    except Exception:
        return False


def _phonecam_cert_fresh(cert_path, days_left=60):
    """True si al certificado ya guardado todavía le quedan más de «days_left» días de vida --
    con PHONECAM_LEAF_DAYS (800) de margen no debería hacer falta casi nunca en la práctica, pero
    sin esto un cam-ui que llevara meses sin reiniciarse (o sin cambiar de IP) se quedaría con un
    certificado caducado para siempre, y con él vuelve justo el mismo problema que esto arregla."""
    try:
        from cryptography import x509
        with open(cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        try:
            exp = cert.not_valid_after_utc                 # cryptography >= 42
        except AttributeError:
            exp = cert.not_valid_after.replace(tzinfo=datetime.timezone.utc)  # versiones anteriores
        now = datetime.datetime.now(datetime.timezone.utc)
        return (exp - now) > datetime.timedelta(days=days_left)
    except Exception:
        return False


def _phonecam_cert_signed_by(cert_path, ca_cert):
    """True si el certificado guardado lo firmó de verdad esa CA. Los de antes del pack 24 eran
    autofirmados: reutilizarlos dejaba sin crear la CA (y «Instalar certificado» descargaba un
    archivo vacío) y, aunque existiera, el iPhone/iPad seguiría sin fiarse de ese certificado."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives.asymmetric import padding
        with open(cert_path, "rb") as f:
            leaf = x509.load_pem_x509_certificate(f.read())
        if leaf.issuer != ca_cert.subject:
            return False
        ca_cert.public_key().verify(leaf.signature, leaf.tbs_certificate_bytes,
                                    padding.PKCS1v15(), leaf.signature_hash_algorithm)
        return True
    except Exception:
        return False


def _phonecam_ensure_ca():
    """La CA local de cam-ui (ver el comentario junto a PHONECAM_CA_CERT_FILE): se reutiliza
    para siempre si ya existe y se puede leer -- solo se genera una nueva si falta o está
    dañada (entonces, quien ya la hubiera instalado en un iPhone/iPad tendría que reinstalarla,
    pero es la única opción razonable frente a dejar «Cámara del móvil» rota del todo)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    if os.path.isfile(PHONECAM_CA_CERT_FILE) and os.path.isfile(PHONECAM_CA_KEY_FILE):
        try:
            with open(PHONECAM_CA_KEY_FILE, "rb") as f:
                key = serialization.load_pem_private_key(f.read(), password=None)
            with open(PHONECAM_CA_CERT_FILE, "rb") as f:
                cert = x509.load_pem_x509_certificate(f.read())
            return cert, key
        except Exception as e:
            log.warning("CA de «Cámara del móvil» dañada o ilegible, se genera una nueva (%r) "
                       "-- quien ya la hubiera instalado en un iPhone/iPad tendrá que repetirlo", e)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "cam-ui (red local)"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "cam-ui")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=PHONECAM_CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                          critical=False)
            .sign(key, hashes.SHA256()))
    with open(PHONECAM_CA_KEY_FILE, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.TraditionalOpenSSL,
                                  serialization.NoEncryption()))
    with open(PHONECAM_CA_CERT_FILE, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return cert, key


def _phonecam_ensure_cert():
    """Certificado para la página de la cámara del móvil (hace falta para poder usar
    getUserMedia() -- ver el comentario de más arriba), firmado por la CA local de cam-ui (ver
    _phonecam_ensure_ca) en vez de autofirmado -- eso es lo que permite instalar esa CA una vez
    en un iPhone/iPad (ver PhoneCamCertDialog) y que Safari confíe en esto de verdad, no solo
    "lo acepto esta vez". Se guarda junto a camui.py y se reutiliza mientras siga cubriendo la
    IP actual del equipo y no esté a punto de caducar, para no hacer saltar el aviso de
    "conexión no privada" del navegador (en Android/Chrome, que no necesita la CA instalada)
    más veces de las necesarias."""
    import ipaddress
    ips = [ip for ip in _local_ips() if ip]
    ca_cert, ca_key = _phonecam_ensure_ca()       # la CA, siempre: es lo que se instala en iOS
    if (os.path.isfile(PHONECAM_CERT_FILE) and os.path.isfile(PHONECAM_KEY_FILE) and
            _phonecam_cert_covers(PHONECAM_CERT_FILE, ips, _phonecam_host_names()) and
            _phonecam_cert_fresh(PHONECAM_CERT_FILE) and
            _phonecam_cert_signed_by(PHONECAM_CERT_FILE, ca_cert)):
        return PHONECAM_CERT_FILE, PHONECAM_KEY_FILE
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "cam-ui (red local)")])
    alt_names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    alt_names += [x509.DNSName(n) for n in _phonecam_host_names()]
    for ip in ips:
        try:
            alt_names.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=PHONECAM_LEAF_DAYS))
            .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=True,
                data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                          critical=False)
            .sign(ca_key, hashes.SHA256()))
    with open(PHONECAM_KEY_FILE, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.TraditionalOpenSSL,
                                  serialization.NoEncryption()))
    with open(PHONECAM_CERT_FILE, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return PHONECAM_CERT_FILE, PHONECAM_KEY_FILE


# jsQR (https://github.com/cozmo/jsQR), de Cozmo Space / colaboradores, licencia Apache-2.0
# (texto completo en LICENSE-jsQR, junto a este archivo): se usa para leer el QR de emparejamiento con
# la propia cámara del móvil en la página «/add» (ver mas abajo), minificado con terser a
# partir del paquete «jsqr» de npm -- va incluido en el propio .py (nada de CDN ni internet)
# para que funcione igual en una wifi sin salida a internet, como el resto de cam-ui.
_JSQR_JS = """var o,e;o="undefined"!=typeof self?self:this,e=function(){return function(o){var e={};function r(t){if(e[t])return e[t].exports;var c=e[t]={i:t,l:!1,exports:{}};return o[t].call(c.exports,c,c.exports,r),c.l=!0,c.exports}return r.m=o,r.c=e,r.d=function(o,e,t){r.o(o,e)||Object.defineProperty(o,e,{configurable:!1,enumerable:!0,get:t})},r.n=function(o){var e=o&&o.__esModule?function(){return o.default}:function(){return o};return r.d(e,"a",e),e},r.o=function(o,e){return Object.prototype.hasOwnProperty.call(o,e)},r.p="",r(r.s=3)}([function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=function(){function o(o,e){this.width=e,this.height=o.length/e,this.data=o}return o.createEmpty=function(e,r){return new o(new Uint8ClampedArray(e*r),e)},o.prototype.get=function(o,e){return!(o<0||o>=this.width||e<0||e>=this.height||!this.data[e*this.width+o])},o.prototype.set=function(o,e,r){this.data[e*this.width+o]=r?1:0},o.prototype.setRegion=function(o,e,r,t,c){for(var s=e;s<e+t;s++)for(var a=o;a<o+r;a++)this.set(a,s,!!c)},o}();e.BitMatrix=t},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(2);e.addOrSubtractGF=function(o,e){return o^e};var c=function(){function o(o,e,r){this.primitive=o,this.size=e,this.generatorBase=r,this.expTable=new Array(this.size),this.logTable=new Array(this.size);for(var c=1,s=0;s<this.size;s++)this.expTable[s]=c,(c*=2)>=this.size&&(c=(c^this.primitive)&this.size-1);for(s=0;s<this.size-1;s++)this.logTable[this.expTable[s]]=s;this.zero=new t.default(this,Uint8ClampedArray.from([0])),this.one=new t.default(this,Uint8ClampedArray.from([1]))}return o.prototype.multiply=function(o,e){return 0===o||0===e?0:this.expTable[(this.logTable[o]+this.logTable[e])%(this.size-1)]},o.prototype.inverse=function(o){if(0===o)throw new Error("Can't invert 0");return this.expTable[this.size-this.logTable[o]-1]},o.prototype.buildMonomial=function(o,e){if(o<0)throw new Error("Invalid monomial degree less than 0");if(0===e)return this.zero;var r=new Uint8ClampedArray(o+1);return r[0]=e,new t.default(this,r)},o.prototype.log=function(o){if(0===o)throw new Error("Can't take log(0)");return this.logTable[o]},o.prototype.exp=function(o){return this.expTable[o]},o}();e.default=c},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(1),c=function(){function o(o,e){if(0===e.length)throw new Error("No coefficients.");this.field=o;var r=e.length;if(r>1&&0===e[0]){for(var t=1;t<r&&0===e[t];)t++;if(t===r)this.coefficients=o.zero.coefficients;else{this.coefficients=new Uint8ClampedArray(r-t);for(var c=0;c<this.coefficients.length;c++)this.coefficients[c]=e[t+c]}}else this.coefficients=e}return o.prototype.degree=function(){return this.coefficients.length-1},o.prototype.isZero=function(){return 0===this.coefficients[0]},o.prototype.getCoefficient=function(o){return this.coefficients[this.coefficients.length-1-o]},o.prototype.addOrSubtract=function(e){var r;if(this.isZero())return e;if(e.isZero())return this;var c=this.coefficients,s=e.coefficients;c.length>s.length&&(c=(r=[s,c])[0],s=r[1]);for(var a=new Uint8ClampedArray(s.length),d=s.length-c.length,n=0;n<d;n++)a[n]=s[n];for(n=d;n<s.length;n++)a[n]=t.addOrSubtractGF(c[n-d],s[n]);return new o(this.field,a)},o.prototype.multiply=function(e){if(0===e)return this.field.zero;if(1===e)return this;for(var r=this.coefficients.length,t=new Uint8ClampedArray(r),c=0;c<r;c++)t[c]=this.field.multiply(this.coefficients[c],e);return new o(this.field,t)},o.prototype.multiplyPoly=function(e){if(this.isZero()||e.isZero())return this.field.zero;for(var r=this.coefficients,c=r.length,s=e.coefficients,a=s.length,d=new Uint8ClampedArray(c+a-1),n=0;n<c;n++)for(var l=r[n],i=0;i<a;i++)d[n+i]=t.addOrSubtractGF(d[n+i],this.field.multiply(l,s[i]));return new o(this.field,d)},o.prototype.multiplyByMonomial=function(e,r){if(e<0)throw new Error("Invalid degree less than 0");if(0===r)return this.field.zero;for(var t=this.coefficients.length,c=new Uint8ClampedArray(t+e),s=0;s<t;s++)c[s]=this.field.multiply(this.coefficients[s],r);return new o(this.field,c)},o.prototype.evaluateAt=function(o){var e=0;if(0===o)return this.getCoefficient(0);var r=this.coefficients.length;if(1===o)return this.coefficients.forEach(function(o){e=t.addOrSubtractGF(e,o)}),e;e=this.coefficients[0];for(var c=1;c<r;c++)e=t.addOrSubtractGF(this.field.multiply(o,e),this.coefficients[c]);return e},o}();e.default=c},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(4),c=r(5),s=r(11),a=r(12);function d(o){var e=a.locate(o);if(!e)return null;for(var r=0,t=e;r<t.length;r++){var d=t[r],n=s.extract(o,d),l=c.decode(n.matrix);if(l)return{binaryData:l.bytes,data:l.text,chunks:l.chunks,version:l.version,location:{topRightCorner:n.mappingFunction(d.dimension,0),topLeftCorner:n.mappingFunction(0,0),bottomRightCorner:n.mappingFunction(d.dimension,d.dimension),bottomLeftCorner:n.mappingFunction(0,d.dimension),topRightFinderPattern:d.topRight,topLeftFinderPattern:d.topLeft,bottomLeftFinderPattern:d.bottomLeft,bottomRightAlignmentPattern:d.alignmentPattern}}}return null}var n={inversionAttempts:"attemptBoth"};function l(o,e,r,c){void 0===c&&(c={});var s=n;Object.keys(s||{}).forEach(function(o){s[o]=c[o]||s[o]});var a="attemptBoth"===s.inversionAttempts||"invertFirst"===s.inversionAttempts,l="onlyInvert"===s.inversionAttempts||"invertFirst"===s.inversionAttempts,i=t.binarize(o,e,r,a),B=i.binarized,k=i.inverted,u=d(l?k:B);return u||"attemptBoth"!==s.inversionAttempts&&"invertFirst"!==s.inversionAttempts||(u=d(l?B:k)),u}l.default=l,e.default=l},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(0);function c(o,e,r){return o<e?e:o>r?r:o}var s=function(){function o(o,e){this.width=o,this.data=new Uint8ClampedArray(o*e)}return o.prototype.get=function(o,e){return this.data[e*this.width+o]},o.prototype.set=function(o,e,r){this.data[e*this.width+o]=r},o}();e.binarize=function(o,e,r,a){if(o.length!==e*r*4)throw new Error("Malformed data passed to binarizer.");for(var d=new s(e,r),n=0;n<e;n++)for(var l=0;l<r;l++){var i=o[4*(l*e+n)+0],B=o[4*(l*e+n)+1],k=o[4*(l*e+n)+2];d.set(n,l,.2126*i+.7152*B+.0722*k)}for(var u=Math.ceil(e/8),C=Math.ceil(r/8),m=new s(u,C),f=0;f<C;f++)for(var w=0;w<u;w++){var P=0,v=1/0,h=0;for(l=0;l<8;l++)for(n=0;n<8;n++){var y=d.get(8*w+n,8*f+l);P+=y,v=Math.min(v,y),h=Math.max(h,y)}var p=P/Math.pow(8,2);if(h-v<=24&&(p=v/2,f>0&&w>0)){var b=(m.get(w,f-1)+2*m.get(w-1,f)+m.get(w-1,f-1))/4;v<b&&(p=b)}m.set(w,f,p)}var g=t.BitMatrix.createEmpty(e,r),x=null;for(a&&(x=t.BitMatrix.createEmpty(e,r)),f=0;f<C;f++)for(w=0;w<u;w++){for(var M=c(w,2,u-3),L=c(f,2,C-3),N=(P=0,-2);N<=2;N++)for(var I=-2;I<=2;I++)P+=m.get(M+N,L+I);var O=P/25;for(N=0;N<8;N++)for(I=0;I<8;I++){n=8*w+N,l=8*f+I;var z=d.get(n,l);g.set(n,l,z<=O),a&&x.set(n,l,!(z<=O))}}return a?{binarized:g,inverted:x}:{binarized:g}}},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(0),c=r(6),s=r(9),a=r(10);function d(o,e){for(var r=o^e,t=0;r;)t++,r&=r-1;return t}function n(o,e){return e<<1|o}var l=[{bits:21522,formatInfo:{errorCorrectionLevel:1,dataMask:0}},{bits:20773,formatInfo:{errorCorrectionLevel:1,dataMask:1}},{bits:24188,formatInfo:{errorCorrectionLevel:1,dataMask:2}},{bits:23371,formatInfo:{errorCorrectionLevel:1,dataMask:3}},{bits:17913,formatInfo:{errorCorrectionLevel:1,dataMask:4}},{bits:16590,formatInfo:{errorCorrectionLevel:1,dataMask:5}},{bits:20375,formatInfo:{errorCorrectionLevel:1,dataMask:6}},{bits:19104,formatInfo:{errorCorrectionLevel:1,dataMask:7}},{bits:30660,formatInfo:{errorCorrectionLevel:0,dataMask:0}},{bits:29427,formatInfo:{errorCorrectionLevel:0,dataMask:1}},{bits:32170,formatInfo:{errorCorrectionLevel:0,dataMask:2}},{bits:30877,formatInfo:{errorCorrectionLevel:0,dataMask:3}},{bits:26159,formatInfo:{errorCorrectionLevel:0,dataMask:4}},{bits:25368,formatInfo:{errorCorrectionLevel:0,dataMask:5}},{bits:27713,formatInfo:{errorCorrectionLevel:0,dataMask:6}},{bits:26998,formatInfo:{errorCorrectionLevel:0,dataMask:7}},{bits:5769,formatInfo:{errorCorrectionLevel:3,dataMask:0}},{bits:5054,formatInfo:{errorCorrectionLevel:3,dataMask:1}},{bits:7399,formatInfo:{errorCorrectionLevel:3,dataMask:2}},{bits:6608,formatInfo:{errorCorrectionLevel:3,dataMask:3}},{bits:1890,formatInfo:{errorCorrectionLevel:3,dataMask:4}},{bits:597,formatInfo:{errorCorrectionLevel:3,dataMask:5}},{bits:3340,formatInfo:{errorCorrectionLevel:3,dataMask:6}},{bits:2107,formatInfo:{errorCorrectionLevel:3,dataMask:7}},{bits:13663,formatInfo:{errorCorrectionLevel:2,dataMask:0}},{bits:12392,formatInfo:{errorCorrectionLevel:2,dataMask:1}},{bits:16177,formatInfo:{errorCorrectionLevel:2,dataMask:2}},{bits:14854,formatInfo:{errorCorrectionLevel:2,dataMask:3}},{bits:9396,formatInfo:{errorCorrectionLevel:2,dataMask:4}},{bits:8579,formatInfo:{errorCorrectionLevel:2,dataMask:5}},{bits:11994,formatInfo:{errorCorrectionLevel:2,dataMask:6}},{bits:11245,formatInfo:{errorCorrectionLevel:2,dataMask:7}}],i=[function(o){return(o.y+o.x)%2==0},function(o){return o.y%2==0},function(o){return o.x%3==0},function(o){return(o.y+o.x)%3==0},function(o){return(Math.floor(o.y/2)+Math.floor(o.x/3))%2==0},function(o){return o.x*o.y%2+o.x*o.y%3==0},function(o){return(o.y*o.x%2+o.y*o.x%3)%2==0},function(o){return((o.y+o.x)%2+o.y*o.x%3)%2==0}];function B(o){var e=function(o){var e=o.height,r=Math.floor((e-17)/4);if(r<=6)return a.VERSIONS[r-1];for(var t=0,c=5;c>=0;c--)for(var s=e-9;s>=e-11;s--)t=n(o.get(s,c),t);var l=0;for(s=5;s>=0;s--)for(c=e-9;c>=e-11;c--)l=n(o.get(s,c),l);for(var i,B=1/0,k=0,u=a.VERSIONS;k<u.length;k++){var C=u[k];if(C.infoBits===t||C.infoBits===l)return C;var m=d(t,C.infoBits);m<B&&(i=C,B=m),(m=d(l,C.infoBits))<B&&(i=C,B=m)}return B<=3?i:void 0}(o);if(!e)return null;var r=function(o){for(var e=0,r=0;r<=8;r++)6!==r&&(e=n(o.get(r,8),e));for(var t=7;t>=0;t--)6!==t&&(e=n(o.get(8,t),e));var c=o.height,s=0;for(t=c-1;t>=c-7;t--)s=n(o.get(8,t),s);for(r=c-8;r<c;r++)s=n(o.get(r,8),s);for(var a=1/0,i=null,B=0,k=l;B<k.length;B++){var u=k[B],C=u.bits,m=u.formatInfo;if(C===e||C===s)return m;var f=d(e,C);f<a&&(i=m,a=f),e!==s&&(f=d(s,C))<a&&(i=m,a=f)}return a<=3?i:null}(o);if(!r)return null;var B=function(o,e,r){var t=e.errorCorrectionLevels[r],c=[],s=0;if(t.ecBlocks.forEach(function(o){for(var e=0;e<o.numBlocks;e++)c.push({numDataCodewords:o.dataCodewordsPerBlock,codewords:[]}),s+=o.dataCodewordsPerBlock+t.ecCodewordsPerBlock}),o.length<s)return null;o=o.slice(0,s);for(var a=t.ecBlocks[0].dataCodewordsPerBlock,d=0;d<a;d++)for(var n=0,l=c;n<l.length;n++)l[n].codewords.push(o.shift());if(t.ecBlocks.length>1){var i=t.ecBlocks[0].numBlocks,B=t.ecBlocks[1].numBlocks;for(d=0;d<B;d++)c[i+d].codewords.push(o.shift())}for(;o.length>0;)for(var k=0,u=c;k<u.length;k++)u[k].codewords.push(o.shift());return c}(function(o,e,r){for(var c=i[r.dataMask],s=o.height,a=function(o){var e=17+4*o.versionNumber,r=t.BitMatrix.createEmpty(e,e);r.setRegion(0,0,9,9,!0),r.setRegion(e-8,0,8,9,!0),r.setRegion(0,e-8,9,8,!0);for(var c=0,s=o.alignmentPatternCenters;c<s.length;c++)for(var a=s[c],d=0,n=o.alignmentPatternCenters;d<n.length;d++){var l=n[d];6===a&&6===l||6===a&&l===e-7||a===e-7&&6===l||r.setRegion(a-2,l-2,5,5,!0)}return r.setRegion(6,9,1,e-17,!0),r.setRegion(9,6,e-17,1,!0),o.versionNumber>6&&(r.setRegion(e-11,0,3,6,!0),r.setRegion(0,e-11,6,3,!0)),r}(e),d=[],l=0,B=0,k=!0,u=s-1;u>0;u-=2){6===u&&u--;for(var C=0;C<s;C++)for(var m=k?s-1-C:C,f=0;f<2;f++){var w=u-f;if(!a.get(w,m)){B++;var P=o.get(w,m);c({y:m,x:w})&&(P=!P),l=n(P,l),8===B&&(d.push(l),B=0,l=0)}}k=!k}return d}(o,e,r),e,r.errorCorrectionLevel);if(!B)return null;for(var k=B.reduce(function(o,e){return o+e.numDataCodewords},0),u=new Uint8ClampedArray(k),C=0,m=0,f=B;m<f.length;m++){var w=f[m],P=s.decode(w.codewords,w.codewords.length-w.numDataCodewords);if(!P)return null;for(var v=0;v<w.numDataCodewords;v++)u[C++]=P[v]}try{return c.decode(u,e.versionNumber)}catch(o){return null}}e.decode=function(o){if(null==o)return null;var e=B(o);if(e)return e;for(var r=0;r<o.width;r++)for(var t=r+1;t<o.height;t++)o.get(r,t)!==o.get(t,r)&&(o.set(r,t,!o.get(r,t)),o.set(t,r,!o.get(t,r)));return B(o)}},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t,c,s=r(7),a=r(8);function d(o,e){for(var r=[],t="",c=[10,12,14][e],s=o.readBits(c);s>=3;){if((l=o.readBits(10))>=1e3)throw new Error("Invalid numeric value above 999");var a=Math.floor(l/100),d=Math.floor(l/10)%10,n=l%10;r.push(48+a,48+d,48+n),t+=a.toString()+d.toString()+n.toString(),s-=3}if(2===s){if((l=o.readBits(7))>=100)throw new Error("Invalid numeric value above 99");a=Math.floor(l/10),d=l%10,r.push(48+a,48+d),t+=a.toString()+d.toString()}else if(1===s){var l;if((l=o.readBits(4))>=10)throw new Error("Invalid numeric value above 9");r.push(48+l),t+=l.toString()}return{bytes:r,text:t}}!function(o){o.Numeric="numeric",o.Alphanumeric="alphanumeric",o.Byte="byte",o.Kanji="kanji",o.ECI="eci"}(t=e.Mode||(e.Mode={})),function(o){o[o.Terminator=0]="Terminator",o[o.Numeric=1]="Numeric",o[o.Alphanumeric=2]="Alphanumeric",o[o.Byte=4]="Byte",o[o.Kanji=8]="Kanji",o[o.ECI=7]="ECI"}(c||(c={}));var n=["0","1","2","3","4","5","6","7","8","9","A","B","C","D","E","F","G","H","I","J","K","L","M","N","O","P","Q","R","S","T","U","V","W","X","Y","Z"," ","$","%","*","+","-",".","/",":"];function l(o,e){for(var r=[],t="",c=[9,11,13][e],s=o.readBits(c);s>=2;){var a=o.readBits(11),d=Math.floor(a/45),l=a%45;r.push(n[d].charCodeAt(0),n[l].charCodeAt(0)),t+=n[d]+n[l],s-=2}return 1===s&&(d=o.readBits(6),r.push(n[d].charCodeAt(0)),t+=n[d]),{bytes:r,text:t}}function i(o,e){for(var r=[],t="",c=[8,16,16][e],s=o.readBits(c),a=0;a<s;a++){var d=o.readBits(8);r.push(d)}try{t+=decodeURIComponent(r.map(function(o){return"%"+("0"+o.toString(16)).substr(-2)}).join(""))}catch(o){}return{bytes:r,text:t}}function B(o,e){for(var r=[],t="",c=[8,10,12][e],s=o.readBits(c),d=0;d<s;d++){var n=o.readBits(13),l=Math.floor(n/192)<<8|n%192;l+=l<7936?33088:49472,r.push(l>>8,255&l),t+=String.fromCharCode(a.shiftJISTable[l])}return{bytes:r,text:t}}e.decode=function(o,e){for(var r,a,n,k,u=new s.BitStream(o),C=e<=9?0:e<=26?1:2,m={text:"",bytes:[],chunks:[],version:e};u.available()>=4;){var f=u.readBits(4);if(f===c.Terminator)return m;if(f===c.ECI)0===u.readBits(1)?m.chunks.push({type:t.ECI,assignmentNumber:u.readBits(7)}):0===u.readBits(1)?m.chunks.push({type:t.ECI,assignmentNumber:u.readBits(14)}):0===u.readBits(1)?m.chunks.push({type:t.ECI,assignmentNumber:u.readBits(21)}):m.chunks.push({type:t.ECI,assignmentNumber:-1});else if(f===c.Numeric){var w=d(u,C);m.text+=w.text,(r=m.bytes).push.apply(r,w.bytes),m.chunks.push({type:t.Numeric,text:w.text})}else if(f===c.Alphanumeric){var P=l(u,C);m.text+=P.text,(a=m.bytes).push.apply(a,P.bytes),m.chunks.push({type:t.Alphanumeric,text:P.text})}else if(f===c.Byte){var v=i(u,C);m.text+=v.text,(n=m.bytes).push.apply(n,v.bytes),m.chunks.push({type:t.Byte,bytes:v.bytes,text:v.text})}else if(f===c.Kanji){var h=B(u,C);m.text+=h.text,(k=m.bytes).push.apply(k,h.bytes),m.chunks.push({type:t.Kanji,bytes:h.bytes,text:h.text})}}if(0===u.available()||0===u.readBits(u.available()))return m}},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=function(){function o(o){this.byteOffset=0,this.bitOffset=0,this.bytes=o}return o.prototype.readBits=function(o){if(o<1||o>32||o>this.available())throw new Error("Cannot read "+o.toString()+" bits");var e=0;if(this.bitOffset>0){var r=8-this.bitOffset,t=o<r?o:r,c=255>>8-t<<(s=r-t);e=(this.bytes[this.byteOffset]&c)>>s,o-=t,this.bitOffset+=t,8===this.bitOffset&&(this.bitOffset=0,this.byteOffset++)}if(o>0){for(;o>=8;)e=e<<8|255&this.bytes[this.byteOffset],this.byteOffset++,o-=8;var s;o>0&&(c=255>>(s=8-o)<<s,e=e<<o|(this.bytes[this.byteOffset]&c)>>s,this.bitOffset+=o)}return e},o.prototype.available=function(){return 8*(this.bytes.length-this.byteOffset)-this.bitOffset},o}();e.BitStream=t},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0}),e.shiftJISTable={32:32,33:33,34:34,35:35,36:36,37:37,38:38,39:39,40:40,41:41,42:42,43:43,44:44,45:45,46:46,47:47,48:48,49:49,50:50,51:51,52:52,53:53,54:54,55:55,56:56,57:57,58:58,59:59,60:60,61:61,62:62,63:63,64:64,65:65,66:66,67:67,68:68,69:69,70:70,71:71,72:72,73:73,74:74,75:75,76:76,77:77,78:78,79:79,80:80,81:81,82:82,83:83,84:84,85:85,86:86,87:87,88:88,89:89,90:90,91:91,92:165,93:93,94:94,95:95,96:96,97:97,98:98,99:99,100:100,101:101,102:102,103:103,104:104,105:105,106:106,107:107,108:108,109:109,110:110,111:111,112:112,113:113,114:114,115:115,116:116,117:117,118:118,119:119,120:120,121:121,122:122,123:123,124:124,125:125,126:8254,33088:12288,33089:12289,33090:12290,33091:65292,33092:65294,33093:12539,33094:65306,33095:65307,33096:65311,33097:65281,33098:12443,33099:12444,33100:180,33101:65344,33102:168,33103:65342,33104:65507,33105:65343,33106:12541,33107:12542,33108:12445,33109:12446,33110:12291,33111:20189,33112:12293,33113:12294,33114:12295,33115:12540,33116:8213,33117:8208,33118:65295,33119:92,33120:12316,33121:8214,33122:65372,33123:8230,33124:8229,33125:8216,33126:8217,33127:8220,33128:8221,33129:65288,33130:65289,33131:12308,33132:12309,33133:65339,33134:65341,33135:65371,33136:65373,33137:12296,33138:12297,33139:12298,33140:12299,33141:12300,33142:12301,33143:12302,33144:12303,33145:12304,33146:12305,33147:65291,33148:8722,33149:177,33150:215,33152:247,33153:65309,33154:8800,33155:65308,33156:65310,33157:8806,33158:8807,33159:8734,33160:8756,33161:9794,33162:9792,33163:176,33164:8242,33165:8243,33166:8451,33167:65509,33168:65284,33169:162,33170:163,33171:65285,33172:65283,33173:65286,33174:65290,33175:65312,33176:167,33177:9734,33178:9733,33179:9675,33180:9679,33181:9678,33182:9671,33183:9670,33184:9633,33185:9632,33186:9651,33187:9650,33188:9661,33189:9660,33190:8251,33191:12306,33192:8594,33193:8592,33194:8593,33195:8595,33196:12307,33208:8712,33209:8715,33210:8838,33211:8839,33212:8834,33213:8835,33214:8746,33215:8745,33224:8743,33225:8744,33226:172,33227:8658,33228:8660,33229:8704,33230:8707,33242:8736,33243:8869,33244:8978,33245:8706,33246:8711,33247:8801,33248:8786,33249:8810,33250:8811,33251:8730,33252:8765,33253:8733,33254:8757,33255:8747,33256:8748,33264:8491,33265:8240,33266:9839,33267:9837,33268:9834,33269:8224,33270:8225,33271:182,33276:9711,33359:65296,33360:65297,33361:65298,33362:65299,33363:65300,33364:65301,33365:65302,33366:65303,33367:65304,33368:65305,33376:65313,33377:65314,33378:65315,33379:65316,33380:65317,33381:65318,33382:65319,33383:65320,33384:65321,33385:65322,33386:65323,33387:65324,33388:65325,33389:65326,33390:65327,33391:65328,33392:65329,33393:65330,33394:65331,33395:65332,33396:65333,33397:65334,33398:65335,33399:65336,33400:65337,33401:65338,33409:65345,33410:65346,33411:65347,33412:65348,33413:65349,33414:65350,33415:65351,33416:65352,33417:65353,33418:65354,33419:65355,33420:65356,33421:65357,33422:65358,33423:65359,33424:65360,33425:65361,33426:65362,33427:65363,33428:65364,33429:65365,33430:65366,33431:65367,33432:65368,33433:65369,33434:65370,33439:12353,33440:12354,33441:12355,33442:12356,33443:12357,33444:12358,33445:12359,33446:12360,33447:12361,33448:12362,33449:12363,33450:12364,33451:12365,33452:12366,33453:12367,33454:12368,33455:12369,33456:12370,33457:12371,33458:12372,33459:12373,33460:12374,33461:12375,33462:12376,33463:12377,33464:12378,33465:12379,33466:12380,33467:12381,33468:12382,33469:12383,33470:12384,33471:12385,33472:12386,33473:12387,33474:12388,33475:12389,33476:12390,33477:12391,33478:12392,33479:12393,33480:12394,33481:12395,33482:12396,33483:12397,33484:12398,33485:12399,33486:12400,33487:12401,33488:12402,33489:12403,33490:12404,33491:12405,33492:12406,33493:12407,33494:12408,33495:12409,33496:12410,33497:12411,33498:12412,33499:12413,33500:12414,33501:12415,33502:12416,33503:12417,33504:12418,33505:12419,33506:12420,33507:12421,33508:12422,33509:12423,33510:12424,33511:12425,33512:12426,33513:12427,33514:12428,33515:12429,33516:12430,33517:12431,33518:12432,33519:12433,33520:12434,33521:12435,33600:12449,33601:12450,33602:12451,33603:12452,33604:12453,33605:12454,33606:12455,33607:12456,33608:12457,33609:12458,33610:12459,33611:12460,33612:12461,33613:12462,33614:12463,33615:12464,33616:12465,33617:12466,33618:12467,33619:12468,33620:12469,33621:12470,33622:12471,33623:12472,33624:12473,33625:12474,33626:12475,33627:12476,33628:12477,33629:12478,33630:12479,33631:12480,33632:12481,33633:12482,33634:12483,33635:12484,33636:12485,33637:12486,33638:12487,33639:12488,33640:12489,33641:12490,33642:12491,33643:12492,33644:12493,33645:12494,33646:12495,33647:12496,33648:12497,33649:12498,33650:12499,33651:12500,33652:12501,33653:12502,33654:12503,33655:12504,33656:12505,33657:12506,33658:12507,33659:12508,33660:12509,33661:12510,33662:12511,33664:12512,33665:12513,33666:12514,33667:12515,33668:12516,33669:12517,33670:12518,33671:12519,33672:12520,33673:12521,33674:12522,33675:12523,33676:12524,33677:12525,33678:12526,33679:12527,33680:12528,33681:12529,33682:12530,33683:12531,33684:12532,33685:12533,33686:12534,33695:913,33696:914,33697:915,33698:916,33699:917,33700:918,33701:919,33702:920,33703:921,33704:922,33705:923,33706:924,33707:925,33708:926,33709:927,33710:928,33711:929,33712:931,33713:932,33714:933,33715:934,33716:935,33717:936,33718:937,33727:945,33728:946,33729:947,33730:948,33731:949,33732:950,33733:951,33734:952,33735:953,33736:954,33737:955,33738:956,33739:957,33740:958,33741:959,33742:960,33743:961,33744:963,33745:964,33746:965,33747:966,33748:967,33749:968,33750:969,33856:1040,33857:1041,33858:1042,33859:1043,33860:1044,33861:1045,33862:1025,33863:1046,33864:1047,33865:1048,33866:1049,33867:1050,33868:1051,33869:1052,33870:1053,33871:1054,33872:1055,33873:1056,33874:1057,33875:1058,33876:1059,33877:1060,33878:1061,33879:1062,33880:1063,33881:1064,33882:1065,33883:1066,33884:1067,33885:1068,33886:1069,33887:1070,33888:1071,33904:1072,33905:1073,33906:1074,33907:1075,33908:1076,33909:1077,33910:1105,33911:1078,33912:1079,33913:1080,33914:1081,33915:1082,33916:1083,33917:1084,33918:1085,33920:1086,33921:1087,33922:1088,33923:1089,33924:1090,33925:1091,33926:1092,33927:1093,33928:1094,33929:1095,33930:1096,33931:1097,33932:1098,33933:1099,33934:1100,33935:1101,33936:1102,33937:1103,33951:9472,33952:9474,33953:9484,33954:9488,33955:9496,33956:9492,33957:9500,33958:9516,33959:9508,33960:9524,33961:9532,33962:9473,33963:9475,33964:9487,33965:9491,33966:9499,33967:9495,33968:9507,33969:9523,33970:9515,33971:9531,33972:9547,33973:9504,33974:9519,33975:9512,33976:9527,33977:9535,33978:9501,33979:9520,33980:9509,33981:9528,33982:9538,34975:20124,34976:21782,34977:23043,34978:38463,34979:21696,34980:24859,34981:25384,34982:23030,34983:36898,34984:33909,34985:33564,34986:31312,34987:24746,34988:25569,34989:28197,34990:26093,34991:33894,34992:33446,34993:39925,34994:26771,34995:22311,34996:26017,34997:25201,34998:23451,34999:22992,35e3:34427,35001:39156,35002:32098,35003:32190,35004:39822,35005:25110,35006:31903,35007:34999,35008:23433,35009:24245,35010:25353,35011:26263,35012:26696,35013:38343,35014:38797,35015:26447,35016:20197,35017:20234,35018:20301,35019:20381,35020:20553,35021:22258,35022:22839,35023:22996,35024:23041,35025:23561,35026:24799,35027:24847,35028:24944,35029:26131,35030:26885,35031:28858,35032:30031,35033:30064,35034:31227,35035:32173,35036:32239,35037:32963,35038:33806,35039:34915,35040:35586,35041:36949,35042:36986,35043:21307,35044:20117,35045:20133,35046:22495,35047:32946,35048:37057,35049:30959,35050:19968,35051:22769,35052:28322,35053:36920,35054:31282,35055:33576,35056:33419,35057:39983,35058:20801,35059:21360,35060:21693,35061:21729,35062:22240,35063:23035,35064:24341,35065:39154,35066:28139,35067:32996,35068:34093,35136:38498,35137:38512,35138:38560,35139:38907,35140:21515,35141:21491,35142:23431,35143:28879,35144:32701,35145:36802,35146:38632,35147:21359,35148:40284,35149:31418,35150:19985,35151:30867,35152:33276,35153:28198,35154:22040,35155:21764,35156:27421,35157:34074,35158:39995,35159:23013,35160:21417,35161:28006,35162:29916,35163:38287,35164:22082,35165:20113,35166:36939,35167:38642,35168:33615,35169:39180,35170:21473,35171:21942,35172:23344,35173:24433,35174:26144,35175:26355,35176:26628,35177:27704,35178:27891,35179:27945,35180:29787,35181:30408,35182:31310,35183:38964,35184:33521,35185:34907,35186:35424,35187:37613,35188:28082,35189:30123,35190:30410,35191:39365,35192:24742,35193:35585,35194:36234,35195:38322,35196:27022,35197:21421,35198:20870,35200:22290,35201:22576,35202:22852,35203:23476,35204:24310,35205:24616,35206:25513,35207:25588,35208:27839,35209:28436,35210:28814,35211:28948,35212:29017,35213:29141,35214:29503,35215:32257,35216:33398,35217:33489,35218:34199,35219:36960,35220:37467,35221:40219,35222:22633,35223:26044,35224:27738,35225:29989,35226:20985,35227:22830,35228:22885,35229:24448,35230:24540,35231:25276,35232:26106,35233:27178,35234:27431,35235:27572,35236:29579,35237:32705,35238:35158,35239:40236,35240:40206,35241:40644,35242:23713,35243:27798,35244:33659,35245:20740,35246:23627,35247:25014,35248:33222,35249:26742,35250:29281,35251:20057,35252:20474,35253:21368,35254:24681,35255:28201,35256:31311,35257:38899,35258:19979,35259:21270,35260:20206,35261:20309,35262:20285,35263:20385,35264:20339,35265:21152,35266:21487,35267:22025,35268:22799,35269:23233,35270:23478,35271:23521,35272:31185,35273:26247,35274:26524,35275:26550,35276:27468,35277:27827,35278:28779,35279:29634,35280:31117,35281:31166,35282:31292,35283:31623,35284:33457,35285:33499,35286:33540,35287:33655,35288:33775,35289:33747,35290:34662,35291:35506,35292:22057,35293:36008,35294:36838,35295:36942,35296:38686,35297:34442,35298:20420,35299:23784,35300:25105,35301:29273,35302:30011,35303:33253,35304:33469,35305:34558,35306:36032,35307:38597,35308:39187,35309:39381,35310:20171,35311:20250,35312:35299,35313:22238,35314:22602,35315:22730,35316:24315,35317:24555,35318:24618,35319:24724,35320:24674,35321:25040,35322:25106,35323:25296,35324:25913,35392:39745,35393:26214,35394:26800,35395:28023,35396:28784,35397:30028,35398:30342,35399:32117,35400:33445,35401:34809,35402:38283,35403:38542,35404:35997,35405:20977,35406:21182,35407:22806,35408:21683,35409:23475,35410:23830,35411:24936,35412:27010,35413:28079,35414:30861,35415:33995,35416:34903,35417:35442,35418:37799,35419:39608,35420:28012,35421:39336,35422:34521,35423:22435,35424:26623,35425:34510,35426:37390,35427:21123,35428:22151,35429:21508,35430:24275,35431:25313,35432:25785,35433:26684,35434:26680,35435:27579,35436:29554,35437:30906,35438:31339,35439:35226,35440:35282,35441:36203,35442:36611,35443:37101,35444:38307,35445:38548,35446:38761,35447:23398,35448:23731,35449:27005,35450:38989,35451:38990,35452:25499,35453:31520,35454:27179,35456:27263,35457:26806,35458:39949,35459:28511,35460:21106,35461:21917,35462:24688,35463:25324,35464:27963,35465:28167,35466:28369,35467:33883,35468:35088,35469:36676,35470:19988,35471:39993,35472:21494,35473:26907,35474:27194,35475:38788,35476:26666,35477:20828,35478:31427,35479:33970,35480:37340,35481:37772,35482:22107,35483:40232,35484:26658,35485:33541,35486:33841,35487:31909,35488:21e3,35489:33477,35490:29926,35491:20094,35492:20355,35493:20896,35494:23506,35495:21002,35496:21208,35497:21223,35498:24059,35499:21914,35500:22570,35501:23014,35502:23436,35503:23448,35504:23515,35505:24178,35506:24185,35507:24739,35508:24863,35509:24931,35510:25022,35511:25563,35512:25954,35513:26577,35514:26707,35515:26874,35516:27454,35517:27475,35518:27735,35519:28450,35520:28567,35521:28485,35522:29872,35523:29976,35524:30435,35525:30475,35526:31487,35527:31649,35528:31777,35529:32233,35530:32566,35531:32752,35532:32925,35533:33382,35534:33694,35535:35251,35536:35532,35537:36011,35538:36996,35539:37969,35540:38291,35541:38289,35542:38306,35543:38501,35544:38867,35545:39208,35546:33304,35547:20024,35548:21547,35549:23736,35550:24012,35551:29609,35552:30284,35553:30524,35554:23721,35555:32747,35556:36107,35557:38593,35558:38929,35559:38996,35560:39e3,35561:20225,35562:20238,35563:21361,35564:21916,35565:22120,35566:22522,35567:22855,35568:23305,35569:23492,35570:23696,35571:24076,35572:24190,35573:24524,35574:25582,35575:26426,35576:26071,35577:26082,35578:26399,35579:26827,35580:26820,35648:27231,35649:24112,35650:27589,35651:27671,35652:27773,35653:30079,35654:31048,35655:23395,35656:31232,35657:32e3,35658:24509,35659:35215,35660:35352,35661:36020,35662:36215,35663:36556,35664:36637,35665:39138,35666:39438,35667:39740,35668:20096,35669:20605,35670:20736,35671:22931,35672:23452,35673:25135,35674:25216,35675:25836,35676:27450,35677:29344,35678:30097,35679:31047,35680:32681,35681:34811,35682:35516,35683:35696,35684:25516,35685:33738,35686:38816,35687:21513,35688:21507,35689:21931,35690:26708,35691:27224,35692:35440,35693:30759,35694:26485,35695:40653,35696:21364,35697:23458,35698:33050,35699:34384,35700:36870,35701:19992,35702:20037,35703:20167,35704:20241,35705:21450,35706:21560,35707:23470,35708:24339,35709:24613,35710:25937,35712:26429,35713:27714,35714:27762,35715:27875,35716:28792,35717:29699,35718:31350,35719:31406,35720:31496,35721:32026,35722:31998,35723:32102,35724:26087,35725:29275,35726:21435,35727:23621,35728:24040,35729:25298,35730:25312,35731:25369,35732:28192,35733:34394,35734:35377,35735:36317,35736:37624,35737:28417,35738:31142,35739:39770,35740:20136,35741:20139,35742:20140,35743:20379,35744:20384,35745:20689,35746:20807,35747:31478,35748:20849,35749:20982,35750:21332,35751:21281,35752:21375,35753:21483,35754:21932,35755:22659,35756:23777,35757:24375,35758:24394,35759:24623,35760:24656,35761:24685,35762:25375,35763:25945,35764:27211,35765:27841,35766:29378,35767:29421,35768:30703,35769:33016,35770:33029,35771:33288,35772:34126,35773:37111,35774:37857,35775:38911,35776:39255,35777:39514,35778:20208,35779:20957,35780:23597,35781:26241,35782:26989,35783:23616,35784:26354,35785:26997,35786:29577,35787:26704,35788:31873,35789:20677,35790:21220,35791:22343,35792:24062,35793:37670,35794:26020,35795:27427,35796:27453,35797:29748,35798:31105,35799:31165,35800:31563,35801:32202,35802:33465,35803:33740,35804:34943,35805:35167,35806:35641,35807:36817,35808:37329,35809:21535,35810:37504,35811:20061,35812:20534,35813:21477,35814:21306,35815:29399,35816:29590,35817:30697,35818:33510,35819:36527,35820:39366,35821:39368,35822:39378,35823:20855,35824:24858,35825:34398,35826:21936,35827:31354,35828:20598,35829:23507,35830:36935,35831:38533,35832:20018,35833:27355,35834:37351,35835:23633,35836:23624,35904:25496,35905:31391,35906:27795,35907:38772,35908:36705,35909:31402,35910:29066,35911:38536,35912:31874,35913:26647,35914:32368,35915:26705,35916:37740,35917:21234,35918:21531,35919:34219,35920:35347,35921:32676,35922:36557,35923:37089,35924:21350,35925:34952,35926:31041,35927:20418,35928:20670,35929:21009,35930:20804,35931:21843,35932:22317,35933:29674,35934:22411,35935:22865,35936:24418,35937:24452,35938:24693,35939:24950,35940:24935,35941:25001,35942:25522,35943:25658,35944:25964,35945:26223,35946:26690,35947:28179,35948:30054,35949:31293,35950:31995,35951:32076,35952:32153,35953:32331,35954:32619,35955:33550,35956:33610,35957:34509,35958:35336,35959:35427,35960:35686,35961:36605,35962:38938,35963:40335,35964:33464,35965:36814,35966:39912,35968:21127,35969:25119,35970:25731,35971:28608,35972:38553,35973:26689,35974:20625,35975:27424,35976:27770,35977:28500,35978:31348,35979:32080,35980:34880,35981:35363,35982:26376,35983:20214,35984:20537,35985:20518,35986:20581,35987:20860,35988:21048,35989:21091,35990:21927,35991:22287,35992:22533,35993:23244,35994:24314,35995:25010,35996:25080,35997:25331,35998:25458,35999:26908,36e3:27177,36001:29309,36002:29356,36003:29486,36004:30740,36005:30831,36006:32121,36007:30476,36008:32937,36009:35211,36010:35609,36011:36066,36012:36562,36013:36963,36014:37749,36015:38522,36016:38997,36017:39443,36018:40568,36019:20803,36020:21407,36021:21427,36022:24187,36023:24358,36024:28187,36025:28304,36026:29572,36027:29694,36028:32067,36029:33335,36030:35328,36031:35578,36032:38480,36033:20046,36034:20491,36035:21476,36036:21628,36037:22266,36038:22993,36039:23396,36040:24049,36041:24235,36042:24359,36043:25144,36044:25925,36045:26543,36046:28246,36047:29392,36048:31946,36049:34996,36050:32929,36051:32993,36052:33776,36053:34382,36054:35463,36055:36328,36056:37431,36057:38599,36058:39015,36059:40723,36060:20116,36061:20114,36062:20237,36063:21320,36064:21577,36065:21566,36066:23087,36067:24460,36068:24481,36069:24735,36070:26791,36071:27278,36072:29786,36073:30849,36074:35486,36075:35492,36076:35703,36077:37264,36078:20062,36079:39881,36080:20132,36081:20348,36082:20399,36083:20505,36084:20502,36085:20809,36086:20844,36087:21151,36088:21177,36089:21246,36090:21402,36091:21475,36092:21521,36160:21518,36161:21897,36162:22353,36163:22434,36164:22909,36165:23380,36166:23389,36167:23439,36168:24037,36169:24039,36170:24055,36171:24184,36172:24195,36173:24218,36174:24247,36175:24344,36176:24658,36177:24908,36178:25239,36179:25304,36180:25511,36181:25915,36182:26114,36183:26179,36184:26356,36185:26477,36186:26657,36187:26775,36188:27083,36189:27743,36190:27946,36191:28009,36192:28207,36193:28317,36194:30002,36195:30343,36196:30828,36197:31295,36198:31968,36199:32005,36200:32024,36201:32094,36202:32177,36203:32789,36204:32771,36205:32943,36206:32945,36207:33108,36208:33167,36209:33322,36210:33618,36211:34892,36212:34913,36213:35611,36214:36002,36215:36092,36216:37066,36217:37237,36218:37489,36219:30783,36220:37628,36221:38308,36222:38477,36224:38917,36225:39321,36226:39640,36227:40251,36228:21083,36229:21163,36230:21495,36231:21512,36232:22741,36233:25335,36234:28640,36235:35946,36236:36703,36237:40633,36238:20811,36239:21051,36240:21578,36241:22269,36242:31296,36243:37239,36244:40288,36245:40658,36246:29508,36247:28425,36248:33136,36249:29969,36250:24573,36251:24794,36252:39592,36253:29403,36254:36796,36255:27492,36256:38915,36257:20170,36258:22256,36259:22372,36260:22718,36261:23130,36262:24680,36263:25031,36264:26127,36265:26118,36266:26681,36267:26801,36268:28151,36269:30165,36270:32058,36271:33390,36272:39746,36273:20123,36274:20304,36275:21449,36276:21766,36277:23919,36278:24038,36279:24046,36280:26619,36281:27801,36282:29811,36283:30722,36284:35408,36285:37782,36286:35039,36287:22352,36288:24231,36289:25387,36290:20661,36291:20652,36292:20877,36293:26368,36294:21705,36295:22622,36296:22971,36297:23472,36298:24425,36299:25165,36300:25505,36301:26685,36302:27507,36303:28168,36304:28797,36305:37319,36306:29312,36307:30741,36308:30758,36309:31085,36310:25998,36311:32048,36312:33756,36313:35009,36314:36617,36315:38555,36316:21092,36317:22312,36318:26448,36319:32618,36320:36001,36321:20916,36322:22338,36323:38442,36324:22586,36325:27018,36326:32948,36327:21682,36328:23822,36329:22524,36330:30869,36331:40442,36332:20316,36333:21066,36334:21643,36335:25662,36336:26152,36337:26388,36338:26613,36339:31364,36340:31574,36341:32034,36342:37679,36343:26716,36344:39853,36345:31545,36346:21273,36347:20874,36348:21047,36416:23519,36417:25334,36418:25774,36419:25830,36420:26413,36421:27578,36422:34217,36423:38609,36424:30352,36425:39894,36426:25420,36427:37638,36428:39851,36429:30399,36430:26194,36431:19977,36432:20632,36433:21442,36434:23665,36435:24808,36436:25746,36437:25955,36438:26719,36439:29158,36440:29642,36441:29987,36442:31639,36443:32386,36444:34453,36445:35715,36446:36059,36447:37240,36448:39184,36449:26028,36450:26283,36451:27531,36452:20181,36453:20180,36454:20282,36455:20351,36456:21050,36457:21496,36458:21490,36459:21987,36460:22235,36461:22763,36462:22987,36463:22985,36464:23039,36465:23376,36466:23629,36467:24066,36468:24107,36469:24535,36470:24605,36471:25351,36472:25903,36473:23388,36474:26031,36475:26045,36476:26088,36477:26525,36478:27490,36480:27515,36481:27663,36482:29509,36483:31049,36484:31169,36485:31992,36486:32025,36487:32043,36488:32930,36489:33026,36490:33267,36491:35222,36492:35422,36493:35433,36494:35430,36495:35468,36496:35566,36497:36039,36498:36060,36499:38604,36500:39164,36501:27503,36502:20107,36503:20284,36504:20365,36505:20816,36506:23383,36507:23546,36508:24904,36509:25345,36510:26178,36511:27425,36512:28363,36513:27835,36514:29246,36515:29885,36516:30164,36517:30913,36518:31034,36519:32780,36520:32819,36521:33258,36522:33940,36523:36766,36524:27728,36525:40575,36526:24335,36527:35672,36528:40235,36529:31482,36530:36600,36531:23437,36532:38635,36533:19971,36534:21489,36535:22519,36536:22833,36537:23241,36538:23460,36539:24713,36540:28287,36541:28422,36542:30142,36543:36074,36544:23455,36545:34048,36546:31712,36547:20594,36548:26612,36549:33437,36550:23649,36551:34122,36552:32286,36553:33294,36554:20889,36555:23556,36556:25448,36557:36198,36558:26012,36559:29038,36560:31038,36561:32023,36562:32773,36563:35613,36564:36554,36565:36974,36566:34503,36567:37034,36568:20511,36569:21242,36570:23610,36571:26451,36572:28796,36573:29237,36574:37196,36575:37320,36576:37675,36577:33509,36578:23490,36579:24369,36580:24825,36581:20027,36582:21462,36583:23432,36584:25163,36585:26417,36586:27530,36587:29417,36588:29664,36589:31278,36590:33131,36591:36259,36592:37202,36593:39318,36594:20754,36595:21463,36596:21610,36597:23551,36598:25480,36599:27193,36600:32172,36601:38656,36602:22234,36603:21454,36604:21608,36672:23447,36673:23601,36674:24030,36675:20462,36676:24833,36677:25342,36678:27954,36679:31168,36680:31179,36681:32066,36682:32333,36683:32722,36684:33261,36685:33311,36686:33936,36687:34886,36688:35186,36689:35728,36690:36468,36691:36655,36692:36913,36693:37195,36694:37228,36695:38598,36696:37276,36697:20160,36698:20303,36699:20805,36700:21313,36701:24467,36702:25102,36703:26580,36704:27713,36705:28171,36706:29539,36707:32294,36708:37325,36709:37507,36710:21460,36711:22809,36712:23487,36713:28113,36714:31069,36715:32302,36716:31899,36717:22654,36718:29087,36719:20986,36720:34899,36721:36848,36722:20426,36723:23803,36724:26149,36725:30636,36726:31459,36727:33308,36728:39423,36729:20934,36730:24490,36731:26092,36732:26991,36733:27529,36734:28147,36736:28310,36737:28516,36738:30462,36739:32020,36740:24033,36741:36981,36742:37255,36743:38918,36744:20966,36745:21021,36746:25152,36747:26257,36748:26329,36749:28186,36750:24246,36751:32210,36752:32626,36753:26360,36754:34223,36755:34295,36756:35576,36757:21161,36758:21465,36759:22899,36760:24207,36761:24464,36762:24661,36763:37604,36764:38500,36765:20663,36766:20767,36767:21213,36768:21280,36769:21319,36770:21484,36771:21736,36772:21830,36773:21809,36774:22039,36775:22888,36776:22974,36777:23100,36778:23477,36779:23558,36780:23567,36781:23569,36782:23578,36783:24196,36784:24202,36785:24288,36786:24432,36787:25215,36788:25220,36789:25307,36790:25484,36791:25463,36792:26119,36793:26124,36794:26157,36795:26230,36796:26494,36797:26786,36798:27167,36799:27189,36800:27836,36801:28040,36802:28169,36803:28248,36804:28988,36805:28966,36806:29031,36807:30151,36808:30465,36809:30813,36810:30977,36811:31077,36812:31216,36813:31456,36814:31505,36815:31911,36816:32057,36817:32918,36818:33750,36819:33931,36820:34121,36821:34909,36822:35059,36823:35359,36824:35388,36825:35412,36826:35443,36827:35937,36828:36062,36829:37284,36830:37478,36831:37758,36832:37912,36833:38556,36834:38808,36835:19978,36836:19976,36837:19998,36838:20055,36839:20887,36840:21104,36841:22478,36842:22580,36843:22732,36844:23330,36845:24120,36846:24773,36847:25854,36848:26465,36849:26454,36850:27972,36851:29366,36852:30067,36853:31331,36854:33976,36855:35698,36856:37304,36857:37664,36858:22065,36859:22516,36860:39166,36928:25325,36929:26893,36930:27542,36931:29165,36932:32340,36933:32887,36934:33394,36935:35302,36936:39135,36937:34645,36938:36785,36939:23611,36940:20280,36941:20449,36942:20405,36943:21767,36944:23072,36945:23517,36946:23529,36947:24515,36948:24910,36949:25391,36950:26032,36951:26187,36952:26862,36953:27035,36954:28024,36955:28145,36956:30003,36957:30137,36958:30495,36959:31070,36960:31206,36961:32051,36962:33251,36963:33455,36964:34218,36965:35242,36966:35386,36967:36523,36968:36763,36969:36914,36970:37341,36971:38663,36972:20154,36973:20161,36974:20995,36975:22645,36976:22764,36977:23563,36978:29978,36979:23613,36980:33102,36981:35338,36982:36805,36983:38499,36984:38765,36985:31525,36986:35535,36987:38920,36988:37218,36989:22259,36990:21416,36992:36887,36993:21561,36994:22402,36995:24101,36996:25512,36997:27700,36998:28810,36999:30561,37e3:31883,37001:32736,37002:34928,37003:36930,37004:37204,37005:37648,37006:37656,37007:38543,37008:29790,37009:39620,37010:23815,37011:23913,37012:25968,37013:26530,37014:36264,37015:38619,37016:25454,37017:26441,37018:26905,37019:33733,37020:38935,37021:38592,37022:35070,37023:28548,37024:25722,37025:23544,37026:19990,37027:28716,37028:30045,37029:26159,37030:20932,37031:21046,37032:21218,37033:22995,37034:24449,37035:24615,37036:25104,37037:25919,37038:25972,37039:26143,37040:26228,37041:26866,37042:26646,37043:27491,37044:28165,37045:29298,37046:29983,37047:30427,37048:31934,37049:32854,37050:22768,37051:35069,37052:35199,37053:35488,37054:35475,37055:35531,37056:36893,37057:37266,37058:38738,37059:38745,37060:25993,37061:31246,37062:33030,37063:38587,37064:24109,37065:24796,37066:25114,37067:26021,37068:26132,37069:26512,37070:30707,37071:31309,37072:31821,37073:32318,37074:33034,37075:36012,37076:36196,37077:36321,37078:36447,37079:30889,37080:20999,37081:25305,37082:25509,37083:25666,37084:25240,37085:35373,37086:31363,37087:31680,37088:35500,37089:38634,37090:32118,37091:33292,37092:34633,37093:20185,37094:20808,37095:21315,37096:21344,37097:23459,37098:23554,37099:23574,37100:24029,37101:25126,37102:25159,37103:25776,37104:26643,37105:26676,37106:27849,37107:27973,37108:27927,37109:26579,37110:28508,37111:29006,37112:29053,37113:26059,37114:31359,37115:31661,37116:32218,37184:32330,37185:32680,37186:33146,37187:33307,37188:33337,37189:34214,37190:35438,37191:36046,37192:36341,37193:36984,37194:36983,37195:37549,37196:37521,37197:38275,37198:39854,37199:21069,37200:21892,37201:28472,37202:28982,37203:20840,37204:31109,37205:32341,37206:33203,37207:31950,37208:22092,37209:22609,37210:23720,37211:25514,37212:26366,37213:26365,37214:26970,37215:29401,37216:30095,37217:30094,37218:30990,37219:31062,37220:31199,37221:31895,37222:32032,37223:32068,37224:34311,37225:35380,37226:38459,37227:36961,37228:40736,37229:20711,37230:21109,37231:21452,37232:21474,37233:20489,37234:21930,37235:22766,37236:22863,37237:29245,37238:23435,37239:23652,37240:21277,37241:24803,37242:24819,37243:25436,37244:25475,37245:25407,37246:25531,37248:25805,37249:26089,37250:26361,37251:24035,37252:27085,37253:27133,37254:28437,37255:29157,37256:20105,37257:30185,37258:30456,37259:31379,37260:31967,37261:32207,37262:32156,37263:32865,37264:33609,37265:33624,37266:33900,37267:33980,37268:34299,37269:35013,37270:36208,37271:36865,37272:36973,37273:37783,37274:38684,37275:39442,37276:20687,37277:22679,37278:24974,37279:33235,37280:34101,37281:36104,37282:36896,37283:20419,37284:20596,37285:21063,37286:21363,37287:24687,37288:25417,37289:26463,37290:28204,37291:36275,37292:36895,37293:20439,37294:23646,37295:36042,37296:26063,37297:32154,37298:21330,37299:34966,37300:20854,37301:25539,37302:23384,37303:23403,37304:23562,37305:25613,37306:26449,37307:36956,37308:20182,37309:22810,37310:22826,37311:27760,37312:35409,37313:21822,37314:22549,37315:22949,37316:24816,37317:25171,37318:26561,37319:33333,37320:26965,37321:38464,37322:39364,37323:39464,37324:20307,37325:22534,37326:23550,37327:32784,37328:23729,37329:24111,37330:24453,37331:24608,37332:24907,37333:25140,37334:26367,37335:27888,37336:28382,37337:32974,37338:33151,37339:33492,37340:34955,37341:36024,37342:36864,37343:36910,37344:38538,37345:40667,37346:39899,37347:20195,37348:21488,37349:22823,37350:31532,37351:37261,37352:38988,37353:40441,37354:28381,37355:28711,37356:21331,37357:21828,37358:23429,37359:25176,37360:25246,37361:25299,37362:27810,37363:28655,37364:29730,37365:35351,37366:37944,37367:28609,37368:35582,37369:33592,37370:20967,37371:34552,37372:21482,37440:21481,37441:20294,37442:36948,37443:36784,37444:22890,37445:33073,37446:24061,37447:31466,37448:36799,37449:26842,37450:35895,37451:29432,37452:40008,37453:27197,37454:35504,37455:20025,37456:21336,37457:22022,37458:22374,37459:25285,37460:25506,37461:26086,37462:27470,37463:28129,37464:28251,37465:28845,37466:30701,37467:31471,37468:31658,37469:32187,37470:32829,37471:32966,37472:34507,37473:35477,37474:37723,37475:22243,37476:22727,37477:24382,37478:26029,37479:26262,37480:27264,37481:27573,37482:30007,37483:35527,37484:20516,37485:30693,37486:22320,37487:24347,37488:24677,37489:26234,37490:27744,37491:30196,37492:31258,37493:32622,37494:33268,37495:34584,37496:36933,37497:39347,37498:31689,37499:30044,37500:31481,37501:31569,37502:33988,37504:36880,37505:31209,37506:31378,37507:33590,37508:23265,37509:30528,37510:20013,37511:20210,37512:23449,37513:24544,37514:25277,37515:26172,37516:26609,37517:27880,37518:34411,37519:34935,37520:35387,37521:37198,37522:37619,37523:39376,37524:27159,37525:28710,37526:29482,37527:33511,37528:33879,37529:36015,37530:19969,37531:20806,37532:20939,37533:21899,37534:23541,37535:24086,37536:24115,37537:24193,37538:24340,37539:24373,37540:24427,37541:24500,37542:25074,37543:25361,37544:26274,37545:26397,37546:28526,37547:29266,37548:30010,37549:30522,37550:32884,37551:33081,37552:33144,37553:34678,37554:35519,37555:35548,37556:36229,37557:36339,37558:37530,37559:38263,37560:38914,37561:40165,37562:21189,37563:25431,37564:30452,37565:26389,37566:27784,37567:29645,37568:36035,37569:37806,37570:38515,37571:27941,37572:22684,37573:26894,37574:27084,37575:36861,37576:37786,37577:30171,37578:36890,37579:22618,37580:26626,37581:25524,37582:27131,37583:20291,37584:28460,37585:26584,37586:36795,37587:34086,37588:32180,37589:37716,37590:26943,37591:28528,37592:22378,37593:22775,37594:23340,37595:32044,37596:29226,37597:21514,37598:37347,37599:40372,37600:20141,37601:20302,37602:20572,37603:20597,37604:21059,37605:35998,37606:21576,37607:22564,37608:23450,37609:24093,37610:24213,37611:24237,37612:24311,37613:24351,37614:24716,37615:25269,37616:25402,37617:25552,37618:26799,37619:27712,37620:30855,37621:31118,37622:31243,37623:32224,37624:33351,37625:35330,37626:35558,37627:36420,37628:36883,37696:37048,37697:37165,37698:37336,37699:40718,37700:27877,37701:25688,37702:25826,37703:25973,37704:28404,37705:30340,37706:31515,37707:36969,37708:37841,37709:28346,37710:21746,37711:24505,37712:25764,37713:36685,37714:36845,37715:37444,37716:20856,37717:22635,37718:22825,37719:23637,37720:24215,37721:28155,37722:32399,37723:29980,37724:36028,37725:36578,37726:39003,37727:28857,37728:20253,37729:27583,37730:28593,37731:3e4,37732:38651,37733:20814,37734:21520,37735:22581,37736:22615,37737:22956,37738:23648,37739:24466,37740:26007,37741:26460,37742:28193,37743:30331,37744:33759,37745:36077,37746:36884,37747:37117,37748:37709,37749:30757,37750:30778,37751:21162,37752:24230,37753:22303,37754:22900,37755:24594,37756:20498,37757:20826,37758:20908,37760:20941,37761:20992,37762:21776,37763:22612,37764:22616,37765:22871,37766:23445,37767:23798,37768:23947,37769:24764,37770:25237,37771:25645,37772:26481,37773:26691,37774:26812,37775:26847,37776:30423,37777:28120,37778:28271,37779:28059,37780:28783,37781:29128,37782:24403,37783:30168,37784:31095,37785:31561,37786:31572,37787:31570,37788:31958,37789:32113,37790:21040,37791:33891,37792:34153,37793:34276,37794:35342,37795:35588,37796:35910,37797:36367,37798:36867,37799:36879,37800:37913,37801:38518,37802:38957,37803:39472,37804:38360,37805:20685,37806:21205,37807:21516,37808:22530,37809:23566,37810:24999,37811:25758,37812:27934,37813:30643,37814:31461,37815:33012,37816:33796,37817:36947,37818:37509,37819:23776,37820:40199,37821:21311,37822:24471,37823:24499,37824:28060,37825:29305,37826:30563,37827:31167,37828:31716,37829:27602,37830:29420,37831:35501,37832:26627,37833:27233,37834:20984,37835:31361,37836:26932,37837:23626,37838:40182,37839:33515,37840:23493,37841:37193,37842:28702,37843:22136,37844:23663,37845:24775,37846:25958,37847:27788,37848:35930,37849:36929,37850:38931,37851:21585,37852:26311,37853:37389,37854:22856,37855:37027,37856:20869,37857:20045,37858:20970,37859:34201,37860:35598,37861:28760,37862:25466,37863:37707,37864:26978,37865:39348,37866:32260,37867:30071,37868:21335,37869:26976,37870:36575,37871:38627,37872:27741,37873:20108,37874:23612,37875:24336,37876:36841,37877:21250,37878:36049,37879:32905,37880:34425,37881:24319,37882:26085,37883:20083,37884:20837,37952:22914,37953:23615,37954:38894,37955:20219,37956:22922,37957:24525,37958:35469,37959:28641,37960:31152,37961:31074,37962:23527,37963:33905,37964:29483,37965:29105,37966:24180,37967:24565,37968:25467,37969:25754,37970:29123,37971:31896,37972:20035,37973:24316,37974:20043,37975:22492,37976:22178,37977:24745,37978:28611,37979:32013,37980:33021,37981:33075,37982:33215,37983:36786,37984:35223,37985:34468,37986:24052,37987:25226,37988:25773,37989:35207,37990:26487,37991:27874,37992:27966,37993:29750,37994:30772,37995:23110,37996:32629,37997:33453,37998:39340,37999:20467,38e3:24259,38001:25309,38002:25490,38003:25943,38004:26479,38005:30403,38006:29260,38007:32972,38008:32954,38009:36649,38010:37197,38011:20493,38012:22521,38013:23186,38014:26757,38016:26995,38017:29028,38018:29437,38019:36023,38020:22770,38021:36064,38022:38506,38023:36889,38024:34687,38025:31204,38026:30695,38027:33833,38028:20271,38029:21093,38030:21338,38031:25293,38032:26575,38033:27850,38034:30333,38035:31636,38036:31893,38037:33334,38038:34180,38039:36843,38040:26333,38041:28448,38042:29190,38043:32283,38044:33707,38045:39361,38046:40614,38047:20989,38048:31665,38049:30834,38050:31672,38051:32903,38052:31560,38053:27368,38054:24161,38055:32908,38056:30033,38057:30048,38058:20843,38059:37474,38060:28300,38061:30330,38062:37271,38063:39658,38064:20240,38065:32624,38066:25244,38067:31567,38068:38309,38069:40169,38070:22138,38071:22617,38072:34532,38073:38588,38074:20276,38075:21028,38076:21322,38077:21453,38078:21467,38079:24070,38080:25644,38081:26001,38082:26495,38083:27710,38084:27726,38085:29256,38086:29359,38087:29677,38088:30036,38089:32321,38090:33324,38091:34281,38092:36009,38093:31684,38094:37318,38095:29033,38096:38930,38097:39151,38098:25405,38099:26217,38100:30058,38101:30436,38102:30928,38103:34115,38104:34542,38105:21290,38106:21329,38107:21542,38108:22915,38109:24199,38110:24444,38111:24754,38112:25161,38113:25209,38114:25259,38115:26e3,38116:27604,38117:27852,38118:30130,38119:30382,38120:30865,38121:31192,38122:32203,38123:32631,38124:32933,38125:34987,38126:35513,38127:36027,38128:36991,38129:38750,38130:39131,38131:27147,38132:31800,38133:20633,38134:23614,38135:24494,38136:26503,38137:27608,38138:29749,38139:30473,38140:32654,38208:40763,38209:26570,38210:31255,38211:21305,38212:30091,38213:39661,38214:24422,38215:33181,38216:33777,38217:32920,38218:24380,38219:24517,38220:30050,38221:31558,38222:36924,38223:26727,38224:23019,38225:23195,38226:32016,38227:30334,38228:35628,38229:20469,38230:24426,38231:27161,38232:27703,38233:28418,38234:29922,38235:31080,38236:34920,38237:35413,38238:35961,38239:24287,38240:25551,38241:30149,38242:31186,38243:33495,38244:37672,38245:37618,38246:33948,38247:34541,38248:39981,38249:21697,38250:24428,38251:25996,38252:27996,38253:28693,38254:36007,38255:36051,38256:38971,38257:25935,38258:29942,38259:19981,38260:20184,38261:22496,38262:22827,38263:23142,38264:23500,38265:20904,38266:24067,38267:24220,38268:24598,38269:25206,38270:25975,38272:26023,38273:26222,38274:28014,38275:29238,38276:31526,38277:33104,38278:33178,38279:33433,38280:35676,38281:36e3,38282:36070,38283:36212,38284:38428,38285:38468,38286:20398,38287:25771,38288:27494,38289:33310,38290:33889,38291:34154,38292:37096,38293:23553,38294:26963,38295:39080,38296:33914,38297:34135,38298:20239,38299:21103,38300:24489,38301:24133,38302:26381,38303:31119,38304:33145,38305:35079,38306:35206,38307:28149,38308:24343,38309:25173,38310:27832,38311:20175,38312:29289,38313:39826,38314:20998,38315:21563,38316:22132,38317:22707,38318:24996,38319:25198,38320:28954,38321:22894,38322:31881,38323:31966,38324:32027,38325:38640,38326:25991,38327:32862,38328:19993,38329:20341,38330:20853,38331:22592,38332:24163,38333:24179,38334:24330,38335:26564,38336:20006,38337:34109,38338:38281,38339:38491,38340:31859,38341:38913,38342:20731,38343:22721,38344:30294,38345:30887,38346:21029,38347:30629,38348:34065,38349:31622,38350:20559,38351:22793,38352:29255,38353:31687,38354:32232,38355:36794,38356:36820,38357:36941,38358:20415,38359:21193,38360:23081,38361:24321,38362:38829,38363:20445,38364:33303,38365:37610,38366:22275,38367:25429,38368:27497,38369:29995,38370:35036,38371:36628,38372:31298,38373:21215,38374:22675,38375:24917,38376:25098,38377:26286,38378:27597,38379:31807,38380:33769,38381:20515,38382:20472,38383:21253,38384:21574,38385:22577,38386:22857,38387:23453,38388:23792,38389:23791,38390:23849,38391:24214,38392:25265,38393:25447,38394:25918,38395:26041,38396:26379,38464:27861,38465:27873,38466:28921,38467:30770,38468:32299,38469:32990,38470:33459,38471:33804,38472:34028,38473:34562,38474:35090,38475:35370,38476:35914,38477:37030,38478:37586,38479:39165,38480:40179,38481:40300,38482:20047,38483:20129,38484:20621,38485:21078,38486:22346,38487:22952,38488:24125,38489:24536,38490:24537,38491:25151,38492:26292,38493:26395,38494:26576,38495:26834,38496:20882,38497:32033,38498:32938,38499:33192,38500:35584,38501:35980,38502:36031,38503:37502,38504:38450,38505:21536,38506:38956,38507:21271,38508:20693,38509:21340,38510:22696,38511:25778,38512:26420,38513:29287,38514:30566,38515:31302,38516:37350,38517:21187,38518:27809,38519:27526,38520:22528,38521:24140,38522:22868,38523:26412,38524:32763,38525:20961,38526:30406,38528:25705,38529:30952,38530:39764,38531:40635,38532:22475,38533:22969,38534:26151,38535:26522,38536:27598,38537:21737,38538:27097,38539:24149,38540:33180,38541:26517,38542:39850,38543:26622,38544:40018,38545:26717,38546:20134,38547:20451,38548:21448,38549:25273,38550:26411,38551:27819,38552:36804,38553:20397,38554:32365,38555:40639,38556:19975,38557:24930,38558:28288,38559:28459,38560:34067,38561:21619,38562:26410,38563:39749,38564:24051,38565:31637,38566:23724,38567:23494,38568:34588,38569:28234,38570:34001,38571:31252,38572:33032,38573:22937,38574:31885,38575:27665,38576:30496,38577:21209,38578:22818,38579:28961,38580:29279,38581:30683,38582:38695,38583:40289,38584:26891,38585:23167,38586:23064,38587:20901,38588:21517,38589:21629,38590:26126,38591:30431,38592:36855,38593:37528,38594:40180,38595:23018,38596:29277,38597:28357,38598:20813,38599:26825,38600:32191,38601:32236,38602:38754,38603:40634,38604:25720,38605:27169,38606:33538,38607:22916,38608:23391,38609:27611,38610:29467,38611:30450,38612:32178,38613:32791,38614:33945,38615:20786,38616:26408,38617:40665,38618:30446,38619:26466,38620:21247,38621:39173,38622:23588,38623:25147,38624:31870,38625:36016,38626:21839,38627:24758,38628:32011,38629:38272,38630:21249,38631:20063,38632:20918,38633:22812,38634:29242,38635:32822,38636:37326,38637:24357,38638:30690,38639:21380,38640:24441,38641:32004,38642:34220,38643:35379,38644:36493,38645:38742,38646:26611,38647:34222,38648:37971,38649:24841,38650:24840,38651:27833,38652:30290,38720:35565,38721:36664,38722:21807,38723:20305,38724:20778,38725:21191,38726:21451,38727:23461,38728:24189,38729:24736,38730:24962,38731:25558,38732:26377,38733:26586,38734:28263,38735:28044,38736:29494,38737:29495,38738:30001,38739:31056,38740:35029,38741:35480,38742:36938,38743:37009,38744:37109,38745:38596,38746:34701,38747:22805,38748:20104,38749:20313,38750:19982,38751:35465,38752:36671,38753:38928,38754:20653,38755:24188,38756:22934,38757:23481,38758:24248,38759:25562,38760:25594,38761:25793,38762:26332,38763:26954,38764:27096,38765:27915,38766:28342,38767:29076,38768:29992,38769:31407,38770:32650,38771:32768,38772:33865,38773:33993,38774:35201,38775:35617,38776:36362,38777:36965,38778:38525,38779:39178,38780:24958,38781:25233,38782:27442,38784:27779,38785:28020,38786:32716,38787:32764,38788:28096,38789:32645,38790:34746,38791:35064,38792:26469,38793:33713,38794:38972,38795:38647,38796:27931,38797:32097,38798:33853,38799:37226,38800:20081,38801:21365,38802:23888,38803:27396,38804:28651,38805:34253,38806:34349,38807:35239,38808:21033,38809:21519,38810:23653,38811:26446,38812:26792,38813:29702,38814:29827,38815:30178,38816:35023,38817:35041,38818:37324,38819:38626,38820:38520,38821:24459,38822:29575,38823:31435,38824:33870,38825:25504,38826:30053,38827:21129,38828:27969,38829:28316,38830:29705,38831:30041,38832:30827,38833:31890,38834:38534,38835:31452,38836:40845,38837:20406,38838:24942,38839:26053,38840:34396,38841:20102,38842:20142,38843:20698,38844:20001,38845:20940,38846:23534,38847:26009,38848:26753,38849:28092,38850:29471,38851:30274,38852:30637,38853:31260,38854:31975,38855:33391,38856:35538,38857:36988,38858:37327,38859:38517,38860:38936,38861:21147,38862:32209,38863:20523,38864:21400,38865:26519,38866:28107,38867:29136,38868:29747,38869:33256,38870:36650,38871:38563,38872:40023,38873:40607,38874:29792,38875:22593,38876:28057,38877:32047,38878:39006,38879:20196,38880:20278,38881:20363,38882:20919,38883:21169,38884:23994,38885:24604,38886:29618,38887:31036,38888:33491,38889:37428,38890:38583,38891:38646,38892:38666,38893:40599,38894:40802,38895:26278,38896:27508,38897:21015,38898:21155,38899:28872,38900:35010,38901:24265,38902:24651,38903:24976,38904:28451,38905:29001,38906:31806,38907:32244,38908:32879,38976:34030,38977:36899,38978:37676,38979:21570,38980:39791,38981:27347,38982:28809,38983:36034,38984:36335,38985:38706,38986:21172,38987:23105,38988:24266,38989:24324,38990:26391,38991:27004,38992:27028,38993:28010,38994:28431,38995:29282,38996:29436,38997:31725,38998:32769,38999:32894,39e3:34635,39001:37070,39002:20845,39003:40595,39004:31108,39005:32907,39006:37682,39007:35542,39008:20525,39009:21644,39010:35441,39011:27498,39012:36036,39013:33031,39014:24785,39015:26528,39016:40434,39017:20121,39018:20120,39019:39952,39020:35435,39021:34241,39022:34152,39023:26880,39024:28286,39025:30871,39026:33109,39071:24332,39072:19984,39073:19989,39074:20010,39075:20017,39076:20022,39077:20028,39078:20031,39079:20034,39080:20054,39081:20056,39082:20098,39083:20101,39084:35947,39085:20106,39086:33298,39087:24333,39088:20110,39089:20126,39090:20127,39091:20128,39092:20130,39093:20144,39094:20147,39095:20150,39096:20174,39097:20173,39098:20164,39099:20166,39100:20162,39101:20183,39102:20190,39103:20205,39104:20191,39105:20215,39106:20233,39107:20314,39108:20272,39109:20315,39110:20317,39111:20311,39112:20295,39113:20342,39114:20360,39115:20367,39116:20376,39117:20347,39118:20329,39119:20336,39120:20369,39121:20335,39122:20358,39123:20374,39124:20760,39125:20436,39126:20447,39127:20430,39128:20440,39129:20443,39130:20433,39131:20442,39132:20432,39133:20452,39134:20453,39135:20506,39136:20520,39137:20500,39138:20522,39139:20517,39140:20485,39141:20252,39142:20470,39143:20513,39144:20521,39145:20524,39146:20478,39147:20463,39148:20497,39149:20486,39150:20547,39151:20551,39152:26371,39153:20565,39154:20560,39155:20552,39156:20570,39157:20566,39158:20588,39159:20600,39160:20608,39161:20634,39162:20613,39163:20660,39164:20658,39232:20681,39233:20682,39234:20659,39235:20674,39236:20694,39237:20702,39238:20709,39239:20717,39240:20707,39241:20718,39242:20729,39243:20725,39244:20745,39245:20737,39246:20738,39247:20758,39248:20757,39249:20756,39250:20762,39251:20769,39252:20794,39253:20791,39254:20796,39255:20795,39256:20799,39257:20800,39258:20818,39259:20812,39260:20820,39261:20834,39262:31480,39263:20841,39264:20842,39265:20846,39266:20864,39267:20866,39268:22232,39269:20876,39270:20873,39271:20879,39272:20881,39273:20883,39274:20885,39275:20886,39276:20900,39277:20902,39278:20898,39279:20905,39280:20906,39281:20907,39282:20915,39283:20913,39284:20914,39285:20912,39286:20917,39287:20925,39288:20933,39289:20937,39290:20955,39291:20960,39292:34389,39293:20969,39294:20973,39296:20976,39297:20981,39298:20990,39299:20996,39300:21003,39301:21012,39302:21006,39303:21031,39304:21034,39305:21038,39306:21043,39307:21049,39308:21071,39309:21060,39310:21067,39311:21068,39312:21086,39313:21076,39314:21098,39315:21108,39316:21097,39317:21107,39318:21119,39319:21117,39320:21133,39321:21140,39322:21138,39323:21105,39324:21128,39325:21137,39326:36776,39327:36775,39328:21164,39329:21165,39330:21180,39331:21173,39332:21185,39333:21197,39334:21207,39335:21214,39336:21219,39337:21222,39338:39149,39339:21216,39340:21235,39341:21237,39342:21240,39343:21241,39344:21254,39345:21256,39346:30008,39347:21261,39348:21264,39349:21263,39350:21269,39351:21274,39352:21283,39353:21295,39354:21297,39355:21299,39356:21304,39357:21312,39358:21318,39359:21317,39360:19991,39361:21321,39362:21325,39363:20950,39364:21342,39365:21353,39366:21358,39367:22808,39368:21371,39369:21367,39370:21378,39371:21398,39372:21408,39373:21414,39374:21413,39375:21422,39376:21424,39377:21430,39378:21443,39379:31762,39380:38617,39381:21471,39382:26364,39383:29166,39384:21486,39385:21480,39386:21485,39387:21498,39388:21505,39389:21565,39390:21568,39391:21548,39392:21549,39393:21564,39394:21550,39395:21558,39396:21545,39397:21533,39398:21582,39399:21647,39400:21621,39401:21646,39402:21599,39403:21617,39404:21623,39405:21616,39406:21650,39407:21627,39408:21632,39409:21622,39410:21636,39411:21648,39412:21638,39413:21703,39414:21666,39415:21688,39416:21669,39417:21676,39418:21700,39419:21704,39420:21672,39488:21675,39489:21698,39490:21668,39491:21694,39492:21692,39493:21720,39494:21733,39495:21734,39496:21775,39497:21780,39498:21757,39499:21742,39500:21741,39501:21754,39502:21730,39503:21817,39504:21824,39505:21859,39506:21836,39507:21806,39508:21852,39509:21829,39510:21846,39511:21847,39512:21816,39513:21811,39514:21853,39515:21913,39516:21888,39517:21679,39518:21898,39519:21919,39520:21883,39521:21886,39522:21912,39523:21918,39524:21934,39525:21884,39526:21891,39527:21929,39528:21895,39529:21928,39530:21978,39531:21957,39532:21983,39533:21956,39534:21980,39535:21988,39536:21972,39537:22036,39538:22007,39539:22038,39540:22014,39541:22013,39542:22043,39543:22009,39544:22094,39545:22096,39546:29151,39547:22068,39548:22070,39549:22066,39550:22072,39552:22123,39553:22116,39554:22063,39555:22124,39556:22122,39557:22150,39558:22144,39559:22154,39560:22176,39561:22164,39562:22159,39563:22181,39564:22190,39565:22198,39566:22196,39567:22210,39568:22204,39569:22209,39570:22211,39571:22208,39572:22216,39573:22222,39574:22225,39575:22227,39576:22231,39577:22254,39578:22265,39579:22272,39580:22271,39581:22276,39582:22281,39583:22280,39584:22283,39585:22285,39586:22291,39587:22296,39588:22294,39589:21959,39590:22300,39591:22310,39592:22327,39593:22328,39594:22350,39595:22331,39596:22336,39597:22351,39598:22377,39599:22464,39600:22408,39601:22369,39602:22399,39603:22409,39604:22419,39605:22432,39606:22451,39607:22436,39608:22442,39609:22448,39610:22467,39611:22470,39612:22484,39613:22482,39614:22483,39615:22538,39616:22486,39617:22499,39618:22539,39619:22553,39620:22557,39621:22642,39622:22561,39623:22626,39624:22603,39625:22640,39626:27584,39627:22610,39628:22589,39629:22649,39630:22661,39631:22713,39632:22687,39633:22699,39634:22714,39635:22750,39636:22715,39637:22712,39638:22702,39639:22725,39640:22739,39641:22737,39642:22743,39643:22745,39644:22744,39645:22757,39646:22748,39647:22756,39648:22751,39649:22767,39650:22778,39651:22777,39652:22779,39653:22780,39654:22781,39655:22786,39656:22794,39657:22800,39658:22811,39659:26790,39660:22821,39661:22828,39662:22829,39663:22834,39664:22840,39665:22846,39666:31442,39667:22869,39668:22864,39669:22862,39670:22874,39671:22872,39672:22882,39673:22880,39674:22887,39675:22892,39676:22889,39744:22904,39745:22913,39746:22941,39747:20318,39748:20395,39749:22947,39750:22962,39751:22982,39752:23016,39753:23004,39754:22925,39755:23001,39756:23002,39757:23077,39758:23071,39759:23057,39760:23068,39761:23049,39762:23066,39763:23104,39764:23148,39765:23113,39766:23093,39767:23094,39768:23138,39769:23146,39770:23194,39771:23228,39772:23230,39773:23243,39774:23234,39775:23229,39776:23267,39777:23255,39778:23270,39779:23273,39780:23254,39781:23290,39782:23291,39783:23308,39784:23307,39785:23318,39786:23346,39787:23248,39788:23338,39789:23350,39790:23358,39791:23363,39792:23365,39793:23360,39794:23377,39795:23381,39796:23386,39797:23387,39798:23397,39799:23401,39800:23408,39801:23411,39802:23413,39803:23416,39804:25992,39805:23418,39806:23424,39808:23427,39809:23462,39810:23480,39811:23491,39812:23495,39813:23497,39814:23508,39815:23504,39816:23524,39817:23526,39818:23522,39819:23518,39820:23525,39821:23531,39822:23536,39823:23542,39824:23539,39825:23557,39826:23559,39827:23560,39828:23565,39829:23571,39830:23584,39831:23586,39832:23592,39833:23608,39834:23609,39835:23617,39836:23622,39837:23630,39838:23635,39839:23632,39840:23631,39841:23409,39842:23660,39843:23662,39844:20066,39845:23670,39846:23673,39847:23692,39848:23697,39849:23700,39850:22939,39851:23723,39852:23739,39853:23734,39854:23740,39855:23735,39856:23749,39857:23742,39858:23751,39859:23769,39860:23785,39861:23805,39862:23802,39863:23789,39864:23948,39865:23786,39866:23819,39867:23829,39868:23831,39869:23900,39870:23839,39871:23835,39872:23825,39873:23828,39874:23842,39875:23834,39876:23833,39877:23832,39878:23884,39879:23890,39880:23886,39881:23883,39882:23916,39883:23923,39884:23926,39885:23943,39886:23940,39887:23938,39888:23970,39889:23965,39890:23980,39891:23982,39892:23997,39893:23952,39894:23991,39895:23996,39896:24009,39897:24013,39898:24019,39899:24018,39900:24022,39901:24027,39902:24043,39903:24050,39904:24053,39905:24075,39906:24090,39907:24089,39908:24081,39909:24091,39910:24118,39911:24119,39912:24132,39913:24131,39914:24128,39915:24142,39916:24151,39917:24148,39918:24159,39919:24162,39920:24164,39921:24135,39922:24181,39923:24182,39924:24186,39925:40636,39926:24191,39927:24224,39928:24257,39929:24258,39930:24264,39931:24272,39932:24271,4e4:24278,40001:24291,40002:24285,40003:24282,40004:24283,40005:24290,40006:24289,40007:24296,40008:24297,40009:24300,40010:24305,40011:24307,40012:24304,40013:24308,40014:24312,40015:24318,40016:24323,40017:24329,40018:24413,40019:24412,40020:24331,40021:24337,40022:24342,40023:24361,40024:24365,40025:24376,40026:24385,40027:24392,40028:24396,40029:24398,40030:24367,40031:24401,40032:24406,40033:24407,40034:24409,40035:24417,40036:24429,40037:24435,40038:24439,40039:24451,40040:24450,40041:24447,40042:24458,40043:24456,40044:24465,40045:24455,40046:24478,40047:24473,40048:24472,40049:24480,40050:24488,40051:24493,40052:24508,40053:24534,40054:24571,40055:24548,40056:24568,40057:24561,40058:24541,40059:24755,40060:24575,40061:24609,40062:24672,40064:24601,40065:24592,40066:24617,40067:24590,40068:24625,40069:24603,40070:24597,40071:24619,40072:24614,40073:24591,40074:24634,40075:24666,40076:24641,40077:24682,40078:24695,40079:24671,40080:24650,40081:24646,40082:24653,40083:24675,40084:24643,40085:24676,40086:24642,40087:24684,40088:24683,40089:24665,40090:24705,40091:24717,40092:24807,40093:24707,40094:24730,40095:24708,40096:24731,40097:24726,40098:24727,40099:24722,40100:24743,40101:24715,40102:24801,40103:24760,40104:24800,40105:24787,40106:24756,40107:24560,40108:24765,40109:24774,40110:24757,40111:24792,40112:24909,40113:24853,40114:24838,40115:24822,40116:24823,40117:24832,40118:24820,40119:24826,40120:24835,40121:24865,40122:24827,40123:24817,40124:24845,40125:24846,40126:24903,40127:24894,40128:24872,40129:24871,40130:24906,40131:24895,40132:24892,40133:24876,40134:24884,40135:24893,40136:24898,40137:24900,40138:24947,40139:24951,40140:24920,40141:24921,40142:24922,40143:24939,40144:24948,40145:24943,40146:24933,40147:24945,40148:24927,40149:24925,40150:24915,40151:24949,40152:24985,40153:24982,40154:24967,40155:25004,40156:24980,40157:24986,40158:24970,40159:24977,40160:25003,40161:25006,40162:25036,40163:25034,40164:25033,40165:25079,40166:25032,40167:25027,40168:25030,40169:25018,40170:25035,40171:32633,40172:25037,40173:25062,40174:25059,40175:25078,40176:25082,40177:25076,40178:25087,40179:25085,40180:25084,40181:25086,40182:25088,40183:25096,40184:25097,40185:25101,40186:25100,40187:25108,40188:25115,40256:25118,40257:25121,40258:25130,40259:25134,40260:25136,40261:25138,40262:25139,40263:25153,40264:25166,40265:25182,40266:25187,40267:25179,40268:25184,40269:25192,40270:25212,40271:25218,40272:25225,40273:25214,40274:25234,40275:25235,40276:25238,40277:25300,40278:25219,40279:25236,40280:25303,40281:25297,40282:25275,40283:25295,40284:25343,40285:25286,40286:25812,40287:25288,40288:25308,40289:25292,40290:25290,40291:25282,40292:25287,40293:25243,40294:25289,40295:25356,40296:25326,40297:25329,40298:25383,40299:25346,40300:25352,40301:25327,40302:25333,40303:25424,40304:25406,40305:25421,40306:25628,40307:25423,40308:25494,40309:25486,40310:25472,40311:25515,40312:25462,40313:25507,40314:25487,40315:25481,40316:25503,40317:25525,40318:25451,40320:25449,40321:25534,40322:25577,40323:25536,40324:25542,40325:25571,40326:25545,40327:25554,40328:25590,40329:25540,40330:25622,40331:25652,40332:25606,40333:25619,40334:25638,40335:25654,40336:25885,40337:25623,40338:25640,40339:25615,40340:25703,40341:25711,40342:25718,40343:25678,40344:25898,40345:25749,40346:25747,40347:25765,40348:25769,40349:25736,40350:25788,40351:25818,40352:25810,40353:25797,40354:25799,40355:25787,40356:25816,40357:25794,40358:25841,40359:25831,40360:33289,40361:25824,40362:25825,40363:25260,40364:25827,40365:25839,40366:25900,40367:25846,40368:25844,40369:25842,40370:25850,40371:25856,40372:25853,40373:25880,40374:25884,40375:25861,40376:25892,40377:25891,40378:25899,40379:25908,40380:25909,40381:25911,40382:25910,40383:25912,40384:30027,40385:25928,40386:25942,40387:25941,40388:25933,40389:25944,40390:25950,40391:25949,40392:25970,40393:25976,40394:25986,40395:25987,40396:35722,40397:26011,40398:26015,40399:26027,40400:26039,40401:26051,40402:26054,40403:26049,40404:26052,40405:26060,40406:26066,40407:26075,40408:26073,40409:26080,40410:26081,40411:26097,40412:26482,40413:26122,40414:26115,40415:26107,40416:26483,40417:26165,40418:26166,40419:26164,40420:26140,40421:26191,40422:26180,40423:26185,40424:26177,40425:26206,40426:26205,40427:26212,40428:26215,40429:26216,40430:26207,40431:26210,40432:26224,40433:26243,40434:26248,40435:26254,40436:26249,40437:26244,40438:26264,40439:26269,40440:26305,40441:26297,40442:26313,40443:26302,40444:26300,40512:26308,40513:26296,40514:26326,40515:26330,40516:26336,40517:26175,40518:26342,40519:26345,40520:26352,40521:26357,40522:26359,40523:26383,40524:26390,40525:26398,40526:26406,40527:26407,40528:38712,40529:26414,40530:26431,40531:26422,40532:26433,40533:26424,40534:26423,40535:26438,40536:26462,40537:26464,40538:26457,40539:26467,40540:26468,40541:26505,40542:26480,40543:26537,40544:26492,40545:26474,40546:26508,40547:26507,40548:26534,40549:26529,40550:26501,40551:26551,40552:26607,40553:26548,40554:26604,40555:26547,40556:26601,40557:26552,40558:26596,40559:26590,40560:26589,40561:26594,40562:26606,40563:26553,40564:26574,40565:26566,40566:26599,40567:27292,40568:26654,40569:26694,40570:26665,40571:26688,40572:26701,40573:26674,40574:26702,40576:26803,40577:26667,40578:26713,40579:26723,40580:26743,40581:26751,40582:26783,40583:26767,40584:26797,40585:26772,40586:26781,40587:26779,40588:26755,40589:27310,40590:26809,40591:26740,40592:26805,40593:26784,40594:26810,40595:26895,40596:26765,40597:26750,40598:26881,40599:26826,40600:26888,40601:26840,40602:26914,40603:26918,40604:26849,40605:26892,40606:26829,40607:26836,40608:26855,40609:26837,40610:26934,40611:26898,40612:26884,40613:26839,40614:26851,40615:26917,40616:26873,40617:26848,40618:26863,40619:26920,40620:26922,40621:26906,40622:26915,40623:26913,40624:26822,40625:27001,40626:26999,40627:26972,40628:27e3,40629:26987,40630:26964,40631:27006,40632:26990,40633:26937,40634:26996,40635:26941,40636:26969,40637:26928,40638:26977,40639:26974,40640:26973,40641:27009,40642:26986,40643:27058,40644:27054,40645:27088,40646:27071,40647:27073,40648:27091,40649:27070,40650:27086,40651:23528,40652:27082,40653:27101,40654:27067,40655:27075,40656:27047,40657:27182,40658:27025,40659:27040,40660:27036,40661:27029,40662:27060,40663:27102,40664:27112,40665:27138,40666:27163,40667:27135,40668:27402,40669:27129,40670:27122,40671:27111,40672:27141,40673:27057,40674:27166,40675:27117,40676:27156,40677:27115,40678:27146,40679:27154,40680:27329,40681:27171,40682:27155,40683:27204,40684:27148,40685:27250,40686:27190,40687:27256,40688:27207,40689:27234,40690:27225,40691:27238,40692:27208,40693:27192,40694:27170,40695:27280,40696:27277,40697:27296,40698:27268,40699:27298,40700:27299,40768:27287,40769:34327,40770:27323,40771:27331,40772:27330,40773:27320,40774:27315,40775:27308,40776:27358,40777:27345,40778:27359,40779:27306,40780:27354,40781:27370,40782:27387,40783:27397,40784:34326,40785:27386,40786:27410,40787:27414,40788:39729,40789:27423,40790:27448,40791:27447,40792:30428,40793:27449,40794:39150,40795:27463,40796:27459,40797:27465,40798:27472,40799:27481,40800:27476,40801:27483,40802:27487,40803:27489,40804:27512,40805:27513,40806:27519,40807:27520,40808:27524,40809:27523,40810:27533,40811:27544,40812:27541,40813:27550,40814:27556,40815:27562,40816:27563,40817:27567,40818:27570,40819:27569,40820:27571,40821:27575,40822:27580,40823:27590,40824:27595,40825:27603,40826:27615,40827:27628,40828:27627,40829:27635,40830:27631,40832:40638,40833:27656,40834:27667,40835:27668,40836:27675,40837:27684,40838:27683,40839:27742,40840:27733,40841:27746,40842:27754,40843:27778,40844:27789,40845:27802,40846:27777,40847:27803,40848:27774,40849:27752,40850:27763,40851:27794,40852:27792,40853:27844,40854:27889,40855:27859,40856:27837,40857:27863,40858:27845,40859:27869,40860:27822,40861:27825,40862:27838,40863:27834,40864:27867,40865:27887,40866:27865,40867:27882,40868:27935,40869:34893,40870:27958,40871:27947,40872:27965,40873:27960,40874:27929,40875:27957,40876:27955,40877:27922,40878:27916,40879:28003,40880:28051,40881:28004,40882:27994,40883:28025,40884:27993,40885:28046,40886:28053,40887:28644,40888:28037,40889:28153,40890:28181,40891:28170,40892:28085,40893:28103,40894:28134,40895:28088,40896:28102,40897:28140,40898:28126,40899:28108,40900:28136,40901:28114,40902:28101,40903:28154,40904:28121,40905:28132,40906:28117,40907:28138,40908:28142,40909:28205,40910:28270,40911:28206,40912:28185,40913:28274,40914:28255,40915:28222,40916:28195,40917:28267,40918:28203,40919:28278,40920:28237,40921:28191,40922:28227,40923:28218,40924:28238,40925:28196,40926:28415,40927:28189,40928:28216,40929:28290,40930:28330,40931:28312,40932:28361,40933:28343,40934:28371,40935:28349,40936:28335,40937:28356,40938:28338,40939:28372,40940:28373,40941:28303,40942:28325,40943:28354,40944:28319,40945:28481,40946:28433,40947:28748,40948:28396,40949:28408,40950:28414,40951:28479,40952:28402,40953:28465,40954:28399,40955:28466,40956:28364,161:65377,162:65378,163:65379,164:65380,165:65381,166:65382,167:65383,168:65384,169:65385,170:65386,171:65387,172:65388,173:65389,174:65390,175:65391,176:65392,177:65393,178:65394,179:65395,180:65396,181:65397,182:65398,183:65399,184:65400,185:65401,186:65402,187:65403,188:65404,189:65405,190:65406,191:65407,192:65408,193:65409,194:65410,195:65411,196:65412,197:65413,198:65414,199:65415,200:65416,201:65417,202:65418,203:65419,204:65420,205:65421,206:65422,207:65423,208:65424,209:65425,210:65426,211:65427,212:65428,213:65429,214:65430,215:65431,216:65432,217:65433,218:65434,219:65435,220:65436,221:65437,222:65438,223:65439,57408:28478,57409:28435,57410:28407,57411:28550,57412:28538,57413:28536,57414:28545,57415:28544,57416:28527,57417:28507,57418:28659,57419:28525,57420:28546,57421:28540,57422:28504,57423:28558,57424:28561,57425:28610,57426:28518,57427:28595,57428:28579,57429:28577,57430:28580,57431:28601,57432:28614,57433:28586,57434:28639,57435:28629,57436:28652,57437:28628,57438:28632,57439:28657,57440:28654,57441:28635,57442:28681,57443:28683,57444:28666,57445:28689,57446:28673,57447:28687,57448:28670,57449:28699,57450:28698,57451:28532,57452:28701,57453:28696,57454:28703,57455:28720,57456:28734,57457:28722,57458:28753,57459:28771,57460:28825,57461:28818,57462:28847,57463:28913,57464:28844,57465:28856,57466:28851,57467:28846,57468:28895,57469:28875,57470:28893,57472:28889,57473:28937,57474:28925,57475:28956,57476:28953,57477:29029,57478:29013,57479:29064,57480:29030,57481:29026,57482:29004,57483:29014,57484:29036,57485:29071,57486:29179,57487:29060,57488:29077,57489:29096,57490:29100,57491:29143,57492:29113,57493:29118,57494:29138,57495:29129,57496:29140,57497:29134,57498:29152,57499:29164,57500:29159,57501:29173,57502:29180,57503:29177,57504:29183,57505:29197,57506:29200,57507:29211,57508:29224,57509:29229,57510:29228,57511:29232,57512:29234,57513:29243,57514:29244,57515:29247,57516:29248,57517:29254,57518:29259,57519:29272,57520:29300,57521:29310,57522:29314,57523:29313,57524:29319,57525:29330,57526:29334,57527:29346,57528:29351,57529:29369,57530:29362,57531:29379,57532:29382,57533:29380,57534:29390,57535:29394,57536:29410,57537:29408,57538:29409,57539:29433,57540:29431,57541:20495,57542:29463,57543:29450,57544:29468,57545:29462,57546:29469,57547:29492,57548:29487,57549:29481,57550:29477,57551:29502,57552:29518,57553:29519,57554:40664,57555:29527,57556:29546,57557:29544,57558:29552,57559:29560,57560:29557,57561:29563,57562:29562,57563:29640,57564:29619,57565:29646,57566:29627,57567:29632,57568:29669,57569:29678,57570:29662,57571:29858,57572:29701,57573:29807,57574:29733,57575:29688,57576:29746,57577:29754,57578:29781,57579:29759,57580:29791,57581:29785,57582:29761,57583:29788,57584:29801,57585:29808,57586:29795,57587:29802,57588:29814,57589:29822,57590:29835,57591:29854,57592:29863,57593:29898,57594:29903,57595:29908,57596:29681,57664:29920,57665:29923,57666:29927,57667:29929,57668:29934,57669:29938,57670:29936,57671:29937,57672:29944,57673:29943,57674:29956,57675:29955,57676:29957,57677:29964,57678:29966,57679:29965,57680:29973,57681:29971,57682:29982,57683:29990,57684:29996,57685:30012,57686:30020,57687:30029,57688:30026,57689:30025,57690:30043,57691:30022,57692:30042,57693:30057,57694:30052,57695:30055,57696:30059,57697:30061,57698:30072,57699:30070,57700:30086,57701:30087,57702:30068,57703:30090,57704:30089,57705:30082,57706:30100,57707:30106,57708:30109,57709:30117,57710:30115,57711:30146,57712:30131,57713:30147,57714:30133,57715:30141,57716:30136,57717:30140,57718:30129,57719:30157,57720:30154,57721:30162,57722:30169,57723:30179,57724:30174,57725:30206,57726:30207,57728:30204,57729:30209,57730:30192,57731:30202,57732:30194,57733:30195,57734:30219,57735:30221,57736:30217,57737:30239,57738:30247,57739:30240,57740:30241,57741:30242,57742:30244,57743:30260,57744:30256,57745:30267,57746:30279,57747:30280,57748:30278,57749:30300,57750:30296,57751:30305,57752:30306,57753:30312,57754:30313,57755:30314,57756:30311,57757:30316,57758:30320,57759:30322,57760:30326,57761:30328,57762:30332,57763:30336,57764:30339,57765:30344,57766:30347,57767:30350,57768:30358,57769:30355,57770:30361,57771:30362,57772:30384,57773:30388,57774:30392,57775:30393,57776:30394,57777:30402,57778:30413,57779:30422,57780:30418,57781:30430,57782:30433,57783:30437,57784:30439,57785:30442,57786:34351,57787:30459,57788:30472,57789:30471,57790:30468,57791:30505,57792:30500,57793:30494,57794:30501,57795:30502,57796:30491,57797:30519,57798:30520,57799:30535,57800:30554,57801:30568,57802:30571,57803:30555,57804:30565,57805:30591,57806:30590,57807:30585,57808:30606,57809:30603,57810:30609,57811:30624,57812:30622,57813:30640,57814:30646,57815:30649,57816:30655,57817:30652,57818:30653,57819:30651,57820:30663,57821:30669,57822:30679,57823:30682,57824:30684,57825:30691,57826:30702,57827:30716,57828:30732,57829:30738,57830:31014,57831:30752,57832:31018,57833:30789,57834:30862,57835:30836,57836:30854,57837:30844,57838:30874,57839:30860,57840:30883,57841:30901,57842:30890,57843:30895,57844:30929,57845:30918,57846:30923,57847:30932,57848:30910,57849:30908,57850:30917,57851:30922,57852:30956,57920:30951,57921:30938,57922:30973,57923:30964,57924:30983,57925:30994,57926:30993,57927:31001,57928:31020,57929:31019,57930:31040,57931:31072,57932:31063,57933:31071,57934:31066,57935:31061,57936:31059,57937:31098,57938:31103,57939:31114,57940:31133,57941:31143,57942:40779,57943:31146,57944:31150,57945:31155,57946:31161,57947:31162,57948:31177,57949:31189,57950:31207,57951:31212,57952:31201,57953:31203,57954:31240,57955:31245,57956:31256,57957:31257,57958:31264,57959:31263,57960:31104,57961:31281,57962:31291,57963:31294,57964:31287,57965:31299,57966:31319,57967:31305,57968:31329,57969:31330,57970:31337,57971:40861,57972:31344,57973:31353,57974:31357,57975:31368,57976:31383,57977:31381,57978:31384,57979:31382,57980:31401,57981:31432,57982:31408,57984:31414,57985:31429,57986:31428,57987:31423,57988:36995,57989:31431,57990:31434,57991:31437,57992:31439,57993:31445,57994:31443,57995:31449,57996:31450,57997:31453,57998:31457,57999:31458,58e3:31462,58001:31469,58002:31472,58003:31490,58004:31503,58005:31498,58006:31494,58007:31539,58008:31512,58009:31513,58010:31518,58011:31541,58012:31528,58013:31542,58014:31568,58015:31610,58016:31492,58017:31565,58018:31499,58019:31564,58020:31557,58021:31605,58022:31589,58023:31604,58024:31591,58025:31600,58026:31601,58027:31596,58028:31598,58029:31645,58030:31640,58031:31647,58032:31629,58033:31644,58034:31642,58035:31627,58036:31634,58037:31631,58038:31581,58039:31641,58040:31691,58041:31681,58042:31692,58043:31695,58044:31668,58045:31686,58046:31709,58047:31721,58048:31761,58049:31764,58050:31718,58051:31717,58052:31840,58053:31744,58054:31751,58055:31763,58056:31731,58057:31735,58058:31767,58059:31757,58060:31734,58061:31779,58062:31783,58063:31786,58064:31775,58065:31799,58066:31787,58067:31805,58068:31820,58069:31811,58070:31828,58071:31823,58072:31808,58073:31824,58074:31832,58075:31839,58076:31844,58077:31830,58078:31845,58079:31852,58080:31861,58081:31875,58082:31888,58083:31908,58084:31917,58085:31906,58086:31915,58087:31905,58088:31912,58089:31923,58090:31922,58091:31921,58092:31918,58093:31929,58094:31933,58095:31936,58096:31941,58097:31938,58098:31960,58099:31954,58100:31964,58101:31970,58102:39739,58103:31983,58104:31986,58105:31988,58106:31990,58107:31994,58108:32006,58176:32002,58177:32028,58178:32021,58179:32010,58180:32069,58181:32075,58182:32046,58183:32050,58184:32063,58185:32053,58186:32070,58187:32115,58188:32086,58189:32078,58190:32114,58191:32104,58192:32110,58193:32079,58194:32099,58195:32147,58196:32137,58197:32091,58198:32143,58199:32125,58200:32155,58201:32186,58202:32174,58203:32163,58204:32181,58205:32199,58206:32189,58207:32171,58208:32317,58209:32162,58210:32175,58211:32220,58212:32184,58213:32159,58214:32176,58215:32216,58216:32221,58217:32228,58218:32222,58219:32251,58220:32242,58221:32225,58222:32261,58223:32266,58224:32291,58225:32289,58226:32274,58227:32305,58228:32287,58229:32265,58230:32267,58231:32290,58232:32326,58233:32358,58234:32315,58235:32309,58236:32313,58237:32323,58238:32311,58240:32306,58241:32314,58242:32359,58243:32349,58244:32342,58245:32350,58246:32345,58247:32346,58248:32377,58249:32362,58250:32361,58251:32380,58252:32379,58253:32387,58254:32213,58255:32381,58256:36782,58257:32383,58258:32392,58259:32393,58260:32396,58261:32402,58262:32400,58263:32403,58264:32404,58265:32406,58266:32398,58267:32411,58268:32412,58269:32568,58270:32570,58271:32581,58272:32588,58273:32589,58274:32590,58275:32592,58276:32593,58277:32597,58278:32596,58279:32600,58280:32607,58281:32608,58282:32616,58283:32617,58284:32615,58285:32632,58286:32642,58287:32646,58288:32643,58289:32648,58290:32647,58291:32652,58292:32660,58293:32670,58294:32669,58295:32666,58296:32675,58297:32687,58298:32690,58299:32697,58300:32686,58301:32694,58302:32696,58303:35697,58304:32709,58305:32710,58306:32714,58307:32725,58308:32724,58309:32737,58310:32742,58311:32745,58312:32755,58313:32761,58314:39132,58315:32774,58316:32772,58317:32779,58318:32786,58319:32792,58320:32793,58321:32796,58322:32801,58323:32808,58324:32831,58325:32827,58326:32842,58327:32838,58328:32850,58329:32856,58330:32858,58331:32863,58332:32866,58333:32872,58334:32883,58335:32882,58336:32880,58337:32886,58338:32889,58339:32893,58340:32895,58341:32900,58342:32902,58343:32901,58344:32923,58345:32915,58346:32922,58347:32941,58348:20880,58349:32940,58350:32987,58351:32997,58352:32985,58353:32989,58354:32964,58355:32986,58356:32982,58357:33033,58358:33007,58359:33009,58360:33051,58361:33065,58362:33059,58363:33071,58364:33099,58432:38539,58433:33094,58434:33086,58435:33107,58436:33105,58437:33020,58438:33137,58439:33134,58440:33125,58441:33126,58442:33140,58443:33155,58444:33160,58445:33162,58446:33152,58447:33154,58448:33184,58449:33173,58450:33188,58451:33187,58452:33119,58453:33171,58454:33193,58455:33200,58456:33205,58457:33214,58458:33208,58459:33213,58460:33216,58461:33218,58462:33210,58463:33225,58464:33229,58465:33233,58466:33241,58467:33240,58468:33224,58469:33242,58470:33247,58471:33248,58472:33255,58473:33274,58474:33275,58475:33278,58476:33281,58477:33282,58478:33285,58479:33287,58480:33290,58481:33293,58482:33296,58483:33302,58484:33321,58485:33323,58486:33336,58487:33331,58488:33344,58489:33369,58490:33368,58491:33373,58492:33370,58493:33375,58494:33380,58496:33378,58497:33384,58498:33386,58499:33387,58500:33326,58501:33393,58502:33399,58503:33400,58504:33406,58505:33421,58506:33426,58507:33451,58508:33439,58509:33467,58510:33452,58511:33505,58512:33507,58513:33503,58514:33490,58515:33524,58516:33523,58517:33530,58518:33683,58519:33539,58520:33531,58521:33529,58522:33502,58523:33542,58524:33500,58525:33545,58526:33497,58527:33589,58528:33588,58529:33558,58530:33586,58531:33585,58532:33600,58533:33593,58534:33616,58535:33605,58536:33583,58537:33579,58538:33559,58539:33560,58540:33669,58541:33690,58542:33706,58543:33695,58544:33698,58545:33686,58546:33571,58547:33678,58548:33671,58549:33674,58550:33660,58551:33717,58552:33651,58553:33653,58554:33696,58555:33673,58556:33704,58557:33780,58558:33811,58559:33771,58560:33742,58561:33789,58562:33795,58563:33752,58564:33803,58565:33729,58566:33783,58567:33799,58568:33760,58569:33778,58570:33805,58571:33826,58572:33824,58573:33725,58574:33848,58575:34054,58576:33787,58577:33901,58578:33834,58579:33852,58580:34138,58581:33924,58582:33911,58583:33899,58584:33965,58585:33902,58586:33922,58587:33897,58588:33862,58589:33836,58590:33903,58591:33913,58592:33845,58593:33994,58594:33890,58595:33977,58596:33983,58597:33951,58598:34009,58599:33997,58600:33979,58601:34010,58602:34e3,58603:33985,58604:33990,58605:34006,58606:33953,58607:34081,58608:34047,58609:34036,58610:34071,58611:34072,58612:34092,58613:34079,58614:34069,58615:34068,58616:34044,58617:34112,58618:34147,58619:34136,58620:34120,58688:34113,58689:34306,58690:34123,58691:34133,58692:34176,58693:34212,58694:34184,58695:34193,58696:34186,58697:34216,58698:34157,58699:34196,58700:34203,58701:34282,58702:34183,58703:34204,58704:34167,58705:34174,58706:34192,58707:34249,58708:34234,58709:34255,58710:34233,58711:34256,58712:34261,58713:34269,58714:34277,58715:34268,58716:34297,58717:34314,58718:34323,58719:34315,58720:34302,58721:34298,58722:34310,58723:34338,58724:34330,58725:34352,58726:34367,58727:34381,58728:20053,58729:34388,58730:34399,58731:34407,58732:34417,58733:34451,58734:34467,58735:34473,58736:34474,58737:34443,58738:34444,58739:34486,58740:34479,58741:34500,58742:34502,58743:34480,58744:34505,58745:34851,58746:34475,58747:34516,58748:34526,58749:34537,58750:34540,58752:34527,58753:34523,58754:34543,58755:34578,58756:34566,58757:34568,58758:34560,58759:34563,58760:34555,58761:34577,58762:34569,58763:34573,58764:34553,58765:34570,58766:34612,58767:34623,58768:34615,58769:34619,58770:34597,58771:34601,58772:34586,58773:34656,58774:34655,58775:34680,58776:34636,58777:34638,58778:34676,58779:34647,58780:34664,58781:34670,58782:34649,58783:34643,58784:34659,58785:34666,58786:34821,58787:34722,58788:34719,58789:34690,58790:34735,58791:34763,58792:34749,58793:34752,58794:34768,58795:38614,58796:34731,58797:34756,58798:34739,58799:34759,58800:34758,58801:34747,58802:34799,58803:34802,58804:34784,58805:34831,58806:34829,58807:34814,58808:34806,58809:34807,58810:34830,58811:34770,58812:34833,58813:34838,58814:34837,58815:34850,58816:34849,58817:34865,58818:34870,58819:34873,58820:34855,58821:34875,58822:34884,58823:34882,58824:34898,58825:34905,58826:34910,58827:34914,58828:34923,58829:34945,58830:34942,58831:34974,58832:34933,58833:34941,58834:34997,58835:34930,58836:34946,58837:34967,58838:34962,58839:34990,58840:34969,58841:34978,58842:34957,58843:34980,58844:34992,58845:35007,58846:34993,58847:35011,58848:35012,58849:35028,58850:35032,58851:35033,58852:35037,58853:35065,58854:35074,58855:35068,58856:35060,58857:35048,58858:35058,58859:35076,58860:35084,58861:35082,58862:35091,58863:35139,58864:35102,58865:35109,58866:35114,58867:35115,58868:35137,58869:35140,58870:35131,58871:35126,58872:35128,58873:35148,58874:35101,58875:35168,58876:35166,58944:35174,58945:35172,58946:35181,58947:35178,58948:35183,58949:35188,58950:35191,58951:35198,58952:35203,58953:35208,58954:35210,58955:35219,58956:35224,58957:35233,58958:35241,58959:35238,58960:35244,58961:35247,58962:35250,58963:35258,58964:35261,58965:35263,58966:35264,58967:35290,58968:35292,58969:35293,58970:35303,58971:35316,58972:35320,58973:35331,58974:35350,58975:35344,58976:35340,58977:35355,58978:35357,58979:35365,58980:35382,58981:35393,58982:35419,58983:35410,58984:35398,58985:35400,58986:35452,58987:35437,58988:35436,58989:35426,58990:35461,58991:35458,58992:35460,58993:35496,58994:35489,58995:35473,58996:35493,58997:35494,58998:35482,58999:35491,59e3:35524,59001:35533,59002:35522,59003:35546,59004:35563,59005:35571,59006:35559,59008:35556,59009:35569,59010:35604,59011:35552,59012:35554,59013:35575,59014:35550,59015:35547,59016:35596,59017:35591,59018:35610,59019:35553,59020:35606,59021:35600,59022:35607,59023:35616,59024:35635,59025:38827,59026:35622,59027:35627,59028:35646,59029:35624,59030:35649,59031:35660,59032:35663,59033:35662,59034:35657,59035:35670,59036:35675,59037:35674,59038:35691,59039:35679,59040:35692,59041:35695,59042:35700,59043:35709,59044:35712,59045:35724,59046:35726,59047:35730,59048:35731,59049:35734,59050:35737,59051:35738,59052:35898,59053:35905,59054:35903,59055:35912,59056:35916,59057:35918,59058:35920,59059:35925,59060:35938,59061:35948,59062:35960,59063:35962,59064:35970,59065:35977,59066:35973,59067:35978,59068:35981,59069:35982,59070:35988,59071:35964,59072:35992,59073:25117,59074:36013,59075:36010,59076:36029,59077:36018,59078:36019,59079:36014,59080:36022,59081:36040,59082:36033,59083:36068,59084:36067,59085:36058,59086:36093,59087:36090,59088:36091,59089:36100,59090:36101,59091:36106,59092:36103,59093:36111,59094:36109,59095:36112,59096:40782,59097:36115,59098:36045,59099:36116,59100:36118,59101:36199,59102:36205,59103:36209,59104:36211,59105:36225,59106:36249,59107:36290,59108:36286,59109:36282,59110:36303,59111:36314,59112:36310,59113:36300,59114:36315,59115:36299,59116:36330,59117:36331,59118:36319,59119:36323,59120:36348,59121:36360,59122:36361,59123:36351,59124:36381,59125:36382,59126:36368,59127:36383,59128:36418,59129:36405,59130:36400,59131:36404,59132:36426,59200:36423,59201:36425,59202:36428,59203:36432,59204:36424,59205:36441,59206:36452,59207:36448,59208:36394,59209:36451,59210:36437,59211:36470,59212:36466,59213:36476,59214:36481,59215:36487,59216:36485,59217:36484,59218:36491,59219:36490,59220:36499,59221:36497,59222:36500,59223:36505,59224:36522,59225:36513,59226:36524,59227:36528,59228:36550,59229:36529,59230:36542,59231:36549,59232:36552,59233:36555,59234:36571,59235:36579,59236:36604,59237:36603,59238:36587,59239:36606,59240:36618,59241:36613,59242:36629,59243:36626,59244:36633,59245:36627,59246:36636,59247:36639,59248:36635,59249:36620,59250:36646,59251:36659,59252:36667,59253:36665,59254:36677,59255:36674,59256:36670,59257:36684,59258:36681,59259:36678,59260:36686,59261:36695,59262:36700,59264:36706,59265:36707,59266:36708,59267:36764,59268:36767,59269:36771,59270:36781,59271:36783,59272:36791,59273:36826,59274:36837,59275:36834,59276:36842,59277:36847,59278:36999,59279:36852,59280:36869,59281:36857,59282:36858,59283:36881,59284:36885,59285:36897,59286:36877,59287:36894,59288:36886,59289:36875,59290:36903,59291:36918,59292:36917,59293:36921,59294:36856,59295:36943,59296:36944,59297:36945,59298:36946,59299:36878,59300:36937,59301:36926,59302:36950,59303:36952,59304:36958,59305:36968,59306:36975,59307:36982,59308:38568,59309:36978,59310:36994,59311:36989,59312:36993,59313:36992,59314:37002,59315:37001,59316:37007,59317:37032,59318:37039,59319:37041,59320:37045,59321:37090,59322:37092,59323:25160,59324:37083,59325:37122,59326:37138,59327:37145,59328:37170,59329:37168,59330:37194,59331:37206,59332:37208,59333:37219,59334:37221,59335:37225,59336:37235,59337:37234,59338:37259,59339:37257,59340:37250,59341:37282,59342:37291,59343:37295,59344:37290,59345:37301,59346:37300,59347:37306,59348:37312,59349:37313,59350:37321,59351:37323,59352:37328,59353:37334,59354:37343,59355:37345,59356:37339,59357:37372,59358:37365,59359:37366,59360:37406,59361:37375,59362:37396,59363:37420,59364:37397,59365:37393,59366:37470,59367:37463,59368:37445,59369:37449,59370:37476,59371:37448,59372:37525,59373:37439,59374:37451,59375:37456,59376:37532,59377:37526,59378:37523,59379:37531,59380:37466,59381:37583,59382:37561,59383:37559,59384:37609,59385:37647,59386:37626,59387:37700,59388:37678,59456:37657,59457:37666,59458:37658,59459:37667,59460:37690,59461:37685,59462:37691,59463:37724,59464:37728,59465:37756,59466:37742,59467:37718,59468:37808,59469:37804,59470:37805,59471:37780,59472:37817,59473:37846,59474:37847,59475:37864,59476:37861,59477:37848,59478:37827,59479:37853,59480:37840,59481:37832,59482:37860,59483:37914,59484:37908,59485:37907,59486:37891,59487:37895,59488:37904,59489:37942,59490:37931,59491:37941,59492:37921,59493:37946,59494:37953,59495:37970,59496:37956,59497:37979,59498:37984,59499:37986,59500:37982,59501:37994,59502:37417,59503:38e3,59504:38005,59505:38007,59506:38013,59507:37978,59508:38012,59509:38014,59510:38017,59511:38015,59512:38274,59513:38279,59514:38282,59515:38292,59516:38294,59517:38296,59518:38297,59520:38304,59521:38312,59522:38311,59523:38317,59524:38332,59525:38331,59526:38329,59527:38334,59528:38346,59529:28662,59530:38339,59531:38349,59532:38348,59533:38357,59534:38356,59535:38358,59536:38364,59537:38369,59538:38373,59539:38370,59540:38433,59541:38440,59542:38446,59543:38447,59544:38466,59545:38476,59546:38479,59547:38475,59548:38519,59549:38492,59550:38494,59551:38493,59552:38495,59553:38502,59554:38514,59555:38508,59556:38541,59557:38552,59558:38549,59559:38551,59560:38570,59561:38567,59562:38577,59563:38578,59564:38576,59565:38580,59566:38582,59567:38584,59568:38585,59569:38606,59570:38603,59571:38601,59572:38605,59573:35149,59574:38620,59575:38669,59576:38613,59577:38649,59578:38660,59579:38662,59580:38664,59581:38675,59582:38670,59583:38673,59584:38671,59585:38678,59586:38681,59587:38692,59588:38698,59589:38704,59590:38713,59591:38717,59592:38718,59593:38724,59594:38726,59595:38728,59596:38722,59597:38729,59598:38748,59599:38752,59600:38756,59601:38758,59602:38760,59603:21202,59604:38763,59605:38769,59606:38777,59607:38789,59608:38780,59609:38785,59610:38778,59611:38790,59612:38795,59613:38799,59614:38800,59615:38812,59616:38824,59617:38822,59618:38819,59619:38835,59620:38836,59621:38851,59622:38854,59623:38856,59624:38859,59625:38876,59626:38893,59627:40783,59628:38898,59629:31455,59630:38902,59631:38901,59632:38927,59633:38924,59634:38968,59635:38948,59636:38945,59637:38967,59638:38973,59639:38982,59640:38991,59641:38987,59642:39019,59643:39023,59644:39024,59712:39025,59713:39028,59714:39027,59715:39082,59716:39087,59717:39089,59718:39094,59719:39108,59720:39107,59721:39110,59722:39145,59723:39147,59724:39171,59725:39177,59726:39186,59727:39188,59728:39192,59729:39201,59730:39197,59731:39198,59732:39204,59733:39200,59734:39212,59735:39214,59736:39229,59737:39230,59738:39234,59739:39241,59740:39237,59741:39248,59742:39243,59743:39249,59744:39250,59745:39244,59746:39253,59747:39319,59748:39320,59749:39333,59750:39341,59751:39342,59752:39356,59753:39391,59754:39387,59755:39389,59756:39384,59757:39377,59758:39405,59759:39406,59760:39409,59761:39410,59762:39419,59763:39416,59764:39425,59765:39439,59766:39429,59767:39394,59768:39449,59769:39467,59770:39479,59771:39493,59772:39490,59773:39488,59774:39491,59776:39486,59777:39509,59778:39501,59779:39515,59780:39511,59781:39519,59782:39522,59783:39525,59784:39524,59785:39529,59786:39531,59787:39530,59788:39597,59789:39600,59790:39612,59791:39616,59792:39631,59793:39633,59794:39635,59795:39636,59796:39646,59797:39647,59798:39650,59799:39651,59800:39654,59801:39663,59802:39659,59803:39662,59804:39668,59805:39665,59806:39671,59807:39675,59808:39686,59809:39704,59810:39706,59811:39711,59812:39714,59813:39715,59814:39717,59815:39719,59816:39720,59817:39721,59818:39722,59819:39726,59820:39727,59821:39730,59822:39748,59823:39747,59824:39759,59825:39757,59826:39758,59827:39761,59828:39768,59829:39796,59830:39827,59831:39811,59832:39825,59833:39830,59834:39831,59835:39839,59836:39840,59837:39848,59838:39860,59839:39872,59840:39882,59841:39865,59842:39878,59843:39887,59844:39889,59845:39890,59846:39907,59847:39906,59848:39908,59849:39892,59850:39905,59851:39994,59852:39922,59853:39921,59854:39920,59855:39957,59856:39956,59857:39945,59858:39955,59859:39948,59860:39942,59861:39944,59862:39954,59863:39946,59864:39940,59865:39982,59866:39963,59867:39973,59868:39972,59869:39969,59870:39984,59871:40007,59872:39986,59873:40006,59874:39998,59875:40026,59876:40032,59877:40039,59878:40054,59879:40056,59880:40167,59881:40172,59882:40176,59883:40201,59884:40200,59885:40171,59886:40195,59887:40198,59888:40234,59889:40230,59890:40367,59891:40227,59892:40223,59893:40260,59894:40213,59895:40210,59896:40257,59897:40255,59898:40254,59899:40262,59900:40264,59968:40285,59969:40286,59970:40292,59971:40273,59972:40272,59973:40281,59974:40306,59975:40329,59976:40327,59977:40363,59978:40303,59979:40314,59980:40346,59981:40356,59982:40361,59983:40370,59984:40388,59985:40385,59986:40379,59987:40376,59988:40378,59989:40390,59990:40399,59991:40386,59992:40409,59993:40403,59994:40440,59995:40422,59996:40429,59997:40431,59998:40445,59999:40474,6e4:40475,60001:40478,60002:40565,60003:40569,60004:40573,60005:40577,60006:40584,60007:40587,60008:40588,60009:40594,60010:40597,60011:40593,60012:40605,60013:40613,60014:40617,60015:40632,60016:40618,60017:40621,60018:38753,60019:40652,60020:40654,60021:40655,60022:40656,60023:40660,60024:40668,60025:40670,60026:40669,60027:40672,60028:40677,60029:40680,60030:40687,60032:40692,60033:40694,60034:40695,60035:40697,60036:40699,60037:40700,60038:40701,60039:40711,60040:40712,60041:30391,60042:40725,60043:40737,60044:40748,60045:40766,60046:40778,60047:40786,60048:40788,60049:40803,60050:40799,60051:40800,60052:40801,60053:40806,60054:40807,60055:40812,60056:40810,60057:40823,60058:40818,60059:40822,60060:40853,60061:40860,60062:40864,60063:22575,60064:27079,60065:36953,60066:29796,60067:20956,60068:29081}},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(1),c=r(2);e.decode=function(o,e){var r=new Uint8ClampedArray(o.length);r.set(o);for(var s=new t.default(285,256,0),a=new c.default(s,r),d=new Uint8ClampedArray(e),n=!1,l=0;l<e;l++){var i=a.evaluateAt(s.exp(l+s.generatorBase));d[d.length-1-l]=i,0!==i&&(n=!0)}if(!n)return r;var B=new c.default(s,d),k=function(o,e,r,t){var c;e.degree()<r.degree()&&(e=(c=[r,e])[0],r=c[1]);for(var s=e,a=r,d=o.zero,n=o.one;a.degree()>=t/2;){var l=s,i=d;if(d=n,(s=a).isZero())return null;a=l;for(var B=o.zero,k=s.getCoefficient(s.degree()),u=o.inverse(k);a.degree()>=s.degree()&&!a.isZero();){var C=a.degree()-s.degree(),m=o.multiply(a.getCoefficient(a.degree()),u);B=B.addOrSubtract(o.buildMonomial(C,m)),a=a.addOrSubtract(s.multiplyByMonomial(C,m))}if(n=B.multiplyPoly(d).addOrSubtract(i),a.degree()>=s.degree())return null}var f=n.getCoefficient(0);if(0===f)return null;var w=o.inverse(f);return[n.multiply(w),a.multiply(w)]}(s,s.buildMonomial(e,1),B,e);if(null===k)return null;var u=function(o,e){var r=e.degree();if(1===r)return[e.getCoefficient(1)];for(var t=new Array(r),c=0,s=1;s<o.size&&c<r;s++)0===e.evaluateAt(s)&&(t[c]=o.inverse(s),c++);return c!==r?null:t}(s,k[0]);if(null==u)return null;for(var C=function(o,e,r){for(var c=r.length,s=new Array(c),a=0;a<c;a++){for(var d=o.inverse(r[a]),n=1,l=0;l<c;l++)a!==l&&(n=o.multiply(n,t.addOrSubtractGF(1,o.multiply(r[l],d))));s[a]=o.multiply(e.evaluateAt(d),o.inverse(n)),0!==o.generatorBase&&(s[a]=o.multiply(s[a],d))}return s}(s,k[1],u),m=0;m<u.length;m++){var f=r.length-1-s.log(u[m]);if(f<0)return null;r[f]=t.addOrSubtractGF(r[f],C[m])}return r}},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0}),e.VERSIONS=[{infoBits:null,versionNumber:1,alignmentPatternCenters:[],errorCorrectionLevels:[{ecCodewordsPerBlock:7,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:19}]},{ecCodewordsPerBlock:10,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:16}]},{ecCodewordsPerBlock:13,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:13}]},{ecCodewordsPerBlock:17,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:9}]}]},{infoBits:null,versionNumber:2,alignmentPatternCenters:[6,18],errorCorrectionLevels:[{ecCodewordsPerBlock:10,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:34}]},{ecCodewordsPerBlock:16,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:28}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:22}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:16}]}]},{infoBits:null,versionNumber:3,alignmentPatternCenters:[6,22],errorCorrectionLevels:[{ecCodewordsPerBlock:15,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:55}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:44}]},{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:17}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:13}]}]},{infoBits:null,versionNumber:4,alignmentPatternCenters:[6,26],errorCorrectionLevels:[{ecCodewordsPerBlock:20,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:80}]},{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:32}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:24}]},{ecCodewordsPerBlock:16,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:9}]}]},{infoBits:null,versionNumber:5,alignmentPatternCenters:[6,30],errorCorrectionLevels:[{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:108}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:43}]},{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:15},{numBlocks:2,dataCodewordsPerBlock:16}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:11},{numBlocks:2,dataCodewordsPerBlock:12}]}]},{infoBits:null,versionNumber:6,alignmentPatternCenters:[6,34],errorCorrectionLevels:[{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:68}]},{ecCodewordsPerBlock:16,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:27}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:19}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:15}]}]},{infoBits:31892,versionNumber:7,alignmentPatternCenters:[6,22,38],errorCorrectionLevels:[{ecCodewordsPerBlock:20,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:78}]},{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:31}]},{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:14},{numBlocks:4,dataCodewordsPerBlock:15}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:13},{numBlocks:1,dataCodewordsPerBlock:14}]}]},{infoBits:34236,versionNumber:8,alignmentPatternCenters:[6,24,42],errorCorrectionLevels:[{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:97}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:38},{numBlocks:2,dataCodewordsPerBlock:39}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:18},{numBlocks:2,dataCodewordsPerBlock:19}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:14},{numBlocks:2,dataCodewordsPerBlock:15}]}]},{infoBits:39577,versionNumber:9,alignmentPatternCenters:[6,26,46],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:116}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:36},{numBlocks:2,dataCodewordsPerBlock:37}]},{ecCodewordsPerBlock:20,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:16},{numBlocks:4,dataCodewordsPerBlock:17}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:12},{numBlocks:4,dataCodewordsPerBlock:13}]}]},{infoBits:42195,versionNumber:10,alignmentPatternCenters:[6,28,50],errorCorrectionLevels:[{ecCodewordsPerBlock:18,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:68},{numBlocks:2,dataCodewordsPerBlock:69}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:43},{numBlocks:1,dataCodewordsPerBlock:44}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:19},{numBlocks:2,dataCodewordsPerBlock:20}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:15},{numBlocks:2,dataCodewordsPerBlock:16}]}]},{infoBits:48118,versionNumber:11,alignmentPatternCenters:[6,30,54],errorCorrectionLevels:[{ecCodewordsPerBlock:20,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:81}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:50},{numBlocks:4,dataCodewordsPerBlock:51}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:22},{numBlocks:4,dataCodewordsPerBlock:23}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:12},{numBlocks:8,dataCodewordsPerBlock:13}]}]},{infoBits:51042,versionNumber:12,alignmentPatternCenters:[6,32,58],errorCorrectionLevels:[{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:92},{numBlocks:2,dataCodewordsPerBlock:93}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:36},{numBlocks:2,dataCodewordsPerBlock:37}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:20},{numBlocks:6,dataCodewordsPerBlock:21}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:7,dataCodewordsPerBlock:14},{numBlocks:4,dataCodewordsPerBlock:15}]}]},{infoBits:55367,versionNumber:13,alignmentPatternCenters:[6,34,62],errorCorrectionLevels:[{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:107}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:8,dataCodewordsPerBlock:37},{numBlocks:1,dataCodewordsPerBlock:38}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:8,dataCodewordsPerBlock:20},{numBlocks:4,dataCodewordsPerBlock:21}]},{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:12,dataCodewordsPerBlock:11},{numBlocks:4,dataCodewordsPerBlock:12}]}]},{infoBits:58893,versionNumber:14,alignmentPatternCenters:[6,26,46,66],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:115},{numBlocks:1,dataCodewordsPerBlock:116}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:40},{numBlocks:5,dataCodewordsPerBlock:41}]},{ecCodewordsPerBlock:20,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:16},{numBlocks:5,dataCodewordsPerBlock:17}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:12},{numBlocks:5,dataCodewordsPerBlock:13}]}]},{infoBits:63784,versionNumber:15,alignmentPatternCenters:[6,26,48,70],errorCorrectionLevels:[{ecCodewordsPerBlock:22,ecBlocks:[{numBlocks:5,dataCodewordsPerBlock:87},{numBlocks:1,dataCodewordsPerBlock:88}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:5,dataCodewordsPerBlock:41},{numBlocks:5,dataCodewordsPerBlock:42}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:5,dataCodewordsPerBlock:24},{numBlocks:7,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:12},{numBlocks:7,dataCodewordsPerBlock:13}]}]},{infoBits:68472,versionNumber:16,alignmentPatternCenters:[6,26,50,74],errorCorrectionLevels:[{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:5,dataCodewordsPerBlock:98},{numBlocks:1,dataCodewordsPerBlock:99}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:7,dataCodewordsPerBlock:45},{numBlocks:3,dataCodewordsPerBlock:46}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:15,dataCodewordsPerBlock:19},{numBlocks:2,dataCodewordsPerBlock:20}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:15},{numBlocks:13,dataCodewordsPerBlock:16}]}]},{infoBits:70749,versionNumber:17,alignmentPatternCenters:[6,30,54,78],errorCorrectionLevels:[{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:107},{numBlocks:5,dataCodewordsPerBlock:108}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:10,dataCodewordsPerBlock:46},{numBlocks:1,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:22},{numBlocks:15,dataCodewordsPerBlock:23}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:14},{numBlocks:17,dataCodewordsPerBlock:15}]}]},{infoBits:76311,versionNumber:18,alignmentPatternCenters:[6,30,56,82],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:5,dataCodewordsPerBlock:120},{numBlocks:1,dataCodewordsPerBlock:121}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:9,dataCodewordsPerBlock:43},{numBlocks:4,dataCodewordsPerBlock:44}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:22},{numBlocks:1,dataCodewordsPerBlock:23}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:14},{numBlocks:19,dataCodewordsPerBlock:15}]}]},{infoBits:79154,versionNumber:19,alignmentPatternCenters:[6,30,58,86],errorCorrectionLevels:[{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:113},{numBlocks:4,dataCodewordsPerBlock:114}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:44},{numBlocks:11,dataCodewordsPerBlock:45}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:21},{numBlocks:4,dataCodewordsPerBlock:22}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:9,dataCodewordsPerBlock:13},{numBlocks:16,dataCodewordsPerBlock:14}]}]},{infoBits:84390,versionNumber:20,alignmentPatternCenters:[6,34,62,90],errorCorrectionLevels:[{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:107},{numBlocks:5,dataCodewordsPerBlock:108}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:41},{numBlocks:13,dataCodewordsPerBlock:42}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:15,dataCodewordsPerBlock:24},{numBlocks:5,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:15,dataCodewordsPerBlock:15},{numBlocks:10,dataCodewordsPerBlock:16}]}]},{infoBits:87683,versionNumber:21,alignmentPatternCenters:[6,28,50,72,94],errorCorrectionLevels:[{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:116},{numBlocks:4,dataCodewordsPerBlock:117}]},{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:42}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:22},{numBlocks:6,dataCodewordsPerBlock:23}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:19,dataCodewordsPerBlock:16},{numBlocks:6,dataCodewordsPerBlock:17}]}]},{infoBits:92361,versionNumber:22,alignmentPatternCenters:[6,26,50,74,98],errorCorrectionLevels:[{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:111},{numBlocks:7,dataCodewordsPerBlock:112}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:46}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:7,dataCodewordsPerBlock:24},{numBlocks:16,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:24,ecBlocks:[{numBlocks:34,dataCodewordsPerBlock:13}]}]},{infoBits:96236,versionNumber:23,alignmentPatternCenters:[6,30,54,74,102],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:121},{numBlocks:5,dataCodewordsPerBlock:122}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:47},{numBlocks:14,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:24},{numBlocks:14,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:16,dataCodewordsPerBlock:15},{numBlocks:14,dataCodewordsPerBlock:16}]}]},{infoBits:102084,versionNumber:24,alignmentPatternCenters:[6,28,54,80,106],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:117},{numBlocks:4,dataCodewordsPerBlock:118}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:45},{numBlocks:14,dataCodewordsPerBlock:46}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:24},{numBlocks:16,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:30,dataCodewordsPerBlock:16},{numBlocks:2,dataCodewordsPerBlock:17}]}]},{infoBits:102881,versionNumber:25,alignmentPatternCenters:[6,32,58,84,110],errorCorrectionLevels:[{ecCodewordsPerBlock:26,ecBlocks:[{numBlocks:8,dataCodewordsPerBlock:106},{numBlocks:4,dataCodewordsPerBlock:107}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:8,dataCodewordsPerBlock:47},{numBlocks:13,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:7,dataCodewordsPerBlock:24},{numBlocks:22,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:22,dataCodewordsPerBlock:15},{numBlocks:13,dataCodewordsPerBlock:16}]}]},{infoBits:110507,versionNumber:26,alignmentPatternCenters:[6,30,58,86,114],errorCorrectionLevels:[{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:10,dataCodewordsPerBlock:114},{numBlocks:2,dataCodewordsPerBlock:115}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:19,dataCodewordsPerBlock:46},{numBlocks:4,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:28,dataCodewordsPerBlock:22},{numBlocks:6,dataCodewordsPerBlock:23}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:33,dataCodewordsPerBlock:16},{numBlocks:4,dataCodewordsPerBlock:17}]}]},{infoBits:110734,versionNumber:27,alignmentPatternCenters:[6,34,62,90,118],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:8,dataCodewordsPerBlock:122},{numBlocks:4,dataCodewordsPerBlock:123}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:22,dataCodewordsPerBlock:45},{numBlocks:3,dataCodewordsPerBlock:46}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:8,dataCodewordsPerBlock:23},{numBlocks:26,dataCodewordsPerBlock:24}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:12,dataCodewordsPerBlock:15},{numBlocks:28,dataCodewordsPerBlock:16}]}]},{infoBits:117786,versionNumber:28,alignmentPatternCenters:[6,26,50,74,98,122],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:117},{numBlocks:10,dataCodewordsPerBlock:118}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:3,dataCodewordsPerBlock:45},{numBlocks:23,dataCodewordsPerBlock:46}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:24},{numBlocks:31,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:15},{numBlocks:31,dataCodewordsPerBlock:16}]}]},{infoBits:119615,versionNumber:29,alignmentPatternCenters:[6,30,54,78,102,126],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:7,dataCodewordsPerBlock:116},{numBlocks:7,dataCodewordsPerBlock:117}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:21,dataCodewordsPerBlock:45},{numBlocks:7,dataCodewordsPerBlock:46}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:1,dataCodewordsPerBlock:23},{numBlocks:37,dataCodewordsPerBlock:24}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:19,dataCodewordsPerBlock:15},{numBlocks:26,dataCodewordsPerBlock:16}]}]},{infoBits:126325,versionNumber:30,alignmentPatternCenters:[6,26,52,78,104,130],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:5,dataCodewordsPerBlock:115},{numBlocks:10,dataCodewordsPerBlock:116}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:19,dataCodewordsPerBlock:47},{numBlocks:10,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:15,dataCodewordsPerBlock:24},{numBlocks:25,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:23,dataCodewordsPerBlock:15},{numBlocks:25,dataCodewordsPerBlock:16}]}]},{infoBits:127568,versionNumber:31,alignmentPatternCenters:[6,30,56,82,108,134],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:13,dataCodewordsPerBlock:115},{numBlocks:3,dataCodewordsPerBlock:116}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:46},{numBlocks:29,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:42,dataCodewordsPerBlock:24},{numBlocks:1,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:23,dataCodewordsPerBlock:15},{numBlocks:28,dataCodewordsPerBlock:16}]}]},{infoBits:133589,versionNumber:32,alignmentPatternCenters:[6,34,60,86,112,138],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:115}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:10,dataCodewordsPerBlock:46},{numBlocks:23,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:10,dataCodewordsPerBlock:24},{numBlocks:35,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:19,dataCodewordsPerBlock:15},{numBlocks:35,dataCodewordsPerBlock:16}]}]},{infoBits:136944,versionNumber:33,alignmentPatternCenters:[6,30,58,86,114,142],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:115},{numBlocks:1,dataCodewordsPerBlock:116}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:14,dataCodewordsPerBlock:46},{numBlocks:21,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:29,dataCodewordsPerBlock:24},{numBlocks:19,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:11,dataCodewordsPerBlock:15},{numBlocks:46,dataCodewordsPerBlock:16}]}]},{infoBits:141498,versionNumber:34,alignmentPatternCenters:[6,34,62,90,118,146],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:13,dataCodewordsPerBlock:115},{numBlocks:6,dataCodewordsPerBlock:116}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:14,dataCodewordsPerBlock:46},{numBlocks:23,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:44,dataCodewordsPerBlock:24},{numBlocks:7,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:59,dataCodewordsPerBlock:16},{numBlocks:1,dataCodewordsPerBlock:17}]}]},{infoBits:145311,versionNumber:35,alignmentPatternCenters:[6,30,54,78,102,126,150],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:12,dataCodewordsPerBlock:121},{numBlocks:7,dataCodewordsPerBlock:122}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:12,dataCodewordsPerBlock:47},{numBlocks:26,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:39,dataCodewordsPerBlock:24},{numBlocks:14,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:22,dataCodewordsPerBlock:15},{numBlocks:41,dataCodewordsPerBlock:16}]}]},{infoBits:150283,versionNumber:36,alignmentPatternCenters:[6,24,50,76,102,128,154],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:121},{numBlocks:14,dataCodewordsPerBlock:122}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:6,dataCodewordsPerBlock:47},{numBlocks:34,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:46,dataCodewordsPerBlock:24},{numBlocks:10,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:2,dataCodewordsPerBlock:15},{numBlocks:64,dataCodewordsPerBlock:16}]}]},{infoBits:152622,versionNumber:37,alignmentPatternCenters:[6,28,54,80,106,132,158],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:17,dataCodewordsPerBlock:122},{numBlocks:4,dataCodewordsPerBlock:123}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:29,dataCodewordsPerBlock:46},{numBlocks:14,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:49,dataCodewordsPerBlock:24},{numBlocks:10,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:24,dataCodewordsPerBlock:15},{numBlocks:46,dataCodewordsPerBlock:16}]}]},{infoBits:158308,versionNumber:38,alignmentPatternCenters:[6,32,58,84,110,136,162],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:4,dataCodewordsPerBlock:122},{numBlocks:18,dataCodewordsPerBlock:123}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:13,dataCodewordsPerBlock:46},{numBlocks:32,dataCodewordsPerBlock:47}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:48,dataCodewordsPerBlock:24},{numBlocks:14,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:42,dataCodewordsPerBlock:15},{numBlocks:32,dataCodewordsPerBlock:16}]}]},{infoBits:161089,versionNumber:39,alignmentPatternCenters:[6,26,54,82,110,138,166],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:20,dataCodewordsPerBlock:117},{numBlocks:4,dataCodewordsPerBlock:118}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:40,dataCodewordsPerBlock:47},{numBlocks:7,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:43,dataCodewordsPerBlock:24},{numBlocks:22,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:10,dataCodewordsPerBlock:15},{numBlocks:67,dataCodewordsPerBlock:16}]}]},{infoBits:167017,versionNumber:40,alignmentPatternCenters:[6,30,58,86,114,142,170],errorCorrectionLevels:[{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:19,dataCodewordsPerBlock:118},{numBlocks:6,dataCodewordsPerBlock:119}]},{ecCodewordsPerBlock:28,ecBlocks:[{numBlocks:18,dataCodewordsPerBlock:47},{numBlocks:31,dataCodewordsPerBlock:48}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:34,dataCodewordsPerBlock:24},{numBlocks:34,dataCodewordsPerBlock:25}]},{ecCodewordsPerBlock:30,ecBlocks:[{numBlocks:20,dataCodewordsPerBlock:15},{numBlocks:61,dataCodewordsPerBlock:16}]}]}]},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=r(0);function c(o,e,r,t){var c=o.x-e.x+r.x-t.x,s=o.y-e.y+r.y-t.y;if(0===c&&0===s)return{a11:e.x-o.x,a12:e.y-o.y,a13:0,a21:r.x-e.x,a22:r.y-e.y,a23:0,a31:o.x,a32:o.y,a33:1};var a=e.x-r.x,d=t.x-r.x,n=e.y-r.y,l=t.y-r.y,i=a*l-d*n,B=(c*l-d*s)/i,k=(a*s-c*n)/i;return{a11:e.x-o.x+B*e.x,a12:e.y-o.y+B*e.y,a13:B,a21:t.x-o.x+k*t.x,a22:t.y-o.y+k*t.y,a23:k,a31:o.x,a32:o.y,a33:1}}e.extract=function(o,e){for(var r,s,a=(s=(k={x:e.dimension-3.5,y:3.5},u={x:e.dimension-6.5,y:e.dimension-6.5},C={x:3.5,y:e.dimension-3.5},m=void 0,{a11:(m=c({x:3.5,y:3.5},k,u,C)).a22*m.a33-m.a23*m.a32,a12:m.a13*m.a32-m.a12*m.a33,a13:m.a12*m.a23-m.a13*m.a22,a21:m.a23*m.a31-m.a21*m.a33,a22:m.a11*m.a33-m.a13*m.a31,a23:m.a13*m.a21-m.a11*m.a23,a31:m.a21*m.a32-m.a22*m.a31,a32:m.a12*m.a31-m.a11*m.a32,a33:m.a11*m.a22-m.a12*m.a21}),{a11:(r=c(e.topLeft,e.topRight,e.alignmentPattern,e.bottomLeft)).a11*s.a11+r.a21*s.a12+r.a31*s.a13,a12:r.a12*s.a11+r.a22*s.a12+r.a32*s.a13,a13:r.a13*s.a11+r.a23*s.a12+r.a33*s.a13,a21:r.a11*s.a21+r.a21*s.a22+r.a31*s.a23,a22:r.a12*s.a21+r.a22*s.a22+r.a32*s.a23,a23:r.a13*s.a21+r.a23*s.a22+r.a33*s.a23,a31:r.a11*s.a31+r.a21*s.a32+r.a31*s.a33,a32:r.a12*s.a31+r.a22*s.a32+r.a32*s.a33,a33:r.a13*s.a31+r.a23*s.a32+r.a33*s.a33}),d=t.BitMatrix.createEmpty(e.dimension,e.dimension),n=function(o,e){var r=a.a13*o+a.a23*e+a.a33;return{x:(a.a11*o+a.a21*e+a.a31)/r,y:(a.a12*o+a.a22*e+a.a32)/r}},l=0;l<e.dimension;l++)for(var i=0;i<e.dimension;i++){var B=n(i+.5,l+.5);d.set(i,l,o.get(Math.floor(B.x),Math.floor(B.y)))}var k,u,C,m;return{matrix:d,mappingFunction:n}}},function(o,e,r){"use strict";Object.defineProperty(e,"__esModule",{value:!0});var t=function(o,e){return Math.sqrt(Math.pow(e.x-o.x,2)+Math.pow(e.y-o.y,2))};function c(o){return o.reduce(function(o,e){return o+e})}function s(o,e,r,c){var s,a,d,n,l=[{x:Math.floor(o.x),y:Math.floor(o.y)}],i=Math.abs(e.y-o.y)>Math.abs(e.x-o.x);i?(s=Math.floor(o.y),a=Math.floor(o.x),d=Math.floor(e.y),n=Math.floor(e.x)):(s=Math.floor(o.x),a=Math.floor(o.y),d=Math.floor(e.x),n=Math.floor(e.y));for(var B=Math.abs(d-s),k=Math.abs(n-a),u=Math.floor(-B/2),C=s<d?1:-1,m=a<n?1:-1,f=!0,w=s,P=a;w!==d+C;w+=C){var v=i?P:w,h=i?w:P;if(r.get(v,h)!==f&&(f=!f,l.push({x:v,y:h}),l.length===c+1))break;if((u+=k)>0){if(P===n)break;P+=m,u-=B}}for(var y=[],p=0;p<c;p++)l[p]&&l[p+1]?y.push(t(l[p],l[p+1])):y.push(0);return y}function a(o,e,r,t){var c,a=e.y-o.y,d=e.x-o.x,n=s(o,e,r,Math.ceil(t/2)),l=s(o,{x:o.x-d,y:o.y-a},r,Math.ceil(t/2)),i=n.shift()+l.shift()-1;return(c=l.concat(i)).concat.apply(c,n)}function d(o,e){var r=c(o)/c(e),t=0;return e.forEach(function(e,c){t+=Math.pow(o[c]-e*r,2)}),{averageSize:r,error:t}}function n(o,e,r){try{var t=a(o,{x:-1,y:o.y},r,e.length),c=a(o,{x:o.x,y:-1},r,e.length),s=a(o,{x:Math.max(0,o.x-o.y)-1,y:Math.max(0,o.y-o.x)-1},r,e.length),n=a(o,{x:Math.min(r.width,o.x+o.y)+1,y:Math.min(r.height,o.y+o.x)+1},r,e.length),l=d(t,e),i=d(c,e),B=d(s,e),k=d(n,e),u=Math.sqrt(l.error*l.error+i.error*i.error+B.error*B.error+k.error*k.error),C=(l.averageSize+i.averageSize+B.averageSize+k.averageSize)/4;return u+(Math.pow(l.averageSize-C,2)+Math.pow(i.averageSize-C,2)+Math.pow(B.averageSize-C,2)+Math.pow(k.averageSize-C,2))/C}catch(o){return 1/0}}function l(o,e){for(var r=Math.round(e.x);o.get(r,Math.round(e.y));)r--;for(var t=Math.round(e.x);o.get(t,Math.round(e.y));)t++;for(var c=(r+t)/2,s=Math.round(e.y);o.get(Math.round(c),s);)s--;for(var a=Math.round(e.y);o.get(Math.round(c),a);)a++;return{x:c,y:(s+a)/2}}function i(o,e,r,s,d){var l,i,B;try{l=function(o,e,r,s){var d=(c(a(o,r,s,5))/7+c(a(o,e,s,5))/7+c(a(r,o,s,5))/7+c(a(e,o,s,5))/7)/4;if(d<1)throw new Error("Invalid module size");var n=Math.round(t(o,e)/d),l=Math.round(t(o,r)/d),i=Math.floor((n+l)/2)+7;switch(i%4){case 0:i++;break;case 2:i--}return{dimension:i,moduleSize:d}}(s,r,d,o),i=l.dimension,B=l.moduleSize}catch(o){return null}var k=r.x-s.x+d.x,u=r.y-s.y+d.y,C=(t(s,d)+t(s,r))/2/B,m=1-3/C,f={x:s.x+m*(k-s.x),y:s.y+m*(u-s.y)},w=e.map(function(e){var r=(e.top.startX+e.top.endX+e.bottom.startX+e.bottom.endX)/4,s=(e.top.y+e.bottom.y+1)/2;if(o.get(Math.floor(r),Math.floor(s)))return c([e.top.endX-e.top.startX,e.bottom.endX-e.bottom.startX,e.bottom.y-e.top.y+1]),{x:r,y:s,score:n({x:Math.floor(r),y:Math.floor(s)},[1,1,1],o)+t({x:r,y:s},f)}}).filter(function(o){return!!o}).sort(function(o,e){return o.score-e.score});return{alignmentPattern:C>=15&&w.length?w[0]:f,dimension:i}}e.locate=function(o){for(var e=[],r=[],s=[],a=[],d=function(t){for(var d=0,n=!1,l=[0,0,0,0,0],i=function(e){var s=o.get(e,t);if(s===n)d++;else{l=[l[1],l[2],l[3],l[4],d],d=1,n=s;var i=c(l)/7,B=Math.abs(l[0]-i)<i&&Math.abs(l[1]-i)<i&&Math.abs(l[2]-3*i)<3*i&&Math.abs(l[3]-i)<i&&Math.abs(l[4]-i)<i&&!s,k=c(l.slice(-3))/3,u=Math.abs(l[2]-k)<k&&Math.abs(l[3]-k)<k&&Math.abs(l[4]-k)<k&&s;if(B){var C=e-l[3]-l[4],m=C-l[2],f={startX:m,endX:C,y:t};(w=r.filter(function(o){return m>=o.bottom.startX&&m<=o.bottom.endX||C>=o.bottom.startX&&m<=o.bottom.endX||m<=o.bottom.startX&&C>=o.bottom.endX&&l[2]/(o.bottom.endX-o.bottom.startX)<1.5&&l[2]/(o.bottom.endX-o.bottom.startX)>.5})).length>0?w[0].bottom=f:r.push({top:f,bottom:f})}if(u){var w,P=e-l[4],v=P-l[3];f={startX:v,y:t,endX:P},(w=a.filter(function(o){return v>=o.bottom.startX&&v<=o.bottom.endX||P>=o.bottom.startX&&v<=o.bottom.endX||v<=o.bottom.startX&&P>=o.bottom.endX&&l[2]/(o.bottom.endX-o.bottom.startX)<1.5&&l[2]/(o.bottom.endX-o.bottom.startX)>.5})).length>0?w[0].bottom=f:a.push({top:f,bottom:f})}}},B=-1;B<=o.width;B++)i(B);e.push.apply(e,r.filter(function(o){return o.bottom.y!==t&&o.bottom.y-o.top.y>=2})),r=r.filter(function(o){return o.bottom.y===t}),s.push.apply(s,a.filter(function(o){return o.bottom.y!==t})),a=a.filter(function(o){return o.bottom.y===t})},B=0;B<=o.height;B++)d(B);e.push.apply(e,r.filter(function(o){return o.bottom.y-o.top.y>=2})),s.push.apply(s,a);var k=e.filter(function(o){return o.bottom.y-o.top.y>=2}).map(function(e){var r=(e.top.startX+e.top.endX+e.bottom.startX+e.bottom.endX)/4,t=(e.top.y+e.bottom.y+1)/2;if(o.get(Math.round(r),Math.round(t))){var s=[e.top.endX-e.top.startX,e.bottom.endX-e.bottom.startX,e.bottom.y-e.top.y+1],a=c(s)/s.length;return{score:n({x:Math.round(r),y:Math.round(t)},[1,1,3,1,1],o),x:r,y:t,size:a}}}).filter(function(o){return!!o}).sort(function(o,e){return o.score-e.score}).map(function(o,e,r){if(e>4)return null;var t=r.filter(function(o,r){return e!==r}).map(function(e){return{x:e.x,y:e.y,score:e.score+Math.pow(e.size-o.size,2)/o.size,size:e.size}}).sort(function(o,e){return o.score-e.score});if(t.length<2)return null;var c=o.score+t[0].score+t[1].score;return{points:[o].concat(t.slice(0,2)),score:c}}).filter(function(o){return!!o}).sort(function(o,e){return o.score-e.score});if(0===k.length)return null;var u=function(o,e,r){var c,s,a,d,n,l,i,B=t(o,e),k=t(e,r),u=t(o,r);return k>=B&&k>=u?(n=(c=[e,o,r])[0],l=c[1],i=c[2]):u>=k&&u>=B?(n=(s=[o,e,r])[0],l=s[1],i=s[2]):(n=(a=[o,r,e])[0],l=a[1],i=a[2]),(i.x-l.x)*(n.y-l.y)-(i.y-l.y)*(n.x-l.x)<0&&(n=(d=[i,n])[0],i=d[1]),{bottomLeft:n,topLeft:l,topRight:i}}(k[0].points[0],k[0].points[1],k[0].points[2]),C=u.topRight,m=u.topLeft,f=u.bottomLeft,w=i(o,s,C,m,f),P=[];w&&P.push({alignmentPattern:{x:w.alignmentPattern.x,y:w.alignmentPattern.y},bottomLeft:{x:f.x,y:f.y},dimension:w.dimension,topLeft:{x:m.x,y:m.y},topRight:{x:C.x,y:C.y}});var v=l(o,C),h=l(o,m),y=l(o,f),p=i(o,s,v,h,y);return p&&P.push({alignmentPattern:{x:p.alignmentPattern.x,y:p.alignmentPattern.y},bottomLeft:{x:y.x,y:y.y},topLeft:{x:h.x,y:h.y},topRight:{x:v.x,y:v.y},dimension:p.dimension}),0===P.length?null:P}}]).default},"object"==typeof exports&&"object"==typeof module?module.exports=e():"function"==typeof define&&define.amd?define([],e):"object"==typeof exports?exports.jsQR=e():o.jsQR=e();"""


_PHONECAM_HTML = """<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>cam-ui &middot; c&aacute;mara del m&oacute;vil</title>
<style>
html,body{margin:0;height:100%;background:#000;color:#ddd;font-family:system-ui,sans-serif;overflow:hidden}
#stage{position:relative;width:100%;height:100vh;display:flex;align-items:center;justify-content:center;background:#000}
video{width:100%;height:100%;object-fit:contain;background:#000}
#bar{position:absolute;left:0;right:0;bottom:0;display:none;gap:10px;justify-content:center;
     padding:12px;background:linear-gradient(transparent,rgba(0,0,0,.65))}
button{background:#2b2f36;color:#eee;border:1px solid #4a4f58;border-radius:7px;
       padding:10px 18px;font-size:15px;cursor:pointer}
button:active{background:#3a3f48}
button:disabled{opacity:.6}
#status{position:absolute;top:0;left:0;right:0;padding:10px 14px;font-size:14px;text-align:center;
        background:linear-gradient(rgba(0,0,0,.65),transparent);color:#ddd}
#status.err{color:#ffd9dc}
#status.ok{color:#bdf5c5}
#status.slow{color:#ffe7a8}
#big{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);max-width:82%;
     text-align:center;font-size:15px;line-height:1.5;background:#20242b;
     border:1px solid #4a4f58;border-radius:10px;padding:18px 22px}
#big button{margin-top:14px}
select{background:#2b2f36;color:#eee;border:1px solid #4a4f58;border-radius:7px;padding:9px 8px;
       font-size:15px}
</style></head>
<body>
<div id="stage">
  <video id="v" autoplay playsinline muted></video>
  <div id="status">Esta p&aacute;gina convierte la c&aacute;mara de este m&oacute;vil (o, desde un
    ordenador, su pantalla) en una c&aacute;mara m&aacute;s del mosaico de cam-ui.</div>
  <div id="big">
    <div>Al tocar «Empezar» se pedir&aacute; permiso de c&aacute;mara (y de micro: su sonido
    se graba en una pista aparte); en cuanto lo des,
    aparecer&aacute;s solo en el mosaico de cam-ui, sin tocar nada m&aacute;s all&iacute;.
    Mant&eacute;n esta p&aacute;gina abierta mientras quieras seguir emitiendo.</div>
    <button id="start">&#9654;&#65039; Empezar</button>
    <div id="scrwrap" style="display:none"><button id="screen">&#128421;&#65039; Compartir la
      pantalla</button>
      <div style="font-size:13px;opacity:.8;margin-top:6px">La pantalla entera, una ventana o una
      pesta&ntilde;a; marca &laquo;compartir el audio&raquo; si quieres su sonido (si no, va el del
      micro).</div></div>
    <div><button class="view">&#128250; Ver lo que sale del PC</button></div>
  </div>
  <div id="bar">
    <button id="flip">&#128260; Cambiar c&aacute;mara</button>
    <button id="toscreen" style="display:none">&#128421;&#65039; Pantalla</button>
    <button id="rescreen" style="display:none">&#128421;&#65039; Cambiar lo que se comparte</button>
    <button id="tocam" style="display:none">&#128247; C&aacute;mara</button>
    <button id="stop">&#9208;&#65039; Detener</button>
    <select id="quality" title="Calidad de lo que se env&iacute;a">
      <option value="auto">Auto</option>
      <option value="1920">1080p</option>
      <option value="1280">720p</option>
      <option value="960">540p</option>
    </select>
    <button class="view">&#128250; Ver el PC</button>
  </div>
</div>
<script>
var sid = "__PHONECAM_SID__";
var pcName = "__PHONECAM_PCNAME__";   // a qué cam-ui se está mandando (se ve en el aviso)
// la página «En la red» de ese mismo PC (la de ver lo que sale de él): vacía si está apagada
var viewerUrl = "__PHONECAM_VIEWER_URL__";
var sentTimes = [];                   // cuándo terminó cada envío bueno: fps de verdad
var v = document.getElementById("v");
var statusEl = document.getElementById("status");
var big = document.getElementById("big");
var bar = document.getElementById("bar");
var canvas = document.createElement("canvas");
var ctx2d = canvas.getContext("2d");
var stream = null, timer = null, inflight = 0, seq = 0, facing = "environment", wakeLock = null;
// ---- compartir la pantalla (pack 63): desde un ordenador (los navegadores de los móviles aún no
// lo dejan). Lo mismo que la cámara -- fotogramas a /cam/ingest, sonido a /cam/audio --, con dos
// diferencias: la página suele quedar tapada (se está enseñando otra cosa), y ahí el navegador
// casi para sus temporizadores: el ritmo lo marca un «worker», que no se frena; y los fotogramas se
// sacan de la propia pista (MediaStreamTrackProcessor, en Chrome/Edge) en vez del <video>, que en
// segundo plano puede dejar de pintarse. Y una pantalla quieta casi no da fotogramas nuevos: se
// repite el último una vez por segundo, para que cam-ui no la dé por caída.
var mode = "cam";
var canScreen = !!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia);
var tickWorker = null, tickGen = 0, trackReader = null, newFrame = null;
var lastBlob = null, lastSentAt = 0, lastFrameAt = 0;
var scrAudio = true;   // pedir su sonido (algún navegador no lo admite y falla: entonces sin él)
var lastStats = "";   // lo que tardó el fotograma anterior: va en X-Camui-Stats (solo diagnóstico)
// ---- el sonido del micro (pack 61): va aparte, a /cam/audio/<sid>, a trozos de ~0,15 s en
// PCM de 16 bits, numerados por su primera muestra (X-Camui-AFrame) contando desde que se
// encendió el sonido de esta página -- cam-ui pone cada muestra en la hora de su reloj (ver
// AudioFeed) y la graba en una pista aparte, una por móvil. Sin permiso de micro, solo vídeo.
var actx = null, anode = null, asrc = null, aRate = 0, aFrame = 0, aOn = false;
var aPend = [], aPendN = 0, aPendStart = 0, aBusy = false, aWant = true, aState = "";
var A_CHUNK_S = __PHONECAM_ACHUNK__, A_MAX_PEND_S = 2.0;
// Hasta PHONECAM_INFLIGHT fotogramas enviándose a la vez (cada uno por su conexión, que se
// reutiliza: keep-alive). Con uno solo, cada fotograma esperaba al anterior entero -- ida y
// vuelta incluida -- y un iPad real se quedaba en ~3 fps con 220-400 ms por envío, tardara lo
// mismo uno de 200 KB que uno de 500 (camui.log, pack 36): no era la wifi, eran las esperas.
// Van numerados (X-Camui-Seq) para que cam-ui descarte uno viejo que llegue tarde.
var MAX_INFLIGHT = __PHONECAM_INFLIGHT__;
// Calidad: el lado largo de lo que se envía (el móvil reduce y comprime ANTES de mandarlo, así
// que gasta menos wifi y menos batería). «Auto» empieza en 1080p y baja un escalón si en 3 s no
// pasa de LOW_FPS fps; sube uno solo si, por lo que tarda cada envío, el siguiente cabría con
// holgura -- y nunca cambia más de una vez cada pocos segundos (cada cambio de tamaño le cuesta
// un pequeño salto al mosaico). Se recuerda en este móvil.
var LEVELS = [1920, 1280, 960, 640], level = 0, levelSince = 0, postMs = [];
var LOW_FPS = __PHONECAM_LOW_FPS__, TARGET_FPS = __PHONECAM_FPS__;
var quality = "auto";
try { quality = localStorage.getItem("camui_quality") || "auto"; } catch (e) {}
function longSide() {
  return quality === "auto" ? LEVELS[level] : parseInt(quality, 10) || 1920;
}
function qualityLabel() {
  var l = longSide();
  var p = l >= 1920 ? "1080p" : l >= 1280 ? "720p" : l >= 960 ? "540p" : "360p";
  return quality === "auto" ? p + " auto" : p;
}
function adapt(fps, span) {
  if (quality !== "auto") { return; }
  var now = performance.now();
  if (now - levelSince < 3000 || span < 2.5) { return; }
  if (mode === "screen") {
    // (con la pantalla, los fps dependen de lo que se mueva: se mira solo lo que tarda en llegar)
    var avgS = postMs.length >= 10 ? postMs.reduce(function (a, b) { return a + b; }, 0) / postMs.length : 0;
    fps = avgS ? Math.min(TARGET_FPS, MAX_INFLIGHT * 1000 / avgS) : TARGET_FPS;
  }
  if (fps < LOW_FPS && level < LEVELS.length - 1) {
    level += 1; levelSince = now; sentTimes = []; postMs = [];
    return;
  }
  if (level > 0 && now - levelSince > 8000 && postMs.length >= 10) {
    var avg = postMs.reduce(function (a, b) { return a + b; }, 0) / postMs.length;
    var ratio = Math.pow(LEVELS[level - 1] / LEVELS[level], 2);
    if (MAX_INFLIGHT * 1000 / (avg * ratio) >= TARGET_FPS * 1.2) {
      level -= 1; levelSince = now; sentTimes = []; postMs = [];
    }
  }
}

// Guarda el secreto de este móvil (distinto del "sid" de esta sesión, y del token, que cambia
// cada vez que se enciende "Cámara del móvil") para que la próxima vez que se abra "/add" en
// este mismo móvil, cam-ui lo reconozca solo y no haga falta volver a leer ningún QR -- ver
// PhoneCamHub.add_device y el script de _PHONECAM_ADD_HTML.
(function () {
  var dev = "__PHONECAM_DEV_SECRET__";
  if (dev) {
    try { localStorage.setItem("camui_dev", dev); } catch (e) {}
  }
})();

function setStatus(txt, cls) {
  statusEl.textContent = txt;
  statusEl.className = cls || "";
}

var encoding = false;
function sendFrame() {
  if (encoding || inflight >= MAX_INFLIGHT || !stream) { return; }
  var src = v, vw = v.videoWidth, vh = v.videoHeight;
  if (trackReader) {
    // pantalla, con los fotogramas sacados de la pista: el último que llegó (si no hay ninguno
    // nuevo, la pantalla está quieta: se repite el anterior, como mucho una vez por segundo)
    if (!newFrame) {
      if (lastBlob && performance.now() - lastSentAt >= 1000) { postBlob(lastBlob, 0, 0, lastBlob.w, lastBlob.h); }
      return;
    }
    src = newFrame;
    vw = newFrame.displayWidth;
    vh = newFrame.displayHeight;
  }
  if (!vw) { return; }
  encoding = true;
  var t0 = performance.now();
  var k = Math.min(1, longSide() / Math.max(vw, vh));
  canvas.width = Math.max(2, Math.round(vw * k / 2) * 2);
  canvas.height = Math.max(2, Math.round(vh * k / 2) * 2);
  ctx2d.drawImage(src, 0, 0, canvas.width, canvas.height);
  if (src !== v) { src.close(); newFrame = null; }
  var w = canvas.width, h = canvas.height;
  canvas.toBlob(function (blob) {
    encoding = false;
    if (!blob) { return; }
    blob.w = w; blob.h = h;
    lastBlob = blob;
    postBlob(blob, t0, performance.now(), w, h);
  }, "image/jpeg", __PHONECAM_JPEG_QUALITY__);
}

function postBlob(blob, t0, tEnc, w, h) {
    inflight += 1;
    lastSentAt = performance.now();
    seq += 1;
    var t1 = performance.now();
    if (!t0) { t0 = t1; }
    var hdr = {"X-Camui-Stats": lastStats, "X-Camui-Seq": String(seq)};
    fetch("/cam/ingest/" + sid, {method: "POST", body: blob, headers: hdr})
      .then(function (r) {
        if (!r.ok) {
          setStatus("cam-ui no aceptó el fotograma (" + r.status + ")", "err");
          return;
        }
        // lo que de verdad llega, no solo «va bien»: antes ponía ✅ aunque fueran 3 fps
        var now = performance.now();
        sentTimes.push(now);
        postMs.push(now - t1);
        if (postMs.length > 30) { postMs.shift(); }
        while (sentTimes.length && now - sentTimes[0] > 3000) { sentTimes.shift(); }
        var span = sentTimes.length > 1 ? (now - sentTimes[0]) / 1000 : 0;
        var fps = span > 0.8 ? (sentTimes.length - 1) / span : 0;
        adapt(fps, span);
        var txt = (mode === "screen" ? "Compartiendo la pantalla con " : "Enviando a ") + pcName +
                  (fps && mode !== "screen" ? " · " + Math.round(fps) + " fps" : "") +
                  " · " + qualityLabel() + micLabel();
        // (una pantalla quieta da pocos fotogramas: ahí, pocos fps no son culpa de la wifi)
        if (fps && fps < __PHONECAM_SLOW_FPS__ && span > 2 && mode !== "screen") {
          setStatus("⚠️ " + txt + " — la wifi no da para más: acércate al router o usa la de 5 GHz",
                    "slow");
        } else {
          setStatus("✅ " + txt, "ok");
        }
      })
      .catch(function () { setStatus("Sin conexión con cam-ui ahora mismo…", "err"); })
      .finally(function () {
        inflight -= 1;
        lastStats = "enc=" + Math.round(t1 - t0) + ";post=" + Math.round(performance.now() - t1) +
                    ";w=" + w + ";h=" + h + ";n=" + MAX_INFLIGHT + (mode === "screen" ? ";scr=1" : "");
      });
}

// el ritmo: con la cámara, un temporizador normal; con la pantalla, uno en un «worker» (la página
// tapada no lo frena) y los fotogramas, de la pista misma si el navegador sabe (Chrome/Edge)
function startPump() {
  stopPump();
  var gen = tickGen;
  if (mode === "screen") {
    var vt = stream && stream.getVideoTracks()[0];
    if (vt && window.MediaStreamTrackProcessor) {
      try {
        trackReader = new MediaStreamTrackProcessor({track: vt}).readable.getReader();
      } catch (e) { trackReader = null; }
      if (trackReader) {
        var rd = trackReader;
        var pull = function () {
          rd.read().then(function (r) {
            if (r.value) {
              if (gen !== tickGen) { r.value.close(); return; }
              if (newFrame) { newFrame.close(); }
              newFrame = r.value;
              lastFrameAt = performance.now();
            }
            if (!r.done && gen === tickGen) { pull(); }
          }).catch(function () {});
        };
        pull();
      }
    }
    if (window.Worker && window.Blob && window.URL) {
      try {
        tickWorker = new Worker(URL.createObjectURL(new Blob(
          ["setInterval(function(){postMessage(0)}," + __PHONECAM_INTERVAL_MS__ + ")"],
          {type: "application/javascript"})));
        tickWorker.onmessage = function () { if (gen === tickGen) { sendFrame(); } };
        return;
      } catch (e) { tickWorker = null; }
    }
  }
  timer = setInterval(sendFrame, __PHONECAM_INTERVAL_MS__);
}
function stopPump() {
  tickGen += 1;
  if (timer) { clearInterval(timer); timer = null; }
  if (tickWorker) { tickWorker.terminate(); tickWorker = null; }
  if (trackReader) { try { trackReader.cancel(); } catch (e) {} trackReader = null; }
  if (newFrame) { try { newFrame.close(); } catch (e) {} newFrame = null; }
  lastBlob = null;
}

function micLabel() {
  return aState === "on" ? " · 🎤" : aState === "pc" ? " · 🔊 su sonido" :
         aState === "no" ? (mode === "screen" ? " · sin sonido" : " · sin micro") : "";
}
function audioBlock(x) {
  // cada bloque que da el micro (o silencio si ahora mismo no hay micro conectado: así la cuenta
  // de muestras sigue al reloj aunque se cambie de cámara)
  if (aOn) {
    if (!aPendN) { aPendStart = aFrame; }
    aPend.push(x);
    aPendN += x.length;
    while (aPendN > aRate * A_MAX_PEND_S && aPend.length > 1) {   // cam-ui no contesta: fuera lo viejo
      var d = aPend.shift();
      aPendN -= d.length;
      aPendStart += d.length;
    }
    if (!aBusy && aPendN >= aRate * A_CHUNK_S) { sendAudio(); }
  }
  aFrame += x.length;
}
function sendAudio() {
  var pcm = new Int16Array(aPendN), k = 0;
  aPend.forEach(function (b) {
    for (var i = 0; i < b.length; i++) {
      var y = b[i];
      pcm[k++] = y >= 1 ? 32767 : y <= -1 ? -32768 : Math.round(y * 32767);
    }
  });
  var first = aPendStart;
  aPend = []; aPendN = 0;
  aBusy = true;
  fetch("/cam/audio/" + sid, {method: "POST", body: pcm.buffer,
        headers: {"X-Camui-Rate": String(aRate), "X-Camui-AFrame": String(first),
                  "Content-Type": "application/octet-stream"}})
    .catch(function () {})
    .finally(function () { aBusy = false; });
}
function audioInit() {
  // en el mismo toque de «Empezar»: iOS solo deja arrancar el sonido así
  if (actx) {
    if (actx.state === "suspended") { actx.resume().catch(function () {}); }
    return;
  }
  var AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) { aWant = false; return; }
  try { actx = new AC(); } catch (e) { actx = null; aWant = false; return; }
  aRate = actx.sampleRate;
  var useSP = function () {
    var sp = actx.createScriptProcessor(4096, 1, 1);
    sp.onaudioprocess = function (ev) {
      audioBlock(new Float32Array(ev.inputBuffer.getChannelData(0)));
      ev.outputBuffer.getChannelData(0).fill(0);
    };
    sp.connect(actx.destination);          // (si no, no avanza; lo que sale es silencio)
    anode = sp;
    if (stream) { audioAttach(stream); }
  };
  if (actx.audioWorklet && window.AudioWorkletNode && window.Blob && window.URL) {
    var code = "class P extends AudioWorkletProcessor{constructor(){super();" +
      "this.b=new Float32Array(2048);this.n=0;}process(ins){var c=ins[0]&&ins[0][0];" +
      "var m=c?c.length:128;for(var i=0;i<m;i++){this.b[this.n++]=c?c[i]:0;" +
      "if(this.n===this.b.length){this.port.postMessage(this.b);this.b=new Float32Array(2048);" +
      "this.n=0;}}return true;}}registerProcessor('camui-mic',P);";
    var url = URL.createObjectURL(new Blob([code], {type: "application/javascript"}));
    actx.audioWorklet.addModule(url).then(function () {
      var nd = new AudioWorkletNode(actx, "camui-mic", {numberOfInputs: 1, numberOfOutputs: 1,
                                                       outputChannelCount: [1]});
      nd.port.onmessage = function (ev) { audioBlock(ev.data); };
      nd.connect(actx.destination);
      anode = nd;
      if (stream) { audioAttach(stream); }
    }).catch(useSP);
  } else {
    useSP();
  }
  if (actx.state === "suspended") { actx.resume().catch(function () {}); }
}
function audioAttach(s) {
  if (asrc) { try { asrc.disconnect(); } catch (e) {} asrc = null; }
  var tr = s.getAudioTracks ? s.getAudioTracks() : [];
  if (!actx || !anode || !tr.length) { return; }
  try {
    asrc = actx.createMediaStreamSource(new MediaStream([tr[0]]));
    asrc.connect(anode);
    aOn = true;
  } catch (e) { asrc = null; }
}

function startCapture() {
  var vid = {facingMode: facing, width: {ideal: 1920}, height: {ideal: 1080},
             frameRate: {ideal: __PHONECAM_FPS__}};
  // el micro sin las «mejoras» de las llamadas (cancelar eco, quitar ruido, volumen automático):
  // para grabar, el sonido tal cual
  var mic = aWant && actx ? {echoCancellation: false, noiseSuppression: false,
                             autoGainControl: false} : false;
  navigator.mediaDevices.getUserMedia({video: vid, audio: mic}).catch(function (err) {
    if (!mic) { throw err; }
    // sin micro (no dio permiso, no hay, está ocupado...): solo la imagen, como antes
    aWant = false;
    aState = "no";
    return navigator.mediaDevices.getUserMedia({video: vid, audio: false});
  }).then(function (s) {
    mode = "cam";
    useStream(s, s.getAudioTracks && s.getAudioTracks().length ? "on" : aState);
  }).catch(function (err) {
    setStatus("No se pudo usar la cámara: " + err.message, "err");
  });
}

function useStream(s, audio) {
  stream = s;
  v.srcObject = s;
  aState = audio;
  if (s.getAudioTracks && s.getAudioTracks().length) { audioAttach(s); }
  big.style.display = "none";
  bar.style.display = "flex";
  showButtons();
  setStatus(mode === "screen" ? "Compartiendo la pantalla con cam-ui…" :
            "Conectado — enviando a cam-ui…", "ok");
  startPump();
  if (navigator.wakeLock) {
    navigator.wakeLock.request("screen").then(function (wl) { wakeLock = wl; }).catch(function () {});
  }
}

function showButtons() {
  var scr = mode === "screen";
  document.getElementById("flip").style.display = scr ? "none" : "";
  document.getElementById("toscreen").style.display = (!scr && canScreen) ? "" : "none";
  document.getElementById("rescreen").style.display = scr ? "" : "none";
  document.getElementById("tocam").style.display = scr ? "" : "none";
}

// la pantalla (o una ventana, o una pestaña) de este ordenador; su sonido si se marca
// «compartir el audio» en la ventana del navegador, y si no, el del micro
function startScreen() {
  var opts = {video: {frameRate: {ideal: TARGET_FPS, max: TARGET_FPS}}, audio: scrAudio,
              systemAudio: "include", surfaceSwitching: "include", selfBrowserSurface: "exclude"};
  var mic = {echoCancellation: false, noiseSuppression: false, autoGainControl: false};
  navigator.mediaDevices.getDisplayMedia(opts).catch(function (err) {
    if (!scrAudio || !err || (err.name !== "TypeError" && err.name !== "NotSupportedError")) {
      throw err;
    }
    // este navegador no admite pedir el sonido de la pantalla: sin él (el del micro, si hay)
    scrAudio = false;
    opts.audio = false;
    return navigator.mediaDevices.getDisplayMedia(opts).catch(function (e2) {
      if (e2 && e2.name === "InvalidAccessError") {
        throw new Error("toca otra vez «Compartir la pantalla»");
      }
      throw e2;
    });
  }).then(function (s) {
    if (s.getAudioTracks().length || !aWant || !actx) {
      return {s: s, audio: s.getAudioTracks().length ? "pc" : "no"};
    }
    return navigator.mediaDevices.getUserMedia({audio: mic}).then(function (m) {
      m.getAudioTracks().forEach(function (t) { s.addTrack(t); });
      return {s: s, audio: "on"};
    }).catch(function () { return {s: s, audio: "no"}; });
  }).then(function (r) {
    if (stream) { stopTracks(true); }
    mode = "screen";
    var vt = r.s.getVideoTracks()[0];
    if (vt) {
      // «Dejar de compartir» del navegador
      vt.addEventListener("ended", function () { if (stream === r.s) { stopCapture(); } });
    }
    useStream(r.s, r.audio);
  }).catch(function (err) {
    if (err && err.name === "NotAllowedError") {
      setStatus(stream ? "Se sigue con lo de antes." : "No se compartió la pantalla.", stream ? "ok" : "err");
    } else {
      setStatus("No se pudo compartir la pantalla: " + ((err && err.message) || err), "err");
    }
  });
}

function stopTracks(keepAudio) {
  // keepAudio: se cambia de cámara (o de cámara a pantalla): el sonido sigue mandándose -- con
  // silencio mientras llega el nuevo --, para que su cuenta de muestras no dé un salto en cam-ui
  stopPump();
  if (!keepAudio) {
    aOn = false; aPend = []; aPendN = 0;
    if (asrc) { try { asrc.disconnect(); } catch (e) {} asrc = null; }
  }
  if (stream) { stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; }
}

function stopCapture() {
  stopTracks();
  mode = "cam";
  if (wakeLock) { wakeLock.release().catch(function () {}); wakeLock = null; }
  v.srcObject = null;
  big.style.display = "block";
  bar.style.display = "none";
  setStatus("Detenido. Toca «Empezar» para seguir.");
}

document.getElementById("start").onclick = function () {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setStatus("Este navegador no deja usar la cámara aquí.", "err");
    return;
  }
  if (aWant) { audioInit(); }
  startCapture();
};
if (canScreen) {
  document.getElementById("scrwrap").style.display = "block";
}
document.getElementById("screen").onclick = document.getElementById("toscreen").onclick =
    document.getElementById("rescreen").onclick = function () {
  if (aWant) { audioInit(); }
  startScreen();          // (en el mismo toque: si no, el navegador no deja)
};
document.getElementById("tocam").onclick = function () {
  stopTracks(true);
  if (aWant) { audioInit(); }
  startCapture();
};
document.getElementById("stop").onclick = stopCapture;
var qsel = document.getElementById("quality");
qsel.value = quality;
qsel.onchange = function () {
  quality = qsel.value;
  level = 0; levelSince = performance.now(); sentTimes = []; postMs = [];
  try { localStorage.setItem("camui_quality", quality); } catch (e) {}
};
// «Ver lo que sale del PC»: deja de mandar la cámara (la suelta de verdad) y vuelve a la página
// de «En la red» -- desde allí, «Añadir cámara del móvil» trae de vuelta aquí, sin QR
Array.prototype.forEach.call(document.querySelectorAll("button.view"), function (b) {
  b.onclick = function () {
    if (!viewerUrl) {
      setStatus("En el PC, «En la red» está apagada: actívala en Ajustes para ver aquí lo que sale.",
                "err");
      return;
    }
    stopCapture();
    location.href = viewerUrl;
  };
});
document.getElementById("flip").onclick = function () {
  facing = (facing === "environment") ? "user" : "environment";
  if (stream) { stopTracks(true); startCapture(); }
};
document.addEventListener("visibilitychange", function () {
  if (document.visibilityState === "visible" && stream && !wakeLock && navigator.wakeLock) {
    navigator.wakeLock.request("screen").then(function (wl) { wakeLock = wl; }).catch(function () {});
  }
});
</script>
</body></html>
"""
_PHONECAM_HTML = _PHONECAM_HTML.replace("__PHONECAM_INFLIGHT__", str(PHONECAM_INFLIGHT)).replace(
    "__PHONECAM_SLOW_FPS__", str(PHONECAM_SLOW_FPS)).replace(
    "__PHONECAM_LOW_FPS__", str(PHONECAM_AUTO_LOW_FPS)).replace(
    "__PHONECAM_INTERVAL_MS__", str(int(round(1000.0 / PHONECAM_FPS)))
).replace("__PHONECAM_JPEG_QUALITY__", str(PHONECAM_JPEG_QUALITY)
).replace("__PHONECAM_FPS__", str(PHONECAM_FPS)).replace(
    "__PHONECAM_ACHUNK__", str(PHONE_AUDIO_CHUNK_S)).encode("utf-8")


# ---- «/add»: la puerta de entrada fácil de escribir a mano (dirección fija, sin ningún código
# al final) para emparejar un móvil nuevo. Al entrar, la propia página pide la cámara del móvil
# -- no para mandar vídeo todavía, sino para leer con ella un código QR que, en cuanto se da ese
# permiso, cam-ui enciende en su propia ventana (ver CamApp._phonecam_show_pair_qr); ese QR es de
# un solo uso y lleva de verdad el token+sid de siempre (ver _PhoneCamHandler), así que lo único
# que de verdad protege que no se añada cualquiera de la wifi sigue siendo lo mismo que antes:
# hace falta estar delante de la pantalla del PC para verlo. En cuanto el móvil lo lee (con su
# propia cámara, por dentro de esta misma página, sin salir de ella), navega solo a la URL que
# llevaba dentro -- esa URL es «/cam?t=...&sid=...», la misma página de captura de siempre
# (_PHONECAM_HTML), sin cambiar nada de cómo manda los fotogramas.
_PHONECAM_ADD_HTML = """<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>cam-ui &middot; a&ntilde;adir c&aacute;mara</title>
<style>
html,body{margin:0;height:100%;background:#000;color:#ddd;font-family:system-ui,sans-serif;overflow:hidden}
#stage{position:relative;width:100%;height:100vh;display:flex;align-items:center;justify-content:center;background:#000}
video{width:100%;height:100%;object-fit:contain;background:#000}
button{background:#2b2f36;color:#eee;border:1px solid #4a4f58;border-radius:7px;
       padding:10px 18px;font-size:15px;cursor:pointer}
button:active{background:#3a3f48}
#status{position:absolute;top:0;left:0;right:0;padding:10px 14px;font-size:14px;text-align:center;
        background:linear-gradient(rgba(0,0,0,.32),transparent);color:#ddd;
        text-shadow:0 1px 3px rgba(0,0,0,.9)}
#status.err{color:#ffd9dc}
#status.ok{color:#bdf5c5}
#status.slow{color:#ffe7a8}
#retry{display:none;position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);max-width:82%;
     text-align:center;font-size:15px;line-height:1.5;background:#20242b;
     border:1px solid #4a4f58;border-radius:10px;padding:18px 22px}
#pwbtn{position:absolute;left:50%;bottom:max(22px, env(safe-area-inset-bottom));
       transform:translateX(-50%);opacity:.93;white-space:nowrap}
#pwbox{display:none;position:absolute;left:50%;top:36%;transform:translate(-50%,-50%);
       width:min(86%,360px);box-sizing:border-box;background:#20242b;border:1px solid #4a4f58;
       border-radius:10px;padding:16px 18px;font-size:15px;line-height:1.4}
#pwbox .t{font-weight:600;margin-bottom:4px}
#pwbox .h{font-size:13px;color:#aab0ba;margin-bottom:10px}
#pw{width:100%;box-sizing:border-box;font-size:17px;padding:10px;border-radius:7px;
    border:1px solid #4a4f58;background:#111;color:#eee}
#pwbox .row{margin-top:12px;display:flex;gap:10px}
#pwmsg{margin-top:10px;font-size:14px;min-height:1.2em}
#pwmsg.err{color:#ffd9dc}
#pwmsg.ok{color:#bdf5c5}
</style></head>
<body>
<div id="stage">
  <video id="v" autoplay playsinline muted></video>
  <div id="status">Pidiendo permiso de c&aacute;mara&hellip;</div>
  <div id="retry">
    <button id="retrybtn">&#128247; Reintentar</button>
  </div>
  <button id="pwbtn">&#128273; Usar contrase&ntilde;a</button>
  <div id="pwbox">
    <div class="t">Contrase&ntilde;a de este cam-ui</div>
    <div class="h">La que est&aacute; puesta en el PC, en Salida &rarr; C&aacute;mara del m&oacute;vil.
      En vez de leer el QR.</div>
    <input id="pw" type="password" autocomplete="off" autocapitalize="off" autocorrect="off"
           spellcheck="false" enterkeyhint="go">
    <div class="row"><button id="pwok">Entrar</button><button id="pwcancel">Cancelar</button></div>
    <div id="pwmsg"></div>
  </div>
</div>
<script>
__JSQR_JS_PLACEHOLDER__
(function () {
  var v = document.getElementById("v");
  var statusEl = document.getElementById("status");
  var retry = document.getElementById("retry");
  var canvas = document.createElement("canvas");
  var ctx2d = canvas.getContext("2d", {willReadFrequently: true});
  var scanning = false, readySent = false, timer = null;

  function setStatus(txt, cls) {
    statusEl.textContent = txt;
    statusEl.className = cls || "";
  }

  function scanOnce() {
    if (!scanning || v.videoWidth === 0) { return; }
    canvas.width = v.videoWidth;
    canvas.height = v.videoHeight;
    ctx2d.drawImage(v, 0, 0, canvas.width, canvas.height);
    var img;
    try { img = ctx2d.getImageData(0, 0, canvas.width, canvas.height); } catch (e) { return; }
    var code = null;
    try { code = jsQR(img.data, img.width, img.height); } catch (e) {}
    if (code && code.data && /^https:\\/\\//i.test(code.data) && code.data.indexOf("/cam?") !== -1) {
      scanning = false;
      if (timer) { clearInterval(timer); timer = null; }
      setStatus("¡Código leído! Conectando…", "ok");
      window.location.href = code.data;
    }
  }

  function startCamera() {
    retry.style.display = "none";
    setStatus("Pidiendo permiso de cámara…");
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus("Este navegador no deja usar la cámara aquí.", "err");
      retry.style.display = "block";
      return;
    }
    navigator.mediaDevices.getUserMedia({
      video: {facingMode: "environment", width: {ideal: 1280}, height: {ideal: 720}}, audio: false
    }).then(function (stream) {
      v.srcObject = stream;
      setStatus("Busca con la cámara el código QR que va a aparecer en el ordenador…", "ok");
      scanning = true;
      timer = setInterval(scanOnce, __PHONECAM_ADD_SCAN_MS__);
      if (!readySent) {
        readySent = true;
        camuiDeviceLabel(function (label) {
          fetch("/add/ready?label=" + encodeURIComponent(label), {method: "POST"}).catch(function () {
            setStatus("No se pudo avisar a cam-ui; comprueba que sigue abierto.", "err");
          });
        });
      }
    }).catch(function (err) {
      setStatus("No se pudo usar la cámara: " + err.message, "err");
      retry.style.display = "block";
    });
  }

  document.getElementById("retrybtn").onclick = startCamera;

  // Alternativa al QR: la contraseña puesta en el PC (Salida → Cámara del móvil). Va por HTTPS
  // en el cuerpo de la petición, nunca en la dirección; ver PHONECAM_PW_* y «/add/password».
  var pwbtn = document.getElementById("pwbtn"), pwbox = document.getElementById("pwbox");
  var pw = document.getElementById("pw"), pwmsg = document.getElementById("pwmsg");
  var pwok = document.getElementById("pwok"), pwBusy = false;
  function pwMsg(t, cls) { pwmsg.textContent = t; pwmsg.className = cls || ""; }
  function fmtWait(s) { s = s || 0; return s >= 90 ? Math.ceil(s / 60) + " min" : s + " s"; }
  pwbtn.onclick = function () {
    pwbox.style.display = "block"; pwbtn.style.display = "none"; pwMsg(""); pw.value = ""; pw.focus();
  };
  document.getElementById("pwcancel").onclick = function () {
    pwbox.style.display = "none"; pwbtn.style.display = "block";
  };
  function sendPw() {
    if (pwBusy) { return; }
    if (!pw.value) { pwMsg("Escribe la contraseña.", "err"); return; }
    pwBusy = true; pwok.disabled = true; pwMsg("Comprobando…");
    camuiDeviceLabel(function (label) {
      fetch("/add/password", {method: "POST", headers: {"Content-Type": "application/json"},
                              body: JSON.stringify({pass: pw.value, label: label})})
        .then(function (r) { return r.json(); })
        .then(function (j) {
          pwBusy = false; pwok.disabled = false;
          if (j && j.ok && j.url) {
            scanning = false;
            if (timer) { clearInterval(timer); timer = null; }
            pwMsg("¡Correcta! Conectando…", "ok");
            window.location.href = j.url;
            return;
          }
          var e = j && j.error;
          if (e === "nopass") {
            pwMsg("Este cam-ui no tiene contraseña: ponla en el PC (Salida → Cámara del móvil) o lee el QR.", "err");
          } else if (e === "wait") {
            pwMsg("Demasiados intentos: espera " + fmtWait(j.wait) + " y vuelve a probar.", "err");
          } else {
            pwMsg("Contraseña incorrecta." + (j && j.wait ? " Espera " + fmtWait(j.wait) +
                  " antes de volver a probar." : ""), "err");
          }
          pw.select();
        })
        .catch(function () {
          pwBusy = false; pwok.disabled = false;
          pwMsg("No se pudo comprobar: ¿sigue abierto cam-ui?", "err");
        });
    });
  }
  pwok.onclick = sendPw;
  pw.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); sendPw(); }
  });

  // Si este móvil ya se emparejó antes con este mismo cam-ui, tiene guardado su propio secreto
  // (ver _PHONECAM_HTML / PhoneCamHub.add_device) -- se intenta reconectar solo con él antes de
  // pedir la cámara para leer un QR nuevo. Si el PC no lo reconoce (p.ej. se "olvidó" desde
  // Ajustes, o es la configuración de otro cam-ui distinto), se cae al camino de siempre.
  var dev = null;
  try { dev = localStorage.getItem("camui_dev"); } catch (e) {}
  if (dev) {
    setStatus("Reconectando (ya emparejado antes)…");
    camuiDeviceLabel(function (label) {
    fetch("/add/reconnect?dev=" + encodeURIComponent(dev) + "&label=" + encodeURIComponent(label),
          {method: "POST"})
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j && j.ok && j.url) {
          window.location.href = j.url;
        } else {
          try { localStorage.removeItem("camui_dev"); } catch (e2) {}
          startCamera();
        }
      })
      .catch(function () { startCamera(); });
    });
  } else if (navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia) {
    // un ordenador (pack 63: para compartir su pantalla): lo normal es que no tenga cámara a mano
    // para leer el QR de la pantalla del otro PC -- de primeras, la contraseña; con su cámara,
    // también se puede leer el QR («Leer el QR con la cámara»)
    setStatus("En un ordenador: entra con la contraseña de este cam-ui (o lee el QR con la cámara).");
    document.getElementById("retrybtn").textContent = "📷 Leer el QR con la cámara";
    retry.style.display = "block";
    retry.style.top = "72%";
    pwbtn.onclick();
  } else {
    startCamera();   // primera vez: se pide directamente al cargar, sin tocar nada antes
  }
})();
</script>
</body></html>
"""
# en el propio móvil: «iPad» (también el que Safari presenta como un Mac de escritorio: es un
# «Mac» con pantalla táctil), «iPhone», o «Android · <modelo>» con el modelo que da el sistema
# (User-Agent Client Hints; a veces el nombre comercial, a veces un código de fábrica)
_PHONECAM_DEVICE_JS = """
function camuiDeviceLabel(cb) {
  var ua = navigator.userAgent || "";
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) { cb("iPad"); return; }
  if (/iPhone/.test(ua)) { cb("iPhone"); return; }
  if (/Android/.test(ua)) {
    var m = ua.match(/Android[^;)]*;\\s*([^;)]+?)(?:\\s+Build\\/[^;)]*)?\\)/);
    var fromUa = (m && ["K", "wv", "Mobile"].indexOf(m[1]) < 0) ? m[1] : "";
    var done = function (model) { cb(model ? "Android · " + model : "Android"); };
    try {
      if (navigator.userAgentData && navigator.userAgentData.getHighEntropyValues) {
        navigator.userAgentData.getHighEntropyValues(["model"])
          .then(function (h) { done((h && h.model) || fromUa); })
          .catch(function () { done(fromUa); });
        return;
      }
    } catch (e) {}
    done(fromUa);
    return;
  }
  // un ordenador (para compartir su pantalla, pack 63)
  if (/CrOS/.test(ua)) { cb("Chromebook"); return; }
  if (/Windows/.test(ua)) { cb("PC Windows"); return; }
  if (/Macintosh/.test(ua)) { cb("Mac"); return; }
  if (/Linux|X11/.test(ua)) { cb("PC Linux"); return; }
  cb("");
}
"""
_PHONECAM_ADD_HTML = _PHONECAM_ADD_HTML.replace(
    "__JSQR_JS_PLACEHOLDER__", _JSQR_JS + _PHONECAM_DEVICE_JS
).replace("__PHONECAM_ADD_SCAN_MS__", str(int(round(1000.0 / PHONECAM_FPS)))).encode("utf-8")


def _phonecam_load_devices():
    """Móviles ya emparejados antes (ver el comentario junto a PHONECAM_DEVICES_FILE). Se lee
    de disco en cada llamada, a propósito -- es un archivo pequeño y así "olvidar" uno desde
    Ajustes se nota al instante, sin tener que mantener ninguna copia en memoria sincronizada."""
    try:
        with open(PHONECAM_DEVICES_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _phonecam_save_devices(devices):
    try:
        with open(PHONECAM_DEVICES_FILE, "w", encoding="utf-8") as f:
            json.dump(devices, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("no se pudo guardar la lista de móviles recordados: %r", e)


def _phonecam_device_label(ua, hint=""):
    """Nombre por defecto de un móvil, en vez de «Móvil» a secas: «iPad», «iPhone» o «Android ·
    <modelo>». hint: lo que calculó la propia página (_PHONECAM_DEVICE_JS: distingue un iPad que
    se presenta como Mac y pide el modelo de Android por User-Agent Client Hints), si lo hay;
    si no, se saca del User-Agent (en Android, Chrome ya no lo trae: pone «K»)."""
    hint = re.sub(r"[\x00-\x1f<>\"]", "", urllib.parse.unquote(hint or "").strip())[:40]
    if hint:
        return hint
    ua = ua or ""
    if "iPad" in ua:
        return "iPad"
    if "iPhone" in ua:
        return "iPhone"
    m = re.search(r"Android[^;)]*;\s*([^;)]+?)(?:\s+Build/[^;)]*)?\)", ua)
    if m and m.group(1).strip() not in ("K", "wv", "Mobile", "Linux"):
        return "Android · " + m.group(1).strip()[:30]
    if "Android" in ua:
        return "Android"
    for key, nm in (("CrOS", "Chromebook"), ("Windows", "PC Windows"), ("Macintosh", "Mac"),
                    ("Linux", "PC Linux"), ("X11", "PC Linux")):
        if key in ua:
            return nm
    return "Móvil"


def _phone_icon(name):
    """«💻» si lo que se conecta por la página de «Cámara del móvil» es un ordenador (pack 63:
    para compartir su pantalla; ver _phonecam_device_label), «📱» si no."""
    return "💻" if re.match(r"^(PC\b|Mac\b|Chromebook)", name or "") else "📱"


def _phonecam_pc_name():
    """«cam-ui@nombre-del-pc.local», para que el móvil diga a qué equipo está mandando."""
    name = (socket.gethostname() or "").split(".")[0].strip().lower()
    name = re.sub(r"[^a-z0-9\-]", "", name)
    return "cam-ui@{0}.local".format(name) if name else "cam-ui"


# La claqueta (ver SYNC_CODE): página que abre un móvil cualquiera. Destellos y pitidos van atados
# al mismo reloj, el del sonido del propio móvil (Web Audio): cada pitido se programa a su hora
# exacta y la pantalla enseña en cada refresco el trozo del código que suena en ese momento por el
# altavoz (getOutputTimestamp, que ya cuenta el retraso del altavoz; si no lo hay, outputLatency).
_SYNC_HTML = """<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>cam-ui &middot; claqueta</title>
<style>
html,body{margin:0;height:100%;background:#000;color:#ddd;font-family:system-ui,sans-serif;
  overflow:hidden;-webkit-user-select:none;user-select:none;touch-action:manipulation}
#flash{position:fixed;left:0;top:0;right:0;bottom:0;background:#fff;display:none;z-index:9}
#ui{position:fixed;left:0;top:0;right:0;bottom:0;display:flex;flex-direction:column;
  align-items:center;justify-content:center;text-align:center;padding:24px;box-sizing:border-box}
h1{font-size:19px;font-weight:600;margin:0 0 18px;color:#ccc}
#msg{font-size:17px;line-height:1.45;color:#bbb;max-width:420px;white-space:pre-line;margin:14px 0}
#big{font-size:76px;font-weight:700;color:#555;min-height:90px}
#big.quiet{color:#262626}
#ui.quiet h1{color:#333}
#ui.quiet #msg{color:#555}
button{background:#2b2f36;color:#eee;border:1px solid #4a4f58;border-radius:10px;padding:16px 34px;
  font-size:21px;margin-top:10px}
button:active{background:#3a3f48}
#stop{background:#111;color:#555;border-color:#222;display:none}
#devs{width:100%;max-width:440px;font-size:14px;color:#aaa;margin:2px 0 6px}
#devs .h{font-size:22px;font-weight:700;color:#e3b341;margin:4px 0 2px}
#devs .h.ok{color:#3ddc84}
#devs .c{font-size:12px;color:#777;margin:0 0 6px}
#devs .r{display:flex;align-items:center;margin:4px 0}
#devs .n{flex:0 0 42%;text-align:left;font-size:13px;line-height:1.15;overflow-wrap:anywhere}
#devs .s{flex:0 0 58px;text-align:center;font-size:12px}
#devs .t{flex:1;position:relative;height:1px;background:#3a3f48}
#devs .d{position:absolute;top:-5px;width:10px;height:10px;border-radius:50%;margin-left:-5px}
#devs .z{position:absolute;top:-9px;height:18px;border-left:1px dashed #555}
#devs .o{position:absolute;top:-5px;width:6px;height:6px;border-radius:50%;margin-left:-5px;
  border:2px solid;background:#000}
#devs .l{position:absolute;top:-10px;height:20px;border-left:2px solid #2ea043}
#devs .v{flex:0 0 66px;text-align:right;font-size:12px}
#ui.quiet #devs{color:#4a4a4a}
#ui.quiet #devs .h{color:#6b5a26}
#ui.quiet #devs .h.ok{color:#1f6f43}
#ui.quiet #devs .c{color:#333}
#ui.quiet #devs .t{background:#222}
</style></head><body>
<div id="flash"></div>
<div id="ui">
  <h1 id="title">Claqueta</h1>
  <div id="big"></div>
  <div id="msg">&hellip;</div>
  <div id="devs"></div>
  <button id="go">Empezar</button>
  <button id="stop">Terminar</button>
</div>
<script>
var TOKEN = "__SYNC_TOKEN__";
var CODE = "__SYNC_CODE__";
var BIT = __SYNC_BIT__;
var HZ = __SYNC_TONE__;
var COUNT = __SYNC_COUNT__;
var PCNAME = __SYNC_PCNAME__;
var ctx = null, unlocked = false, emitting = false, runSeen = 0, wake = null, closed = false;
var playing = null;
var flash = document.getElementById("flash"), msg = document.getElementById("msg");
var big = document.getElementById("big"), go = document.getElementById("go");
var stop = document.getElementById("stop"), ui = document.getElementById("ui");
document.getElementById("title").textContent = "Claqueta de " + PCNAME;

function say(t, b) { msg.textContent = t; big.textContent = (b === undefined) ? "" : b; }
// el mapa de aparatos (lo mismo que en la ventana del PC: ver sync_devs_text y SyncDialog)
var devsKey = "", devsDiv = document.getElementById("devs");
function esc(t) {
  return String(t).replace(/[&<>"]/g, function (c) {
    return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; });
}
function shortName(t) {          // muy largo: el principio y el final (el final dice cuál es: «#3»)
  t = String(t);
  return t.length > 26 ? t.slice(0, 12) + "\u2026" + t.slice(-12) : t;
}
function drawDevs(d) {
  var quiet = ui.className === "quiet";       // parpadeando: todo apagado, que no estorbe
  var key = JSON.stringify(d || null) + quiet;
  if (key === devsKey) { return; }
  devsKey = key;
  if (!d || !d.rows) { devsDiv.innerHTML = ""; return; }
  var rows = d.rows.slice(), n = rows.length, k = 0, i, head, cap = "", vals = [];
  for (i = 0; i < n; i++) { if (rows[i].st === "ok") { k++; } }
  if (d.phase === "directo") {
    head = k < n ? "Faltan " + (n - k) + " de " + n : "Todas listas \u2713 (" + n + ")";
    cap = "\u2022 = cu\u00e1nto va cada una detr\u00e1s de la primera, ahora";
  } else if (d.phase === "medido") {
    head = "Medidas " + k + " de " + n + (k < n ? " \u00b7 sin medir: " + (n - k) : "");
    cap = "\u25cb = lo que tarda cada una de por s\u00ed \u00b7 \u25cf = ahora, con su retardo " +
          "(en la raya verde, a la vez)";
  } else {
    head = n + (n === 1 ? " c\u00e1mara" : " c\u00e1maras") + " por sincronizar";
  }
  if (d.sound !== null && d.sound !== undefined) {
    rows.push({n: "Sonido", st: "sonido", ms: d.sound, now: d.sound_now});
  }
  var nows = [];
  for (i = 0; i < rows.length; i++) {
    if (rows[i].ms !== null && rows[i].ms !== undefined) { vals.push(rows[i].ms); }
    if (rows[i].now !== null && rows[i].now !== undefined) {
      vals.push(rows[i].now);
      if (rows[i].st === "ok") { nows.push(rows[i].now); }
    }
  }
  nows.sort(function (a, b) { return a - b; });
  var line = nows.length ? nows[Math.floor(nows.length / 2)] : null;   // la raya de «a la vez»
  var lo = Math.min.apply(null, vals.concat([0])), hi = Math.max.apply(null, vals.concat([0]));
  var span = Math.max(100, hi - lo);
  lo -= 0.15 * span; hi += 0.15 * span;
  function pc(ms) { return (100 * (ms - lo) / (hi - lo)).toFixed(1) + "%"; }
  var col = quiet ? {ok: "#1f6f43", falta: "#6b5a26", no: "#444", sonido: "#24467a"} :
                    {ok: "#3ddc84", falta: "#e3b341", no: "#777", sonido: "#3b82f6"};
  var mark = {ok: "\u2713", falta: "falta", no: "no se vio", sonido: ""};
  var h = '<div class="h' + (n && k === n ? ' ok' : '') + '">' + esc(head) + '</div>';
  if (cap) { h += '<div class="c">' + esc(cap) + '</div>'; }
  for (i = 0; i < rows.length; i++) {
    var r = rows[i], has = r.ms !== null && r.ms !== undefined, c = col[r.st] || "#777";
    var hasNow = has && r.now !== null && r.now !== undefined, dot = "", val = "";
    if (hasNow) {
      dot = '<span class="o" style="left:' + pc(r.ms) + ';border-color:' + c + '"></span>' +
            '<span class="d" style="left:' + pc(r.now) + ';background:' + c + '"></span>';
      if (r.st === "sonido") {
        var df = Math.round(r.now - (line === null ? 0 : line));
        val = Math.abs(df) < 3 ? "a la vez" : (df > 0 ? "+" : "") + df + " ms";
      } else {
        val = (r.ms >= 0 ? "+" : "") + Math.round(r.ms) + " ms";
      }
    } else if (has) {
      dot = '<span class="d" style="left:' + pc(r.ms) + ';background:' + c + '"></span>';
      val = (r.ms >= 0 ? "+" : "") + Math.round(r.ms) + " ms";
    }
    h += '<div class="r"><span class="n" style="color:' + (r.st === "sonido" ? c : "") + '">' +
         esc(shortName(r.n)) + '</span><span class="s" style="color:' + c +
         (r.st === "ok" ? ';font-size:17px;font-weight:700' : '') + '">' + esc(mark[r.st] || "") +
         '</span><span class="t">' + (vals.length ? '<span class="z" style="left:' + pc(0) +
         '"></span>' : '') + (line !== null ? '<span class="l" style="left:' + pc(line) +
         '"></span>' : '') + dot + '</span><span class="v" style="color:' + c + '">' + val +
         '</span></div>';
  }
  devsDiv.innerHTML = h;
}
function show(b) { go.style.display = b ? "" : "none"; }
function post(what, run, extra) {
  return fetch("/sync/" + what + "?t=" + TOKEN + "&run=" + (run || 0) + (extra || ""),
               {method: "POST", body: "", cache: "no-store"}).catch(function () {});
}
function unlock() {
  if (!ctx) {
    var AC = window.AudioContext || window.webkitAudioContext;
    try { ctx = new AC({latencyHint: "interactive"}); } catch (e) { ctx = new AC(); }
  }
  try { if (navigator.audioSession) { navigator.audioSession.type = "playback"; } } catch (e) {}
  if (ctx.resume) { ctx.resume(); }
  var b = ctx.createBuffer(1, 1, 22050), s = ctx.createBufferSource();
  s.buffer = b; s.connect(ctx.destination); s.start(0);
  unlocked = true;
  try {
    if (navigator.wakeLock) {
      navigator.wakeLock.request("screen").then(function (w) { wake = w; }).catch(function () {});
    }
  } catch (e) {}
}
go.onclick = function () {
  unlock();
  show(false);
  say("Preparando la grabación de prueba en el PC\\u2026");
  post("go", 0);
};
stop.onclick = function () { finish(true); };
// qué está sonando por el altavoz a la hora p (performance.now): la hora del reloj del sonido
function heardAt(p) {
  if (ctx.getOutputTimestamp) {
    var ts = ctx.getOutputTimestamp();
    if (ts && ts.performanceTime > 0 && ts.contextTime > 0) {
      return ts.contextTime + (p - ts.performanceTime) / 1000;
    }
  }
  var lat = ctx.outputLatency || ctx.baseLatency || 0;
  return ctx.currentTime + (p - performance.now()) / 1000 - lat;
}
function countdown(run) {
  emitting = true;
  var n = COUNT;
  big.className = "";
  say("Enseña esta pantalla a las cámaras.", n);
  var iv = setInterval(function () {
    n -= 1;
    if (n > 0) { big.textContent = n; return; }
    clearInterval(iv);
    play(run);
  }, 1000);
}
function play(run) {
  var n = CODE.length, t0 = ctx.currentTime + 0.3, k, j;
  var o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.value = HZ;
  g.gain.setValueAtTime(0, ctx.currentTime);
  o.connect(g); g.connect(ctx.destination);
  for (k = 0; k < n; k++) {                     // un pitido por cada tramo de trozos encendidos
    if (CODE.charAt(k) === "1" && (k === 0 || CODE.charAt(k - 1) === "0")) {
      j = k;
      while (j < n && CODE.charAt(j) === "1") { j++; }
      var a = t0 + k * BIT, b = t0 + j * BIT;
      g.gain.setValueAtTime(0, a);
      g.gain.linearRampToValueAtTime(0.9, a + 0.003);
      g.gain.setValueAtTime(0.9, b - 0.003);
      g.gain.linearRampToValueAtTime(0, b);
    }
  }
  var end = t0 + n * BIT;
  o.start(t0 - 0.05); o.stop(end + 0.05);
  playing = {run: run, t0: t0, end: end, osc: o, gain: g, n: n};
  post("started", run);
  big.className = "quiet"; ui.className = "quiet";
  say("Enseña esta pantalla a cada cámara, 3 o 4 segundos a cada una (en el PC sale \\u2713 " +
      "en las que ya est\\u00e1n).\\nQue el micr\\u00f3fono del PC lo oiga un rato. Con todas, " +
      "termina sola.");
  stop.style.display = "";
  var frameMs = 16.7, last = 0;
  function frame(now) {
    if (!playing) { return; }
    if (last) { frameMs = 0.9 * frameMs + 0.1 * Math.min(50, now - last); }
    last = now;
    // lo que se dibuja ahora se ve en el próximo refresco y dura uno: el trozo de su mitad
    var t = heardAt(now + 1.5 * frameMs) - t0, i = Math.floor(t / BIT);
    flash.style.display = (i >= 0 && i < n && CODE.charAt(i) === "1") ? "block" : "none";
    var left = Math.ceil(end - ctx.currentTime);
    big.textContent = left > 0 ? left : "";
    if (ctx.currentTime < end + 0.2) { requestAnimationFrame(frame); return; }
    finish(false);
  }
  requestAnimationFrame(frame);
}
function finish(early) {
  if (!playing) { return; }
  var p = playing, now = ctx.currentTime;
  var bits = early ? Math.max(0, Math.min(p.n, Math.floor((now - p.t0) / BIT))) : p.n;
  playing = null;
  if (early) {
    try { p.gain.gain.cancelScheduledValues(now); p.gain.gain.setValueAtTime(0, now); } catch (e) {}
    try { p.osc.stop(now + 0.02); } catch (e) {}
  }
  flash.style.display = "none";
  stop.style.display = "none";
  emitting = false;
  big.className = ""; ui.className = "";
  post("done", p.run, "&bits=" + bits);
  say("Hecho. Midiendo en el PC\\u2026");
}
function poll() {
  fetch("/sync/state?t=" + TOKEN + (unlocked && !emitting ? "&ready=1" : ""), {cache: "no-store"})
    .then(function (r) {
      if (r.status === 403) { closed = true; return null; }
      return r.json();
    })
    .then(function (st) {
      if (closed) { if (playing) { finish(true); } say("La sincronización se ha cerrado en el PC."); show(false); return; }
      if (!st) { return; }
      drawDevs(st.devs);                                     // cuántas faltan, y cómo van
      if (emitting) {
        if (st.state === "terminando" && playing) { finish(true); }
        else if (playing && st.msg && !st.devs) { msg.textContent = st.msg; }  // «Listas 5 de 8...»
        return;
      }
      if (st.state === "grabando" && st.run !== runSeen) {
        if (!unlocked) { say("Toca \\u00abEmpezar\\u00bb."); show(true); return; }
        runSeen = st.run;
        show(false);
        countdown(st.run);
      } else if (st.state === "hecho" || st.state === "error") {
        say(st.msg || ""); go.textContent = "Otra vez"; show(true);
      } else if (st.state === "analizando" || st.state === "terminando") {
        say("Midiendo en el PC\\u2026"); show(false);
      } else if (st.state === "preparando") {
        say("Preparando la grabación de prueba en el PC\\u2026"); show(false);
      } else if (st.state === "esperando") {
        say(unlocked ? "Listo. Toca \\u00abEmpezar\\u00bb (aquí o en el PC)." :
            "Sube el volumen y quita el modo silencio.\\nLuego toca \\u00abEmpezar\\u00bb y enseña esta " +
            "pantalla a cada cámara."); show(true);
      }
    })
    .catch(function () {})
    .then(function () { if (!closed) { setTimeout(poll, 400); } });
}
poll();
</script>
</body></html>
"""


def sync_page(token, pcname=None):
    """La página de la claqueta, lista para servir (bytes)."""
    return (_SYNC_HTML.replace("__SYNC_TOKEN__", token)
            .replace("__SYNC_CODE__", "".join(str(int(b)) for b in SYNC_CODE[:SYNC_MAX_BITS]))
            .replace("__SYNC_BIT__", repr(float(SYNC_BIT_S)))
            .replace("__SYNC_TONE__", str(int(SYNC_TONE_HZ)))
            .replace("__SYNC_COUNT__", str(int(SYNC_COUNTDOWN_S)))
            .replace("__SYNC_PCNAME__", json.dumps(pcname or _phonecam_pc_name()))
            .encode("utf-8"))


class SyncBeacon:
    """Lo que se cuentan el PC y la página de la claqueta (/sync, ver _SYNC_HTML), por el
    servidor de «Cámara del móvil»: en qué paso va el PC (esperando, preparando, grabando,
    terminando -- el PC pide que pare --, analizando, hecho, error) y qué ha hecho el móvil (go:
    quiere empezar; started / done: empieza / termina, con los trozos que llegó a dar). Sin token
    válido (el del QR de esta vez), nada."""

    def __init__(self):
        self._lk = threading.Lock()
        self.token = None
        self.state = "apagado"
        self.run = 0
        self.msg = ""
        self.events = deque()
        self.seen_t = 0.0             # la última vez que preguntó la página
        self.ready_t = 0.0            # ... y dijo que está lista (sonido desbloqueado)
        self.devs = None              # cómo va cada aparato (ver CamApp._sync_devs)

    def open(self):
        with self._lk:
            if self.token is None:
                self.token = secrets.token_urlsafe(9)
            self.state, self.msg = "esperando", ""
            self.devs = None
            self.events.clear()
            return self.token

    def close(self):
        with self._lk:
            self.token, self.state, self.msg = None, "apagado", ""
            self.devs = None
            self.events.clear()

    def set_devs(self, devs):
        with self._lk:
            self.devs = devs

    def valid(self, token):
        with self._lk:
            return bool(self.token) and hmac.compare_digest(str(token), self.token)

    def set(self, state, msg="", new_run=False):
        with self._lk:
            if new_run:
                self.run += 1
            self.state, self.msg = state, msg
            return self.run

    def snapshot(self, ready=False):
        with self._lk:
            self.seen_t = time.time()
            if ready:
                self.ready_t = self.seen_t
            out = {"state": self.state, "run": self.run, "msg": self.msg}
            if self.devs is not None:
                out["devs"] = self.devs
            return out

    def post(self, kind, run=0, extra=None):
        with self._lk:
            self.events.append((kind, int(run or 0), time.time(), extra))

    def take(self):
        with self._lk:
            out = list(self.events)
            self.events.clear()
            return out

    def phone_seen(self, secs=2.5):
        return time.time() - self.seen_t < secs

    def phone_ready(self, secs=2.5):
        return time.time() - self.ready_t < secs


class AudioFeed:
    """Sonido que llega a trozos por la red -- el micro de un móvil (ver _PHONECAM_HTML) --,
    numerado por muestras desde que empezó, puesto aquí en la hora del reloj del PC para grabarlo
    en su propia pista (ver _HubSession._audio_writer).

    Cada trozo dice el número de su primera muestra (frame) y su ritmo (rate). Su última muestra
    ya se había oído cuando llegó el trozo, así que «llegada - (frame + n) / rate» es una cota de
    la hora (del PC) de la muestra 0. Se usa la más baja de los últimos PHONE_AUDIO_WINDOW s: la
    de los trozos que menos tardaron en llegar -- la wifi solo puede retrasar, nunca adelantar --,
    así que las esperas de la wifi no mueven el sonido; y si el reloj del móvil va un pelo más
    rápido o más lento que el del PC, o el móvil se salta un trozo, la cota se mueve con él.

    Para que eso no se oiga a saltos, cada trozo que sigue al anterior empieza justo donde acabó
    aquél, y solo se estira o se encoge (hasta PHONE_AUDIO_STRETCH, medio por ciento: no se nota)
    para ir llevando su final a donde dice la cota; un desfase de más de PHONE_AUDIO_JUMP (un hueco
    en el envío, el móvil en segundo plano...) se corrige de golpe. Y en los primeros
    PHONE_AUDIO_WINDOW s (aún no ha visto los trozos más rápidos), siempre de golpe: así se asienta
    enseguida, en vez de ir acercándose poco a poco durante medio minuto."""

    def __init__(self, keep=PHONE_AUDIO_KEEP):
        self._lk = threading.Lock()
        self.keep = float(keep)
        self._chunks = deque()       # [hora de su 1ª muestra, hora del final, muestras float32,
                                     #  1ª muestra del que le sigue pegado (o None)]
        self._cs = deque()           # (llegada, cota)
        self._next = None            # (frame que tocaría ahora, rate, hora donde acabó el último)
        self._since = None           # cuándo empezó (o volvió a empezar) a llegar
        self.last = 0.0              # cuándo llegó el último trozo
        self.rate = 0
        self.ch = 1                  # canales (1 el micro de un móvil; 2 el sonido de otro cam-ui)
        self.jumps = 0               # desfases corregidos de golpe (diagnóstico)
        self.peak = 0.0              # lo más fuerte del último trozo (0..1)

    def push(self, pcm, rate, frame, arrival=None, ch=1):
        """pcm: int16 little-endian (bytes o array), ch canales intercalados; frame: número de su
        primera muestra; arrival: cuándo llegó (hora del PC). True si se aceptó."""
        arrival = time.time() if arrival is None else float(arrival)
        ch = max(1, min(2, int(ch)))
        if isinstance(pcm, (bytes, bytearray, memoryview)):
            x = np.frombuffer(bytes(pcm[:len(pcm) // (2 * ch) * 2 * ch]), dtype="<i2")
        else:
            x = np.asarray(pcm, dtype=np.int16).ravel()
        x = x[:len(x) // ch * ch].reshape(-1, ch)
        n, rate, frame = len(x), int(rate), int(frame)
        if n == 0 or not 8000 <= rate <= 192000 or frame < 0:
            return False
        y = x.astype(np.float32) / 32768.0
        dur = n / float(rate)
        with self._lk:
            nx = self._next
            if nx is not None and (rate != nx[1] or frame < nx[0] - rate or ch != self.ch or
                                   arrival - self.last > 2.0):
                # otro ritmo, la cuenta empieza de nuevo (página recargada) o mucho rato sin nada
                self._cs.clear()
                nx = None
            if nx is None:
                self._since = arrival
            self._cs.append((arrival, arrival - (frame + n) / float(rate)))
            while self._cs[0][0] < arrival - PHONE_AUDIO_WINDOW:
                self._cs.popleft()
            c = min(b for _a, b in self._cs)
            want0 = frame / float(rate) + c
            want1 = want0 + dur
            settled = arrival - self._since >= PHONE_AUDIO_WINDOW
            if nx is not None and frame == nx[0] and (abs(want0 - nx[2]) <= PHONE_AUDIO_JUMP and
                                                      (settled or abs(want0 - nx[2]) < 0.0005)):
                t0 = nx[2]
                k = max(-PHONE_AUDIO_STRETCH, min(PHONE_AUDIO_STRETCH, (want1 - t0 - dur) / dur))
                t1 = t0 + dur * (1.0 + k)
                if self._chunks and self._chunks[-1][1] == t0:
                    self._chunks[-1][3] = y[0]        # para leer sin escalón entre los dos
            else:
                if nx is not None and settled:
                    self.jumps += 1
                t0, t1 = want0, want1
            self._chunks.append([t0, t1, y, None])
            while self._chunks and self._chunks[0][1] < arrival - self.keep:
                self._chunks.popleft()
            self._next = (frame + n, rate, t1)
            self.last, self.rate, self.ch = arrival, rate, ch
            self.peak = float(np.max(np.abs(y))) if n else 0.0
        return True

    def read(self, t, n, rate=PHONE_AUDIO_RATE, ch=None):
        """n muestras (float32, -1..1) a «rate» por segundo desde la hora t (del PC); silencio
        donde no hay nada (aún no ha llegado, ya se tiró, no se mandó). ch: canales que se
        quieren (n × ch); sin decirlo, en mono y en una sola dimensión."""
        tt = t + np.arange(n) / float(rate)
        with self._lk:
            have = self.ch
            chunks = []
            for c in reversed(self._chunks):      # (van por orden: lo que se pide, casi al final)
                if c[1] <= tt[0]:
                    if c[1] < tt[0] - 1.0:
                        break
                    continue
                if c[0] <= tt[-1]:
                    chunks.append(c)
        out = np.zeros((n, have), np.float32)
        for c0, c1, y, nxt in chunks:
            if c1 <= tt[0] or c0 > tt[-1] or y.shape[1] != have:
                continue
            m = (tt >= c0) & (tt < c1)
            if m.any():
                pos = (tt[m] - c0) * (len(y) / (c1 - c0))
                if nxt is not None:
                    y = np.vstack([y, np.asarray(nxt, np.float32).reshape(1, -1)])
                xp = np.arange(len(y))
                for k in range(have):
                    out[m, k] = np.interp(pos, xp, y[:, k])
        if ch is None:
            return out.mean(axis=1) if have > 1 else out[:, 0]
        if ch == have:
            return out
        return np.repeat(out, ch, axis=1) if have == 1 else out.mean(axis=1, keepdims=True)


class _PhoneStats:
    """Cómo llega un móvil (solo para camui.log, cada PHONECAM_STATS_SECONDS): fotogramas por
    segundo y el mayor hueco entre dos, tamaño y caudal, resolución, y lo que el propio móvil dice
    que tardó en codificar cada JPEG y en enviarlo (cabecera X-Camui-Stats de su página)."""

    def __init__(self):
        self.t0, self.n, self.bytes, self.gap, self.last = None, 0, 0, 0.0, None
        self.enc, self.post, self.wh, self.ua_told = [], [], None, False

    def add(self, now, size, stats, ua):
        out = []
        if not self.ua_told and ua:
            self.ua_told = True
            out.append("conectado desde «{0}»".format(ua[:160]))
        if self.t0 is None:
            self.t0 = now
        if self.last is not None:
            self.gap = max(self.gap, now - self.last)
        self.last = now
        self.n += 1
        self.bytes += size
        kv = dict(p.split("=", 1) for p in (stats or "").split(";") if "=" in p)
        try:
            self.enc.append(int(kv["enc"]))
            self.post.append(int(kv["post"]))
            self.wh = (int(kv["w"]), int(kv["h"]))
        except (KeyError, ValueError):
            pass
        el = now - self.t0
        if el >= PHONECAM_STATS_SECONDS:
            avg = lambda a: (sum(a) / float(len(a))) if a else 0.0
            out.append("{0:.1f} fps recibidos (hueco máx. {1:.0f} ms), {2}{3:.0f} KB por fotograma "
                       "({4:.1f} Mbit/s); en el móvil, de media: codificar {5:.0f} ms, enviar "
                       "{6:.0f} ms".format(
                           (self.n - 1) / el if self.n > 1 else 0.0, self.gap * 1000,
                           "{0}x{1}, ".format(*self.wh) if self.wh else "",
                           self.bytes / 1024.0 / self.n, self.bytes * 8 / el / 1e6,
                           avg(self.enc), avg(self.post)))
            self.t0, self.n, self.bytes, self.gap = now, 0, 0, 0.0
            self.enc, self.post = [], []
        return "; ".join(out)


class PhoneCamHub:
    """Recibe, por HTTPS, los fotogramas JPEG que manda el navegador de un móvil (ver
    _PHONECAM_HTML) y los vuelve a publicar en un segundo servidor -- este solo en 127.0.0.1,
    invisible desde la wifi -- como si fuera una cámara de red MJPEG de toda la vida. Cada móvil
    que se conecta a «/cam» (con el token correcto) es una sesión nueva; en cuanto manda su
    primer fotograma de verdad, se anota en new_cam_q para que CamApp la añada como cámara (eso
    ocurre en el hilo de Tk, nunca aquí: estos servidores corren en sus propios hilos).

    pair_q: igual que new_cam_q pero para el emparejamiento por «/add» -- cuando un móvil que
    está ahí pide el permiso de cámara (para leer un QR, ver _PHONECAM_ADD_HTML), se anota aquí
    la URL de una sesión nueva (todavía sin ningún fotograma) para que CamApp muestre su QR."""

    def __init__(self, new_cam_q, pair_q):
        self._new_cam_q = new_cam_q
        self._pair_q = pair_q
        self._lk = threading.Lock()
        self._cond = threading.Condition(self._lk)    # avisa de cada fotograma (ver wait_frame)
        self._sessions = {}             # sid -> {"name", "jpeg", "ts", "gen", "announced"}
        self.token = None
        self.port = None
        self.viewer = None              # IpServer de «En la red» (botón «Ver lo que sale del PC»)
        self.sync = SyncBeacon()        # la claqueta de «Sincronizar» (página /sync)
        self._https_srv = None
        self._local_srv = None
        self._cert_srv = None           # HTTP normal (sin cifrar): ver _PhoneCamCertHandler
        self.password = ""              # contraseña para añadir un móvil sin QR ("" = solo QR)
        self._pw_lk = threading.Lock()
        self._pw_fail = {}              # ip -> (fallos seguidos, bloqueada hasta)
        self._pw_global = deque()       # momentos de los fallos (de cualquiera)

    def check_password(self, ip, given):
        """Contraseña de «/add» (ver PHONECAM_PW_*). Devuelve (estado, segundos): "ok",
        "nopass" (no hay contraseña puesta en este PC), "wrong" (y cuánto tendrá que esperar
        antes del próximo intento, 0 si aún tiene intentos libres) o "wait" (bloqueado: cuánto
        falta). Mientras está bloqueado no se mira siquiera si la contraseña es buena."""
        now = time.time()
        with self._pw_lk:
            pw = self.password or ""
            if not pw:
                return "nopass", 0.0
            while self._pw_global and now - self._pw_global[0] > PHONECAM_PW_GLOBAL_WINDOW:
                self._pw_global.popleft()
            n, until = self._pw_fail.get(ip, (0, 0.0))
            if until > now:
                return "wait", until - now
            if len(self._pw_global) >= PHONECAM_PW_GLOBAL_MAX:
                return "wait", self._pw_global[0] + PHONECAM_PW_GLOBAL_WINDOW - now
            ok = hmac.compare_digest(given.encode("utf-8"), pw.encode("utf-8"))
            if ok:
                self._pw_fail.pop(ip, None)
                return "ok", 0.0
            n += 1
            wait = 0.0
            if n >= PHONECAM_PW_FREE:
                wait = min(PHONECAM_PW_LOCK_MAX, PHONECAM_PW_LOCK_S * 2 ** (n - PHONECAM_PW_FREE))
            self._pw_fail[ip] = (n, now + wait)
            self._pw_global.append(now)
            return "wrong", wait

    @property
    def active(self):
        return self._https_srv is not None

    @property
    def local_port(self):
        return self._local_srv.server_address[1] if self._local_srv is not None else None

    @property
    def cert_port(self):
        return self._cert_srv.server_address[1] if self._cert_srv is not None else None

    def n_sessions(self):
        cutoff = time.time() - PHONECAM_STALE_SECONDS
        with self._lk:
            return sum(1 for s in self._sessions.values() if s["ts"] and s["ts"] >= cutoff)

    def start(self, port=PHONECAM_PORT_DEFAULT):
        """Lanza los dos servidores. Devuelve (puerto_https, token). OSError si el puerto
        (o ninguno de los siguientes 20) está libre."""
        if self.active:
            return self.port, self.token
        cert, key = _phonecam_ensure_cert()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        self.token = secrets.token_urlsafe(16)
        with self._lk:
            self._sessions = {}
        local_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PhoneCamLocalHandler)
        local_srv.hub = self
        threading.Thread(target=local_srv.serve_forever, daemon=True).start()
        https_srv, last_err, p = None, None, int(port)
        for _ in range(20):
            try:
                https_srv = http.server.ThreadingHTTPServer(("0.0.0.0", p), _PhoneCamHandler)
                break
            except OSError as e:
                last_err = e
                p += 1
        if https_srv is None:
            local_srv.shutdown()
            local_srv.server_close()
            raise last_err
        https_srv.socket = ctx.wrap_socket(https_srv.socket, server_side=True)
        https_srv.hub = self
        threading.Thread(target=https_srv.serve_forever, daemon=True).start()
        # servidor aparte, en HTTP normal (sin cifrar) y visible en la wifi: solo sirve la CA
        # local de cam-ui para que un iPhone/iPad pueda instalarla como perfil de confianza (ver
        # PhoneCamCertDialog) -- tiene que ser HTTP sin más, nunca HTTPS, porque antes de
        # instalar esa CA el propio certificado de arriba todavía no es de fiar para el
        # dispositivo: es el mismo problema del huevo y la gallina que resuelve mitmproxy con
        # su "http://mitm.it". No es sensible (una CA es pública por diseño; su clave privada
        # nunca sale de aquí), así que no hace falta ningún token para llegar a ella.
        cert_srv = http.server.ThreadingHTTPServer(("0.0.0.0", 0), _PhoneCamCertHandler)
        cert_srv.hub = self
        threading.Thread(target=cert_srv.serve_forever, daemon=True).start()
        self._local_srv, self._https_srv, self._cert_srv, self.port = (
            local_srv, https_srv, cert_srv, p)
        return self.port, self.token

    def stop(self):
        for srv in (self._https_srv, self._local_srv, self._cert_srv):
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
        self._https_srv = self._local_srv = self._cert_srv = self.port = self.token = None
        with self._lk:
            self._sessions = {}
            self._cond.notify_all()

    def new_session(self, name, ip=None):
        sid = secrets.token_urlsafe(9)
        with self._lk:
            used = {s["name"] for s in self._sessions.values()}
            nm, n = name, 2
            while nm in used:
                nm = "{0} #{1}".format(name, n)
                n += 1
            self._sessions[sid] = {"name": nm, "jpeg": None, "ts": 0.0, "gen": 0, "announced": False,
                                   "st": _PhoneStats(), "ip": ip}
        return sid

    def drop_waiting(self, ip):
        """Quita las sesiones de ese móvil (por su IP) que aún esperaban a que leyera el QR -- sin
        ningún fotograma todavía --: si al final entra con la contraseña, aquella sobra, y si se
        quedara, su nombre haría que la nueva saliera como «… #2»."""
        with self._lk:
            for sid in [k for k, v in self._sessions.items()
                        if v.get("ip") == ip and not v.get("announced") and v.get("jpeg") is None]:
                del self._sessions[sid]

    def feed(self, sid, data, stats="", ua="", seq=0, ip=None):
        """True si se aceptó (sesión válida). La primera vez que una sesión manda un fotograma
        de verdad, se anota en new_cam_q -- exactamente una vez por sesión. stats/ua: lo que el
        móvil cuenta de sí mismo (X-Camui-Stats, User-Agent), solo para el registro. seq: su
        número (X-Camui-Seq): con varios envíos a la vez, uno más viejo puede llegar después de
        uno más nuevo, y ese no debe tapar al nuevo. ip: desde dónde llega (ver session_ip)."""
        announce = None
        with self._lk:
            s = self._sessions.get(sid)
            if s is None:
                return False
            if ip:
                s["ip"] = ip
            line = s.setdefault("st", _PhoneStats()).add(time.time(), len(data), stats, ua)
            if line:
                log.info("cámara del móvil «%s»: %s", s["name"], line)
            if seq and seq <= s.get("seq", 0):
                return True                    # llegó después de uno más nuevo: no se enseña
            if seq:
                s["seq"] = seq
            s["jpeg"], s["ts"], s["gen"] = data, time.time(), s["gen"] + 1
            s.setdefault("arr", deque(maxlen=90)).append(s["ts"])
            self._cond.notify_all()
            if not s["announced"]:
                s["announced"] = True
                announce = s["name"]
        if announce is not None:
            local_url = "http://127.0.0.1:{0}/phonecam/{1}.mjpg".format(self.local_port, sid)
            self._new_cam_q.append((announce, local_url))
        return True

    def latest(self, sid):
        with self._lk:
            s = self._sessions.get(sid)
            return None if s is None else (s["jpeg"], s["gen"], s["ts"])

    def feed_audio(self, sid, data, rate, frame, arrival=None):
        """Un trozo del sonido del micro de ese móvil (ver AudioFeed). True si se aceptó."""
        with self._lk:
            s = self._sessions.get(sid)
            if s is None:
                return False
            af = s.get("audio")
            if af is None:
                af = s["audio"] = AudioFeed()
                log.info("cámara del móvil «%s»: llega también su sonido (%s Hz)", s["name"], rate)
        return af.push(data, rate, frame, arrival)

    def audio_feed(self, sid):
        """El AudioFeed de esa sesión (o None si nunca mandó sonido)."""
        with self._lk:
            s = self._sessions.get(sid)
            return s.get("audio") if s else None

    def audio_active(self, sid):
        """¿Está llegando ahora el sonido de ese móvil?"""
        f = self.audio_feed(sid)
        return f is not None and time.time() - f.last < PHONE_AUDIO_ACTIVE_S

    def session_fps(self, sid):
        """Fotogramas por segundo que llegan de verdad de ese móvil (últimos 3 s), o None."""
        with self._lk:
            s = self._sessions.get(sid)
            arr = list(s.get("arr") or ()) if s else None
        if arr is None:
            return None
        now = time.time()
        a = [t for t in arr if t >= now - 3.0]
        if len(a) < 2 or a[-1] <= a[0]:
            return 0.0
        return (len(a) - 1) / (now - a[0]) if now - a[-1] > 1.0 else (len(a) - 1) / (a[-1] - a[0])

    def wait_frame(self, sid, gen, timeout):
        """(jpeg, gen, hora de llegada) en cuanto haya uno más nuevo que «gen» (o el mismo si se
        agota el tiempo); None si esa sesión ya no existe. Ver _PhoneSource."""
        with self._cond:
            s = self._sessions.get(sid)
            if s is not None and s["gen"] == gen:
                self._cond.wait(timeout)
                s = self._sessions.get(sid)
            return None if s is None else (s["jpeg"], s["gen"], s["ts"])

    def session_name(self, sid):
        with self._lk:
            s = self._sessions.get(sid)
            return s["name"] if s else "Móvil"

    def session_ip(self, sid):
        """Desde qué IP manda esa sesión sus fotogramas (None si no se sabe): dos sesiones desde
        la misma son el mismo móvil que ha vuelto a conectarse (ver CamApp._phonecam_reusable)."""
        with self._lk:
            s = self._sessions.get(sid)
            return s.get("ip") if s else None

    # ---- dispositivos ya emparejados antes (ver el comentario junto a PHONECAM_DEVICES_FILE) --
    # a diferencia de self._sessions (en memoria, se olvida al apagar «Cámara del móvil»), esto
    # vive en disco y sobrevive a apagar/encender e incluso a cerrar cam-ui del todo.

    def add_device(self, secret, name):
        with self._lk:
            devices = _phonecam_load_devices()
            now = time.time()
            devices[secret] = {"name": name, "auto": name, "added": now, "last": now}
            _phonecam_save_devices(devices)

    def upgrade_device_name(self, secret, label):
        """(al reconectar) Un móvil emparejado antes de que cam-ui supiera distinguirlos se llama
        «Móvil», «Móvil #3»...: si sigue con ese nombre genérico, pasa a llamarse lo que es
        («iPad», «Android · …»). Uno que se haya renombrado a mano no se toca. Devuelve su
        ficha (o None si no se conoce)."""
        if not secret:
            return None
        with self._lk:
            devices = _phonecam_load_devices()
            info = devices.get(secret)
            if not isinstance(info, dict):
                return info
            name = info.get("name") or ""
            if (label and label != "Móvil" and re.match(r"^Móvil( #\d+)*$", name)
                    and info.get("auto", name) == name):
                info["name"] = info["auto"] = label
                _phonecam_save_devices(devices)
            return info

    def touch_device(self, secret):
        """Anota que ese móvil se acaba de conectar (fecha de «última conexión»)."""
        with self._lk:
            devices = _phonecam_load_devices()
            if isinstance(devices.get(secret), dict):
                devices[secret]["last"] = time.time()
                _phonecam_save_devices(devices)

    def rename_device(self, secret, name):
        """Nombre nuevo para un móvil ya emparejado: es el que llevará su cámara la próxima vez
        que se conecte. False si no existe o el nombre está vacío."""
        name = re.sub(r"[\x00-\x1f]", "", (name or "")).strip()[:60]
        with self._lk:
            devices = _phonecam_load_devices()
            if not name or not isinstance(devices.get(secret), dict):
                return False
            devices[secret]["name"] = name
            _phonecam_save_devices(devices)
            return True

    def known_device(self, secret):
        if not secret:
            return None
        with self._lk:
            return _phonecam_load_devices().get(secret)

    def forget_device(self, secret):
        with self._lk:
            devices = _phonecam_load_devices()
            if secret not in devices:
                return False
            del devices[secret]
            _phonecam_save_devices(devices)
            return True

    def list_devices(self):
        with self._lk:
            devices = _phonecam_load_devices()
        return sorted(devices.items(), key=lambda kv: kv[1].get("added", 0) if isinstance(kv[1], dict) else 0)

    def drop_stale(self):
        """A ratos (como hls_idle_check): olvida del todo las sesiones caducadas hace mucho,
        para no acumular móviles que se cerraron o cambiaron de wifi hace rato."""
        cutoff = time.time() - PHONECAM_SESSION_MAX_AGE
        with self._lk:
            dead = [sid for sid, s in self._sessions.items() if s["ts"] and s["ts"] < cutoff]
            for sid in dead:
                del self._sessions[sid]


class _PhoneCamHandler(http.server.BaseHTTPRequestHandler):
    """Servidor HTTPS, en la wifi: sirve la página de captura (solo con el token correcto en
    «?t=»), la página de emparejamiento «/add» (sin token: por sí sola no añade nada, ver más
    abajo) y recibe los fotogramas que manda el móvil.

    HTTP/1.1 con keep-alive: antes (HTTP/1.0) cada fotograma abría una conexión nueva -- TCP,
    saludo TLS y arranque lento de TCP, varias idas y vueltas por la wifi en cada uno -- y eso,
    no el tamaño, era lo que limitaba un iPad real a ~3 fps (ver PHONECAM_INFLIGHT). Toda
    respuesta lleva Content-Length (ver _send) y todo cuerpo se lee entero (ver _drain_body)."""

    protocol_version = "HTTP/1.1"
    timeout = PHONECAM_KEEPALIVE_S

    def _viewer_url(self):
        """La página «En la red» de este PC, con el mismo nombre/IP con que el móvil llegó aquí
        (así funciona igual con la IP que con nombre.local), o "" si está apagada."""
        v = getattr(self.server.hub, "viewer", None)
        if v is None or not getattr(v, "active", False) or not getattr(v, "port", None):
            return ""
        host = (self.headers.get("Host") or "").strip()
        if host.startswith("["):
            host = host[:host.find("]") + 1]
        elif ":" in host:
            host = host.rsplit(":", 1)[0]
        if not host:
            ips = [ip for ip in _local_ips() if ip]
            host = ips[0] if ips else "127.0.0.1"
        return _http_url(host, v.port, "/")

    def _drain_body(self):
        """Lee y tira el cuerpo de una petición que no lo usa: con keep-alive, si se quedara en
        la conexión, se leería como el principio de la siguiente petición."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if 0 < n <= 65536:
            try:
                self.rfile.read(n)
            except OSError:
                self.close_connection = True
        elif n:
            self.close_connection = True

    def log_message(self, *_a):
        pass

    @staticmethod
    def _parse_qs(qs):
        out = {}
        for part in qs.split("&"):
            k, _, v = part.partition("=")
            if k:
                out[k] = v
        return out

    def do_GET(self):
        hub = self.server.hub
        path, _, qs = self.path.partition("?")
        if path in ("/add", "/movil"):
            # dirección fija, fácil de teclear a mano -- no hace falta ningún token para
            # llegar hasta aquí porque, por sí sola, esta página no añade ninguna cámara: solo
            # pide el permiso de cámara del móvil para leer el QR que de verdad emparejará (ver
            # /add/ready más abajo, y el comentario junto a _PHONECAM_ADD_HTML).
            self._send(200, _PHONECAM_ADD_HTML, "text/html; charset=utf-8", cache=False)
            return
        if path == "/sync" or path == "/sync/state":
            # la claqueta de «Sincronizar» (ver SyncBeacon): solo con el token de su QR
            params = self._parse_qs(qs)
            b = getattr(hub, "sync", None)
            if b is None or not b.valid(params.get("t", "")):
                self._send(403, "Dirección no válida.".encode("utf-8"), "text/plain; charset=utf-8")
                return
            if path == "/sync":
                self._send(200, sync_page(b.token), "text/html; charset=utf-8", cache=False)
            else:
                body = json.dumps(b.snapshot(ready=params.get("ready") == "1")).encode("utf-8")
                self._send(200, body, "application/json", cache=False)
            return
        if path != "/cam":
            self._send(404, b"", "text/plain")
            return
        params = self._parse_qs(qs)
        token = params.get("t", "")
        if not hub.token or token != hub.token:
            self._send(403, "Dirección no válida.".encode("utf-8"),
                       "text/plain; charset=utf-8")
            return
        # «sid»: la sesión que ya se acuñó en /add/ready y que el QR llevaba dentro -- se
        # reutiliza esa (así el PC sabe que es justo el móvil que leyó su QR); sin «sid», o si
        # ya caducó, se acuña una sesión nueva (compatibilidad con el enlace de toda la vida,
        # copiado o guardado a mano, sin pasar por «/add»).
        sid = params.get("sid", "")
        if not sid or hub.latest(sid) is None:
            sid = hub.new_session(_phonecam_device_label(self.headers.get("User-Agent")))
        # «dev»: el secreto persistente de este móvil (ver PhoneCamHub.add_device). Si ya viene
        # puesto y es uno que de verdad conocemos (vino de /add/reconnect, un móvil que ya se
        # había emparejado antes), se reutiliza tal cual. Si no (primera vez, recién leído el QR
        # en /add), se acuña uno nuevo y se guarda ya mismo -- así la próxima vez que este mismo
        # móvil abra «/add», entrará solo, sin tener que volver a leer nada.
        dev = params.get("dev", "")
        if not dev or hub.known_device(dev) is None:
            dev = secrets.token_urlsafe(24)
            hub.add_device(dev, hub.session_name(sid))
        else:
            hub.touch_device(dev)               # «última conexión» en la lista de Ajustes
        body = (_PHONECAM_HTML.replace(b"__PHONECAM_SID__", sid.encode("ascii"))
                              .replace(b"__PHONECAM_DEV_SECRET__", dev.encode("ascii"))
                              .replace(b"__PHONECAM_PCNAME__", _phonecam_pc_name().encode("utf-8"))
                              .replace(b"__PHONECAM_VIEWER_URL__", self._viewer_url().encode("utf-8")))
        self._send(200, body, "text/html; charset=utf-8", cache=False)

    def do_POST(self):
        hub = self.server.hub
        path, _, qs = self.path.partition("?")
        if not path.startswith(("/cam/ingest/", "/cam/audio/")) and path != "/add/password":
            self._drain_body()
        if path in ("/sync/go", "/sync/started", "/sync/done"):
            params = self._parse_qs(qs)
            b = getattr(hub, "sync", None)
            if b is None or not b.valid(params.get("t", "")):
                self._send(403, b"", "text/plain")
                return
            try:
                run = int(params.get("run", "0") or 0)
                bits = int(params["bits"]) if params.get("bits") else None
            except ValueError:
                run, bits = 0, None
            b.post(path[len("/sync/"):], run, bits)
            self._send(200, b'{"ok":true}', "application/json", cache=False)
            return
        if path == "/add/password":
            # alternativa al QR (ver PHONECAM_PW_*): {"pass": ..., "label": ...} en el cuerpo
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 4096:
                self.close_connection = True
                self._send(400, b"", "text/plain")
                return
            try:
                req = json.loads(self.rfile.read(n).decode("utf-8"))
                given, label = str(req.get("pass", "")), str(req.get("label", ""))[:80]
            except Exception:
                self._send(400, b"", "text/plain")
                return
            ip = self.client_address[0]
            st, wait = hub.check_password(ip, given)
            if st == "ok":
                hub.drop_waiting(ip)
                sid = hub.new_session(_phonecam_device_label(self.headers.get("User-Agent"), label))
                log.info("cámara del móvil: %s (%s) entra con la contraseña", ip, hub.session_name(sid))
                out = {"ok": True, "url": "/cam?t={0}&sid={1}".format(hub.token, sid)}
            else:
                if st == "wrong":
                    log.warning("cámara del móvil: contraseña incorrecta desde %s%s", ip,
                                " (tendrá que esperar {0:.0f} s)".format(wait) if wait else "")
                    time.sleep(0.5)              # que probar a lo loco cueste
                out = {"ok": False, "error": st, "wait": int(math.ceil(wait))}
            self._send(200, json.dumps(out).encode("utf-8"), "application/json; charset=utf-8",
                       cache=False)
            return
        if path == "/add/ready":
            # el móvil que está en /add ya tiene permiso de su cámara (para leer el QR, no
            # para mandar vídeo todavía): se acuña una sesión nueva y se avisa a CamApp para
            # que muestre su QR -- en cuanto ese QR se lea, el propio móvil navegará solo a
            # la URL que lleva dentro (/cam?t=...&sid=...), la misma página de captura de
            # siempre, sin nada más que hacer aquí.
            sid = hub.new_session(_phonecam_device_label(
                self.headers.get("User-Agent"), self._parse_qs(qs).get("label", "")),
                ip=self.client_address[0])
            ips = [ip for ip in _local_ips() if ip]
            host = ips[0] if ips else socket.gethostname()
            pair_url = _https_url(host, hub.port, "/cam?t={0}&sid={1}".format(hub.token, sid))
            hub._pair_q.append(pair_url)
            self._send(200, b"", "text/plain")
            return
        if path == "/add/reconnect":
            # el propio script de /add (ver _PHONECAM_ADD_HTML) manda aquí el secreto que ese
            # móvil guardó la primera vez que se emparejó (ver PhoneCamHub.add_device, en /cam).
            # Si se reconoce, se acuña una sesión nueva YA mismo -- atada al token de ESTA
            # puesta en marcha de «Cámara del móvil», que es nuevo cada vez -- y se devuelve la
            # URL final de golpe: sin QR, sin que nadie tenga que mirar la pantalla del PC. Si
            # no se reconoce (se "olvidó" desde Ajustes, o es otro cam-ui distinto), {"ok":
            # false} hace que ese mismo script caiga solo al camino de siempre.
            q = self._parse_qs(qs)
            dev = q.get("dev", "")
            info = hub.upgrade_device_name(dev, _phonecam_device_label(
                self.headers.get("User-Agent"), q.get("label", "")))
            if info is None:
                self._send(200, b'{"ok": false}', "application/json; charset=utf-8", cache=False)
                return
            sid = hub.new_session(info.get("name", "Móvil"))
            url = "/cam?t={0}&sid={1}&dev={2}".format(hub.token, sid, dev)
            body = json.dumps({"ok": True, "url": url}).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8", cache=False)
            return
        if path.startswith("/cam/audio/"):
            # el sonido del micro de ese móvil (pack 61): PCM de 16 bits, mono
            try:
                n = int(self.headers.get("Content-Length") or 0)
                rate = int(self.headers.get("X-Camui-Rate") or 0)
                frame = int(self.headers.get("X-Camui-AFrame") or 0)
            except ValueError:
                n = rate = frame = -1
            if n <= 0 or n > PHONE_AUDIO_MAX:
                self.close_connection = True
                self._send(413, b"", "text/plain")
                return
            try:
                data = self.rfile.read(n)
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True
                return
            arrival = time.time()
            ok = hub.feed_audio(path[len("/cam/audio/"):], data, rate, frame, arrival)
            self._send(200 if ok else 404, b"", "text/plain")
            return
        if not path.startswith("/cam/ingest/"):
            self._send(404, b"", "text/plain")
            return
        sid = path[len("/cam/ingest/"):]
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > PHONECAM_JPEG_MAX:
            self.close_connection = True       # su cuerpo no se ha leído: esta conexión no sirve
            self._send(413, b"", "text/plain")
            return
        try:
            data = self.rfile.read(n)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
            return
        try:
            seq = int(self.headers.get("X-Camui-Seq") or 0)
        except ValueError:
            seq = 0
        ok = hub.feed(sid, data, self.headers.get("X-Camui-Stats") or "",
                      self.headers.get("User-Agent") or "", seq, ip=self.client_address[0])
        self._send(200 if ok else 404, b"", "text/plain")

    def _send(self, code, body, ctype, cache=True):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if not cache:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class _PhoneCamLocalHandler(http.server.BaseHTTPRequestHandler):
    """Servidor solo en 127.0.0.1 (nunca en la wifi): aquí es donde ffmpeg va a buscar el
    vídeo de cada móvil conectado, exactamente igual que pediría el de cualquier otra cámara
    de red (ver _net_video_input) -- por eso basta con servir un MJPEG normal y corriente."""

    def log_message(self, *_a):
        pass

    def do_GET(self):
        hub = self.server.hub
        path = self.path.split("?", 1)[0]
        if not (path.startswith("/phonecam/") and path.endswith(".mjpg")):
            try:
                self.send_response(404)
                self.end_headers()
            except Exception:
                pass
            return
        sid = path[len("/phonecam/"):-len(".mjpg")]
        if hub.latest(sid) is None:          # sesión que no existe (o ya olvidada): 404 de verdad,
            try:                              # antes de comprometerse a un 200 -- así un ffmpeg
                self.send_response(404)       # que reintente ve un fallo claro, no un 200 vacío
                self.end_headers()
            except Exception:
                pass
            return
        boundary = "camuiphone"
        try:
            self.send_response(200)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=" + boundary)
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        last = None
        name = hub.session_name(sid)
        t_st, n_out, n_in0 = time.time(), 0, None
        log.info("cámara del móvil «%s»: ffmpeg empieza a leerla", name)
        try:
            while True:
                r = hub.latest(sid)
                if r is None:
                    break
                jpeg, gen, ts = r
                if jpeg is None or time.time() - ts > PHONECAM_STALE_SECONDS:
                    log.warning("cámara del móvil «%s»: %s; se corta para ffmpeg", name,
                                "sin imagen todavía" if jpeg is None else
                                "no manda nada desde hace {0:.0f} s".format(time.time() - ts))
                    break                              # el móvil dejó de mandar: "Sin señal"
                if n_in0 is None:
                    n_in0 = gen
                if time.time() - t_st >= PHONECAM_STATS_SECONDS:
                    el = time.time() - t_st
                    log.info("cámara del móvil «%s»: a ffmpeg le llegan %.1f fps (del móvil, %.1f)",
                             name, n_out / el, (gen - n_in0) / el)
                    t_st, n_out, n_in0 = time.time(), 0, gen
                if gen == last:
                    time.sleep(0.05)
                    continue
                last = gen
                n_out += 1
                self.wfile.write(b"--" + boundary.encode() + b"\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n")
                self.wfile.write(("Content-Length: " + str(len(jpeg)) + "\r\n\r\n").encode())
                self.wfile.write(jpeg)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            pass


_PHONECAM_CERT_PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Certificado de cam-ui</title>
<style>
body{background:#16181c;color:#e8e8e8;font:16px/1.5 -apple-system,"Segoe UI",sans-serif;
    max-width:460px;margin:32px auto;padding:0 20px}
h1{font-size:20px}
a.btn{display:inline-block;background:#3b82f6;color:#fff;text-decoration:none;
      padding:10px 18px;border-radius:8px;font-weight:600;margin:12px 0}
.muted{color:#8d949e;font-size:14px}
ol{padding-left:20px}
li{margin-bottom:10px}
.warn{background:#3a2a10;border:1px solid #d9a441;border-radius:8px;padding:12px 14px;margin:16px 0}
.warn code{display:block;background:#16181c;color:#fff;font-size:18px;padding:8px 10px;
           margin-top:8px;border-radius:6px;user-select:all;-webkit-user-select:all;word-break:break-all}
</style></head>
<body>
<h1>Certificado de cam-ui</h1>
%%NOSAFARI%%<p>Esto hace falta <strong>solo en iPhone/iPad</strong> para que Safari deje usar la cámara del
móvil con «Cámara del móvil». <strong>En Android no hace falta nada de esto</strong> -- con
«Avanzado → Continuar» en el aviso del navegador ya funciona.</p>
<p><a class="btn" href="/certificado.cer">⬇ Instalar certificado</a></p>
<ol>
<li>En <strong>Safari</strong> (en iPhone/iPad, Chrome y los demás navegadores solo lo descargan
como un archivo que no sirve), toca el enlace de arriba y luego «Permitir».</li>
<li>Ve a Ajustes → General → <strong>VPN y gestión de dispositivos</strong>, toca el perfil
«cam-ui» que acaba de descargarse e «Instalar» (pide el código de desbloqueo; hay que hacerlo
antes de 8 minutos o se borra). Puede avisar de que el perfil «no está firmado» o que su
autenticidad «no se puede verificar» -- es normal aquí: lo genera tu propio ordenador, no hace
falta que lo firme nadie más. Sigue con «Instalar» (puede pedirlo dos veces).</li>
<li>Ve a Ajustes → General → Información → Confianza de certificados, y activa el interruptor
junto a «cam-ui (red local)».</li>
</ol>
<p class="muted">Con esto hecho una sola vez, no hace falta repetirlo -- ni aunque el ordenador
cambie de red.</p>
</body></html>
"""
# en iPhone/iPad solo Safari instala un certificado desde una web: Chrome (CriOS), Firefox
# (FxiOS), Edge (EdgiOS), Opera (OPiOS) o la app de Google (GSA) lo descargan como un archivo
# suelto -- y el lector de QR del sistema abre el navegador predeterminado, que puede ser Chrome
_IOS_NOT_SAFARI_RE = re.compile(r"\b(CriOS|FxiOS|EdgiOS|OPiOS|GSA|DuckDuckGo|YaBrowser)/")
_PHONECAM_NOSAFARI = """<div class="warn"><strong>⚠ Esto no es Safari.</strong> En iPhone/iPad solo
Safari puede instalar el certificado: aquí solo se descargaría un archivo que no sirve. Abre
<strong>Safari</strong> y escribe esta dirección (o mantén el dedo sobre ella, «Copiar», y pégala
en Safari):<code>{url}</code></div>
"""


def _phonecam_cert_page(user_agent, host, path="/"):
    """La página de «Instalar certificado» (en «/» de su puerto, o en «/certificado» sin número
    de puerto), con el aviso de arriba si es iPhone/iPad y no Safari."""
    warn = ""
    if _IOS_NOT_SAFARI_RE.search(user_agent or ""):
        warn = _PHONECAM_NOSAFARI.format(url=html.escape("http://{0}{1}".format(host or "", path)))
    return _PHONECAM_CERT_PAGE.replace("%%NOSAFARI%%", warn).encode("utf-8")


class _PhoneCamCertHandler(http.server.BaseHTTPRequestHandler):
    """Servidor HTTP normal (sin cifrar) y visible en la wifi, aparte del de arriba: sirve la CA
    local de cam-ui para que un iPhone/iPad pueda instalarla como perfil de confianza (ver el
    comentario junto a PhoneCamHub.start y PhoneCamCertDialog, más abajo). Tiene que ser HTTP
    normal a propósito -- antes de instalar esa CA, el certificado HTTPS de siempre todavía no es
    de fiar para el dispositivo, así que servir esto por HTTPS sería el mismo problema que
    intenta resolver (el huevo y la gallina); mitmproxy resuelve esto exactamente igual, con su
    «http://mitm.it»."""

    def log_message(self, *_a):
        pass

    def do_GET(self):
        hub = self.server.hub
        path = self.path.split("?", 1)[0]
        if path == "/certificado.cer":
            try:
                from cryptography.hazmat.primitives.serialization import Encoding
                # la misma que firma el certificado HTTPS (y, si faltara, se crea: nunca más un
                # archivo vacío como antes, cuando seguía en uso uno de antes del pack 24)
                der = _phonecam_ensure_ca()[0].public_bytes(Encoding.DER)
            except Exception as e:
                log.error("«Instalar certificado»: no se pudo servir la CA:\n%s",
                          traceback.format_exc())
                self._send(500, ("<!doctype html><meta charset='utf-8'><p>cam-ui no pudo preparar "
                                 "el certificado ({0}). Mira camui.log en el ordenador.</p>").format(
                                     html.escape(type(e).__name__)).encode("utf-8"),
                           "text/html; charset=utf-8", cache=False)
                return
            # application/x-x509-ca-cert: el tipo que hace que Safari, al descargarlo, ofrezca
            # "Instalar perfil" en vez de un archivo suelto cualquiera (mismo tipo y misma
            # Content-Disposition que usa mitmproxy para esto mismo, ver
            # mitmproxy/addons/onboardingapp)
            self._send(200, der, "application/x-x509-ca-cert", cache=False,
                       disposition="attachment; filename=cam-ui-certificado.cer")
            return
        self._send(200, _phonecam_cert_page(self.headers.get("User-Agent"),
                                            self.headers.get("Host"), path),
                   "text/html; charset=utf-8", cache=False)

    def _send(self, code, body, ctype, cache=True, disposition=None):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if disposition:
                self.send_header("Content-Disposition", disposition)
            if not cache:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


# =====================================================================
#  Concentrador (motor nuevo, Ajustes → Avanzado)
# =====================================================================
# Con el motor de siempre, UN solo ffmpeg abre todas las cámaras (una detrás de otra: ~1,4 s cada
# USB barata) y las lee, y con ffmpeg 7/8 solo lee de cada una cuando el mosaico se lo pide: una
# cámara lenta (10 fps), cortada o retrasada a propósito frena a todas las demás, sus fotogramas se
# acumulan en el búfer del driver y la hora del «reloj común» se pone al leerlos, no al captarlos.
# El concentrador lo separa:
#   - cada cámara se abre en SU propio proceso (o hilo, si es de red), todas a la vez, y se lee
#     siempre, sin esperar a nadie: su fotograma lleva la hora de este PC a la que llegó (o, si
#     es otro cam-ui, la hora a la que se captó allí pasada al reloj de aquí -- X-Camui-T);
#   - un único reloj (los fps del mosaico) toma en cada tic, de cada cámara, el último fotograma
#     captado hasta ese instante (menos un retraso común D, lo justo para que la de otro PC ya
#     haya llegado) y se lo da a ffmpeg como un flujo crudo a ritmo fijo, una entrada por cámara;
#   - ffmpeg compone y graba exactamente igual que siempre, pero ya no espera a ninguna cámara:
#     una lenta repite su último fotograma, una cortada lo repite un rato y luego «Sin señal», y
#     se vuelve a conectar sola, sin reiniciar nada más. Reiniciar el mosaico (cambiar un ajuste,
#     empezar a grabar) ya no vuelve a abrir las cámaras.
# Probado de verdad con ffmpeg 6.1 y 7.0 (aquí no hay DirectShow: cámaras simuladas). Las horas
# de cada cámara son las de llegada al concentrador, así que la grabación va en el reloj de este
# PC igual que con «reloj común».
HUB_PIX = "yuv420p"                 # lo que cada cámara le da al concentrador y este a ffmpeg
HUB_HOLD_SECONDS = 2.0              # sin fotograma nuevo: se repite el último hasta esto, luego «Sin señal»
HUB_CHAIN_DELAY_DEFAULT = 0.25      # D con otro cam-ui encadenado, hasta medir cuánto tarda de verdad
HUB_CHAIN_MARGIN = 0.04             # D = lo que tardan casi todos (percentil 95) + esto
HUB_DELAY_MAX = 1.0
HUB_DELAY_MIN = 0.05                # siempre un poco: en Windows el reloj de los hilos va a saltos
                                    # de hasta ~15 ms, y así un tic que despierta antes de tiempo
                                    # nunca se pierde el fotograma que acaba de llegar
HUB_DEJITTER_N = 30                 # llegadas con las que se calcula el ritmo de cada cámara
HUB_KEEP_EXTRA = 0.2                # cada cámara guarda D + su retardo + esto de fotogramas
HUB_QUEUE_SECONDS = 2.0             # lo que se acumula como mucho si ffmpeg no da abasto
HUB_RETRY_WAITS = (1.0, 2.0, 3.0, 5.0)   # entre intentos de una cámara que no abre o se corta
HUB_DEFAULT_SIZE = (1280, 720)      # tamaño supuesto de una cámara nunca vista (se corrige solo)
HUB_JPEG_MAX_SIDE = 1920            # un móvil que manda 4K se decodifica ya reducido (draft JPEG)

_HUB_LUT_Y = np.clip(np.round(16 + np.arange(256) * 219 / 255.0), 0, 255).astype(np.uint8)
_HUB_LUT_C = np.clip(np.round(128 + (np.arange(256) - 128) * 224 / 255.0), 0, 255).astype(np.uint8)
_PHONE_SPEC_RE = re.compile(r"^http://127\.0\.0\.1:(\d+)/phonecam/([A-Za-z0-9_\-]+)\.mjpg$")


def _yuv_len(w, h):
    return w * h + 2 * ((w + 1) // 2) * ((h + 1) // 2)


def _hub_font(size):
    try:
        from PIL import ImageFont
    except Exception:
        return None
    for path in (PLACEHOLDER_FONT, "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        try:
            return ImageFont.load_default()
        except Exception:
            return None


def _hub_placeholder(w, h, text):
    """Fotograma yuv420p gris con un texto centrado («Iniciando…», «Sin señal: …»), dibujado con
    Pillow: no depende de que el ffmpeg instalado traiga drawtext."""
    im = Image.new("L", (w, h), 57)              # ~ gris 0x30 en rango de vídeo
    text = "".join(ch for ch in (text or "") if ord(ch) <= 0xFFFF).strip()
    try:
        from PIL import ImageDraw
        d = ImageDraw.Draw(im)
        fs = max(11, min(26, h // 11))
        for _ in range(3):
            font = _hub_font(fs)
            if font is None or not text:
                break
            x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
            if x1 - x0 <= w - 24 or fs <= 9:
                break
            fs = max(9, int(fs * (w - 24) / float(x1 - x0)))
        if font is not None and text:
            x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
            x, y = (w - (x1 - x0)) // 2, (h - (y1 - y0)) // 2
            d.rectangle((x - 10, y - 8, x + (x1 - x0) + 10, y + (y1 - y0) + 8), fill=24)
            d.text((x - x0, y - y0), text, fill=206, font=font)
    except Exception:
        pass
    return im.tobytes() + b"\x80" * (2 * ((w + 1) // 2) * ((h + 1) // 2))


def _yuv_planes(data, w, h):
    a = np.frombuffer(data, np.uint8, count=_yuv_len(w, h))
    cw, ch = (w + 1) // 2, (h + 1) // 2
    y = a[:w * h].reshape(h, w)
    u = a[w * h:w * h + cw * ch].reshape(ch, cw)
    v = a[w * h + cw * ch:].reshape(ch, cw)
    return y, u, v


def _yuv_resize(data, sw, sh, dw, dh):
    """Redimensiona un fotograma yuv420p (vecino más próximo). Solo de paso: una cámara que llega
    con otro tamaño del previsto se ve deformada un instante hasta que el mosaico se recoloca."""
    y, u, v = _yuv_planes(data, sw, sh)
    ry, rx = np.arange(dh) * sh // dh, np.arange(dw) * sw // dw
    cw, ch = (sw + 1) // 2, (sh + 1) // 2
    dcw, dch = (dw + 1) // 2, (dh + 1) // 2
    rcy, rcx = np.arange(dch) * ch // dch, np.arange(dcw) * cw // dcw
    return b"".join((y[ry][:, rx].tobytes(), u[rcy][:, rcx].tobytes(), v[rcy][:, rcx].tobytes()))


# Grabando con el motor nuevo, si una cámara se GIRA (pasa de apaisada a vertical o al revés,
# p. ej. el móvil de otro cam-ui encadenado) y así sigue este rato, el mosaico se recoloca sin
# dejar de grabar: se cierra el trozo grabado, se sigue en otro con el mosaico nuevo (mismo
# tamaño de vídeo, encajado con bandas negras si hace falta) y al parar se juntan en un solo
# archivo. Se pierden unas décimas de segundo en el salto. Otros cambios de forma (de 16:9 a
# 4:3...) no lo merecen: se ven enteros con bandas negras hasta parar (_yuv_fit).
ROT_SEGMENT_SETTLE = 1.5
ROT_SEGMENT_MIN_GAP = 5.0


def _orientation(size):
    """1 apaisada, -1 vertical, 0 casi cuadrada (no cuenta como giro)."""
    w, h = size
    if w > 1.15 * h:
        return 1
    if h > 1.15 * w:
        return -1
    return 0


def media_duration(path, ffmpeg=None):
    """Duración en segundos según ffmpeg («Duration: hh:mm:ss.cc»; cam-ui no lleva ffprobe), o
    None si no la dice (archivo roto o que no es vídeo)."""
    try:
        r = subprocess.run([ffmpeg or FFMPEG, "-hide_banner", "-i", path], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           creationflags=CREATE_NO_WINDOW, timeout=60, stdin=subprocess.DEVNULL)
        m = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return None


def concat_recordings(parts, dst, ffmpeg=None):
    """Junta trozos MKV grabados seguidos (mismo tamaño y códecs) en dst, sin recodificar
    (demuxer concat). Devuelve (ok, mensaje); solo si el resultado dura lo que suman los trozos
    (si uno estaba roto, ffmpeg puede acabar «bien» con menos) se borran los trozos."""
    lst = dst + ".lista.txt"
    durs = [media_duration(p, ffmpeg) for p in parts]
    if any(d is None for d in durs):
        bad = [os.path.basename(p) for p, d in zip(parts, durs) if d is None]
        return False, "trozo ilegible: {0}".format(", ".join(bad))
    try:
        with open(lst, "w", encoding="utf-8") as f:
            for p in parts:
                f.write("file '{0}'\n".format(os.path.abspath(p).replace("'", "'\\''")))
        cmd = [ffmpeg or FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat",
               "-safe", "0", "-i", lst, "-map", "0", "-c", "copy", dst]
        log.info("juntar trozos: %s", subprocess.list2cmdline(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=CREATE_NO_WINDOW, timeout=1800,
                           stdin=subprocess.DEVNULL)
        ok = r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0
        if ok:
            dj = media_duration(dst, ffmpeg)
            ok = dj is not None and dj >= 0.95 * sum(durs) - 0.5
            if not ok:
                log.error("juntar trozos: dura %s s y los trozos suman %.1f s", dj, sum(durs))
                try:
                    os.remove(dst)
                except Exception:
                    pass
        log.info("juntar trozos: rc=%s ok=%s %s", r.returncode, ok, (r.stderr or "")[-300:])
    except Exception as e:
        log.error("juntar trozos falló: %r", e)
        return False, str(e)
    finally:
        try:
            os.remove(lst)
        except Exception:
            pass
    if ok:
        for p in parts:
            try:
                os.remove(p)
            except Exception:
                pass
    return ok, (r.stderr or "")[-300:]


# ---- Sincronizar (packs 52 y 55): claqueta automática ----
# Cada cámara tarda lo suyo en llegar al PC (una USB poco, un móvil por wifi más, otro cam-ui
# encadenado bastante más) y el micrófono casi nada: en la grabación, el sonido iba por delante de
# la imagen, cada cámara por una cantidad distinta. Con «Sincronizar», un móvil cualquiera abre la
# página /sync (servida por cam-ui) y hace de claqueta: un «código de barras» en el tiempo
# (SYNC_CODE), diez trozos por segundo, cada uno blanco y con pitido o negro y en silencio, mientras
# se enseña a cada cámara. cam-ui graba la prueba, busca el código en el sonido y en la casilla de
# cada cámara, y con lo que llega tarde cada una ajusta su «Retardo ms» y el «Ajuste A/V» del
# sonido -- todas a la vez que la más lenta.
# Pack 55: antes eran 24 destellos sueltos en 30 s; con 8 cámaras, a cada una le tocaban tres o
# cuatro y la medida salía justa o no salía. Ahora cualquier segundo y medio que vea una cámara
# basta para saber exactamente en qué momento del código está, y cada cambio blanco/negro que ve
# afina la medida (cientos, no tres).
SYNC_BIT_S = 0.0937          # cada trozo del código (~0,1 s: lo ve bien hasta una cámara a 10 fps).
                             # No es 0,1 justo a propósito: así los cambios caen cada vez en un momento
                             # distinto de los fotogramas (a 30, 25, 20, 15 o 10 fps), y entre todos
                             # dicen la hora mucho más fino que un fotograma
SYNC_CODE_BITS = 10          # código de un registro de 10 bits: 1023 trozos sin repetirse (102 s)
SYNC_MAX_S = 90.0            # lo más que dura la claqueta (se termina antes con «Terminar»)
SYNC_TONE_HZ = 2500          # el pitido: por encima de la voz y de casi todo el ruido de una sala
SYNC_COUNTDOWN_S = 3         # el móvil cuenta 3-2-1 antes de empezar
SYNC_TAIL_S = 4.0            # al terminar se sigue grabando esto (lo que tarde la más lenta)
SYNC_SEARCH = (-1.0, 4.0)    # (s) una cámara puede ir de 1 s antes a 4 s después del sonido
SYNC_MIN_SEEN_S = 1.5        # lo que una cámara tiene que ver (u oír el micrófono) para fiarse
SYNC_MAX_SPREAD = 0.025      # (s) lo más que pueden discrepar los trozos de lo visto entre sí
SYNC_LIMIT_MS = 2000         # lo más que se pone en «Retardo ms» y en «Ajuste A/V»
SYNC_CANDIDATES = 8         # picos de la búsqueda gruesa que se afinan (con 3, una cámara que veía
                            # poco y flojo podía quedarse fuera aunque encajara con 0,9)
SYNC_START_TIMEOUT_S = 25.0  # grabando la prueba, si el móvil no empieza en este tiempo: se cancela


def sync_code(n=SYNC_CODE_BITS):
    """El código de la claqueta: una secuencia pseudoaleatoria de longitud máxima (registro de
    desplazamiento de n bits con realimentación x^10 + x^7 + 1): 2^n - 1 trozos que parecen al
    azar, mitad encendidos y mitad apagados, en los que ningún tramo de n seguidos se repite. Como
    los decimales de pi, pero hecha a propósito para esto: cualquier trozo de 1 s que vea una
    cámara dice en qué momento exacto del código está, y no se parece a ningún otro."""
    taps = {10: (10, 7)}[n]
    state = [1] * n
    out = []
    for _ in range(2 ** n - 1):
        out.append(state[-1])
        fb = state[taps[0] - 1] ^ state[taps[1] - 1]
        state = [fb] + state[:-1]
    return out


SYNC_CODE = sync_code()
SYNC_MAX_BITS = min(len(SYNC_CODE), int(round(SYNC_MAX_S / SYNC_BIT_S)))


def _sync_on_time(code, bit):
    """F(t): cuánto tiempo ha estado encendida la claqueta entre su principio y t (s); para muchas
    t a la vez. Lo encendido en un intervalo (a, b] es F(b) - F(a)."""
    arr = np.asarray(code, dtype=np.float64)
    cum = np.concatenate([[0.0], np.cumsum(arr) * bit])
    n = len(arr)

    def F(t):
        t = np.clip(np.asarray(t, dtype=np.float64), 0.0, n * bit)
        k = np.minimum((t / bit).astype(np.int64), n - 1)
        return cum[k] + arr[k] * (t - k * bit)
    return F


def _moving_mean(x, w):
    """Media de cada columna en una ventana centrada de w filas (para quitar lo lento: luz,
    exposición automática...)."""
    w = max(1, int(w))
    n = x.shape[0]
    cs = np.concatenate([np.zeros((1,) + x.shape[1:], np.float64),
                         np.cumsum(x, axis=0, dtype=np.float64)])
    i = np.arange(n)
    a = np.clip(i - w // 2, 0, n)
    b = np.clip(i + w // 2 + 1, 0, n)
    shape = (n,) + (1,) * (x.ndim - 1)
    return (cs[b] - cs[a]) / (b - a).reshape(shape)


def _parabolic(y, i):
    """Pico fino (en fracción de muestra) alrededor de y[i]."""
    if i <= 0 or i >= len(y) - 1:
        return float(i)
    a, b, c = float(y[i - 1]), float(y[i]), float(y[i + 1])
    den = a - 2 * b + c
    return float(i) if den >= 0 else i + 0.5 * (a - c) / den


def _sync_corr(x, tmpl):
    """Correlación de cada columna de x con tmpl, para todos los desfases k >= 0 en que el
    principio de tmpl cae dentro de x: out[k] = suma_i x[k + i] * tmpl[i]."""
    n, m = x.shape[0], len(tmpl)
    nfft = 1 << int(math.ceil(math.log(n + m, 2)))
    X = np.fft.rfft(x, nfft, axis=0)
    T = np.conj(np.fft.rfft(tmpl, nfft))
    T = T.reshape((-1,) + (1,) * (x.ndim - 1))
    return np.fft.irfft(X * T, nfft, axis=0)[:n]


def _sync_run_ffmpeg(cmd, on_chunk=None, chunk=0, timeout=300):
    """ffmpeg con la salida cruda por stdout (a trozos de «chunk» bytes a on_chunk, o entera) y
    lo que cuenta por stderr (showinfo) en un archivo aparte -- sin atascarse con ninguno de los
    dos. Devuelve (bytes de stdout o None, texto de stderr)."""
    errf = tempfile.TemporaryFile()
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf, stdin=subprocess.DEVNULL,
                             creationflags=CREATE_NO_WINDOW)
        out = []
        t_end = time.time() + timeout
        try:
            while True:
                if time.time() > t_end:
                    p.kill()
                    break
                if on_chunk is not None:
                    b = p.stdout.read(chunk)
                    if len(b) < chunk:
                        break
                    on_chunk(b)
                else:
                    b = p.stdout.read(1 << 20)
                    if not b:
                        break
                    out.append(b)
        finally:
            p.stdout.close()
            p.wait(30)
        errf.seek(0)
        err = errf.read().decode("utf-8", "replace")
        return (None if on_chunk is not None else b"".join(out)), err
    finally:
        errf.close()


_SHOWINFO_PTS_RE = re.compile(r"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*(-?[0-9.]+)")


def sync_read_audio(path, ffmpeg=None, sr=16000, stream=0):
    """(hora del primer instante, muestras mono float32 a sr) del sonido de una grabación, con
    las horas de la propia grabación (-copyts: así casan con las del vídeo); (None, None) si no
    tiene sonido. stream: qué pista de sonido (0, la principal; 1... las de los móviles)."""
    cmd = [ffmpeg or FFMPEG, "-hide_banner", "-nostdin", "-copyts", "-i", path,
           "-map", "0:a:{0}".format(int(stream)),
           "-af", "ashowinfo,aresample={0},aformat=sample_fmts=flt:channel_layouts=mono".format(sr),
           "-f", "f32le", "-"]
    try:
        raw, err = _sync_run_ffmpeg(cmd)
    except Exception as e:
        log.error("sincronizar: no se pudo leer el sonido: %r", e)
        return None, None
    m = _SHOWINFO_PTS_RE.search(err or "")
    if not raw or m is None:
        return None, None
    x = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<f4").astype(np.float32)
    return float(m.group(1)), x


def sync_read_video(path, tiles, W, H, ffmpeg=None, max_w=1920, across=80):
    """(horas de cada fotograma, [por casilla: brillo medio de cada cuadradito, fotogramas × filas
    × columnas]) de una grabación del mosaico. Se lee en gris (como mucho max_w de ancho),
    fotograma a fotograma, sin guardarla entera; cada casilla, en unos «across» cuadraditos de
    ancho, sea grande o pequeña (con 8 cámaras, el móvil se ve pequeño en cada una)."""
    s = max(1, int(math.ceil(W / float(max_w))))
    w2, h2 = (W // s) - (W // s) % 2, (H // s) - (H // s) % 2
    boxes = []
    for (x, y, w, h) in tiles:
        cell = max(4, int(w // s) // across)
        x0, y0 = min(int(x // s), w2 - cell), min(int(y // s), h2 - cell)
        cw = max(1, min(int(w // s) // cell, (w2 - x0) // cell))
        ch = max(1, min(int(h // s) // cell, (h2 - y0) // cell))
        boxes.append((x0, y0, cw, ch, cell))
    rows = [[] for _ in boxes]

    def one(b):
        f = np.frombuffer(b, dtype=np.uint8).reshape(h2, w2)
        for i, (x0, y0, cw, ch, cell) in enumerate(boxes):
            r = f[y0:y0 + ch * cell, x0:x0 + cw * cell].reshape(ch, cell, cw, cell)
            rows[i].append(r.mean(axis=(1, 3), dtype=np.float32).astype(np.float16))

    cmd = [ffmpeg or FFMPEG, "-hide_banner", "-nostdin", "-copyts", "-i", path, "-map", "0:v:0",
           "-vf", "scale={0}:{1}:flags=area,format=gray,showinfo".format(w2, h2),
           "-f", "rawvideo", "-"]
    _raw, err = _sync_run_ffmpeg(cmd, one, w2 * h2, timeout=900)
    times = [float(t) for t in _SHOWINFO_PTS_RE.findall(err or "")]
    n = min(len(times), len(rows[0]) if rows else 0)
    return (np.array(times[:n], dtype=np.float64),
            [np.array(r[:n], dtype=np.float16).reshape((n, ch, cw))
             for r, (_x0, _y0, cw, ch, _c) in zip(rows, boxes)])


def sync_audio_lag(t0, x, sr, code=None, bit=SYNC_BIT_S, tone=SYNC_TONE_HZ, info=None):
    """Dónde empieza el código de la claqueta en el sonido: (hora del primer trozo, segundos oídos,
    desacuerdo en s entre trozos), o None si no se oye bien. Vale que el micrófono solo oiga
    parte (el móvil se aleja). Primero el código entero, encajado al milisegundo; luego, afinado
    con el principio de cada pitido (el final se alarga con el eco de la sala). En info["why"],
    por qué no, si no."""
    info = {} if info is None else info
    code = list(SYNC_CODE[:SYNC_MAX_BITS] if code is None else code)
    if x is None or t0 is None or len(x) < 2 * sr or not code:
        info["why"] = "sin sonido"
        return None
    X = np.fft.rfft(x.astype(np.float64))
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    X[(f < tone - 250) | (f > tone + 250)] = 0
    y = np.fft.irfft(X, len(x))
    hop = max(1, sr // 1000)                                   # 1 ms por casilla
    n = len(y) // hop
    env = np.sqrt(np.convolve((y[:n * hop] ** 2).reshape(n, hop).mean(axis=1),
                              np.ones(3) / 3.0, "same"))
    lo_, hi_ = float(np.percentile(env, 20)), float(np.percentile(env, 99.5))
    if not hi_ > 1.5 * lo_ + 1e-12:
        info["why"] = "no se oye el pitido (el sonido apenas sube a 2,5 kHz)"
        return None
    v = np.clip((env - lo_) / (hi_ - lo_), 0, 1.2)
    v = v - _moving_mean(v[:, None], 2000)[:, 0]
    B = bit * 1000.0                                           # ms por trozo (no entero)
    nt = int(len(code) * B)
    tmpl = 2.0 * np.asarray(code, dtype=np.float64)[
        np.minimum((np.arange(nt) / B).astype(np.int64), len(code) - 1)] - 1.0
    if n <= len(tmpl) // 8:
        info["why"] = "la grabación es más corta que lo que se busca"
        return None
    C = _sync_corr(v[:, None], tmpl)[:, 0]
    k0 = int(np.argmax(C))
    far = np.ones(len(C), bool)
    far[max(0, k0 - 300):k0 + 300] = False
    if not C[k0] > 0 or (far.any() and C[k0] < 2.5 * max(0.0, float(C[far].max()))):
        info["why"] = "no se oye la claqueta (o dos momentos encajan casi igual)"
        return None
    # afinar con el principio de cada pitido
    rises = np.array([i * B for i in range(len(code))
                      if code[i] and (i == 0 or not code[i - 1])], dtype=np.float64)
    d = np.maximum(np.diff(env, prepend=env[0]), 0)
    idx = np.arange(len(d), dtype=np.float64)

    def fine(l0, sel=None):
        r = rises if sel is None else rises[sel]
        grid = l0 + np.arange(-12.0, 12.25, 0.25)
        sc = np.array([np.interp(g + r, idx, d, left=0, right=0).sum() for g in grid])
        j = int(np.argmax(sc))
        return float(grid[0] + 0.25 * _parabolic(sc, j)), float(sc[j])
    lf, _s = fine(float(k0))
    # lo oído, segundo a segundo; y lo que discrepan trozos de 2 s entre sí
    heard = []
    for w0 in range(0, len(tmpl) - 999, 1000):
        a = int(round(lf)) + w0
        seg = v[a:a + 1000] if 0 <= a and a + 1000 <= n else None
        if seg is None or seg.std() <= 0 or tmpl[w0:w0 + 1000].std() <= 0:
            continue
        if np.corrcoef(seg, tmpl[w0:w0 + 1000])[0, 1] > 0.6:
            heard.append(w0)
    info["oidos"] = len(heard)
    if len(heard) < SYNC_MIN_SEEN_S:
        info["why"] = "oída muy poco rato"
        return None
    parts = []
    hs = set(heard)
    for w0 in heard:
        if w0 + 1000 in hs:
            sel = (rises >= w0) & (rises < w0 + 2000)
            if sel.sum() >= 3:
                parts.append(fine(lf, sel)[0])
    spread = float(np.median(np.abs(np.asarray(parts) - lf))) / 1000.0 if parts else 0.0
    info["desacuerdo_ms"] = round(spread * 1000, 1)
    if spread > SYNC_MAX_SPREAD:
        info["why"] = "sus trozos no coinciden entre sí"
        return None
    return t0 + lf / 1000.0, float(len(heard)), spread


def _sync_source_frames(flat, times, dt):
    """Para cada fotograma del mosaico, la imagen de la cámara que enseña: hasta cuándo recogió
    luz (su primera aparición en el mosaico) y durante cuánto (desde la anterior). Una cámara más
    lenta que el mosaico se repite: esos fotogramas repetidos no traen nada nuevo."""
    N = len(times)
    new = np.ones(N, bool)
    if N > 20:
        d = np.zeros(N)
        d[1:] = np.abs(np.diff(flat, axis=0)).mean(axis=1)
        hi = float(np.percentile(d[1:], 75))
        if hi > 0:
            new = d > 0.3 * hi
            new[0] = True
            if new.mean() > 0.9:
                new[:] = True
    ni = np.nonzero(new)[0]
    prev_t = np.concatenate([[times[0] - dt], times[ni[:-1]]])
    w_new = np.clip(times[ni] - prev_t, dt, 0.15)
    owner = np.maximum.accumulate(np.where(new, np.arange(N), 0))
    wmap = np.zeros(N)
    wmap[ni] = w_new
    return times[owner], wmap[owner]


def sync_video_lag(times, cells, lo, hi, code=None, bit=SYNC_BIT_S, info=None, quick=False,
                   min_rho=0.75, spread_k=1.0):
    """Dónde empieza el código de la claqueta en una casilla del vídeo (entre lo y hi): (hora del
    primer trozo, segundos vistos, desacuerdo en s entre trozos), o None si no se ve bien (y en
    info["why"], por qué). El móvil puede estar en cualquier sitio de la imagen y moverse, y verse
    solo un rato; y lo visto puede ser cualquier tramo del código (la claqueta puede haber
    empezado antes que estas imágenes: así se mira también en directo, ver SyncLive). Cada
    fotograma recoge la luz de su intervalo (y una cámara lenta se repite en el mosaico): se
    compara con lo que vería, trozo a trozo, al milisegundo. quick: afinando menos (en directo
    solo hace falta saber si se ve; ver SyncLive). min_rho / spread_k: lo exigente (ver
    analyze_sync: una cámara que ya salió ✓ en directo, buscada solo donde se la vio)."""
    info = {} if info is None else info
    code = list(SYNC_CODE[:SYNC_MAX_BITS] if code is None else code)
    if cells is None or len(times) < 20 or cells.shape[0] != len(times) or hi <= lo or not code:
        info["why"] = "pocas imágenes"
        return None
    N = len(times)
    flat = cells.reshape(N, -1).astype(np.float32)
    # a fps fijos; las horas de la grabación vienen redondeadas al milisegundo (MKV): el paso,
    # con todas (la mediana de 33 y 34 ms da 33, y en 12 s ya son 0,12 s de error)
    dt = float(times[-1] - times[0]) / (N - 1)
    if not dt > 0:
        info["why"] = "horas raras"
        return None
    F = _sync_on_time(code, bit)
    T = len(code) * bit
    t_end, win = _sync_source_frames(flat, times, dt)
    info["fps"] = round(1.0 / dt, 1)
    info["fps_camara"] = round(1.0 / max(dt, float(np.median(win))), 1)
    hw = max(3, int(round(1.0 / dt)) | 1)
    hp = flat - _moving_mean(flat, hw).astype(np.float32)
    # el móvil, esté donde esté: cuando se enciende es lo que más sube de la imagen, y cuando se
    # apaga, lo que más baja (sigue al código aunque se mueva de un cuadradito a otro)
    g = (hp.max(axis=1) + hp.min(axis=1)).astype(np.float64)
    g -= _moving_mean(g[:, None], hw)[:, 0]

    def preds(Ls):
        """lo que vería cada fotograma si la claqueta empezara a cada hora de Ls (fotogramas ×
        horas): cuánto de su intervalo de luz cae en trozos encendidos (0 a 1), sin lo lento."""
        Lr = np.asarray(Ls, dtype=np.float64)[None, :]
        te, w = t_end[:, None], win[:, None]
        p = (F(te - Lr) - F(te - w - Lr)) / w
        p = np.where((te - Lr > -w) & (te - Lr < T + w), p, 0.0)
        return p - _moving_mean(p, hw)

    def pred(L):
        return preds([L])[:, 0]

    def corrs(gg, Ls):
        """correlación normalizada con cada hora (sin normalizar ganarían las horas en que los
        cambios caen justo entre fotogramas)"""
        out = []
        for c0 in range(0, len(Ls), 128):
            P = preds(Ls[c0:c0 + 128])
            out.append((gg @ P) / (np.sqrt((P * P).sum(axis=0)) + 1e-9))
        return np.concatenate(out) if out else np.zeros(0)

    # 1) a lo grande: cada medio fotograma entre lo y hi
    Ls = np.arange(lo, hi, dt / 2.0)
    score = corrs(g, Ls)
    cands = []                                     # los picos más altos, separados
    for kk in np.argsort(-score):
        if score[kk] <= 0 or len(cands) >= SYNC_CANDIDATES:
            break
        if all(abs(Ls[kk] - Ls[c]) > 2.5 * dt for c in cands):
            cands.append(int(kk))
    if not cands:
        info["why"] = "nada parecido a la claqueta"
        return None

    def fine(gl, L0_, mask=None):
        """la hora, al milisegundo, cerca de L0_, a la que mejor encaja"""
        step = 0.004 if quick else 0.001
        grid = L0_ + np.arange(-1.5 * dt, 1.5 * dt + 1e-9, step)
        gg = gl if mask is None else np.where(mask, gl, 0.0)
        sc = corrs(gg, grid)
        jj = int(np.argmax(sc))
        return float(grid[0] + step * _parabolic(sc, jj))

    def per_second(gl, L):
        """lo bien que va con la claqueta (correlación), segundo a segundo de la claqueta"""
        p_f = pred(L)
        rel = t_end - L
        out = {}
        for s0 in range(max(0, int(rel.min())), int(math.ceil(min(T, rel.max())))):
            m = (rel >= s0) & (rel < s0 + 1)
            if m.sum() < 4 or p_f[m].std() <= 0 or gl[m].std() <= 0:
                continue
            out[s0] = float(np.corrcoef(gl[m], p_f[m])[0, 1])
        return out, rel

    def run_quality(gl, L):
        """el mejor tramo seguido de segundos en que va con ella (cada uno, correlación > 0,6), y
        la correlación de todo ese tramo junto: (correlación, segundos, tramo). Junto dice mucho
        más que segundo a segundo: 30 trozos seguidos no encajan por casualidad."""
        r, rel = per_second(gl, L)
        best = (0.0, 0, [])
        run = []
        for s0 in sorted(r) + [None]:
            if s0 is not None and r[s0] > 0.6 and (not run or s0 == run[-1] + 1):
                run.append(s0)
                continue
            if len(run) >= 2:
                m = (rel >= run[0]) & (rel < run[-1] + 1)
                p_f = pred(L)
                if gl[m].std() > 0 and p_f[m].std() > 0:
                    rho = float(np.corrcoef(gl[m], p_f[m])[0, 1])
                    if rho * math.sqrt(len(run)) > best[0] * math.sqrt(max(1, best[1])):
                        best = (rho, len(run), list(run))
            run = [s0] if (s0 is not None and r[s0] > 0.6) else []
        return best

    # de los picos más altos, el que mejor va con la claqueta allí donde se ve (afinado al
    # milisegundo cada uno; dos que acaban en el mismo sitio son el mismo); si dos van casi igual
    # de bien, mejor no decir nada que equivocarse
    ev = []
    for kc in cands:
        L_ = fine(g, float(Ls[kc]))
        if any(abs(L_ - e[3]) < 2.5 * dt for e in ev):
            continue
        rho, n, run = run_quality(g, L_)
        ev.append((rho * math.sqrt(n) if rho > 0 else 0.0, rho, n, L_, run))
    ev.sort(key=lambda e: -e[0])
    info["candidatos"] = [(round(e[3], 3), round(e[1], 2), e[2]) for e in ev]
    if not ev or not ev[0][0] > 0:
        info["why"] = "no se ve la claqueta"
        return None
    _q, rho, n, Lf, run = ev[0]
    info["vistos"] = run
    if n < SYNC_MIN_SEEN_S or rho < min_rho:
        info["why"] = ("vista muy poco rato ({0} s seguidos)".format(n) if n < SYNC_MIN_SEEN_S else
                       "se parece poco ({0:.2f})".format(rho))
        return None
    if len(ev) > 1 and ev[1][0] > 0.75 * ev[0][0]:
        info["why"] = "dudoso: dos momentos del código encajan casi igual"
        return None
    seen = run
    rel = t_end - Lf
    if quick:
        return Lf, float(len(seen)), 0.0
    # lo que discrepan entre sí trozos de 2 s de lo visto
    parts = []
    ss = set(seen)
    for s0 in seen:
        if s0 + 1 in ss:
            parts.append(fine(g, Lf, (rel >= s0) & (rel < s0 + 2)))
    spread = float(np.median(np.abs(np.asarray(parts) - Lf))) if parts else 0.0
    info["desacuerdo_ms"] = round(spread * 1000, 1)
    # lo que se puede pedir depende de cuántas imágenes da la cámara: a 30 fps, 25 ms; una de 15
    # fps (camui.log real: la EOS, 26 ms, rechazada por 1 ms) o de 10, la mitad de su imagen
    lim = spread_k * max(SYNC_MAX_SPREAD, 0.5 / max(1.0, info["fps_camara"]))
    if spread > lim:
        info["why"] = "sus trozos no coinciden entre sí ({0:.0f} ms)".format(spread * 1000)
        return None
    return Lf, float(len(seen)), spread


def analyze_sync(path, tiles, W, H, labels, has_audio=True, ffmpeg=None, nbits=None, live=None,
                 xaudio=None):
    """Mide una grabación de prueba con la claqueta: {"audio": (hora, segundos oídos, desacuerdo)
    o None, "cams": {etiqueta: (hora, segundos vistos, desacuerdo) o None}}. nbits: los trozos
    del código que llegó a dar el móvil (si terminó antes). live: {etiqueta: hora (del PC) a la
    que empezaba la claqueta en esa cámara} de las que salieron ✓ en directo (SyncLive.lags).
    xaudio: los nombres de las pistas de sonido aparte (las de los móviles, pack 61), en su orden:
    cada una se mide igual que el sonido principal, en res["xaudio"][nombre]."""
    code = SYNC_CODE[:max(10, min(SYNC_MAX_BITS, int(nbits or SYNC_MAX_BITS)))]
    res = {"audio": None, "cams": {}, "info": {}}
    t_a = time.time()
    if has_audio:
        t0, x = sync_read_audio(path, ffmpeg)
        ia = res["info"]["sonido"] = {}
        res["audio"] = sync_audio_lag(t0, x, 16000, code, info=ia)
        log.info("sincronizar: sonido %s (%.0f s grabados): %s", "oído" if res["audio"] else "NO",
                 0 if x is None else len(x) / 16000.0,
                 "empieza a {0:.4f} s, {1:.0f} s oídos, ±{2:.1f} ms".format(
                     res["audio"][0], res["audio"][1], res["audio"][2] * 1000)
                 if res["audio"] else ia.get("why"))
    res["xaudio"] = {}
    for k, nm in enumerate(xaudio or ()):
        t0x, xx = sync_read_audio(path, ffmpeg, stream=(1 if has_audio else 0) + k)
        ix = res["info"]["sonido de " + nm] = {}
        rx = res["xaudio"][nm] = sync_audio_lag(t0x, xx, 16000, code, info=ix) \
            if xx is not None else None
        log.info("sincronizar: sonido de «%s»: %s", nm,
                 "empieza a {0:.4f} s, {1:.0f} s oídos, ±{2:.1f} ms".format(rx[0], rx[1], rx[2] * 1000)
                 if rx else ix.get("why") or "no se pudo leer")
    times, series = sync_read_video(path, tiles, W, H, ffmpeg)
    log.info("sincronizar: vídeo %d imágenes (%.1f s), %d casillas, código de %d trozos; leído en "
             "%.1f s", len(times), float(times[-1] - times[0]) if len(times) > 1 else 0.0,
             len(series), len(code), time.time() - t_a)
    a = res["audio"][0] if res["audio"] else None

    def measure(i, lab, lo, hi, **kw):
        inf = res["info"][lab] = {}
        try:
            r = sync_video_lag(times, series[i], lo, hi, code, info=inf, **kw)
        except Exception as e:
            log.error("sincronizar: falló la medida de «%s»: %r", lab, e)
            return None
        log.info("sincronizar: «%s» %s; %s", lab,
                 "empieza a {0:.4f} s ({1:+.0f} ms respecto al sonido), {2:.0f} s vistos, "
                 "±{3:.1f} ms".format(r[0], (r[0] - a) * 1000 if a is not None else 0, r[1],
                                     r[2] * 1000) if r else "NO: " + str(inf.get("why")),
                 dict((k, v) for k, v in inf.items() if k != "why"))
        return r
    for i, lab in enumerate(labels):
        res["cams"][lab] = None
        if i >= len(series) or not len(times):
            continue
        if a is not None:
            res["cams"][lab] = measure(i, lab, a + SYNC_SEARCH[0], a + SYNC_SEARCH[1])
        else:                                   # sin sonido: en toda la grabación
            res["cams"][lab] = measure(i, lab, float(times[0]), float(times[-1]) - 1.0)
    found = [r[0] for r in res["cams"].values() if r]
    if a is None and found:
        # sin sonido, las que no salieron a la primera se buscan cerca de las que sí
        lo = min(found) - (SYNC_SEARCH[1] - SYNC_SEARCH[0])
        hi = max(found) + (SYNC_SEARCH[1] - SYNC_SEARCH[0])
        for i, lab in enumerate(labels):
            if res["cams"][lab] is None and i < len(series):
                res["cams"][lab] = measure(i, lab, lo, hi)
    # Las que salieron ✓ en directo (dos miradas seguidas, en el mismo sitio del código) y aquí
    # no: se buscan solo donde se las vio, pidiendo algo menos. Caso real (camui.log): ✓ en
    # directo y luego «se parece poco (0,71)» -- en el mosaico decía lista, y se quedó sin
    # ajustar. La hora de la grabación es la del PC menos lo mismo para todas: se saca de las
    # que salieron en las dos.
    live = dict((l, v) for l, v in (live or {}).items() if v is not None and l in res["cams"])
    offs = [res["cams"][l][0] - v for l, v in live.items() if res["cams"][l]]
    if offs:
        off = float(np.median(offs))
        for i, lab in enumerate(labels):
            if res["cams"][lab] is not None or lab not in live or i >= len(series):
                continue
            first = res["info"].get(lab, {}).get("why")
            p = live[lab] + off
            r = measure(i, lab, p - 0.25, p + 0.25, min_rho=0.6, spread_k=2.0)
            if r is not None and abs(r[0] - p) <= 0.12:
                res["cams"][lab] = r
                res["info"][lab]["con_directo"] = True
                log.info("sincronizar: «%s» medida buscándola donde salió ✓ en directo (a %.0f ms "
                         "de lo previsto; antes: %s)", lab, (r[0] - p) * 1000, first)
            else:
                res["info"][lab]["why"] = first or res["info"][lab].get("why")
    log.info("sincronizar: medido en %.1f s", time.time() - t_a)
    return res


SYNC_LIVE_WINDOW_S = 8.0     # en directo se mira lo de los últimos 8 s de cada casilla
SYNC_LIVE_SEEN_S = 2         # ✓ en cuanto una cámara ha visto 2 s seguidos de claqueta
SYNC_LIVE_ALL_DONE_S = 1.5   # todas con ✓: se termina sola al poco


class SyncLive:
    """«Sincronizar», en directo (pack 56): mientras se graba la prueba mira todas las imágenes de
    la vista previa (en el hilo que las lee: ver FFmpegEngine.frame_tap) y, cada segundo (en su
    propio hilo), qué cámaras han visto ya bastante claqueta. Así sale ✓ sobre cada casilla que ya
    está, y se sabe a cuál falta enseñarle el móvil sin repetir; con todas, se termina sola. Es
    solo para eso: la medida buena es la de después, con la grabación entera (analyze_sync)."""

    def __init__(self, labels, tiles, W, pw, ph, across=60):
        sc = pw / float(W)
        self.labels = list(labels)
        self.boxes = []
        for (x, y, w, h) in tiles:
            cell = max(3, int(w * sc) // across)
            x0, y0 = int(x * sc), int(y * sc)
            cw = max(1, min(int(w * sc) // cell, (pw - x0) // cell))
            ch = max(1, min(int(h * sc) // cell, (ph - y0) // cell))
            self.boxes.append((x0, y0, cw, ch, cell))
        self.buf = [deque() for _ in self.boxes]
        self.lock = threading.Lock()
        self.t0 = None                 # hora (del PC) a la que el móvil empezó la claqueta
        self.ok = {}                   # etiqueta -> (hora, segundos vistos, hora de la claqueta)
        self._last = {}                # etiqueta -> hora de la claqueta que vio en la mirada anterior
        self.version = 0               # cambia con cada una que queda lista
        self.frames = 0
        self._stop = threading.Event()
        self._th = None

    def tap(self, arr, ts):
        """Una imagen de la vista previa (RGB) a la hora ts: el brillo de cada cuadradito."""
        g = arr[:, :, 1]                               # el verde: casi el brillo, y sin cuentas
        rows = []
        for (x0, y0, cw, ch, cell) in self.boxes:
            r = g[y0:y0 + ch * cell, x0:x0 + cw * cell].reshape(ch, cell, cw, cell)
            rows.append(r.mean(axis=(1, 3), dtype=np.float32).astype(np.float16))
        with self.lock:
            self.frames += 1
            for i, r in enumerate(rows):
                d = self.buf[i]
                d.append((ts, r))
                while d and ts - d[0][0] > SYNC_LIVE_WINDOW_S:
                    d.popleft()

    def check(self):
        """Mira las que faltan; True si alguna ha quedado lista."""
        if self.t0 is None:
            return False
        new = False
        for i, lab in enumerate(self.labels):
            if lab in self.ok or i >= len(self.buf):
                continue
            with self.lock:
                items = list(self.buf[i])
            if len(items) < 30:
                continue
            times = np.array([t for t, _c in items], dtype=np.float64)
            cells = np.stack([c for _t, c in items])
            if float(np.abs(np.diff(cells[-60:].reshape(min(60, len(cells)), -1).astype(np.float32),
                                    axis=0)).max()) < 30:
                continue                           # nada cambia de golpe: ahí no hay claqueta
            r = sync_video_lag(times, cells, self.t0 - 0.5, self.t0 + 6.0, quick=True)
            prev, self._last[lab] = self._last.get(lab), (r[0] if r is not None else None)
            # lista si la ha visto bastante, y lo mismo que en la mirada anterior (un segundo
            # antes): una casualidad no se repite en el mismo sitio del código
            if r is not None and r[1] >= SYNC_LIVE_SEEN_S and prev is not None and \
                    abs(prev - r[0]) < 0.07:
                with self.lock:
                    self.ok[lab] = (time.time(), r[1], r[0])
                    self.version += 1
                log.info("sincronizar: «%s» lista en directo, %.1f s después de empezar la "
                         "claqueta (%.0f s vistos)", lab, time.time() - self.t0, r[1])
                new = True
        return new

    def missing(self):
        with self.lock:
            return [l for l in self.labels if l not in self.ok]

    def lags(self):
        """{etiqueta: hora (del PC) a la que, en la vista previa, empezaba la claqueta} de las
        listas: lo que van unas respecto a otras ahora mismo (con sus «Retardo ms»)."""
        with self.lock:
            return dict((l, v[2]) for l, v in self.ok.items())

    def start(self):
        def loop():
            while not self._stop.wait(1.0):
                try:
                    self.check()
                except Exception as e:
                    log.error("sincronizar (en directo): %r", e)
        self._th = threading.Thread(target=loop, daemon=True)
        self._th.start()

    def close(self):
        self._stop.set()


def sync_corrections(res, delays, av, xaudio=None):
    """Con lo medido (analyze_sync) y los ajustes con que se midió ({etiqueta: «Retardo ms»},
    «Ajuste A/V ms»): (nuevos retardos, nuevo ajuste A/V, {etiqueta: ms que llegaba tarde}), o
    None si no se vio ninguna. Todas a la vez que la más lenta: el sonido se retrasa lo que
    llega tarde la más lenta y cada cámara lo que le falta para ir con ella. Sin sonido medido,
    solo las cámaras entre sí (el sonido, como estaba con la más lenta). Una cámara que no vio la
    claqueta sigue como estaba respecto al sonido. Al final, todo junto lo menos posible (el
    retardo más pequeño, 0): mismo resultado con menos espera.

    xaudio (pack 61): {nombre de la pista de un móvil: su retardo respecto al sonido principal
    con el que se midió, ms}. Entonces devuelve además, cuarto, {nombre: el nuevo} de las que
    oyeron la claqueta (res["xaudio"]): que suenen a la vez que el vídeo, como el principal."""
    cams = dict((l, r) for l, r in (res.get("cams") or {}).items() if r and l in delays)
    if not cams:
        return None
    a = res["audio"][0] if res.get("audio") else None
    ref = a if a is not None else max(r[0] for r in cams.values())
    late = dict((l, (r[0] - ref) * 1000.0) for l, r in cams.items())
    dA = max(late.values()) if a is not None else 0.0
    new = dict((l, float(d) + (dA - late[l] if l in late else dA)) for l, d in delays.items())
    newA = float(av) + dA
    m = min(new.values())
    lim = SYNC_LIMIT_MS
    new = dict((l, int(round(max(-lim, min(lim, v - m))))) for l, v in new.items())
    newA = int(round(max(-lim, min(lim, newA - m))))
    late = dict((l, int(round(v))) for l, v in late.items())
    if xaudio is None:
        return new, newA, late
    # la claqueta, tras ajustar, se ve en todas a la hora de la más lenta (T, con la cuenta de la
    # prueba); cada pista de móvil, que la oyó en p con «Ajuste A/V + su retardo», se mueve hasta
    # ahí; y como el «Ajuste A/V» se le suma siempre, lo suyo es lo que queda
    T = max(r[0] for r in cams.values())
    xnew = {}
    for nm, rel in xaudio.items():
        r = (res.get("xaudio") or {}).get(nm)
        if r:
            v = float(av) + float(rel) + (T - r[0]) * 1000.0 - m - newA
            xnew[nm] = int(round(max(-lim, min(lim, v))))
    return new, newA, late, xnew


def _yuv_fit(data, sw, sh, dw, dh):
    """Encaja un fotograma yuv420p de sw×sh en dw×dh SIN deformarlo: a su forma, centrado y con
    bandas negras (vecino más próximo). Para una cámara que llega con otra forma de la prevista
    -- p. ej. otro cam-ui cuyo móvil se acaba de girar --: hasta que el mosaico se recoloca, o
    mientras se graba (entonces el mosaico no cambia hasta parar), se ve entera y sin estirar.
    Antes se estiraba a la casilla (_yuv_resize): «un vídeo muy alargado»."""
    k = min(dw / float(sw), dh / float(sh))
    nw = max(2, min(dw - dw % 2, int(round(sw * k / 2.0)) * 2))
    nh = max(2, min(dh - dh % 2, int(round(sh * k / 2.0)) * 2))
    ox, oy = ((dw - nw) // 4) * 2, ((dh - nh) // 4) * 2
    y, u, v = _yuv_planes(data, sw, sh)
    cw, ch = (dw + 1) // 2, (dh + 1) // 2
    Y = np.full((dh, dw), 16, np.uint8)
    U = np.full((ch, cw), 128, np.uint8)
    V = np.full((ch, cw), 128, np.uint8)
    Y[oy:oy + nh, ox:ox + nw] = y[np.arange(nh) * sh // nh][:, np.arange(nw) * sw // nw]
    scw, sch = (sw + 1) // 2, (sh + 1) // 2
    ncw, nch = nw // 2, nh // 2
    rcy, rcx = np.arange(nch) * sch // nch, np.arange(ncw) * scw // ncw
    U[oy // 2:oy // 2 + nch, ox // 2:ox // 2 + ncw] = u[rcy][:, rcx]
    V[oy // 2:oy // 2 + nch, ox // 2:ox // 2 + ncw] = v[rcy][:, rcx]
    return b"".join((Y.tobytes(), U.tobytes(), V.tobytes()))


def _jpeg_to_yuv(data, max_side=None):
    """JPEG -> (ancho, alto, yuv420p en rango de vídeo). Se decodifica directamente a YCbCr
    (sin pasar por RGB) y, si es enorme, ya reducido por el propio decodificador (draft)."""
    im = Image.open(io.BytesIO(data))
    w, h = im.size
    req = (w, h)
    if max_side and max(w, h) > max_side:
        k = max_side / float(max(w, h))
        req = (max(2, int(w * k)), max(2, int(h * k)))
    try:
        im.draft("YCbCr", req)
    except Exception:
        pass
    if im.mode != "YCbCr":
        im = im.convert("YCbCr")
    a = np.asarray(im)
    h, w = a.shape[0], a.shape[1]
    return w, h, b"".join((_HUB_LUT_Y[a[:, :, 0]].tobytes(),
                           _HUB_LUT_C[a[::2, ::2, 1]].tobytes(),
                           _HUB_LUT_C[a[::2, ::2, 2]].tobytes()))


def _read_exact(f, mv):
    pos, n = 0, len(mv)
    while pos < n:
        k = f.readinto(mv[pos:])
        if not k:
            return False
        pos += k
    return True


def _read_line(f, limit):
    out = bytearray()
    while len(out) < limit:
        b = f.read(1)
        if not b:
            break
        out += b
        if b == b"\n":
            break
    return bytes(out)


class _HubSource:
    """Una cámara del concentrador: se lee SIEMPRE, en su propio hilo (y proceso de ffmpeg si lo
    necesita), sin esperar a nadie; guarda sus últimos fotogramas con su hora de captura (reloj de
    este PC). Se reconecta sola si se corta. Ver el comentario de HUB_PIX."""

    reader = ""

    def __init__(self, hub, key, spec, label):
        self.hub, self.key, self.spec, self.label = hub, key, spec, label
        self._lk = threading.Lock()
        self._q = deque()
        self.keep = 1.0
        self.size = None              # (ancho, alto) de verdad, en cuanto llega el primero
        self.state = "starting"       # starting | live | down
        self.err = ""
        self.frames = 0
        self.t_first = None
        self.t_open = time.time()
        self._arr = deque(maxlen=90)
        self.transit = deque(maxlen=150)   # llegada - captura (s), solo si hay hora de captura
        self.closed = threading.Event()
        self.done = threading.Event()
        self.after = None             # otra fuente del mismo dispositivo que aún se está cerrando
        self.proc = None
        self._down_told = False
        self._dj = []                      # (nº de fotograma, llegada) de su racha regular: dejitter
        self.th = threading.Thread(target=self._main, daemon=True)

    def start(self):
        self.th.start()

    def _main(self):
        try:
            if self.after is not None:     # el driver tiene que soltar la cámara antes
                t_end = time.time() + 8.0
                while not self.after.done.wait(0.2) and time.time() < t_end:
                    if self.closed.is_set():
                        return
            if self.reader == "dshow":     # las USB tardan en soltarse (ver RELEASE_GAP)
                gap = RELEASE_GAP - (time.time() - max(self.hub.released_at,
                                                       self.hub._freed.get(self.spec, 0.0)))
                if gap > 0 and self.closed.wait(gap):
                    return
            self.t_open = time.time()
            self._run()
        except Exception:
            log.error("concentrador «%s»:\n%s", self.label, traceback.format_exc())
        finally:
            self._stop_proc()
            self.hub._freed[self.spec] = time.time()
            self.done.set()

    def _run(self):
        raise NotImplementedError

    # -- fotogramas --
    def dejitter(self, t):
        """Hora de llegada sin el temblor de unos ms (hilos, tuberías): una cámara de 30 fps leída
        por un reloj de 30 fps, si su fase cae cerca del límite entre dos tics, saltaría o
        repetiría fotogramas al azar. Se ajusta una recta a sus últimas llegadas (nº de fotograma
        -> hora) y se da la hora de la recta: simulado con ±4 ms de temblor en la peor fase, de 72
        repeticiones en 30 s a 0-1. Un fotograma perdido cuenta como dos pasos; un hueco o un
        adelanto que no encaja (corte, cambio de ritmo) empieza una racha nueva con la llegada tal
        cual."""
        pts = self._dj
        if not pts:
            pts.append((0, t))
            return t
        k_last, t_last = pts[-1]
        fit = self._dj_fit() if len(pts) >= 5 else None
        if fit is None:
            pts.append((k_last + 1, t))
            del pts[:-HUB_DEJITTER_N]
            return t
        a, b = fit
        steps = int(round((t - t_last) / b))
        pred = a + b * (k_last + max(1, steps))
        if steps < 1 or abs(t - pred) > 0.5 * b:
            self._dj = [(0, t)]
            return t
        pts.append((k_last + steps, t))
        del pts[:-HUB_DEJITTER_N]
        fit = self._dj_fit()
        return t if fit is None else fit[0] + fit[1] * (k_last + steps)

    def _dj_fit(self):
        pts = self._dj
        t0 = pts[0][1]
        ks = np.array([p[0] for p in pts], float)
        ts = np.array([p[1] - t0 for p in pts])
        b, a = np.polyfit(ks, ts, 1)
        return (a + t0, b) if 0.004 <= b <= 1.0 else None

    def put(self, t, w, h, data):
        now = time.time()
        with self._lk:
            q = self._q
            q.append((t, w, h, data))
            cut = now - self.keep
            while len(q) > 1 and q[1][0] <= cut:    # siempre queda el último anterior al corte
                q.popleft()
            while len(q) > 600:
                q.popleft()
        self.size = (w, h)
        self.frames += 1
        self._arr.append(now)
        if self.state != "live":
            if self.t_first is None:
                self.t_first = now
                log.info("concentrador «%s»: primer fotograma %dx%d a los %.2f s (%s)",
                         self.label, w, h, now - self.t_open, self.reader)
            elif self._down_told:
                log.info("concentrador «%s»: vuelve la señal", self.label)
            self._down_told = False
            self.state = "live"

    def pick(self, target):
        """El fotograma captado más cerca de «target» (t, ancho, alto, datos) entre los que ya
        han llegado -- el último anterior o, si está más cerca, el siguiente --, o None si aún no
        hay ninguno anterior. El más cercano, no el último anterior: así lo que se ve en el tic
        no va de media medio fotograma por detrás del sonido."""
        with self._lk:
            nxt = None
            for it in reversed(self._q):
                if it[0] <= target:
                    if nxt is not None and nxt[0] - target < target - it[0]:
                        return nxt
                    return it
                nxt = it
        return None

    def fps(self):
        now = time.time()
        a = [t for t in list(self._arr) if t >= now - 2.5]
        if len(a) < 4 or a[-1] - a[0] < 0.5:
            return None
        return (len(a) - 1) / (a[-1] - a[0])

    def need(self):
        """Lo que tarda (s) un fotograma desde que se captó hasta que está aquí listo -- solo se
        sabe de otro cam-ui (lleva su hora); el resto se marca al llegar: 0."""
        return 0.0

    def went_down(self, err):
        self.err = err or ""
        self.state = "down"
        if not self._down_told:
            self._down_told = True
            log.warning("concentrador «%s»: sin señal (se reintenta sola):\n%s", self.label,
                        (err or "")[-400:])
            self.hub._event("down", self, err)

    # -- proceso de ffmpeg (cámaras DirectShow y de red que no son otro cam-ui) --
    def _run_ffmpeg_once(self, in_args, retry=0, audio=False):
        """Un ffmpeg que solo lee esta cámara y la pasa tal cual (yuv420p, a su tamaño real) por su
        salida estándar en formato y4m. (True si llegó a dar algún fotograma, últimos errores).
        audio (pack 63, solo cámaras de red): además, su sonido -- por la MISMA conexión (una
        cámara que solo admite un cliente no lo cortaría; una emisión recibida solo llega una
        vez) -- a un socket de aquí, y de ahí a self.afeed (AudioFeed: su propia pista)."""
        als, aout = None, []
        if audio:
            als = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            als.bind(("127.0.0.1", 0))
            als.listen(1)
            als.settimeout(0.5)
            aout = ["-map", "0:a:0", "-vn", "-ac", "2", "-ar", str(PHONE_AUDIO_RATE),
                    "-flush_packets", "1", "-f", "s16le",
                    "tcp://127.0.0.1:{0}".format(als.getsockname()[1])]
        cmd = ([self.hub.ffmpeg(), "-hide_banner", "-nostats", "-loglevel", "info"] + list(in_args) +
               ["-map", "0:v:0", "-an", "-sn", "-fps_mode", "passthrough", "-pix_fmt", HUB_PIX,
                "-f", "yuv4mpegpipe", "pipe:1"] + aout)
        (log.debug if retry else log.info)("concentrador «%s»: %s", self.label,
                                           subprocess.list2cmdline(cmd))
        errs = deque(maxlen=40)
        try:
            p = _popen_big(cmd)
        except Exception as e:
            return False, "No se pudo lanzar ffmpeg: {0}".format(e)
        self.proc = p
        if self.closed.is_set():
            self._stop_proc()

        def drain():
            try:
                for raw in iter(p.stderr.readline, b""):
                    s = raw.decode("utf-8", "ignore").rstrip()
                    if s:
                        errs.append(s)
                        self._ffmpeg_said(s, audio)
            except Exception:
                pass
        te = threading.Thread(target=drain, daemon=True)
        te.start()
        if als is not None:
            threading.Thread(target=self._audio_in, args=(als, p), daemon=True).start()
        got = False
        try:
            hdr = _read_line(p.stdout, 512)
            m = re.search(rb" W(\d+) H(\d+)", hdr)
            if hdr.startswith(b"YUV4MPEG2") and m:
                w, h = int(m.group(1)), int(m.group(2))
                n = _yuv_len(w, h)
                while not self.closed.is_set():
                    line = _read_line(p.stdout, 256)
                    if not line.startswith(b"FRAME"):
                        break
                    buf = bytearray(n)
                    if not _read_exact(p.stdout, memoryview(buf)):
                        break
                    self.put(self.dejitter(time.time()), w, h, buf)
                    got = True
        except Exception:
            errs.append(traceback.format_exc().strip().splitlines()[-1])
        finally:
            self._stop_proc()
            te.join(1.0)
        return got, "\n".join(errs)

    def _ffmpeg_said(self, line, audio):
        """(cada línea que dice el ffmpeg de esta cámara) Para las de red, ver _NetSource."""

    def _audio_in(self, als, p):
        """El sonido que saca el ffmpeg de esta cámara (s16le estéreo a PHONE_AUDIO_RATE), a
        self.afeed, puesto en la hora de este PC por cuándo llega (AudioFeed)."""
        conn = None
        try:
            while conn is None and p.poll() is None and not self.closed.is_set():
                try:
                    conn, _a = als.accept()
                except socket.timeout:
                    continue
            if conn is None:
                return
            conn.settimeout(1.0)
            f = getattr(self, "afeed", None) or AudioFeed()
            self.afeed = f
            blk = PHONE_AUDIO_RATE // 50 * 4          # 20 ms, estéreo, 16 bits
            frame, buf, told = 0, b"", False
            while not self.closed.is_set():
                try:
                    b = conn.recv(blk - len(buf))
                except socket.timeout:
                    if p.poll() is not None:
                        break
                    continue
                if not b:
                    break
                buf += b
                if len(buf) < blk:
                    continue
                if not told:
                    told = True
                    log.info("concentrador «%s»: llega también su sonido", self.label)
                f.push(buf, PHONE_AUDIO_RATE, frame, time.time(), ch=2)
                frame += blk // 4
                buf = b""
        except OSError:
            pass
        finally:
            for x in (conn, als):
                if x is not None:
                    try:
                        x.close()
                    except OSError:
                        pass

    def _stop_proc(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            if p.poll() is None and p.stdin:
                p.stdin.write(b"q")
                p.stdin.flush()
        except Exception:
            pass
        try:
            # ya nadie lee su salida: si se quedara escribiendo en la tubería llena, no llegaría a
            # ver la «q» (medido: 2 s esperando hasta matarlo); así termina al momento
            p.stdout.close()
        except Exception:
            pass
        try:
            p.wait(timeout=2.0)
        except Exception:
            try:
                p.kill()
                p.wait(timeout=2.0)
            except Exception:
                pass
        FFmpegEngine._close(p)

    def close(self):
        self.closed.set()
        p = self.proc
        if p is not None:
            try:
                if p.poll() is None and p.stdin:
                    p.stdin.write(b"q")
                    p.stdin.flush()
            except Exception:
                pass

    def _retry_wait(self, n):
        return self.closed.wait(HUB_RETRY_WAITS[min(n, len(HUB_RETRY_WAITS) - 1)])


class _DshowSource(_HubSource):
    reader = "dshow"

    def __init__(self, hub, key, spec, label, mode):
        _HubSource.__init__(self, hub, key, spec, label)
        self.mode = mode or ""

    def _run(self):
        n = 0
        while not self.closed.is_set():
            got, err = self._run_ffmpeg_once(self.hub.input_fn("video", self.spec, self.mode or None), n)
            if self.closed.is_set():
                return
            if got:
                n = 0
            if self.mode and not got and is_mode_error(err):
                log.warning("concentrador «%s» rechaza el modo %s: modo de fábrica", self.label, self.mode)
                self.hub._event("badmode", self, self.mode)
                self.mode = ""
                continue
            if not got and _is_screen_spec(self.spec) and ddagrab_failed(err):
                continue                        # (pack 66) otra vez ya, con gdigrab
            self.went_down(err)
            if self._retry_wait(n):
                return
            n += 1


class _Dechunk:
    """El cuerpo de una respuesta HTTP/1.1 «Transfer-Encoding: chunked» leído como si no lo
    fuera (readline/read), para el lector de MJPEG de _NetSource, que lee del socket a pelo. Sin
    esto, los trozos de cada fotograma llevaban metidas en medio las líneas con el tamaño de cada
    trozo y no salía ningún JPEG legible (ScreenStream, la pantalla de Android, manda así)."""

    def __init__(self, fp):
        self.fp, self.buf, self.left, self.eof = fp, bytearray(), 0, False

    def _fill(self):
        if self.eof:
            return False
        if self.left == 0:
            line = self.fp.readline(1024)
            try:
                n = int(line.split(b";")[0].strip(), 16)
            except ValueError:
                n = 0
            if n <= 0:
                self.eof = True
                return False
            self.left = n
        data = self.fp.read(min(self.left, 1 << 16))
        if not data:
            self.eof = True
            return False
        self.left -= len(data)
        if self.left == 0:
            self.fp.read(2)                 # el \r\n que cierra el trozo
        self.buf += data
        return True

    def readline(self, limit=-1):
        while True:
            i = self.buf.find(b"\n")
            if i >= 0 and (limit < 0 or i < limit):
                n = i + 1
                break
            if limit >= 0 and len(self.buf) >= limit:
                n = limit
                break
            if not self._fill():
                n = len(self.buf)
                break
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def read(self, n):
        while len(self.buf) < n and self._fill():
            pass
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


class _NetSource(_HubSource):
    """Cámara de red. Si es otro cam-ui (contesta a CHAIN_CLOCK_PATH), se lee su MJPEG aquí mismo
    con la hora de captura de cada fotograma (X-Camui-T menos X-Camui-Lag, pasada al reloj de este
    PC con la diferencia de relojes medida): así cae a la vez que las cámaras de aquí. Cualquier
    otra (un móvil con IP Webcam, rtsp…) va por su propio ffmpeg, con la hora de llegada."""

    reader = "red"

    def __init__(self, hub, key, spec, label):
        _HubSource.__init__(self, hub, key, spec, label)
        self.offset = None            # su reloj - el de aquí (s)
        self._offs = deque(maxlen=20)
        self.decided = threading.Event()
        self.reader = ""
        self._conn = None
        self._mjpeg_no = False        # ya se vio que no es MJPEG por HTTP: directamente ffmpeg
        self.afeed = None             # su sonido (pack 61), si es otro cam-ui y manda
        self._aproc = None
        self._aconn = None
        self._path = None             # (pack 63) dónde está de verdad su MJPEG, si se adivinó
        self._guessed = False
        self.has_audio = False        # (pack 63) ffmpeg dijo que trae sonido
        self.no_audio = False         # ... o que no (pidiéndolo)
        self._for_audio = False       # se paró para volver a abrirla con su sonido

    def close(self):
        _HubSource.close(self)
        for c in (self._conn, self._aconn):
            if c is not None and c.sock is not None:
                try:
                    c.sock.shutdown(socket.SHUT_RDWR)     # que no se quede esperando al siguiente
                except OSError:
                    pass
        self._kill_aproc()

    def _kill_aproc(self):
        p, self._aproc = self._aproc, None
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass

    def _audio_loop(self, alive):
        """(pack 61) El sonido de ese otro cam-ui (su «/audio.mp3»: lo de sus entradas de «Audio»),
        para grabarlo en su propia pista. Se decodifica con un ffmpeg aparte y cada trozo se pone en
        la hora de este PC (AudioFeed, como el micro de un móvil). Si no manda nada (no tiene
        micro), se vuelve a mirar de vez en cuando."""
        while alive.is_set() and not self.closed.is_set():
            got = False
            if getattr(self.hub, "net_audio", False):
                try:
                    got = self._audio_once(alive)
                except Exception as e:
                    log.info("concentrador «%s»: su sonido: %r", self.label, e)
                finally:
                    self._kill_aproc()
            if self.closed.wait(2.0 if got else 5.0):
                return

    def _audio_once(self, alive):
        u = urllib.parse.urlsplit(self.spec.strip())
        c = self._aconn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=5)
        got = False
        try:
            c.request("GET", "/audio.mp3", headers={"User-Agent": "cam-ui"})
            r = c.getresponse()
            if r.status != 200:
                return False
            cmd = [self.hub.ffmpeg(), "-hide_banner", "-loglevel", "error", "-fflags", "nobuffer",
                   "-probesize", "8192", "-analyzeduration", "0", "-f", "mp3", "-i", "pipe:0",
                   "-f", "s16le", "-ac", "2", "-ar", str(PHONE_AUDIO_RATE), "-flush_packets", "1",
                   "pipe:1"]
            p = self._aproc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                               stderr=subprocess.DEVNULL, bufsize=0,
                                               creationflags=CREATE_NO_WINDOW)

            def pump():
                try:
                    while alive.is_set() and not self.closed.is_set():
                        b = r.read1(4096) if hasattr(r, "read1") else r.read(1024)
                        if not b:
                            break
                        p.stdin.write(b)
                except Exception:
                    pass
                finally:
                    try:
                        p.stdin.close()
                    except Exception:
                        pass
            threading.Thread(target=pump, daemon=True).start()
            f = self.afeed if self.afeed is not None else AudioFeed()
            self.afeed = f
            frame, blk = 0, PHONE_AUDIO_RATE // 50 * 4          # 20 ms, estéreo, 16 bits
            buf = b""
            while alive.is_set() and not self.closed.is_set():
                b = p.stdout.read(blk - len(buf))
                if not b:
                    break
                buf += b
                if len(buf) < blk:
                    continue
                if not got:
                    got = True
                    log.info("concentrador «%s»: llega también su sonido", self.label)
                f.push(buf, PHONE_AUDIO_RATE, frame, time.time(), ch=2)
                frame += len(buf) // 4
                buf = b""
            return got
        finally:
            self._aconn = None
            try:
                c.close()
            except Exception:
                pass

    def need(self):
        if self.reader != "camui":
            return 0.0 if self.reader else (HUB_CHAIN_DELAY_DEFAULT if chain_clock_url(self.spec) else 0.0)
        tr = sorted(self.transit)
        if len(tr) < 20:
            return HUB_CHAIN_DELAY_DEFAULT
        return tr[int(0.95 * (len(tr) - 1))] + HUB_CHAIN_MARGIN

    def _run(self):
        n = 0
        while not self.closed.is_set():
            r = chain_probe_clock(self.spec, 1.0) if chain_clock_url(self.spec) else None
            if r is not None:
                self.reader = "camui"
                self._offs.append((r[1], r[0]))
                self.offset = min(self._offs)[1]
                self.decided.set()
                got, err = self._run_camui()
            elif not self._mjpeg_no and self.hub.input_fn is _dshow_input and \
                    self.spec.strip().lower().startswith(("http://", "https://")):
                self.reader = "mjpeg"
                self.decided.set()
                got, err, other = self._run_mjpeg()
                if other and not self.closed.is_set():   # no era MJPEG (o no sé leerlo): ffmpeg
                    log.info("concentrador «%s»: no es MJPEG por HTTP (%s): lo lee ffmpeg",
                             self.label, err)
                    self._mjpeg_no = True
                    continue
            else:
                self.reader = "ffmpeg"
                self.decided.set()
                # (pack 63) con su sonido, si lo tiene (se ve al abrirla; una emisión recibida,
                # de primeras sí: Larix Screencaster lo manda) y hace falta (ver CamHub.net_audio)
                want = bool(getattr(self.hub, "net_audio", False)) and not self.no_audio and \
                    (self.has_audio or _is_listen_spec(self.spec))
                self._for_audio = False
                got, err = self._run_ffmpeg_once(self.hub.input_fn("video", self.spec, None), n,
                                                 audio=want)
                if self._for_audio and not self.closed.is_set():
                    continue                      # tiene sonido: otra vez, ya con él
                if want and self.no_audio and not self.closed.is_set():
                    log.info("concentrador «%s»: no trae sonido; solo la imagen", self.label)
                    continue
            if self.closed.is_set():
                return
            if got:
                n = 0
            self.went_down(err)
            if _is_listen_spec(self.spec):
                # una emisión recibida: a esperar la siguiente enseguida (el emisor reintenta
                # solo; mientras no se escucha, se le rechazaría)
                if self.closed.wait(0.3):
                    return
                continue
            if self._retry_wait(n):
                return
            n += 1

    def _run_mjpeg(self):
        """Cámara de red MJPEG por HTTP que no es cam-ui (IP Webcam, ESP32-CAM, la mayoría de
        cámaras IP): se lee aquí mismo, sin ffmpeg, y así se sabe el tamaño de CADA fotograma.
        Con ffmpeg, si la cámara cambiaba de resolución o de forma a mitad (girar el móvil, otra
        resolución en su app), seguía saliendo al tamaño del principio, deformada, y el mosaico
        no se recolocaba nunca (el y4m no puede cambiar de tamaño; ffmpeg reescala sin avisar).
        Devuelve (llegó algún fotograma, error, mejor con ffmpeg): lo último si la respuesta no
        es un multipart de JPEG, pide otra autenticación, o no sale ningún JPEG legible."""
        u = urllib.parse.urlsplit(self.spec.strip())
        path = self._path or ((u.path or "/") + ("?" + u.query if u.query else ""))
        hdrs = {"User-Agent": "cam-ui", "Accept": "*/*"}
        if u.username is not None:
            cred = "{0}:{1}".format(urllib.parse.unquote(u.username),
                                    urllib.parse.unquote(u.password or ""))
            hdrs["Authorization"] = "Basic " + base64.b64encode(cred.encode("utf-8")).decode("ascii")
        c, got, bad = None, False, 0
        try:
            tmo = NET_IO_TIMEOUT_US / 1e6
            if u.scheme.lower() == "https":
                c = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=tmo,
                                                context=ssl._create_unverified_context())
            else:
                c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=tmo)
            self._conn = c
            c.request("GET", path, headers=hdrs)
            resp = c.getresponse()
            ctype = resp.getheader("Content-Type") or ""
            if resp.status != 200:
                return False, "HTTP {0}".format(resp.status), resp.status in (401, 403)
            m = re.search(r'boundary="?([^";,\s]+)"?', ctype, re.I)
            if "multipart" not in ctype.lower() or not m:
                # (pack 63) solo la dirección de la página de la app (http://IP:8080): se busca
                # dónde está la imagen (ScreenStream, IP Webcam, mjpg-streamer...)
                if "html" in ctype.lower() and not self._guessed and (u.path or "/") == "/" and \
                        not u.query:
                    self._guessed = True
                    alt = self._guess_mjpeg_path(u, hdrs)
                    if alt:
                        self._path = alt
                        log.info("concentrador «%s»: su imagen está en %s", self.label, alt)
                        return False, "probando {0}".format(alt), False
                return False, "Content-Type: {0}".format(ctype[:60] or "-"), True
            bnd = m.group(1).encode("latin-1")
            if bnd.startswith(b"--"):
                bnd = bnd[2:]
            fp = resp.fp
            if getattr(resp, "chunked", False):
                fp = _Dechunk(fp)
            at_part = False                 # ya se leyó la línea del separador de esta parte
            while not self.closed.is_set():
                if not at_part:
                    line = fp.readline(4096)
                    if not line:
                        return got, "la cámara cerró la conexión", False
                    if bnd not in line:
                        continue
                at_part = False
                hdr = {}
                while True:
                    hl = fp.readline(4096)
                    if not hl:
                        return got, "la cámara cerró la conexión", False
                    hl = hl.strip()
                    if not hl:
                        break
                    k, _sep, v = hl.partition(b":")
                    hdr[k.strip().lower()] = v.strip()
                try:
                    ln = int(hdr.get(b"content-length", b"0") or 0)
                except ValueError:
                    ln = 0
                if 0 < ln <= 64 * 1024 * 1024:
                    data = fp.read(ln)
                    if len(data) < ln:
                        return got, "fotograma cortado", False
                else:                       # sin Content-Length: hasta el siguiente separador
                    buf = bytearray()
                    while True:
                        line = fp.readline(1 << 16)
                        if not line:
                            return got, "la cámara cerró la conexión", False
                        if line.startswith(b"--" + bnd) or line.strip() == bnd:
                            at_part = True
                            break
                        buf += line
                        if len(buf) > 64 * 1024 * 1024:
                            return got, "fotograma sin final", True
                    data = bytes(buf).rstrip(b"\r\n")
                arrival = time.time()
                try:
                    w, h, yuv = _jpeg_to_yuv(data, HUB_JPEG_MAX_SIDE)
                except Exception:
                    bad += 1
                    if not got and bad >= 5:
                        return False, "no llegan JPEG legibles", True
                    continue
                self.put(self.dejitter(arrival), w, h, yuv)
                got = True
            return got, "", False
        except Exception as e:
            return got, "{0}: {1}".format(type(e).__name__, e), False
        finally:
            self._conn = None
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass

    def _ffmpeg_said(self, line, audio):
        if re.search(r"Stream #0:\d+.*: Audio:", line):
            if not self.has_audio:
                self.has_audio = True
                if not audio and getattr(self.hub, "net_audio", False) and not self.no_audio:
                    # se abrió sin pedir su sonido: se vuelve a abrir, ya con él (una sola vez)
                    self._for_audio = True
                    threading.Thread(target=self._stop_proc, daemon=True).start()
        elif audio and ("matches no streams" in line or "does not contain any stream" in line):
            self.no_audio = True

    def _guess_mjpeg_path(self, u, hdrs):
        """La primera de MJPEG_GUESS_PATHS que contesta con un multipart (o None)."""
        for path in MJPEG_GUESS_PATHS:
            if self.closed.is_set():
                return None
            c = None
            try:
                if u.scheme.lower() == "https":
                    c = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=2.0,
                                                    context=ssl._create_unverified_context())
                else:
                    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=2.0)
                c.request("GET", path, headers=hdrs)
                r = c.getresponse()
                if r.status == 200 and "multipart" in (r.getheader("Content-Type") or "").lower():
                    return path
            except Exception:
                pass
            finally:
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        pass
        return None

    def _clock_loop(self, alive):
        while alive.is_set() and not self.closed.is_set():
            r = chain_probe_clock(self.spec, 1.0)
            if r is not None:
                self._offs.append((r[1], r[0]))
                self.offset = min(self._offs)[1]     # la de menos ida y vuelta: la más fiable
            if self.closed.wait(0.1 if len(self._offs) < 8 else 2.0):
                return

    def _run_camui(self):
        u = urllib.parse.urlsplit(self.spec.strip())
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        alive = threading.Event()
        alive.set()
        threading.Thread(target=self._clock_loop, args=(alive,), daemon=True).start()
        threading.Thread(target=self._audio_loop, args=(alive,), daemon=True).start()
        c = None
        got = False
        gaps, last_ts = deque(maxlen=60), None
        try:
            c = self._conn = http.client.HTTPConnection(u.hostname, u.port or 80,
                                                        timeout=NET_IO_TIMEOUT_US / 1e6)
            c.request("GET", path)
            resp = c.getresponse()                  # que no se cierre mientras se lee
            if resp.status != 200:
                return False, "HTTP {0}".format(resp.status)
            fp = resp.fp
            while not self.closed.is_set():
                line = fp.readline(512)
                if not line:
                    return got, "el otro cam-ui cerró la conexión"
                if not line.startswith(b"--"):
                    continue
                hdr = {}
                while True:
                    hl = fp.readline(2048).strip()
                    if not hl:
                        break
                    k, _sep, v = hl.partition(b":")
                    hdr[k.strip().lower()] = v.strip()
                ln = int(hdr.get(b"content-length", b"0") or 0)
                if ln <= 0 or ln > 64 * 1024 * 1024:
                    return got, "fotograma sin tamaño"
                data = fp.read(ln)
                if len(data) < ln:
                    return got, "fotograma cortado"
                arrival = time.time()
                try:
                    w, h, yuv = _jpeg_to_yuv(data, HUB_JPEG_MAX_SIDE)
                except Exception:
                    continue
                t_cap = self.dejitter(arrival)          # sin hora de captura: la de llegada
                ts, off = hdr.get(b"x-camui-t"), self.offset
                if ts is not None and off is not None:
                    t_send = float(ts)
                    if last_ts is not None and 0 < t_send - last_ts < 1.0:
                        gaps.append(t_send - last_ts)
                    last_ts = t_send
                    if b"x-camui-lag" in hdr:
                        lag = float(hdr[b"x-camui-lag"])
                    else:                           # cam-ui con el motor de siempre (pack 32-33)
                        g = sorted(gaps)
                        lag = CHAIN_PIPE_FRAMES * (g[len(g) // 2] if len(g) >= 10 else 1.0 / 30)
                    t_cap = min(arrival, t_send - lag - off)
                self.put(t_cap, w, h, yuv)
                if ts is not None and off is not None:
                    self.transit.append(time.time() - t_cap)
                got = True
            return got, ""
        except Exception as e:
            return got, "{0}: {1}".format(type(e).__name__, e)
        finally:
            alive.clear()
            self._conn = None
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass


class _PhoneSource(_HubSource):
    """«Cámara del móvil» directa: los JPEG que manda el navegador del móvil se toman de
    PhoneCamHub en el mismo programa (sin pasar por HTTP local ni por otro ffmpeg)."""

    reader = "móvil"

    def __init__(self, hub, key, spec, label, sid):
        _HubSource.__init__(self, hub, key, spec, label)
        self.sid = sid

    def _run(self):
        pc = self.hub.phonecam
        gen = 0
        t_st, n_st, dec = time.time(), 0, 0.0
        while not self.closed.is_set():
            r = pc.wait_frame(self.sid, gen, 0.5) if pc is not None else None
            if r is None:
                self.went_down("el móvil no está conectado")
                if self.closed.wait(1.0):
                    return
                continue
            jpeg, g, ts = r
            if g == gen or jpeg is None:
                continue
            gen = g
            td = time.time()
            try:
                w, h, yuv = _jpeg_to_yuv(jpeg, HUB_JPEG_MAX_SIDE)
            except Exception:
                continue
            dec += time.time() - td
            n_st += 1
            self.put(self.dejitter(ts), w, h, yuv)
            if time.time() - t_st >= PHONECAM_STATS_SECONDS:
                log.info("concentrador «%s»: %.1f fps del móvil, %dx%d, decodificar %.0f ms",
                         self.label, n_st / (time.time() - t_st), w, h, dec / n_st * 1000)
                t_st, n_st, dec = time.time(), 0, 0.0


class _HubSession:
    """Un arranque del ffmpeg del mosaico: un socket local por cámara (ffmpeg se conecta como
    cliente) y el reloj que, en cada tic, le da a cada una su fotograma. El tic j corresponde al
    instante t_start + j/fps y muestra lo captado hasta t_start + j/fps - D - el «Retardo ms» de
    esa cámara: ffmpeg recibe todas al mismo ritmo, numeradas por orden, y no espera a ninguna.

    audio (pack 61): las pistas de sonido aparte de la grabación (el micro de cada móvil), cada
    una por su socket: la muestra n es lo que se oyó en t_start - D + n/PHONE_AUDIO_RATE -- la
    misma cuenta que el vídeo (el fotograma j es t_start - D + j/fps) --, así que van a la par."""

    def __init__(self, slots, fps, delay, t_start, audio=None):
        self.fps, self.delay, self.t_start = max(1, int(fps)), float(delay), float(t_start)
        self._stop = threading.Event()
        self.ticks = self.late = self.dropped = 0
        self.slots = []
        maxq = int(HUB_QUEUE_SECONDS * self.fps)
        for sl in slots:
            d = dict(sl)
            ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            ls.bind(("127.0.0.1", 0))
            ls.listen(1)
            ls.settimeout(0.5)
            d.update(ls=ls, port=ls.getsockname()[1], q=deque(), cv=threading.Condition(),
                     conn=None, rs=(None, None), maxq=maxq,
                     ph_start=_hub_placeholder(d["w"], d["h"], "Iniciando {0}…".format(d["label"])),
                     ph_off=_hub_placeholder(d["w"], d["h"], "Sin señal: {0}".format(d["label"])))
            src = d["src"]
            src.keep = max(0.2, self.delay + max(0.0, d["delay"]) + HUB_KEEP_EXTRA)
            self.slots.append(d)
        self.ports = [d["port"] for d in self.slots]
        self.atracks = []
        for a in audio or ():
            ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            ls.bind(("127.0.0.1", 0))
            ls.listen(1)
            ls.settimeout(0.5)
            self.atracks.append(dict(a, ls=ls, port=ls.getsockname()[1], conn=None, sent=0))
        self.aports = [a["port"] for a in self.atracks]

    def start(self):
        for d in self.slots:
            threading.Thread(target=self._writer, args=(d,), daemon=True).start()
        for a in self.atracks:
            threading.Thread(target=self._audio_writer, args=(a,), daemon=True).start()
        threading.Thread(target=self._clock, daemon=True).start()

    def _frame(self, d, target):
        src = d["src"]
        it = src.pick(target)
        if it is None:
            return d["ph_off"] if src.state == "down" else d["ph_start"]
        t, w, h, data = it
        if target - t > HUB_HOLD_SECONDS:
            return d["ph_off"]
        if w != d["w"] or h != d["h"]:
            c = d["rs"]
            if c[0] is data:
                return c[1]
            try:
                # con la misma forma (otra resolución), a toda la casilla; con otra forma,
                # entera y con bandas negras -- nunca estirada
                if _same_shape((w, h), (d["w"], d["h"])):
                    out = _yuv_resize(data, w, h, d["w"], d["h"])
                else:
                    out = _yuv_fit(data, w, h, d["w"], d["h"])
            except Exception:
                return d["ph_off"]
            d["rs"] = (data, out)
            return out
        return data

    def _clock(self):
        per = 1.0 / self.fps
        j = 0
        while not self._stop.is_set():
            tj = self.t_start + j * per
            wait = tj - time.time()
            if wait > 0:
                if self._stop.wait(wait):
                    return
            elif wait < -HUB_QUEUE_SECONDS:
                # el PC se quedó parado (suspensión, un atasco enorme): no se mandan segundos y
                # segundos de golpe; se sigue desde ahora (desfasa el audio lo que duró el parón)
                log.warning("concentrador: el reloj iba %.1f s tarde; se salta al presente", -wait)
                j = int((time.time() - self.t_start) * self.fps)
                continue
            elif wait < -per:
                self.late += 1
            for d in self.slots:
                fr = self._frame(d, tj - self.delay - d["delay"])
                with d["cv"]:
                    q = d["q"]
                    q.append(fr)
                    if len(q) > d["maxq"]:
                        q.popleft()
                        self.dropped += 1
                        if self.dropped == 1:
                            log.warning("concentrador: ffmpeg no da abasto (lleva %.1f s de "
                                        "retraso); se descartan fotogramas", HUB_QUEUE_SECONDS)
                    d["cv"].notify()
            j += 1
            self.ticks = j

    def _writer(self, d):
        conn = None
        while not self._stop.is_set() and conn is None:
            try:
                conn, _a = d["ls"].accept()
            except socket.timeout:
                continue
            except OSError:
                return
        if conn is None:
            return
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * 1024 * 1024)
        except OSError:
            pass
        d["conn"] = conn
        try:
            while not self._stop.is_set():
                with d["cv"]:
                    while not d["q"] and not self._stop.is_set():
                        d["cv"].wait(0.5)
                    if self._stop.is_set():
                        break
                    fr = d["q"].popleft()
                conn.sendall(fr)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _audio_writer(self, a):
        """Una pista de sonido aparte: a ffmpeg, en bloques de 20 ms, PHONE_AUDIO_LAG s por detrás
        de la hora (lo que tarda en llegar el sonido de un móvil, con margen)."""
        conn = None
        while not self._stop.is_set() and conn is None:
            try:
                conn, _a = a["ls"].accept()
            except socket.timeout:
                continue
            except OSError:
                return
        if conn is None:
            return
        a["conn"] = conn
        rate = PHONE_AUDIO_RATE
        blk = rate // 50
        t0 = self.t_start - self.delay
        n = 0
        ch = int(a.get("ch", 1) or 1)
        zero = np.zeros((blk, ch), np.float32)
        lag = PHONE_AUDIO_LAG + max(0.0, -float(a.get("delay", 0.0)))   # (adelantarla: esperar más)
        try:
            while not self._stop.is_set():
                t = t0 + n / float(rate)
                wait = t + blk / float(rate) + lag - time.time()
                if wait > 0:
                    if self._stop.wait(wait):
                        break
                elif wait < -HUB_QUEUE_SECONDS:
                    # el PC se quedó parado: como el vídeo (ver _clock), se sigue desde ahora
                    n = int((time.time() - lag - t0) * rate) // blk * blk
                    continue
                f = a["feed"]()
                x = f.read(t - a.get("delay", 0.0), blk, rate, ch) if f is not None else zero
                conn.sendall((np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
                n += blk
                a["sent"] = n
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def stop(self):
        self._stop.set()
        for a in self.atracks:
            for s in (a.get("conn"), a["ls"]):
                if s is None:
                    continue
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass
        for d in self.slots:
            with d["cv"]:
                d["cv"].notify_all()
            for s in (d.get("conn"), d["ls"]):
                if s is None:
                    continue
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass
            d["q"].clear()


class CamHub:
    """El concentrador (ver el comentario de HUB_PIX): las cámaras viven aquí, cada una por su
    lado, y sobreviven a los reinicios del ffmpeg del mosaico. ensure() pone en marcha a la vez
    las que falten; start_session() las sirve a un ffmpeg; close() las suelta todas (para que
    otro programa, los diagnósticos o el cuadro del driver puedan abrirlas)."""

    def __init__(self, ffmpeg=None, phonecam=None, on_event=None, input_fn=None):
        self._ffmpeg = ffmpeg
        self.phonecam = phonecam
        self.on_event = on_event
        self.input_fn = input_fn or _dshow_input
        self._lk = threading.Lock()
        self.sources = {}
        self._closing = {}
        self._freed = {}              # dispositivo -> cuándo lo soltó su último proceso
        self.released_at = 0.0        # cuándo soltó las cámaras el ffmpeg del motor de siempre
        self.session = None
        self.net_audio = False        # leer también el sonido de los otros cam-ui (pack 61)

    def ffmpeg(self):
        f = self._ffmpeg() if callable(self._ffmpeg) else self._ffmpeg
        return f or FFMPEG

    @staticmethod
    def source_key(cam):
        spec = (cam.get("spec") or "").strip()
        if _is_net_spec(spec):
            return ("net", spec)
        return ("dshow", spec, cam.get("mode") or "")

    def _phone_sid(self, spec):
        m = _PHONE_SPEC_RE.match(spec or "")
        pc = self.phonecam
        if not m or pc is None or not getattr(pc, "active", False):
            return None
        return m.group(2) if str(pc.local_port) == m.group(1) else None

    def _make(self, key, label):
        if key[0] == "net":
            sid = self._phone_sid(key[1])
            if sid:
                return _PhoneSource(self, key, key[1], label, sid)
            return _NetSource(self, key, key[1], label)
        return _DshowSource(self, key, key[1], label, key[2])

    def ensure(self, cams, labels=None, keep=False):
        """Las fuentes de estas cámaras, en orden: las que ya estaban siguen tal cual (no se
        vuelven a abrir), las nuevas arrancan TODAS A LA VEZ y las que sobran se sueltan (salvo
        con keep: la vista de edición de una cámara deja abiertas las demás)."""
        labels = labels or []
        want, new = [], []
        with self._lk:
            for i, c in enumerate(cams):
                key = self.source_key(c)
                lab = labels[i] if i < len(labels) else (c.get("spec") or "?")
                src = self.sources.get(key)
                if src is None or src.done.is_set():
                    src = self.sources[key] = self._make(key, lab)
                    new.append(src)
                src.label = lab
                want.append(src)
            keys = set(s.key for s in want)
            for k in [k for k in self.sources if k not in keys and not (
                    keep and not any(s.spec == self.sources[k].spec for s in want))]:
                old = self.sources.pop(k)
                old.close()
                self._closing[old.spec] = old
            for spec in [s for s, o in self._closing.items() if o.done.is_set()]:
                del self._closing[spec]
            for src in new:
                prev = self._closing.get(src.spec)
                if prev is not None and prev is not src:
                    src.after = prev
        for src in new:
            src.start()
        return want

    def wait_decided(self, srcs, timeout):
        """Espera (poco) a saber si cada cámara de red nueva es otro cam-ui: decide el retraso D."""
        t_end = time.time() + timeout
        for s in srcs:
            ev = getattr(s, "decided", None)
            if ev is not None:
                ev.wait(max(0.0, t_end - time.time()))

    @staticmethod
    def plan_delay(slots):
        """D: lo justo para que, en cada tic, el fotograma que toca de cada cámara ya esté aquí
        (otro cam-ui tarda lo suyo en llegar; un «Retardo ms» negativo adelanta esa cámara)."""
        return min(HUB_DELAY_MAX, CamHub.raw_delay(slots))

    @staticmethod
    def raw_delay(slots):
        """El D que haría falta, sin el tope HUB_DELAY_MAX."""
        need = HUB_DELAY_MIN
        for sl in slots:
            need = max(need, sl["src"].need() - sl["delay"])
        return need

    def start_session(self, slots, fps, delay, t_start, audio=None):
        self.end_session()
        s = _HubSession(slots, fps, delay, t_start, audio)
        self.session = s
        s.start()
        return list(s.ports)

    def audio_feed(self, src):
        """El sonido (AudioFeed) de ("phone", sid) -- un móvil -- o ("net", spec) -- otro cam-ui
        encadenado --, o None."""
        if not isinstance(src, (tuple, list)):
            src = ("phone", src)
        if src[0] == "net":
            s_ = self.sources.get(("net", src[1]))
            return getattr(s_, "afeed", None)
        pc = self.phonecam
        return pc.audio_feed(src[1]) if pc is not None and hasattr(pc, "audio_feed") else None

    def end_session(self):
        s, self.session = self.session, None
        if s is not None:
            s.stop()

    def wanted_delay(self):
        s = self.session
        return None if s is None else self.plan_delay(s.slots)

    def info(self):
        """{índice: (tamaño real, fps medidos, fuente, tamaño de su entrada en ffmpeg)} de la
        sesión en marcha."""
        s = self.session
        if s is None:
            return {}
        return dict((i, (d["src"].size, d["src"].fps(), d["src"], (d["w"], d["h"])))
                    for i, d in enumerate(s.slots))

    def pids(self):
        with self._lk:
            srcs = list(self.sources.values()) + list(self._closing.values())
        out = []
        for s in srcs:
            p = s.proc
            if p is not None and p.poll() is None:
                out.append(p.pid)
        return out

    def close(self, wait=True, timeout=6.0):
        """Suelta todas las cámaras. wait: no volver hasta que sus procesos hayan terminado."""
        self.end_session()
        with self._lk:
            srcs = list(self.sources.values())
            for s in srcs:
                self._closing[s.spec] = s
            self.sources = {}
            srcs += [s for s in self._closing.values() if s not in srcs]
        for s in srcs:
            s.close()
        if wait:
            t_end = time.time() + timeout
            for s in srcs:
                s.done.wait(max(0.0, t_end - time.time()))
        return len(srcs)

    def _event(self, kind, src, detail):
        if self.on_event is not None:
            try:
                self.on_event(kind, src.label, detail)
            except Exception:
                pass


class FFmpegEngine:
    def __init__(self, ffmpeg=None):
        self.ffmpeg = ffmpeg or FFMPEG
        self.proc = None
        self.lock = threading.Lock()
        self.err = deque(maxlen=60)
        self.latest = None
        self.frame_count = 0
        # motor de siempre: momentos en que cambió lo que se ve en cada casilla, mirado en CADA
        # fotograma que llega de ffmpeg (ver _tile_changes): los fps «~» del rótulo de la vista
        # previa. Antes se miraba solo en los fotogramas que la ventana llegaba a dibujar, y la
        # ventana no redibuja a 30 por segundo: una cámara de 30 fps salía a «~19».
        self.tile_chg = []
        self.frame_tap = None          # «Sincronizar»: ve cada imagen de la vista previa (ver SyncLive)
        self.dead_inputs = set()     # entradas que ffmpeg dio por cortadas (ver _DEAD_IN_RE)
        self.levels = [-90.0, -90.0]
        self.startup_time = 2.5      # s hasta el primer fotograma (se mide)
        self.meta = {}
        self.cmd = []
        self.outfile = None
        self.last_rc = None
        self._spawn_t = 0.0
        self._threads = []
        self._nlog = 0
        self._nmeter = 0
        self.in_sizes = {}           # índice de entrada -> (ancho, alto) que informa ffmpeg
        self.in_fps = {}             # ... y los fps que anuncia
        self._in_output = False
        self._cmdq = None
        self._released = 0.0         # instante en que se cerró el último ffmpeg
        self._abort = False          # el botón de pánico cancela los reintentos en curso
        self.vcam = None             # VirtualCam que recibe la salida RGB (o None)
        self.ipsrv = None            # IpServer que recibe la salida en red (o None)
        self.hub = None              # CamHub (motor nuevo), si CamApp lo enlaza
        self.hub_on = False          # el ffmpeg en marcha toma las cámaras del concentrador
        self.hub_delay = 0.0         # su retraso común D (s)

    # -- comandos en vivo (ffmpeg los lee por stdin: "c<filtro> -1 <orden> <valor>") --
    def send_filter_commands(self, cmds):
        """cmds: [(filtro, orden, valor)]. Se aplican sin reiniciar (brillo, color…)."""
        q = self._cmdq
        if q is None or not self.is_running():
            return False
        for target, name, value in cmds:
            q.put("c{0} -1 {1} {2}\n".format(target, name, value).encode("ascii", "ignore"))
        return True

    def _cmd_writer(self, p, q):
        while True:
            data = q.get()
            if data is None:
                return
            try:
                p.stdin.write(data)
                p.stdin.flush()
                log.debug("cmd> %s", data.decode("ascii", "ignore").strip())
            except Exception:
                return

    # -- arranque --
    def start(self, plan, outfile=None, warmup=0.0, input_fn=None, retries=1):
        self.stop()
        last = ""
        attempt = 0
        hub_on = bool(plan.get("hub")) and self.hub is not None
        if not hub_on and self.hub is not None and (self.hub.sources or self.hub.session):
            self.hub.close(wait=True)      # el motor de siempre abre él mismo las cámaras
            self._released = time.time()
        while True:
            if self._abort:
                return False, "cancelado"
            gap = RELEASE_GAP - (time.time() - self._released)
            if gap > 0 and not hub_on:
                time.sleep(gap)            # las cámaras USB tardan en soltarse
            if self._abort:
                return False, "cancelado"
            self.err.clear()
            self.latest = None
            self.frame_count = 0
            self.levels = [-90.0, -90.0]
            if plan.get("vcam") and self.vcam is not None and self.vcam.active:
                plan["vcam"]["port"] = self.vcam.arm()       # un socket nuevo en cada intento
            else:
                plan.pop("vcam", None)
            if plan.get("ipout") and self.ipsrv is not None and self.ipsrv.active:
                plan["ipout"]["port"] = self.ipsrv.arm(      # un socket nuevo en cada intento, con
                    plan["ipout"].get("w"), plan["ipout"].get("h"),   # el tamaño y los fps de
                    plan["ipout"].get("fps"))                         # ESTE mosaico
                plan["ipout"]["aport"] = self.ipsrv.arm_audio()  # igual, para el sonido (si hay)
            else:
                plan.pop("ipout", None)
            t0 = self._hub_prepare(plan, outfile) if hub_on else time.time()
            self.hub_on = hub_on
            if self.ipsrv is not None:
                # con el concentrador, cada fotograma de «En la red» lleva la hora exacta a la que
                # se captó lo que se ve (ver IpServer._read) y antigüedad 0 (X-Camui-Lag); con el
                # motor de siempre, la de salida de ffmpeg, y el cam-ui que lo encadene la estima
                ip = plan.get("ipout") or {}
                hub_ip = bool(hub_on and ip.get("fps"))
                self.ipsrv.content_t0 = t0 if hub_ip else None
                self.ipsrv.content_fps = float(ip["fps"]) if hub_ip else None
                self.ipsrv.content_lag = 0.0 if hub_ip else None
            cmd, meta = build_command(plan, outfile, warmup, t0, True,
                                      input_fn, self.ffmpeg)
            self.cmd, self.meta, self.outfile = cmd, meta, outfile
            self._nlog = 0
            log.info("ffmpeg intento %d: %s", attempt + 1, subprocess.list2cmdline(cmd))
            try:
                p = _popen_big(cmd)
            except Exception as e:
                log.error("No se pudo lanzar ffmpeg: %r", e)
                return False, "No se pudo lanzar ffmpeg: {0}".format(e)
            self.proc = p
            self._spawn_t = time.time()
            self.in_sizes = {}
            self.in_fps = {}
            self._in_output = False
            self._cmdq = queue.Queue()
            te = threading.Thread(target=self._drain_err, args=(p,), daemon=True)
            with self.lock:
                self.tile_chg = ([] if hub_on else
                                 [deque(maxlen=150) for _ in (meta.get("tiles") or ())])
                self.dead_inputs = set()
            tr = threading.Thread(target=self._read_frames, daemon=True,
                                  args=(p, meta["pw"], meta["ph"], meta.get("tiles"),
                                        meta.get("W"), self.tile_chg))
            tc = threading.Thread(target=self._cmd_writer, args=(p, self._cmdq), daemon=True)
            self._threads = [te, tr, tc]
            te.start()
            tr.start()
            tc.start()
            t_end = time.time() + 1.6
            while time.time() < t_end and p.poll() is None:
                if hub_on and self.frame_count > 0:
                    break      # con el concentrador ya no hay cámaras que puedan fallar al abrir
                time.sleep(0.05 if hub_on else 0.1)
            if p.poll() is None:
                return True, ""
            te.join(1.0)
            last = "\n".join(list(self.err)[-8:])
            log.error("ffmpeg terminó al iniciar (rc=%s):\n%s", p.returncode, last)
            self._close(p)
            self.proc = None
            self._released = time.time()
            if hub_on:
                self.hub.end_session()
            busy = is_busy_error(last)
            limit = len(BUSY_WAITS) if busy else retries
            if attempt >= limit:
                break
            time.sleep(BUSY_WAITS[min(attempt, len(BUSY_WAITS) - 1)] if busy else 0.6)
            attempt += 1
        return False, last or "ffmpeg terminó al iniciar."

    def _hub_prepare(self, plan, outfile=None):
        """(motor nuevo) Pone en marcha -- todas a la vez -- las cámaras que aún no lo estén,
        abre una sesión del concentrador y deja el plan listo para build_command. Devuelve el t0
        del audio: el instante cuya imagen es el fotograma 0 (ver _HubSession). Grabando, con
        plan["xaudio"] (las pistas de sonido aparte: [{"name", "sid", "delay" ms}]), también sus
        sockets."""
        cams, labels = plan["cams"], plan.get("labels") or []
        fps = int(plan["fps"])
        srcs = self.hub.ensure(cams, labels, keep=bool(plan.get("_hub_keep")))
        self.hub.wait_decided(srcs, 1.2)     # ¿cada cámara de red nueva es otro cam-ui?
        slots = []
        for i, (c, src) in enumerate(zip(cams, srcs)):
            size = src.size or (tuple(c["src"]) if c.get("src") else None) or HUB_DEFAULT_SIZE
            w, h = max(2, int(size[0])), max(2, int(size[1]))
            c["src"], c["_hub"] = (w, h), True
            c.pop("_offline", None)
            slots.append({"src": src, "w": w, "h": h,
                          "delay": float(c.get("delay", 0) or 0) / 1000.0,
                          "label": labels[i] if i < len(labels) else src.label})
        d = self.hub.plan_delay(slots)
        audio = []
        for a in (plan.get("xaudio") or ()) if outfile else ():
            src = tuple(a.get("src") or ("phone", a.get("sid")))
            audio.append({"name": a["name"], "delay": float(a.get("delay", 0) or 0) / 1000.0,
                          "ch": int(a.get("ch", 1) or 1),
                          "feed": (lambda src=src: self.hub.audio_feed(src))})
        t_start = time.time()
        ports = self.hub.start_session(slots, fps, d, t_start, audio)
        plan["hub"] = {"ports": ports, "sizes": [(sl["w"], sl["h"]) for sl in slots],
                       "pix": HUB_PIX, "delay": d}
        if audio:
            plan["hub"]["aports"] = list(self.hub.session.aports)
            plan["hub"]["anames"] = [a["name"] for a in audio]
            plan["hub"]["achans"] = [a["ch"] for a in audio]
        self.hub_delay = d
        raw = self.hub.raw_delay(slots)
        log.info("concentrador: %d cámara(s), D=%d ms, tamaños %s%s", len(slots), int(d * 1000),
                 plan["hub"]["sizes"], "" if raw <= d + 0.001 else
                 " (haría falta D={0:.0f} ms: la de otro PC irá hasta {1:.0f} ms tarde)".format(
                     raw * 1000, (raw - d) * 1000))
        return t_start - d

    def input_info(self):
        """({índice: (ancho, alto)}, {índice: fps}) de lo que llega de verdad de cada cámara."""
        if self.hub_on and self.hub is not None:
            sizes, fps = {}, {}
            now = time.time()
            for i, (sz, f, src, _slot) in self.hub.info().items():
                if sz:
                    sizes[i] = tuple(sz)
                if f and src.t_first and now - src.t_first > 3.0:    # ya asentada
                    fps[i] = f
            return sizes, fps
        return self.in_sizes, self.in_fps

    def hub_slot_size(self, idx):
        """Tamaño con el que ffmpeg recibe esa cámara del concentrador (o None)."""
        it = self.hub.info().get(idx) if (self.hub_on and self.hub is not None) else None
        return it[3] if it else None

    def release_devices(self, wait=True):
        """Para ffmpeg y suelta también las cámaras del concentrador (si las tiene abiertas)."""
        self.stop()
        if self.hub is not None and (self.hub.sources or self.hub.session):
            self.hub.close(wait=wait)
            self._released = time.time()

    @staticmethod
    def _rtbuf_note(st, force=False):
        """Apunta en camui.log el resumen de fotogramas tirados por búfer lleno (ver _RTBUF_RE)."""
        now = time.time()
        if not st["n"] or not (force or st["first"] or now - st["t"] >= RTBUF_LOG_SECONDS):
            return
        for dev, (n, pct) in sorted(st["n"].items()):
            log.warning("ffmpeg: «%s» tira fotogramas: su búfer de tiempo real está lleno (%d "
                        "aviso%s en %.0f s, hasta el %d %%) -- ffmpeg no la lee al ritmo al que "
                        "llegan", dev, n, "" if n == 1 else "s", max(1.0, now - st["t"]), pct)
        st.update(n={}, t=now, first=False)

    def _drain_err(self, p):
        rb = {"n": {}, "t": time.time(), "first": True, "last": None}
        try:
            for raw in iter(p.stderr.readline, b""):
                s = raw.decode("utf-8", "ignore").rstrip()
                if not s:
                    continue
                mr = _RTBUF_RE.search(s)
                if mr:
                    e = rb["n"].setdefault(mr.group(1), [0, 0])
                    e[0] += 1
                    e[1] = max(e[1], int(mr.group(2)))
                    rb["last"] = mr.group(1)
                    self._rtbuf_note(rb)
                    continue
                mp = _REPEAT_RE.match(s)
                if mp and rb["last"]:
                    rb["n"].setdefault(rb["last"], [0, 0])[0] += int(mp.group(1))
                    continue
                rb["last"] = None
                m = _METER_RE.search(s)
                if m:
                    self._nmeter += 1
                    if self._nmeter <= 5 or self._nmeter % 100 == 0:
                        log.debug("vumetro #%d: canal %s = %s", self._nmeter, m.group(1), m.group(2))
                    ch = int(m.group(1)) - 1
                    try:
                        v = float(m.group(2))
                    except ValueError:
                        v = -90.0
                    if v != v or v < -90.0:
                        v = -90.0
                    if 0 <= ch < 2:
                        self.levels[ch] = min(0.0, v)
                    continue
                if "Parsed_ametadata" in s or s.startswith("Enter command:"):
                    continue
                if s.startswith("Command reply"):
                    log.debug("ffmpeg> %s", s)
                    continue
                if _OUTPUT_RE.match(s):
                    self._in_output = True
                elif not self._in_output and not self.hub_on:
                    mv = _VSTREAM_RE.match(s)
                    if mv:
                        self.in_sizes[int(mv.group(1))] = (int(mv.group(2)), int(mv.group(3)))
                        mf = _VFPS_RE.search(s)
                        if mf:
                            self.in_fps[int(mv.group(1))] = float(mf.group(1))
                md = _DEAD_IN_RE.match(s)
                if md:
                    with self.lock:
                        self.dead_inputs.add(int(md.group(1)))
                    log.warning("ffmpeg: la entrada %s se ha cortado: %s", md.group(1), s)
                self.err.append(s)
                if self._nlog < 400:
                    self._nlog += 1
                    log.debug("ffmpeg> %s", s)
        except Exception:
            pass
        try:
            self._rtbuf_note(rb, force=True)
        except Exception:
            pass

    def _read_frames(self, p, w, h, tiles=None, W=None, chg=None):
        fb = w * h * 3
        buf = bytearray(fb)
        mv = memoryview(buf)
        pos = 0
        sig = [None] * len(chg or ())
        while True:
            try:
                n = p.stdout.readinto(mv[pos:])
            except Exception:
                break
            if not n:
                break
            pos += n
            if pos >= fb:
                arr = np.frombuffer(buf, np.uint8).reshape((h, w, 3))
                buf = bytearray(fb)           # el fotograma entregado ya no se toca
                mv = memoryview(buf)
                ch = _tile_changes(arr, tiles, W, sig) if chg and W else ()
                tap = self.frame_tap
                if tap is not None:
                    try:
                        tap(arr, time.time())
                    except Exception as e:
                        log.error("sincronizar: %r", e)
                        self.frame_tap = None
                with self.lock:
                    for i in ch:
                        chg[i].append(time.time())
                    self.latest = arr
                    self.frame_count += 1
                    if self.frame_count == 1:
                        self.startup_time = time.time() - self._spawn_t
                pos = 0

    @staticmethod
    def _close(p):
        for st in (p.stdout, p.stderr, p.stdin):
            try:
                if st:
                    st.close()
            except Exception:
                pass

    # -- consulta --
    def get_latest(self):
        with self.lock:
            return self.latest, self.frame_count

    def is_running(self):
        return self.proc is not None and self.proc.poll() is None

    def last_errors(self, n=8):
        return "\n".join(list(self.err)[-n:])

    # -- parada limpia: 'q' y esperar a que ffmpeg cierre el MP4 --
    def stop(self, timeout_wait=20.0):
        p = self.proc
        self.proc = None
        if p is None:
            return True
        graceful = False
        q, self._cmdq = self._cmdq, None
        if q is not None:
            q.put(None)
        try:
            if p.poll() is None and p.stdin:
                p.stdin.write(b"q")
                p.stdin.flush()
        except Exception:
            pass
        try:
            p.wait(timeout=timeout_wait)     # los hilos lectores siguen vaciando las tuberías
            graceful = True
        except Exception:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        for t in self._threads:
            t.join(2.0)
        self._threads = []
        self.last_rc = p.poll()
        log.info("engine.stop: graceful=%s rc=%s", graceful, self.last_rc)
        self._close(p)
        self._released = time.time()
        if self.hub is not None:
            self.hub.end_session()           # las cámaras siguen abiertas: ver release_devices
            if not self.hub_on:
                self.hub.released_at = self._released   # este sí tenía las cámaras abiertas
        self.hub_on = False
        if self.vcam is not None:
            self.vcam._drop_srv()
        if self.ipsrv is not None:
            self.ipsrv._drop_srv()
            self.ipsrv._drop_asrv()
        with self.lock:
            self.latest = None
        self.levels = [-90.0, -90.0]
        return graceful


# =====================================================================
#  GUI
# =====================================================================
BG, PANEL, PANEL2 = "#16181c", "#20232a", "#2a2e36"
FG, MUTED, LINE = "#e8e8e8", "#8d949e", "#3a3f48"
ACC, REC_RED, OK_GREEN, WARN = "#3b82f6", "#d9363e", "#2ea043", "#e3b341"


def _pair_label(pairs, value, default=None):
    for lab, val in pairs:
        if val == value:
            return lab
    return default if default is not None else pairs[0][0]


def tile_value(label):
    """Texto del combo de celda -> valor guardado: uno de la lista, o cualquier «ancho:alto» escrito."""
    for lab, val in TILES:
        if lab == label:
            return val
    r = parse_ratio(label)
    return (label or "").strip() if r and 0.1 < r < 10 else "auto"


def tile_label(value):
    for lab, val in TILES:
        if val == value:
            return lab
    r = parse_ratio(value)
    return str(value) if r and 0.1 < r < 10 else TILES[0][0]


def _pair_value(pairs, label, default=None):
    for lab, val in pairs:
        if lab == label:
            return val
    return default if default is not None else pairs[0][1]


def _geti(var, default=0):
    try:
        return int(float(str(var.get()).replace(",", ".")))
    except Exception:
        return default


def _clampf(v, lo, hi, default=0.0):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _getf(var, default=0.0):
    try:
        return float(str(var.get()).replace(",", "."))
    except Exception:
        return default


class CamState:
    """Ajustes de una cámara (variables Tk enlazadas a la interfaz).
    cb = {"change": f(*a), "frame": f(label), "color": f(label)}"""

    def __init__(self, label, cfg, cb):
        c = cfg or {}
        self.label = label
        self.use = bool(c.get("use", False))
        self.h = tk.BooleanVar(value=bool(c.get("h", False)))
        self.v = tk.BooleanVar(value=bool(c.get("v", False)))
        self.rot = tk.StringVar(value="{0}°".format(int(c.get("rot", 0)) % 360))
        self.tile = tk.StringVar(value=tile_label(c.get("tile", "auto")))
        self.zoom = tk.DoubleVar(value=_clampf(c.get("zoom", 100), 100, 600, 100))
        self.cx = tk.DoubleVar(value=_clampf(c.get("cx", 50), 0, 100, 50))
        self.cy = tk.DoubleVar(value=_clampf(c.get("cy", 50), 0, 100, 50))
        col = c.get("color") or {}
        self.color = dict((k, tk.DoubleVar(value=_clampf(col.get(k, 0), -100, 100)))
                          for k in COLOR_KEYS)
        self.delay = tk.IntVar(value=int(c.get("delay", 0)))
        self.mode = tk.StringVar(value=c.get("mode", "Auto") or "Auto")
        self.feat = tk.BooleanVar(value=bool(c.get("feat", False)))   # ★ más grande en «Auto»
        # los modos guardados con el lector antiguo (sin rangos ni fps intermedios) se vuelven a leer
        self.modes = list(c.get("modes", [])) if c.get("modes_v") == 2 else []
        ok = c.get("modes_ok") if isinstance(c.get("modes_ok"), dict) else {}
        self.ok_modes = {str(k): float(v) for k, v in ok.items() if isinstance(v, (int, float))}
        self.bad_modes = set(c.get("modes_bad") or [])
        self.modes_tried = False
        src = c.get("src")
        try:
            self.src = (int(src[0]), int(src[1])) if src and int(src[0]) > 0 and int(src[1]) > 0 else None
        except (TypeError, ValueError, IndexError):
            self.src = None
        for var in (self.h, self.v, self.rot, self.delay, self.mode):
            var.trace_add("write", cb["change"])
        for var in (self.tile, self.zoom, self.cx, self.cy):
            var.trace_add("write", lambda *a, lab=label: cb["frame"](lab))
        for var in self.color.values():
            var.trace_add("write", lambda *a, lab=label: cb["color"](lab))
        self.feat.trace_add("write", lambda *a, lab=label: cb.get("feat", cb["change"])(lab))

    # -- geometría de la imagen --
    def rot_deg(self):
        try:
            return int(self.rot.get().replace("°", "") or 0) % 360
        except ValueError:
            return 0

    def src_size(self):
        """Tamaño real de la imagen (modo elegido o el que informó ffmpeg la última vez)."""
        return mode_size(self.mode.get()) or self.src

    def source_aspect(self):
        """Ancho/alto de la imagen ya girada. Sin datos todavía: 16:9 (se corrige solo al arrancar)."""
        s = self.src_size()
        a = (s[0] / float(s[1])) if s else 16 / 9.0
        return 1.0 / a if self.rot_deg() in (90, 270) else a

    def tile_ratio(self):
        """None = «como la cámara»; si no, el ancho/alto forzado de la celda."""
        return parse_ratio(tile_value(self.tile.get()))

    def tile_aspect(self):
        return self.tile_ratio() or self.source_aspect()

    def color_values(self):
        return dict((k, _getf(v)) for k, v in self.color.items())

    def to_cfg(self):
        return {"use": self.use, "h": bool(self.h.get()), "v": bool(self.v.get()),
                "rot": self.rot_deg(), "tile": tile_value(self.tile.get()),
                "zoom": round(_clampf(_getf(self.zoom, 100), 100, 600, 100), 1),
                "cx": round(_clampf(_getf(self.cx, 50), 0, 100, 50), 1),
                "cy": round(_clampf(_getf(self.cy, 50), 0, 100, 50), 1),
                "color": dict((k, round(v, 1)) for k, v in self.color_values().items()),
                "delay": _geti(self.delay), "mode": self.mode.get(), "modes": self.modes,
                "feat": bool(self.feat.get()),
                "modes_v": 2, "modes_ok": dict(self.ok_modes), "modes_bad": sorted(self.bad_modes),
                "src": list(self.src) if self.src else None}

    def to_plan(self, spec):
        c = self.to_cfg()
        return {"spec": spec, "h": c["h"], "v": c["v"], "rot": c["rot"], "tile": c["tile"],
                "zoom": c["zoom"], "cx": c["cx"], "cy": c["cy"], "color": c["color"],
                "delay": c["delay"], "src": self.src_size(),
                "mode": None if c["mode"] in ("", "Auto") else c["mode"]}

    def reset(self):
        for var in (self.h, self.v, self.feat):
            var.set(False)
        self.rot.set("0°")
        self.reset_frame()
        self.delay.set(0)
        self.mode.set("Auto")

    def reset_frame(self):
        self.tile.set(TILES[0][0])
        self.zoom.set(100.0)
        self.cx.set(50.0)
        self.cy.set(50.0)

    def reset_color(self):
        for v in self.color.values():
            v.set(0.0)


class AudioRow:
    def __init__(self, cfg, on_change):
        c = cfg or {}
        self.dev = tk.StringVar(value=c.get("dev", NO_AUDIO))
        self.chan = tk.StringVar(value=_pair_label(CHANS, c.get("chan", "mix")))
        self.gain = tk.IntVar(value=int(c.get("gain", 0)))
        self.delay = tk.IntVar(value=int(c.get("delay", 0)))
        for var in (self.dev, self.chan, self.gain, self.delay):
            var.trace_add("write", on_change)

    def to_cfg(self):
        return {"dev": self.dev.get(), "chan": _pair_value(CHANS, self.chan.get()),
                "gain": _geti(self.gain), "delay": max(0, _geti(self.delay))}


# =====================================================================
#  Acerca de  (visor de cámara profesional con HUD animado)
# =====================================================================
KOFI_URL = "https://ko-fi.com/jaimeluisolguinmesina"
KOFI_SHOW = "ko-fi.com/jaimeluisolguinmesina"
ABOUT_TAGLINE = "Tus cámaras y micrófonos, sincronizados y en un solo vídeo."
ABOUT_CHIPS = (("Multivista", "Encuadre por cámara", "Color en vivo"),
               ("Audio L/R", "Sincronía A/V", "Grabación segura"))
ABOUT_ASK = "Si CamWin32 te ahorra tiempo, invítame a un café y ayúdame a seguir mejorándola."
ABOUT_BTN = "☕   Invítame a un café en Ko-fi"
ABOUT_CREDIT = "Hecho con cariño por Jaime Luis Olguín Mesina"


def _hx(rgb):
    return "#{0:02x}{1:02x}{2:02x}".format(*[max(0, min(255, int(v))) for v in rgb])


def _mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


class AboutDialog:
    """Tarjeta «Acerca de» con estética de visor de cámara: HUD, REC, timecode, lente con iris
    animado y enfoque que busca y fija. Mismo contenido y mismo Ko-fi que WidgetArena."""
    W, H = 460, 644
    VF = (18, 46, 442, 264)                     # visor
    AMBER, REC, GREEN, CYAN = (255, 176, 0), (255, 59, 48), (52, 211, 153), (79, 209, 255)

    def __init__(self, parent, on_close=None):
        self.on_close = on_close
        self.alive = True
        self.t0 = time.perf_counter()
        self._imgs = {}
        self._drag = None
        self._hover = None
        self._phase_seed = [(i * 1.37, 0.4 + 0.23 * i) for i in range(7)]
        top = self.top = tk.Toplevel(parent)
        top.withdraw()
        top.title("Acerca de CamWin32")
        top.overrideredirect(True)
        key = "#010203"
        top.configure(bg=key)
        try:
            top.attributes("-transparentcolor", key)     # esquinas redondeadas (Windows)
        except Exception:
            pass
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        import tkinter.font as tkfont
        # fuentes en píxeles (tamaño negativo): la tarjeta no se desborda con la escala de Windows
        self._fonts = {
            "mono": tkfont.Font(family="Consolas", size=-13, weight="bold"),
            "mono_s": tkfont.Font(family="Consolas", size=-11),
            "title": tkfont.Font(family="Segoe UI Semibold", size=-35),
            "tag": tkfont.Font(family="Segoe UI", size=-15),
            "chip": tkfont.Font(family="Consolas", size=-12, weight="bold"),
            "ask": tkfont.Font(family="Segoe UI Semibold", size=-15),
            "btn": tkfont.Font(family="Segoe UI Semibold", size=-17),
            "small": tkfont.Font(family="Segoe UI", size=-12),
            "x": tkfont.Font(family="Segoe UI", size=-17, weight="bold"),
        }
        cv = self.cv = tk.Canvas(top, width=self.W, height=self.H, bg=key, highlightthickness=0, bd=0)
        cv.pack()
        self._build_static()
        self._hit = {"btn": (38, 516, 422, 568), "close": (412, 12, 438, 38),
                     "link": (130, 576, 330, 594)}
        top.bind("<Escape>", lambda e: self.close())
        cv.bind("<Motion>", self._on_motion)
        cv.bind("<ButtonPress-1>", self._on_press)
        cv.bind("<B1-Motion>", self._on_drag)
        cv.bind("<ButtonRelease-1>", self._on_release)
        top.bind("<Destroy>", lambda e: setattr(self, "alive", False) if e.widget is top else None)
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x, y = px + max(0, (pw - self.W) // 2), py + max(0, (ph - self.H) // 2)
        except Exception:
            x, y = 200, 60
        top.geometry("{0}x{1}+{2}+{3}".format(self.W, self.H, x, y))
        top.deiconify()
        try:
            top.attributes("-alpha", 0.0)
        except Exception:
            pass
        top.lift()
        try:
            top.focus_force()
        except Exception:
            pass
        self._fade(0.0)
        self._frame()

    # ------------------------------------------------------------ imágenes prefabricadas
    def _build_static(self):
        W, H, S = self.W, self.H, 3
        rng = np.random.RandomState(5)
        # cuerpo de la cámara
        ys = np.linspace(0.0, 1.0, H * S)[:, None, None]
        arr = (np.array([24, 26, 31]) * (1 - ys) + np.array([10, 11, 14]) * ys) * np.ones((1, W * S, 1))
        body = Image.fromarray(arr.astype(np.uint8)).convert("RGBA")
        mask = Image.new("L", (W * S, H * S), 0)
        from PIL import ImageDraw, ImageFilter
        ImageDraw.Draw(mask).rounded_rectangle((3 * S, 3 * S, (W - 4) * S, (H - 4) * S),
                                               radius=24 * S, fill=255)
        body.putalpha(mask)
        d = ImageDraw.Draw(body)
        d.rounded_rectangle((3 * S, 3 * S, (W - 4) * S, (H - 4) * S), radius=24 * S,
                            outline=(58, 62, 70, 255), width=S)
        # visor: degradado con viñeta y grano
        x0, y0, x1, y1 = self.VF
        vw, vh = (x1 - x0) * S, (y1 - y0) * S
        yy, xx = np.mgrid[0:vh, 0:vw].astype(np.float32)
        yy /= vh
        xx /= vw
        base = np.array([14, 30, 44], np.float32) * (1 - yy[..., None]) + \
            np.array([30, 16, 38], np.float32) * yy[..., None]
        r = np.sqrt((xx - 0.5) ** 2 * 1.4 + (yy - 0.52) ** 2 * 2.2)
        glow = np.clip(1.0 - r * 1.5, 0, 1)[..., None] * np.array([18, 30, 40], np.float32)
        vig = np.clip(1.0 - np.clip(r - 0.35, 0, 1) * 1.15, 0.25, 1.0)[..., None]
        noise = rng.normal(0, 2.2, (vh, vw, 1)).astype(np.float32)
        vf = np.clip((base + glow) * vig + noise, 0, 255).astype(np.uint8)
        vf_img = Image.fromarray(vf).convert("RGBA")
        vmask = Image.new("L", (vw, vh), 0)
        ImageDraw.Draw(vmask).rounded_rectangle((0, 0, vw - 1, vh - 1), radius=14 * S, fill=255)
        body.paste(vf_img, (x0 * S, y0 * S), vmask)
        ImageDraw.Draw(body).rounded_rectangle((x0 * S, y0 * S, x1 * S, y1 * S), radius=14 * S,
                                               outline=(8, 9, 11, 255), width=2 * S)
        self._imgs["body"] = ImageTk.PhotoImage(body.resize((W, H), Image.LANCZOS))
        self.cv.create_image(0, 0, anchor="nw", image=self._imgs["body"])
        # botón Ko-fi (normal / encima) y halo pulsante
        bx0, by0, bx1, by1 = self._hit_btn_default()
        bw, bh, T = bx1 - bx0, by1 - by0, 4
        for name, (c0, c1) in (("btn", ((255, 94, 91), (255, 154, 91))),
                               ("btn_h", ((255, 118, 115), (255, 179, 111)))):
            g = np.linspace(0, 1, bw * T)[None, :, None]
            col = np.array(c0)[None, None, :] * (1 - g) + np.array(c1)[None, None, :] * g
            col = np.ones((bh * T, 1, 1)) * col
            im = Image.fromarray(col.astype(np.uint8)).convert("RGBA")
            m = Image.new("L", (bw * T, bh * T), 0)
            ImageDraw.Draw(m).rounded_rectangle((0, 0, bw * T - 1, bh * T - 1), radius=bh * T // 2, fill=255)
            im.putalpha(m)
            self._imgs[name] = ImageTk.PhotoImage(im.resize((bw, bh), Image.LANCZOS))
        pad = 46
        gl = Image.new("RGBA", (bw + 2 * pad, bh + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(gl).rounded_rectangle((pad, pad + 6, pad + bw, pad + bh + 6), radius=bh // 2,
                                             fill=(255, 94, 91, 255))
        gl = gl.filter(ImageFilter.GaussianBlur(14))
        ga = np.array(gl)
        self._glow = []
        for k in range(6):
            a = ga.copy()
            a[..., 3] = (a[..., 3] * (0.20 + 0.10 * k)).astype(np.uint8)
            self._glow.append(ImageTk.PhotoImage(Image.fromarray(a)))
        self._glow_pos = (bx0 - pad, by0 - pad)

    def _hit_btn_default(self):
        return (38, 516, 422, 568)

    # ------------------------------------------------------------ interacción
    def _hit_name(self, x, y):
        for name, (a, b, c, d) in self._hit.items():
            if a <= x <= c and b <= y <= d:
                return name
        return None

    def _on_motion(self, e):
        h = self._hit_name(e.x, e.y)
        if h != self._hover:
            self._hover = h
            self.cv.config(cursor="hand2" if h else "")

    def _on_press(self, e):
        h = self._hit_name(e.x, e.y)
        if h == "close":
            self.close()
        elif h in ("btn", "link"):
            self._open_kofi()
        else:
            self._drag = (e.x_root - self.top.winfo_x(), e.y_root - self.top.winfo_y())

    def _on_drag(self, e):
        if self._drag:
            self.top.geometry("+{0}+{1}".format(e.x_root - self._drag[0], e.y_root - self._drag[1]))

    def _on_release(self, _e):
        self._drag = None

    def _open_kofi(self):
        try:
            webbrowser.open(KOFI_URL)
        except Exception:
            pass

    def _fade(self, a):
        if not self.alive:
            return
        a = min(1.0, a + 0.12)
        try:
            self.top.attributes("-alpha", a)
        except Exception:
            return
        if a < 1.0:
            self.top.after(24, lambda: self._fade(a))

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.top.destroy()
        except Exception:
            pass
        if self.on_close:
            self.on_close()

    def lift(self):
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass

    # ------------------------------------------------------------ animación
    def _frame(self):
        if not self.alive:
            return
        try:
            self._draw(time.perf_counter() - self.t0)
        except Exception:
            log.error("about: error de dibujo\n%s", traceback.format_exc())
            return
        self.top.after(33, self._frame)

    def _draw(self, t):
        cv, F = self.cv, self._fonts
        cv.delete("dyn")
        W = self.W
        x0, y0, x1, y1 = self.VF
        cx, cy = 230, y0 + 110
        A, REC, GRN, CY = self.AMBER, self.REC, self.GREEN, self.CYAN

        def T(*a, **k):
            return cv.create_text(*a, tags="dyn", **k)

        def L(*a, **k):
            return cv.create_line(*a, tags="dyn", **k)

        def O(*a, **k):
            return cv.create_oval(*a, tags="dyn", **k)

        # ---- franja superior de la carcasa ----
        T(30, 25, text="▸ ACERCA DE", fill="#6b7380", font=F["mono_s"], anchor="w")
        hv = self._hover == "close"
        if hv:
            O(*self._hit["close"], fill="#2b2f36", outline="")
        T(425, 25, text="✕", fill="#ffffff" if hv else "#cfd3d9", font=F["x"])
        # ---- bokeh que deriva ----
        for i, (ph, sp) in enumerate(self._phase_seed):
            bx = x0 + 30 + (x1 - x0 - 60) * (0.5 + 0.46 * math.sin(t * 0.18 * sp + ph))
            by = y0 + 30 + (y1 - y0 - 60) * (0.5 + 0.42 * math.cos(t * 0.15 * sp + ph * 1.7))
            r = 10 + 7 * ((i * 5) % 4)
            O(bx - r, by - r, bx + r, by + r, outline=_hx(_mix((14, 30, 44), CY, 0.16)), width=1)
        # zona de seguridad
        L(x0 + 26, y0 + 26, x1 - 26, y0 + 26, x1 - 26, y1 - 26, x0 + 26, y1 - 26, x0 + 26, y0 + 26,
          fill="#20384a", dash=(2, 4))
        # ---- lente ----
        O(cx - 70, cy - 70, cx + 70, cy + 70, fill="#0f1114", outline="#2c3036", width=2)
        O(cx - 64, cy - 64, cx + 64, cy + 64, fill="#17191d", outline="#3b4048", width=3)
        rot = t * 0.12
        for k in range(72):                                  # anillo de enfoque estriado
            a = rot + k * math.pi / 36
            r0, r1 = 52, (58 if k % 6 else 61)
            L(cx + r0 * math.cos(a), cy + r0 * math.sin(a), cx + r1 * math.cos(a),
              cy + r1 * math.sin(a), fill="#4a5059" if k % 6 else "#aab2bd", width=1)
        O(cx - 48, cy - 48, cx + 48, cy + 48, fill="#05070a", outline="#262b32", width=2)
        O(cx - 40, cy - 40, cx + 40, cy + 40, outline="#0f2a3a", width=1)
        O(cx - 33, cy - 33, cx + 33, cy + 33, outline="#1a1030", width=1)
        # iris de 7 láminas que respira
        R = 13 + 10 * (0.5 + 0.5 * math.sin(t * 0.9))
        ar = t * 0.25
        pts = []
        for k in range(7):
            a = ar + k * 2 * math.pi / 7
            pts += [cx + R * math.cos(a), cy + R * math.sin(a)]
            o = a + 1.0
            L(cx + R * math.cos(a), cy + R * math.sin(a), cx + 44 * math.cos(o), cy + 44 * math.sin(o),
              fill="#25323d", width=2)
        cv.create_polygon(*pts, fill="#0d3550", outline=_hx(CY), width=1, tags="dyn")
        cv.create_arc(cx - 36, cy - 36, cx - 6, cy - 6, start=96, extent=62, style="arc",
                      outline="#9bdcff", width=2, tags="dyn")
        cv.create_arc(cx + 4, cy + 6, cx + 34, cy + 36, start=285, extent=48, style="arc",
                      outline="#ff8fab", width=2, tags="dyn")
        O(cx - 2, cy - 2, cx + 2, cy + 2, fill="#bfeaff", outline="")
        # ---- enfoque automático: busca y se fija ----
        ph = t % 5.0
        if ph < 3.0:
            s = 1.0 + 0.14 * (1 - ph / 3.0) * (0.6 + 0.4 * math.sin(ph * 9))
            col, lab = (255, 255, 255), "AF"
        else:
            s = 1.0 - 0.01 * math.sin((ph - 3.0) * 4)
            col, lab = GRN, "AF · LOCK"
        hw = 74 * s
        c = _hx(col)
        for sx in (-1, 1):
            for sy in (-1, 1):
                px, py = cx + sx * hw, cy + sy * hw
                L(px, py, px - sx * 15, py, fill=c, width=2)
                L(px, py, px, py - sy * 15, fill=c, width=2)
        T(cx, cy - 74 - 11, text=lab, fill=c, font=F["mono_s"])
        # ---- HUD ----
        for sx, sy in ((x0 + 10, y0 + 10), (x1 - 10, y0 + 10), (x0 + 10, y1 - 10), (x1 - 10, y1 - 10)):
            dx = 1 if sx < 200 else -1
            dy = 1 if sy < 150 else -1
            L(sx, sy, sx + dx * 18, sy, fill="#e8e8e8", width=2)
            L(sx, sy, sx, sy + dy * 18, fill="#e8e8e8", width=2)
        if int(t * 2) % 2 == 0:
            O(x0 + 28, y0 + 23, x0 + 38, y0 + 33, fill=_hx(REC), outline="")
        T(x0 + 44, y0 + 28, text="REC", fill=_hx(REC), font=F["mono"], anchor="w")
        fr = int((t * 30) % 30)
        T(x0 + 82, y0 + 28, text="00:{0:02d}:{1:02d}:{2:02d}".format(int(t // 60) % 60, int(t) % 60, fr),
          fill="#f2f2f2", font=F["mono"], anchor="w")
        bx = x1 - 74                                          # batería
        cv.create_rectangle(bx, y0 + 22, bx + 26, y0 + 33, outline="#cfd3d9", tags="dyn")
        cv.create_rectangle(bx + 26, y0 + 25, bx + 29, y0 + 30, fill="#cfd3d9", outline="", tags="dyn")
        for k in range(3):
            cv.create_rectangle(bx + 3 + k * 7, y0 + 25, bx + 8 + k * 7, y0 + 30, fill=_hx(GRN),
                                outline="", tags="dyn")
        for i, nm in enumerate("LR"):                         # vúmetros que se mueven
            lv = 0.55 + 0.22 * math.sin(t * 3.1 + i * 1.3) + 0.12 * math.sin(t * 7.3 + i * 0.4)
            lv = max(0.05, min(0.98, lv))
            yy = y1 - 52 + i * 12
            T(x0 + 28, yy + 4, text=nm, fill="#8d949e", font=F["mono_s"], anchor="w")
            cv.create_rectangle(x0 + 40, yy, x0 + 40 + 92, yy + 8, outline="#2b3038", tags="dyn")
            for k in range(18):
                p = (k + 1) / 18.0
                if p > lv:
                    break
                colr = GRN if p < 0.7 else (A if p < 0.9 else REC)
                cv.create_rectangle(x0 + 41 + k * 5, yy + 1, x0 + 44 + k * 5, yy + 7,
                                    fill=_hx(colr), outline="", tags="dyn")
        ex0, ex1, ey = 330, 424, y1 - 42                       # exposímetro
        L(ex0, ey, ex1, ey, fill="#3a3f48")
        for k in range(-3, 4):
            xx = (ex0 + ex1) / 2 + k * 14
            L(xx, ey - (6 if k == 0 else 3), xx, ey + (6 if k == 0 else 3), fill="#aab2bd")
        mk = (ex0 + ex1) / 2 + 30 * math.sin(t * 0.8)
        cv.create_polygon(mk, ey + 8, mk - 4, ey + 14, mk + 4, ey + 14, fill=_hx(A), outline="", tags="dyn")
        T(ex0 - 5, ey, text="-", fill="#6b7380", font=F["mono_s"], anchor="e")
        T(ex1 + 5, ey, text="+", fill="#6b7380", font=F["mono_s"], anchor="w")
        T((x0 + x1) / 2, y1 - 22, text="M    1/60    F1.8    ISO 400    WB 5600K", fill=_hx(A),
          font=F["mono"])
        # ---- texto de la tarjeta ----
        T(W / 2, 297, text="CamWin32", fill="#ffffff", font=F["title"])
        T(W / 2, 327, text=" ".join("MULTICAM · AUDIO · SYNC"), fill=_hx(A), font=F["mono_s"])
        L(60, 349, W - 60, 349, fill="#262a31")
        cv.create_text(W / 2, 375, text=ABOUT_TAGLINE, fill="#d3d7dd", font=F["tag"], width=370,
                       justify="center", tags="dyn")
        for ri, row in enumerate(ABOUT_CHIPS):
            ws = [F["chip"].measure(c) + 22 for c in row]
            xx = (W - (sum(ws) + 8 * (len(ws) - 1))) / 2.0
            yy = 404 + ri * 30
            for c, wv in zip(row, ws):
                self._pill(xx, yy, xx + wv, yy + 24, "#14171b", "#3a3f48")
                T(xx + wv / 2, yy + 12, text=c, fill=_hx(A), font=F["chip"])
                xx += wv + 8
        cv.create_text(W / 2, 490, text=ABOUT_ASK, fill="#ffffff", font=F["ask"], width=370,
                       justify="center", tags="dyn")
        # ---- botón Ko-fi con halo que late ----
        k = int(round(2.5 + 2.5 * math.sin(t * 2.4)))
        cv.create_image(self._glow_pos[0], self._glow_pos[1], anchor="nw", image=self._glow[k], tags="dyn")
        bx0, by0, bx1, by1 = self._hit["btn"]
        cv.create_image(bx0, by0, anchor="nw",
                        image=self._imgs["btn_h" if self._hover == "btn" else "btn"], tags="dyn")
        T((bx0 + bx1) / 2, (by0 + by1) / 2, text=ABOUT_BTN, fill="#ffffff", font=F["btn"])
        T(W / 2, 585, text=KOFI_SHOW, fill="#ff9a5b" if self._hover == "link" else "#c9a5ff",
          font=F["small"])
        T(W / 2, 615, text=ABOUT_CREDIT, fill="#6b7380", font=F["small"])

    def _pill(self, x0, y0, x1, y1, fill, outline):
        r = (y1 - y0) / 2.0
        pts = []
        for i in range(0, 13):                       # semicírculo derecho
            a = -math.pi / 2 + math.pi * i / 12
            pts += [x1 - r + r * math.cos(a), y0 + r + r * math.sin(a)]
        for i in range(0, 13):                       # semicírculo izquierdo
            a = math.pi / 2 + math.pi * i / 12
            pts += [x0 + r + r * math.cos(a), y0 + r + r * math.sin(a)]
        self.cv.create_polygon(*pts, fill=fill, outline=outline, tags="dyn")


GEO_RE = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")
MODES = ("normal", "compact", "mini", "fullscreen")
MODE_NAMES = {"normal": "Modo normal", "compact": "Modo compacto", "mini": "Modo mini",
              "fullscreen": "Pantalla completa"}
# pantalla completa: la vista previa se pide al tamaño de la pantalla (en la ventana, hasta
# 880×560), con este tope -- más, y ffmpeg + Tk moverían cientos de MB por segundo para nada
PREVIEW_FULL_MAX = (2560, 1440)
GEO_FULL = (1280, 790)                 # tamaño por defecto de la ventana normal
GEO_COMPACT = (640, 400)               # ... y del modo compacto
MIN_FULL = (1060, 740)
MIN_COMPACT = (480, 300)


def read_ui_cfg(ui):
    """(modo, {modo: geometría}) a partir de cfg['ui']; entiende también el formato anterior
    (v1: mode 'full'|'mini' con geo_full / geo_mini; allí «mini» era lo que ahora es «compacto»)."""
    if not isinstance(ui, dict):
        ui = {}
    if ui.get("v") == 2:
        mode = ui.get("mode") if ui.get("mode") in MODES and ui.get("mode") != "fullscreen" \
            else "normal"
        g = ui.get("geo") if isinstance(ui.get("geo"), dict) else {}
        return mode, {m: g.get(m) for m in MODES}
    mode = "compact" if ui.get("mode") == "mini" else "normal"
    return mode, {"normal": ui.get("geo_full"), "compact": ui.get("geo_mini"), "mini": None}


def make_tray_image(rec=False, size=64):
    """Icono de la bandeja: punto gris (listo) o rojo (grabando) sobre fondo oscuro."""
    from PIL import ImageDraw
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((2, 2, size - 3, size - 3), radius=size // 5, fill=(31, 35, 42, 255),
                        outline=(90, 97, 110, 255), width=2)
    m = size // 4
    d.ellipse((m, m, size - m, size - m), fill=(229, 57, 69, 255) if rec else (190, 196, 206, 255))
    return im


STARTUP_NAME = "cam-ui"
STARTUP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _startup_cmd():
    """Comando para relanzar cam-ui igual que arrancó (mismo Python, mismo archivo), pero con
    pythonw.exe si lo hay al lado, para que no asome una consola en cada inicio de Windows."""
    exe = sys.executable or "python"
    if exe.lower().endswith("python.exe"):
        cand = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.isfile(cand):
            exe = cand
    return '"{0}" "{1}"'.format(exe, APP_FILE)


def startup_get():
    """True si cam-ui está puesto para iniciarse con Windows y, además, apunta a este mismo
    archivo (si se movió o se reinstaló en otra carpeta, cuenta como que no está puesto: al
    activarlo se corrige solo)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY) as k:
            val, _ = winreg.QueryValueEx(k, STARTUP_NAME)
        return val == _startup_cmd()
    except Exception:
        return False


def startup_set(on):
    """Activa o desactiva el inicio con Windows. Devuelve (ok, error)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, STARTUP_NAME, 0, winreg.REG_SZ, _startup_cmd())
            else:
                try:
                    winreg.DeleteValue(k, STARTUP_NAME)
                except FileNotFoundError:
                    pass
        return True, ""
    except Exception as e:
        return False, str(e)


def pip_install(pkg, timeout=240):
    """Instala un paquete con el mismo Python. Devuelve (ok, mensaje)."""
    exe = sys.executable or "python"
    if exe.lower().endswith("pythonw.exe"):
        cand = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.isfile(cand):
            exe = cand
    msg = ""
    for extra in ([], ["--user"]):
        try:
            r = subprocess.run([exe, "-m", "pip", "install", "--disable-pip-version-check"] + extra + [pkg],
                               capture_output=True, text=True, timeout=timeout,
                               creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0:
                return True, ""
            msg = (r.stderr or r.stdout or "").strip()[-400:]
        except Exception as e:
            msg = repr(e)
    return False, msg


def parse_geometry(geo):
    """'1280x790+10+20' -> (w, h, x, y); None si no es una geometría válida."""
    m = GEO_RE.match(geo or "")
    return tuple(int(v) for v in m.groups()) if m else None


def fit_geometry(geo, bounds, minsize=(0, 0), inside=False):
    """Ajusta una geometría guardada a la pantalla actual (puede haber cambiado de monitor):
    nunca más grande que el escritorio y siempre con la barra de título al alcance.
    bounds = (x, y, ancho, alto) del escritorio virtual. Devuelve 'WxH+X+Y' o None."""
    p = parse_geometry(geo)
    if p is None:
        return None
    w, h, x, y = p
    bx, by, bw, bh = bounds
    w = max(minsize[0], min(w, bw))
    h = max(minsize[1], min(h, bh))
    if inside:                              # ventana sin barra de título: entera dentro del escritorio
        x = min(max(x, bx), bx + bw - w)
        y = min(max(y, by), by + bh - h)
    else:
        x = min(max(x, bx - w + 120), bx + bw - 120)
        y = min(max(y, by), by + bh - 80)
    return "{0}x{1}+{2}+{3}".format(w, h, x, y)


def desktop_bounds(root):
    """(x, y, ancho, alto) de todo el escritorio (varios monitores en Windows)."""
    try:
        import ctypes
        gm = ctypes.windll.user32.GetSystemMetrics
        b = (gm(76), gm(77), gm(78), gm(79))
        if b[2] > 0 and b[3] > 0:
            return b
    except Exception:
        pass
    return (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())


# =====================================================================
#  Actualizaciones (mismo sistema que widget-arena: huella sha256, copia de
#  seguridad antes de tocar nada, vuelta atrás y reinicio solo)
# =====================================================================
_UPDATE_ST = {}


def update_state():
    global _UPDATE_ST
    if not _UPDATE_ST:
        try:
            with open(UPDATE_STATE, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            d = {}
        _UPDATE_ST = d if isinstance(d, dict) else {}
    return _UPDATE_ST


def update_state_save():
    try:
        os.makedirs(os.path.dirname(UPDATE_STATE), exist_ok=True)
        tmp = UPDATE_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(update_state(), f, indent=2, ensure_ascii=False)
        os.replace(tmp, UPDATE_STATE)
    except OSError as e:
        log.warning("actualizar: no se pudo guardar el estado: %s", e)


def _pyi_update_module():
    """El motor de actualizaciones es el común de py-installer (pyi_update.py, que el instalador
    deja junto a camui.py y que se actualiza solo con el resto). Una instalación de antes de
    py-installer no lo tiene: la primera vez se baja de la web del proyecto, comprobando su
    huella en update.json, y se guarda junto a camui.py."""
    try:
        import pyi_update
        return pyi_update
    except ImportError:
        pass
    import importlib.util
    import urllib.request
    import ssl
    d = os.path.dirname(APP_FILE)
    dest = os.path.join(d, "pyi_update.py")
    if not os.path.exists(dest):
        def get(url, limit):
            if not url.startswith(UPDATE_BASE):
                raise ValueError("dirección no permitida")
            try:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                ctx = ssl.create_default_context()
            req = urllib.request.Request(url, headers={"User-Agent": "cam-ui", "Cache-Control": "no-cache"})
            with urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx)).open(req, timeout=20) as r:
                if not r.geturl().startswith(UPDATE_BASE):
                    raise ValueError("redirección a otro sitio rechazada")
                data = r.read(limit + 1)
            if len(data) > limit:
                raise ValueError("la respuesta es demasiado grande")
            return data
        info = json.loads(get(UPDATE_BASE + "update.json?t=%d" % int(time.time()), 262144).decode("utf-8"))
        meta = info.get("files", {}).get("pyi_update.py")
        if not meta:
            raise ValueError("la web todavía no publica el actualizador nuevo; inténtalo más tarde")
        data = get(UPDATE_BASE + "pyi_update.py?v=" + str(meta["sha256"])[:12], int(meta["size"]))
        if hashlib.sha256(data).hexdigest() != str(meta["sha256"]).lower():
            raise ValueError("pyi_update.py: lo descargado no coincide con la huella publicada")
        compile(data, "pyi_update.py", "exec")
        with open(dest + ".nuevo", "wb") as f:
            f.write(data)
        os.replace(dest + ".nuevo", dest)
    spec = importlib.util.spec_from_file_location("pyi_update", dest)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["pyi_update"] = mod
    return mod


def _upd():
    """Motor común (pyi_update.Updater) con los datos de cam-ui. Comparte con update_state() el
    mismo diccionario de preferencias (actualizacion.json), así que la ventana de
    «Actualizaciones» y el motor ven siempre lo mismo."""
    u = _pyi_update_module().Updater(APP_FILE, pack=APP_PACK, version=APP_VERSION, base=UPDATE_BASE,
                                     state_path=UPDATE_STATE, backups_dir=UPDATE_BACKUPS,
                                     user_agent="cam-ui", log=log.info)
    u._st = update_state()
    return u


def update_local_info():
    try:
        return _upd().local_info()
    except Exception:
        return {"pack": APP_PACK, "sha256": "", "label": APP_VERSION, "file": APP_FILE}


def _update_get(url, limit, timeout=20):
    """Descarga una dirección de la web del proyecto (y nada más: ni siquiera si hay una
    redirección a otro sitio)."""
    return _upd()._get(url, limit, timeout)


def update_check():
    """Mira la versión publicada. Devuelve {ok, state: newer|same|older|diverged, info, local}
    o {ok: False, error}."""
    try:
        u = _upd()
    except Exception as e:
        return {"ok": False, "error": str(e) or e.__class__.__name__}
    return u.check()


def update_apply(info):
    """Descarga y comprueba la versión publicada (todos sus archivos), guarda una copia de lo
    que cambia y lo sustituye. Devuelve {backup, files}."""
    return _upd().apply(info)


def update_backup_available():
    try:
        return _upd().backup_available()
    except Exception:
        return False


def update_rollback():
    """Vuelve a la copia guardada en la última actualización (y deja la actual como copia, por
    si quieres volver a ella)."""
    return _upd().rollback()


def update_spawn_restart(delay=3):
    """Lanza, aparte, una orden que vuelve a abrir cam-ui pasados unos segundos (da tiempo a
    que este termine de guardar y cerrarse)."""
    cmd = [sys.executable, APP_FILE] + list(sys.argv[1:])
    code = ("import subprocess, sys, time\ntime.sleep({0})\n"
           "subprocess.Popen(sys.argv[1:], close_fds=True{1})").format(
        int(delay), ", creationflags=0x08000008" if os.name == "nt" else ", start_new_session=True")
    kw = {"creationflags": 0x08000008} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen([sys.executable, "-c", code] + cmd, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
    return cmd


class PhoneCamQrDialog:
    """Ventanita flotante, siempre encima, con el QR de un emparejamiento nuevo de «Cámara del
    móvil» (ver CamApp._phonecam_show_pair_qr): aparece sola, al instante, encima de cualquier
    pestaña que haya abierta en ese momento -- antes el QR solo se veía dentro de la pestaña
    «Ajustes», así que si no se estaba ya ahí parecía que no había pasado nada. Se cierra sola en
    cuanto ese móvil se empareja de verdad (CamApp._phonecam_auto_add) o a los
    PHONECAM_PAIR_TIMEOUT segundos si nadie lo lee a tiempo -- en ambos casos por el mismo camino
    de siempre, _phonecam_clear_pair_qr(); también con su propio botón «Cerrar», con Esc, o sin
    más al cerrar la ventana."""

    def __init__(self, parent, photo, url, on_install_qr=None):
        self.alive = True
        self.photo = photo             # referencia viva: sin esto Tk se olvida de la imagen
        self.btn_install_qr = None     # solo existe sin «qrcode» -- ver más abajo
        top = self.top = tk.Toplevel(parent)
        top.title("Cámara del móvil")
        top.configure(bg=PANEL)
        top.resizable(False, False)
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        top.bind("<Destroy>", lambda e: setattr(self, "alive", False) if e.widget is top else None)
        frm = ttk.Frame(top, padding=16)
        frm.pack()
        ttk.Label(frm, text="Un móvil está esperando", font=("Segoe UI", 12, "bold")).pack()
        if photo is not None:
            ttk.Label(frm, image=photo).pack(pady=(10, 10))
        else:
            # sin el paquete «qrcode» no hay imagen que mostrar, pero la dirección en texto
            # sigue valiendo igual (se puede teclear a mano en el móvil, aunque sea incómodo) --
            # si quien llama sabe cómo instalarlo (CamApp._phonecam_offer_qr_install), se ofrece
            # aquí mismo un botón para arreglarlo con un clic, en vez de dejarlo así para siempre
            lbl_url = ttk.Label(frm, text=url, style="Muted.TLabel", wraplength=320,
                                justify="left", cursor="hand2")
            lbl_url.pack(pady=(10, 10))
            lbl_url.bind("<Button-1>", lambda e: webbrowser.open(url))
            if on_install_qr is not None:
                self.btn_install_qr = ttk.Button(
                    frm, text="Instalar «qrcode» para ver el código",
                    command=lambda: on_install_qr(url))
                self.btn_install_qr.pack(pady=(0, 6))
        ttk.Label(frm, text="Apunta con su cámara a este código para añadirlo al mosaico.",
                 style="Muted.TLabel", wraplength=320, justify="left").pack()
        ttk.Button(frm, text="Cerrar", command=self.close).pack(pady=(14, 0))
        try:
            top.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = top.winfo_width(), top.winfo_height()
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
            top.geometry("+{0}+{1}".format(x, y))
        except Exception:
            pass

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.top.destroy()
        except Exception:
            pass


def sync_devs_text(d):
    """(cuántas, qué dice el dibujo) del mapa de aparatos de «Sincronizar» (ver
    CamApp._sync_devs); lo mismo dice la página del móvil (_SYNC_HTML, drawDevs)."""
    rows = (d or {}).get("rows") or []
    n = len(rows)
    k = sum(1 for r in rows if r.get("st") == "ok")
    ph = (d or {}).get("phase")
    if ph == "directo":
        head = "Faltan {0} de {1}".format(n - k, n) if k < n else "Todas listas ✓ ({0})".format(n)
        cap = "• = cuánto va cada una detrás de la primera, ahora mismo (el sonido se mide al final)"
    elif ph == "medido":
        head = "Medidas {0} de {1}".format(k, n) + (" · sin medir: {0}".format(n - k) if k < n else "")
        cap = ("○ = lo que tarda cada una de por sí, respecto al sonido · ● = ahora, con su "
               "retardo: en la misma raya, a la vez. El punto azul (el sonido) se puede "
               "arrastrar." if d.get("sound") is not None else
               "○ = lo que tarda cada una de por sí, respecto a la primera · ● = ahora, con su "
               "retardo")
    else:
        head = "{0} cámara{1} por sincronizar".format(n, "" if n == 1 else "s")
        cap = ""
    return head, cap


class SyncDialog:
    """Ventana de «Sincronizar» (ver CamApp.sync_open): el QR de la claqueta para el móvil, en qué
    paso va, el mapa de aparatos (cuántos faltan y cuánto va cada uno respecto a los demás: ver
    set_devices), el resultado, y «Empezar» / «Deshacer» / «Cerrar»."""

    def __init__(self, parent, photo, url, on_start, on_undo, on_close, on_audio=None,
                 on_av=None):
        self.alive = True
        self.photo = photo
        self._on_close = on_close
        self._on_av = on_av              # el punto azul arrastrado: nuevo «Ajuste A/V» (ms)
        self._drag = None
        top = self.top = tk.Toplevel(parent)
        top.title("Sincronizar sonido y cámaras")
        top.configure(bg=PANEL)
        top.resizable(False, False)
        try:
            top.transient(parent)
        except Exception:
            pass
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        frm = ttk.Frame(top, padding=16)
        frm.pack(fill="both")
        ttk.Label(frm, text="Sincronizar sonido y cámaras",
                  font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        left = ttk.Frame(frm)
        left.grid(row=1, column=0, sticky="n", pady=(10, 0))
        if photo is not None:
            ttk.Label(left, image=photo).pack()
        lbl_url = ttk.Label(left, text=url, style="Muted.TLabel", wraplength=220,
                            justify="left", cursor="hand2")
        lbl_url.pack(pady=(4, 0))
        lbl_url.bind("<Button-1>", lambda e: webbrowser.open(url))
        ttk.Label(frm, justify="left", wraplength=330, text=(
            "1. Abre este código con un móvil (cualquiera: no hace falta que sea una de las "
            "cámaras). Sube su volumen y quita el modo silencio.\n\n"
            "2. Toca «Empezar» en el móvil (o aquí, cuando ya esté abierto).\n\n"
            "3. Cuando empiece a parpadear y pitar (como un código de barras, unas diez veces por "
            "segundo), enséñaselo a cada cámara, 3 o 4 segundos a cada una, y que el micrófono "
            "del PC lo oiga un rato.\n\n"
            "4. Sobre cada cámara del mosaico sale «✓ lista» en cuanto ya está, y «falta» en las "
            "que no; aquí debajo (y en el móvil), cuántas faltan y cuánto va cada una. Con todas, "
            "termina sola (o «Terminar», en el móvil o aquí). Dura como mucho {0} s.\n\n"
            "cam-ui mide cuánto tarda en llegar cada cámara y ajusta solo su «Retardo» y el del "
            "sonido. La prueba no se guarda.".format(int(SYNC_MAX_S)))).grid(
                row=1, column=1, sticky="nw", padx=(16, 0),
                                                    pady=(10, 0))
        self.lbl_state = ttk.Label(frm, text="", wraplength=560, justify="left",
                                   font=("Segoe UI", 10, "bold"))
        self.lbl_state.grid(row=2, column=0, columnspan=2, sticky="w", pady=(14, 0))
        # el mapa: cuántos faltan, y cada aparato en una línea de tiempo (ver set_devices)
        self.cv = tk.Canvas(frm, width=560, height=40, bg=PANEL2, highlightthickness=0)
        self.cv.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self._devs_key = None
        self.devs_head = ""
        self.lbl_res = ttk.Label(frm, text="", wraplength=560, justify="left")
        self.lbl_res.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        bar = ttk.Frame(frm)
        bar.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        ttk.Button(bar, text="Cerrar", command=self.close).pack(side="right")
        self.btn_undo = ttk.Button(bar, text="Deshacer", command=on_undo, state="disabled")
        self.btn_undo.pack(side="right", padx=(0, 6))
        self.btn_start = ttk.Button(bar, text="Empezar", command=on_start, state="disabled",
                                    style="Accent.TButton")
        self.btn_start.pack(side="left")
        self.btn_audio = None
        if on_audio is not None:                 # la ventanita «Sincronía audio ↔ vídeo»
            self.btn_audio = ttk.Button(bar, text="Sonido ↔ vídeo…", command=on_audio)
            self.btn_audio.pack(side="left", padx=(6, 0))
        try:
            top.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = top.winfo_width(), top.winfo_height()
            top.geometry("+{0}+{1}".format(px + max(0, (pw - w) // 2), py + max(0, (ph - h) // 3)))
        except Exception:
            pass

    def set_devices(self, d):
        """Dibuja el mapa (d: ver CamApp._sync_devs): arriba cuántos faltan; debajo, una línea por
        cámara (y el sonido) con ✓ / «falta» / «no se vio» y un punto en una línea de tiempo: lo
        que va cada una respecto a las demás -- en directo, detrás de la primera; medido, respecto
        al sonido."""
        if not self.alive:
            return
        key = json.dumps(d, sort_keys=True)
        if key == self._devs_key or self._drag is not None:   # (no mientras se arrastra)
            return
        self._devs_key = key
        try:
            self._draw_devices(d or {})
        except tk.TclError:
            self.alive = False

    def _draw_devices(self, d):
        c = self.cv
        c.delete("all")
        rows = list(d.get("rows") or [])
        head, cap = sync_devs_text(d)
        self.devs_head = head
        W = int(c.cget("width"))
        f, fb = ("Segoe UI", 9), ("Segoe UI", 10, "bold")
        left = sum(1 for r in rows if r.get("st") != "ok")
        c.create_text(10, 8, anchor="nw", text=head, font=fb,
                      fill=OK_GREEN if rows and not left else (WARN if d.get("phase") == "directo"
                                                               else FG))
        y = 30
        if cap:
            it = c.create_text(10, y, anchor="nw", text=cap, font=f, fill=MUTED, width=W - 20)
            bb = c.bbox(it)
            y = (bb[3] + 4) if bb else y + 18
        snd = d.get("sound")
        lines = [(r.get("n", ""), r.get("st"), r.get("ms"), r.get("now")) for r in rows]
        if snd is not None:
            lines.append(("Sonido", "sonido", snd, d.get("sound_now")))
        vals = [v for l in lines for v in l[2:] if v is not None]
        room = list(vals)
        if d.get("sound_now") is not None:              # sitio para arrastrar el punto azul
            room += [d["sound_now"] - 150, d["sound_now"] + 150]
        lo, hi = min(room + [0]), max(room + [0])
        span = max(100.0, float(hi - lo))
        lo, hi = lo - 0.15 * span, hi + 0.15 * span
        X0, X1 = 250, W - 74
        self._xmap = (lo, hi, X0, X1)

        def xm(ms):
            return X0 + (X1 - X0) * (ms - lo) / float(hi - lo)
        RH = 20
        top = y + 4
        nows = sorted(l[3] for l in lines if l[3] is not None and l[1] == "ok")
        line = nows[len(nows) // 2] if nows else None          # la raya de «a la vez»
        if vals:
            xz = xm(0)
            c.create_line(xz, top - 2, xz, top + RH * len(lines), fill=LINE, dash=(3, 3))
        if line is not None:
            xl = xm(line)
            c.create_line(xl, top - 2, xl, top + RH * len(lines), fill=OK_GREEN, width=2)
        for i, (name, st, ms, now) in enumerate(lines):
            yy = top + i * RH + RH / 2
            short = name if len(name) <= 26 else name[:25] + "…"
            c.create_text(10, yy, anchor="w", text=short, font=f,
                          fill=ACC if st == "sonido" else FG)
            mark, col = {"ok": ("✓", OK_GREEN), "falta": ("falta", WARN),
                         "no": ("no se vio", MUTED), "sonido": ("", ACC)}.get(st, ("", MUTED))
            c.create_text(X0 - 12, yy, anchor="e", text=mark, fill=col,
                          font=("Segoe UI", 11, "bold") if st == "ok" else f)
            c.create_line(X0, yy, X1, yy, fill=LINE)
            if ms is None:
                continue
            if now is None:                                    # (en directo: un punto)
                x = xm(ms)
                c.create_oval(x - 5, yy - 5, x + 5, yy + 5, fill=col, outline="")
                c.create_text(X1 + 8, yy, anchor="w", font=f, fill=col,
                              text="{0:+d} ms".format(int(round(ms))))
                continue
            x, xn = xm(ms), xm(now)                            # de por sí → ahora
            if abs(xn - x) > 6:
                c.create_line(x, yy, xn, yy, fill=col, width=2, arrow="last", arrowshape=(6, 7, 3))
            c.create_oval(x - 4, yy - 4, x + 4, yy + 4, outline=col, width=2, fill=PANEL2)
            if st == "sonido":
                c.create_oval(xn - 7, yy - 7, xn + 7, yy + 7, fill=col, outline=FG, width=1,
                              tags=("snd",))
                diff = now - line if line is not None else 0
                c.create_text(X1 + 8, yy, anchor="w", font=f, fill=col, tags=("sndtxt",),
                              text=self._snd_text(diff))
                self._snd = (yy, now, line)
            else:
                c.create_oval(xn - 5, yy - 5, xn + 5, yy + 5, fill=col, outline="")
                c.create_text(X1 + 8, yy, anchor="w", font=f, fill=col,
                              text="{0:+d} ms".format(int(round(ms))))
        if self._on_av is not None and c.find_withtag("snd"):
            c.tag_bind("snd", "<ButtonPress-1>", self._drag_start)
            c.tag_bind("snd", "<B1-Motion>", self._drag_move)
            c.tag_bind("snd", "<ButtonRelease-1>", self._drag_end)
            c.tag_bind("snd", "<Enter>", lambda e: c.config(cursor="sb_h_double_arrow"))
            c.tag_bind("snd", "<Leave>", lambda e: c.config(cursor=""))
        y = top + RH * len(lines) + 6
        if not lines:
            c.create_text(10, y, anchor="nw", text="(sin cámaras en el mosaico)", font=f,
                          fill=MUTED)
            y += 18
        c.config(height=int(y + 4))

    @staticmethod
    def _snd_text(diff):
        diff = int(round(diff))
        if abs(diff) < 3:
            return "a la vez"
        return "{0:+d} ms ({1})".format(diff, "más tarde" if diff > 0 else "antes")

    # el punto azul: arrastrarlo mueve el sonido respecto a la imagen («Ajuste A/V»); se aplica
    # al soltar (cada cambio reinicia la vista previa)
    def _ms_at(self, x):
        lo, hi, X0, X1 = self._xmap
        return lo + (hi - lo) * (min(max(x, X0), X1) - X0) / float(X1 - X0)

    def _drag_start(self, e):
        if getattr(self, "_snd", None) is None:
            return
        self._drag = {"x0": e.x, "now0": self._snd[1], "now": self._snd[1]}

    def _drag_move(self, e):
        dr = self._drag
        if dr is None:
            return
        yy, _now, line = self._snd
        ms = dr["now0"] + int(round((self._ms_at(e.x) - dr["now0"]) / 5.0)) * 5   # de 5 en 5 ms
        dr["now"] = ms
        c = self.cv
        x = min(max(e.x, self._xmap[2]), self._xmap[3])
        c.coords("snd", x - 7, yy - 7, x + 7, yy + 7)
        c.itemconfig("sndtxt", text=self._snd_text(ms - (line if line is not None else 0)))

    def _drag_end(self, e):
        dr, self._drag = self._drag, None
        if dr is None:
            return
        self._devs_key = None                          # que se vuelva a dibujar
        if dr["now"] != dr["now0"] and self._on_av is not None:
            self._on_av(dr["now"] - dr["now0"])

    def update(self, state, result=None, can_start=False, can_undo=False, start_text="Empezar"):
        if not self.alive:
            return
        try:
            if str(self.btn_start.cget("text")) != start_text:
                self.btn_start.config(text=start_text)
            if self.lbl_state.cget("text") != state:
                self.lbl_state.config(text=state)
            if result is not None and self.lbl_res.cget("text") != result:
                self.lbl_res.config(text=result)
            self.btn_start.state(["!disabled"] if can_start else ["disabled"])
            self.btn_undo.state(["!disabled"] if can_undo else ["disabled"])
        except tk.TclError:
            self.alive = False

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.top.destroy()
        except Exception:
            pass
        if self._on_close is not None:
            self._on_close()


class SliderBox(ttk.Entry):
    """La casilla con el valor de un deslizador (pack 60): se puede escribir el número (Intro, o
    al salir de ella; vale «125», «125 %», «+15», «-7,5»), y la rueda del ratón encima también
    lo mueve. Entiende config(text=...) como la etiqueta a la que sustituye (sin pisar lo que se
    está escribiendo). El valor va a la variable que tenga el deslizador en ese momento (la de la
    cámara elegida)."""

    def __init__(self, parent, scale, lo, hi, width=6, follow=None, fmt="{0:.0f}"):
        self._sv = tk.StringVar()
        ttk.Entry.__init__(self, parent, textvariable=self._sv, width=width, justify="right")
        self._scale, self._lo, self._hi, self._shown = scale, lo, hi, ""
        self._dirty = False             # solo se aplica lo que se ha escrito (no lo enseñado)
        self._own = False
        self._sv.trace_add("write", lambda *_a: None if self._own else setattr(self, "_dirty", True))
        for k in ("<Return>", "<KP_Enter>", "<FocusOut>"):
            self.bind(k, self._apply)
        self.bind("<Escape>", lambda e: (self._show(), "break")[1])
        if follow is not None:
            show = lambda *_a: self.configure(text=fmt.format(_getf(follow)))     # noqa: E731
            follow.trace_add("write", show)
            show()

    def configure(self, cnf=None, **kw):
        if "text" in kw:
            self._shown = kw.pop("text")
            if not self._dirty:            # (si se está escribiendo, no se pisa)
                self._show()
        if cnf or kw:
            return ttk.Entry.configure(self, cnf, **kw)
    config = configure

    def _show(self):
        self._own = True
        try:
            self._sv.set(self._shown)
        finally:
            self._own = False
        self._dirty = False

    def _apply(self, _e=None):
        if not self._dirty:
            self._show()
            return
        txt = self._sv.get().strip().replace("%", "").replace(",", ".").replace("+", "").strip()
        self._dirty = False
        if self._scale.instate(["disabled"]) or not txt:
            self._show()
            return
        try:
            v = float(txt)
        except ValueError:
            self._show()
            return
        v = max(float(self._lo), min(float(self._hi), v))
        self._scale.setvar(str(self._scale.cget("variable")), v)
        self._show()


def slider_controls(scale, lo, hi, step=1.0, box=None):
    """Rueda del ratón y teclado para un deslizador (pack 60): la rueda encima (de él o de su
    casilla) lo mueve un paso por golpe (con Mayúsculas, cinco); con el foco (al hacer clic en
    él), las flechas un paso, RePág/AvPág diez. Sin que la rueda mueva además la pestaña."""
    def bump(n):
        if scale.instate(["disabled"]):
            return "break"
        name = str(scale.cget("variable"))
        try:
            v = float(scale.getvar(name))
        except (tk.TclError, ValueError, TypeError):
            v = float(scale.get())
        scale.setvar(name, max(float(lo), min(float(hi), v + n * step)))
        return "break"

    def wheel(e):
        d = getattr(e, "delta", 0) or (120 if getattr(e, "num", 0) == 4 else -120)
        return bump((1 if d > 0 else -1) * (5 if (e.state & 0x0001) else 1))
    for w in (scale,) + ((box,) if box is not None else ()):
        w.bind("<MouseWheel>", wheel)
        w.bind("<Button-4>", wheel)
        w.bind("<Button-5>", wheel)
    scale.configure(takefocus=1)
    scale.bind("<ButtonPress-1>", lambda e: scale.focus_set(), add="+")
    for key, n in (("<Left>", -1), ("<Down>", -1), ("<Right>", 1), ("<Up>", 1),
                   ("<Prior>", 10), ("<Next>", -10)):
        scale.bind(key, lambda e, n=n: bump(n * (5 if (e.state & 0x0001) else 1)))


DRIVER_LIVE_WAIT_S = 1.5   # si el ffmpeg del cuadro del driver sigue vivo esto, el cuadro está fuera


def driver_dialog_cmd(ffmpeg, spec):
    """ffmpeg que enseña el cuadro de propiedades de una cámara DirectShow (y luego intenta
    sacar una imagen, que con la cámara en uso falla: da igual, ya se ha cerrado el cuadro)."""
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "dshow",
            "-show_video_device_dialog", "true", "-i", "video=" + spec,
            "-frames:v", "1", "-f", "null", "-"]


def driver_dialog_was_shown(err, elapsed):
    """¿Llegó a enseñar el cuadro un ffmpeg de driver_dialog_cmd que ya terminó? ffmpeg lo
    enseña tras abrir la cámara para mirar sus ajustes y antes de pedirle imagen: si falla
    después (cámara en uso: «Could not run graph», «connect pins»), el cuadro sí salió; si falla
    antes (no la encuentra, no se deja abrir) o sale enseguida sin decir nada, no."""
    e = (err or "").lower()
    if any(k in e for k in ("bindtoobject", "could not find", "could not enumerate",
                            "could not create", "could not add device")):
        return False
    if any(k in e for k in ("run graph", "connect pins", "already in use")):
        return True
    return elapsed >= DRIVER_LIVE_WAIT_S


def _center_over(top, ref):
    """Coloca la ventana top centrada sobre ref (otra ventana), un poco hacia arriba."""
    try:
        top.update_idletasks()
        px, py = ref.winfo_rootx(), ref.winfo_rooty()
        pw, ph = ref.winfo_width(), ref.winfo_height()
        w, h = top.winfo_width(), top.winfo_height()
        top.geometry("+{0}+{1}".format(px + max(0, (pw - w) // 2), py + max(0, (ph - h) // 3)))
    except Exception:
        pass


def _place_beside(top, ref):
    """Coloca top al lado de ref (a la derecha; si no cabe, a la izquierda; si tampoco, pegada
    al borde derecho de la pantalla): para no tapar el QR de «Sincronizar» (a su izquierda)."""
    try:
        top.update_idletasks()
        ref.update_idletasks()
        w = top.winfo_width()
        rx, ry, rw = ref.winfo_rootx(), ref.winfo_rooty(), ref.winfo_width()
        sw = top.winfo_screenwidth()
        if rx + rw + 8 + w <= sw:
            x = rx + rw + 8
        elif rx - 8 - w >= 0:
            x = rx - 8 - w
        else:
            x = max(0, sw - w)
        top.geometry("+{0}+{1}".format(x, max(0, ry)))
        top.update_idletasks()                   # ya, antes de traerla delante (lift)
    except Exception:
        pass


class CamColorDialog:
    """Ventanita «Color de «cámara»» (clic derecho en su casilla → «Color…»): los mismos
    deslizadores que la pestaña «Color», atados a esa cámara aunque esté elegida otra, para
    poder tocarlos también en pantalla completa (encima de todo). Los cambios se ven al
    instante, también grabando (como en la pestaña)."""

    def __init__(self, parent, lab, cs, on_copy=None, on_driver=None, on_close=None,
                 topmost=False):
        self.alive = True
        self.lab = lab
        self._on_close = on_close
        top = self.top = tk.Toplevel(parent)
        top.title("Color de «{0}»".format(lab))
        top.configure(bg=PANEL)
        top.resizable(False, False)
        try:
            top.transient(parent)
            if topmost:
                top.attributes("-topmost", True)
        except Exception:
            pass
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        frm = ttk.Frame(top, padding=12)
        frm.pack(fill="both")
        ttk.Label(frm, text="Color de «{0}»".format(lab[:40]),
                  font=("Segoe UI", 11, "bold")).grid(row=0, column=0, columnspan=3, sticky="w",
                                                     pady=(0, 6))
        self.sc, self.lbl = {}, {}
        for r, (key, txt) in enumerate(COLOR_LABELS, start=1):
            ttk.Label(frm, text=txt, width=11).grid(row=r, column=0, sticky="w", pady=2)
            sc = ttk.Scale(frm, from_=-100, to=100, orient="horizontal", length=220,
                           variable=cs.color[key])
            sc.grid(row=r, column=1, sticky="ew", padx=4)
            sc.bind("<Double-Button-1>", lambda e, k=key: cs.color[k].set(0.0))
            lb = SliderBox(frm, sc, -100, 100, width=5)
            lb.grid(row=r, column=2, sticky="e")
            slider_controls(sc, -100, 100, 1, box=lb)
            self.sc[key], self.lbl[key] = sc, lb
        self._cs = cs
        self._traces = [(cs.color[k], cs.color[k].trace_add("write", lambda *_a: self._labels()))
                        for k in COLOR_KEYS]
        self._labels()
        ttk.Label(frm, style="Muted.TLabel", wraplength=330, justify="left",
                  text="Doble clic en un deslizador = valor inicial. Rueda del ratón o flechas para "
                       "moverlo, o escribe el número en su casilla."
                  ).grid(row=len(COLOR_LABELS) + 1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        bar = ttk.Frame(frm)
        bar.grid(row=len(COLOR_LABELS) + 2, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        ttk.Button(bar, text="Restablecer", command=cs.reset_color).pack(side="left")
        if on_copy is not None:
            ttk.Button(bar, text="Copiar a todas", command=on_copy).pack(side="left", padx=6)
        self.btn_driver = None
        if on_driver is not None:
            self.btn_driver = ttk.Button(bar, text="Driver…", command=on_driver)
            self.btn_driver.pack(side="left")
        ttk.Button(bar, text="Cerrar", command=self.close).pack(side="right")
        _center_over(top, parent)

    def _labels(self):
        if not self.alive:
            return
        try:
            for k, lb in self.lbl.items():
                lb.config(text="{0:+.0f}".format(_getf(self._cs.color[k])))
        except tk.TclError:
            pass

    def lift(self):
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
        except tk.TclError:
            self.alive = False

    def close(self):
        if not self.alive:
            return
        self.alive = False
        for var, tid in self._traces:
            try:
                var.trace_remove("write", tid)
            except Exception:
                pass
        try:
            self.top.destroy()
        except Exception:
            pass
        if self._on_close is not None:
            self._on_close()


class AvSyncDialog:
    """Ventanita «Sincronía audio ↔ vídeo» (pack 58): el «Ajuste A/V», el «Búfer audio» y el
    botón «Sincronizar…». Se abre desde la pestaña «Audio» y desde la ventana de «Sincronizar»
    (ver CamApp.avsync_open), así que desde cualquiera de las dos se llega a la otra. Los
    números son las mismas variables de siempre: lo que pone «Sincronizar» se ve aquí al momento,
    y lo que se toque aquí se aplica igual que antes en la pestaña."""

    def __init__(self, parent, v_avoff, v_abuf, on_sync, on_close=None, near=None):
        self.alive = True
        self._on_close = on_close
        top = self.top = tk.Toplevel(parent)
        top.title("Sincronía audio ↔ vídeo")
        top.configure(bg=PANEL)
        top.resizable(False, False)
        try:
            top.transient(parent)
        except Exception:
            pass
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        frm = ttk.Frame(top, padding=14)
        frm.pack(fill="both")
        ttk.Label(frm, text="Sincronía audio ↔ vídeo", font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(frm, text="Ajuste A/V ms").grid(row=1, column=0, sticky="w", pady=4)
        self.sp_av = ttk.Spinbox(frm, from_=-SYNC_LIMIT_MS, to=SYNC_LIMIT_MS, increment=10,
                                 width=6, textvariable=v_avoff)
        self.sp_av.grid(row=1, column=1, sticky="w", padx=(6, 0))
        ttk.Label(frm, style="Muted.TLabel", justify="left", wraplength=250,
                  text="+ = el sonido se oye más tarde. Lo pone solo «Sincronizar» (con un "
                       "móvil que hace de claqueta), junto con el «Retardo» de cada cámara."
                  ).grid(row=1, column=2, rowspan=2, padx=(10, 0), pady=4, sticky="w")
        ttk.Label(frm, text="Búfer audio ms").grid(row=2, column=0, sticky="w", pady=4)
        self.sp_buf = ttk.Spinbox(frm, from_=0, to=500, increment=10, width=6,
                                  textvariable=v_abuf)
        self.sp_buf.grid(row=2, column=1, sticky="w", padx=(6, 0))
        ttk.Label(frm, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Menos búfer = menos retardo. Pon 0 si un micro da error al abrirse."
                  ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(2, 4))
        bar = ttk.Frame(frm)
        bar.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.btn_sync = ttk.Button(bar, text="⏱  Sincronizar…", command=on_sync)
        self.btn_sync.pack(side="left")
        ttk.Button(bar, text="Cerrar", command=self.close).pack(side="right")
        if near is not None:
            _place_beside(top, near)
        else:
            _center_over(top, parent)

    def lift(self):
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
        except tk.TclError:
            self.alive = False

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.top.destroy()
        except Exception:
            pass
        if self._on_close is not None:
            self._on_close()


class PhoneCamCertDialog:
    """Ventanita flotante con el QR (o la dirección, si falta «qrcode») para instalar en un
    iPhone/iPad el certificado de confianza de cam-ui (ver CamApp._phonecam_show_cert_dialog).
    Solo hace falta en iOS/iPadOS: WebKit no deja usar la cámara (getUserMedia) a través de un
    certificado autofirmado normal, por mucho que ya se haya aceptado el aviso de «conexión no
    privada» -- eso basta para ver la página, pero no para la cámara (caso real, reportado por
    un usuario: la página cargaba bien, pero la cámara fallaba sin pedir permiso siquiera).
    Android/Chrome no tiene esa restricción, así que ahí no hace falta nada de esto."""

    def __init__(self, parent, photo, url, on_install_qr=None):
        self.alive = True
        self.photo = photo
        self.btn_install_qr = None
        top = self.top = tk.Toplevel(parent)
        top.title("Certificado para iPhone/iPad")
        top.configure(bg=PANEL)
        top.resizable(False, False)
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        top.bind("<Destroy>", lambda e: setattr(self, "alive", False) if e.widget is top else None)
        frm = ttk.Frame(top, padding=16)
        frm.pack()
        ttk.Label(frm, text="Solo hace falta en iPhone/iPad",
                 font=("Segoe UI", 12, "bold")).pack()
        if photo is not None:
            ttk.Label(frm, image=photo).pack(pady=(10, 10))
        else:
            # sin el paquete «qrcode» no hay imagen que mostrar, pero la dirección en texto
            # sigue valiendo igual (se puede teclear a mano), y aquí mismo se ofrece instalarlo
            lbl_url = ttk.Label(frm, text=url, style="Muted.TLabel", wraplength=320,
                                justify="left", cursor="hand2")
            lbl_url.pack(pady=(10, 10))
            lbl_url.bind("<Button-1>", lambda e: webbrowser.open(url))
            if on_install_qr is not None:
                self.btn_install_qr = ttk.Button(
                    frm, text="Instalar «qrcode» para ver el código",
                    command=lambda: on_install_qr(url))
                self.btn_install_qr.pack(pady=(0, 6))
        ttk.Label(frm, style="Muted.TLabel", wraplength=320, justify="left",
                 text="En Android no hace falta nada de esto (con «Avanzado → Continuar» en el "
                      "aviso del navegador ya funciona). En iPhone/iPad: apunta con la Cámara a "
                      "este código y abre la página en Safari (Chrome u otro navegador solo "
                      "descargan un archivo que no sirve; si se te abre en otro, la página te "
                      "dice qué escribir en Safari). Solo hay que hacerlo una vez."
                 ).pack(pady=(4, 0))
        ttk.Button(frm, text="Cerrar", command=self.close).pack(pady=(14, 0))
        try:
            top.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = top.winfo_width(), top.winfo_height()
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
            top.geometry("+{0}+{1}".format(x, y))
        except Exception:
            pass

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.top.destroy()
        except Exception:
            pass


class PhoneCamDevicesDialog:
    """«Administrar dispositivos móviles»: los móviles que ya se emparejaron antes con este cam-ui
    y que, por eso, entran solos la próxima vez que abran «/add» en este mismo PC, sin tener que
    leer otra vez ningún QR (ver el comentario junto a PHONECAM_DEVICES_FILE y
    PhoneCamHub.add_device/known_device), con su tipo y su última conexión. Desde aquí se puede
    renombrar cualquiera (es el nombre que llevará su cámara la próxima vez que se conecte) u
    «olvidarlo» -- a partir de ahí, ese móvil tendrá que volver a emparejarse con el QR de
    siempre, igual que si fuera nuevo."""

    def __init__(self, parent, hub):
        self.alive = True
        self.hub = hub
        self._secrets = []
        top = self.top = tk.Toplevel(parent)
        top.title("Administrar dispositivos móviles")
        top.configure(bg=PANEL)
        top.geometry("520x340")
        top.minsize(360, 240)
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.bind("<Escape>", lambda e: self.close())
        frm = ttk.Frame(top, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, style="Muted.TLabel", wraplength=400, justify="left",
                  text="Estos móviles entran solos al abrir «/add» en este PC, sin volver a "
                       "leer ningún código QR. El nombre es el que llevará su cámara la próxima "
                       "vez que se conecte."
                  ).pack(anchor="w", pady=(0, 8))
        listfrm = ttk.Frame(frm)
        listfrm.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(listfrm, exportselection=False)
        sb = ttk.Scrollbar(listfrm, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(10, 0))
        self.btn_rename = ttk.Button(btns, text="Renombrar…", command=self._rename_selected)
        self.btn_rename.pack(side="left")
        self.btn_forget = ttk.Button(btns, text="Olvidar", command=self._forget_selected)
        self.btn_forget.pack(side="left", padx=(6, 0))
        self.listbox.bind("<Double-Button-1>", lambda e: self._rename_selected())
        ttk.Button(btns, text="Cerrar", command=self.close).pack(side="right")
        self._reload()

    def _reload(self):
        self.listbox.delete(0, "end")
        self._secrets = []
        for secret, info in self.hub.list_devices():
            info = info if isinstance(info, dict) else {}
            self.listbox.insert("end", self.describe(info))
            self._secrets.append(secret)
        if not self._secrets:
            self.listbox.insert("end", "(ninguno todavía)")

    @staticmethod
    def describe(info):
        """«iPad de Ana  (iPad) · última conexión 16/11/2026 14:27 · desde 15/11/2026»."""
        def fmt(t, f):
            try:
                return datetime.datetime.fromtimestamp(t).strftime(f) if t else ""
            except Exception:
                return ""
        name = info.get("name") or "Móvil"
        auto = info.get("auto") or ""
        txt = name + ("  ({0})".format(auto) if auto and auto != name else "")
        last = fmt(info.get("last"), "%d/%m/%Y %H:%M")
        added = fmt(info.get("added"), "%d/%m/%Y")
        if last:
            txt += "   · última conexión {0}".format(last)
        if added:
            txt += "   · desde {0}".format(added)
        return txt

    def _rename_selected(self):
        sel = self.listbox.curselection()
        if not sel or not self._secrets or sel[0] >= len(self._secrets):
            return
        secret = self._secrets[sel[0]]
        info = self.hub.known_device(secret) or {}
        new = self._ask_name(info.get("name") or "")
        if new and self.hub.rename_device(secret, new):
            self._reload()
            self.listbox.selection_set(sel[0])

    def _ask_name(self, current):
        """(aparte para poder probarlo sin teclado) el nombre nuevo, o None si se cancela."""
        from tkinter import simpledialog
        return simpledialog.askstring("Renombrar", "Nombre del móvil:", initialvalue=current,
                                      parent=self.top)

    def _forget_selected(self):
        sel = self.listbox.curselection()
        if not sel or not self._secrets or sel[0] >= len(self._secrets):
            return
        self.hub.forget_device(self._secrets[sel[0]])
        self._reload()

    def close(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self.top.destroy()
        except Exception:
            pass


class KeepAwake:
    """Mientras cam-ui está trabajando (vista previa y lo que cuelga de ella: grabación, «En la
    red», cámara virtual), le pide a Windows que no suspenda el equipo por inactividad. Bloquear
    la sesión (Win+L) no para nada por sí solo -- los programas de escritorio siguen corriendo --,
    pero sin esto, al rato de no tocar el PC, Windows lo suspende (o, en portátiles con «Modern
    Standby», al apagarse la pantalla congela los programas de escritorio) y con él las cámaras,
    la grabación y lo que se está sirviendo por la red. La pantalla sí puede apagarse.

    Es una «petición de energía» con nombre (PowerCreateRequest/PowerSetRequest: «powercfg
    /requests» la muestra con su motivo), como la de OBS; si no se pudiera crear, la clásica
    SetThreadExecutionState (que vale igual, solo que sin motivo visible: por eso set() se llama
    siempre desde el hilo de Tk, que vive todo el programa). Lo que Windows NO deja impedir: que
    el usuario lo suspenda a propósito (tapa, botón de encendido, Inicio → Suspender), ni, con
    «Modern Standby» y a batería, que la suspensión llegue 5 minutos después del plazo normal."""
    REASON = "cam-ui: vista previa, grabación o salida en red en marcha"
    SYSTEM, EXECUTION = 1, 3          # PowerRequestSystemRequired, PowerRequestExecutionRequired
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self, api=None):
        self.on = False
        self.how = ""                 # "request" | "execstate" | "" (fuera de Windows o sin poder)
        self._api = api
        self._h = None
        self._reason = None

    def _kernel32(self):
        if self._api is None and sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _Detailed(ctypes.Structure):
                _fields_ = [("LocalizedReasonModule", wintypes.HMODULE),
                            ("LocalizedReasonId", wintypes.ULONG),
                            ("ReasonStringCount", wintypes.ULONG),
                            ("ReasonStrings", ctypes.POINTER(wintypes.LPWSTR))]

            class _Reason(ctypes.Union):
                _fields_ = [("Detailed", _Detailed), ("SimpleReasonString", wintypes.LPWSTR)]

            class _ReasonContext(ctypes.Structure):
                _fields_ = [("Version", wintypes.ULONG), ("Flags", wintypes.DWORD),
                            ("Reason", _Reason)]

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.PowerCreateRequest.restype = wintypes.HANDLE
            k.PowerCreateRequest.argtypes = [ctypes.POINTER(_ReasonContext)]
            for f in (k.PowerSetRequest, k.PowerClearRequest):
                f.restype, f.argtypes = wintypes.BOOL, [wintypes.HANDLE, ctypes.c_int]
            k.CloseHandle.restype, k.CloseHandle.argtypes = wintypes.BOOL, [wintypes.HANDLE]
            k.SetThreadExecutionState.restype = ctypes.c_uint32
            k.SetThreadExecutionState.argtypes = [ctypes.c_uint32]

            def make_reason(text):
                rc = _ReasonContext()
                rc.Version, rc.Flags = 0, 1      # POWER_REQUEST_CONTEXT_VERSION, _SIMPLE_STRING
                buf = ctypes.create_unicode_buffer(text)
                rc.Reason.SimpleReasonString = ctypes.cast(buf, wintypes.LPWSTR)
                return (rc, buf), ctypes.byref(rc)
            k.camui_make_reason = make_reason
            k.camui_invalid = ctypes.c_void_p(-1).value
            self._api = k
        return self._api

    def set(self, want):
        want = bool(want)
        if want == self.on:
            return
        k = self._kernel32()
        if k is None:
            self.on = want                # fuera de Windows: nada que pedir
            return
        try:
            if want:
                if self._h is None and self.how != "execstate":
                    keep, ref = k.camui_make_reason(self.REASON)
                    h = k.PowerCreateRequest(ref)
                    if h and h != k.camui_invalid:
                        self._h, self._reason = h, keep
                if self._h is not None:
                    ok = k.PowerSetRequest(self._h, self.SYSTEM)
                    k.PowerSetRequest(self._h, self.EXECUTION)    # (Windows 8+; si no, da igual)
                    self.how = "request" if ok else ""
                if self.how != "request":
                    ok = k.SetThreadExecutionState(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED)
                    self.how = "execstate" if ok else ""
                if self.how:
                    log.info("el equipo no se suspenderá mientras cam-ui esté en marcha (%s)", self.how)
                else:
                    log.warning("no se pudo pedir a Windows que no suspenda el equipo")
            else:
                if self._h is not None:
                    k.PowerClearRequest(self._h, self.SYSTEM)
                    k.PowerClearRequest(self._h, self.EXECUTION)
                if self.how == "execstate":
                    k.SetThreadExecutionState(self.ES_CONTINUOUS)
                    self.how = ""
                log.info("el equipo ya puede suspenderse (cam-ui sin nada en marcha)")
        except Exception:
            log.exception("petición de energía (no suspender)")
        self.on = want

    def close(self):
        self.set(False)
        if self._h is not None:
            try:
                self._api.CloseHandle(self._h)
            except Exception:
                pass
            self._h = self._reason = None


def hub_from_cfg(c):
    """¿Motor nuevo (CamHub)? Por defecto, sí, desde el pack 45. Hasta entonces era opcional y
    venía desmarcado, así que un "hub": false guardado casi siempre es solo aquel valor de serie:
    se ignora UNA vez (config sin "hub_v") y desde ahí se respeta lo que se elija."""
    hub_v = c.get("hub_v", 0)
    if not isinstance(hub_v, int) or hub_v < 2:
        return True
    return bool(c.get("hub", True))


def _tile_changes(frame, tiles, W, sig):
    """Índices de las casillas del mosaico cuyo contenido cambió respecto al fotograma anterior
    (sig: la firma de cada una, se actualiza aquí). Con el motor de siempre no se sabe a cuántos
    fps llega de verdad cada cámara local o de red (ffmpeg solo dice lo que anuncia): se cuenta
    cuántas veces por segundo cambia lo que se ve en cada casilla -- una rejilla de ~64×64
    puntos (con menos, algo pequeño que se mueve podía caer entre dos y no contarse)."""
    h, w = frame.shape[:2]
    sc = w / float(W)
    out = []
    for i, (tx, ty, tw, th) in enumerate(tiles):
        if i >= len(sig):
            break
        x0, y0, x1, y1 = int(tx * sc), int(ty * sc), int((tx + tw) * sc), int((ty + th) * sc)
        # sin los bordes: al reducir el mosaico a la vista previa, los píxeles de la junta
        # mezclan los de la casilla de al lado, y una cámara parada junto a otra que se mueve
        # salía con los fps de su vecina (comprobado: «~20» con la de red cortada y congelada)
        mx, my = max(3, (x1 - x0) // 16), max(3, (y1 - y0) // 16)
        x0, y0, x1, y1 = x0 + mx, y0 + my, x1 - mx, y1 - my
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        s = hash(frame[y0:y1:max(1, (y1 - y0) // 64), x0:x1:max(1, (x1 - x0) // 64)].tobytes())
        if s != sig[i]:
            sig[i] = s
            out.append(i)
    return out


def _fit_text(font, text, maxw):
    """El texto, recortado con «…» si no cabe en maxw píxeles con esa fuente."""
    if font.measure(text) <= maxw:
        return text
    while text and font.measure(text + "…") > maxw:
        text = text[:-1]
    return text + "…" if text else ""


class CamApp:
    def __init__(self, root):
        self.root = root
        self._wd_t = 0.0
        self._sel_guard = False
        self.paused = False
        self._arm_watchdog(force=True)
        log.info("init: inicio")
        root.report_callback_exception = self._cb_exception
        root.title("CamWin32 · cámaras / multivista")
        root.configure(bg=BG)
        root.minsize(*MIN_FULL)
        self.eng = FFmpegEngine()
        self.vdevs, self.adevs = [], []
        self.vdev, self.adev = {}, {}
        self.cams = {}
        self.order = []
        self.sel = None
        self.previewing = False
        self._stuck_warned = False     # ver _on_stuck: ffmpeg vivo pero sin entregar ni un fotograma
        self.recording = False
        self.busy = False
        self.rec_path = None
        self.rec_final = None
        self.rec_clock0 = None
        self._loading = True
        self._bgq = deque()
        self._gen = 0                  # el botón de pánico invalida los trabajos de fondo en curso
        self._restart_job = None
        self._drag_src = None
        self._tkimg = None
        self._slow_warned = set()
        self._shape_warned = set()      # cambian de forma grabando: avisadas (ver _check_sources)
        self._rec_parts = []            # trozos de la grabación en curso (ver _rec_resegment)
        self._rec_canvas = None         # grabando en trozos: el tamaño de vídeo no cambia
        self._flip_t = {}               # cámara girada grabando: desde cuándo
        self._reseg_t = 0.0
        self._sync = None               # «Sincronizar» en curso (ver sync_open)
        self._sync_dlg = None
        self._avsync_dlg = None          # ventanita «Sincronía audio ↔ vídeo» (ver avsync_open)
        self._sync_map = None            # el mapa de la última medida (ver _sync_devs)
        self._sync_map_base = 0.0
        self._sync_prev = None          # (retardos, ajuste A/V) de antes, para «Deshacer»
        self._sync_result = ""
        self._sync_ui_t = 0.0
        self._ph_visible = True
        self._info_txt = None
        self._last_fc = -1
        self._last_size = (0, 0)
        self._meter = [-90.0, -90.0]
        self._peak = [-90.0, -90.0]
        self._peak_t = [0.0, 0.0]
        self.editing = None            # etiqueta de la cámara cuyo encuadre se edita sobre la imagen
        self._edit_drag = None
        self._pv_drag = None             # arrastrar una casilla de la vista previa sobre otra
        self._color_dlg = None           # ventanita de color de una cámara (CamColorDialog)
        self._ov_btn = None
        self._img_rect = None
        self._run_labels = []          # cámaras que hay en el ffmpeg en marcha (en orden)
        self._run_plan = None          # su plan (specs, «sin señal»...): rótulos de la vista previa
        self._tinfo = []               # (nombre, detalle, ¿aviso?) por casilla (ver _tile_infos)
        self._tinfo_t = 0.0
        self._tinfo_font = None
        self._net_probe_t = 0.0        # cámaras de red «sin señal»: última prueba (ver _net_watch)
        self._net_probing = False
        self._net_wait, self._net_plan = NET_RETRY_SECONDS, None
        self._net_back = deque()       # (plan, [nombres que vuelven a responder]) desde el hilo
        self._run_color = {}
        self._color_jobs = {}
        self._pickers = []
        self._live = set()             # widgets que siguen activos mientras se graba (color)
        self._about = None
        self._cb = {"change": self._on_change, "frame": self._on_frame, "color": self._on_color,
                    "feat": self._on_feat}
        self._cfg = self._read_config()
        # memoria de colocación (ver LAYOUT_MEMORY_MAX): ajustes de cada cámara, conectada o no, y
        # la colocación de cada combinación de cámaras; _layout_set: la combinación ya colocada
        cm = self._cfg.get("cams")
        self._cam_mem = dict((k, v) for k, v in cm.items() if isinstance(v, dict)) \
            if isinstance(cm, dict) else {}
        self._layouts = read_layouts(self._cfg.get("layouts"))
        self._layout_set = None
        nc = self._cfg.get("net_cams")
        self.net_cams = dict((lab, d) for lab, d in nc.items()
                              if isinstance(d, dict) and d.get("spec")) if isinstance(nc, dict) else {}
        ui = self._cfg.get("ui")
        self.mode, self._geo = read_ui_cfg(ui)               # modo con el que se cerró la última vez
        self._fs_prev = self.mode if self.mode != "fullscreen" else "normal"   # al salir de pantalla completa
        ui = ui if isinstance(ui, dict) else {}
        self._pinned = bool(ui.get("pinned", False))         # «siempre encima» (solo en compacto)
        self._tray_asked = bool(ui.get("tray_asked", False))
        self._tray = None
        self._tray_rec = False
        self._tray_title_last = ""
        self._tray_q = deque()                               # órdenes del icono de bandeja (otro hilo)
        self._chains = {}                 # cámaras de red que son otro cam-ui (ver _chain_net_cams)
        self._chain_lk = threading.Lock()
        self._chain_no = {}               # las que no contestaron a su reloj, y cuándo
        self._chain_info = {}             # etiqueta -> ms que se le adelanta (para la interfaz)
        self._hidden = False
        self._mini_drag = None
        self._mini_iconified = False
        vc = self._cfg.get("vcam") if isinstance(self._cfg.get("vcam"), dict) else {}
        self._vcam_cfg = vc
        self.vcam = VirtualCam()                             # cámara virtual (videollamadas)
        self.eng.vcam = self.vcam
        self.vcam_on = False
        self._vcam_asked = False
        ic = self._cfg.get("ipout") if isinstance(self._cfg.get("ipout"), dict) else {}
        self._ip_cfg = ic
        self.ipsrv = IpServer()                              # salida en red (ver desde otro equipo)
        self.eng.ipsrv = self.ipsrv
        self.ipout_on = False
        pc = self._cfg.get("phonecam") if isinstance(self._cfg.get("phonecam"), dict) else {}
        self._phonecam_cfg = pc
        self._phonecam_q = deque()                           # móviles nuevos de verdad (otro hilo)
        self._phonecam_pair_q = deque()                      # QR de emparejamiento pendiente de mostrar
        self._phonecam_remote_q = deque()                    # aviso de «enciéndela sola» (otro hilo)
        self.phonecam = PhoneCamHub(self._phonecam_q, self._phonecam_pair_q)  # cámara del móvil
        self.awake = KeepAwake()      # que Windows no suspenda el PC mientras hay algo en marcha
        self.ipsrv.phonecam = self.phonecam    # para el botón «Añadir cámara del móvil» de /
        self.phonecam.viewer = self.ipsrv      # ... y, al revés, «Ver lo que sale del PC» en /cam
        # direcciones sin número de puerto (80/443), ver FrontDoor
        FRONT.http_route = self._front_http_route
        FRONT.https_target = lambda: self.phonecam.port if self.phonecam.active else None
        FRONT.start()
        self.ipsrv.phonecam_remote_q = self._phonecam_remote_q   # para que ese botón la encienda
        # motor nuevo (Ajustes → Avanzado): cada cámara por su lado, ver CamHub
        self.hub = CamHub(lambda: self.eng.ffmpeg, self.phonecam, self._hub_event)
        self.eng.hub = self.hub
        self._hub_restart_t = 0.0
        self.phonecam_on = False
        self._phonecam_pair_shown_at = 0.0
        self._phonecam_qr_dialog = None                      # diálogo flotante del QR (ver más abajo)
        self._phonecam_cert_dialog = None                     # diálogo del certificado (iPhone/iPad)
        self._phonecam_devices_dialog = None                  # diálogo de «Administrar dispositivos móviles»
        self.startup_on = startup_get()                      # se comprueba de verdad, no se guarda aparte
        try:
            self.eng.startup_time = min(8.0, max(0.5, float(self._cfg.get("startup", 2.5))))
        except Exception:
            pass

        log.info("init: config leida (%d claves)", len(self._cfg))
        self._make_vars()
        self.hub.net_audio = bool(self.v_xaudio.get())
        # los otros cam-ui de la red (pack 61): se anuncian y aparecen solos en la lista
        self.lan = LanFinder()
        self._lan_t = 0.0
        try:
            self.lan.start()
        except Exception as e:
            log.warning("buscar otros cam-ui en la red: %r", e)
        log.info("init: variables listas")
        self._apply_theme()
        log.info("init: tema aplicado")
        self._build_ui()
        self._decor(self.mode == "mini")
        self._apply_mode()
        self._restore_geo()
        log.info("init: interfaz construida (modo %s)", self.mode)
        self._loading = False
        self._refresh_devices(first=True)
        log.info("init: busqueda de dispositivos lanzada")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<F5>", lambda e: self.toggle_preview())
        root.bind("<F8>", lambda e: self.take_photo())
        root.bind("<F9>", lambda e: self.toggle_rec())
        root.bind("<F12>", lambda e: None if e.state & 0x5 else self.panic_reset())   # no con Ctrl/Mayús (atajo secreto)
        root.bind("<F11>", lambda e: self.set_mode("normal" if self.mode != "normal" else "compact"))
        root.after(33, self._tick)
        root.bind("<Map>", self._on_map, add="+")
        root.after(900, self._tray_boot)
        root.after(600, self._updates_boot)                 # actualizaciones (pyi_update)
        if self._vcam_cfg.get("on"):
            self._vcam_enable(quiet=True)                    # se retoma si estaba activa al cerrar
        if self._ip_cfg.get("on"):
            self._ip_enable(quiet=True)
        self._phonecam_enable(quiet=True)   # siempre activa: sin coste real si no hay móvil conectado

    # ------------------------------------------------------------ modos: normal / compacto / mini
    def _cur_geo(self):
        """Geometría actual si la ventana está en estado normal (no maximizada ni minimizada)."""
        try:
            if self.root.state() != "normal":
                return None
            p = parse_geometry(self.root.geometry())
            lo = (100, 20) if self.mode == "mini" else (200, 150)
            if p and p[0] > lo[0] and p[1] > lo[1]:
                return self.root.geometry()
        except Exception:
            pass
        return None

    def _remember_geo(self):
        if self.mode == "fullscreen":
            return
        g = self._cur_geo()
        if g:
            self._geo[self.mode] = g

    def _mini_size(self):
        self.root.update_idletasks()
        return self.bar.winfo_reqwidth(), self.bar.winfo_reqheight()

    def _restore_geo(self, keep_pos=None):
        """Tamaño/posición guardados para el modo actual (por defecto: tamaño de fábrica, en la
        misma posición que la ventana anterior; la barra mini, arriba y centrada)."""
        mode = self.mode
        bounds = desktop_bounds(self.root)
        if mode == "mini":
            w, h = self._mini_size()
            p = parse_geometry(self._geo.get("mini"))
            x, y = (p[2], p[3]) if p else (bounds[0] + (bounds[2] - w) // 2, bounds[1] + 14)
            g = fit_geometry("{0}x{1}+{2}+{3}".format(w, h, x, y), bounds, (w, h), inside=True)
        else:
            minsz = MIN_COMPACT if mode == "compact" else MIN_FULL
            g = fit_geometry(self._geo.get(mode), bounds, minsz)
            if g is None:
                w, h = GEO_COMPACT if mode == "compact" else GEO_FULL
                w, h = max(w, minsz[0]), max(h, minsz[1])
                g = "{0}x{1}".format(w, h)
                if keep_pos:
                    g = fit_geometry("{0}x{1}+{2}+{3}".format(w, h, keep_pos[0], keep_pos[1]),
                                     bounds, minsz)
        try:
            self.root.geometry(g)
        except Exception:
            pass

    def _decor(self, mini):
        """Mini = ventana sin marco (una barra); el resto, ventana normal."""
        r = self.root
        if bool(r.overrideredirect()) != mini and r.winfo_ismapped():
            r.withdraw()                         # Windows exige ocultarla para cambiar el marco
            self._hidden = True
        r.overrideredirect(mini)
        r.resizable(not mini, not mini)
        r.configure(bg=LINE if mini else BG)

    def _topmost(self):
        return self.mode == "mini" or (self.mode == "compact" and self._pinned)

    def _show(self):
        r = self.root
        if self._hidden or r.state() in ("iconic", "withdrawn"):
            r.deiconify()
            self._hidden = False
        try:
            r.attributes("-topmost", bool(self._topmost()))
        except Exception:
            pass
        r.lift()
        if self.mode == "mini":
            try:
                r.focus_force()                  # para que Esc funcione sin tener que hacer clic
            except Exception:
                pass

    def _apply_mode(self):
        """Muestra solo lo que corresponde a cada modo."""
        mode = self.mode
        mini, small = mode == "mini", mode != "normal"
        for w, _m, _k in self._bar_left:
            w.pack_forget()
        for w, _m in self._bar_right:
            w.pack_forget()
        for w, modes, kw in self._bar_left:
            if mode in modes:
                w.pack(side="left", **kw)
        for w, modes in self._bar_right:
            if mode in modes:
                w.pack(side="right", padx=3)
        self.lbl_timer.config(width=11 if mini else 0)
        full = mode == "fullscreen"
        self.btn_viewfs.place_forget()
        if mini or full:
            self.menubar.pack_forget()
        elif not self.menubar.winfo_manager():
            self.menubar.pack(fill="x", side="top", before=self.bar if self.bar.winfo_manager()
                              else self.main)
        if full:
            # solo el mosaico: sin barra, pestañas, vúmetros ni barra de estado
            for w in (self.bar, self.sbar, self.left, self.mrow, self.lbl_info, self.lbl_hint):
                w.pack_forget()
            self.main.pack_configure(padx=0, pady=0)
            self.right.pack_configure(padx=0)
        else:
            if not self.bar.winfo_manager():
                self.bar.pack(fill="x", side="top", before=self.main)
                if self.menubar.winfo_manager():
                    self.menubar.pack_configure(before=self.bar)
            if not self.sbar.winfo_manager():
                self.sbar.pack(fill="x", side="bottom", after=self.main)
            if not self.mrow.winfo_manager():
                self.mrow.pack(fill="x", pady=(6, 0), after=self.view)
            if not self.lbl_info.winfo_manager():
                self.lbl_info.pack(fill="x", pady=(4, 0), after=self.mrow)
        if full:
            pass
        elif mini:
            self.main.pack_forget()
            self.status.pack_forget()
            self.bar.pack_configure(fill="both", expand=True, padx=1, pady=1)
            self.bar_inner.pack_configure(padx=6, pady=5)
        else:
            self.bar.pack_configure(fill="x", expand=False, padx=0, pady=0)
            self.bar_inner.pack_configure(padx=10, pady=8)
            if not self.status.winfo_manager():
                self.status.pack(fill="x", side="bottom", ipady=3)
            if not self.main.winfo_manager():
                self.main.pack(fill="both", expand=True, before=self.status)
            if mode == "compact":
                self.left.pack_forget()
                self.lbl_hint.pack_forget()
                self.right.pack_configure(padx=0)
                self.main.pack_configure(padx=4, pady=4)
            else:
                self.left.pack(side="left", fill="y", before=self.right)
                self.right.pack_configure(padx=(8, 0))
                self.main.pack_configure(padx=8, pady=8)
                self.lbl_hint.pack(fill="x")
        # clam da a cada botón un ancho mínimo de 11 caracteres; en compacto/mini, el del texto
        for b in (self.btn_prev, self.btn_rec, self.btn_photo, self.btn_vcam, self.btn_pin, self.btn_mode,
                  self.btn_wclose, self.btn_wrest, self.btn_wmin):
            b.config(width=0 if small else -11)
        self._mode_var.set(mode)
        self._refresh_pin()
        self._refresh_buttons()
        self.root.update_idletasks()
        if mini or full:
            self.root.minsize(1, 1)
        elif mode == "compact":    # ancho mínimo: lo que necesita la barra de botones (+ cronómetro)
            self.root.minsize(max(MIN_COMPACT[0], self.bar.winfo_reqwidth() + 90), MIN_COMPACT[1])
        else:
            self.root.minsize(*MIN_FULL)
        self._last_fc = -1                       # fuerza redibujar la imagen al nuevo tamaño

    def set_mode(self, mode):
        """Cambia entre normal, compacto y mini (también desde el icono de la bandeja)."""
        if mode not in MODES:
            return
        if mode == self.mode:
            if mode == "mini" and self._mini_iconified:
                self._mini_back(force=True)
            else:
                self._show()
            return
        self._mini_iconified = False
        if self.editing:
            self._exit_edit()
        self._remember_geo()
        prev = self.mode
        old = parse_geometry(self._geo.get(self.mode))
        if mode == "fullscreen":
            self._fs_prev = prev
        self.mode = mode
        if prev == "fullscreen":
            self._fullscreen(False)
        self._decor(mode == "mini")
        self._apply_mode()
        if mode == "fullscreen":
            self._fullscreen(True)
        else:
            self._restore_geo(keep_pos=(old[2], old[3]) if old else None)
        self._show()
        log.info("modo %s", mode)
        if "fullscreen" in (mode, prev):
            self._fs_preview_size()
        self._sync_preview()
        self._tray_update(menu=True)
        self.save_config()                       # el modo se recuerda aunque se cierre a la fuerza

    def _fullscreen(self, on):
        try:
            self.root.attributes("-fullscreen", bool(on))
        except tk.TclError:
            pass
        try:
            self.view.config(cursor="")
        except tk.TclError:
            pass

    def _pv_max(self):
        """Tamaño máximo de la vista previa en pantalla completa: el de la pantalla (o el de la
        propia vista si ya es mayor, p. ej. con varios monitores), con PREVIEW_FULL_MAX de tope."""
        w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = max(w, self.view.winfo_width()), max(h, self.view.winfo_height())
        return [min(w, PREVIEW_FULL_MAX[0]), min(h, PREVIEW_FULL_MAX[1])]

    def _fs_preview_size(self):
        """Al entrar en pantalla completa (o salir), la vista previa se vuelve a pedir a ffmpeg al
        tamaño que toca -- si cambia y no se está grabando (eso cortaría la grabación: mientras
        tanto se amplía al dibujarla). Con el motor nuevo, sin volver a abrir las cámaras."""
        if not self.previewing or self.recording:
            return
        m = self.eng.meta or {}
        W, H = m.get("W"), m.get("H")
        if not W or not H:
            return
        want = (prev_size(W, H, *map(float, self._pv_max())) if self.mode == "fullscreen"
                else prev_size(W, H))
        if tuple(want) != (m.get("pw"), m.get("ph")):
            log.info("vista previa %sx%s -> %sx%s (%s)", m.get("pw"), m.get("ph"), want[0], want[1],
                     self.mode)
            self._restart_preview()

    def toggle_fullscreen(self):
        if self.mode == "fullscreen":
            self.set_mode(self._fs_prev if self._fs_prev in MODES and
                          self._fs_prev != "fullscreen" else "normal")
        else:
            self.set_mode("fullscreen")

    def _fs_hint(self, _e=None):
        """Botón sobre la imagen del mosaico: «⛶ Pantalla completa» (en la ventana) o «✕ Salir de
        pantalla completa» (en ella). Aparece al mover el ratón por encima y se esconde solo a
        los 2,5 s; en pantalla completa, con él se esconde también el puntero."""
        if self.mode not in ("normal", "compact", "fullscreen") or self.editing:
            return
        b = self.btn_viewfs
        b.config(text="✕  Salir de pantalla completa  (Esc)" if self.mode == "fullscreen"
                 else "⛶  Pantalla completa")
        if not b.winfo_ismapped():
            b.place(in_=self.view, relx=1.0, x=-10, y=10, anchor="ne")
            b.lift()
        try:
            self.view.config(cursor="")
        except tk.TclError:
            pass
        if self._fs_hide_job is not None:
            self.root.after_cancel(self._fs_hide_job)
        self._fs_hide_job = self.root.after(2500, self._fs_hide)

    def _fs_hide(self):
        self._fs_hide_job = None
        if self._fs_over_btn:
            self._fs_hide_job = self.root.after(1000, self._fs_hide)
            return
        self.btn_viewfs.place_forget()
        if self.mode == "fullscreen":
            try:
                self.view.config(cursor="none")
            except tk.TclError:
                pass

    def _idle_mini(self):
        """Mini sin cámara virtual ni salida en red: no hay vista previa y las cámaras quedan libres."""
        return self.mode == "mini" and not self.vcam_on and not self.ipout_on

    def _sync_preview(self):
        """Mini: sin vista previa (las cámaras quedan libres hasta que se graba).
        Otros modos: vista previa en marcha."""
        if self.recording:
            return
        if self.busy:
            self.root.after(300, self._sync_preview)
            return
        if self._idle_mini():
            if self.previewing:
                self.previewing = False
                self._bg(self.eng.release_devices, lambda r: self._set_idle("Listo para grabar."))
            else:
                self._set_status("Listo para grabar.")
        elif not self.previewing and not self.paused and self.order:
            self._start_preview(auto=True)

    def mini_minimize(self):
        """Minimiza la barra mini a la barra de tareas. Una ventana sin marco no se puede
        minimizar en Windows, así que se le pone el marco mientras está minimizada."""
        if self.mode != "mini":
            return
        r = self.root
        self._remember_geo()
        self._mini_iconified = True
        r.withdraw()
        r.overrideredirect(False)
        try:
            r.attributes("-topmost", False)
        except Exception:
            pass
        r.iconify()

    def _on_map(self, e):
        if e.widget is self.root and self._mini_iconified and self.mode == "mini":
            self.root.after(40, self._mini_back)       # restaurada desde la barra de tareas

    def _mini_back(self, force=False):
        """Vuelve a poner la barra mini sin marco, en su sitio (force: la restaura aunque
        siga minimizada, p. ej. desde el icono de la bandeja)."""
        if not (self.mode == "mini" and self._mini_iconified):
            return
        r = self.root
        if force and r.state() in ("iconic", "withdrawn"):
            r.deiconify()
            r.update_idletasks()
        if r.state() != "normal":
            return
        self._mini_iconified = False
        self._decor(True)
        self._restore_geo()
        self._show()

    def _on_escape(self, _e=None):
        if self.mode == "fullscreen":
            self.toggle_fullscreen()
        elif self.mode == "mini":
            self.set_mode("normal")
        else:
            self._exit_edit()

    def toggle_pin(self):
        self._pinned = not self._pinned
        self._refresh_pin()
        try:
            self.root.attributes("-topmost", bool(self._topmost()))
        except Exception:
            pass
        self.save_config()

    def _refresh_pin(self):
        self.btn_pin.config(text="📌  Fijada" if self._pinned else "📌  Fijar",
                            style="Accent.TButton" if self._pinned else "TButton")

    # ---- barra mini: arrastrar y menú contextual
    def _mini_press(self, e):
        if self.mode != "mini":
            return
        self._mini_drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())
        try:
            self.root.focus_force()
        except Exception:
            pass

    def _mini_motion(self, e):
        if self.mode == "mini" and self._mini_drag:
            self.root.geometry("+{0}+{1}".format(e.x_root - self._mini_drag[0],
                                                 e.y_root - self._mini_drag[1]))

    def _mini_release(self, _e):
        if self.mode == "mini" and self._mini_drag:
            self._mini_drag = None
            self._remember_geo()

    def _mini_menu(self, e):
        if self.mode == "mini":
            try:
                self.mode_menu.tk_popup(e.x_root, e.y_root)
            finally:
                self.mode_menu.grab_release()

    def _mini_set(self, txt):
        """Texto de estado de la barra mini (corto)."""
        m = re.search(r"\(([\d.]+ MB)\)", txt) if txt.startswith("Grabado:") else None
        if m:
            txt = "✓ Grabado · " + m.group(1)
        elif txt.startswith("Grabando"):
            txt = "Grabando…"
        elif txt.startswith("Cámara virtual activa"):
            txt = "📹 Cámara virtual ON"
        elif txt.startswith("Cámara virtual desactivada"):
            txt = "📹 Cámara virtual OFF"
        elif txt.startswith("En la red:"):
            txt = "🌐 En la red ON"
        elif txt.startswith("Salida en red desactivada"):
            txt = "🌐 En la red OFF"
        txt = txt.strip()
        if len(txt) > 20:
            txt = txt[:19] + "…"
        self.lbl_ms.config(text=txt)

    # ---- icono de la bandeja del sistema (pystray)
    def _tray_start(self):
        if self._tray is not None:
            return True
        try:
            import pystray
        except Exception:
            return False
        app = self

        def post(cmd, arg=None):
            return lambda icon=None, item=None: app._tray_q.append((cmd, arg))

        def mode_item(m):
            return pystray.MenuItem(MODE_NAMES[m], post("mode", m),
                                    checked=lambda item, m=m: app.mode == m, radio=True)
        menu = pystray.Menu(
            pystray.MenuItem("Mostrar", post("show"), default=True, visible=False),
            mode_item("normal"), mode_item("compact"), mode_item("mini"), mode_item("fullscreen"),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda item: "■  Parar grabación" if app.recording else "●  Grabar",
                             post("rec")),
            pystray.MenuItem("Cámara virtual", post("vcam"), checked=lambda item: app.vcam_on),
            pystray.MenuItem("En la red", post("ip"), checked=lambda item: app.ipout_on),
            pystray.MenuItem("Abrir en VLC (Chromecast)", post("vlc"),
                             enabled=lambda item: app.ipout_on),
            pystray.MenuItem("Iniciar con Windows", post("startup"),
                             checked=lambda item: app.startup_on),
            pystray.MenuItem("Reiniciar cámaras (pánico)", post("panic")),
            pystray.MenuItem("Buscar actualizaciones...", post("update")),
            pystray.MenuItem("Salir", post("quit")))
        try:
            icon = pystray.Icon("camwin32", make_tray_image(False), "CamWin32", menu)
            try:
                icon.run_detached()
            except Exception:
                threading.Thread(target=icon.run, daemon=True).start()
        except Exception:
            log.warning("no se pudo crear el icono de la bandeja:\n%s", traceback.format_exc())
            return False
        self._tray = icon
        log.info("icono de bandeja activo")
        return True

    def _tray_title(self):
        """Texto del icono de la bandeja: en Windows se ve como el «tooltip» al dejar el ratón
        encima, así que aquí es donde conviene que se vea la dirección para la salida en red."""
        parts = ["cam-ui"]
        if self.recording:
            parts.append("grabando")
        if self.ipout_on:
            parts.append("red: " + self._ip_dual_url())
        return " · ".join(parts)

    def _tray_update(self, menu=False):
        icon = self._tray
        if icon is None:
            return
        try:
            if self.recording != self._tray_rec:
                self._tray_rec = self.recording
                icon.icon = make_tray_image(self.recording)
                menu = True
            title = self._tray_title()
            if title != self._tray_title_last:
                self._tray_title_last = title
                icon.title = title
            if menu:
                icon.update_menu()
        except Exception:
            log.warning("bandeja: %r", sys.exc_info()[1])

    def toggle_startup(self):
        """Pone o quita cam-ui del inicio de Windows (solo desde el menú de la bandeja)."""
        want = not self.startup_on
        ok, err = startup_set(want)
        if ok:
            self.startup_on = want
            self._set_status("Se iniciará con Windows." if want
                             else "Ya no se inicia con Windows.")
        else:
            log.warning("inicio con Windows: no se pudo cambiar: %s", err)
            self._set_status("No se pudo cambiar el inicio con Windows: {0}".format(err[-200:]))
        self._tray_update(menu=True)

    def _tray_boot(self, force=False):
        """Arranca el icono; si falta pystray ofrece instalarlo (una sola vez)."""
        if self._tray_start():
            if force:
                self._set_status("El icono de la bandeja ya está activo.")
            return
        if self._tray_asked and not force:
            return
        self._tray_asked = True
        self.save_config()
        if messagebox.askyesno(
                "Icono en la bandeja",
                "Para cambiar de modo (normal / compacto / mini) desde un icono junto al reloj hace "
                "falta el paquete «pystray» (pequeño, se instala con pip y necesita internet).\n\n"
                "¿Instalarlo ahora?\n\n(Los modos también se cambian con el botón «Modo» o, en el "
                "modo mini, con clic derecho sobre la barra.)"):
            self._set_status("Instalando pystray…")

            def run():
                ok, msg = pip_install("pystray")
                self._tray_q.append(("installed", (ok, msg)))
            threading.Thread(target=run, daemon=True).start()

    def _tray_drain(self):
        while self._tray_q:
            cmd, arg = self._tray_q.popleft()
            try:
                if cmd == "mode":
                    self.set_mode(arg)
                elif cmd == "show":
                    if self.mode == "mini":
                        self.set_mode("normal")
                    else:
                        self._hidden = True if self.root.state() == "withdrawn" else self._hidden
                        self.root.deiconify()
                        self._show()
                elif cmd == "rec":
                    self.toggle_rec()
                elif cmd == "panic":
                    self.panic_reset()
                elif cmd == "vcam":
                    self.toggle_vcam()
                elif cmd == "vcam_off":
                    self._vcam_disable(arg)
                elif cmd == "ip":
                    self.toggle_ipout()
                elif cmd == "ip_off":
                    self._ip_disable(arg)
                elif cmd == "vlc":
                    self._open_in_vlc()
                elif cmd == "startup":
                    self.toggle_startup()
                elif cmd == "vcam_installed":
                    ok, msg = arg
                    if ok:
                        import importlib
                        importlib.invalidate_caches()
                        self._vcam_enable()
                    else:
                        self._set_status("No se pudo instalar pyvirtualcam.")
                        messagebox.showwarning("pyvirtualcam", "No se pudo instalar pyvirtualcam.\n\n{0}\n\n"
                                               "Puedes instalarlo a mano:  pip install pyvirtualcam".format(msg))
                elif cmd == "badmode":
                    self._on_badmode(*arg)
                elif cmd == "cam_offline":
                    self._on_cam_offline(arg)
                elif cmd == "hub_down":
                    self._on_hub_down(arg)
                elif cmd == "probe_prog":
                    lab, i, n, m = arg
                    self._set_status("Probando «{0}»: {1}/{2} · {3}".format(lab, i, n, m))
                elif cmd == "panic_done":
                    self._panic_done(*arg)
                elif cmd == "update":
                    self.show_updates()
                elif cmd == "quit":
                    self.on_close()
                elif cmd == "installed":
                    ok, msg = arg
                    if ok:
                        import importlib
                        importlib.invalidate_caches()
                        if self._tray_start():
                            self._set_status("Icono de la bandeja activado.")
                            continue
                    self._set_status("No se pudo instalar pystray.")
                    messagebox.showwarning("pystray", "No se pudo instalar pystray.\n\n{0}\n\n"
                                           "Puedes instalarlo a mano:  pip install pystray".format(msg))
                elif cmd == "phonecam_pkg_installed":
                    ok, msg = arg
                    if ok:
                        import importlib
                        importlib.invalidate_caches()
                        self._phonecam_enable()
                    else:
                        self._set_status("No se pudo instalar el paquete para «Cámara del móvil».")
                        messagebox.showwarning(
                            "Cámara del móvil", "No se pudo instalar.\n\n{0}\n\n"
                            "Puedes instalarlo a mano:  pip install cryptography".format(msg))
                elif cmd == "phonecam_qr_installed":
                    ok, msg, qr_url = arg
                    if ok:
                        import importlib
                        importlib.invalidate_caches()
                        self._set_status("qrcode instalado.")
                        self._phonecam_show_pair_qr(qr_url)
                    else:
                        self._set_status("No se pudo instalar qrcode.")
                        messagebox.showwarning(
                            "Cámara del móvil", "No se pudo instalar.\n\n{0}\n\n"
                            "Puedes instalarlo a mano:  pip install qrcode".format(msg))
                elif cmd == "phonecam_cert_qr_installed":
                    ok, msg, _cert_url = arg
                    if ok:
                        import importlib
                        importlib.invalidate_caches()
                        self._set_status("qrcode instalado.")
                        self._phonecam_show_cert_dialog()
                    else:
                        self._set_status("No se pudo instalar qrcode.")
                        messagebox.showwarning(
                            "Certificado para iPhone/iPad", "No se pudo instalar.\n\n{0}\n\n"
                            "Puedes instalarlo a mano:  pip install qrcode".format(msg))
            except Exception:
                log.error("orden de bandeja %s:\n%s", cmd, traceback.format_exc())

    def show_about(self, *_a):
        dlg = self._about
        if dlg is not None and dlg.alive:
            dlg.lift()
            return
        self._about = AboutDialog(self.root)

    # ---- actualizaciones: las lleva entero el actualizador común de py-installer ----
    # (la misma ventana, el mismo «al abrir», «vigilar sola» y el atajo secreto
    # Ctrl+Shift+Alt+F12 que en los demás programas; ver pyi_update.tk_install)
    def _updates_boot(self):
        """Al arrancar: prepara el actualizador (en segundo plano por si una instalación muy
        antigua tuviera que bajarse pyi_update.py) y lo deja montado."""
        def work():
            try:
                _pyi_update_module()
                return {"ok": True}
            except Exception as e:
                return {"ok": False, "error": str(e)}

        def done(r):
            if r.get("ok"):
                self._updates_ctl()
            else:
                log.warning("actualizador: no disponible: %s", r.get("error"))
        self._bg(work, done)

    def _updates_ctl(self):
        ctl = getattr(self, "_upd_ctl", None)
        if ctl is None:
            mod = _pyi_update_module()
            kw = dict(on_close=self.on_close, busy=lambda: bool(self.recording or self.busy),
                      startup_delay_ms=10 ** 9 if os.environ.get("CAMUI_OFFLINE") else 12000,
                      watch_every_ms=SILENT_WATCH_INTERVAL_MS)
            try:
                ctl = mod.tk_install(self.root, _upd(), "cam-ui", notify=self._set_status, **kw)
            except TypeError:                               # actualizador anterior a py-installer 1.3
                ctl = mod.tk_install(self.root, _upd(), "cam-ui", **kw)
            self._upd_ctl = ctl
        return ctl

    def show_updates(self, *_a, check=True):
        try:
            return self._updates_ctl().show(check=check)
        except Exception as e:
            log.error("actualizaciones:\n%s", traceback.format_exc())
            messagebox.showwarning("Actualizaciones", "No se pudo abrir el actualizador:\n\n{0}".format(e))

    def update_restart_app(self):
        """Reinicia cam-ui (pasados unos segundos) y cierra este con el guardado de siempre."""
        try:
            update_spawn_restart()
        except Exception as e:
            log.error("actualizar: no se pudo preparar el reinicio: %r", e)
            messagebox.showwarning("Actualizar", "La actualización está instalada, pero no se "
                                   "pudo reiniciar sola.\nCierra y abre de nuevo cam-ui.")
            return
        self.on_close()

    def _arm_watchdog(self, force=False):
        """Si el hilo de la interfaz no vuelve a pasar por aquí en 8 s, faulthandler
        escribe en camui.log la pila de todos los hilos (así se ve dónde se colgó)."""
        now = time.time()
        if _hang_fh is None or (not force and now - self._wd_t < 0.5):
            return
        self._wd_t = now
        try:
            faulthandler.dump_traceback_later(8, repeat=True, file=_hang_fh)
        except Exception:
            pass

    def _cb_exception(self, et, ev, tb):
        log.error("Excepcion en callback de Tk:\n%s", "".join(traceback.format_exception(et, ev, tb)))
        try:
            self._set_status("Error interno (ver camui.log): {0}".format(ev))
        except Exception:
            pass

    def _open_log(self):
        try:
            if os.name == "nt":
                os.startfile(LOGFILE)
            else:
                subprocess.Popen(["xdg-open", LOGFILE])
        except Exception:
            pass

    # ------------------------------------------------------------ variables
    def _make_vars(self):
        c = self._cfg
        t = tk.StringVar
        self.v_struct = t(value=c.get("structure", AUTO))
        self.v_trans = tk.BooleanVar(value=bool(c.get("transpose", False)))
        self.v_canvas = t(value=c.get("canvas") if c.get("canvas") in CANVASES else ADAPT)
        self.v_cwidth = t(value=str(c.get("cwidth", 1280)))
        self.v_fps = t(value=str(c.get("fps", 30)))
        self.v_quality = t(value=c.get("quality", QUALITIES[1][0]))
        self.v_preset = t(value=c.get("preset", "veryfast"))
        self.v_container = t(value=c.get("container", "mp4"))
        self.v_sync = t(value=_pair_label(SYNCS, c.get("sync", "clock")))
        self.v_hub = tk.BooleanVar(value=hub_from_cfg(c))
        self.v_dir = t(value=c.get("dir", DEF_DIR))
        self.v_name = t(value=c.get("name", "Multivista"))
        vs = (self._cfg.get("vcam") or {}).get("size") if isinstance(self._cfg.get("vcam"), dict) else None
        try:
            vsz = (int(vs[0]), int(vs[1]))
        except Exception:
            vsz = VCAM_SIZES[0][1]
        self.v_vsize = t(value=vcam_size_label(vsz))
        self.v_vsize.trace_add("write", self._on_vsize)
        ipout_cfg = self._cfg.get("ipout") if isinstance(self._cfg.get("ipout"), dict) else {}
        isz = ipout_cfg.get("size")
        try:
            iszv = (int(isz[0]), int(isz[1]))
        except Exception:
            iszv = IP_SIZES[0][1]
        # "auto": la opción «Automático» del pack 29 (ya no existe -- la forma real del mosaico se
        # respeta siempre, ver ip_fit_size); quien la eligió quería la resolución completa, así
        # que se le pone el máximo más grande en vez de volver al recomendado sin avisar.
        self.v_ipsize = t(value=IP_SIZES[-1][0] if ipout_cfg.get("auto") else ip_size_label(iszv))
        self.v_ipsize.trace_add("write", self._on_ipsize)
        iport = (self._cfg.get("ipout") or {}).get("port") if isinstance(self._cfg.get("ipout"), dict) else None
        self.v_ipport = t(value=str(iport or IP_PORT_DEFAULT))
        pport = (self._cfg.get("phonecam") or {}).get("port") \
            if isinstance(self._cfg.get("phonecam"), dict) else None
        self.v_phonecamport = t(value=str(pport or PHONECAM_PORT_DEFAULT))
        ppass = (self._cfg.get("phonecam") or {}).get("pass") \
            if isinstance(self._cfg.get("phonecam"), dict) else None
        self.v_phonecampass = t(value=ppass if isinstance(ppass, str) else "")
        self.phonecam.password = self.v_phonecampass.get()
        self.v_phonecampass.trace_add("write", self._on_phonecampass)
        av = int(c.get("av_offset", 0) or 0)
        # pack 58: con el motor nuevo, el sonido va siempre por el reloj del PC (ver build_command).
        # Un «Ajuste A/V» guardado antes con «Marcas del dispositivo» compensaba sobre todo lo que
        # tardaba en abrirse el micrófono AQUELLA vez: con la cuenta nueva sobra entero (en el
        # camui.log real, +1270 ms = el sonido más de un segundo tarde). Se pone a 0 una sola vez
        # y se pide volver a «Sincronizar»; los «Retardo ms» de las cámaras siguen valiendo (son
        # de unas respecto a otras).
        self._av_reset = None
        if av and c.get("av_ref") != "clock" and c.get("sync") == "device" and hub_from_cfg(c):
            log.warning("«Ajuste A/V» de %d ms medido con «Marcas del dispositivo» (el sonido "
                        "empezaba en el 0 del vídeo): con el motor nuevo el sonido ya va por el "
                        "reloj del PC y ese ajuste sobra: se pone a 0; hay que volver a "
                        "«Sincronizar» una vez", av)
            self._av_reset, av = av, 0
        self.v_avoff = tk.IntVar(value=av)
        self.v_abuf = tk.IntVar(value=int(c.get("abuf", 50)))
        # pack 61: el sonido de cada móvil, en su propia pista de la grabación (y lo que hay que
        # retrasarlo, por nombre: ver _xaudio_now)
        self.v_xaudio = tk.BooleanVar(value=bool(c.get("phone_audio", True)))
        xd = c.get("phone_audio_delay")
        self._xa_delay = dict((str(k), int(v)) for k, v in xd.items()
                              if isinstance(v, (int, float))) if isinstance(xd, dict) else {}
        self._rec_xaudio = []
        a = c.get("audio", {})
        self.arow = {"L": AudioRow(a.get("L"), self._on_change),
                     "R": AudioRow(a.get("R"), self._on_change)}
        for v in (self.v_struct, self.v_trans, self.v_canvas, self.v_cwidth, self.v_fps,
                  self.v_quality, self.v_preset, self.v_container, self.v_sync, self.v_avoff,
                  self.v_abuf, self.v_hub):
            v.trace_add("write", self._on_change)
        self._dummy = {"b": tk.BooleanVar(), "s": tk.StringVar(), "i": tk.IntVar(),
                       "d": tk.DoubleVar()}

    def _read_config(self):
        if not os.path.isfile(CONFIG):
            return {}
        try:
            with open(CONFIG, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            return {}
        if cfg.get("version") in (2, 3):
            return cfg
        return self._migrate_v1(cfg)

    @staticmethod
    def _migrate_v1(old):
        """Convierte el config.json de la v1."""
        new = {"version": 3, "fps": old.get("fps", 30),
               "dir": old.get("dir", DEF_DIR), "name": old.get("name", "Multivista")}
        opts = old.get("cam_opts", {}) or {}
        vids = old.get("videos", []) or []
        vids = sorted(vids, key=lambda nme: int(opts.get(nme, {}).get("pos", 99)))
        new["order"] = vids
        new["cams"] = {n: {"use": True, "h": bool(opts.get(n, {}).get("h")),
                           "v": bool(opts.get(n, {}).get("v"))} for n in vids}
        if old.get("audio") and old["audio"] != "(Sin audio)":
            new["audio"] = {"L": {"dev": old["audio"], "chan": "left"},
                            "R": {"dev": old["audio"], "chan": "right"}}
        return new

    # ------------------------------------------------------------ tema
    def _apply_theme(self):
        r = self.root
        st = ttk.Style(r)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL,
                     bordercolor=LINE, lightcolor=BG, darkcolor=BG, troughcolor=PANEL,
                     focuscolor=BG, font=("Segoe UI", 9))
        DIS = "#666b73"
        # clam pinta lo deshabilitado en gris claro (#d9d9d9): se redefine para el tema oscuro
        st.map(".", background=[("disabled", BG), ("active", PANEL2)],
               foreground=[("disabled", DIS)], fieldbackground=[("disabled", BG)])
        st.configure("TFrame", background=BG)
        st.configure("Bar.TFrame", background=PANEL)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Muted.TLabel", foreground=MUTED)
        st.configure("Bar.TLabel", background=PANEL)
        st.configure("Title.TLabel", font=("Segoe UI", 9, "bold"))
        st.configure("TLabelframe", background=BG, bordercolor=LINE)
        st.configure("TLabelframe.Label", background=BG, foreground=MUTED,
                     font=("Segoe UI", 9, "bold"))
        st.configure("TNotebook", background=BG, bordercolor=LINE, tabmargins=(2, 4, 2, 0))
        st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 6))
        st.map("TNotebook.Tab", background=[("selected", PANEL2)],
               foreground=[("selected", FG)])
        st.configure("TButton", background=PANEL2, foreground=FG, padding=(10, 5),
                     borderwidth=1)
        st.map("TButton", background=[("active", "#353a44"), ("disabled", PANEL)],
               foreground=[("disabled", "#666b73")])
        st.configure("Close.TButton", background=PANEL2, foreground=FG, padding=(9, 5), borderwidth=1)
        st.map("Close.TButton", background=[("active", REC_RED), ("disabled", PANEL)],
               foreground=[("active", "white"), ("disabled", "#666b73")])
        st.configure("TMenubutton", background=PANEL2, foreground=FG, padding=(10, 5),
                     arrowcolor=FG, borderwidth=1)
        st.map("TMenubutton", background=[("active", "#353a44"), ("disabled", PANEL)],
               foreground=[("disabled", "#666b73")])
        st.configure("Accent.TButton", background=ACC, foreground="white",
                     font=("Segoe UI", 10, "bold"), padding=(14, 7))
        st.map("Accent.TButton", background=[("active", "#2563eb"), ("disabled", PANEL)],
               foreground=[("disabled", "#666b73")])
        st.configure("Rec.TButton", background=REC_RED, foreground="white",
                     font=("Segoe UI", 10, "bold"), padding=(14, 7))
        st.map("Rec.TButton", background=[("active", "#b52a31"), ("disabled", PANEL)],
               foreground=[("disabled", "#666b73")])
        st.configure("TCheckbutton", background=BG, foreground=FG)
        st.map("TCheckbutton", background=[("active", BG)])
        for w in ("TCombobox", "TSpinbox", "TEntry"):
            st.configure(w, fieldbackground=PANEL, foreground=FG, insertcolor=FG,
                         arrowcolor=FG, bordercolor=LINE, padding=3)
        for w in ("TEntry", "TSpinbox"):
            st.map(w, fieldbackground=[("disabled", BG), ("readonly", PANEL)],
                   foreground=[("disabled", DIS)])
        st.configure("TCheckbutton", indicatorbackground=PANEL, indicatorforeground=FG)
        st.map("TCheckbutton", background=[("disabled", BG), ("active", BG)],
               foreground=[("disabled", DIS)], indicatorbackground=[("disabled", BG)],
               indicatorforeground=[("disabled", DIS)])
        st.map("TScale", background=[("disabled", BG)], troughcolor=[("disabled", PANEL)])
        st.map("TCombobox", fieldbackground=[("readonly", PANEL), ("disabled", BG)],
               foreground=[("disabled", DIS)],
               selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", FG)])
        st.configure("TScale", background=BG)
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                     rowheight=24, bordercolor=LINE)
        st.configure("Treeview.Heading", background=PANEL2, foreground=MUTED)
        st.map("Treeview", background=[("selected", "#2f4f86"), ("disabled", PANEL)],
               foreground=[("selected", "white"), ("disabled", MUTED)],
               fieldbackground=[("disabled", PANEL)])
        r.option_add("*TCombobox*Listbox.background", PANEL)
        r.option_add("*TCombobox*Listbox.foreground", FG)
        r.option_add("*TCombobox*Listbox.selectBackground", ACC)

    # ------------------------------------------------------------ interfaz
    def _build_ui(self):
        r = self.root
        self.menubar = tk.Frame(r, bg=BG, bd=0, highlightthickness=0)
        self.menubar.pack(fill="x")
        bar = ttk.Frame(r, style="Bar.TFrame")
        bar.pack(fill="x")
        inner = ttk.Frame(bar, style="Bar.TFrame")
        inner.pack(fill="x", padx=10, pady=8)
        self.bar_inner = inner
        self.btn_prev = ttk.Button(inner, text="⏸  Pausar vista previa  (F5)", style="Accent.TButton",
                                   command=self.toggle_preview)
        self.btn_rec = ttk.Button(inner, text="●  Grabar  (F9)", style="Rec.TButton",
                                  command=self.toggle_rec, state="disabled")
        self.btn_photo = ttk.Button(inner, text="Foto  (F8)", command=self.take_photo,
                                    state="disabled")
        self.btn_vcam = ttk.Button(inner, text="📹  Cámara virtual", command=self.toggle_vcam)
        self.btn_ip = ttk.Button(inner, text="🌐  En la red", command=self.toggle_ipout)
        self.lbl_timer = ttk.Label(inner, text="", style="Bar.TLabel",
                                   font=("Consolas", 12, "bold"))
        self.lbl_ms = ttk.Label(inner, text="", style="Bar.TLabel", foreground=MUTED,
                                width=20, anchor="w")
        # a la izquierda: (widget, modos en los que se ve, opciones de pack), en este orden
        N, C, M = "normal", "compact", "mini"
        self._bar_left = [(self.btn_prev, {N, C}, {}),
                          (self.btn_rec, {N, C, M}, {"padx": 8}),
                          (self.btn_photo, {N, C}, {}),
                          (self.btn_vcam, {C, M}, {"padx": 3}),   # en normal, la barra ya va justa
                          (self.btn_ip, {C, M}, {"padx": 3}),
                          (self.lbl_timer, {N, C, M}, {"padx": 10}),
                          (self.lbl_ms, {M}, {})]
        # a la derecha: (widget, modos); se empaquetan en este orden (el primero queda más a la derecha)
        self._bar_right = []

        def rbtn(text, cmd, modes):
            b = ttk.Button(inner, text=text, command=cmd)
            self._bar_right.append((b, modes))
            return b
        # (pack 64: Salir, Abrir carpeta, Registro, Diagnóstico, Acerca de y Actualizaciones están
        # ahora en el menú de arriba -- ver _build_menubar --; aquí, lo de usar a cada rato)
        rbtn("⚠  Reiniciar", self.panic_reset, {N})
        self.btn_sync = rbtn("⏱  Sincronizar", self.sync_open, {N})
        # barra mini (sin marco de ventana): cerrar, restaurar (= modo normal, como Esc) y minimizar
        self.btn_wclose = rbtn("✕", self.on_close, {M})
        self.btn_wclose.config(style="Close.TButton")
        self.btn_wrest = rbtn("⤢", lambda: self.set_mode("normal"), {M})
        self.btn_wmin = rbtn("—", self.mini_minimize, {M})
        # menú de modos (botón «Modo» y clic derecho en la barra mini)
        self._mode_var = tk.StringVar(value=self.mode)
        self.mode_menu = tk.Menu(r, tearoff=0, bg=PANEL2, fg=FG, activebackground=ACC,
                                 activeforeground="white", bd=0, selectcolor=FG)
        for m in MODES:
            self.mode_menu.add_radiobutton(label=MODE_NAMES[m], variable=self._mode_var, value=m,
                                           command=lambda m=m: self.set_mode(m))
        self.mode_menu.add_separator()
        self._vcam_var = tk.BooleanVar(value=False)
        self.mode_menu.add_checkbutton(label="Cámara virtual (OBS)", variable=self._vcam_var,
                                       command=self.toggle_vcam)
        self._ip_var = tk.BooleanVar(value=False)
        self.mode_menu.add_checkbutton(label="En la red (ver desde otro equipo)", variable=self._ip_var,
                                       command=self.toggle_ipout)
        self.mode_menu.add_command(label="Abrir en VLC (para enviar a Chromecast)…",
                                   command=self._open_in_vlc)
        self.mode_menu.add_command(label="Sincronizar sonido y cámaras…", command=self.sync_open)
        self.mode_menu.add_command(label="Reiniciar cámaras (pánico)  F12", command=self.panic_reset)
        self.mode_menu.add_command(label="Icono de la bandeja…", command=lambda: self._tray_boot(True))
        self.mode_menu.add_command(label="Salir", command=self.on_close)
        self.btn_mode = ttk.Menubutton(inner, text="▭  Modo  ▾", menu=self.mode_menu)
        self._bar_right.append((self.btn_mode, {N, C}))
        self.btn_pin = ttk.Button(inner, text="📌  Fijar", command=self.toggle_pin)
        self._bar_right.append((self.btn_pin, {C}))
        # barra mini: arrastrar desde los huecos y menú con clic derecho
        for w in (bar, inner, self.lbl_timer, self.lbl_ms, self.btn_rec):
            w.bind("<ButtonPress-3>", self._mini_menu, add="+")
        for w in (bar, inner, self.lbl_timer, self.lbl_ms):
            w.bind("<ButtonPress-1>", self._mini_press, add="+")
            w.bind("<B1-Motion>", self._mini_motion, add="+")
            w.bind("<ButtonRelease-1>", self._mini_release, add="+")

        main = ttk.Frame(r)
        main.pack(fill="both", expand=True, padx=8, pady=8)
        left = ttk.Frame(main, width=432)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.main, self.left, self.right, self.bar = main, left, right, bar

        self.nb = ttk.Notebook(left)
        self.nb.pack(fill="both", expand=True)
        tabs = [ttk.Frame(self.nb) for _ in range(5)]
        for tab, txt in zip(tabs, ("Cámaras", "Encuadre", "Color", "Audio", "Salida")):
            self.nb.add(tab, text=" " + txt + " ")
        self.tab_frame = tabs[1]
        inner = [self._scroll_tab(t) for t in tabs]       # cada pestaña se desplaza si no cabe
        self._build_cams_tab(inner[0])
        self._build_frame_tab(inner[1])
        self._build_color_tab(inner[2])
        self._build_audio_tab(inner[3])
        self._build_out_tab(inner[4])
        self._tabs = tabs
        self._build_menubar()
        self.root.bind_all("<MouseWheel>", self._tab_wheel, add="+")
        self.root.bind_all("<Button-4>", self._tab_wheel, add="+")
        self.root.bind_all("<Button-5>", self._tab_wheel, add="+")

        self.view = tk.Canvas(right, bg="#000", highlightthickness=0)
        self.view.pack(fill="both", expand=True)
        self._ph = self.view.create_text(10, 10, fill=MUTED, font=("Segoe UI", 12),
                                         text="Marca una o varias cámaras para ver la vista previa",
                                         justify="center")
        self._img_item = self.view.create_image(0, 0, anchor="center")
        self.view.bind("<Configure>", self._on_view_resize)
        self.view.bind("<ButtonPress-1>", self._view_press)
        self.view.bind("<B1-Motion>", self._view_motion)
        self.view.bind("<ButtonRelease-1>", self._view_release)
        self.view.bind("<Double-Button-1>", self._view_double)
        self.view.bind("<ButtonPress-3>", self._view_menu)       # opciones de esa cámara
        self.view.bind("<MouseWheel>", self._view_wheel)
        self.view.bind("<Button-4>", self._view_wheel)
        self.view.bind("<Button-5>", self._view_wheel)
        self.root.bind("<Escape>", self._on_escape)
        self.btn_viewfs = ttk.Button(right, text="⛶  Pantalla completa",
                                     command=self.toggle_fullscreen)
        self._fs_hide_job, self._fs_over_btn = None, False
        self.btn_viewfs.bind("<Enter>", lambda e: setattr(self, "_fs_over_btn", True))
        self.btn_viewfs.bind("<Leave>", lambda e: setattr(self, "_fs_over_btn", False))
        self.view.bind("<Motion>", self._fs_hint, add="+")
        self.view.bind("<Enter>", self._fs_hint, add="+")
        mrow = ttk.Frame(right)
        mrow.pack(fill="x", pady=(6, 0))
        self.mrow = mrow
        self.meter = tk.Canvas(mrow, bg=PANEL, height=38, highlightthickness=0)
        self.meter.pack(fill="x")
        self.lbl_info = ttk.Label(right, text="", style="Muted.TLabel")
        self.lbl_info.pack(fill="x", pady=(4, 0))
        self.lbl_hint = ttk.Label(right, style="Muted.TLabel",
                                  text="Clic en una imagen = elegir cámara  ·  doble clic = encuadrar (zoom y posición)")
        self.lbl_hint.pack(fill="x")
        sbar = ttk.Frame(r, style="Bar.TFrame")
        sbar.pack(fill="x", side="bottom")
        self.sbar = sbar
        self.lbl_ip_bar = ttk.Label(sbar, text="", style="Bar.TLabel", anchor="e", cursor="hand2")
        self.lbl_ip_bar.pack(side="right", ipady=3, padx=(0, 8))
        self.lbl_ip_bar.bind("<Button-1>", self._open_ip_url)
        self.status = ttk.Label(sbar, text="Listo.", style="Bar.TLabel", anchor="w")
        self.status.pack(fill="x", side="left", expand=True, ipady=3)

    def _make_picker(self, tab, live=False):
        """Selector de cámara al principio de una pestaña (sincronizado con la selección)."""
        f = ttk.Frame(tab)
        f.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(f, text="Cámara").pack(side="left")
        var = tk.StringVar()
        cb = ttk.Combobox(f, textvariable=var, state="readonly", width=36)
        cb.pack(side="left", padx=6, fill="x", expand=True)
        cb.bind("<<ComboboxSelected>>", lambda e, v=var: self._pick_from(v))
        self._pickers.append((cb, var))
        if live:
            self._live.add(str(cb))
        return cb

    # ------------------------------------------------------------ menú (pack 64)
    def _build_menubar(self):
        """El menú clásico de arriba: Archivo · Ver · Cámaras · Audio · Salida · Herramientas ·
        Ayuda -- todo lo que se puede hacer, en un sitio donde buscarlo (lo de las pestañas y
        botones sigue donde estaba). Oscuro, como el resto: botones de menú de Tk, no el menú del
        sistema (en Windows, siempre claro). Alt + la letra subrayada abre cada uno; F10, el
        primero. Cada menú se pone al día al abrirse (grabando, qué está activo...)."""
        mb = self.menubar
        self._menus = {}
        self._mbuttons = {}

        def menu(title, underline, fill):
            b = tk.Menubutton(mb, text=title, underline=underline, bg=BG, fg=FG,
                              activebackground=PANEL2, activeforeground=FG, relief="flat", bd=0,
                              padx=9, pady=3, font=("Segoe UI", 9), highlightthickness=0)
            m = self._menu(b)
            m.configure(postcommand=lambda: self._menu_fill(title))
            b.configure(menu=m)
            b.pack(side="left")
            self._menus[title] = m
            self._mbuttons[title] = b
            self._menu_fillers = getattr(self, "_menu_fillers", {})
            self._menu_fillers[title] = fill
            key = title[underline].lower()
            self.root.bind_all("<Alt-KeyPress-{0}>".format(key),
                               lambda e, t=title: self._menu_post(t), add="+")
            self.root.bind_all("<Alt-KeyPress-{0}>".format(key.upper()),
                               lambda e, t=title: self._menu_post(t), add="+")
            return m
        menu("Archivo", 0, self._menu_file)
        menu("Ver", 0, self._menu_view)
        menu("Cámaras", 0, self._menu_cams)
        menu("Audio", 1, self._menu_audio)
        menu("Salida", 0, self._menu_out)
        menu("Herramientas", 0, self._menu_tools)
        menu("Ayuda", 1, self._menu_help)
        self.root.bind_all("<F10>", lambda e: (self._menu_post("Archivo"), "break")[1])
        for t in self._menus:
            self._menu_fill(t)

    def _menu_fill(self, title):
        """(al abrirse) Rehace ese menú con lo de ahora."""
        m = self._menus[title]
        m.delete(0, "end")
        self._menu_fillers[title](m)

    def _menu_post(self, title):
        if not self.menubar.winfo_ismapped():
            return "break"
        b = self._mbuttons[title]
        self._menu_fill(title)
        self.root.update_idletasks()
        try:
            self._menus[title].tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            self._menus[title].grab_release()
        return "break"

    def _go_tab(self, i):
        """Lleva a esa pestaña (en modo normal: en los otros no se ven)."""
        if self.mode != "normal":
            self.set_mode("normal")
        try:
            self.nb.select(self._tabs[i])
        except Exception:
            pass

    def _menu_file(self, m):
        st = lambda ok: "normal" if ok else "disabled"      # noqa: E731
        can_rec = str(self.btn_rec.cget("state")) != "disabled"
        m.add_command(label="■  Parar la grabación" if self.recording else "●  Grabar",
                      accelerator="F9", command=self.toggle_rec, state=st(can_rec))
        m.add_command(label="Hacer una foto", accelerator="F8", command=self.take_photo,
                      state=st(str(self.btn_photo.cget("state")) != "disabled"))
        m.add_command(label="Reanudar la vista previa" if (self.paused or not self.previewing) else
                      "Pausar la vista previa", accelerator="F5", command=self.toggle_preview,
                      state=st(str(self.btn_prev.cget("state")) != "disabled"))
        m.add_separator()
        m.add_command(label="Abrir la carpeta de las grabaciones", command=self._open_dir)
        m.add_command(label="Elegir la carpeta de las grabaciones…", state=st(not self.recording),
                      command=lambda: (self._pick_dir(), self.save_config()))
        m.add_separator()
        m.add_command(label="Salir", command=self.on_close)

    def _menu_view(self, m):
        for md in ("normal", "compact", "mini"):
            m.add_radiobutton(label=MODE_NAMES[md], variable=self._mode_var, value=md,
                              command=lambda md=md: self.set_mode(md),
                              accelerator="F11" if md == "compact" else "")
        m.add_command(label="Pantalla completa (solo el mosaico)", command=self.toggle_fullscreen)
        m.add_command(label="Quitar «fijar encima»" if self._pinned else
                      "Fijar encima de las demás ventanas", command=self.toggle_pin)
        m.add_separator()
        for i, t in enumerate(("Cámaras", "Encuadre", "Color", "Audio", "Salida")):
            m.add_command(label="Pestaña «{0}»".format(t), command=lambda i=i: self._go_tab(i))
        m.add_separator()
        m.add_command(label="Encuadrar sobre la imagen…", command=self._edit_toggle,
                      state="normal" if (self.sel in self.order and not self.recording)
                      else "disabled")

    def _menu_cams(self, m):
        st = lambda ok: "normal" if ok else "disabled"      # noqa: E731
        free = not self.recording and not self.busy
        add = self._menu(m)
        add.add_command(label="Cámara de red (cámara IP, app del móvil, otro cam-ui)…",
                        command=self._net_cam_dialog, state=st(free))
        add.add_command(label="Móvil o tableta (su cámara, desde el navegador)…",
                        command=lambda: self._remote_add_dialog("movil"))
        add.add_separator()
        screens = [d for d in self.vdevs if d.get("screen")]
        if len(screens) > 1:
            sm = self._menu(add)
            for d in screens:
                sm.add_command(label=d["name"], command=lambda l=d["label"]: self._use_cam(l),
                               state=st(free and d["label"] not in self.order))
            add.add_cascade(label="Pantalla de este PC", menu=sm)
        elif screens:
            add.add_command(label="Pantalla de este PC",
                            command=lambda l=screens[0]["label"]: self._use_cam(l),
                            state=st(free and screens[0]["label"] not in self.order))
        else:
            add.add_command(label="Pantalla de este PC (no disponible aquí)", state="disabled")
        add.add_command(label="Pantalla de otro ordenador (desde su navegador)…",
                        command=lambda: self._remote_add_dialog("pc"))
        add.add_command(label="Pantalla de un Android (app ScreenStream)…", state=st(free),
                        command=lambda: self._net_cam_dialog(preset="android"))
        add.add_command(label="Pantalla de un iPhone/iPad u OBS (recibir una emisión)…",
                        state=st(free), command=lambda: self._net_cam_dialog(preset="push"))
        m.add_cascade(label="Añadir", menu=add, underline=0)
        m.add_command(label="Refrescar la lista de dispositivos", state=st(free),
                      command=self._refresh_devices)
        m.add_command(label="Quitar la cámara de red seleccionada",
                      state=st(free and bool(self.vdev.get(self.sel, {}).get("net"))),
                      command=self._del_net_cam)
        m.add_command(label="Móviles emparejados…", command=self._phonecam_show_devices_dialog)
        m.add_separator()
        m.add_command(label="Sincronizar cámaras y sonido (claqueta)…", command=self.sync_open)
        m.add_command(label="Propiedades del driver de la seleccionada…",
                      state=st(free and bool(self.sel) and not self._nodrv(self.sel)),
                      command=self._driver_dialog)
        m.add_command(label="Reiniciar las cámaras (pánico)", accelerator="F12",
                      command=self.panic_reset)

    def _menu_audio(self, m):
        m.add_command(label="Entradas y canales…", command=lambda: self._go_tab(3))
        m.add_command(label="Sincronía audio ↔ vídeo…", command=self.avsync_open)
        m.add_checkbutton(label="Grabar el sonido de cada móvil u ordenador en su propia pista",
                          variable=self.v_xaudio, command=self._xaudio_changed)

    def _menu_out(self, m):
        self._vcam_var.set(bool(self.vcam_on))
        self._ip_var.set(bool(self.ipout_on))
        m.add_checkbutton(label="Cámara virtual (videollamadas, OBS)", variable=self._vcam_var,
                          command=self.toggle_vcam)
        m.add_checkbutton(label="En la red (verlo desde otro equipo o móvil)", variable=self._ip_var,
                          command=self.toggle_ipout)
        m.add_command(label="Abrir en VLC (para enviar a Chromecast)…", command=self._open_in_vlc)
        m.add_separator()
        m.add_command(label="Formato, calidad y carpeta…", command=lambda: self._go_tab(4))
        m.add_command(label="Cámara del móvil: direcciones y contraseña…",
                      command=lambda: self._go_tab(4))
        m.add_command(label="Instalar el certificado en iPhone/iPad…",
                      command=self._phonecam_show_cert_dialog)

    def _menu_tools(self, m):
        m.add_command(label="Diagnóstico", command=self._diagnose)
        m.add_command(label="Ver el registro (camui.log)", command=self._open_log)
        m.add_command(label="Icono de la bandeja…", command=lambda: self._tray_boot(True))
        if sys.platform == "win32":
            m.add_command(label="No arrancar con Windows" if self.startup_on else
                          "Arrancar con Windows", command=self.toggle_startup)

    def _menu_help(self, m):
        m.add_command(label="Novedades y actualizaciones…", command=self.show_updates)
        m.add_command(label="Página de cam-ui", command=lambda: self._open_url(
            UPDATE_BASE.rsplit("/dl/", 1)[0] + "/"))
        m.add_separator()
        m.add_command(label="Acerca de cam-ui…", command=self.show_about)

    def _use_cam(self, lab):
        """Marca esa cámara (pantalla...) y la pone en el mosaico."""
        if lab not in self.cams or self.recording or self.busy:
            return
        self.cams[lab].use = True
        if lab not in self.order:
            self.order.append(lab)
        self._select(lab)
        self._fill_tree()
        self._on_change()

    def _remote_add_dialog(self, kind):
        """Cómo añadir un móvil (su cámara) o la pantalla de otro ordenador: los dos entran por
        la misma página de cam-ui desde su navegador (ver _PHONECAM_HTML); aquí, la dirección
        (y el QR, para el móvil), y lo que hace falta en cada caso."""
        old = getattr(self, "_radd_dlg", None)
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass
        pc = kind == "pc"
        top = tk.Toplevel(self.root)
        self._radd_dlg = top
        top.title("Añadir la pantalla de otro ordenador" if pc else "Añadir un móvil o tableta")
        top.configure(bg=BG)
        top.transient(self.root)
        top.resizable(False, False)
        frm = ttk.Frame(top)
        frm.pack(fill="both", expand=True, padx=14, pady=12)
        urls = self._phonecam_add_url_list() if self.phonecam.active else []
        if not self.phonecam.active:
            ttk.Label(frm, foreground="#ff6b6b", wraplength=420, justify="left",
                      text="La «Cámara del móvil» no está funcionando ahora (mira la pestaña "
                           "«Salida»).").pack(anchor="w")
        if pc:
            txt = ("En el otro ordenador (Windows, Mac o Linux), abre en Chrome, Edge, Firefox o "
                   "Safari una de estas direcciones, entra con la contraseña de cam-ui y pulsa "
                   "«🖥️ Compartir la pantalla»: la pantalla entera, una ventana o una pestaña. "
                   "Aparece sola en el mosaico (💻), con su sonido en su propia pista.\n\n"
                   "Si el navegador avisa de que la conexión no es privada, es el certificado de "
                   "cam-ui: «Configuración avanzada» → «Continuar».")
        else:
            txt = ("En el móvil o la tableta, lee este código con la cámara (o escribe una de las "
                   "direcciones en su navegador) y sigue los pasos: aparece solo en el mosaico, "
                   "con su sonido en su propia pista.")
        ttk.Label(frm, text=txt, wraplength=420, justify="left").pack(anchor="w")
        if urls and not pc:
            photo = self._phonecam_qr_photo(urls[0])
            if photo is not None:
                q = ttk.Label(frm, image=photo)
                q.image = photo
                q.pack(anchor="w", pady=(8, 0))
        if urls:
            box = tk.Text(frm, height=min(4, len(urls)), width=52, bg=PANEL, fg=FG, bd=0,
                          highlightthickness=0, font=("Consolas", 10))
            box.insert("1.0", "\n".join(urls))
            box.configure(state="disabled")
            box.pack(anchor="w", pady=(8, 0))
        if pc and not (self.v_phonecampass.get() or "").strip():
            ttk.Label(frm, foreground="#ffb454", wraplength=420, justify="left",
                      text="Aún no hay contraseña: ponla en «Salida → Cámara del móvil» (es la que "
                           "se escribe en el otro ordenador).").pack(anchor="w", pady=(8, 0))
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(10, 0))

        def copy():
            if urls:
                self.root.clipboard_clear()
                self.root.clipboard_append(urls[0])
                self._set_status("Dirección copiada: {0}".format(urls[0]))
        ttk.Button(btns, text="Cerrar", command=top.destroy).pack(side="right")
        if urls:
            ttk.Button(btns, text="Copiar la dirección", command=copy).pack(side="right", padx=6)
        if pc:
            ttk.Button(btns, text="Contraseña…",
                       command=lambda: (top.destroy(), self._go_tab(4),
                                        self.e_phonecampass.focus_set())).pack(side="left")
        top.bind("<Escape>", lambda e: top.destroy())
        try:
            _center_over(top, self.root)
        except Exception:
            pass
        self._radd = dict(top=top, urls=urls, text=txt)

    def _scroll_tab(self, tab):
        """Devuelve un marco interior con barra de desplazamiento dentro de la pestaña."""
        cv = tk.Canvas(tab, bg=BG, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(tab, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(cv)
        win = cv.create_window(0, 0, window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        self._tab_canvases = getattr(self, "_tab_canvases", [])
        self._tab_canvases.append(cv)
        return inner

    def _tab_wheel(self, e):
        w = self.root.winfo_containing(e.x_root, e.y_root)
        if w is None or w.winfo_class() in ("TCombobox", "TScale", "TSpinbox", "Text",
                                            "Treeview", "TScrollbar"):
            return
        for cv in getattr(self, "_tab_canvases", []):
            if str(w).startswith(str(cv)) and cv.winfo_ismapped():
                top, bot = cv.yview()
                if top <= 0.0 and bot >= 1.0:
                    return
                d = -1 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else 1
                cv.yview_scroll(d * 3, "units")
                return

    def _build_cams_tab(self, tab):
        pad = {"padx": 8, "pady": 4}
        box = ttk.Labelframe(tab, text="1 · Marca las cámaras que quieres usar")
        box.pack(fill="x", **pad)
        tree_box = ttk.Frame(box)
        tree_box.pack(fill="x", padx=6, pady=(6, 2))
        self.tree = ttk.Treeview(tree_box, columns=("use", "name"), show="headings", height=5,
                                 selectmode="browse")
        self.tree.heading("use", text="")
        self.tree.heading("name", text="Cámara", anchor="w")
        self.tree.column("use", width=34, anchor="center", stretch=False)
        self.tree.column("name", width=300, anchor="w")
        tree_sb = ttk.Scrollbar(tree_box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_sb.set)
        tree_sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Button-1>", self._tree_click)
        self.tree.bind("<<TreeviewSelect>>", self._tree_select)
        self.tree.bind("<Double-Button-1>", self._tree_double_click)
        row = ttk.Frame(box)
        row.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(row, text="Refrescar dispositivos",
                   command=lambda: self._refresh_devices()).pack(side="left")
        ttk.Button(row, text="Añadir cámara de red…",
                   command=self._add_net_cam).pack(side="left", padx=(6, 0))
        self.btn_net_del = ttk.Button(row, text="Quitar cámara de red",
                                      command=self._del_net_cam)
        self.btn_net_del.pack(side="left", padx=(6, 0))

        mb = ttk.Labelframe(tab, text="2 · Mosaico  (clic = elegir · arrastrar = intercambiar)")
        mb.pack(fill="x", **pad)
        top = ttk.Frame(mb)
        top.pack(fill="x", padx=6, pady=(6, 0))
        ttk.Label(top, text="Disposición  (clic en una)").pack(side="left")
        ttk.Button(top, text="▶", width=3, command=lambda: self._move(1)).pack(side="right")
        ttk.Button(top, text="◀", width=3, command=lambda: self._move(-1)).pack(side="right", padx=2)
        self.gal = tk.Canvas(mb, bg=PANEL, width=372, height=44, highlightthickness=0)
        self.gal.pack(padx=6, pady=(6, 0))
        self.gal.bind("<Button-1>", self._gal_click)
        self._gal_hits = []
        self.map = tk.Canvas(mb, bg=PANEL, width=372, height=176, highlightthickness=0)
        self.map.pack(padx=6, pady=6)
        ttk.Label(mb, style="Muted.TLabel", wraplength=372, justify="left",
                  text="Cada dibujo es una forma de repartir tus cámaras (por filas o por columnas, "
                       "con el formato real de cada una). Arrastra una celda del mapa sobre otra "
                       "para cambiar qué cámara va en cada sitio."
                  ).pack(fill="x", padx=8, pady=(0, 6))
        self.map.bind("<ButtonPress-1>", self._map_press)
        self.map.bind("<ButtonRelease-1>", self._map_release)
        self.map.bind("<Double-Button-1>", self._map_double)

        self.det = ttk.Labelframe(tab, text="3 · Ajustes de la cámara seleccionada")
        self.det.pack(fill="x", **pad)
        d = self.det
        self.det_widgets = []

        def reg(w):
            self.det_widgets.append(w)
            return w

        ttk.Label(d, text="Voltear").grid(row=0, column=0, sticky="w", padx=6, pady=3)
        self.w_h = reg(ttk.Checkbutton(d, text="Horizontal", variable=self._dummy["b"]))
        self.w_h.grid(row=0, column=1, sticky="w")
        self.w_v = reg(ttk.Checkbutton(d, text="Vertical", variable=self._dummy["b"]))
        self.w_v.grid(row=0, column=2, columnspan=2, sticky="w")
        ttk.Label(d, text="Girar").grid(row=1, column=0, sticky="w", padx=6, pady=3)
        self.w_rot = reg(ttk.Combobox(d, values=ROTS, width=6, state="readonly",
                                      textvariable=self._dummy["s"]))
        self.w_rot.grid(row=1, column=1, sticky="w")
        ttk.Label(d, text="Retardo ms").grid(row=2, column=0, sticky="w", padx=6, pady=3)
        self.w_delay = reg(ttk.Spinbox(d, from_=-2000, to=2000, increment=10, width=6,
                                       textvariable=self._dummy["i"]))
        self.w_delay.grid(row=2, column=1, sticky="w")
        ttk.Label(d, text="(+ = se ve más tarde)", style="Muted.TLabel").grid(
            row=2, column=2, columnspan=2, sticky="w", padx=4)
        ttk.Label(d, text="Captura").grid(row=3, column=0, sticky="w", padx=6, pady=3)
        self.w_mode = reg(ttk.Combobox(d, values=["Auto"], width=18, state="readonly",
                                       textvariable=self._dummy["s"]))
        self.w_mode.grid(row=3, column=1, columnspan=2, sticky="w")
        self.w_detect = reg(ttk.Button(d, text="Detectar", command=self._detect_modes))
        self.w_detect.grid(row=3, column=3, sticky="w", padx=4)
        self.lbl_mode_now = ttk.Label(d, text="", style="Muted.TLabel", wraplength=380, justify="left")
        self.lbl_mode_now.grid(row=4, column=0, columnspan=4, sticky="w", padx=6, pady=(0, 2))
        self.w_probe = reg(ttk.Button(d, text="Probar modos (abre la cámara con cada uno)",
                                      command=self._probe_modes))
        self.w_probe.grid(row=5, column=0, columnspan=4, sticky="w", padx=6, pady=(2, 0))
        self.w_feat = reg(ttk.Checkbutton(
            d, text="★ Destacada: más grande con la disposición «Auto» (hasta {0})".format(FEAT_MAX),
            variable=self._dummy["b"]))
        self.w_feat.grid(row=6, column=0, columnspan=4, sticky="w", padx=6, pady=(4, 0))
        self.w_reset = reg(ttk.Button(d, text="Restablecer esta cámara", command=self._reset_cam))
        self.w_reset.grid(row=7, column=0, columnspan=4, sticky="w", padx=6, pady=(4, 6))

    def _scale_row(self, parent, r, text, lo, hi, on_reset, step=1.0):
        ttk.Label(parent, text=text, width=11).grid(row=r, column=0, sticky="w", padx=6, pady=3)
        sc = ttk.Scale(parent, from_=lo, to=hi, orient="horizontal", variable=self._dummy["d"])
        sc.grid(row=r, column=1, sticky="ew", padx=4)
        lbl = SliderBox(parent, sc, lo, hi, width=6)     # el valor: se puede escribir
        lbl.grid(row=r, column=2, sticky="e", padx=(0, 6))
        slider_controls(sc, lo, hi, step, box=lbl)
        sc.bind("<Double-Button-1>", lambda e: on_reset())
        parent.columnconfigure(1, weight=1)
        return sc, lbl

    def _build_frame_tab(self, tab):
        pad = {"padx": 8, "pady": 4}
        self._make_picker(tab)
        self.frame_widgets = []
        lf = ttk.Labelframe(tab, text="Forma de la celda")
        lf.pack(fill="x", **pad)
        ttk.Label(lf, text="Celda").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        self.w_tile = ttk.Combobox(lf, values=[t[0] for t in TILES], width=28,
                                   textvariable=self._dummy["s"])
        self.w_tile.grid(row=0, column=1, sticky="w")
        ttk.Label(lf, style="Muted.TLabel", wraplength=370, justify="left",
                  text="«Como la cámara» respeta su formato real: no se pierde nada y el lienzo "
                       "se adapta. Con otra forma se recorta lo que sobra, y con el zoom y la "
                       "posición eliges qué parte se queda. Puedes escribir cualquier proporción "
                       "(p. ej. 2.2:1 o 1008:720)."
                  ).grid(row=1, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        self.w_bars = ttk.Button(lf, text="Quitar barras negras de la imagen",
                                 command=self._autocrop)
        self.w_bars.grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 6))
        zf = ttk.Labelframe(tab, text="Zoom y posición")
        zf.pack(fill="x", **pad)
        self.sc_zoom, self.lbl_zoom = self._scale_row(
            zf, 0, "Zoom", 100, 600, lambda: self._cur_set("zoom", 100.0), step=5)
        self.sc_cx, self.lbl_cx = self._scale_row(
            zf, 1, "Horizontal", 0, 100, lambda: self._cur_set("cx", 50.0))
        self.sc_cy, self.lbl_cy = self._scale_row(
            zf, 2, "Vertical", 0, 100, lambda: self._cur_set("cy", 50.0))
        self.w_center = ttk.Button(zf, text="Centrar y quitar zoom", command=self._reset_frame)
        self.w_center.grid(row=3, column=0, columnspan=3, sticky="w", padx=6, pady=(4, 6))
        ttk.Label(zf, style="Muted.TLabel", wraplength=370, justify="left",
                  text="(doble clic en un deslizador = valor inicial; rueda del ratón o flechas "
                       "para moverlo; o escribe el número en su casilla)"
                  ).grid(row=4, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 6))
        self.w_edit = ttk.Button(tab, text="✂   Encuadrar sobre la imagen…", style="Accent.TButton",
                                 command=self._edit_toggle)
        self.w_edit.pack(fill="x", padx=8, pady=(8, 2), ipady=4)
        ttk.Label(tab, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Muestra la imagen completa de la cámara con un marco: arrástralo para "
                       "moverlo y usa la rueda del ratón para el zoom. Esc o «Listo» para volver "
                       "al mosaico. También: doble clic sobre una cámara en la vista previa."
                  ).pack(fill="x", padx=10, pady=4)
        self.frame_widgets = [self.w_tile, self.w_bars, self.sc_zoom, self.sc_cx, self.sc_cy, self.w_center,
                              self.w_edit]

    def _build_color_tab(self, tab):
        pad = {"padx": 8, "pady": 4}
        self._make_picker(tab, live=True)
        lf = ttk.Labelframe(tab, text="Corrección de color de esta cámara")
        lf.pack(fill="x", **pad)
        self.color_sc, self.color_lbl = {}, {}
        for r, (key, txt) in enumerate(COLOR_LABELS):
            sc, lbl = self._scale_row(lf, r, txt, -100, 100,
                                      lambda k=key: self._cur_color_set(k, 0.0))
            self.color_sc[key], self.color_lbl[key] = sc, lbl
            self._live.add(str(sc))
            self._live.add(str(lbl))                     # (su casilla, también grabando)
        ttk.Label(lf, style="Muted.TLabel", wraplength=370, justify="left",
                  text="Temperatura: + más cálido (naranja), − más frío (azul). Los cambios se "
                       "ven al instante, también mientras grabas. Doble clic = valor inicial; "
                       "rueda del ratón o flechas para moverlo, o escribe el número."
                  ).grid(row=len(COLOR_LABELS), column=0, columnspan=3, sticky="w", padx=6,
                         pady=(2, 4))
        bf = ttk.Frame(tab)
        bf.pack(fill="x", padx=8, pady=2)
        self.w_color_reset = ttk.Button(bf, text="Restablecer color", command=self._reset_color)
        self.w_color_reset.pack(side="left")
        self.w_color_copy = ttk.Button(bf, text="Copiar a todas las cámaras",
                                       command=self._copy_color_all)
        self.w_color_copy.pack(side="left", padx=6)
        self._live.add(str(self.w_color_reset))
        self._live.add(str(self.w_color_copy))
        df = ttk.Labelframe(tab, text="Controles del driver de la cámara")
        df.pack(fill="x", **pad)
        ttk.Label(df, style="Muted.TLabel", wraplength=370, justify="left",
                  text="Exposición y balance de blancos automáticos, enfoque, ganancia… los "
                       "ofrece el propio driver, que cada fabricante implementa a su manera "
                       "(ffmpeg solo puede abrir su cuadro nativo de Windows). Úsalo para "
                       "desactivar lo automático y que la imagen no «respire»."
                  ).pack(fill="x", padx=6, pady=(6, 4))
        self.w_driver = ttk.Button(df, text="Abrir propiedades del driver…",
                                   command=self._driver_dialog)
        self.w_driver.pack(anchor="w", padx=6, pady=(0, 8))
        self.color_widgets = list(self.color_sc.values()) + [self.w_color_reset, self.w_color_copy]


    def _build_audio_tab(self, tab):
        pad = {"padx": 8, "pady": 4}
        ttk.Label(tab, style="Muted.TLabel", justify="left", wraplength=380,
                  text="Cada canal de la salida se alimenta del dispositivo y del canal de "
                       "origen que elijas. Ej.: micro A al izquierdo y micro B al derecho."
                  ).pack(fill="x", padx=10, pady=(8, 2))
        self.adev_cmbs = []
        for side, title in (("L", "Salida IZQUIERDA (L)"), ("R", "Salida DERECHA (R)")):
            ar = self.arow[side]
            lf = ttk.Labelframe(tab, text=title)
            lf.pack(fill="x", **pad)
            ttk.Label(lf, text="Dispositivo").grid(row=0, column=0, sticky="w", padx=6, pady=3)
            cb = ttk.Combobox(lf, textvariable=ar.dev, values=[NO_AUDIO], width=38,
                              state="readonly")
            cb.grid(row=0, column=1, columnspan=3, sticky="w", pady=3)
            self.adev_cmbs.append(cb)
            ttk.Label(lf, text="Tomar de").grid(row=1, column=0, sticky="w", padx=6, pady=3)
            ttk.Combobox(lf, textvariable=ar.chan, values=[c[0] for c in CHANS], width=16,
                         state="readonly").grid(row=1, column=1, sticky="w")
            ttk.Label(lf, text="Retardo ms").grid(row=1, column=2, sticky="e", padx=4)
            ttk.Spinbox(lf, from_=0, to=1000, increment=5, width=5,
                        textvariable=ar.delay).grid(row=1, column=3, sticky="w")
            ttk.Label(lf, text="Ganancia dB").grid(row=2, column=0, sticky="w", padx=6, pady=3)
            gsc = ttk.Scale(lf, from_=-30, to=20, variable=ar.gain, orient="horizontal",
                            length=180, command=lambda v, a=ar: a.gain.set(int(float(v))))
            gsc.grid(row=2, column=1, columnspan=2, sticky="w")
            gbox = SliderBox(lf, gsc, -30, 20, width=4, follow=ar.gain)
            gbox.grid(row=2, column=3, sticky="w")
            slider_controls(gsc, -30, 20, 1, box=gbox)
        pf = ttk.Labelframe(tab, text="Preajustes")
        pf.pack(fill="x", **pad)
        for txt, fn in (("Estéreo normal", self._preset_stereo), ("Mono a ambos", self._preset_mono),
                        ("Un micro por canal", self._preset_split)):
            ttk.Button(pf, text=txt, command=fn).pack(side="left", padx=6, pady=6)
        # pack 58: los ajustes, en su ventanita (AvSyncDialog), que también se abre desde la
        # de «Sincronizar»; aquí, el botón y cómo están ahora
        sf = ttk.Labelframe(tab, text="Sincronía audio ↔ vídeo")
        sf.pack(fill="x", **pad)
        self.btn_avsync = ttk.Button(sf, text="⏱  Sincronía audio ↔ vídeo…",
                                     command=self.avsync_open)
        self.btn_avsync.grid(row=0, column=0, sticky="w", padx=6, pady=(6, 2))
        self.v_avsum = tk.StringVar(value=self._avsync_summary())
        ttk.Label(sf, style="Muted.TLabel", textvariable=self.v_avsum).grid(
            row=1, column=0, sticky="w", padx=8, pady=(0, 6))
        for v in (self.v_avoff, self.v_abuf):
            v.trace_add("write", lambda *_a: self.v_avsum.set(self._avsync_summary()))
        # pack 61: el sonido de los móviles, cada uno en su pista
        xf = ttk.Labelframe(tab, text="Sonido de los móviles")
        xf.pack(fill="x", **pad)
        self.chk_xaudio = ttk.Checkbutton(
            xf, variable=self.v_xaudio, command=self._xaudio_changed,
            text="Grabar el sonido de cada móvil en su propia pista")
        self.chk_xaudio.grid(row=0, column=0, sticky="w", padx=6, pady=(6, 2))
        ttk.Label(xf, style="Muted.TLabel", justify="left", wraplength=370,
                  text="No se mezcla con L/R: va aparte, como un segundo idioma. Al verlo o "
                       "editarlo se elige qué pista suena (la principal, la de arriba, es la "
                       "que suena de primeras).").grid(row=1, column=0, sticky="w", padx=8)
        self.v_xasum = tk.StringVar(value="")
        ttk.Label(xf, style="Muted.TLabel", textvariable=self.v_xasum, wraplength=370,
                  justify="left").grid(row=2, column=0, sticky="w", padx=8, pady=(2, 6))

    def _xaudio_changed(self):
        self.hub.net_audio = bool(self.v_xaudio.get())      # el de otros cam-ui, solo si hace falta
        self.v_xasum.set(self._xaudio_summary())
        self.save_config()

    def _build_out_tab(self, tab):
        pad = {"padx": 8, "pady": 4}
        lf = ttk.Labelframe(tab, text="Formato del vídeo")
        lf.pack(fill="x", **pad)

        def row(r, label, widget, sticky="w"):
            ttk.Label(lf, text=label).grid(row=r, column=0, sticky="w", padx=6, pady=4)
            widget.grid(row=r, column=1, sticky=sticky, pady=4)

        row(0, "Lienzo", ttk.Combobox(lf, textvariable=self.v_canvas, width=22,
                                      values=CANVASES, state="readonly"))
        row(1, "Ancho del vídeo (px)", ttk.Combobox(lf, textvariable=self.v_cwidth, width=8,
                                                     values=["960", "1280", "1600", "1920", "2560"]))
        row(2, "FPS", ttk.Spinbox(lf, from_=5, to=60, width=6, textvariable=self.v_fps))
        self.lbl_size = ttk.Label(lf, text="", style="Muted.TLabel", wraplength=370, justify="left")
        self.lbl_size.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 2))
        ttk.Label(lf, style="Muted.TLabel", wraplength=370, justify="left",
                  text="«Adaptado al contenido» crea un vídeo con la forma justa para que ninguna "
                       "cámara pierda nada (p. ej. dos 4:3 arriba y un 16:9 abajo). Con un formato "
                       "fijo (16:9, 9:16…) el mosaico se centra y se rellena con barras negras."
                  ).grid(row=4, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        qf = ttk.Labelframe(tab, text="Codificación")
        qf.pack(fill="x", **pad)
        ttk.Label(qf, text="Calidad").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(qf, textvariable=self.v_quality, values=[q[0] for q in QUALITIES],
                     width=24, state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(qf, text="Velocidad CPU").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(qf, textvariable=self.v_preset, values=PRESETS, width=12,
                     state="readonly").grid(row=1, column=1, sticky="w")
        ttk.Label(qf, text="Contenedor").grid(row=2, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(qf, textvariable=self.v_container, values=["mp4", "mkv"], width=8,
                     state="readonly").grid(row=2, column=1, sticky="w")
        ttk.Label(qf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="MKV es más seguro si el programa se cierra a mitad de grabación."
                  ).grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        vf = ttk.Labelframe(tab, text="Cámara virtual (videollamadas)")
        vf.pack(fill="x", **pad)
        self.btn_vcam2 = ttk.Button(vf, text="📹  Activar cámara virtual", command=self.toggle_vcam)
        self.btn_vcam2.grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=(2, 6))
        self._live.add(str(self.btn_vcam2))              # se puede apagar mientras se graba
        ttk.Label(vf, text="Tamaño").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(vf, textvariable=self.v_vsize, values=[z[0] for z in VCAM_SIZES], width=24,
                     state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(vf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Ofrece el mosaico como una cámara más (se elige «OBS Virtual Camera» en "
                       "Teams, Zoom, Meet…); también en la bandeja, el menú «Modo» y, en compacto y "
                       "mini, el botón 📹. Necesita OBS Studio instalado y "
                       "el paquete pyvirtualcam. Solo vídeo, sin audio; el mosaico se centra con "
                       "barras negras en 16:9. Solo un programa puede usar esa cámara a la vez."
                  ).grid(row=1, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        nf = ttk.Labelframe(tab, text="En la red (verlo desde otro equipo o móvil)")
        nf.pack(fill="x", **pad)
        self.btn_ip2 = ttk.Button(nf, text="🌐  Activar en la red", command=self.toggle_ipout)
        self.btn_ip2.grid(row=2, column=0, sticky="w", padx=6, pady=(2, 6))
        self._live.add(str(self.btn_ip2))                # se puede apagar mientras se graba
        self.btn_vlc = ttk.Button(nf, text="▶️  Abrir en VLC", command=self._open_in_vlc)
        self.btn_vlc.grid(row=2, column=1, sticky="w", padx=6, pady=(2, 6))
        self._live.add(str(self.btn_vlc))
        ttk.Label(nf, text="Tamaño").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(nf, textvariable=self.v_ipsize, values=[z[0] for z in IP_SIZES], width=28,
                     state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(nf, text="Puerto").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        e_ipport = ttk.Entry(nf, textvariable=self.v_ipport, width=8)
        e_ipport.grid(row=1, column=1, sticky="w")
        e_ipport.bind("<Return>", self._on_ipport_commit)
        e_ipport.bind("<FocusOut>", self._on_ipport_commit)
        self.frm_ipurl = ttk.Frame(nf)
        self.frm_ipurl.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 2))
        self._set_link_list(self.frm_ipurl, "No está activa.", [])
        ttk.Label(nf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="«Tamaño» es el máximo: se manda con la misma forma que el mosaico de aquí "
                       "(con su encuadre, sin añadir barras negras), lo más grande que quepa, y "
                       "nunca mayor que el propio mosaico -- así otro cam-ui que lo añada como "
                       "«cámara de red» lo recibe con el mismo formato y los mismos fps que el "
                       "mosaico (hasta 30). Un máximo mayor da más resolución a cambio de más wifi "
                       "(a 1280 de ancho y 30 fps, unos 40 Mbit/s). "
                       "Abre esa dirección con el navegador de otro equipo o móvil de la misma red "
                       "(wifi) para ver el mosaico en directo, con pantalla completa; también en la "
                       "bandeja, el menú «Modo» y, en compacto y mini, el botón 🌐 (clic en la "
                       "dirección de la barra de estado la abre directamente). Si hay micrófono "
                       "activado también se oye (botón «Activar sonido» en la página, con su propio "
                       "control de volumen). Solo para ver: nadie puede controlar cam-ui desde ahí, y "
                       "es independiente de grabar y de la cámara virtual (se puede usar a la vez). "
                       "Sin contraseña: cualquiera en esa red puede verlo (y oírlo) mientras esté "
                       "activa. La primera vez, Windows puede pedir permiso en el cortafuegos: dalo "
                       "para «redes privadas». «Abrir en VLC» (si está instalado) lo abre ahí en vez "
                       "del navegador; desde el propio menú de VLC Reproducción -> Renderizador se "
                       "puede enviar a un Chromecast de la misma red -- VLC hace la conversión él "
                       "solo, sin nada más que instalar aquí. VLC no sabe enviar a AirPlay (solo "
                       "existe como función del propio macOS)."
                  ).grid(row=4, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        pf = ttk.Labelframe(tab, text="Cámara del móvil (desde su navegador, sin instalar nada)")
        pf.pack(fill="x", **pad)
        ttk.Label(pf, text="Puerto").grid(row=0, column=0, sticky="w", padx=6, pady=(6, 4))
        e_pcport = ttk.Entry(pf, textvariable=self.v_phonecamport, width=8)
        e_pcport.grid(row=0, column=1, sticky="w")
        e_pcport.bind("<Return>", self._on_phonecamport_commit)
        e_pcport.bind("<FocusOut>", self._on_phonecamport_commit)
        self.frm_phonecamurl = ttk.Frame(pf)
        self.frm_phonecamurl.grid(row=1, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 2))
        self._set_link_list(self.frm_phonecamurl, "No está activa.", [])
        self.lbl_phonecamqr = ttk.Label(pf)
        self.lbl_phonecamqr.grid(row=2, column=0, padx=6, pady=(2, 4), sticky="w")
        ttk.Label(pf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Siempre activa: entra en el móvil a cualquiera de las direcciones de abajo "
                       "(con «/movil» o «/add» al final) y toca «Escanear»: en cuanto dé el permiso de "
                       "cámara, aquí mismo aparecerá un código QR para que lo lea con la propia cámara "
                       "del móvil -- en cuanto lo lea, se añade solo al mosaico, sin tocar nada más "
                       "aquí. La primera vez el navegador avisará de que la conexión «no es privada» "
                       "-- es normal (es tu propio cam-ui, no un sitio de verdad), toca «Avanzado» y "
                       "«Continuar». El sonido de su micro va en su propia pista. Desde un "
                       "ordenador (Chrome, Edge, Firefox, Safari), en esa misma página se puede "
                       "compartir su pantalla: entra con la contraseña de más abajo. Tener que ver el "
                       "QR en la pantalla del PC es lo que de verdad protege esto: nadie en la wifi "
                       "puede añadirse sin estar delante del ordenador (salvo con la contraseña de "
                       "más abajo, si pones una). Sin ningún móvil conectado no "
                       "consume apenas recursos (solo escucha en el puerto, igual que «En la red»)."
                  ).grid(row=3, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 4))
        self.btn_phonecam_cert = ttk.Button(
            pf, text="📲  Instalar certificado (solo iPhone/iPad)",
            command=self._phonecam_show_cert_dialog)
        self.btn_phonecam_cert.grid(row=4, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 6))
        self._live.add(str(self.btn_phonecam_cert))       # no toca nada de la grabación en marcha
        ttk.Label(pf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="En iPhone/iPad hace falta un paso más (botón de arriba, solo una vez): "
                       "Safari no deja usar la cámara ahí sin él, por mucho que se acepte el "
                       "aviso de «conexión no privada» -- eso basta para ver la página, pero no "
                       "para la cámara. En Android no hace falta nada de esto."
                  ).grid(row=5, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 4))
        self.btn_phonecam_devices = ttk.Button(
            pf, text="📱  Administrar dispositivos móviles",
            command=self._phonecam_show_devices_dialog)
        self.btn_phonecam_devices.grid(row=6, column=0, columnspan=3, sticky="w", padx=6,
                                       pady=(0, 6))
        self._live.add(str(self.btn_phonecam_devices))     # no toca nada de la grabación en marcha
        ttk.Label(pf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Un móvil que ya se emparejó una vez (con el QR de siempre) entra solo "
                       "la próxima vez que abra esa misma dirección, sin volver a leer ningún "
                       "código -- aquí se ven cuáles (tipo y última conexión), y se pueden "
                       "renombrar u «olvidar»."
                  ).grid(row=7, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 4))
        pwf = ttk.Frame(pf)
        pwf.grid(row=8, column=0, columnspan=3, sticky="w", padx=6, pady=(4, 2))
        ttk.Label(pwf, text="Contraseña").pack(side="left")
        self.e_phonecampass = ttk.Entry(pwf, textvariable=self.v_phonecampass, width=22, show="•")
        self.e_phonecampass.pack(side="left", padx=(8, 6))
        self.e_phonecampass.bind("<Return>", self._on_phonecampass_commit)
        self.e_phonecampass.bind("<FocusOut>", self._on_phonecampass_commit)
        self._live.add(str(self.e_phonecampass))            # no toca nada de la grabación en marcha
        self.v_phonecampass_show = tk.BooleanVar(value=False)
        chk_pw = ttk.Checkbutton(
            pwf, text="ver", variable=self.v_phonecampass_show,
            command=lambda: self.e_phonecampass.configure(
                show="" if self.v_phonecampass_show.get() else "•"))
        chk_pw.pack(side="left")
        self._live.add(str(chk_pw))
        ttk.Label(pf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Opcional: alternativa al QR. En la página del móvil, «🔑 Usar contraseña» "
                       "y esta misma contraseña lo añaden sin tener que leer nada en esta pantalla. "
                       "Vacía, solo con el QR. Quien la sepa y esté en la misma wifi puede añadir "
                       "su cámara: que no sea fácil de adivinar. Tras 5 intentos fallidos, ese "
                       "móvil tiene que esperar (cada vez más), y si fallan muchos a la vez, la "
                       "contraseña deja de aceptarse un rato (el QR sigue valiendo)."
                  ).grid(row=9, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 6))
        df = ttk.Labelframe(tab, text="Destino")
        df.pack(fill="x", **pad)
        ttk.Label(df, text="Carpeta").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(df, textvariable=self.v_dir, width=34).grid(row=0, column=1, pady=4)
        ttk.Button(df, text="...", width=3, command=self._pick_dir).grid(row=0, column=2, padx=4)
        ttk.Label(df, text="Nombre base").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(df, textvariable=self.v_name, width=34).grid(row=1, column=1, pady=4)
        sf = ttk.Labelframe(tab, text="Avanzado")
        sf.pack(fill="x", **pad)
        ttk.Label(sf, text="Sincronía").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Combobox(sf, textvariable=self.v_sync, values=[s[0] for s in SYNCS], width=28,
                     state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(sf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="«Reloj común» alinea todas las cámaras y el audio en una misma línea "
                       "de tiempo. «Marcas del dispositivo» se fía de la hora que da cada cámara: "
                       "con el motor de siempre, una que la dé mal frena todo el mosaico. Con el "
                       "motor nuevo no cuenta: siempre el reloj común."
                  ).grid(row=1, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 6))
        ttk.Checkbutton(sf, text="Motor nuevo: cada cámara por separado (recomendado)",
                        variable=self.v_hub).grid(row=2, column=0, columnspan=2, sticky="w",
                                                  padx=6, pady=(4, 0))
        ttk.Label(sf, style="Muted.TLabel", wraplength=380, justify="left",
                  text="Abre todas las cámaras a la vez, cada una por su lado: una lenta (10 fps), "
                       "una que se corta o la de otro PC ya no frenan a las demás, y reiniciar el "
                       "mosaico o empezar a grabar no vuelve a abrirlas. La de otro cam-ui se "
                       "alinea por la hora a la que se captó allí. Si algo va peor, desmárcalo "
                       "y vuelve el motor de siempre (un solo ffmpeg para todas)."
                  ).grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 6))

    # ------------------------------------------------------------ dispositivos
    def _refresh_devices(self, first=False):
        self._set_status("Buscando dispositivos…")

        def work():
            return list_devices(), list_screens(self.eng.ffmpeg)

        def done(res):
            if isinstance(res, Exception):
                self._set_status("No se pudieron listar los dispositivos: {0}".format(res))
                return
            known = self._known_alts()
            (self.vdevs, self.adevs), screens = res
            self.vdevs = label_devices(list(self.vdevs), known)   # cámaras iguales: cada una, su número
            if not self.vdevs:                          # plan B en el hilo principal
                self.vdevs = label_devices(list_video_pygrabber())
                log.info("pygrabber: %d camaras", len(self.vdevs))
            self.vdevs = list(self.vdevs) + list(self.net_cams.values()) + list(screens)
            self.vdev = dict((d["label"], d) for d in self.vdevs)
            self.adev = dict((d["label"], d) for d in self.adevs)
            self._apply_devices(first)

        self._bg(work, done)

    def _known_alts(self):
        """{nombre alternativo: etiqueta} de las cámaras USB ya vistas (ver label_devices)."""
        k = dict((c["alt"], lab) for lab, c in self._cam_mem.items() if c.get("alt"))
        k.update((d["alt"], d["label"]) for d in (self.vdevs or [])
                 if d.get("alt") and not d.get("net") and d.get("label"))
        return k

    def _apply_devices(self, first):
        cc = self._cam_mem
        for d in self.vdevs:
            lab = d["label"]
            if lab not in self.cams:
                self.cams[lab] = CamState(lab, cc.get(lab), self._cb)
        if first:
            self.order = [n for n in self._cfg.get("order", []) if n in self.vdev and
                          self.cams[n].use]
            real = [d for d in self.vdevs if not d.get("screen")]
            if not self._cfg and real:                       # primer arranque
                self.cams[real[0]["label"]].use = True
        self.order = [n for n in self.order if n in self.vdev and self.cams[n].use]
        for lab, cs in self.cams.items():
            if cs.use and lab in self.vdev and lab not in self.order:
                self.order.append(lab)
        self._recall_layout()
        vals = [NO_AUDIO] + [d["label"] for d in self.adevs]
        for cb in self.adev_cmbs:
            cb.config(values=vals)
        if first and not self._cfg.get("audio") and self.adevs:      # audio por defecto
            first_a = self.adevs[0]["label"]
            self.arow["L"].dev.set(first_a)
            self.arow["R"].dev.set(first_a)
            self.arow["L"].chan.set(_pair_label(CHANS, "left"))
            self.arow["R"].chan.set(_pair_label(CHANS, "right"))
        for ar in self.arow.values():
            if ar.dev.get() not in vals:
                ar.dev.set(NO_AUDIO)
        if self.sel not in self.order:
            self.sel = self.order[0] if self.order else None
        self._fill_tree()
        self._bind_detail()
        self._redraw_map()
        self._update_info()
        if not [d for d in self.vdevs if not d.get("screen")]:
            self._set_status("No se detectaron cámaras. Comprueba ffmpeg.exe y las cámaras.")
        elif self.order and not self.paused and not self.previewing:
            self._set_status("Iniciando la vista previa…")
            self.root.after(300, self._auto_preview)
        else:
            self._set_status("Listo. Marca al menos una cámara.")

    def _nodrv(self, lab):
        """¿Esa cámara no tiene driver ni modos de captura (una de red, una pantalla)?"""
        d = self.vdev.get(lab) or {}
        return bool(d.get("net") or d.get("screen"))

    def _add_net_cam(self):
        self._net_cam_dialog()

    def _edit_net_cam(self, label):
        self._net_cam_dialog(editing=label)

    def _rename_cam_state(self, old_label, new_label):
        """Mueve los ajustes (zoom, encuadre, color...) de una cámara de un nombre a otro, para
        cuando editar una cámara de red le cambia el nombre (y por tanto la etiqueta): se
        reconstruye el CamState con los mismos valores en vez de perderlos como si fuera otra
        cámara distinta."""
        old = self.cams.get(old_label)
        if old is None:
            return
        new_cs = CamState(new_label, old.to_cfg(), self._cb)
        new_cs.modes_tried = old.modes_tried
        new_cs.ok_modes = dict(old.ok_modes)
        new_cs.bad_modes = set(old.bad_modes)
        del self.cams[old_label]
        self.cams[new_label] = new_cs
        if old_label in self.order:
            self.order[self.order.index(old_label)] = new_label
        if self.sel == old_label:
            self.sel = new_label
        # la memoria de colocación también la conoce ya por su nombre nuevo
        self._cam_mem.pop(old_label, None)
        for e in self._layouts:
            e["order"] = [new_label if x == old_label else x for x in e["order"]]
        self._layouts = [e for e in self._layouts if len(set(e["order"])) == len(e["order"])]
        if self._layout_set and old_label in self._layout_set:
            self._layout_set = (self._layout_set - {old_label}) | {new_label}

    def _net_cam_dialog(self, editing=None, preset=None):
        """Cámara de red (http/https MJPEG o rtsp): el móvil con una app como IP Webcam, en la
        misma wifi, o la «salida en red» de otro PC con cam-ui. En pruebas: no hay forma de
        probarla aquí con un teléfono real. editing=<etiqueta>: se edita esa cámara ya añadida
        (doble clic en la lista) en vez de crear una nueva -- mismo diálogo, con el nombre y la
        URL ya puestos, conservando su sitio en el mosaico y sus ajustes (zoom, color...).
        preset (pack 64, desde el menú «Cámaras → Añadir»): "android" (la pantalla de un Android
        con ScreenStream) o "push" (recibir una emisión: iPhone/iPad, OBS)."""
        if self.recording or self.busy:
            self._set_status("Para añadir una cámara, para antes la grabación.")
            return
        cur = self.net_cams.get(editing) if editing else None
        if editing and cur is None:
            return
        top = tk.Toplevel(self.root)
        top.title("Editar cámara de red" if cur else "Añadir cámara de red")
        top.configure(bg=BG)
        top.transient(self.root)
        top.resizable(False, False)
        frm = ttk.Frame(top)
        frm.pack(fill="both", expand=True, padx=12, pady=12)
        ttk.Label(frm, text="Nombre").grid(row=0, column=0, sticky="w", pady=(0, 4))
        name_var = tk.StringVar(value=cur["name"] if cur else "Móvil")
        ttk.Entry(frm, textvariable=name_var, width=38).grid(row=0, column=1, pady=(0, 4))
        ttk.Label(frm, text="URL").grid(row=1, column=0, sticky="w")
        url_var = tk.StringVar(value=cur["spec"] if cur else "")
        e_url = ttk.Entry(frm, textvariable=url_var, width=38)
        e_url.grid(row=1, column=1)
        # (pack 63) «Recibir una emisión»: la pantalla de un iPhone/iPad (Larix Screencaster),
        # OBS... que emiten hacia este PC (ver _is_listen_spec)
        push = ttk.Frame(frm)
        push.grid(row=5, column=0, columnspan=2, sticky="we", pady=(4, 0))

        def listen_url():
            used = set()
            for lab, d in self.net_cams.items():
                if lab != editing and _is_listen_spec(d.get("spec")):
                    used.add(urllib.parse.urlsplit(d["spec"]).port or RTMP_LISTEN_PORT)
            port = RTMP_LISTEN_PORT
            while port in used:
                port += 1
            slug = re.sub(r"[^a-z0-9]+", "", (name_var.get() or "").lower()) or "cam"
            return "rtmp://0.0.0.0:{0}/live/{1}".format(port, slug[:24])

        def want_push():
            if name_var.get().strip() in ("", "Móvil"):
                name_var.set("iPhone")
            url_var.set(listen_url())
        ttk.Button(push, text="📡 Recibir una emisión (iPhone/iPad, OBS…)",
                   command=want_push).pack(anchor="w")
        push_info = ttk.Label(push, style="Muted.TLabel", wraplength=380, justify="left", text="")
        push_info.pack(anchor="w", pady=(4, 0))

        def show_push(*_a):
            u = url_var.get().strip()
            if not _is_listen_spec(u):
                push_info.config(text="")
                return
            hosts = _local_ips() or ["(la IP de este PC)"]
            push_info.config(text=(
                "cam-ui esperará la emisión. En el iPhone/iPad, con la app «Larix Screencaster» "
                "(gratis; en el plan gratuito corta a los 5 minutos), o en OBS, emite a:\n" +
                "\n".join("   " + listen_push_url(u, h) for h in hosts[:3]) +
                "\n(Windows puede preguntar si deja a ffmpeg usar la red: en redes privadas, sí.) "
                "Para la sincronía, abre la claqueta en ese aparato."))
        url_var.trace_add("write", show_push)
        show_push()
        ttk.Label(frm, style="Muted.TLabel", wraplength=380, justify="left",
                  text="La pantalla de un Android: con la app «ScreenStream» (modo MJPEG), basta su "
                       "dirección, p. ej. http://192.168.1.50:8080 (en modo RTSP, también con su "
                       "sonido: rtsp://192.168.1.50:8554/screen). "
                       "La dirección que da la app del móvil (p. ej. «IP Webcam» en Android): algo "
                       "como http://192.168.1.50:8080/video, o por rtsp "
                       "rtsp://192.168.1.50:8080/h264_ulaw.sdp. También vale la dirección de la "
                       "«salida en red» de otro PC con cam-ui -- la URL completa, terminada en "
                       "/stream.mjpg (algo como http://192.168.1.50:8554/stream.mjpg) -- para "
                       "encadenar varios equipos. El otro aparato y este ordenador deben estar "
                       "en la misma red wifi, y el otro PC debe tener «En la red» activada (los "
                       "otros cam-ui de la red aparecen solos en la lista; su sonido se graba en "
                       "su propia pista). Si esta cámara va lenta o a tirones: aquí no se puede "
                       "elegir la resolución con la que llega, pero si el origen es otro PC con "
                       "cam-ui, en SU Ajustes → «En la red» → tamaño se puede bajar la que manda "
                       "-- pesa menos de recibir aquí sin tocar nada en este equipo."
                  ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 10))
        err = ttk.Label(frm, text="", foreground="#ff6b6b", background=BG)
        err.grid(row=3, column=0, columnspan=2, sticky="w")
        bar = ttk.Frame(frm)
        bar.grid(row=6, column=0, columnspan=2, sticky="e", pady=(8, 0))
        self._net_dlg = dict(top=top, name=name_var, url=url_var, push_info=push_info, err=err)
        if preset == "android" and not cur:
            name_var.set("Android")
            url_var.set("http://")
            e_url.focus_set()
            e_url.icursor("end")
        elif preset == "push" and not cur:
            name_var.set("iPhone")
            want_push()

        def ok():
            name = name_var.get().strip() or "Móvil"
            url = url_var.get().strip()
            if not _is_net_spec(url):
                err.config(text="La URL debe empezar por http://, https://, rtsp://, rtmp:// o srt://")
                return
            if _is_listen_spec(url):
                port = urllib.parse.urlsplit(url).port or RTMP_LISTEN_PORT
                for lab, d in self.net_cams.items():
                    if lab != editing and _is_listen_spec(d.get("spec")) and \
                            (urllib.parse.urlsplit(d["spec"]).port or RTMP_LISTEN_PORT) == port:
                        err.config(text="Ya hay otra emisión esperando en el puerto {0}: usa otro."
                                   .format(port))
                        return
            label = base = ("📡 " if _is_listen_spec(url) else "🌐 ") + name
            n = 2
            while label in self.vdev and not self.vdev[label].get("net"):
                label = "{0} #{1}".format(base, n)
                n += 1
            if editing and label != editing:
                self.net_cams.pop(editing, None)
                self._rename_cam_state(editing, label)
            self.net_cams[label] = {"name": name, "alt": None, "label": label, "spec": url,
                                    "net": True}
            top.destroy()
            self._refresh_devices()
            if editing:
                self._set_status("Cámara de red «{0}» actualizada.".format(name))
            else:
                self._set_status("Cámara de red «{0}» añadida; márcala en la lista para usarla.".format(name))

        ttk.Button(bar, text="Cancelar", command=top.destroy).pack(side="right")
        ttk.Button(bar, text="Guardar" if cur else "Añadir", command=ok).pack(side="right", padx=(0, 6))
        e_url.focus_set()
        if cur:
            e_url.select_range(0, "end")
        top.bind("<Return>", lambda e: ok())
        top.bind("<Escape>", lambda e: top.destroy())
        try:
            px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
            top.geometry("+{0}+{1}".format(px + 60, py + 60))
        except Exception:
            pass

    def _del_net_cam(self):
        lab = self.sel
        if not lab or not self.vdev.get(lab, {}).get("net") or self.recording or self.busy:
            return
        if not messagebox.askokcancel("Quitar cámara de red", "¿Quitar «{0}»?".format(lab)):
            return
        self.net_cams.pop(lab, None)
        self._refresh_devices()
        self._set_status("Cámara de red quitada.")

    def _fill_tree(self):
        self.tree.delete(*self.tree.get_children())
        for d in self.vdevs:
            lab = d["label"]
            self.tree.insert("", "end", iid=lab,
                             values=("☑" if self.cams[lab].use else "☐", lab))
        if self.sel in self.vdev:
            self._set_tree_sel(self.sel)

    def _tree_click(self, e):
        if self.recording or self.busy:
            return "break"
        row = self.tree.identify_row(e.y)
        col = self.tree.identify_column(e.x)
        if row and col == "#1":
            cs = self.cams[row]
            cs.use = not cs.use
            if cs.use and row not in self.order:
                self.order.append(row)
                self.sel = row
            elif not cs.use and row in self.order:
                self.order.remove(row)
                if self.sel == row:
                    self.sel = self.order[0] if self.order else None
            self.tree.set(row, "use", "☑" if cs.use else "☐")
            self._bind_detail()
            self._on_change()
            return "break"

    def _tree_double_click(self, e):
        """Doble clic en una cámara de red (añadida a mano): la abre para editar nombre/URL,
        igual que al añadirla -- en vez de tener que quitarla y volver a crearla (se pierden
        el zoom, el encuadre y el color si se hace así)."""
        if self.recording or self.busy:
            return "break"
        row = self.tree.identify_row(e.y)
        col = self.tree.identify_column(e.x)
        if row and col == "#2" and self.vdev.get(row, {}).get("net"):
            self._edit_net_cam(row)
            return "break"

    def _tree_select(self, _e=None):
        # <<TreeviewSelect>> también se dispara al cambiar la selección por código:
        # sin estas guardas, _select -> selection_set -> _tree_select -> ... en bucle.
        if self._sel_guard:
            return
        s = self.tree.selection()
        if s and s[0] in self.order and s[0] != self.sel:
            self._select(s[0])

    def _set_tree_sel(self, lab):
        try:
            if tuple(self.tree.selection()) == (lab,):
                return
            self._sel_guard = True
            self.tree.selection_set(lab)
        finally:
            self.root.after(80, lambda: setattr(self, "_sel_guard", False))

    def _detect_modes(self):
        cs = self.cams.get(self.sel)
        if not cs or self.previewing or self.busy:
            if self.previewing:
                self._set_status("Detén la vista previa para detectar los modos de la cámara.")
            return
        if self._nodrv(self.sel):
            self._set_status("Las cámaras de red y las pantallas no tienen modos de captura que "
                             "detectar.")
            return
        spec = self.vdev[self.sel]["spec"]
        lab = self.sel
        self._set_status("Consultando modos de captura de «{0}»…".format(lab))

        def done(res):
            modes = res if isinstance(res, list) else []
            cs.modes = modes
            self.w_mode.config(values=["Auto"] + modes)
            self._set_status("{0} modos detectados.".format(len(modes)) if modes
                             else "La cámara no informó de modos; se usará «Auto».")

        self._bg(lambda: list_camera_modes(spec), done)

    def _probe_modes(self):
        """Abre la cámara con cada uno de sus modos para ver cuáles funcionan de verdad y
        cuántos fps entregan (lo que anuncia el driver y lo que da no siempre coinciden)."""
        cs = self.cams.get(self.sel)
        if not cs or self.busy or self.recording or self.sel not in self.vdev:
            if self.recording:
                self._set_status("No se pueden probar modos mientras se graba.")
            return
        if self._nodrv(self.sel):
            self._set_status("Las cámaras de red y las pantallas no tienen modos de captura que "
                             "probar.")
            return
        spec, lab = self.vdev[self.sel]["spec"], self.sel
        if not messagebox.askokcancel(
                "Probar modos",
                "Se abrirá «{0}» con cada uno de sus modos unos segundos (puede tardar medio minuto) "
                "para ver cuáles funcionan y cuántos fps dan de verdad.\n\nLa vista previa se detiene "
                "mientras tanto. Con poca luz las cámaras baratas bajan los fps: enciende una luz antes "
                "de probar.".format(lab)):
            return
        resume = self.previewing and not self.paused
        self.previewing = False
        self._set_status("Probando los modos de «{0}»…".format(lab))

        def work():
            self.eng.release_devices()
            time.sleep(RELEASE_GAP)
            modes = list(cs.modes) or list_camera_modes(spec)
            prog = lambda i, n, m: self._tray_q.append(("probe_prog", (lab, i, n, m)))
            return modes, probe_modes(self.eng.ffmpeg, spec, modes, progress=prog)

        def done(res):
            if isinstance(res, tuple):
                self._probe_apply(lab, cs, *res)
            else:
                self._set_status("No se pudieron probar los modos: {0}".format(res))
            if resume and not self._idle_mini():
                self._start_preview(auto=True)

        self._bg(work, done)

    def _probe_apply(self, lab, cs, modes, results):
        good = {r["mode"]: r["fps"] for r in results if r["fps"] > 0}
        works = {mode_key(m) for m in good}
        dead = {mode_key(r["mode"]) for r in results if r["fps"] <= 0} - works
        cs.modes_tried = True
        cs.ok_modes = good
        cs.bad_modes = {m for m in modes if mode_key(m) in dead}
        cs.modes = [m for m in modes if m not in cs.bad_modes]
        if cs.mode.get() in cs.bad_modes:
            self._loading = True
            try:
                cs.mode.set("Auto")
            finally:
                self._loading = False
        if self.sel == lab:
            self.w_mode.config(values=["Auto"] + cs.modes)
        pick = pick_auto_mode(cs.modes, self._fps(), ok=cs.ok_modes)
        L = ["PRUEBA DE MODOS  ·  «{0}»".format(lab), ""]
        for r in results:
            L.append("  {0:<34} {1}".format(r["mode"], "✓ {0:.1f} fps reales".format(r["fps"]) if r["fps"] > 0
                                           else "✗ no funciona"))
        L += ["", "RESULTADO"]
        L.append("  • «Auto» usará: {0}".format(pick or "el modo de fábrica del driver"))
        if cs.bad_modes:
            L.append("  • Descartados (la cámara los anuncia pero no los abre): {0}".format(
                ", ".join(sorted({mode_key(m).replace('|', ' ') for m in cs.bad_modes}))))
        slow = [r for r in results if r["fps"] > 0 and r["fps"] < 0.75 * float(
            _MODE_PARSE.match(r["mode"]).group(2))]
        if slow:
            L.append("  • Entregan menos fps de los que anuncian: {0}. Suele ser poca luz (exposición "
                     "larga): prueba con más luz o con un modo de menos fps (se probaron los de 15/10 "
                     "fps cuando hacía falta).".format(", ".join(r["mode"].split(" [")[0] for r in slow)))
        if not results:
            L.append("  • La cámara no informó de modos; se usará el modo de fábrica del driver.")
        log.info("prueba de modos:\n%s", "\n".join(L))
        self._set_status("Prueba de modos terminada: «Auto» usará {0}.".format(pick or "el modo de fábrica"))
        self._show_report("\n".join(L), "Prueba de modos")

    def _reset_cam(self):
        cs = self.cams.get(self.sel)
        if cs and not self.recording:
            cs.reset()

    def _reset_frame(self):
        cs = self.cams.get(self.sel)
        if cs and not self.recording:
            cs.reset_frame()

    def _reset_color(self):
        cs = self.cams.get(self.sel)
        if cs:
            cs.reset_color()

    def _copy_color_all(self):
        cs = self.cams.get(self.sel)
        if not cs:
            return
        vals = cs.color_values()
        for lab in self.order:
            o = self.cams.get(lab)
            if o is not None and o is not cs:
                for k, v in vals.items():
                    o.color[k].set(v)
        self._set_status("Color copiado a todas las cámaras.")

    def _cur_set(self, name, value):
        cs = self.cams.get(self.sel)
        if cs and not self.recording:
            getattr(cs, name).set(value)

    def _cur_color_set(self, key, value):
        cs = self.cams.get(self.sel)
        if cs:
            cs.color[key].set(value)

    # ------------------------------------------------------------ panel de cámara
    def _select(self, lab):
        self.sel = lab
        if self.editing and lab in self.order and lab != self.editing and not self.recording:
            self.editing = lab                       # el encuadre sigue a la cámara elegida
            self._schedule_restart()
        self._bind_detail()
        self._redraw_map()
        if lab in self.vdev and self.tree.exists(lab):
            self._set_tree_sel(lab)

    def _pick_from(self, var):
        lab = var.get()
        if lab in self.order:
            self._select(lab)

    @staticmethod
    def _set_state(w, enabled):
        try:
            w.state(["!disabled"] if enabled else ["disabled"])
        except Exception:
            pass

    def _bind_detail(self):
        cs = self.cams.get(self.sel) if self.sel in self.order else None
        self.det.config(text="3 · Ajustes de «{0}»".format(self.sel) if cs
                        else "3 · Ajustes de la cámara seleccionada")
        d = self._dummy
        self.w_h.config(variable=cs.h if cs else d["b"])
        self.w_v.config(variable=cs.v if cs else d["b"])
        self.w_feat.config(variable=cs.feat if cs else d["b"])
        self.w_rot.config(textvariable=cs.rot if cs else d["s"])
        self.w_delay.config(textvariable=cs.delay if cs else d["i"])
        self.w_mode.config(textvariable=cs.mode if cs else d["s"],
                           values=["Auto"] + (cs.modes if cs else []))
        self.w_tile.config(textvariable=cs.tile if cs else d["s"])
        self.sc_zoom.config(variable=cs.zoom if cs else d["d"])
        self.sc_cx.config(variable=cs.cx if cs else d["d"])
        self.sc_cy.config(variable=cs.cy if cs else d["d"])
        for key, sc in self.color_sc.items():
            sc.config(variable=cs.color[key] if cs else d["d"])
        free = bool(cs) and not self.recording
        for w in self.det_widgets + self.frame_widgets:
            self._set_state(w, free)
        for w in self.color_widgets:
            self._set_state(w, bool(cs))               # el color se puede tocar grabando
        is_net = bool(cs) and self.vdev.get(self.sel, {}).get("net")
        nodrv = bool(cs) and self._nodrv(self.sel)
        self._set_state(self.w_driver, free and not nodrv)
        self._set_state(self.w_detect, free and not nodrv)
        self._set_state(self.w_probe, free and not nodrv)
        self._set_state(self.btn_net_del, bool(cs) and is_net and not self.recording)
        self.w_edit.config(text="✔   Terminar el encuadre" if self.editing
                           else "✂   Encuadrar sobre la imagen…")
        labs = list(self.order)
        for cb, var in self._pickers:
            cb.config(values=labs)
            var.set(self.sel if self.sel in labs else "")
        self._update_frame_labels()
        self._update_color_labels()

    def _update_frame_labels(self):
        cs = self.cams.get(self.sel) if self.sel in self.order else None
        if not cs:
            for lbl in (self.lbl_zoom, self.lbl_cx, self.lbl_cy):
                lbl.config(text="")
            return
        self.lbl_zoom.config(text="{0:.0f}%".format(_getf(cs.zoom, 100)))
        self.lbl_cx.config(text="{0:.0f}%".format(_getf(cs.cx, 50)))
        self.lbl_cy.config(text="{0:.0f}%".format(_getf(cs.cy, 50)))

    def _update_color_labels(self):
        cs = self.cams.get(self.sel) if self.sel in self.order else None
        for key, lbl in self.color_lbl.items():
            lbl.config(text="{0:+.0f}".format(_getf(cs.color[key])) if cs else "")

    # ------------------------------------------------------------ geometría del mosaico
    def _canvas(self):
        if getattr(self, "_rec_canvas", None):       # grabando en trozos: mismo tamaño
            return tuple(self._rec_canvas)
        for lab, a, b in ASPECTS:
            if lab == self.v_canvas.get():
                return (a, b)
        return None                                  # «Adaptado al contenido»

    def _cwidth(self):
        if getattr(self, "_rec_canvas", None):
            return int(self._rec_canvas[0])
        return _even(max(320, min(3840, _geti(self.v_cwidth, 1280))))

    def _quiet_set(self, var, value):
        old, self._loading = self._loading, True
        try:
            var.set(value)
        finally:
            self._loading = old

    def _geometry(self):
        """Reparto actual de celdas: {W, H, tiles, rows, auto, labels, transpose} o None."""
        labs = [l for l in self.order if l in self.cams]
        n = len(labs)
        if not n:
            return None
        aspects = [self.cams[l].tile_aspect() for l in labs]
        canvas, width, trans = self._canvas(), self._cwidth(), bool(self.v_trans.get())
        rows = parse_structure(self.v_struct.get(), n)
        auto = rows is None
        if auto:
            if self.v_struct.get() != AUTO:          # elegida para otro nº de cámaras
                self._quiet_set(self.v_struct, AUTO)
            return self._auto_geometry(labs)
        g = layout_tiles(aspects, rows, width, trans, canvas)
        g.update(rows=rows, auto=auto, labels=labs, transpose=trans)
        return g

    def _featured(self, labs):
        """Las cámaras ★ destacadas de labs, en su orden (como mucho FEAT_MAX)."""
        return [l for l in labs if l in self.cams and self.cams[l].feat.get()][:FEAT_MAX]

    def _auto_geometry(self, labs):
        """Disposición «Auto»: la que mejor encaja; con cámaras ★ destacadas, esas van primero y
        más grandes (ver layout_featured)."""
        canvas, width = self._canvas(), self._cwidth()
        feats = self._featured(labs)
        if feats and len(labs) > len(feats):
            labs = feats + [l for l in labs if l not in feats]
            g = layout_featured([self.cams[l].tile_aspect() for l in labs], len(feats), width,
                                canvas)
        else:
            aspects = [self.cams[l].tile_aspect() for l in labs]
            rows, trans = best_layout(aspects, width, canvas)
            g = layout_tiles(aspects, rows, width, trans, canvas)
            g.update(rows=rows, transpose=trans)
        g.update(auto=True, labels=labs)
        return g

    def _on_feat(self, lab):
        """★ de una cámara: como mucho FEAT_MAX a la vez; se nota con la disposición «Auto»."""
        if self._loading:
            return
        cs = self.cams.get(lab)
        if cs is None:
            return
        if cs.feat.get():
            others = [l for l in self.order if l != lab and l in self.cams and self.cams[l].feat.get()]
            if len(others) >= FEAT_MAX:
                self._quiet_set(cs.feat, False)
                self._set_status("Como mucho {0} cámaras destacadas: quítale la ★ a «{1}» o a «{2}» "
                                 "primero.".format(FEAT_MAX, others[0], others[1]))
                return
            if parse_structure(self.v_struct.get(), len(self.order)) is not None:
                self._set_status("★ «{0}» destacada: se nota con la disposición «Auto» (la "
                                 "primera de la galería).".format(lab))
        self._on_change()

    # ------------------------------------------------------------ galería de disposiciones
    GAL_W, GAL_H, GAL_GAP, GAL_COLS = 46, 34, 6, 7

    def _thumb(self, c, x, y, g, sel, text=None):
        w, h = self.GAL_W, self.GAL_H
        c.create_rectangle(x, y, x + w, y + h, fill="#26406e" if sel else BG,
                           outline=ACC if sel else LINE, width=2 if sel else 1)
        top = 9 if text else 0               # la miniatura «Auto» deja sitio a su rótulo
        s = min((w - 8) / float(g["W"]), (h - 8 - top) / float(g["H"]))
        ox, oy = x + (w - g["W"] * s) / 2.0, y + top + (h - top - g["H"] * s) / 2.0
        for i, (tx, ty, tw, th) in enumerate(g["tiles"]):
            x0, y0 = ox + tx * s, oy + ty * s
            x1, y1 = x0 + tw * s, y0 + th * s
            c.create_rectangle(x0 + .5, y0 + .5, x1 - .5, y1 - .5, fill=PANEL2 if not sel else "#3a5f9e",
                               outline=MUTED)
            if x1 - x0 > 9 and y1 - y0 > 9:
                c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=str(i + 1), fill=FG,
                              font=("Segoe UI", 7, "bold"))
        if text:
            c.create_text(x + w / 2, y + 5, text=text, fill=WARN, font=("Segoe UI", 6, "bold"))

    def _redraw_gallery(self, g):
        c = self.gal
        c.delete("all")
        self._gal_hits = []
        if not g:
            c.config(height=44)
            return
        labs = [l for l in self.order if l in self.cams]        # orden normal (sin ★ delante)
        aspects = [self.cams[l].tile_aspect() for l in labs]
        canvas, width = self._canvas(), self._cwidth()
        ag = g if g["auto"] else self._auto_geometry(labs)
        cells = [(None, None, ag, "AUTO ★" if ag.get("feat") else "AUTO")]
        for (cp, t, gg) in layout_options(aspects, width, canvas):
            cells.append((cp, t, gg, None))
        step_x, step_y = self.GAL_W + self.GAL_GAP, self.GAL_H + self.GAL_GAP
        rows_n = (len(cells) + self.GAL_COLS - 1) // self.GAL_COLS
        c.config(height=rows_n * step_y + 4)
        cur = list(g["tiles"])
        marked = False
        for k, (cp, t, gg, txt) in enumerate(cells):
            x, y = 2 + (k % self.GAL_COLS) * step_x, 2 + (k // self.GAL_COLS) * step_y
            if cp is None:
                sel = g["auto"]
            else:
                sel = (not g["auto"]) and (not marked) and list(gg["tiles"]) == cur
                marked = marked or sel
            self._thumb(c, x, y, gg, sel, txt)
            self._gal_hits.append((x, y, x + self.GAL_W, y + self.GAL_H, cp, t, gg))

    def _gal_hit(self, e):
        for h in self._gal_hits:
            if h[0] <= e.x <= h[2] and h[1] <= e.y <= h[3]:
                return h
        return None

    def _gal_click(self, e):
        if self.recording:
            return
        h = self._gal_hit(e)
        if h is None:
            return
        cp, t = h[4], h[5]
        if cp is None:
            self.v_struct.set(AUTO)
        else:
            self.v_trans.set(bool(t))
            self.v_struct.set(structure_label(cp))
        self._redraw_map()

    # ------------------------------------------------------------ mapa del mosaico
    def _redraw_map(self):
        c = self.map
        c.delete("all")
        self._map_rects = []
        Wc, Hc = 372, 176
        g = self._geometry()
        self._redraw_gallery(g)
        if not g:
            c.create_text(Wc / 2, Hc / 2, text="Marca al menos una cámara", fill=MUTED,
                          font=("Segoe UI", 9))
            return
        s = min((Wc - 10) / float(g["W"]), (Hc - 10) / float(g["H"]))
        ox, oy = (Wc - g["W"] * s) / 2.0, (Hc - g["H"] * s) / 2.0
        c.create_rectangle(ox, oy, ox + g["W"] * s, oy + g["H"] * s, fill="#0b0c0f", outline=LINE)
        for idx, (x, y, w, h) in enumerate(g["tiles"]):
            x0, y0, x1, y1 = ox + x * s, oy + y * s, ox + (x + w) * s, oy + (y + h) * s
            self._map_rects.append((x0, y0, x1, y1))
            lab = g["labels"][idx]
            cs = self.cams.get(lab)
            sel = (lab == self.sel)
            c.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y1 - 1, fill="#2f4f86" if sel else PANEL2,
                               outline=ACC if sel else LINE, width=2 if sel else 1)
            c.create_text(x0 + 5, y0 + 3, anchor="nw",
                          text=str(idx + 1) + (" ★" if g.get("feat") and idx < g["feat"][0] else ""),
                          fill=WARN, font=("Segoe UI", 11, "bold"))
            wpx = x1 - x0
            if wpx >= 60 and y1 - y0 >= 40:
                nch = max(4, int((wpx - 10) / 5.4))
                c.create_text((x0 + x1) / 2, (y0 + y1) / 2 + 2,
                              text=lab if len(lab) <= nch else lab[:nch - 1] + "…", fill=FG,
                              font=("Segoe UI", 8), width=wpx - 8)
            if wpx > 64:
                c.create_text(x0 + 5, y1 - 3, anchor="sw", text="{0}×{1}".format(w, h),
                              fill=MUTED, font=("Segoe UI", 7))
            if cs:
                flags = []
                if cs.h.get():
                    flags.append("H")
                if cs.v.get():
                    flags.append("V")
                if cs.rot.get() != "0°":
                    flags.append(cs.rot.get())
                if cs.tile_ratio() or _getf(cs.zoom, 100) > 100.5:
                    flags.append("✂")
                if any(abs(v) > 0.5 for v in cs.color_values().values()):
                    flags.append("◐")
                if flags:
                    c.create_text(x1 - 4, y1 - 3, anchor="se", text=" ".join(flags),
                                  fill=MUTED, font=("Segoe UI", 8))

    def _map_hit(self, x, y):
        for i, (x0, y0, x1, y1) in enumerate(self._map_rects):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    def _map_press(self, e):
        if self.recording or self.busy:
            return
        i = self._map_hit(e.x, e.y)
        if i is not None and i < len(self.order):
            self._drag_src = i
            self._select(self.order[i])
        else:
            self._drag_src = None

    def _map_release(self, e):
        if self.recording or self.busy or self._drag_src is None:
            return
        j = self._map_hit(e.x, e.y)
        i, self._drag_src = self._drag_src, None
        if j is not None and j < len(self.order) and j != i:
            self.order[i], self.order[j] = self.order[j], self.order[i]
            self._redraw_map()
            self._on_change()

    def _map_double(self, e):
        i = self._map_hit(e.x, e.y)
        if i is not None and i < len(self.order):
            self._drag_src = None
            self._enter_edit(self.order[i])

    def _move(self, delta):
        if self.recording or self.sel not in self.order:
            return
        i = self.order.index(self.sel)
        j = i + delta
        if 0 <= j < len(self.order):
            self.order[i], self.order[j] = self.order[j], self.order[i]
            self._redraw_map()
            self._on_change()

    # ------------------------------------------------------------ encuadre sobre la imagen
    def _schedule_restart(self, delay=60):
        if self._restart_job:
            try:
                self.root.after_cancel(self._restart_job)
            except Exception:
                pass
        self._restart_job = self.root.after(delay, self._auto_preview)

    def _edit_toggle(self):
        if self.editing:
            self._exit_edit()
        elif self.sel in self.order:
            self._enter_edit(self.sel)

    def _enter_edit(self, lab):
        if self.recording or lab not in self.order or lab not in self.cams:
            return
        self.editing = lab
        self.paused = False
        self._select(lab)
        try:
            self.nb.select(self.tab_frame)
        except Exception:
            pass
        if self._ov_btn is None:
            self._ov_btn = ttk.Button(self.view, text="✔  Listo  (Esc)", style="Accent.TButton",
                                      command=self._exit_edit)
            self._ov_btn.place(relx=1.0, x=-12, y=12, anchor="ne")
        self._bind_detail()
        self._refresh_buttons()
        self._set_status(self._edit_hint())
        self._last_fc = -1
        self._schedule_restart()

    def _exit_edit(self):
        if not self.editing:
            return
        self.editing = None
        if self._ov_btn is not None:
            try:
                self._ov_btn.destroy()
            except Exception:
                pass
            self._ov_btn = None
        self.view.delete("ov")
        self._edit_drag = None
        self._bind_detail()
        self._refresh_buttons()
        self._redraw_map()
        self._update_info()
        self._set_status("Encuadre aplicado.")
        self._last_fc = -1
        if not self.recording:
            self._schedule_restart()

    def _edit_hint(self):
        return ("Encuadre de «{0}»: arrastra el marco para moverlo, rueda del ratón = zoom, "
                "Esc para terminar.".format(self.editing))

    def _calc_img_rect(self):
        m = self.eng.meta
        w, h = m.get("pw"), m.get("ph")
        vw, vh = self.view.winfo_width(), self.view.winfo_height()
        if not w or not h or vw < 4 or vh < 4:
            return None
        nw, nh = fit_size(w, h, vw, vh, grow=self.mode == "fullscreen")
        return ((vw - nw) / 2.0, (vh - nh) / 2.0, nw, nh)

    def _edit_window(self):
        """(cs, S, T, x0, y0, fw, fh) de la cámara en edición."""
        cs = self.cams.get(self.editing)
        if not cs:
            return None
        S, T = cs.source_aspect(), cs.tile_aspect()
        x0, y0, fw, fh = window_rect(S, T, _getf(cs.zoom, 100), _getf(cs.cx, 50), _getf(cs.cy, 50))
        return cs, S, T, x0, y0, fw, fh

    def _redraw_overlay(self):
        v = self.view
        v.delete("ov")
        r = self._img_rect = self._calc_img_rect() if (self.previewing or self.recording) else None
        if not r:
            return
        ix, iy, nw, nh = r
        if self.editing:
            ew = self._edit_window()
            if not ew:
                return
            cs, S, T, x0, y0, fw, fh = ew
            X0, Y0, X1, Y1 = ix + x0 * nw, iy + y0 * nh, ix + (x0 + fw) * nw, iy + (y0 + fh) * nh
            v.create_image(ix, iy, anchor="nw", tags="ov",
                           image=self._dim_photo(nw, nh, x0 * nw, y0 * nh, (x0 + fw) * nw, (y0 + fh) * nh))
            for k in (1, 2):                         # regla de los tercios
                v.create_line(X0 + (X1 - X0) * k / 3.0, Y0, X0 + (X1 - X0) * k / 3.0, Y1,
                              fill="#ffffff", stipple="gray50", tags="ov")
                v.create_line(X0, Y0 + (Y1 - Y0) * k / 3.0, X1, Y0 + (Y1 - Y0) * k / 3.0,
                              fill="#ffffff", stipple="gray50", tags="ov")
            v.create_rectangle(X0, Y0, X1, Y1, outline=WARN, width=2, tags="ov")
            tid = v.create_text(ix + 14, iy + 12, anchor="nw", fill=WARN, tags="ov",
                                font=("Consolas", 10, "bold"),
                                text="ENCUADRE · {0} · zoom {1:.0f}% · celda {2:.2f}:1".format(
                                    self.editing[:28], _getf(cs.zoom, 100), T))
            bb = v.bbox(tid)
            if bb:
                rid = v.create_rectangle(bb[0] - 6, bb[1] - 3, bb[2] + 6, bb[3] + 3, fill="#000000",
                                         outline="#3a3f48", tags="ov")
                v.tag_lower(rid, tid)
            return
        # modo normal: marca de la cámara elegida
        m = self.eng.meta
        if self.sel in self._run_labels and m.get("tiles") and m.get("W") and \
                self.mode != "fullscreen":          # (en pantalla completa, solo mirar)
            i = self._run_labels.index(self.sel)
            if i < len(m["tiles"]):
                sc = nw / float(m["W"])
                tx, ty, tw, th = m["tiles"][i]
                v.create_rectangle(ix + tx * sc + 1, iy + ty * sc + 1, ix + (tx + tw) * sc - 1,
                                   iy + (ty + th) * sc - 1, outline=ACC, width=2, tags="ov")
        self._draw_tile_info(v, ix, iy, nw)
        self._draw_sync_marks(v, ix, iy, nw)

    def _draw_sync_marks(self, v, ix, iy, nw):
        """«Sincronizar», grabando la prueba: sobre cada casilla, «✓ lista» o «falta» (ver
        SyncLive), para saber a qué cámara falta enseñarle el móvil. Solo en la vista previa."""
        s = getattr(self, "_sync", None)
        live = (s or {}).get("live")
        m = self.eng.meta
        if live is None or not s.get("recording") or not m.get("tiles") or not m.get("W"):
            return
        sc = nw / float(m["W"])
        for i, (tx, ty, tw, th) in enumerate(m["tiles"]):
            if i >= len(self._run_labels):
                break
            ok = self._run_labels[i] in live.ok
            size = int(max(12, min(40, th * sc * 0.16)))
            tid = v.create_text(ix + (tx + tw / 2.0) * sc, iy + ty * sc + 8, anchor="n",
                                text="✓ lista" if ok else "falta", tags=("ov", "syncmark"),
                                fill="#3ddc84" if ok else WARN,
                                font=("Segoe UI", -size if ok else -max(11, size * 2 // 3), "bold"))
            bb = v.bbox(tid)
            if bb:
                rid = v.create_rectangle(bb[0] - 8, bb[1] - 3, bb[2] + 8, bb[3] + 3, fill="#000000",
                                         outline="#3ddc84" if ok else "", width=2, tags="ov")
                v.tag_lower(rid, tid)

    def _draw_tile_info(self, v, ix, iy, nw):
        """Rótulo abajo de cada casilla, SOLO en la vista previa (es dibujo de la ventana: no sale
        en la grabación, ni en la cámara virtual, ni en «En la red»): de qué cámara se trata, cómo
        llega (local, red, móvil, otro cam-ui), su resolución real y a cuántos fps."""
        m = self.eng.meta
        if not m.get("tiles") or not m.get("W"):
            return
        if self._tinfo_font is None:
            import tkinter.font as tkfont
            self._tinfo_font = tkfont.Font(family="Segoe UI", size=-11)
        f = self._tinfo_font
        sc = nw / float(m["W"])
        infos = self._tile_infos()
        for i, (tx, ty, tw, th) in enumerate(m["tiles"]):
            if i >= len(infos):
                break
            name, parts, warn = infos[i]
            maxw = tw * sc - 12
            if maxw < 40 or th * sc < 30:
                continue
            one = "  ·  ".join([name] + parts)
            if f.measure(one) <= maxw:
                text = one
            else:                      # en dos líneas; si aún no cabe, se cae el tamaño
                parts = list(parts)
                while len(parts) > 2 and f.measure("  ·  ".join(parts)) > maxw:
                    parts.pop()
                text = "\n".join(_fit_text(f, t, maxw) for t in (name, "  ·  ".join(parts)))
            tid = v.create_text(ix + tx * sc + 7, iy + (ty + th) * sc - 5, anchor="sw", text=text,
                                fill=WARN if warn else "#e9ecf0", font=f, tags="ov")
            bb = v.bbox(tid)
            if bb:
                rid = v.create_rectangle(bb[0] - 4, bb[1] - 2, bb[2] + 4, bb[3] + 1, fill="#000000",
                                         outline="", tags="ov")
                v.tag_lower(rid, tid)

    def _tile_infos(self):
        """[(nombre, [cómo llega, fps, tamaño], ¿aviso?)] por casilla; se recalcula como mucho 2
        veces por segundo."""
        now = time.time()
        if now - self._tinfo_t < 0.5 and len(self._tinfo) == len(self._run_labels):
            return self._tinfo
        self._tinfo_t = now
        sizes, _f = self.eng.input_info()
        hubinfo = self.hub.info() if self.eng.hub_on else {}
        cams = (self._run_plan or {}).get("cams") or []
        out = []
        for i, lab in enumerate(self._run_labels):
            c = cams[i] if i < len(cams) else {}
            spec = (c.get("spec") or "").strip()
            sid = self._phone_sid_of(spec)
            it = hubinfo.get(i)
            reader = it[2].reader if it else ""
            kind = ("móvil (wifi)" if sid or reader == "móvil" else
                    "otro cam-ui" if reader == "camui" else
                    "red" if _is_net_spec(spec) else "local")
            name = lab
            if kind == "otro cam-ui":
                # «cam-ui@Omen» en vez de «🌐 Omen · otro cam-ui» (como «enviando a cam-ui@…» en
                # la página del móvil): el nombre que tiene aquí, sin el icono de la lista
                nc = self.net_cams.get(lab) or {}
                host = str(nc.get("name") or re.sub(r"^[^\w(]+", "", lab)).strip() or lab
                name, kind = "cam-ui@" + host, None
            state, fps, approx = "", None, False
            if it:
                src = it[2]
                last = src._arr[-1] if src._arr else None
                if src.state == "down" or (last is not None and now - last > HUB_HOLD_SECONDS):
                    state = "sin señal"
                elif src.state == "starting":
                    state = "iniciando…"
                fps = src.fps()
            elif c.get("_offline"):
                state = "sin señal"
            elif sid:
                fps = self.phonecam.session_fps(sid)
                if fps == 0.0:
                    state = "sin señal"
            else:
                fps, approx = self._tile_fps(i), True
            parts = [kind] if kind else []
            if state:
                parts.append(state)
            else:
                if fps is not None:
                    parts.append(("~{0:.0f} fps" if approx else "{0:.0f} fps").format(fps)
                                 if fps >= 0.5 or not approx else "imagen fija")
                sz = sizes.get(i)
                if sz:
                    parts.append("{0}×{1}".format(sz[0], sz[1]))
            out.append((name, parts, bool(state)))
        self._tinfo = out
        return out

    def _phone_sid_of(self, spec):
        m = _PHONE_SPEC_RE.match(spec or "")
        if not m or not self.phonecam.active or str(self.phonecam.local_port) != m.group(1):
            return None
        return m.group(2)

    def _tile_fps(self, i):
        """fps «~» de la casilla i con el motor de siempre (ver FFmpegEngine.tile_chg): cambios
        en los últimos 2 s (o desde que arrancó, si aún no hace tanto)."""
        with self.eng.lock:
            chg = self.eng.tile_chg
            ts = list(chg[i]) if i < len(chg) else None
        if ts is None:
            return None
        now = time.time()
        span = max(0.5, min(2.0, now - ts[0])) if ts else 2.0
        return sum(1 for t in ts if t >= now - span) / span

    def _dim_photo(self, nw, nh, X0, Y0, X1, Y1):
        """Velo oscuro semitransparente sobre la imagen, con un hueco donde queda el marco."""
        key = (nw, nh, int(X0), int(Y0), int(X1), int(Y1))
        if getattr(self, "_dim_key", None) != key:
            a = np.zeros((nh, nw, 4), np.uint8)
            a[..., 3] = 150
            a[max(0, int(Y0)):max(0, int(Y1)), max(0, int(X0)):max(0, int(X1)), 3] = 0
            self._dim_img = ImageTk.PhotoImage(Image.fromarray(a, "RGBA"))
            self._dim_key = key
        return self._dim_img

    def _tile_at(self, x, y):
        r = self._img_rect
        m = self.eng.meta
        if not r or not m.get("tiles") or not m.get("W") or self.editing:
            return None
        ix, iy, nw, nh = r
        sc = nw / float(m["W"])
        for i, (tx, ty, tw, th) in enumerate(m["tiles"]):
            if ix + tx * sc <= x <= ix + (tx + tw) * sc and iy + ty * sc <= y <= iy + (ty + th) * sc:
                return self._run_labels[i] if i < len(self._run_labels) else None
        return None

    def _view_press(self, e):
        self._edit_drag = None
        self._pv_drag = None
        if self.mode == "fullscreen":          # solo mirar: ni elegir ni arrastrar casillas
            self._fs_hint()
            return
        r = self._img_rect
        if self.editing:
            cs = self.cams.get(self.editing)
            if cs and r and r[0] <= e.x <= r[0] + r[2] and r[1] <= e.y <= r[1] + r[3]:
                self._edit_drag = (e.x, e.y, _getf(cs.cx, 50), _getf(cs.cy, 50))
            return
        lab = self._tile_at(e.x, e.y)
        if lab in self.order:
            self._select(lab)
            if not (self.recording or self.busy):
                self._pv_drag = {"lab": lab, "x": e.x, "y": e.y, "moving": False, "to": None}

    # ---- clic derecho sobre una cámara (también en pantalla completa): sus opciones
    def _view_menu(self, e):
        if self.editing:                                     # encuadrando: solo terminar
            m = self._menu()
            m.add_command(label="✔  Terminar el encuadre  (Esc)", command=self._exit_edit)
            self._popup(m, e)
            return
        lab = self._tile_at(e.x, e.y)
        cs = self.cams.get(lab) if lab in self.order else None
        if cs is None:
            return
        self._select(lab)
        self._popup(self._cam_menu(lab, cs), e)

    def _menu(self, parent=None):
        return tk.Menu(parent or self.root, tearoff=0, bg=PANEL2, fg=FG, activebackground=ACC,
                       activeforeground="white", bd=0, selectcolor=FG)

    def _popup(self, m, e):
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _cam_menu(self, lab, cs):
        """El menú de una cámara: color, driver, encuadre (proporción, zoom, centrar, quitar
        barras, encuadrar), voltear, girar, captura, destacada, quitar del mosaico, restablecer.
        Lo mismo que el panel de la derecha (las mismas variables), sin tener que buscarla."""
        rec = self.recording
        is_net = self._nodrv(lab)                    # (también las pantallas: sin driver ni modos)
        st = lambda ok: "normal" if ok else "disabled"      # noqa: E731
        m = self._menu()
        m.add_command(label="«{0}»".format(lab if len(lab) <= 40 else lab[:39] + "…"),
                      state="disabled")
        m.add_separator()
        m.add_command(label="🎨  Color…", command=lambda: self._cam_color_open(lab))
        m.add_command(label="⚙  Propiedades del driver…", state=st(not rec and not is_net),
                      command=lambda: self._cam_do(lab, self._driver_dialog, leave_fs=True))
        m.add_separator()
        fr = self._menu(m)
        pr = self._menu(fr)
        for txt, _val in TILES:
            pr.add_radiobutton(label=txt, variable=cs.tile, value=txt)
        pr.add_separator()
        cur = cs.tile.get()
        known = cur in [t[0] for t in TILES]
        pr.add_command(label="Personalizada…" + ("" if known else "  (ahora {0})".format(cur)),
                       command=lambda: self._cam_custom_ratio(lab))
        fr.add_cascade(label="Proporción", menu=pr)
        zm = self._menu(fr)
        for z in (100, 125, 150, 200, 300, 400):
            zm.add_radiobutton(label="{0} %".format(z), variable=cs.zoom, value=float(z))
        fr.add_cascade(label="Zoom", menu=zm)
        fr.add_command(label="Centrar y quitar zoom (sin tocar la proporción)",
                       command=lambda: self._cam_center(cs))
        fr.add_command(label="Quitar barras negras de la imagen",
                       command=lambda: self._cam_do(lab, self._autocrop))
        fr.add_separator()
        fr.add_command(label="✂  Encuadrar sobre la imagen…",
                       command=lambda: self._cam_do(lab, lambda: self._enter_edit(lab),
                                                    leave_fs=True))
        m.add_cascade(label="Encuadre", menu=fr, state=st(not rec))
        m.add_checkbutton(label="Voltear horizontal", variable=cs.h, state=st(not rec))
        m.add_checkbutton(label="Voltear vertical", variable=cs.v, state=st(not rec))
        gm = self._menu(m)
        for r in ROTS:
            gm.add_radiobutton(label=r, variable=cs.rot, value=r)
        m.add_cascade(label="Girar", menu=gm, state=st(not rec))
        cm = self._menu(m)
        for md in ["Auto"] + list(cs.modes):
            cm.add_radiobutton(label=md, variable=cs.mode, value=md)
        cm.add_separator()
        cm.add_command(label="Probar modos (abre la cámara con cada uno)…",
                       command=lambda: self._cam_do(lab, self._probe_modes), state=st(not is_net))
        m.add_cascade(label="Captura", menu=cm, state=st(not rec))
        m.add_checkbutton(label="★ Destacada (más grande en «Auto»)", variable=cs.feat,
                          state=st(not rec))
        m.add_separator()
        m.add_command(label="Quitar del mosaico", state=st(not rec and not self.busy),
                      command=lambda: self._cam_set_use(lab, False))
        m.add_command(label="Restablecer esta cámara", state=st(not rec),
                      command=lambda: self._cam_do(lab, self._reset_cam))
        return m

    @staticmethod
    def _cam_center(cs):
        cs.zoom.set(100.0)
        cs.cx.set(50.0)
        cs.cy.set(50.0)

    def _cam_do(self, lab, fn, leave_fs=False):
        """Hace fn con lab elegida (las acciones del panel van sobre la elegida). leave_fs: lo
        que necesita la ventana normal (el cuadro del driver, de Windows, podría quedar detrás
        de la pantalla completa; encuadrar sobre la imagen no se hace en pantalla completa)."""
        if lab not in self.order:
            return
        if leave_fs and self.mode == "fullscreen":
            self.toggle_fullscreen()
        self._select(lab)
        fn()

    def _cam_set_use(self, lab, on):
        """Marca o desmarca una cámara (como su casilla de la lista)."""
        cs = self.cams.get(lab)
        if cs is None or self.recording or self.busy or bool(cs.use) == bool(on):
            return
        cs.use = bool(on)
        if on and lab not in self.order:
            self.order.append(lab)
            self.sel = lab
        elif not on and lab in self.order:
            self.order.remove(lab)
            if self.sel == lab:
                self.sel = self.order[0] if self.order else None
        try:
            if self.tree.exists(lab):
                self.tree.set(lab, "use", "☑" if cs.use else "☐")
        except tk.TclError:
            pass
        self._bind_detail()
        self._on_change()

    def _cam_custom_ratio(self, lab):
        cs = self.cams.get(lab)
        if cs is None or self.recording:
            return
        from tkinter import simpledialog
        cur = cs.tile.get()
        val = simpledialog.askstring(
            "Proporción de «{0}»".format(lab),
            "Escribe la proporción de la celda (ancho:alto), p. ej. 2.2:1 o 1008:720:",
            initialvalue=tile_value(cur) if tile_value(cur) != "auto" else "", parent=self.root)
        if val is None:
            return
        val = val.strip().replace(",", ".").replace("/", ":")
        if not parse_ratio(val):
            self._set_status("«{0}» no es una proporción (prueba con algo como 16:9 o 2.2:1)."
                             .format(val))
            return
        cs.tile.set(val)

    def _cam_color_open(self, lab):
        cs = self.cams.get(lab)
        if cs is None:
            return
        d = self._color_dlg
        if d is not None and d.alive:
            if d.lab == lab:
                d.lift()
                return
            d.close()
        is_net = self._nodrv(lab)
        self._color_dlg = CamColorDialog(
            self.root, lab, cs, on_copy=lambda: self._cam_do(lab, self._copy_color_all),
            on_driver=None if is_net else
            (lambda: self._cam_do(lab, self._driver_dialog, leave_fs=True)),
            on_close=lambda: setattr(self, "_color_dlg", None),
            topmost=self.mode == "fullscreen")

    def _tile_rect(self, lab):
        """(x0, y0, x1, y1) en la vista de la casilla de lab, o None."""
        r, m = self._img_rect, self.eng.meta
        if not r or lab not in self._run_labels or not m.get("tiles") or not m.get("W"):
            return None
        i = self._run_labels.index(lab)
        if i >= len(m["tiles"]):
            return None
        ix, iy, nw, _nh = r
        sc = nw / float(m["W"])
        tx, ty, tw, th = m["tiles"][i]
        return ix + tx * sc, iy + ty * sc, ix + (tx + tw) * sc, iy + (ty + th) * sc

    def _pv_drag_draw(self, e):
        """Mientras se arrastra una casilla: su marco, el de la casilla de destino y un rótulo
        junto al puntero («⇄ A ↔ B»)."""
        v, d = self.view, self._pv_drag
        v.delete("pvdrag")
        src = self._tile_rect(d["lab"])
        if src:
            v.create_rectangle(src[0] + 2, src[1] + 2, src[2] - 2, src[3] - 2, outline=MUTED,
                               width=2, dash=(6, 4), tags="pvdrag")
        to = d["to"]
        dst = self._tile_rect(to) if to else None
        if dst:
            v.create_rectangle(dst[0] + 2, dst[1] + 2, dst[2] - 2, dst[3] - 2, outline=OK_GREEN,
                               width=3, tags="pvdrag")
        txt = "⇄  «{0}»  ↔  «{1}»".format(d["lab"][:24], to[:24]) if to else \
            "⇄  «{0}»: suéltala sobre otra cámara".format(d["lab"][:24])
        tid = v.create_text(e.x + 14, e.y + 16, anchor="nw", text=txt, tags="pvdrag",
                            fill=OK_GREEN if to else FG, font=("Segoe UI", 10, "bold"))
        bb = v.bbox(tid)
        if bb:
            rid = v.create_rectangle(bb[0] - 6, bb[1] - 3, bb[2] + 6, bb[3] + 3, fill="#000000",
                                     outline=OK_GREEN if to else LINE, tags="pvdrag")
            v.tag_lower(rid, tid)

    def _view_motion(self, e):
        d = self._pv_drag
        if d is not None and not self.editing:
            if not d["moving"] and abs(e.x - d["x"]) + abs(e.y - d["y"]) < 8:
                return                          # (aún es un clic)
            d["moving"] = True
            to = self._tile_at(e.x, e.y)
            d["to"] = to if (to in self.order and to != d["lab"]) else None
            try:
                self.view.config(cursor="fleur")
            except tk.TclError:
                pass
            self._pv_drag_draw(e)
            return
        if not (self.editing and self._edit_drag and self._img_rect):
            return
        ew = self._edit_window()
        if not ew:
            return
        cs, S, T, _x0, _y0, fw, fh = ew
        sx, sy, cx0, cy0 = self._edit_drag
        nw, nh = self._img_rect[2], self._img_rect[3]
        ncx = cx0 + (e.x - sx) / float(nw) * 100.0
        ncy = cy0 + (e.y - sy) / float(nh) * 100.0
        x0, y0, fw, fh = window_rect(S, T, _getf(cs.zoom, 100), ncx, ncy)
        cs.cx.set(round((x0 + fw / 2.0) * 100.0, 2))     # ya recortado a la imagen
        cs.cy.set(round((y0 + fh / 2.0) * 100.0, 2))
        self._redraw_overlay()

    def _view_release(self, _e):
        self._edit_drag = None
        d, self._pv_drag = self._pv_drag, None
        if d is None or not d["moving"]:
            return
        self.view.delete("pvdrag")
        try:
            self.view.config(cursor="")
        except tk.TclError:
            pass
        a, b = d["lab"], d["to"]
        if b is None or self.recording or self.busy or a not in self.order or b not in self.order:
            return
        i, j = self.order.index(a), self.order.index(b)       # como en el mapa del panel
        self.order[i], self.order[j] = self.order[j], self.order[i]
        log.info("mosaico: «%s» y «%s» cambian de sitio (arrastrando en la vista previa)", a, b)
        self._redraw_map()
        self._on_change()

    def _view_double(self, e):
        if self.mode == "fullscreen":
            self.toggle_fullscreen()            # como en los reproductores de vídeo
            return
        if self.editing or self.recording or self.mode != "normal":
            return
        lab = self._tile_at(e.x, e.y)
        if lab in self.order:
            self._enter_edit(lab)

    def _view_wheel(self, e):
        if not (self.editing and self._img_rect):
            return
        ew = self._edit_window()
        if not ew:
            return
        cs, S, T, x0, y0, fw, fh = ew
        d = getattr(e, "delta", 0) or (120 if getattr(e, "num", 0) == 4 else -120)
        z = _getf(cs.zoom, 100)
        nz = max(100.0, min(600.0, z * (1.12 ** (d / 120.0))))
        if abs(nz - z) < 1e-6:
            return
        ix, iy, nw, nh = self._img_rect
        pu = min(1.0, max(0.0, (e.x - ix) / float(nw)))            # punto bajo el cursor
        pv = min(1.0, max(0.0, (e.y - iy) / float(nh)))
        rx, ry = (pu - x0) / fw, (pv - y0) / fh
        _a, _b, fw2, fh2 = window_rect(S, T, nz, 50, 50)
        ncx = (pu - rx * fw2 + fw2 / 2.0) * 100.0
        ncy = (pv - ry * fh2 + fh2 / 2.0) * 100.0
        x0n, y0n, fw2, fh2 = window_rect(S, T, nz, ncx, ncy)
        cs.zoom.set(round(nz, 2))
        cs.cx.set(round((x0n + fw2 / 2.0) * 100.0, 2))
        cs.cy.set(round((y0n + fh2 / 2.0) * 100.0, 2))
        self._redraw_overlay()

    def _on_frame(self, lab):
        """Cambió el formato de celda, el zoom o la posición de una cámara."""
        if self._loading:
            return
        if lab == self.sel:
            self._update_frame_labels()
        if self.editing:                       # la vista de edición no depende de estos valores
            self._redraw_overlay()
            self._redraw_map()
            self._update_info()
        else:
            self._on_change()

    # ------------------------------------------------------------ color en vivo
    def _on_color(self, lab):
        if self._loading:
            return
        if lab == self.sel:
            self._update_color_labels()
        job = self._color_jobs.pop(lab, None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._color_jobs[lab] = self.root.after(120, lambda: self._push_color(lab))
        self._redraw_map()

    def _push_color(self, lab, tries=0):
        """Envía a ffmpeg en marcha solo lo que cambió (sin reiniciar la vista previa)."""
        self._color_jobs.pop(lab, None)
        cs = self.cams.get(lab)
        if cs is None or lab not in self._run_labels:
            return
        if not (self.previewing or self.recording) or not self.eng.is_running():
            if self.busy and tries < 10:                     # ffmpeg aún arrancando
                self._color_jobs[lab] = self.root.after(
                    400, lambda: self._push_color(lab, tries + 1))
            return
        i = self._run_labels.index(lab)
        new = color_params(cs.color_values())
        old = self._run_color.get(lab) or color_params({})
        if new["temp_on"] != old["temp_on"]:
            if self.recording:                               # el filtro no está en el grafo
                self._set_status("La temperatura de color se activará en la próxima grabación.")
                new["temp_on"] = old["temp_on"]
                new["temperature"] = old["temperature"]
            else:
                self._on_change()                            # se reinicia con el filtro incluido
                return
        cmds = []
        for key in ("brightness", "contrast", "saturation", "gamma"):
            if abs(new[key] - old[key]) > 1e-6:
                cmds.append(("eq@c{0}".format(i), key, "{0:.4f}".format(new[key])))
        if new["temp_on"] and new["temperature"] != old["temperature"]:
            cmds.append(("colortemperature@t{0}".format(i), "temperature", str(new["temperature"])))
        if cmds and self.eng.send_filter_commands(cmds):
            self._run_color[lab] = new

    # ------------------------------------------------------------ barras negras
    def _autocrop(self):
        cs = self.cams.get(self.sel) if self.sel in self.order else None
        if cs is None or self.recording or self.busy or self.editing:
            return
        lab, spec = self.sel, self.vdev[self.sel]["spec"]
        was_paused = self.paused
        self.paused = True
        self.previewing = False
        self._refresh_buttons()
        self._set_status("Buscando barras negras en «{0}»… (unos segundos)".format(lab))
        ffmpeg = self.eng.ffmpeg
        fps = self._fps()
        mode = cs.mode.get()                 # las variables de Tk solo se leen en el hilo principal

        def work():
            self.eng.release_devices()
            cam = {"spec": spec, "mode": mode}
            self._auto_modes({"labels": [lab], "cams": [cam], "fps": fps})
            time.sleep(RELEASE_GAP)
            return detect_bars(ffmpeg, spec, cam["mode"])

        def done(res):
            self.paused = was_paused
            if isinstance(res, Exception) or res is None:
                self._set_status("No se pudo medir la imagen de «{0}».".format(lab))
            else:
                fr = bars_to_frame(res, bool(cs.h.get()), bool(cs.v.get()), cs.rot_deg())
                if fr is None:
                    self._set_status("«{0}» no tiene barras negras: ya llena toda la celda.".format(lab))
                else:
                    ratio, zoom, cx, cy = fr
                    cs.tile.set(ratio)
                    cs.zoom.set(round(zoom, 1))
                    cs.cx.set(round(cx, 1))
                    cs.cy.set(round(cy, 1))
                    x, y, w, h, iw, ih = res
                    self._set_status("Barras quitadas en «{0}»: el contenido real mide {1}×{2} ({3:.3f}:1) "
                                     "dentro de {4}×{5}.".format(lab, w, h, w / float(h), iw, ih))
            if not was_paused:
                self._schedule_restart(300)

        self._bg(work, done)

    # ------------------------------------------------------------ diagnóstico
    def _diagnose(self):
        if self.recording or self.busy:
            return
        labs = [l for l in self.order if l in self.vdev and l in self.cams]
        def _diag_mode(cs):          # se mide con el modo que la app usaría de verdad
            m = cs.mode.get()
            return (getattr(cs, "auto_mode", None) or "") if m in ("", "Auto") else m
        cams = [(l, self.vdev[l]["spec"], _diag_mode(self.cams[l])) for l in labs]
        audios, seen = [], set()
        buf = max(0, _geti(self.v_abuf, 50))
        for side in "LR":
            dev = self.adev.get(self.arow[side].to_cfg()["dev"])
            if dev and dev["spec"] not in seen:
                seen.add(dev["spec"])
                audios.append((dev["label"], dev["spec"], buf))
        if not cams and not audios:
            messagebox.showinfo("Diagnóstico", "Marca alguna cámara o elige un micrófono primero.")
            return
        if not messagebox.askokcancel(
                "Diagnóstico de rendimiento",
                "Se pausa la vista previa unos 30 s y se mide cada dispositivo (fps reales de cada "
                "cámara, cortes de audio) primero por separado y luego todos a la vez.\n\n"
                "Así se ve si el problema es de una cámara, del micro o de compartir el USB/CPU."):
            return
        was_paused = self.paused
        self.paused = True
        self.previewing = False
        self._refresh_buttons()
        self._set_status("Midiendo dispositivos… (unos 30 s)")
        ffmpeg = self.eng.ffmpeg

        def work():
            self.eng.release_devices()
            time.sleep(RELEASE_GAP)
            return run_diagnostics(ffmpeg, cams, audios)

        def done(res):
            self.paused = was_paused
            if isinstance(res, Exception):
                txt = "El diagnóstico falló: {0}".format(res)
            else:
                txt = res
            log.info("diagnóstico:\n%s", txt)
            self._set_status("Diagnóstico terminado.")
            self._show_report(txt)
            if not was_paused:
                self._schedule_restart(300)

        self._bg(work, done)

    def _show_report(self, txt, title="Diagnóstico"):
        top = tk.Toplevel(self.root)
        top.title(title)
        top.configure(bg=BG)
        top.geometry("760x460")
        top.minsize(420, 260)
        top.transient(self.root)
        # los botones se empaquetan los PRIMEROS, pegados abajo (side="bottom"): así tienen su
        # espacio siempre reservado y no se quedan reducidos a una rendija cuando el informe es
        # largo (con un informe de muchas líneas, antes "Copiar informe" quedaba con solo 8px de
        # alto -- apenas un hilo, prácticamente invisible e imposible de pulsar).
        bar = ttk.Frame(top)
        bar.pack(side="bottom", fill="x", padx=8, pady=(0, 8))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
            self._set_status("Informe copiado al portapapeles.")
        ttk.Button(bar, text="Copiar informe", command=copy).pack(side="left")
        ttk.Button(bar, text="Cerrar", command=top.destroy).pack(side="right")
        box_frame = ttk.Frame(top)
        box_frame.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        box = tk.Text(box_frame, wrap="word", bg=PANEL, fg=FG, insertbackground=FG, relief="flat",
                      font=("Consolas", 10), padx=12, pady=10)
        box_sb = ttk.Scrollbar(box_frame, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=box_sb.set)
        box_sb.pack(side="right", fill="y")
        box.pack(side="left", fill="both", expand=True)
        box.insert("1.0", txt)
        box.config(state="disabled")

    # ------------------------------------------------------------ driver de la cámara
    def _driver_dialog(self):
        """«Propiedades del driver» de la cámara elegida. Primero sin parar la imagen: muchas
        webcams dejan abrir su cuadro de propiedades mientras otro programa (aquí, la vista
        previa) sigue usándolas, y entonces cada cambio (exposición, balance de blancos...) se
        ve al momento en el mosaico. ffmpeg enseña el cuadro antes de intentar abrir la imagen;
        si la cámara no deja ni eso (sale enseguida, sin haberlo enseñado), se hace como antes:
        pausar la vista previa, soltar la cámara y abrir el cuadro."""
        cs = self.cams.get(self.sel) if self.sel in self.order else None
        if cs is None or self.recording or self.busy:
            return
        lab = self.sel
        spec = self.vdev[lab]["spec"]
        p = getattr(self, "_drv_proc", None)
        if p is not None and p.poll() is None:
            self._set_status("Ya está abierto el cuadro de propiedades del driver (si no lo ves, "
                             "mira en la barra de tareas).")
            return
        if not (self.previewing and not self.paused):
            self._driver_dialog_paused(lab, spec)
            return
        cmd = driver_dialog_cmd(self.eng.ffmpeg, spec)
        log.info("driver dialog (sin parar la imagen): %s", subprocess.list2cmdline(cmd))
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        except Exception as e:
            log.warning("driver dialog: no arranca (%s)", e)
            self._driver_dialog_paused(lab, spec)
            return
        self._drv_proc = p
        t0 = time.time()
        err = []
        threading.Thread(target=lambda: err.append(p.stderr.read() or b""), daemon=True).start()
        self._set_status("Abriendo las propiedades del driver de «{0}» (la imagen sigue)…"
                         .format(lab))
        st = {"shown": False}

        def check():
            rc = p.poll()
            el = time.time() - t0
            if rc is None:
                if el >= DRIVER_LIVE_WAIT_S and not st["shown"]:
                    st["shown"] = True
                    log.info("driver dialog: abierto sin parar la imagen («%s»)", lab)
                    self._set_status("Propiedades del driver de «{0}» abiertas: los cambios se ven "
                                     "al momento en la imagen. Ciérralo con «Aceptar».".format(lab))
                if el > 900:
                    p.kill()
                self.root.after(200, check)
                return
            tail = ""
            for _ in range(10):                          # (lo que dijo ffmpeg, si ya está)
                if err:
                    break
                time.sleep(0.02)
            if err:
                tail = err[0].decode("utf-8", "replace")[-400:]
            self._drv_proc = None
            if driver_dialog_was_shown(tail, el):
                log.info("driver dialog: cerrado (rc=%s) %s", rc, tail.strip()[-200:])
                self._set_status("Propiedades del driver cerradas.")
                return
            log.info("driver dialog: esta cámara no deja abrirlo mientras se usa (rc=%s, %.1f s): "
                     "%s -- se pausa la imagen", rc, el, tail.strip()[-200:])
            self._driver_dialog_paused(lab, spec, retry=True)
        self.root.after(150, check)

    def _driver_dialog_paused(self, lab, spec, retry=False):
        """Lo de siempre: pausar la vista previa, soltar la cámara y abrir el cuadro."""
        if lab not in self.order or self.recording or self.busy:
            return
        if not messagebox.askokcancel(
                "Propiedades del driver",
                (("«{0}» no deja abrir sus propiedades mientras se está viendo. " if retry
                  else "") +
                 "La vista previa se pausa un momento para que Windows muestre el cuadro de "
                 "propiedades de «{0}».\n\nAjusta lo que necesites (exposición, balance de "
                 "blancos, enfoque…) y ciérralo con Aceptar; la vista previa se reanuda sola.\n\n"
                 "Si el cuadro no aparece, mira detrás de esta ventana. Que el ajuste se conserve "
                 "depende del fabricante de la cámara.").format(lab)):
            return
        was_paused = self.paused
        self.paused = True
        self.previewing = False
        self._refresh_buttons()
        self._set_status("Abriendo las propiedades del driver…")
        ffmpeg = self.eng.ffmpeg

        def work():
            self.eng.release_devices()
            time.sleep(0.6)
            cmd = driver_dialog_cmd(ffmpeg, spec)
            log.info("driver dialog: %s", subprocess.list2cmdline(cmd))
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", creationflags=CREATE_NO_WINDOW, timeout=900,
                               stdin=subprocess.DEVNULL)
            log.info("driver dialog: rc=%s %s", r.returncode, (r.stderr or "")[-300:])
            return r.returncode

        def done(res):
            self.paused = was_paused
            if isinstance(res, Exception):
                self._set_status("No se pudo abrir el cuadro del driver: {0}".format(res))
            else:
                self._set_status("Propiedades del driver cerradas.")
            if not was_paused:
                self._schedule_restart(200)

        self._bg(work, done)

    # ------------------------------------------------------------ formato real de cada cámara
    def _update_mode_label(self):
        """Dice qué resolución y fps está recibiendo de verdad la cámara seleccionada."""
        cs = self.cams.get(self.sel) if self.sel in self.order else None
        if cs is None:
            txt = ""
        elif _MODE_PARSE.match(cs.mode.get() or ""):
            txt = "Modo fijo elegido por ti: {0}".format(cs.mode.get())
        else:
            txt = "Auto: se elige el modo más rápido que ofrezca la cámara"
            idx = self._run_labels.index(self.sel) if self.sel in self._run_labels else -1
            sizes, fpss = self.eng.input_info()
            sz, fps = sizes.get(idx), fpss.get(idx)
            if (self.previewing or self.recording) and sz:
                txt = "Auto → recibiendo {0}×{1}{2}".format(
                    sz[0], sz[1], (" a ~{0:.0f} fps" if self.eng.hub_on else " a {0:g} fps").format(fps)
                    if fps else "")
                ms = (getattr(self, "_chain_info", None) or {}).get(self.sel)
                if ms:
                    txt += " · alineada con su PC (se adelanta {0} ms)".format(ms)
                it = self.hub.info().get(idx) if self.eng.hub_on else None
                if it and it[2].reader == "camui":
                    txt += " · alineada con su PC por la hora de captura"
            elif getattr(cs, "auto_mode", None):
                txt = "Auto → {0}".format(cs.auto_mode)
        if txt != getattr(self, "_mode_now_txt", None):
            self._mode_now_txt = txt
            self.lbl_mode_now.config(text=txt)

    def _check_sources(self):
        """ffmpeg informa del tamaño real de cada cámara; si no era el supuesto, se recoloca.
        Si solo cambian unos pocos píxeles sin cambiar la forma (ver _same_shape -- típico de una
        cámara de red: el móvil, otro PC encadenado, una app tipo IP Webcam... cada conexión
        puede anunciar un tamaño ligerísimamente distinto, por redondeo del propio códec), se
        guarda el dato pero NO se reinicia el mosaico por eso -- antes sí, y si ese jitter se
        repetía en cada reconexión, el mosaico se quedaba reiniciándose solo sin parar nunca
        ("Ajustando el mosaico al formato real de las cámaras…" todo el rato, sin asentarse)."""
        if not (self.previewing or self.recording) or self.eng.frame_count == 0:
            return
        hub = self.eng.hub_on
        sizes, fpss = self.eng.input_info()
        if hub:
            self._hub_check_delay()
        if not sizes:
            return
        for idx, lab in enumerate(self._run_labels):
            f = fpss.get(idx)
            if f and f < 15 and lab not in self._slow_warned:
                self._slow_warned.add(lab)
                log.warning("cámara lenta: «%s» %s %.1f fps con %s", lab,
                            "da" if hub else "anuncia", f, sizes.get(idx))
                if hub:     # con el concentrador ya no frena a nadie: solo se ve a saltos ella
                    self._set_status("⚠ «{0}» solo da {1:.0f} fps con este modo (el resto del "
                                     "mosaico no se frena). Cámaras → Captura → «Detectar» y elige "
                                     "uno de 30 fps.".format(lab, f))
                else:
                    self._set_status("⚠ «{0}» solo da {1:g} fps con este modo y frena el mosaico. "
                                     "Cámaras → Captura → «Detectar» y elige uno de 30 fps.".format(lab, f))
        changed = False
        if getattr(self, "_shape_warned", None) is None:
            self._shape_warned = set()
        if getattr(self, "_flip_t", None) is None:
            self._flip_t, self._reseg_t = {}, 0.0
        if not self.recording:
            self._shape_warned.clear()
            self._flip_t.clear()
        for idx, lab in enumerate(self._run_labels):
            sz, cs = sizes.get(idx), self.cams.get(lab)
            if hub:
                # su entrada en ffmpeg tiene el tamaño previsto; si llega otro, se ve reescalada
                # de paso (ver _HubSession._frame) hasta recolocar -- que ahora no reabre nada,
                # así que se recoloca siempre (nunca grabando: eso, al parar)
                if not sz or cs is None:
                    continue
                if cs.src != sz:
                    cs.src = sz
                slot = self.eng.hub_slot_size(idx)
                if slot and sz != tuple(slot) and not self.recording and \
                        time.time() - self._hub_restart_t > 5.0:
                    changed = True
                elif slot and self.recording and \
                        _orientation(sz) * _orientation(tuple(slot)) == -1:
                    # girada (apaisada <-> vertical): tras ROT_SEGMENT_SETTLE s así, se recoloca
                    # sin dejar de grabar (ver _rec_resegment)
                    now_f = time.time()
                    t_f = self._flip_t.setdefault(lab, now_f)
                    if now_f - t_f >= ROT_SEGMENT_SETTLE and not self.busy and \
                            now_f - self._reseg_t >= ROT_SEGMENT_MIN_GAP:
                        self._flip_t.clear()
                        self._rec_resegment(lab, sz)
                        return
                    continue
                elif slot and self.recording and not _same_shape(sz, tuple(slot)) and \
                        lab not in self._shape_warned:
                    # grabando no se recoloca (el vídeo cambiaría de forma a mitad): se ve entera
                    # con bandas negras (_yuv_fit) y se recoloca al parar
                    self._shape_warned.add(lab)
                    log.info("«%s» cambia de forma grabando: %s (casilla %s)", lab, sz, slot)
                    self._set_status("«{0}» ha cambiado de forma ({1}×{2}): mientras se graba se ve "
                                     "entera, con bandas negras; el mosaico se recoloca al parar."
                                     .format(lab, sz[0], sz[1]))
                continue
            if sz and cs is not None and cs.src != sz:
                known_by_mode = mode_size(cs.mode.get()) is not None
                jitter = cs.src is not None and _same_shape(cs.src, sz)
                cs.src = sz
                if not known_by_mode and not jitter:
                    changed = True
        if changed:
            log.info("formatos de cámara detectados: %s", sizes)
            if hub:
                self._hub_restart_t = time.time()
            self.save_config()
            if not self.recording and not self.editing:
                self._set_status("Ajustando el mosaico al formato real de las cámaras…")
                self._on_change()
            elif self.editing:
                self._schedule_restart()

    def _hub_check_delay(self):
        """(motor nuevo) Si la cámara de otro PC llega más tarde que el retraso común D con
        el que arrancó, se vuelve a arrancar el mosaico (sin reabrir las cámaras) con uno mayor
        -- nunca mientras se graba (cambiaría la sincronía con el audio a mitad)."""
        s = self.hub.session
        if s is None or self.recording or self.busy or not self.previewing:
            return
        want = self.hub.wanted_delay()
        if want is None or want <= s.delay + max(0.05, 1.5 / s.fps):
            return
        if time.time() - self._hub_restart_t < 10.0:
            return
        self._hub_restart_t = time.time()
        raw = self.hub.raw_delay(s.slots)
        log.info("concentrador: la cámara de otro PC llega más tarde de lo previsto "
                 "(D %d -> %d ms): se reajusta%s", s.delay * 1000, want * 1000,
                 "" if raw <= want + 0.001 else
                 " -- haría falta {0:.0f} ms, más que el máximo ({1:.0f}): irá hasta {2:.0f} ms "
                 "tarde respecto a las demás".format(raw * 1000, HUB_DELAY_MAX * 1000,
                                                     (raw - want) * 1000))
        self._schedule_restart(200)

    def _hub_event(self, kind, label, detail):
        """(hilos del concentrador) Avisos de las cámaras: se pasan al hilo de Tk."""
        if kind == "down":
            self._tray_q.append(("hub_down", label))
        elif kind == "badmode":
            self._tray_q.append(("badmode", (label, detail, "")))

    def _on_hub_down(self, lab):
        if self.previewing or self.recording:
            self._set_status("«{0}» sin señal: el resto sigue igual y ella se vuelve a "
                             "conectar sola en cuanto pueda.".format(lab))

    # ------------------------------------------------------------ audio presets
    def _first_adev(self, idx=0):
        return self.adevs[idx]["label"] if len(self.adevs) > idx else NO_AUDIO

    def _preset_stereo(self):
        d = self.arow["L"].dev.get()
        d = d if d != NO_AUDIO else self._first_adev()
        for side, ch in (("L", "left"), ("R", "right")):
            self.arow[side].dev.set(d)
            self.arow[side].chan.set(_pair_label(CHANS, ch))

    def _preset_mono(self):
        d = self.arow["L"].dev.get()
        d = d if d != NO_AUDIO else self._first_adev()
        for side in "LR":
            self.arow[side].dev.set(d)
            self.arow[side].chan.set(_pair_label(CHANS, "mix"))

    def _preset_split(self):
        a = self.arow["L"].dev.get()
        a = a if a != NO_AUDIO else self._first_adev(0)
        b = self.arow["R"].dev.get()
        if b == NO_AUDIO or b == a:
            b = self._first_adev(1)
        self.arow["L"].dev.set(a)
        self.arow["R"].dev.set(b)
        for side in "LR":
            self.arow[side].chan.set(_pair_label(CHANS, "mix"))
        if b == NO_AUDIO or a == b:
            self._set_status("Solo hay un dispositivo de audio: elige otro en la salida derecha.")

    # ------------------------------------------------------------ plan / config
    def _fps(self):
        return max(5, min(60, _geti(self.v_fps, 30)))

    def _xaudio_now(self, plan):
        """Las pistas de sonido aparte para una grabación con este plan (pack 61): una por cada
        móvil del mosaico cuyo sonido esté llegando ahora -- [{"name", "sid", "delay" ms}]. Solo
        con el motor nuevo (es el concentrador el que las entrega a la par que el vídeo)."""
        if not plan or not plan.get("hub") or not self.v_xaudio.get():
            return []
        out = []
        for lab, c in zip(plan.get("labels") or [], plan.get("cams") or []):
            src = self._xaudio_src(c.get("spec"))
            f = self.hub.audio_feed(src) if src else None
            if f is not None and time.time() - f.last < PHONE_AUDIO_ACTIVE_S:
                # el «Ajuste A/V» (lo que se retrasa el sonido para ir con el vídeo) también les
                # toca -- su micro, como el del PC, oye «ya» --, y además lo suyo, que mide
                # «Sincronizar» con la claqueta (ver sync_corrections)
                out.append({"name": lab, "src": src, "ch": f.ch,
                            "delay": _geti(self.v_avoff) + int(self._xa_delay.get(lab, 0))})
        return out

    def _xaudio_src(self, spec):
        """De dónde sale el sonido aparte de esa cámara: ("phone", sid) si es un móvil, ("net",
        spec) si es de red (lo tendrá si es otro cam-ui), o None."""
        sid = self._phone_sid_of(spec)
        if sid:
            return ("phone", sid)
        if _is_net_spec(spec):
            return ("net", CamHub.source_key({"spec": spec})[1])
        return None

    def _xaudio_summary(self):
        """Lo que se ve en «Audio» bajo la casilla de las pistas de los móviles."""
        if not self.v_xaudio.get():
            return "Desactivado: el sonido de los móviles no se graba."
        names = []
        for lab in self.order:
            src = self._xaudio_src((self.vdev.get(lab) or {}).get("spec"))
            f = self.hub.audio_feed(src) if src else None
            if f is not None and time.time() - f.last < PHONE_AUDIO_ACTIVE_S:
                names.append(lab)
        if not names:
            return "Ahora no llega el sonido de ningún móvil ni de otro PC del mosaico."
        return "Ahora llega el de: {0}.".format(", ".join(
            "{0} ({1:+d} ms respecto al principal)".format(n, self._xa_delay[n])
            if self._xa_delay.get(n) else n for n in names))

    def _audio_plan(self):
        rows_a = {}
        for side in "LR":
            c = self.arow[side].to_cfg()
            dev = self.adev.get(c["dev"])
            rows_a[side] = ({"spec": dev["spec"], "chan": c["chan"], "gain": c["gain"],
                             "delay": c["delay"]} if dev else None)
        rows_a["offset"] = _geti(self.v_avoff)
        rows_a["buf"] = max(0, _geti(self.v_abuf, 50))
        return rows_a

    def _plan(self):
        if self.editing and self.editing in self.order and self.editing in self.vdev:
            return self._edit_plan()
        g = self._geometry()
        if not g:
            return None
        labs = [l for l in g["labels"] if l in self.vdev]
        if len(labs) != len(g["labels"]):
            return None
        cams = [self.cams[l].to_plan(self.vdev[l]["spec"]) for l in labs]
        qual = dict(QUALITIES).get(self.v_quality.get(), 23)
        plan = {"cams": cams, "geom": g, "labels": labs,
                "run_color": dict((l, color_params(self.cams[l].color_values())) for l in labs),
                "fps": self._fps(), "sync": _pair_value(SYNCS, self.v_sync.get()),
                "crf": qual, "preset": self.v_preset.get(), "audio": self._audio_plan()}
        if self.vcam_on and self.vcam.active:
            plan["vcam"] = {"w": self.vcam.w, "h": self.vcam.h, "fps": min(30, self._fps()),
                            "pix": self.vcam.pix}
        if self.v_hub.get():
            plan["hub"] = True                 # el motor nuevo (ver CamHub)
        if getattr(self, "mode", "") == "fullscreen":
            plan["pv_max"] = self._pv_max()
        if self.ipout_on and self.ipsrv.active:
            # la forma real del mosaico, dentro del máximo elegido -- sin barras negras añadidas
            iw, ih = ip_fit_size(g["W"], g["H"], getattr(self.ipsrv, "box", None) or
                                 (self.ipsrv.w, self.ipsrv.h))
            # y la fluidez del mosaico (hasta IP_FPS), no un tope aparte más bajo
            plan["ipout"] = {"w": iw, "h": ih, "fps": max(1, min(int(plan["fps"]), IP_FPS)),
                             "pix": self.ipsrv.pix}
        return plan

    def _edit_plan(self):
        """Vista de edición: solo la cámara elegida, entera y sin recorte, sin audio."""
        lab = self.editing
        cs = self.cams[lab]
        tw = 960
        th = _even(tw / cs.source_aspect())
        cam = cs.to_plan(self.vdev[lab]["spec"])
        cam.update(tile="auto", zoom=100.0, cx=50.0, cy=50.0)
        qual = dict(QUALITIES).get(self.v_quality.get(), 23)
        plan = {"cams": [cam], "geom": {"W": tw, "H": th, "tiles": [(0, 0, tw, th)]},
                "labels": [lab], "run_color": {lab: color_params(cs.color_values())},
                "fps": self._fps(), "sync": _pair_value(SYNCS, self.v_sync.get()),
                "crf": qual, "preset": self.v_preset.get(), "meter": False,
                "audio": {"L": None, "R": None, "offset": 0}}
        if self.v_hub.get():
            plan["hub"] = True
            plan["_hub_keep"] = True           # las demás cámaras siguen abiertas mientras tanto
        return plan

    def _cams_memory(self):
        """Ajustes de todas las cámaras para config.json: las de ahora y las que no están
        conectadas pero se recuerdan de otras veces (ver CAM_MEMORY_MAX), con cuándo se vieron
        por última vez («seen») y su nombre alternativo («alt», ver label_devices)."""
        now = int(time.time())
        mem = dict(self._cam_mem)
        for lab, cs in self.cams.items():
            c, old, d = cs.to_cfg(), mem.get(lab) or {}, self.vdev.get(lab)
            c["seen"] = now if d is not None else old.get("seen", now)
            alt = (d or {}).get("alt") if not (d or {}).get("net") else None
            if alt or old.get("alt"):
                c["alt"] = alt or old.get("alt")
            mem[lab] = c
        if len(mem) > CAM_MEMORY_MAX:
            keep = sorted(mem, key=lambda k: (k in self.vdev, mem[k].get("seen") or 0),
                          reverse=True)[:CAM_MEMORY_MAX]
            mem = dict((k, mem[k]) for k in keep)
        self._cam_mem = mem
        return mem

    def save_config(self):
        self._remember_layout()
        cfg = {"version": 3, "order": list(self.order),
               "cams": self._cams_memory(), "layouts": self._layouts,
               "structure": self.v_struct.get(), "transpose": bool(self.v_trans.get()),
               "canvas": self.v_canvas.get(), "cwidth": self._cwidth(), "fps": self._fps(),
               "quality": self.v_quality.get(), "preset": self.v_preset.get(),
               "container": self.v_container.get(),
               "sync": _pair_value(SYNCS, self.v_sync.get()), "hub": bool(self.v_hub.get()),
               "hub_v": 2,
               "dir": self.v_dir.get(), "name": self.v_name.get(),
               "av_offset": _geti(self.v_avoff), "abuf": max(0, _geti(self.v_abuf, 50)),
               "phone_audio": bool(self.v_xaudio.get()), "phone_audio_delay": dict(self._xa_delay),
               "av_ref": "clock" if (self.v_hub.get() or
                                     _pair_value(SYNCS, self.v_sync.get()) == "clock") else "device",
               "audio": {"L": self.arow["L"].to_cfg(), "R": self.arow["R"].to_cfg()}}
        self._remember_geo()
        cfg["ui"] = {"v": 2, "mode": self._fs_prev if self.mode == "fullscreen" else self.mode,
                     "pinned": bool(self._pinned),
                     "geo": dict(self._geo), "tray_asked": bool(self._tray_asked)}
        cfg["startup"] = round(float(self.eng.startup_time), 2)     # para grabar sin vista previa
        cfg["vcam"] = {"on": bool(self.vcam_on), "size": list(vcam_size_value(self.v_vsize.get()))}
        cfg["ipout"] = {"on": bool(self.ipout_on), "size": list(ip_size_value(self.v_ipsize.get())),
                        "port": self._ip_port()}
        cfg["phonecam"] = {"port": self._phonecam_port(),   # siempre activa: no hace falta guardar "on"
                           "pass": self.v_phonecampass.get()}
        # las cámaras de móvil se añaden solas cuando el móvil se conecta de verdad (su URL
        # depende de la sesión en marcha, no sobrevive a cerrar cam-ui) -- no se guardan, para
        # no dejar entradas "Sin señal" huérfanas la próxima vez que se abra el programa.
        cfg["net_cams"] = {lab: d for lab, d in self.net_cams.items()
                           if not d.get("phone") and not d.get("lan")}
        try:
            with open(CONFIG, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.v_dir.get() or DEF_DIR)
        if d:
            self.v_dir.set(d)

    def _open_dir(self):
        folder = self.v_dir.get() or DEF_DIR
        os.makedirs(folder, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(folder)
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception:
            pass

    # ------------------------------------------------------------ cambios en vivo
    def _recall_layout(self):
        """Si ha cambiado qué cámaras salen en el mosaico: la colocación que tenía esta misma
        combinación la última vez (orden, disposición, por columnas), o si no se ha visto nunca,
        la que llega junto a la que tenía al lado (ver LAYOUT_MEMORY_MAX). True si cambió algo."""
        if self.recording:
            return False
        cur = frozenset(self.order)
        prev, self._layout_set = self._layout_set, cur
        if cur == prev or not cur:
            return False
        e = layout_find(self._layouts, cur)
        if e is not None:
            changed = (self.order != e["order"] or self.v_struct.get() != e["structure"] or
                       bool(self.v_trans.get()) != e["transpose"])
            self.order = list(e["order"])
            self._quiet_set(self.v_struct, e["structure"] if parse_structure(
                e["structure"], len(cur)) is not None else AUTO)
            self._quiet_set(self.v_trans, e["transpose"])
            if changed:
                log.info("colocación recordada para %s: %s", " · ".join(self.order), e["structure"])
            return changed
        if not prev:                            # al arrancar: las de la última vez no son nuevas
            prev = frozenset(x for x in (self._cfg.get("order") or []) if isinstance(x, str))
        order = layout_place(self.order, cur - prev, self._layouts)
        changed, self.order = order != self.order, order
        return changed

    def _remember_layout(self):
        """Anota cómo está colocada ahora la combinación de cámaras del mosaico."""
        if self.recording or not self.order or frozenset(self.order) != self._layout_set:
            return
        s = self.v_struct.get()
        if parse_structure(s, len(self.order)) is None:
            s = AUTO
        self._layouts = layout_remember(self._layouts, self.order, s, bool(self.v_trans.get()),
                                        time.time())

    def _on_change(self, *_a):
        if self._loading:
            return
        self._recall_layout()
        self._remember_layout()
        self._update_info()
        self._redraw_map()
        if not self.recording and not self.paused:
            if self._restart_job:
                self.root.after_cancel(self._restart_job)
            self._restart_job = self.root.after(900, self._auto_preview)
            if self.previewing:
                self._set_status("Aplicando cambios…")

    def _update_info(self):
        g = self._geometry()
        if not g:
            self.lbl_size.config(text="Sin cámaras marcadas.")
            return
        if g.get("feat"):
            txt = "Vídeo final {0}×{1} · {2} cámara(s) · reparto auto con {3} destacada{4} ★".format(
                g["W"], g["H"], len(g["labels"]), g["feat"][0], "s" if g["feat"][0] > 1 else "")
        else:
            txt = "Vídeo final {0}×{1} · {2} cámara(s) · reparto {3}{4}{5}".format(
                g["W"], g["H"], len(g["labels"]), structure_label(g["rows"]),
                " (auto)" if g["auto"] else "", " por columnas" if g["transpose"] else "")
        if g["W"] * g["H"] > 8300000:
            txt += "\nAviso: más de 4K; la grabación puede ir lenta. Baja el ancho."
        self.lbl_size.config(text=txt)

    # ------------------------------------------------------------ modo de captura automático
    def _engine_start(self, plan, **kw):
        """(hilo de fondo) Para ffmpeg, resuelve el modo de las cámaras en «Auto» y arranca.
        Si una cámara rechaza su modo («Could not set video options») prueba con otro y,
        por último, con el de fábrica del driver, en vez de tratarlo como cámara ocupada."""
        self.eng.stop()
        self._auto_modes(plan)
        if plan.get("hub"):
            # motor nuevo: cada cámara se abre (todas a la vez) y se reconecta sola en el
            # concentrador, así que ni la prueba previa de red ni el intermediario de las
            # encadenadas hacen falta -- y ffmpeg ya no puede fallar por una cámara
            self._chain_net_cams({"sync": "-"})          # cierra intermediarios que quedaran
            self._chain_info = {}
            res = self.eng.start(plan, **kw)
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            for key, kind, what in (("vcam", "vcam_off", "la cámara virtual"),
                                    ("ipout", "ip_off", "la salida en red")):
                port = str((plan.get(key) or {}).get("port") or "")
                if not ok and port and not self.eng._abort and ":" + port in err:
                    log.warning("%s no conecta; se arranca sin ella:\n%s", what, err[-300:])
                    plan.pop(key, None)
                    self._tray_q.append((kind, "ffmpeg no pudo conectar con {0} (¿cortafuegos?).".format(what)))
                    res = self.eng.start(plan, **kw)
                    ok, err = res if isinstance(res, tuple) else (False, str(res))
            if not ok:
                self.hub.close(wait=False)     # no arrancó: que las cámaras no queden abiertas
            return res
        self._preflight_net_cams(plan)
        self._chain_net_cams(plan)
        res = self.eng.start(plan, **kw)
        ok, err = res if isinstance(res, tuple) else (False, str(res))
        if not ok and plan.get("vcam") and not self.eng._abort and \
                re.search(r"127\.0\.0\.1|tcp://|connection (?:refused|reset|timed out)", err, re.I):
            log.warning("la salida de la cámara virtual no conecta; se arranca sin ella:\n%s", err[-300:])
            plan.pop("vcam", None)
            self._tray_q.append(("vcam_off", "ffmpeg no pudo conectar con la cámara virtual (¿cortafuegos?)."))
            res = self.eng.start(plan, **kw)
        ok, err = res if isinstance(res, tuple) else (False, str(res))
        if not ok and plan.get("ipout") and not self.eng._abort and \
                re.search(r"127\.0\.0\.1|tcp://|connection (?:refused|reset|timed out)", err, re.I):
            log.warning("la salida en red no conecta; se arranca sin ella:\n%s", err[-300:])
            plan.pop("ipout", None)
            self._tray_q.append(("ip_off", "ffmpeg no pudo conectar con la salida en red (¿cortafuegos?)."))
            res = self.eng.start(plan, **kw)
        for _ in range(5):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            if ok or self.eng._abort:
                break
            if is_mode_error(err):
                if not self._drop_bad_mode(plan, err):
                    break
            elif not self._drop_bad_cam(plan, err):
                break
            res = self.eng.start(plan, **kw)
        return res

    def _chain_net_cams(self, plan):
        """(hilo de fondo, antes de arrancar) «Reloj común» con cámaras de red que son otro cam-ui
        (su «En la red»): cada una pasa por su ChainClock, que la entrega con un retraso fijo
        conocido, y aquí se le rebaja el «Retardo ms» en ese retraso más lo que tarda el ffmpeg
        del otro PC -- así cae a la vez que las cámaras de este PC (medido: ±1 fotograma, frente
        a +88... más de 1000 ms sin esto). Solo con «reloj común»: con «marcas del dispositivo»
        cada cámara va a su aire igualmente. Una cámara que no es un cam-ui (un móvil, una app
        tipo IP Webcam) no contesta a su reloj y se queda exactamente como antes.
        Ahora mismo DESACTIVADO (ver CHAIN_SYNC_ENABLED): no toca nada y cierra los intermediarios
        que hubiera."""
        with self._chain_lk:
            chains = dict(self._chains)
        used, info = set(), {}
        if CHAIN_SYNC_ENABLED and plan.get("sync", "clock") == "clock":
            labels = plan.get("labels") or []
            for i, c in enumerate(plan.get("cams") or []):
                spec = (c.get("spec") or "").strip()
                if c.get("_offline") or not _is_net_spec(spec) or not chain_clock_url(spec):
                    continue
                if self.eng._abort:
                    return
                ch = chains.get(spec)
                if ch is None:
                    if time.time() - self._chain_no.get(spec, 0) < 30:
                        continue                       # hace nada que no contestó: no insistir
                    if chain_probe_clock(spec) is None:
                        self._chain_no[spec] = time.time()
                        continue
                    ch = chains[spec] = ChainClock(spec)
                    with self._chain_lk:
                        self._chains[spec] = ch
                if not ch.wait_ready(2.5):
                    continue                           # un cam-ui anterior, sin horas: tal cual
                lat, pipe = ch.compensation_ms()
                used.add(spec)
                c["spec"] = ch.local_url
                c["delay"] = float(c.get("delay", 0) or 0) - (lat + pipe)
                lab = labels[i] if i < len(labels) else spec
                info[lab] = lat + pipe
                log.info("reloj común con %s: llega en %d ms fijos + %d del otro PC; "
                         "diferencia de relojes %+.1f ms", lab, lat, pipe, (ch.offset or 0) * 1000)
        self._chain_info = info
        with self._chain_lk:                           # las que ya no se usan, fuera
            for spec in [s for s in self._chains if s not in used]:
                self._chains.pop(spec).close()

    def _preflight_net_cams(self, plan):
        """(hilo de fondo, llamado desde _engine_start antes de arrancar ffmpeg de verdad)
        Prueba de red: cada cámara de red del plan que no esté ya marcada «sin señal» se prueba
        por separado -- todas a la vez, con un margen corto (ver NET_PREFLIGHT_SECS /
        NET_PREFLIGHT_TIMEOUT_US) -- antes de integrarla tal cual en el mosaico real. La que no
        responda a tiempo (o conecte pero no entregue ni un fotograma de vídeo válido) se marca
        "_offline" desde el principio, exactamente igual que si ffmpeg ya hubiera fallado al
        abrirla (ver build_command/_offline_lavfi y _drop_bad_cam): así nunca comparte el mismo
        proceso de ffmpeg que una cámara local de verdad mientras se decide si responde o no, y
        no puede retrasar el arranque lo bastante como para desbordarle el búfer en tiempo real a
        otra (caso real: una EOS Webcam Utility real se quedaba con el búfer lleno y tiraba abajo
        todo el proceso mientras ffmpeg seguía esperando a una cámara de red que ni conectaba).
        Sin ninguna cámara de red en el plan (el caso normal) no hace nada -- ningún retraso para
        quien no la usa."""
        if self.eng._abort:
            return
        cams = plan.get("cams") or []
        labels = plan.get("labels") or []
        jobs, idx_by_key = [], {}
        for i, c in enumerate(cams):
            if c.get("_offline") or not _is_net_spec(c.get("spec")):
                continue
            if _is_listen_spec(c.get("spec")):
                # (una emisión recibida, pack 63: con el motor de siempre, ffmpeg entero se
                # quedaría esperándola; solo con el motor nuevo)
                c["_offline"] = True
                log.info("«%s»: las emisiones recibidas solo van con el motor nuevo",
                         labels[i] if i < len(labels) else "?")
                continue
            key = str(i)
            jobs.append((key, "video", c["spec"], c.get("mode")))
            idx_by_key[key] = i
        if not jobs:
            return
        results = _preflight_probe(jobs, self.eng.ffmpeg)
        for key, i in idx_by_key.items():
            if self.eng._abort:
                return
            r = results.get(key) or {}
            if r.get("frames"):
                continue
            cams[i]["_offline"] = True
            lab = labels[i] if i < len(labels) else (cams[i].get("spec") or "?")
            log.warning("prueba de red: «%s» no respondió a tiempo (o sin vídeo válido); se "
                       "arranca como «sin señal»:\n%s", lab, (r.get("err") or "")[-300:])
            self._tray_q.append(("cam_offline", lab))

    def _drop_bad_cam(self, plan, err):
        """Si el error identifica una cámara (DirectShow local o de red) que ffmpeg no pudo
        abrir, la sustituye por un marcador «sin señal» (build_command / _offline_lavfi) y deja
        que el resto del mosaico siga, en vez de que todo el proceso (vista previa + grabación,
        que comparten uno solo) se caiga por esa única cámara. False si el error no identifica
        ninguna cámara del plan, o si esa cámara YA se había marcado antes en este mismo
        intento (para no reintentar sin fin si ni el propio marcador consigue arrancar)."""
        i = failing_cam_index(plan["cams"], err)
        if i is None or plan["cams"][i].get("_offline"):
            return False
        plan["cams"][i]["_offline"] = True
        labs = plan.get("labels") or []
        lab = labs[i] if i < len(labs) else (plan["cams"][i].get("spec") or "?")
        log.warning("«%s» no se pudo abrir; se sustituye por «sin señal» y se sigue:\n%s",
                   lab, err[-300:])
        self._tray_q.append(("cam_offline", lab))
        return True

    def _drop_bad_mode(self, plan, err):
        """Marca como inválido el modo de la cámara que falló y le pone otro. False si no procede."""
        kind, spec = failing_spec(err)
        if kind != "video":
            return False
        for i, cam in enumerate(plan["cams"]):
            if cam.get("spec") == spec:
                break
        else:
            return False
        bad = cam.get("mode") or ""
        if not bad:
            return False                     # ya sin opciones y aun así falla: no es culpa del modo
        lab = plan["labels"][i]
        cs = self.cams.get(lab)
        drops = plan.setdefault("_drops", {})
        drops[lab] = drops.get(lab, 0) + 1
        if cs is not None:
            cs.bad_modes.add(bad)
            alts = [m for m in cs.modes if m not in cs.bad_modes]
            # dos alternativas como mucho; después, el modo de fábrica del driver (sin opciones)
            cam["mode"] = (pick_auto_mode(alts, plan.get("fps", 30), ok=cs.ok_modes) or "") \
                if drops[lab] <= 2 else ""
        else:
            cam["mode"] = ""
        log.warning("«%s» rechaza el modo %s -> %s", lab, bad, cam["mode"] or "(modo de fábrica)")
        self._tray_q.append(("badmode", (lab, bad, cam["mode"])))
        return True

    def _auto_modes(self, plan):
        fps = plan.get("fps", 30)
        for lab, cam in zip(plan.get("labels", []), plan["cams"]):
            cs = self.cams.get(lab)
            if cs is None or not cam.get("spec"):
                continue
            explicit = bool(_MODE_PARSE.match(cam.get("mode") or ""))
            if not cs.modes and not cs.modes_tried:
                try:
                    cs.modes = list_camera_modes(cam["spec"])
                    cs.modes_tried = True
                    log.info("modos de «%s»: %s", lab, cs.modes)
                except Exception as e:
                    log.warning("no se pudieron listar los modos de «%s»: %r", lab, e)
            if explicit:
                if not cs.modes or cam["mode"] in cs.modes:
                    continue                               # el usuario eligió un modo válido
                log.warning("«%s»: el modo %s no está entre los que anuncia la cámara", lab, cam["mode"])
                self._tray_q.append(("badmode", (lab, cam["mode"], None)))
                cam["mode"] = None
            pick = pick_auto_mode([m for m in cs.modes if m not in cs.bad_modes], fps, ok=cs.ok_modes)
            if pick:
                cam["mode"] = pick
                cs.auto_mode = pick
                log.info("modo automático de «%s»: %s", lab, pick)

    # ------------------------------------------------------------ hilos de fondo
    def _bg(self, fn, done):
        self.busy = True
        self._refresh_buttons()

        name = getattr(fn, "__name__", "fn")
        gen = self._gen

        def run():
            t = time.time()
            log.info("bg: inicio %s", name)
            try:
                res = fn()
            except Exception as e:           # noqa
                log.error("bg: %s fallo:\n%s", name, traceback.format_exc())
                res = e
            log.info("bg: fin %s en %.2fs", name, time.time() - t)
            self._bgq.append((done, res, gen))
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ vista previa
    def toggle_preview(self):
        """La vista previa está siempre activa; este botón solo la pausa para liberar las cámaras."""
        if self.busy or self.recording:
            return
        if self.previewing:
            self.paused = True
            self._stop_preview()
        else:
            self.paused = False
            self._start_preview()

    def _auto_preview(self):
        """Mantiene la vista previa en marcha: arranca o reinicia cuando algo cambia."""
        self._restart_job = None
        if self.recording or self.paused or self._idle_mini():
            return
        if self.busy:
            self._restart_job = self.root.after(500, self._auto_preview)
            return
        if not self.order:
            if self.previewing:
                self._stop_preview()
            return
        if self.previewing:
            self._restart_preview()
        else:
            self._start_preview(auto=True)

    def _start_preview(self, retry=0, auto=False):
        if self._idle_mini():
            return                                  # el modo mini no usa la vista previa
        plan = self._plan()
        if plan is None:
            if not auto:
                messagebox.showwarning("Sin cámaras", "Marca al menos una cámara en la pestaña Cámaras.")
            return
        self.save_config()
        self._run_labels, self._run_color = list(plan["labels"]), dict(plan["run_color"])
        self._run_plan, self._tinfo_t = plan, 0.0
        self._slow_warned = set()
        self._stuck_warned = False     # cada intento nuevo merece su propio plazo (ver _on_stuck)
        self._set_status("Abriendo dispositivos…" if retry == 0 else
                         "Reintentando (los dispositivos tardan en liberarse)… {0}".format(retry))

        def done(res):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            if ok:
                self.previewing = True
                self._last_fc = -1
                self._set_status(self._edit_hint() if self.editing else
                                 "Vista previa en marcha · {0} cámara(s).".format(len(plan["cams"])) +
                                 self._resync_note())
            elif retry < 3 and retry > 0:
                self.root.after(900, lambda: self._start_preview(retry + 1))
            else:
                self.previewing = False
                self.paused = True          # evita reintentar en bucle; F5 para reanudar
                self._set_status("No se pudo iniciar. Pulsa F5 para reintentar.")
                self._start_failed("Error al iniciar la vista previa", plan, err)
            self._refresh_buttons()

        self._bg(lambda: self._engine_start(plan), done)

    def _explain_start_error(self, plan, err):
        """Texto claro: qué dispositivo falló y qué probar."""
        kind, spec = failing_spec(err)
        who = ""
        if kind == "video" and plan:
            for i, c in enumerate(plan.get("cams", [])):
                if c.get("spec") == spec:
                    who = "No se pudo abrir la cámara «{0}».\n\n".format(plan["labels"][i])
                    break
            else:
                who = "No se pudo abrir una cámara.\n\n"
        elif kind == "audio":
            who = "No se pudo abrir un dispositivo de audio.\n\n"
        tips = ""
        if is_busy_error(err):
            tips = ("\n\nCausas habituales:\n"
                    "• Otra aplicación (Teams, OBS, el navegador, otra copia de CamUI o un "
                    "ffmpeg.exe que se quedó abierto) está usando la cámara.\n"
                    "• Varias cámaras USB en el mismo hub o puerto: no hay ancho de banda para todas. "
                    "Repártelas en puertos distintos o baja la resolución/FPS.\n"
                    "• La cámara no admite el modo elegido: pon «Captura: Auto».\n"
                    "Se reintentó varias veces con esperas crecientes.")
        elif is_mode_error(err):
            tips = ("\n\nLa cámara rechazó el modo de captura (tamaño / fps / formato), también el "
                    "de fábrica del driver. Pulsa «Detectar» y «Probar modos» en la pestaña Encuadre.")
        else:
            tips = ("\n\nSi una cámara no admite el modo elegido, pon «Captura: Auto». "
                    "Prueba también «Marcas del dispositivo».")
        return who + (err or "ffmpeg terminó al iniciar.") + tips

    def _start_failed(self, title, plan, err):
        msg = self._explain_start_error(plan, err)
        if not is_busy_error(err):
            messagebox.showerror(title, msg)
            return
        pids = [p for p in ffmpeg_pids() if p != os.getpid()]
        if pids:
            q = (msg + "\n\nHay {0} proceso(s) ffmpeg.exe abiertos (PID {1}) que pueden estar reteniendo "
                 "la cámara. ¿Cerrarlos y reintentar?").format(len(pids), ", ".join(map(str, pids)))
            if messagebox.askyesno(title, q):
                for p in pids:
                    try:
                        subprocess.run(["taskkill", "/F", "/PID", str(p)], timeout=8,
                                       capture_output=True, creationflags=CREATE_NO_WINDOW)
                    except Exception as e:
                        log.warning("taskkill %s: %r", p, e)
                log.info("ffmpeg huérfanos cerrados: %s", pids)
                self._retry_preview(1200)
            return
        if messagebox.askretrycancel(title, msg):
            self._retry_preview(300)

    def _retry_preview(self, delay=300):
        self.paused = False
        self.root.after(delay, lambda: None if (self.busy or self.previewing or self.recording)
                        else self._start_preview())

    def _on_badmode(self, lab, bad, new):
        """(hilo principal) Una cámara rechazó su modo: se quita de la lista y vuelve a «Auto»."""
        cs = self.cams.get(lab)
        if cs is None:
            return
        cs.modes = [m for m in cs.modes if m != bad]
        if cs.mode.get() == bad:
            self._loading = True                 # no reiniciar la vista previa por este cambio
            try:
                cs.mode.set("Auto")
            finally:
                self._loading = False
        if self.sel == lab:
            self.w_mode.config(values=["Auto"] + cs.modes)
        self._set_status("«{0}» no admite el modo {1}: {2}.".format(
            lab, bad, "probando {0}".format(new) if new else "se usa el modo de fábrica del driver"
            if new == "" else "vuelve a Auto"))

    def _net_watch(self):
        """(motor de siempre; hilo de Tk, en cada _tick) Una cámara de red «sin señal» -- no
        respondía al arrancar el mosaico (_preflight_net_cams: p. ej. el otro PC se estaba
        reiniciando en ese momento) o se cortó con todo ya en marcha (ffmpeg sigue, pero su
        casilla se queda congelada en la última imagen para siempre) -- antes ya no se volvía a
        intentar hasta tocar algo a mano. Ahora: la que se corta pasa a «sin señal» en su
        rótulo, y cada NET_RETRY_SECONDS se prueba en segundo plano si responden; en cuanto una
        lo hace, se reinicia el mosaico para meterla (nunca grabando: cortaría el vídeo)."""
        plan = self._run_plan
        if not self.previewing or plan is None or self.eng.hub_on:
            return
        cams = plan.get("cams") or []
        labels = plan.get("labels") or []
        with self.eng.lock:
            dead = set(self.eng.dead_inputs)
        for i in sorted(dead):
            if i < len(cams) and _is_net_spec(cams[i].get("spec")) and not cams[i].get("_offline"):
                cams[i]["_offline"] = True
                self._tinfo_t = 0.0
                lab = labels[i] if i < len(labels) else cams[i].get("spec")
                log.warning("«%s» se ha cortado con el mosaico en marcha: «sin señal» hasta que "
                            "vuelva a responder", lab)
                self._set_status("«{0}» se ha cortado: en cuanto vuelva a responder, se "
                                 "incorpora sola.".format(lab))
        if self._net_plan is not plan:
            self._net_plan, self._net_wait = plan, NET_RETRY_SECONDS
        while self._net_back:
            p, back = self._net_back.popleft()
            if p is not plan:
                continue
            if not back:
                # sigue sin responder: se espacian las pruebas (10, 15, 22... hasta 60 s), que
                # un PC apagado toda la noche no llene camui.log de intentos
                self._net_wait = min(60.0, self._net_wait * 1.5)
                continue
            if self.recording:
                self._set_status("«{0}» vuelve a responder: entrará en el mosaico al parar de "
                                 "grabar.".format(", ".join(back)))
                continue
            log.info("cámaras de red que vuelven a responder: %s; se reinicia el mosaico", back)
            self._set_status("«{0}» vuelve a responder: se incorpora al mosaico…".format(
                ", ".join(back)))
            self._restart_preview()
            return
        if self._net_probing or self.busy or self.recording or \
                time.time() - self._net_probe_t < self._net_wait:
            return
        jobs = [(str(i), "video", c["spec"], c.get("mode")) for i, c in enumerate(cams)
                if c.get("_offline") and _is_net_spec(c.get("spec"))]
        if not jobs:
            return
        self._net_probe_t, self._net_probing = time.time(), True
        ff = self.eng.ffmpeg

        def run():
            back = []
            try:
                res = _preflight_probe(jobs, ff)
                back = [labels[int(k)] if int(k) < len(labels) else k
                        for k, r in sorted(res.items()) if r.get("frames")]
            except Exception:
                log.exception("reintento de cámaras de red")
            finally:
                self._net_back.append((plan, back))
                self._net_probing = False
        threading.Thread(target=run, daemon=True).start()

    def _on_cam_offline(self, lab):
        """(hilo principal) Una cámara (de red o local) no se pudo abrir al (re)arrancar: en su
        sitio del mosaico queda un marcador «sin señal» y el resto sigue. Se vuelve a intentar
        de verdad la próxima vez que se reinicie la vista previa (cambiar un ajuste, quitar y
        volver a marcar la cámara, «Reiniciar», etc.) -- esto no reintenta ella sola en caliente."""
        net = any(l == lab and i < len((self._run_plan or {}).get("cams") or []) and
                  _is_net_spec(self._run_plan["cams"][i].get("spec"))
                  for i, l in enumerate((self._run_plan or {}).get("labels") or []))
        if net and not self.eng.hub_on:
            self._set_status("«{0}» no responde: sigue el resto, con un aviso «sin señal» en su "
                             "sitio; se vuelve a intentar sola cada {1:g} s.".format(
                                 lab, NET_RETRY_SECONDS))
            return
        self._set_status("«{0}» no se pudo conectar: sigue el resto, con un aviso «sin señal» "
                         "en su sitio. Para reintentarla, vuelve a aplicar algún cambio (o "
                         "«⚠ Reiniciar»).".format(lab))

    def panic_reset(self):
        """Botón de pánico: cierra TODOS los ffmpeg (también los huérfanos que retienen una
        cámara), cancela lo que esté en curso y vuelve a empezar."""
        if getattr(self, "_panic_on", False):
            return
        sync_dir = None
        if getattr(self, "_sync", None) is not None:   # la prueba de «Sincronizar»: se tira
            sync_dir = self._sync.get("dir")
            self._sync, self.recording = None, False
            self._rec_parts = []
            self._lock(False)
            self.phonecam.sync.set("error", "Cancelado (se reiniciaron las cámaras).")
        if self.recording and not messagebox.askyesno(
                "Reiniciar cámaras",
                "Se está grabando. Reiniciar corta la grabación (lo grabado hasta ahora se guarda)."
                "\n\n¿Continuar?"):
            return
        self._panic_on = True
        rec_path, rec_final = (self.rec_path, self.rec_final) if self.recording else (None, None)
        self._gen += 1                           # ignora los trabajos de fondo que estén colgados
        self.eng._abort = True                   # y los reintentos del motor
        self.recording = self.previewing = False
        self.paused = False
        if self._restart_job:
            try:
                self.root.after_cancel(self._restart_job)
            except Exception:
                pass
            self._restart_job = None
        self._set_status("Reiniciando: cerrando todos los ffmpeg…")
        log.warning("PÁNICO: cerrando ffmpeg")

        def work():
            try:
                self.hub.close(wait=False)       # que sus cámaras no se vuelvan a abrir solas
            except Exception:
                pass
            pids = set(ffmpeg_pids()) | set(self.hub.pids())
            p = self.eng.proc
            if p is not None and p.poll() is None:
                pids.add(p.pid)
            pids.discard(os.getpid())
            n = sum(1 for pid in sorted(pids) if kill_pid(pid))
            try:
                self.eng.stop(timeout_wait=2.0)
                self.hub.close(wait=True, timeout=3.0)
            except Exception:
                log.error("pánico, stop:\n%s", traceback.format_exc())
            shown = ""
            if rec_path:
                try:
                    shown = self._finalize(rec_path, rec_final)[1]
                except Exception:
                    log.error("pánico, finalizar:\n%s", traceback.format_exc())
            if sync_dir:
                shutil.rmtree(sync_dir, ignore_errors=True)
            time.sleep(RELEASE_GAP + 0.5)
            self._tray_q.append(("panic_done", (n, shown)))
        threading.Thread(target=work, daemon=True).start()

    def _panic_done(self, n, shown):
        self.eng._abort = False
        self._panic_on = False
        self.busy = False
        self.rec_clock0 = None
        self._lock(False)
        msg = "Reiniciado: {0} proceso(s) ffmpeg cerrado(s).".format(n)
        if shown:
            msg += " Vídeo guardado: {0}".format(shown)
        self._set_idle(msg)
        if not self._idle_mini():
            self.root.after(300, lambda: None if (self.busy or self.previewing or self.recording)
                            else self._start_preview(auto=True))

    def _stop_preview(self):
        self.previewing = False
        # también suelta las cámaras del motor nuevo: pausar es para liberarlas
        self._bg(self.eng.release_devices, lambda r: self._set_idle("Vista previa detenida."))

    def _restart_preview(self):
        self._restart_job = None
        if not self.previewing or self.recording or self._idle_mini():
            return
        if self.busy:
            self._restart_job = self.root.after(500, self._restart_preview)
            return
        plan = self._plan()
        if plan is None:
            self._stop_preview()
            return
        self._run_labels, self._run_color = list(plan["labels"]), dict(plan["run_color"])
        self._run_plan, self._tinfo_t = plan, 0.0
        self.previewing = False

        def work():
            self.eng.stop()
            time.sleep(0.0 if plan.get("hub") else 0.5)   # el concentrador no suelta las cámaras
            return self._engine_start(plan)

        def done(res):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            self.previewing = ok
            self._last_fc = -1
            if ok:
                self._set_status(self._edit_hint() if self.editing else
                                 "Cambios aplicados." + self._resync_note())
            else:
                self.paused = True
                self._set_idle("No se pudo aplicar el cambio. Pulsa F5 para reintentar.")
                self._start_failed("No se pudo aplicar el cambio", plan, err)
            self._refresh_buttons()

        self._bg(work, done)

    # ------------------------------------------------------------ cámara virtual
    def toggle_vcam(self, *_a):
        """Activa / desactiva la cámara virtual (el mosaico como cámara para Teams, Zoom, Meet…)."""
        if self.busy:
            self._set_status("Un momento…")
            return
        if self.vcam_on:
            self._vcam_disable()
        elif self.recording:
            self._set_status("Para activar la cámara virtual termina antes la grabación.")
            self._refresh_buttons()
        else:
            self._vcam_enable()

    def _vcam_enable(self, quiet=False):
        """Abre la cámara virtual de OBS. quiet: al arrancar, sin diálogos. True si queda activa."""
        mod = self.vcam._module or load_pyvirtualcam()
        if mod is None:
            if quiet:
                log.info("cámara virtual: falta pyvirtualcam")
                self._later_status("Cámara virtual: falta pyvirtualcam (usa el botón 📹 para instalarlo).")
            else:
                self._vcam_offer_install()
            self._refresh_buttons()
            return False
        w, h = vcam_size_value(self.v_vsize.get())
        try:
            self.vcam.open(w, h, min(30, self._fps()))
        except Exception as e:
            log.error("cámara virtual: no se pudo abrir: %s", e)
            self._refresh_buttons()
            if quiet:
                self._later_status("No se pudo abrir la cámara virtual (¿OBS instalado?). Pulsa 📹 para "
                                   "ponerla.")
            else:
                self._vcam_problem(e)
            return False
        self.vcam_on = True
        self.paused = False
        self._vcam_changed("Cámara virtual activa: «{0}» {1}×{2}.".format(
            self.vcam.device or "OBS Virtual Camera", w, h), quiet)
        return True

    def _vcam_disable(self, why=None):
        if not self.vcam_on and not self.vcam.active:
            return
        self.vcam_on = False
        self.vcam.release()
        self._vcam_changed(why or "Cámara virtual desactivada.", False)
        if why:
            self._later_status(why)

    def _vcam_changed(self, msg, quiet):
        self._refresh_buttons()
        self._tray_update(menu=True)
        if quiet:
            return                         # al arrancar: la primera vista previa ya la incluye
        self.save_config()
        self._set_status(msg)
        if self.recording:
            return                         # el ffmpeg en marcha se actualiza al terminar la grabación
        if self._idle_mini():
            self._sync_preview()           # mini sin cámara virtual: se liberan las cámaras
        elif self.order:
            self._schedule_restart(200)    # reinicia la vista previa con (o sin) la salida virtual

    def _later_status(self, txt):
        self.root.after(2500, lambda: self._set_status(txt))

    def _vcam_problem(self, err):
        """(pack 65) No se pudo abrir la cámara virtual: en vez de un mensaje con una dirección
        que no se puede pulsar, una ventana que ofrece arreglarlo -- instalar OBS Studio (con
        winget; si no hay, abrir su página de descarga) o, si ya está, registrar su cámara virtual
        (como administrador) -- y, hecho eso, la vuelve a abrir sola."""
        old = getattr(self, "_vcam_dlg", None)
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass
        missing = vcam_missing_error(err)
        obs = obs_install_dir() if missing else None
        reg = obs_vcam_register_cmd(obs) if obs else None
        tried = getattr(self, "_vcam_fix_tried", False)
        top = tk.Toplevel(self.root)
        self._vcam_dlg = top
        top.title("Cámara virtual")
        top.configure(bg=BG)
        top.transient(self.root)
        top.resizable(False, False)
        frm = ttk.Frame(top)
        frm.pack(fill="both", expand=True, padx=16, pady=14)
        if missing and not obs:
            kind = "install"
            txt = ("Para ofrecer el mosaico como una cámara más (Teams, Zoom, Meet…) se usa la "
                   "cámara virtual de OBS Studio, y no está instalado en este PC.\n\n"
                   "OBS Studio es gratis. Se instala una vez y no hace falta abrirlo.")
        elif missing and reg and not tried:
            kind = "register"
            txt = ("OBS Studio está instalado, pero su cámara virtual no está registrada en Windows "
                   "(pasa a veces tras actualizar OBS).\n\n"
                   "Se puede registrar ahora: Windows pedirá permiso de administrador.")
        else:
            kind = "other"
            txt = ("No se pudo abrir la cámara virtual.\n\n" + str(err).strip()[-400:] + "\n\n" +
                   ("Ya se registró y sigue sin aparecer: prueba a reiniciar el PC. " if tried else "") +
                   "Si OBS tiene su cámara virtual iniciada, ciérrala (solo puede usarla un programa).")
        ttk.Label(frm, text=txt, wraplength=430, justify="left").pack(anchor="w")
        prog = ttk.Label(frm, text="", style="Muted.TLabel", wraplength=430, justify="left")
        prog.pack(anchor="w", pady=(8, 0))
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(12, 0))
        acts = []

        res = {}

        def busy(msg):
            prog.config(text=msg)
            for b in acts:
                b.state(["disabled"])
            res.clear()
            top.after(150, wait)

        def wait():
            # el trabajo va en otro hilo; Tk solo se toca desde aquí
            if not top.winfo_exists():
                return
            if "r" in res:
                done_fix(*res["r"])
            else:
                top.after(150, wait)

        def done_fix(ok, msg):
            if not top.winfo_exists():
                return
            if ok:
                top.destroy()
                self._vcam_fix_tried = True
                self._set_status("Listo: se vuelve a abrir la cámara virtual…")
                self.root.after(300, self._vcam_enable)
            else:
                prog.config(text="No se pudo: {0}".format(msg))
                for b in acts:
                    b.state(["!disabled"])

        def install():
            busy("Instalando OBS Studio… (puede tardar unos minutos; Windows pedirá permiso)")
            self._set_status("Instalando OBS Studio…")

            def run():
                ok, msg = winget_install_obs()
                log.info("cámara virtual: instalar OBS con winget: %s %s", ok, msg[-300:])
                res["r"] = (ok, msg)
            threading.Thread(target=run, daemon=True).start()

        def register():
            busy("Registrando la cámara virtual de OBS… (acepta el permiso de Windows)")

            def run():
                ok, code = run_elevated_wait(*reg)
                log.info("cámara virtual: registrar la de OBS: %s %s", ok, code)
                res["r"] = (ok and code == 0, code if ok else code)
            threading.Thread(target=run, daemon=True).start()

        def web():
            self._open_url(OBS_DOWNLOAD_URL)
        ttk.Button(btns, text="Cerrar", command=top.destroy).pack(side="right")
        if kind == "install":
            if winget_exe():
                acts.append(ttk.Button(btns, text="Instalar OBS Studio", style="Accent.TButton",
                                       command=install))
            acts.append(ttk.Button(btns, text="Abrir la página de descarga", command=web))
        elif kind == "register":
            acts.append(ttk.Button(btns, text="Registrar la cámara virtual", style="Accent.TButton",
                                   command=register))
        else:
            acts.append(ttk.Button(btns, text="Página de OBS Studio", command=web))
        for b in acts:
            b.pack(side="left", padx=(0, 6))
        top.bind("<Escape>", lambda e: top.destroy())
        try:
            _center_over(top, self.root)
        except Exception:
            pass
        self._vcam_dlg_info = dict(top=top, kind=kind, text=txt, prog=prog,
                                   buttons=[str(b.cget("text")) for b in acts], acts=acts)

    def _vcam_offer_install(self):
        if self._vcam_asked and not messagebox.askyesno(
                "Cámara virtual", "pyvirtualcam sigue sin estar instalado. ¿Intentar instalarlo de nuevo?"):
            return
        self._vcam_asked = True
        if messagebox.askyesno(
                "Cámara virtual",
                "Para ofrecer el mosaico como una cámara más en Teams, Zoom, Meet… hace falta el "
                "paquete «pyvirtualcam» (pequeño; se instala con pip y necesita internet) y tener "
                "OBS Studio instalado (gratis; no hace falta abrirlo).\n\n¿Instalar pyvirtualcam ahora?"):
            self._set_status("Instalando pyvirtualcam…")

            def run():
                ok, msg = pip_install("pyvirtualcam")
                self._tray_q.append(("vcam_installed", (ok, msg)))
            threading.Thread(target=run, daemon=True).start()

    def _on_vsize(self, *_a):
        """Cambio de tamaño de la cámara virtual: si está activa se vuelve a abrir."""
        if self._loading or not self.vcam_on:
            return
        if self.recording:
            return
        self.vcam_on = False
        self.vcam.release()
        self._vcam_enable()

    # ------------------------------------------------------------ salida en red
    def toggle_ipout(self, *_a):
        """Activa / desactiva la salida en red (ver el mosaico desde otro equipo o móvil)."""
        if self.busy:
            self._set_status("Un momento…")
            return
        if self.ipout_on:
            self._ip_disable()
        elif self.recording:
            self._set_status("Para activar la salida en red termina antes la grabación.")
            self._refresh_buttons()
        else:
            self._ip_enable()

    def _ip_port(self):
        try:
            p = int(self.v_ipport.get())
            if 1024 <= p <= 65535:
                return p
        except Exception:
            pass
        return IP_PORT_DEFAULT

    def _ip_url_list(self, port):
        """Todas las direcciones donde probar, ya en formato URL, como lista suelta (una por
        tarjeta de red de este equipo, lo más fiable también desde el móvil, y al final el
        nombre del equipo -- más fácil de recordar; funciona en muchas redes Windows sin más,
        pero no siempre desde un móvil). Ver _ip_urls() para la versión en un solo texto."""
        ips = _local_ips()
        urls = [_http_url(ip, port, "/") for ip in ips]
        if not urls:
            urls = [_http_url("(la IP de este equipo)", port, "/")]
        urls.append(_http_url(socket.gethostname(), port, "/"))
        if _host_local():
            urls.append(_http_url(_host_local(), port, "/"))
        return urls

    def _ip_urls(self, port):
        """Todas las direcciones donde probar, unidas en un solo texto (para la bandeja y el
        aviso del estado; en Ajustes cada una se muestra aparte, como enlace clicable -- ver
        _ip_url_list y _set_link_list)."""
        return ", ".join(self._ip_url_list(port))

    def _set_link_list(self, frame, intro, urls):
        """Rellena «frame» (un ttk.Frame vacío, en el sitio de la antigua etiqueta de una sola
        línea) con, si se da «intro», una línea de texto normal, y debajo una línea por cada
        dirección de «urls», cada una de verdad clicable: la abre en el navegador de este mismo
        equipo (para comprobar rápido que responde), con el cursor de mano al pasar por encima --
        igual que ya hacía la dirección de la barra de estado (ver _open_ip_url). Con «urls»
        vacío solo se ve «intro» (p.ej. «No está activa.»)."""
        for w in frame.winfo_children():
            w.destroy()
        row = 0
        if intro:
            ttk.Label(frame, text=intro, style="Muted.TLabel", wraplength=380,
                      justify="left").grid(row=row, column=0, sticky="w")
            row += 1
        for url in urls:
            lbl = ttk.Label(frame, text=url, style="Muted.TLabel", cursor="hand2")
            lbl.grid(row=row, column=0, sticky="w")
            lbl.bind("<Button-1>", lambda e, u=url: self._open_url(u))
            row += 1

    def _open_url(self, url):
        """Clic en cualquier dirección clicable de la interfaz: la abre en el navegador
        predeterminado de este mismo equipo, para comprobar rápido que responde."""
        try:
            webbrowser.open(url)
            self._set_status("Abriendo en el navegador: {0}".format(url))
        except Exception:
            pass

    def _ip_primary_url(self):
        """Una sola dirección (la mejor suposición: la IP, o el nombre si no hay IP) para copiar
        al portapapeles con un solo clic."""
        ips = _local_ips()
        host = ips[0] if ips else socket.gethostname()
        return _http_url(host, self.ipsrv.port, "/")

    def _ip_dual_url(self):
        """IP + nombre del equipo, las dos en formato URL, para sitios con poco espacio (barra
        de estado, bandeja): si una de las dos no resuelve en el otro aparato, queda la otra a
        mano sin tener que ir a Ajustes a buscarla."""
        ips = _local_ips()
        port = self.ipsrv.port
        urls = [_http_url(ips[0], port, "/")] if ips else []
        urls.append(_http_url(socket.gethostname(), port, "/"))
        return ", ".join(urls)

    def _open_ip_url(self, *_a):
        """Clic en la dirección de la barra de estado: la abre en el navegador predeterminado
        (de este mismo equipo, para comprobar rápido que funciona)."""
        if not self.ipout_on:
            return
        self._open_url(self._ip_primary_url())

    def _open_in_vlc(self, *_a):
        """Abre el vídeo de «En la red» directamente en VLC (si está instalado), en vez del
        navegador. Desde ahí, el propio menú de VLC Reproducción -> Renderizador ya permite
        enviarlo a un Chromecast de la misma red (VLC transcodifica él mismo; cam-ui no tiene
        que hacer nada más). VLC no tiene AirPlay integrado -- solo existe como función del
        propio macOS, así que no sirve para el Windows al que apunta cam-ui."""
        if not self.ipout_on:
            self._set_status("Antes activa «En la red».")
            return
        url = "http://127.0.0.1:{0}/stream.mjpg".format(self.ipsrv.port)
        vlc = _find_vlc()
        if not vlc:
            if messagebox.askyesno(
                    "Abrir en VLC",
                    "No se encontró VLC instalado en este equipo.\n\n"
                    "VLC puede reproducir este vídeo y, desde su propio menú Reproducción -> "
                    "Renderizador, enviarlo a un Chromecast de la misma red sin que cam-ui tenga "
                    "que hacer nada más.\n\n¿Abrir la página de descarga de VLC "
                    "(videolan.org)?"):
                webbrowser.open("https://www.videolan.org/vlc/")
            return
        try:
            subprocess.Popen([vlc, url], creationflags=CREATE_NO_WINDOW)
            self._set_status("Abriendo en VLC… (allí: Reproducción -> Renderizador, para "
                             "enviarlo a un Chromecast)")
        except Exception as e:
            messagebox.showerror("Abrir en VLC", "No se pudo abrir VLC.\n\n{0}".format(
                str(e).strip()[-300:]))

    def _ip_enable(self, quiet=False):
        """Abre la salida en red. quiet: al arrancar, sin diálogos. True si queda activa. El
        tamaño elegido es el máximo: lo que de verdad se manda lleva la forma del mosaico (ver
        _plan / ip_fit_size)."""
        w, h = ip_size_value(self.v_ipsize.get())
        port = self._ip_port()
        try:
            self.ipsrv.open(w, h, IP_FPS, port)
        except OSError as e:
            log.error("salida en red: no se pudo abrir: %s", e)
            self._refresh_buttons()
            msg = "No se pudo abrir el puerto {0} (¿ya está en uso? prueba con otro en «Ajustes»).".format(port)
            if quiet:
                self._later_status(msg)
            else:
                messagebox.showerror("En la red", msg + "\n\n{0}".format(str(e).strip()[-300:]))
            return False
        except Exception as e:
            log.error("salida en red: no se pudo abrir: %s", e)
            self._refresh_buttons()
            if quiet:
                self._later_status("No se pudo activar la salida en red.")
            else:
                messagebox.showerror("En la red", "No se pudo activar la salida en red.\n\n{0}".format(
                    str(e).strip()[-300:]))
            return False
        self.ipout_on = True
        self.paused = False
        self._ip_changed("En la red: {0}".format(self._ip_urls(port)), quiet)
        return True

    def _ip_disable(self, why=None):
        if not self.ipout_on and not self.ipsrv.active:
            return
        self.ipout_on = False
        self.ipsrv.release()
        self._ip_changed(why or "Salida en red desactivada.", False)
        if why:
            self._later_status(why)

    def _ip_changed(self, msg, quiet):
        self._refresh_buttons()
        self._tray_update(menu=True)
        if getattr(self, "frm_ipurl", None) is not None:
            if self.ipout_on:
                self._set_link_list(self.frm_ipurl, "Disponible en:",
                                    self._ip_url_list(self.ipsrv.port))
            else:
                self._set_link_list(self.frm_ipurl, "No está activa.", [])
        if quiet:
            return                         # al arrancar: la primera vista previa ya la incluye
        self.save_config()
        self._set_status(msg)
        if self.recording:
            return                         # el ffmpeg en marcha se actualiza al terminar la grabación
        if self._idle_mini():
            self._sync_preview()           # mini sin salida en red: se liberan las cámaras
        elif self.order:
            self._schedule_restart(200)    # reinicia la vista previa con (o sin) la salida en red

    def _on_ipsize(self, *_a):
        """Cambio de tamaño de la salida en red: si está activa se vuelve a abrir."""
        if self._loading or not self.ipout_on:
            return
        if self.recording:
            return
        self.ipout_on = False
        self.ipsrv.release()
        self._ip_enable()

    def _on_ipport_commit(self, *_a):
        """Cambio de puerto confirmado (Intro o al salir del campo): si está activa se reabre."""
        if self._loading or not self.ipout_on or self.recording:
            return
        if self._ip_port() == self.ipsrv.port:
            return
        self.ipout_on = False
        self.ipsrv.release()
        self._ip_enable()

    # ------------------------------------------------------------ cámara del móvil
    def _phonecam_port(self):
        try:
            p = int(self.v_phonecamport.get())
            if 1024 <= p <= 65535:
                return p
        except Exception:
            pass
        return PHONECAM_PORT_DEFAULT

    def _phonecam_url(self):
        ips = _local_ips()
        host = ips[0] if ips else socket.gethostname()
        return _https_url(host, self.phonecam.port, "/cam?t={0}".format(self.phonecam.token))

    def _front_http_route(self, path):
        """(hilos de FrontDoor) A qué servidor de siempre va una petición que llega por el 80."""
        p = path.split("?", 1)[0]
        if p in ("/certificado", "/certificado.cer"):
            return self.phonecam.cert_port if self.phonecam.active else None
        if p in ("/movil", "/add", "/cam", "/sync") or p.startswith("/cam/") or \
                p.startswith("/sync/"):                               # ojo: /camui/clock no
            return "https"                    # escrito sin «https://»: se redirige
        return self.ipsrv.port if self.ipsrv.active else None

    def _phonecam_add_url(self):
        """Dirección fija (sin ningún código al final) para que un móvil se empareje -- ver el
        comentario junto a «/add» en _PhoneCamHandler. Esta es la que se enseña al activar la
        función; la de _phonecam_url() (con el token) solo se usa ya por dentro, en el QR que
        se genera para cada emparejamiento nuevo."""
        ips = _local_ips()
        host = ips[0] if ips else socket.gethostname()
        return _https_url(host, self.phonecam.port, _add_path())

    def _phonecam_add_url_list(self):
        """Todas las direcciones de «/add», una por cada IP de este equipo (y al final el
        nombre del equipo), para que se vean todas en Ajustes -- no solo la primera que se
        adivina -- igual que ya se hace en «En la red» (ver _ip_url_list)."""
        ips = _local_ips()
        urls = [_https_url(ip, self.phonecam.port, _add_path()) for ip in ips]
        if not urls:
            urls = [_https_url("(la IP de este equipo)", self.phonecam.port, _add_path())]
        # el nombre: «.local» es el que entienden iPhone/iPad (y muchos Android) sin más
        urls.append(_https_url(_host_local() or socket.gethostname(), self.phonecam.port,
                               _add_path()))
        return urls

    def _phonecam_cert_url(self):
        """Dirección HTTP normal (sin cifrar a propósito -- ver el comentario junto a
        _PhoneCamCertHandler) donde instalar, solo en iPhone/iPad, el certificado de confianza
        de cam-ui. Solo existe mientras «Cámara del móvil» está activa."""
        ips = _local_ips()
        host = ips[0] if ips else socket.gethostname()
        if FRONT.http_ok:
            return _http_url(host, None, "/certificado")
        return "http://{0}:{1}/".format(host, self.phonecam.cert_port)

    def _phonecam_qr_photo(self, url):
        """Imagen (Tk) del código QR con la dirección, o None si falta el paquete «qrcode»
        (opcional: sin él solo se pierde el QR, la dirección en texto sigue funcionando igual)."""
        try:
            import qrcode
            img = qrcode.make(url, box_size=4, border=2).convert("RGB")
            return ImageTk.PhotoImage(img)
        except Exception as e:
            log.info("QR de la cámara del móvil no disponible: %r", e)
            return None

    def _phonecam_enable(self, quiet=False):
        """Enciende los dos servidores (ver PhoneCamHub). quiet: al arrancar, sin diálogos."""
        try:
            self.phonecam.start(self._phonecam_port())
        except OSError as e:
            log.error("cámara del móvil: no se pudo abrir: %s", e)
            self._refresh_buttons()
            msg = "No se pudo abrir el puerto {0} (¿ya está en uso? prueba con otro en «Ajustes»).".format(
                self._phonecam_port())
            if quiet:
                self._later_status(msg)
            else:
                messagebox.showerror("Cámara del móvil", msg + "\n\n{0}".format(str(e).strip()[-300:]))
            return False
        except ModuleNotFoundError as e:
            # «cryptography» (certificado HTTPS, ver _phonecam_ensure_cert) va en requirements.txt
            # como obligatorio, pero quien instaló cam-ui hace tiempo y desde entonces solo se ha
            # ido actualizando sola (que solo cambia camui.py, nunca los paquetes de Python) puede
            # no tenerlo igualmente -- aquí se ofrece instalarlo, en vez de dejar un callejón sin
            # salida con el nombre interno de un módulo que a quien usa cam-ui no le dice nada.
            pkg = (getattr(e, "name", None) or "cryptography").split(".")[0]
            log.error("cámara del móvil: falta el paquete «%s»: %s", pkg, e)
            self._refresh_buttons()
            if quiet:
                self._later_status(
                    "Cámara del móvil: falta el paquete «{0}» -- ábrela en Ajustes para "
                    "instalarlo.".format(pkg))
            else:
                self._phonecam_offer_install(pkg)
            return False
        except Exception as e:
            log.error("cámara del móvil: no se pudo activar: %s", e)
            self._refresh_buttons()
            if quiet:
                self._later_status("No se pudo activar la cámara del móvil.")
            else:
                messagebox.showerror("Cámara del móvil", "No se pudo activar.\n\n{0}".format(
                    str(e).strip()[-300:]))
            return False
        self.phonecam_on = True
        self._phonecam_changed(quiet)
        return True

    def _phonecam_offer_install(self, pkg="cryptography"):
        """Mismo patrón que pystray/pyvirtualcam (ver _tray_boot/_vcam_offer_install): pregunta,
        instala con pip en un hilo aparte, y si sale bien reintenta sola la activación."""
        if messagebox.askyesno(
                "Cámara del móvil",
                "Para esto hace falta el paquete «{0}» (certificado HTTPS; se instala con pip y "
                "necesita internet). No parece estar instalado -- puede pasar si cam-ui se ha ido "
                "actualizando solo desde una versión antigua, porque eso solo cambia el programa, "
                "nunca los paquetes de Python que usa.\n\n¿Instalarlo ahora?".format(pkg)):
            self._set_status("Instalando {0}…".format(pkg))

            def run():
                ok, msg = pip_install(pkg)
                self._tray_q.append(("phonecam_pkg_installed", (ok, msg)))
            threading.Thread(target=run, daemon=True).start()

    def _phonecam_disable(self):
        if not self.phonecam_on and not self.phonecam.active:
            return
        self.phonecam_on = False
        self.phonecam.stop()
        self._phonecam_changed(False)

    def _phonecam_changed(self, quiet):
        self._refresh_buttons()
        self._phonecam_clear_pair_qr()          # también deja frm_phonecamurl en su texto normal
        if quiet:
            return
        self.save_config()
        self._set_status("Cámara del móvil activada." if self.phonecam_on else
                         "Cámara del móvil desactivada.")

    def _phonecam_show_pair_qr(self, url):
        """Un móvil llegó a «/add» y ya tiene el permiso de su cámara (ver /add/ready): se
        muestra aquí el QR de esa sesión nueva para que lo lea él mismo, con su propia cámara,
        sin salir de esa página -- en cuanto lo lea, navega solo a la URL que lleva dentro. Se
        muestra en dos sitios a la vez: dentro de la pestaña «Ajustes» (de siempre) y en un
        diálogo flotante que aparece al instante encima de lo que sea que haya abierto en ese
        momento (PhoneCamQrDialog) -- así no hace falta estar ya en esa pestaña para verlo."""
        if getattr(self, "lbl_phonecamqr", None) is None or not self.phonecam_on:
            return
        photo = self._phonecam_qr_photo(url)
        self._phonecam_qr_img = photo                  # referencia viva, si no Tk la olvida
        self.lbl_phonecamqr.config(image=photo or "")
        if photo is not None:
            self._set_link_list(self.frm_phonecamurl,
                                "Un móvil está esperando: apunta su cámara a este código.", [])
        else:
            # sin el paquete «qrcode» no hay imagen que mostrar, pero la dirección en texto
            # sigue valiendo igual (se puede teclear a mano en el móvil, aunque sea incómodo) --
            # y, ya que aparece, que sea clicable también aquí mismo, por si se quiere probar
            self._set_link_list(self.frm_phonecamurl,
                                "Un móvil está esperando: abre esto a mano en su navegador:", [url])
        self._phonecam_pair_shown_at = time.time()
        self._phonecam_popup_qr(url, photo)

    def _phonecam_popup_qr(self, url, photo):
        self._phonecam_close_popup_qr()
        on_install = None if photo is not None else self._phonecam_offer_qr_install
        try:
            self._phonecam_qr_dialog = PhoneCamQrDialog(self.root, photo, url, on_install)
        except Exception as e:
            log.info("no se pudo abrir el diálogo del QR de la cámara del móvil: %r", e)
            self._phonecam_qr_dialog = None

    def _phonecam_offer_qr_install(self, url):
        """Botón «Instalar «qrcode»…» del propio diálogo del QR (ver PhoneCamQrDialog), cuando
        no hay imagen que mostrar por faltar ese paquete -- mismo patrón de pip_install que
        _phonecam_offer_install. Solo hace falta volver a pedir la imagen y reabrir el mismo
        diálogo con la misma URL: la sesión de emparejamiento sigue esperando igual."""
        if messagebox.askyesno(
                "Cámara del móvil",
                "Para mostrar el código QR (en vez de la dirección en texto, incómoda de "
                "teclear a mano) hace falta el paquete «qrcode» (pequeño; se instala con pip y "
                "necesita internet). No parece estar instalado.\n\n¿Instalarlo ahora?"):
            self._set_status("Instalando qrcode…")

            def run():
                ok, msg = pip_install("qrcode")
                self._tray_q.append(("phonecam_qr_installed", (ok, msg, url)))
            threading.Thread(target=run, daemon=True).start()

    def _phonecam_close_popup_qr(self):
        dlg = getattr(self, "_phonecam_qr_dialog", None)
        if dlg is not None:
            dlg.close()
        self._phonecam_qr_dialog = None

    def _phonecam_show_cert_dialog(self):
        """Botón «Instalar certificado (solo iPhone/iPad)» de Ajustes: abre PhoneCamCertDialog
        con el QR (o la dirección en texto) para instalarlo. Hace falta que «Cámara del móvil»
        esté encendida, porque el certificado que se instala es el de _PhoneCamCertHandler, que
        corre junto al resto de servidores de PhoneCamHub (ver PhoneCamHub.start)."""
        if not self.phonecam_on or not self.phonecam.active:
            messagebox.showinfo(
                "Certificado para iPhone/iPad",
                "Primero activa «Cámara del móvil» (botón de arriba) -- este certificado se "
                "sirve junto con ella.")
            return
        url = self._phonecam_cert_url()
        photo = self._phonecam_qr_photo(url)
        self._phonecam_cert_qr_img = photo              # referencia viva, si no Tk la olvida
        dlg = getattr(self, "_phonecam_cert_dialog", None)
        if dlg is not None:
            dlg.close()
        on_install = None if photo is not None else self._phonecam_offer_cert_qr_install
        try:
            self._phonecam_cert_dialog = PhoneCamCertDialog(self.root, photo, url, on_install)
        except Exception as e:
            log.info("no se pudo abrir el diálogo del certificado para iPhone/iPad: %r", e)
            self._phonecam_cert_dialog = None

    def _phonecam_offer_cert_qr_install(self, url):
        """Mismo patrón que _phonecam_offer_qr_install, pero para el QR del certificado: al
        terminar, en vez de reabrir el emparejamiento, reabre este mismo diálogo."""
        if messagebox.askyesno(
                "Certificado para iPhone/iPad",
                "Para mostrar el código QR (en vez de la dirección en texto, incómoda de "
                "teclear a mano) hace falta el paquete «qrcode» (pequeño; se instala con pip y "
                "necesita internet). No parece estar instalado.\n\n¿Instalarlo ahora?"):
            self._set_status("Instalando qrcode…")

            def run():
                ok, msg = pip_install("qrcode")
                self._tray_q.append(("phonecam_cert_qr_installed", (ok, msg, url)))
            threading.Thread(target=run, daemon=True).start()

    def _phonecam_show_devices_dialog(self):
        """Botón «Administrar dispositivos móviles» de Ajustes: lista los móviles que ya se emparejaron
        antes (ver PhoneCamHub.list_devices) y deja «olvidar» cualquiera. No hace falta que
        «Cámara del móvil» esté encendida -- la lista vive en su propio archivo aparte (ver
        PHONECAM_DEVICES_FILE), no en la sesión en marcha."""
        dlg = getattr(self, "_phonecam_devices_dialog", None)
        if dlg is not None:
            dlg.close()
        try:
            self._phonecam_devices_dialog = PhoneCamDevicesDialog(self.root, self.phonecam)
        except Exception as e:
            log.info("no se pudo abrir «Administrar dispositivos móviles»: %r", e)
            self._phonecam_devices_dialog = None

    def _phonecam_clear_pair_qr(self):
        self._phonecam_pair_shown_at = 0.0
        if getattr(self, "lbl_phonecamqr", None) is not None:
            self.lbl_phonecamqr.config(image="")
        self._phonecam_qr_img = None
        if getattr(self, "frm_phonecamurl", None) is not None:
            if self.phonecam_on:
                self._set_link_list(
                    self.frm_phonecamurl,
                    "Accede a cualquiera de estas direcciones desde el navegador del móvil "
                    "para añadir la cámara de tu móvil a la lista de dispositivos:",
                    self._phonecam_add_url_list())
            else:
                self._set_link_list(self.frm_phonecamurl, "No está activa.", [])
        self._phonecam_close_popup_qr()

    def _on_phonecampass(self, *_a):
        """La contraseña de «/add» (Salida → Cámara del móvil) vale en cuanto se escribe; se
        guarda en config.json al salir del campo (ver _on_phonecampass_commit)."""
        self.phonecam.password = self.v_phonecampass.get()

    def _on_phonecampass_commit(self, *_a):
        if not self._loading:
            self.save_config()

    def _on_phonecamport_commit(self, *_a):
        if self._loading or not self.phonecam_on:
            return
        if self._phonecam_port() == self.phonecam.port:
            return
        self.phonecam.stop()
        self.phonecam_on = False
        self._phonecam_enable()

    def _phonecam_auto_add(self, name, url):
        """Un móvil mandó su primer fotograma de verdad (ver PhoneCamHub.feed): se añade solo
        al mosaico, como cualquier otra cámara de red (mismo camino que «Añadir cámara de
        red…», ver _net_cam_dialog) -- se llama desde _tick(), ya en el hilo de Tk."""
        self._phonecam_clear_pair_qr()      # llegar hasta aquí significa que el QR ya se leyó
        if self.recording or self.busy:
            # igual que al añadir una cámara de red a mano: no se toca la lista mientras se
            # graba o hay una operación en curso. El móvil sigue mandando fotogramas aparte (su
            # sesión no caduca por esto); si se quiere esa conexión en concreto, basta con
            # recargar la página del móvil cuando termine la grabación.
            self._set_status("Móvil «{0}» conectado, pero hay que esperar a que termine la "
                             "grabación para añadirlo al mosaico.".format(name))
            return
        label = self._phonecam_reusable(name, url)
        again = label is not None
        if again:
            # el mismo móvil que vuelve (recargó la página, se cortó la wifi...): ocupa el sitio
            # de su conexión anterior, que ya no manda nada, con sus ajustes -- en vez de otra
            # casilla al final y la de antes «Sin señal»
            cam = self.net_cams[label]
            cam["spec"] = url
            if self.vdev.get(label) is not cam:
                self.vdevs = [d for d in self.vdevs if d.get("label") != label] + [cam]
                self.vdev[label] = cam
        else:
            label = base = _phone_icon(name) + " " + name
            n = 2
            while label in self.vdev:
                label = "{0} #{1}".format(base, n)
                n += 1
            cam = {"name": name, "alt": None, "label": label, "spec": url, "net": True, "phone": True}
            self.net_cams[label] = cam
            self.vdevs.append(cam)
            self.vdev[label] = cam
        if label not in self.cams:              # con los ajustes de la última vez, si se conoce
            self.cams[label] = CamState(label, self._cam_mem.get(label), self._cb)
        self.cams[label].use = True
        if label not in self.order:
            self.order.append(label)
        self.sel = label
        self._fill_tree()
        self._bind_detail()
        self._redraw_map()
        self._update_info()
        self._on_change()
        self._set_status(("Móvil «{0}» conectado de nuevo: en su sitio del mosaico." if again else
                          "Móvil «{0}» conectado: añadido al mosaico.").format(
                              cam.get("name") or name))

    def _lan_sync(self):
        """(cada segundo) Anuncia este cam-ui si «En la red» está encendida, y pone en la lista de
        cámaras los otros cam-ui que se oyen en la red (sin marcar; como «🖥 <su nombre>») -- y
        quita los que ya no se oyen, si no se estaban usando. Ver LanFinder."""
        lan = getattr(self, "lan", None)
        if lan is None:
            return
        lan.offer = self.ipsrv.port if (self.ipout_on and self.ipsrv.active) else None
        if self.recording or self.busy or self.editing:
            return
        peers = lan.peers()
        by_hand = [(d.get("spec") or "").strip() for lab, d in self.net_cams.items()
                   if not d.get("lan") and not d.get("phone")]
        mine = dict((lab, d) for lab, d in self.net_cams.items() if d.get("lan"))
        changed = used = False
        alive = set()
        for p_ in peers:
            url = "http://{0}:{1}/stream.mjpg".format(p_["ip"], p_["port"])
            if any(self._lan_same(u, p_["ip"], p_["port"]) for u in by_hand):
                continue                              # ya está, añadida a mano
            lab = next((l for l, d in mine.items() if d.get("name") == p_["name"]), None)
            if lab is None:
                lab = base = "🖥 " + p_["name"]
                n = 2
                while lab in self.vdev or lab in self.net_cams:
                    lab = "{0} #{1}".format(base, n)
                    n += 1
                cam = {"name": p_["name"], "alt": None, "label": lab, "spec": url, "net": True,
                       "lan": True}
                self.net_cams[lab] = mine[lab] = cam
                self.vdevs.append(cam)
                self.vdev[lab] = cam
                if lab not in self.cams:              # con lo de la última vez, si se conoce
                    self.cams[lab] = CamState(lab, self._cam_mem.get(lab), self._cb)
                if self.cams[lab].use and lab not in self.order:
                    self.order.append(lab)            # se usaba la otra vez: a su sitio
                    used = True
                log.info("en la red: «%s» añadido a la lista de cámaras (%s)", lab, url)
                self._set_status("Hay otro cam-ui en la red: «{0}». Márcalo en la lista para "
                                 "verlo aquí.".format(p_["name"]))
                changed = True
            elif mine[lab].get("spec") != url:        # cambió de dirección
                mine[lab]["spec"] = url
                changed = True
                used = used or lab in self.order
            alive.add(lab)
        for lab, d in mine.items():
            if lab not in alive and lab not in self.order:
                self.net_cams.pop(lab, None)
                self.vdevs = [x for x in self.vdevs if x.get("label") != lab]
                self.vdev.pop(lab, None)
                log.info("en la red: «%s» ya no se oye; se quita de la lista", lab)
                changed = True
        if changed:
            self._fill_tree()
            self._redraw_map()
            self._update_info()
            if used:
                self._on_change()

    def _lan_same(self, url, ip, port):
        """¿Esa URL (una cámara de red añadida a mano) es el cam-ui que se anuncia desde ip:port?
        Con nombre (omen.local) en vez de IP, se averigua su IP aparte, sin parar la ventana; y
        127.0.0.1 es este mismo PC."""
        try:
            u = urllib.parse.urlsplit(url)
            host, up = (u.hostname or "").lower(), u.port or 80
        except ValueError:
            return False
        if up != int(port) or not host:
            return False
        mine = set(_local_ips_cached())
        local = lambda h: h in ("127.0.0.1", "localhost") or h in mine
        if host == ip or (local(host) and local(ip)):
            return True
        if re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
            return False
        cache = self.__dict__.setdefault("_lan_dns", {})
        if host not in cache:
            cache[host] = "?"                         # mientras se averigua: por si acaso, sí

            def look(h=host):
                try:
                    cache[h] = socket.gethostbyname(h)
                except Exception:
                    cache[h] = None
            threading.Thread(target=look, daemon=True).start()
        got = cache[host]
        return got == "?" or got == ip or (got is not None and local(got) and local(ip))

    def _phonecam_reusable(self, name, url):
        """La casilla de una conexión anterior de este mismo móvil (mismo nombre, sin el «#2» que
        se le pone a una sesión nueva mientras la vieja no ha caducado) a la que sustituye url:
        la que manda desde la misma IP (el mismo móvil), o la que ya no manda nada desde hace
        PHONECAM_REUSE_STALE s. None si no hay. Con dos móviles que se llaman igual, nunca la de
        otro que siga conectado."""
        sid_of = lambda u: (re.search(r"/phonecam/([^/.?]+)\.mjpg", u or "") or [None, None])[1]
        new_sid = sid_of(url)
        new_ip = self.phonecam.session_ip(new_sid) if new_sid else None
        root_name = re.sub(r" #\d+$", "", name)
        cands = []
        for lab in sorted(self.net_cams, key=lambda l: self.order.index(l) if l in self.order
                          else len(self.order)):
            d = self.net_cams[lab]
            sid = sid_of(d.get("spec"))
            if (not d.get("phone") or not sid or sid == new_sid or
                    re.sub(r" #\d+$", "", d.get("name") or "") != root_name):
                continue
            r = self.phonecam.latest(sid)
            if (r is None or not r[2] or time.time() - r[2] > PHONECAM_REUSE_STALE or
                    (new_ip and self.phonecam.session_ip(sid) == new_ip)):
                cands.append(lab)
        if not cands:
            return None
        plain = _phone_icon(root_name) + " " + root_name
        return plain if plain in cands else cands[0]

    # ------------------------------------------------------------ grabación
    def toggle_rec(self):
        if getattr(self, "_sync", None) is not None:
            self._set_status("Espera a que termine la sincronización (o ciérrala).")
            return
        if self.busy:
            if self.mode == "mini":
                self._set_status("Un momento…")
            return
        if self.editing and not self.recording:
            self._set_status("Termina el encuadre (Esc o «Listo») antes de grabar.")
            return
        if self.recording:
            self._stop_rec()
        elif self.previewing or self.mode == "mini":
            self._start_rec()

    def _start_rec(self):
        plan = self._plan()
        if plan is None:
            self._set_status("No hay cámaras marcadas: elígelas en el modo normal.")
            return
        folder = self.v_dir.get() or DEF_DIR
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception as e:
            messagebox.showerror("Carpeta no válida", str(e))
            return
        base = re.sub(r'[\\/:*?"<>|]', "_", (self.v_name.get() or "Multivista").strip()) or "Multivista"
        ext = "mkv" if self.v_container.get() == "mkv" else "mp4"
        final = os.path.join(folder, "{0}_{1}.{2}".format(
            base, datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), ext))
        outfile = final if ext == "mkv" else final[:-4] + ".rec.mkv"
        self.rec_final = final
        self._rec_parts, self._rec_canvas = [outfile], None
        plan["xaudio"] = self._rec_xaudio = self._xaudio_now(plan)
        if self._rec_xaudio:
            log.info("grabando: el sonido de %s, cada uno en su propia pista",
                     ", ".join("«{0}»".format(a["name"]) for a in self._rec_xaudio))
        warm = max(1.0, self.eng.startup_time + 0.3)
        self.save_config()
        self._run_labels, self._run_color = list(plan["labels"]), dict(plan["run_color"])
        self._run_plan, self._tinfo_t = plan, 0.0
        self.previewing = False
        self._set_status("Abriendo dispositivos para grabar…")

        def work():
            self.eng.stop()
            time.sleep(0.0 if plan.get("hub") else 0.5)
            return self._engine_start(plan, outfile=outfile, warmup=warm)

        def done(res):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            if ok:
                self.recording = True
                self.previewing = True
                self.rec_path = outfile
                self.rec_clock0 = None
                self._last_fc = -1
                self._lock(True)
                self._set_status("Grabando → {0}".format(outfile))
            else:
                messagebox.showerror("Error al grabar", self._explain_start_error(plan, err))
                self._set_idle("No se pudo grabar.")
                self.root.after(500, lambda: self._start_preview(1))
            self._refresh_buttons()

        self._bg(work, done)

    def _rec_resegment(self, lab, size):
        """(motor nuevo, grabando) «lab» se ha girado: se cierra el trozo en curso y se sigue
        grabando en otro con el mosaico recolocado -- mismo tamaño de vídeo (_rec_canvas), para
        que al parar se junten sin recodificar (concat_recordings). Se pierden unas décimas."""
        m = self.eng.meta or {}
        if not (m.get("W") and m.get("H")) or not self._rec_parts or \
                getattr(self, "_sync", None) is not None:
            return
        self._rec_canvas = (int(m["W"]), int(m["H"]))
        plan = self._plan()
        if plan is None:
            return
        first = self._rec_parts[0]
        stem = first[:-8] if first.endswith(".rec.mkv") else first[:-4]
        part = "{0}.parte{1}.rec.mkv".format(stem, len(self._rec_parts) + 1)
        self._rec_parts.append(part)
        plan["xaudio"] = list(self._rec_xaudio)     # las mismas pistas en todos los trozos
        self._reseg_t = time.time()
        log.info("grabando: «%s» girada a %sx%s -> mosaico recolocado en el trozo %d (%s), vídeo %sx%s",
                 lab, size[0], size[1], len(self._rec_parts), part, m["W"], m["H"])
        self._run_labels, self._run_color = list(plan["labels"]), dict(plan["run_color"])
        self._run_plan, self._tinfo_t = plan, 0.0
        self._set_status("«{0}» se ha girado: recolocando el mosaico sin dejar de grabar…".format(lab))

        def work():
            self.eng.stop()
            return self._engine_start(plan, outfile=part, warmup=0.2)

        def done(res):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            if ok and self.recording:
                self.rec_path = part
                self._set_status("Grabando → {0} (mosaico recolocado: «{1}» girada)".format(
                    self.rec_final, lab))
            elif self.recording:
                log.error("trozo nuevo de la grabación: %s", err)
                self._rec_parts.pop()
                self._set_status("No se pudo seguir grabando tras recolocar: se guarda lo grabado.")
                self._stop_rec()
            self._refresh_buttons()

        self._bg(work, done)

    def _stop_rec(self):
        self._set_status("Finalizando el vídeo…")
        self.recording = False
        self.previewing = False
        path, final = self.rec_path, self.rec_final
        parts = [p for p in (self._rec_parts or [path]) if p]
        self._rec_canvas, self._rec_parts = None, []

        def work():
            if self._idle_mini():
                self.eng.release_devices()       # mini: sin vista previa, las cámaras quedan libres
            else:
                self.eng.stop()
            if len(parts) > 1:
                return self._finalize_parts(parts, final)
            return self._finalize(path, final)

        def done(res):
            self._lock(False)
            self.lbl_timer.config(text="")
            ok, shown, msg = res if isinstance(res, tuple) else (False, path, str(res))
            if ok:
                mb = os.path.getsize(shown) / 1048576.0
                self._set_status("Grabado: {0}  ({1:.1f} MB){2}".format(
                    shown, mb, "  · " + msg if msg else ""))
            else:
                self._set_status("ERROR: no se pudo cerrar el vídeo. {0}".format(msg))
            self.root.after(500, lambda: self._start_preview(1))

        self._bg(work, done)

    def _finalize_parts(self, parts, final):
        """Varios trozos (ver _rec_resegment): se juntan en un MKV y, si hace falta, a MP4."""
        parts = [p for p in parts if os.path.isfile(p) and os.path.getsize(p) > 0]
        if not parts:
            return False, final, "no se creó el archivo"
        if len(parts) == 1:
            return self._finalize(parts[0], final)
        joined = final if final.lower().endswith(".mkv") else final[:-4] + ".rec.mkv"
        if joined in parts:
            joined = joined[:-4] + ".junto.mkv"
        ok, msg = concat_recordings(parts, joined, self.eng.ffmpeg)
        if not ok:
            return True, parts[0], "no se pudieron juntar los {0} trozos; quedan en la carpeta " \
                                   "({1})".format(len(parts), msg[-120:])
        return self._finalize(joined, final)

    def _finalize(self, tmp, final):
        """(ok, ruta_final, mensaje). Pasa el MKV temporal al contenedor elegido."""
        if not (tmp and os.path.isfile(tmp) and os.path.getsize(tmp) > 0):
            return False, tmp, "no se creó el archivo"
        if tmp == final:
            return True, final, ""
        ok, msg = remux_recording(tmp, final, self.eng.ffmpeg)
        if ok:
            return True, final, ""
        return True, tmp, "MP4 no generado; el vídeo quedó en MKV"

    # ------------------------------------------------------------ sincronizar (claqueta)
    def _avsync_summary(self):
        return "Ahora: ajuste A/V {0:+d} ms · búfer {1} ms".format(_geti(self.v_avoff),
                                                            max(0, _geti(self.v_abuf, 50)))

    def avsync_open(self, near=None):
        """La ventanita «Sincronía audio ↔ vídeo» (AvSyncDialog): una sola; si ya está, delante."""
        d = getattr(self, "_avsync_dlg", None)
        if near is None and self._sync_dlg is not None and self._sync_dlg.alive:
            near = self._sync_dlg.top
        if d is not None and d.alive:
            if near is not None:
                _place_beside(d.top, near)        # que no tape el QR de «Sincronizar»
            d.lift()
            return
        self._avsync_dlg = AvSyncDialog(self.root, self.v_avoff, self.v_abuf, self.sync_open,
                                        on_close=lambda: setattr(self, "_avsync_dlg", None),
                                        near=near)

    def sync_open(self):
        """Botón «Sincronizar»: abre la ventana con el QR de la claqueta (ver SYNC_CODE). Un
        móvil la abre, se le da a «Empezar» (en él o aquí), se enseña a cada cámara, «Terminar», y
        cam-ui graba una prueba, mide y ajusta solo el «Retardo ms» de cada cámara y el «Ajuste
        A/V» del sonido."""
        if self._sync_dlg is not None and self._sync_dlg.alive:
            try:
                self._sync_dlg.top.lift()
            except Exception:
                pass
            return
        if not self.phonecam.active:
            self._phonecam_enable(quiet=True)     # la claqueta la sirve «Cámara del móvil»
        if not self.phonecam.active:
            messagebox.showerror("Sincronizar", "No se pudo abrir el servidor de la página del "
                                 "móvil (el de «Cámara del móvil», puerto {0}). Prueba con otro "
                                 "puerto en «Ajustes».".format(self._phonecam_port()))
            return
        token = self.phonecam.sync.open()
        ips = _local_ips()
        url = _https_url(ips[0] if ips else socket.gethostname(), self.phonecam.port,
                         "/sync?t={0}".format(token))
        photo = self._phonecam_qr_photo(url)
        self._sync_dlg = SyncDialog(self.root, photo, url, self._sync_button, self._sync_undo,
                                    self._sync_closed, on_audio=self.avsync_open,
                                    on_av=self._sync_drag_av)
        d = self._avsync_dlg
        if d is not None and d.alive:              # abierta desde la ventanita: las dos a la vista
            _place_beside(d.top, self._sync_dlg.top)
            d.lift()
        self._sync_result = ""
        self._sync_ui(force=True)

    def _sync_closed(self):
        """Se cerró la ventana: se cancela una prueba en curso y la página del móvil se apaga."""
        self._sync_dlg = None
        s = self._sync
        if s is not None and s.get("recording"):
            self._sync_finish(cancel="Cancelado.")
        self.phonecam.sync.close()

    def _sync_ui(self, force=False):
        """Pone al día la ventana (unas pocas veces por segundo, desde _tick)."""
        dlg = self._sync_dlg
        if dlg is None or not dlg.alive:
            return
        now = time.time()
        if not force and now - self._sync_ui_t < 0.3:
            return
        self._sync_ui_t = now
        b = self.phonecam.sync
        st = b.state
        ready = b.phone_ready()
        if st == "preparando":
            txt = "Preparando la grabación de prueba…"
        elif st == "grabando":
            s = self._sync or {}
            live = s.get("live")
            if not s.get("t_started"):
                txt = "Grabando la prueba: el móvil cuenta 3, 2, 1…"
            elif live is None:
                txt = ("Grabando la prueba (no se guarda): enseña el móvil a cada cámara, 3 o 4 "
                       "segundos a cada una, y luego «Terminar»…")
            else:
                miss = live.missing()
                txt = "Grabando la prueba (no se guarda): listas {0} de {1} (✓ en el mosaico).".format(
                    len(live.labels) - len(miss), len(live.labels))
                txt += (" Falta enseñar el móvil a: " + ", ".join("«{0}»".format(l) for l in miss) +
                        "." if miss else " Todas: termina sola.")
        elif st == "terminando":
            txt = "Terminando…"
        elif st == "analizando":
            txt = "Midiendo lo que tarda cada cámara…"
        elif st in ("hecho", "error"):
            txt = b.msg.split("\n", 1)[0]
        elif ready:
            txt = "Móvil listo: toca «Empezar» (aquí o en el móvil)."
        elif b.phone_seen():
            txt = "Móvil conectado: toca «Empezar» en él (así puede pitar)."
        else:
            txt = "Esperando a que un móvil abra el código…"
        devs = self._sync_devs()
        dlg.set_devices(devs)
        b.set_devs(devs)                               # el móvil lo pinta igual (drawDevs)
        busy = self._sync is not None
        rec = busy and self._sync.get("recording") and st == "grabando"
        dlg.update(txt, self._sync_result,
                   can_start=rec or (ready and not busy and not self.recording),
                   can_undo=self._sync_prev is not None and not busy and not self.recording,
                   start_text="Terminar" if rec else "Empezar")

    def _sync_devs(self):
        """El mapa de aparatos de «Sincronizar», para su ventana (SyncDialog.set_devices) y para
        el móvil (/sync/state, drawDevs): {"phase": "antes" | "directo" | "medido", "rows": [{"n":
        cámara, "st": "ok" | "falta" | "no", "ms": cuánto va detrás (o None)}], "sound": el
        sonido en esa misma cuenta (o None)}. En directo, cuánto va cada una detrás de la
        primera, ahora (con sus «Retardo ms»: ver SyncLive.lags); medido, lo que llegaba tarde
        cada una respecto al sonido antes de ajustar (ver _sync_apply_result)."""
        s = self._sync
        live = s.get("live") if s else None
        if live is not None and s.get("t_started"):
            lags = live.lags()
            ref = min(lags.values()) if lags else 0.0
            return {"phase": "directo", "sound": None,
                    "rows": [{"n": l, "st": "ok" if l in lags else "falta",
                              "ms": int(round((lags[l] - ref) * 1000)) if l in lags else None}
                             for l in live.labels]}
        if s is None and self._sync_map is not None:
            m = self._sync_map
            base = getattr(self, "_sync_map_base", 0.0)
            rows = []
            for r in m["rows"]:
                r = dict(r)
                cv = self.cams.get(r["n"])
                if r.get("ms") is not None and cv is not None:
                    r["now"] = int(round(r["ms"] + _geti(cv.delay)))   # con su «Retardo» de ahora
                rows.append(r)
            out = dict(m, rows=rows)
            if m.get("sound") is not None:
                out["sound_now"] = int(round(_geti(self.v_avoff) - base))   # con el «Ajuste A/V»
            return out
        labels = list(s["labels"]) if s else list(getattr(self, "_run_labels", None) or [])
        return {"phase": "antes", "sound": None,
                "rows": [{"n": l, "st": "falta", "ms": None} for l in labels]}

    def _sync_drag_av(self, delta):
        """El punto azul del mapa, arrastrado a mano: el sonido delta ms más tarde (o antes)."""
        if self._sync is not None or self.recording:
            return
        v = max(-SYNC_LIMIT_MS, min(SYNC_LIMIT_MS, _geti(self.v_avoff) + int(delta)))
        log.info("sincronizar: sonido movido a mano en el mapa (%+d ms): «Ajuste A/V» %d ms",
                 int(delta), v)
        self.v_avoff.set(v)
        self._sync_ui(force=True)

    def _sync_button(self):
        """«Empezar» / «Terminar» de la ventana."""
        s = self._sync
        if s is None:
            self._sync_begin()
        elif s.get("recording"):
            self.phonecam.sync.set("terminando")      # el móvil lo ve y para (y dice hasta dónde)
            s["t_stop"] = time.time()
            log.info("sincronizar: «Terminar» en el PC")
            self._sync_ui(force=True)

    def _sync_tick(self):
        b = self.phonecam.sync
        if b.token is None and self._sync is None:
            return
        for kind, run, t, extra in b.take():
            s = self._sync
            if kind == "go":
                self._sync_begin()
            elif s is not None and run == s["run"]:
                if kind == "started":
                    s["t_started"] = t
                    if s.get("live") is not None:
                        s["live"].t0 = t + 0.3             # el móvil empieza 0,3 s después de avisar
                    log.info("sincronizar: el móvil empieza la claqueta (prueba %d)", run)
                elif kind == "done":
                    s["t_done"] = t
                    if extra:
                        s["bits"] = int(extra)
                    log.info("sincronizar: el móvil termina, tras %s trozos (%.1f s)", extra,
                             (extra or 0) * SYNC_BIT_S)
        s = self._sync
        if s is not None and s.get("recording"):
            now = time.time()
            live = s.get("live")
            if live is not None and live.version != s.get("live_v"):
                s["live_v"] = live.version
                self._redraw_overlay()                 # ✓ sobre las que ya están
                miss = live.missing()
                if b.state == "grabando":
                    b.set("grabando", "Listas {0} de {1}.{2}".format(
                        len(live.labels) - len(miss), len(live.labels),
                        " Faltan: " + ", ".join(miss) if miss else ""))
                if not miss and not s.get("all_t"):
                    s["all_t"] = now
                    log.info("sincronizar: todas listas en directo")
            if s.get("all_t") and not s.get("t_stop") and not s.get("t_done") and \
                    now - s["all_t"] >= SYNC_LIVE_ALL_DONE_S:
                b.set("terminando")                    # todas vistas: se termina sola
                s["t_stop"] = now
                log.info("sincronizar: todas listas: se termina sola")
            if s.get("t_done") and now - s["t_done"] >= SYNC_TAIL_S:
                self._sync_finish()
            elif s.get("t_started") and not s.get("t_done") and (
                    now - s["t_started"] > SYNC_MAX_S + SYNC_TAIL_S + 15 or
                    (s.get("t_stop") and now - s["t_stop"] > SYNC_TAIL_S + 3)):
                # el móvil no avisó del final: se mide igual, hasta donde pudo llegar
                s["bits"] = int(max(10, (min(now, s.get("t_stop") or now) - s["t_started"]) /
                                    SYNC_BIT_S))
                self._sync_finish()
            elif not s.get("t_started") and now - s["t_rec"] > SYNC_START_TIMEOUT_S:
                self._sync_finish(cancel="El móvil no empezó a parpadear (¿se cerró su página?). "
                                         "Vuelve a probar.")
        self._sync_ui()

    def _sync_begin(self):
        """El móvil (o el botón de la ventana) dice «Empezar»: grabación de prueba, como «Grabar»
        pero a una carpeta temporal y sin tocar nada más."""
        b = self.phonecam.sync
        if self._sync is not None:
            return
        why = None
        if self.recording:
            why = "El PC está grabando: para la grabación y vuelve a probar."
        elif self.editing:
            why = "Termina el encuadre en el PC (Esc o «Listo») y vuelve a probar."
        elif self.busy:
            why = "El PC estaba ocupado: vuelve a tocar «Empezar»."
        plan = None if why else self._plan()
        if why is None and plan is None:
            why = "No hay cámaras en el mosaico: márcalas en el PC."
        if why:
            b.set("error", why)
            self._sync_result = why
            self._sync_ui(force=True)
            return
        run = b.set("preparando", new_run=True)
        self._sync_map = None
        tmpdir = tempfile.mkdtemp(prefix="camui_sincronizar_")
        outfile = os.path.join(tmpdir, "prueba.mkv")
        aud = plan.get("audio") or {}
        plan["xaudio"] = self._xaudio_now(plan)
        s = self._sync = {
            "run": run, "dir": tmpdir, "file": outfile, "labels": list(plan["labels"]),
            "delays": dict((l, _geti(self.cams[l].delay)) for l in plan["labels"]),
            "xaudio": dict((a["name"], int(self._xa_delay.get(a["name"], 0)))
                           for a in plan["xaudio"]),
            "xorder": [a["name"] for a in plan["xaudio"]],
            "av": _geti(self.v_avoff), "has_audio": bool(aud.get("L") or aud.get("R")),
            "recording": False, "t_rec": 0.0, "t_started": 0.0, "t_done": 0.0}
        self._sync_result = ""
        plan["pv_fps"] = int(plan["fps"])          # en directo hace falta ver cada imagen (SyncLive)
        warm = max(1.0, self.eng.startup_time + 0.3)
        self._run_labels, self._run_color = list(plan["labels"]), dict(plan["run_color"])
        self._run_plan, self._tinfo_t = plan, 0.0
        self.previewing = False
        self._set_status("Sincronizar: preparando la grabación de prueba…")
        log.info("sincronizar: prueba %d con %d cámaras %s; sonido: %s; %s fps; motor %s; "
                 "retardos %s; ajuste A/V %s ms; código de %d trozos de %.1f ms", run,
                 len(s["labels"]), s["labels"], "sí" if s["has_audio"] else "no", plan["fps"],
                 "nuevo" if plan.get("hub") else "de siempre", s["delays"], s["av"],
                 SYNC_MAX_BITS, SYNC_BIT_S * 1000)

        def work():
            self.eng.stop()
            time.sleep(0.0 if plan.get("hub") else 0.5)
            return self._engine_start(plan, outfile=outfile, warmup=warm)

        def done(res):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            if self._sync is not s:
                return
            m = self.eng.meta or {}
            if ok and m.get("tiles") and m.get("W") and m.get("H"):
                self.recording = True
                self.previewing = True
                self.rec_path = self.rec_final = outfile
                self._rec_parts, self._rec_canvas = [outfile], None
                self.rec_clock0 = None
                self._last_fc = -1
                self._lock(True)
                s.update(recording=True, t_rec=time.time(), tiles=list(m["tiles"]),
                         W=int(m["W"]), H=int(m["H"]))
                live = s["live"] = SyncLive(s["labels"], m["tiles"], m["W"], m["pw"], m["ph"])
                self.eng.frame_tap = live.tap
                live.start()
                s["live_v"] = -1
                b.set("grabando")
                self._set_status("Sincronizar: enseña el móvil a cada cámara…")
                log.info("sincronizar: grabando la prueba (mosaico %dx%d, vista previa %dx%d)",
                         m["W"], m["H"], m["pw"], m["ph"])
            else:
                self._sync = None
                shutil.rmtree(tmpdir, ignore_errors=True)
                why = "No se pudo grabar la prueba: {0}".format((err or "")[-200:])
                b.set("error", why)
                self._sync_result = why
                self._set_idle("No se pudo grabar la prueba de sincronización.")
                self.root.after(500, lambda: self._start_preview(1))
            self._sync_ui(force=True)
            self._refresh_buttons()

        self._bg(work, done)

    def _sync_finish(self, cancel=None):
        """Para la grabación de prueba y la mide (o la tira, si cancel)."""
        s = self._sync
        if s is None or not s.get("recording"):
            return
        s["recording"] = False
        self.recording = False
        self.previewing = False
        self._rec_parts, self._rec_canvas = [], None
        self.eng.frame_tap = None
        live = s.get("live")
        if live is not None:
            live.close()
            log.info("sincronizar: fin de la prueba%s; en directo, listas %d de %d (vistas %d "
                     "imágenes de la vista previa)", " (" + cancel + ")" if cancel else "",
                     len(live.ok), len(live.labels), live.frames)
        b = self.phonecam.sync
        b.set("error" if cancel else "analizando", cancel or "")
        self._set_status("Sincronizar: midiendo…" if not cancel else "Sincronizar: cancelado.")

        def work():
            self.eng.stop()
            if cancel:
                return None
            return analyze_sync(s["file"], s["tiles"], s["W"], s["H"], s["labels"],
                                has_audio=s["has_audio"], ffmpeg=self.eng.ffmpeg,
                                nbits=s.get("bits"),
                                live=live.lags() if live is not None else None,
                                xaudio=s.get("xorder"))

        def done(res):
            self._lock(False)
            self.lbl_timer.config(text="")
            shutil.rmtree(s["dir"], ignore_errors=True)
            self._sync = None
            if cancel:
                self._sync_result = cancel
            elif isinstance(res, Exception) or not isinstance(res, dict):
                log.error("sincronizar: la medida falló: %r", res)
                self._sync_result = "No se pudo medir la prueba ({0}).".format(res)
                b.set("error", self._sync_result)
            else:
                self._sync_result = self._sync_apply_result(s, res)
                b.set("hecho" if self._sync_prev is not None and s.get("applied") else "error",
                      self._sync_result)
            self._sync_ui(force=True)
            self.root.after(300, lambda: self._start_preview(1))

        self._bg(work, done)

    def _sync_apply_result(self, s, res):
        """Aplica lo medido (sync_corrections) y devuelve el texto del resultado."""
        corr = sync_corrections(res, s["delays"], s["av"], s.get("xaudio") or {})
        self._sync_map = {"phase": "medido", "sound": None,
                          "rows": [{"n": l, "st": "no", "ms": None} for l in s["labels"]]}
        if corr is None:
            return ("No se vio la claqueta en ninguna cámara: no se ha cambiado nada. Enseña la "
                    "pantalla del móvil a cada cámara, más cerca y unos segundos seguidos, mientras "
                    "parpadea.")
        new, av, late, xnew = corr
        self._sync_prev = (dict(s["delays"]), s["av"], dict(self._xa_delay))
        self._xa_delay.update(xnew)
        self._sync_set(new, av)
        s["applied"] = True
        heard = res.get("audio") is not None
        # en el mapa, lo que tarda cada una DE POR SÍ (sin «Retardo» ni «Ajuste A/V»): lo que
        # llegaba tarde, menos el retardo que ya llevaba, más el ajuste que ya llevaba el sonido.
        # (Con lo de antes -- «antes de ajustar» -- salían cuatro a +390 ms y una a -17: los
        # retardos que había dejado la sincronización anterior, no las cámaras.)
        nat = dict((l, late[l] - float(s["delays"].get(l, 0)) + float(s["av"])) for l in late)
        base = 0.0 if heard else min(nat.values())          # sin sonido: desde la primera
        self._sync_map = {"phase": "medido", "sound": 0 if heard else None,
                          "rows": [{"n": l, "st": "ok" if l in nat else "no",
                                    "ms": int(round(nat[l] - base)) if l in nat else None}
                                   for l in s["labels"]]}
        self._sync_map_base = base
        if heard:
            self._av_reset = None              # «Ajuste A/V» ya medido con la cuenta nueva
        slow = max(late, key=lambda l: late[l]) if heard else None
        lines = []
        if heard:
            lines.append("Sincronizado: todo va ahora a la vez que «{0}», la que más tarda en "
                         "llegar.".format(slow) if late[slow] > 15 else
                         "Ya estaba sincronizado: apenas hacía falta cambiar nada.")
        else:
            lines.append("Las cámaras van ahora a la vez entre sí, pero el micrófono no oyó los "
                         "pitidos: el sonido sigue como estaba. (¿Hay micrófono elegido en "
                         "«Audio»? ¿Volumen del móvil?)")
        def seen(r):
            return "{0:.0f} s, ±{1:.0f} ms".format(r[1], max(1.0, r[2] * 1000))
        for lab in s["labels"]:
            r = res["cams"].get(lab)
            if lab in late:
                if heard:
                    what = "llegaba {0} ms {1} que el sonido".format(
                        abs(late[lab]), "más tarde" if late[lab] >= 0 else "antes")
                else:
                    what = "medida"
                lines.append("• «{0}»: {1} (vista {2}) → Retardo {3} ms".format(
                    lab, what, seen(r), new[lab]))
            else:
                lines.append("• «{0}»: no vio la claqueta (sigue como estaba respecto al "
                             "sonido: Retardo {1} ms)".format(lab, new[lab]))
        if heard:
            lines.append("• Sonido (oído {0}): Ajuste A/V {1} ms".format(seen(res["audio"]), av))
        else:
            lines.append("• Sonido: Ajuste A/V {0} ms".format(av))
        for nm in s.get("xorder") or ():
            r = (res.get("xaudio") or {}).get(nm)
            if nm in xnew:
                lines.append("• Sonido de «{0}» (oído {1}): {2:+d} ms respecto al principal".format(
                    nm, seen(r), xnew[nm]))
            else:
                lines.append("• Sonido de «{0}»: no oyó los pitidos (sigue como estaba)".format(nm))
        if max(new.values()) > 400:
            lines.append("La vista previa irá unos {0} s por detrás: es lo que tarda en llegar "
                         "la más lenta.".format(("%.1f" % (max(new.values()) / 1000.0)).replace(".", ",")))
        log.info("sincronizar: %s", " | ".join(lines))
        return "\n".join(lines)

    def _resync_note(self):
        """Aviso tras la vista previa mientras el «Ajuste A/V» esté por volver a medir (pack 58,
        ver _make_vars)."""
        return (" Pulsa «Sincronizar» una vez: el sonido ahora se coloca de otra forma (más "
                "fiable)." if getattr(self, "_av_reset", None) else "")

    def _sync_set(self, delays, av):
        """Pone esos «Retardo ms» y ese «Ajuste A/V» (sin reiniciar la vista previa por cada uno)."""
        self._loading = True
        try:
            for lab, v in delays.items():
                if lab in self.cams:
                    self.cams[lab].delay.set(int(v))
            self.v_avoff.set(int(av))
        finally:
            self._loading = False
        self.save_config()

    def _sync_undo(self):
        if self._sync_prev is None or self._sync is not None or self.recording:
            return
        delays, av, xa = self._sync_prev
        self._sync_prev = None
        self._xa_delay = dict(xa)
        self._sync_set(delays, av)
        self._sync_result = "Deshecho: los retardos y el ajuste A/V vuelven a como estaban."
        self.phonecam.sync.set("esperando")
        self._sync_ui(force=True)
        if self.previewing:
            self._restart_preview()

    def take_photo(self):
        frame, _ = self.eng.get_latest()
        if frame is None:
            return
        folder = self.v_dir.get() or DEF_DIR
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "Foto_{0}.png".format(
            datetime.datetime.now().strftime("%Y%m%d_%H%M%S")))
        try:
            Image.fromarray(np.ascontiguousarray(frame[:, :, ::-1])).save(path)
            self._set_status("Foto guardada: {0}".format(path))
        except Exception as e:
            self._set_status("No se pudo guardar la foto: {0}".format(e))

    # ------------------------------------------------------------ estado de la UI
    def _lock(self, locked):
        def rec(w):
            for ch in w.winfo_children():
                try:
                    if isinstance(ch, ttk.Widget) and str(ch) not in self._live and \
                            not isinstance(ch, (ttk.Frame, ttk.Labelframe, ttk.Label, ttk.Scrollbar)):
                        ch.state(["disabled"] if locked else ["!disabled"])
                except Exception:
                    pass
                rec(ch)
        for tab in self.nb.tabs():
            rec(self.nb.nametowidget(tab))
        self._bind_detail()          # el color sigue activo al grabar; lo demás, bloqueado

    def _set_idle(self, msg):
        self.recording = False
        self.previewing = False
        self._rec_canvas = None
        self.lbl_timer.config(text="")
        self._lock(False)
        self.lbl_info.config(text="")
        self._set_status(msg)
        self._refresh_buttons()

    def _refresh_buttons(self):
        b = self.busy
        m = self.mode != "normal"
        mini = self.mode == "mini"

        def T(full, short):
            return short if m else full
        if self.recording:
            self.btn_prev.config(text=T("▶  Vista previa  (F5)", "▶  Vista"), state="disabled")
            self.btn_rec.config(text=T("■  Parar  (F9)", "■  Parar"),
                                state="disabled" if b else "normal")
        elif self.previewing:
            self.btn_prev.config(text=T("⏸  Pausar vista previa  (F5)", "⏸  Pausa"),
                                 state="disabled" if b else "normal")
            self.btn_rec.config(text=T("●  Grabar  (F9)", "●  Grabar"),
                                state="disabled" if (b or self.editing) else "normal")
        else:
            self.btn_prev.config(text=T("▶  Reanudar vista previa  (F5)", "▶  Vista"),
                                 state="disabled" if b else "normal")
            self.btn_rec.config(text=T("●  Grabar  (F9)", "●  Grabar"),
                                state=("disabled" if b else "normal") if mini else "disabled")
        self.btn_photo.config(text=T("Foto  (F8)", "Foto"),
                              state="normal" if (self.previewing and not b) else "disabled")
        von = self.vcam_on
        vst = "disabled" if (b or (self.recording and not von)) else "normal"
        mark = "●" if von else "○"
        self.btn_vcam.config(text=("📹 " + mark) if mini else ("📹 Virtual " + mark),
                             style="Accent.TButton" if von else "TButton", state=vst)
        if getattr(self, "btn_vcam2", None) is not None:
            self.btn_vcam2.config(text="📹  Apagar cámara virtual" if von else "📹  Activar cámara virtual",
                                  style="Accent.TButton" if von else "TButton", state=vst)
        self._vcam_var.set(von)
        ion = self.ipout_on
        ist = "disabled" if (b or (self.recording and not ion)) else "normal"
        imark = "●" if ion else "○"
        self.btn_ip.config(text=("🌐 " + imark) if mini else ("🌐 Red " + imark),
                           style="Accent.TButton" if ion else "TButton", state=ist)
        if getattr(self, "btn_ip2", None) is not None:
            self.btn_ip2.config(text="🌐  Apagar en la red" if ion else "🌐  Activar en la red",
                                style="Accent.TButton" if ion else "TButton", state=ist)
        if getattr(self, "btn_vlc", None) is not None:
            self.btn_vlc.config(state="disabled" if (b or not ion) else "normal")
        self._ip_var.set(ion)
        if getattr(self, "lbl_ip_bar", None) is not None:
            self.lbl_ip_bar.config(text=("🌐 " + self._ip_dual_url()) if ion else "")
        self._tray_update()

    def _set_status(self, txt):
        self.status.config(text="  " + txt)
        if self.mode == "mini" and not self.recording or txt.startswith("Grabado"):
            self._mini_set(txt)

    # ------------------------------------------------------------ bucle de UI
    def _on_view_resize(self, e):
        self.view.coords(self._ph, e.width / 2, e.height / 2)
        self.view.coords(self._img_item, e.width / 2, e.height / 2)
        self._last_fc = -1
        self._redraw_overlay()

    def _tick(self):
        self._arm_watchdog()
        try:
            if self._tray_q:
                self._tray_drain()
            while self._phonecam_q:
                name, url = self._phonecam_q.popleft()
                self._phonecam_auto_add(name, url)
            self._sync_tick()
            while self._phonecam_pair_q:
                self._phonecam_show_pair_qr(self._phonecam_pair_q.popleft())
            while self._phonecam_remote_q:
                self._phonecam_remote_q.popleft()
                # un móvil pidió, desde el botón de «En la red», que se encienda sola -- sin
                # diálogos que puedan bloquear nada (quiet=True: puede llegar en cualquier
                # momento, sin que haya nadie delante del PC); si de verdad se encendió, se
                # guarda como encendida (igual que el interruptor de Ajustes) y se avisa en la
                # barra de estado, sin bloquear nada, por si hay alguien mirando
                if not self.phonecam_on and self._phonecam_enable(quiet=True):
                    self.save_config()
                    self._set_status("Un móvil encendió «Cámara del móvil» para añadirse.")
            while self._bgq:
                done, res, gen = self._bgq.popleft()
                if gen != self._gen:
                    continue                  # trabajo anterior a un reinicio de pánico
                self.busy = False
                done(res)
                self._refresh_buttons()
            if (self.previewing or self.recording) and not self.busy and not self.eng.is_running():
                self._on_died()
            elif (self.previewing and not self.busy and not self._stuck_warned and
                  self.eng.frame_count == 0 and self.eng._spawn_t and
                  time.time() - self.eng._spawn_t > STUCK_PREVIEW_SECONDS):
                self._on_stuck()
            if self.previewing and self.mode != "mini":
                self._draw_frame()
            self.awake.set(self.previewing or self.recording)   # (incluso con el PC bloqueado)
            self._net_watch()
            if time.time() - getattr(self, "_logrot_t", 0.0) > 2.0:
                self._logrot_t = time.time()
                log_rotate_if_needed()            # día nuevo: registro nuevo
            self._check_sources()
            self._update_mode_label()
            self._tick_n = (getattr(self, "_tick_n", 0) + 1) % 3
            if self._tick_n == 0 and self.mode != "mini":   # VU a ~10 Hz (cuestan 4 ms cada vez)
                self._draw_meters()
            if self._tick_n == 0 and self.ipsrv is not None:
                self.ipsrv.hls_idle_check()       # apaga solo el ffmpeg de HLS si nadie lo mira
            if time.time() - self._lan_t > 1.0:
                self._lan_t = time.time()
                self._lan_sync()
            if time.time() - getattr(self, "_xasum_t", 0.0) > 1.0 and hasattr(self, "v_xasum"):
                self._xasum_t = time.time()
                txt = self._xaudio_summary()
                if self.v_xasum.get() != txt:
                    self.v_xasum.set(txt)
            if self._tick_n == 0 and self.phonecam is not None:
                self.phonecam.drop_stale()        # olvida sesiones de móvil caducadas hace rato
                if (self._phonecam_pair_shown_at and
                        time.time() - self._phonecam_pair_shown_at > PHONECAM_PAIR_TIMEOUT):
                    self._phonecam_clear_pair_qr()    # nadie lo escaneó a tiempo: se retira solo
            if self.recording:
                self._update_timer()
        except Exception as e:          # la UI nunca debe morir por un fallo de dibujo
            log.error("error en _tick:\n%s", traceback.format_exc())
            self.status.config(text="  (aviso) {0}".format(e))
        self.root.after(33, self._tick)

    def _draw_frame(self):
        frame, fc = self.eng.get_latest()
        size = (self.view.winfo_width(), self.view.winfo_height())
        if frame is None or (fc == self._last_fc and size == self._last_size):
            return
        self._last_fc, self._last_size = fc, size
        h, w = frame.shape[:2]
        nw, nh = fit_size(w, h, size[0], size[1], grow=self.mode == "fullscreen")
        # BGR -> RGB sin copiar en NumPy; solo se reescala si la ventana es más pequeña
        pil = Image.frombuffer("RGB", (w, h), frame, "raw", "BGR", 0, 1)
        if (nw, nh) != (w, h):
            pil = pil.resize((nw, nh), getattr(Image, "Resampling", Image).BILINEAR)
        tk_img = self._tkimg
        if tk_img is not None and tk_img.width() == nw and tk_img.height() == nh:
            tk_img.paste(pil)                 # reutiliza la imagen de Tk: mucho más barato
        else:
            self._tkimg = ImageTk.PhotoImage(pil)
            self.view.itemconfig(self._img_item, image=self._tkimg)
        if self._ph_visible:
            self.view.itemconfig(self._ph, state="hidden")
            self._ph_visible = False
        self._redraw_overlay()
        m = self.eng.meta
        info = "Vista previa {0}×{1}  ·  salida {2}×{3}  ·  {4} fps  ·  audio {5}".format(
            w, h, m.get("W", 0), m.get("H", 0), self._fps(),
            "L/R" if m.get("has_audio") else "sin audio")
        if info != self._info_txt:
            self._info_txt = info
            self.lbl_info.config(text=info)

    def _draw_meters(self):
        c = self.meter
        c.delete("all")
        w = max(200, c.winfo_width())
        active = self.previewing and self.eng.meta.get("has_audio")
        now = time.time()
        x0, x1 = 22, w - 62
        span = 80.0                                     # escala: -80 dBFS ... 0 dBFS

        def xpos(db):
            return x0 + (x1 - x0) * max(0.0, min(1.0, (db + span) / span))
        for i, name in enumerate("LR"):
            raw = self.eng.levels[i] if active else -90.0
            self._meter[i] = max(raw, self._meter[i] - 4.5)
            lv = self._meter[i]
            if raw >= self._peak[i] or now - self._peak_t[i] > 1.5:
                self._peak[i], self._peak_t[i] = raw, now
            y = 3 + i * 16
            c.create_text(8, y + 6, text=name, fill=MUTED, anchor="w", font=("Segoe UI", 8, "bold"))
            c.create_rectangle(x0, y, x1, y + 12, fill=BG, outline=LINE)
            if lv > -85:
                xe = max(xpos(lv), x0 + 3)              # siempre visible si hay señal
                # tramos verde / amarillo / rojo
                for lo, hi, col in ((-80, -18, OK_GREEN), (-18, -6, WARN), (-6, 0, REC_RED)):
                    a, b = xpos(lo), min(xpos(hi), xe)
                    if b > a:
                        c.create_rectangle(a, y + 1, b, y + 11, fill=col, outline="")
            for t in (-60, -40, -20, -10, -3):          # marcas de la escala
                c.create_line(xpos(t), y + 8, xpos(t), y + 12, fill=MUTED)
            if self._peak[i] > -85:
                px = xpos(self._peak[i])
                c.create_line(px, y, px, y + 12, fill="#ffffff", width=2)
            c.create_text(x1 + 6, y + 6, anchor="w", fill=FG if lv > -85 else MUTED,
                          font=("Consolas", 8),
                          text="{0:4.0f} dB".format(lv) if lv > -85 else "  -∞ dB")

    def _update_timer(self):
        if self.rec_clock0 is None:
            if self.eng.frame_count > 0:
                self.rec_clock0 = time.time()
            else:
                self.lbl_timer.config(text="iniciando…", foreground=WARN)
                return
        el = int(time.time() - self.rec_clock0)
        mb = 0.0
        for p in (self._rec_parts or [self.rec_path]):
            try:
                mb += os.path.getsize(p) / 1048576.0
            except Exception:
                pass
        dot = "●" if el % 2 == 0 else "○"
        txt = "{0} {1:02d}:{2:02d}:{3:02d}".format(dot, el // 3600, (el // 60) % 60, el % 60)
        if self.mode != "mini":
            txt += "  {0:.0f} MB".format(mb)
        else:
            self.lbl_ms.config(text="{0:.0f} MB".format(mb))
        self.lbl_timer.config(text=txt, foreground=REC_RED)

    def _on_died(self):
        if getattr(self, "_sync", None) is not None and self._sync.get("recording"):
            log.error("sincronizar: ffmpeg se detuvo grabando la prueba:\n%s", self.eng.last_errors())
            self._sync_finish(cancel="Se cortó la grabación de prueba (¿se desconectó una "
                                     "cámara?). Vuelve a probar.")
            return
        was_rec, path, final = self.recording, self.rec_path, self.rec_final
        err = self.eng.last_errors()
        log.error("ffmpeg murio solo (rec=%s). Ultimas lineas:\n%s", was_rec, err)
        self.eng.stop()
        if not was_rec:
            # si no se estaba grabando (solo vista previa) y el error señala justo a una
            # cámara del mosaico actual, se reintenta sola: _start_preview -> _engine_start ya
            # sustituye esa cámara por un marcador «sin señal» si vuelve a fallar (ver
            # _drop_bad_cam), así que el resto sigue en vez de dejar todo caído con un aviso.
            # Si el fallo no se puede identificar con ninguna cámara, se deja el aviso de
            # siempre: mejor un error claro que un reintento ciego sin fin.
            plan = self._plan()
            if plan and failing_cam_index(plan["cams"], err) is not None:
                log.warning("vista previa: se reintenta tras identificar la cámara caída")
                self.previewing = False
                self._start_preview(auto=True)
                return
        self.hub.close(wait=False)        # parado del todo: las cámaras, libres
        self._set_idle("ffmpeg se detuvo.")
        msg = "ffmpeg se detuvo de forma inesperada (¿cámara desconectada?).\n\n" + err
        if was_rec:
            ok, shown, _m = self._finalize(path, final)
            msg += "\n\nEl vídeo parcial está en:\n{0}".format(shown)
        messagebox.showerror("Error", msg)

    def _on_stuck(self):
        """ffmpeg sigue vivo (is_running() == True, así que _on_died no detecta nada) pero no ha
        entregado ni un solo fotograma en STUCK_PREVIEW_SECONDS -- _engine_start solo comprueba
        que no se cayera en 1.6s para darlo por arrancado («Vista previa en marcha»), no que de
        verdad llegara a producir algo. Suele ser una cámara lenta en iniciar (p.ej. el software
        de una réflex/EOS) o un atasco negociando con otra del mosaico: ffmpeg se queda colgado
        sin más, sin avisar de nada. Sin esto, quien lo sufre se queda con la vista previa en
        negro para siempre, sin ningún error ni forma de saber qué ha pasado (caso real: ver el
        aviso del usuario, pack 22, "no se ve la vista previa")."""
        self._stuck_warned = True
        err = self.eng.last_errors()
        log.error("vista previa: ffmpeg sigue vivo pero no entregó ningún fotograma en %gs. "
                 "Últimas líneas:\n%s", STUCK_PREVIEW_SECONDS, err)
        self.eng.stop()
        self.hub.close(wait=False)
        self.previewing = False
        self.paused = True          # evita reintentar en bucle; F5 para reanudar, igual que _start_preview
        self._set_idle("No se pudo iniciar: ffmpeg se quedó colgado. Pulsa F5 para reintentar.")
        msg = ("ffmpeg se quedó colgado al iniciar: llevaba más de {0:g} segundos abierto sin "
              "llegar a entregar ni un fotograma.\n\nSuele ser una cámara lenta en arrancar "
              "(por ejemplo, el software de una réflex/EOS) o un atasco con otra cámara del "
              "mosaico. Prueba a desmarcar cámaras una a una (pestaña Cámaras) hasta encontrar "
              "cuál lo cuelga, o pulsa F5 para reintentar.").format(STUCK_PREVIEW_SECONDS)
        if err:
            msg += ("\n\nÚltimas líneas de ffmpeg (puede no haber ninguna pista útil, si de "
                   "verdad se quedó colgado sin más):\n" + err)
        messagebox.showerror("Vista previa colgada", msg)

    def on_close(self):
        if getattr(self, "_sync", None) is not None:   # la prueba de «Sincronizar» no se guarda
            if self._sync.get("recording"):
                self.recording = self.previewing = False
                try:
                    self.eng.release_devices()
                except Exception:
                    pass
            shutil.rmtree(self._sync.get("dir") or "", ignore_errors=True)
            self._sync = None
        if self.recording and not messagebox.askyesno(
                "Grabando", "Se está grabando.\n\n¿Parar la grabación, guardar el vídeo y salir?"):
            return
        log.info("cerrando")
        try:
            faulthandler.cancel_dump_traceback_later()
        except Exception:
            pass
        try:
            self.save_config()
            if self.recording or self.previewing:
                self.status.config(text="  Cerrando…")
                self.root.update_idletasks()
            rec_path, rec_final = (self.rec_path, self.rec_final) if self.recording else (None, None)
            self.recording = self.previewing = False
            self.eng.release_devices()
            if rec_path:                          # que el vídeo quede cerrado y en el contenedor elegido
                ok, shown, msg = self._finalize(rec_path, rec_final)
                log.info("grabación cerrada al salir: %s %s", shown, msg)
        finally:
            try:
                self.vcam.close()
            except Exception:
                pass
            try:
                self.ipsrv.close()
            except Exception:
                pass
            try:
                self.lan.stop()
            except Exception:
                pass
            try:
                with self._chain_lk:
                    for ch in self._chains.values():
                        ch.close()
                    self._chains.clear()
            except Exception:
                pass
            try:
                self.phonecam.stop()
            except Exception:
                pass
            try:
                FRONT.stop()
            except Exception:
                pass
            try:
                self.awake.close()
            except Exception:
                pass
            try:
                if self._tray is not None:
                    self._tray.stop()
            except Exception:
                pass
            self.root.destroy()


# =====================================================================
#  Consola (CLI)
# =====================================================================
def _stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def _safe(s):
    return re.sub(r'[\\/:*?"<>|]', "_", s or "").strip()


def _dshow_in(device, size=None, fps=None):
    a = ["-f", "dshow", "-rtbufsize", "256M"]
    if fps:
        a += ["-framerate", str(fps)]
    if size:
        a += ["-video_size", size]
    a += ["-i", "video=" + device]
    return a


def cli_list(_args):
    v, a = list_devices()
    print("Cámaras de vídeo:")
    for i, d in enumerate(v, 1):
        print("  {0}) {1}".format(i, d["label"]))
    print("Dispositivos de audio:")
    for i, d in enumerate(a, 1):
        print("  {0}) {1}".format(i, d["label"]))
    return 0


def cli_modes(args):
    v, _a = list_devices()
    d = next((x for x in v if x["label"] == args.device or x["name"] == args.device), None)
    if not d:
        print("Cámara no encontrada: {0}".format(args.device))
        return 1
    for m in list_camera_modes(d["spec"]):
        print("  " + m)
    return 0


def cli_preview(args):
    cmd = [FFPLAY, "-hide_banner", "-window_title", "CamWin32 - " + args.device]
    cmd += _dshow_in(args.device, args.size, args.fps)
    print("[Vista] {0}  (cierra la ventana para salir)".format(args.device))
    return subprocess.call(cmd)


def cli_record(args):
    out = args.out or os.path.join(DEF_DIR, "{0}_{1}.mp4".format(_safe(args.device), _stamp()))
    cmd = [FFMPEG, "-hide_banner", "-y"] + _dshow_in(args.device, args.size, args.fps)
    if args.audio:
        cmd += ["-f", "dshow", "-audio_buffer_size", "50", "-i", "audio=" + args.audio]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]
    if args.audio:
        cmd += ["-af", "aresample=async=100:min_comp=0.02:min_hard_comp=0.2:first_pts=0", "-c:a", "aac", "-b:a", "192k"]
    if args.duration and args.duration > 0:
        cmd += ["-t", str(args.duration)]
    cmd += ["-movflags", "+faststart", out]
    print("[Grabar] {0} -> {1}".format(args.device, out))
    if not args.duration:
        print("         (pulsa 'q' en esta ventana para detener)")
    rc = subprocess.call(cmd, creationflags=CREATE_NO_WINDOW)
    print("[OK] guardado: " + out)
    return rc


def cli_photo(args):
    out = args.out or os.path.join(DEF_DIR, "{0}_{1}.jpg".format(_safe(args.device), _stamp()))
    cmd = [FFMPEG, "-hide_banner", "-y"] + _dshow_in(args.device, args.size, args.fps) + \
        ["-frames:v", "1", "-q:v", "2", out]
    subprocess.call(cmd, creationflags=CREATE_NO_WINDOW)
    print("[OK] foto: " + out)
    return 0


def cli_multi(args):
    v, a = list_devices()
    amap = dict((d["label"], d) for d in a)
    chosen = args.devices or [d["label"] for d in v]
    vmap = dict((d["label"], d) for d in v)
    cams = []
    for name in chosen:
        d = vmap.get(name) or next((x for x in v if x["name"] == name), None)
        spec = d["spec"] if d else name
        cams.append({"spec": spec, "h": False, "v": False, "rot": 0, "tile": "auto", "zoom": 100,
                     "cx": 50, "cy": 50, "delay": 0, "mode": None})
    if not cams:
        print("No hay cámaras para el multivista.")
        return 1
    n = len(cams)
    plan = {"cams": cams, "fps": args.fps or 30, "sync": args.sync, "crf": args.crf,
            "preset": "veryfast", "duration": args.duration or None}
    if args.cols or args.rows or args.cellh:                 # cuadrícula uniforme (modo clásico)
        cols, rows = grid_for(n, args.cols or 0, args.rows or 0)
        if args.cellh:
            cw, ch = _even(args.cellw), _even(args.cellh)
        else:
            aw, ah = (int(x) for x in args.aspect.split(":"))
            cw, ch = cell_size(aw, ah, args.cellw)
        plan.update(cols=cols, rows=rows, cw=cw, ch=ch)
    else:                                                    # reparto adaptado a cada cámara
        given = [parse_ratio(x) for x in (args.cam_aspects or "").split(",") if x.strip()]
        aspects = []
        for i, c in enumerate(cams):
            asp = given[i] if i < len(given) and given[i] else None
            if asp:
                c["src"] = (int(round(asp * 1000)), 1000)    # forma conocida: celda sin barras
            aspects.append(asp or 16 / 9.0)
        canvas = None
        if args.canvas.lower() not in ("adapt", "auto", "adaptado"):
            aw, ah = (int(x) for x in args.canvas.split(":"))
            canvas = (aw, ah)
        rows_s = parse_structure(args.structure, n) if args.structure else None
        rows_s = rows_s or best_structure(aspects, args.width, args.transpose, canvas)
        plan["geom"] = layout_tiles(aspects, rows_s, args.width, args.transpose, canvas)
        print("[Multivista] reparto {0} -> {1}x{2}".format(structure_label(rows_s),
                                                           plan["geom"]["W"], plan["geom"]["H"]))

    def row(label, chan):
        if not label:
            return None
        d = amap.get(label) or next((x for x in a if x["name"] == label), None)
        return {"spec": d["spec"] if d else label, "chan": chan, "gain": 0, "delay": 0}
    if args.audio:
        arow = {"L": row(args.audio, "left"), "R": row(args.audio, "right")}
    else:
        arow = {"L": row(args.audio_l, args.chan_l), "R": row(args.audio_r, args.chan_r)}
    arow["offset"] = args.av_offset
    plan["audio"] = arow
    out = args.out or os.path.join(DEF_DIR, "Multivista_{0}.mp4".format(_stamp()))
    cmd, _meta = build_command(plan, out, warmup=args.warmup, preview=False)
    print("[Multivista] {0} cámaras -> {1}".format(len(cams), out))
    if not args.duration:
        print("         (pulsa 'q' en esta ventana para detener)")
    rc = subprocess.call(cmd, creationflags=CREATE_NO_WINDOW)
    print("[OK] guardado: " + out)
    return rc


def cli_menu(args):
    while True:
        devs, _a = list_devices()
        if not devs:
            print("No se detectaron cámaras de vídeo.")
            return 1
        print("\n===== CamWin32 =====")
        for i, d in enumerate(devs, 1):
            print("  {0}) {1}".format(i, d["label"]))
        print("  M) GRABAR MULTIVISTA (las {0} cámaras en un vídeo)".format(len(devs)))
        print("  0) salir")
        sel = input("Elige: ").strip()
        if sel in ("0", ""):
            return 0
        if sel.lower() == "m":
            args.devices = None
            cli_multi(args)
            continue
        try:
            i = int(sel) - 1
            args.device = devs[i]["spec"]
        except (ValueError, IndexError):
            print("Opción no válida.")
            continue
        mode = input("  1) Vista previa   2) Grabar   3) Foto   Modo: ").strip()
        {"1": cli_preview, "2": cli_record, "3": cli_photo}.get(
            mode, lambda _a: print("Modo no válido."))(args)


def _add_common(sp):
    sp.add_argument("--size", default=None, help="tamaño de vídeo, ej 1280x720")
    sp.add_argument("--fps", type=int, default=0, help="fps (0 = auto)")
    sp.add_argument("--audio", default=None, help="dispositivo de audio")
    sp.add_argument("--duration", type=int, default=0, help="segundos (0 = hasta 'q')")
    sp.add_argument("--out", default=None, help="archivo de salida")
    sp.add_argument("--device", default=None, help="nombre de la cámara")
    return sp


def _build_parser():
    p = argparse.ArgumentParser(prog="camui.py",
                                description="CamWin32 - cámaras / multivista (GUI + consola)")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="Abrir la interfaz gráfica (por defecto)").set_defaults(func=None)
    sub.add_parser("list", help="Listar cámaras y audios").set_defaults(func=cli_list)
    _add_common(sub.add_parser("modes", help="Modos de captura de una cámara")
                ).set_defaults(func=cli_modes)
    _add_common(sub.add_parser("menu", help="Menú interactivo")).set_defaults(func=cli_menu)
    _add_common(sub.add_parser("preview", help="Vista previa (1 cámara)")).set_defaults(func=cli_preview)
    _add_common(sub.add_parser("record", help="Grabar vídeo (1 cámara)")).set_defaults(func=cli_record)
    _add_common(sub.add_parser("photo", help="Foto (1 cámara)")).set_defaults(func=cli_photo)
    mp = _add_common(sub.add_parser("multi", help="Grabar varias cámaras en un vídeo"))
    mp.add_argument("--devices", nargs="*", default=None, help="subconjunto de cámaras (en orden)")
    mp.add_argument("--structure", default=None,
                    help="cámaras por fila, ej '2+1' = dos arriba y una abajo (por defecto: automático)")
    mp.add_argument("--canvas", default="adapt",
                    help="'adapt' = el lienzo se adapta al contenido; o un formato fijo: 16:9, 9:16, 1:1…")
    mp.add_argument("--width", type=int, default=1280, help="ancho del vídeo en px")
    mp.add_argument("--transpose", action="store_true", help="repartir por columnas en vez de filas")
    mp.add_argument("--cam-aspects", dest="cam_aspects", default=None,
                    help="formato de cada cámara en orden, ej '4:3,4:3,16:9' (así no hay barras)")
    mp.add_argument("--cols", type=int, default=0, help="(clásico) columnas de la cuadrícula")
    mp.add_argument("--rows", type=int, default=0, help="(clásico) filas de la cuadrícula")
    mp.add_argument("--aspect", default="16:9", help="(clásico) formato de celda, ej 16:9, 4:3, 9:16")
    mp.add_argument("--cellw", type=int, default=640, help="(clásico) ancho de celda")
    mp.add_argument("--cellh", type=int, default=0, help="(clásico) alto de celda (anula --aspect)")
    mp.add_argument("--audio-l", dest="audio_l", default=None, help="audio del canal izquierdo")
    mp.add_argument("--audio-r", dest="audio_r", default=None, help="audio del canal derecho")
    mp.add_argument("--chan-l", dest="chan_l", default="mix", choices=["left", "right", "mix"])
    mp.add_argument("--chan-r", dest="chan_r", default="mix", choices=["left", "right", "mix"])
    mp.add_argument("--av-offset", dest="av_offset", type=int, default=0, help="ms (+ = audio más tarde)")
    mp.add_argument("--sync", default="clock", choices=["clock", "device"])
    mp.add_argument("--crf", type=int, default=23)
    mp.add_argument("--warmup", type=float, default=1.5, help="s de arranque a recortar")
    mp.set_defaults(func=cli_multi)
    return p


def launch_gui():
    setup_logging()
    sys.setswitchinterval(0.001)           # los hilos lectores no esperan 5 ms por el GIL
    if tk is None:
        print("Tkinter no está disponible en este Python; usa los comandos de consola "
              "(python camui.py -h).")
        sys.exit(1)
    os.makedirs(DEF_DIR, exist_ok=True)
    try:                                   # pantallas de alta densidad: texto nítido
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    root.geometry("1280x790")
    CamApp(root)
    root.mainloop()


def main():
    argv = sys.argv[1:]
    if argv and argv[0] == "--list":
        argv = ["list"]
    if not argv or argv[0] in ("gui", "--gui"):
        launch_gui()
        return
    setup_logging()
    parser = _build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return
    os.makedirs(DEF_DIR, exist_ok=True)
    sys.exit(func(args) or 0)


if __name__ == "__main__":
    main()
