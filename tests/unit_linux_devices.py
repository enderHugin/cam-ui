# unit_linux_devices.py
"""Versión para Linux (pack 67): cámaras V4L2, micros de PulseAudio y lo que en Windows era del registro.
python3 tests/unit_linux_devices.py

1) las estructuras y los números de ioctl de V4L2 de camui son los del kernel (se compila un
   programa con <linux/videodev2.h> y se comparan tamaños, posiciones y números);
2) cámaras: de los /dev/videoN, solo los que dan imagen (no el de «metadatos» de cada webcam), con
   su nombre limpio («HP Truevision HD», no «HP Truevision HD: HP Truevision»); dos iguales, «#1» y
   «#2» por su puerto USB; lo que se pasa a ffmpeg, la ruta /dev/videoN;
3) modos con sus fps de verdad («640x480 @ 15 fps [mjpeg]»), también los de una cámara «por pasos»;
4) micros: «ffmpeg -sources pulse» (el mismo texto en ffmpeg 5.1, el de Debian 12, y en 6), sin los
   «Monitor of…», el predeterminado primero; y con un PulseAudio de verdad (si lo hay aquí);
5) las órdenes de ffmpeg: -f v4l2 con -input_format/-video_size/-framerate; -f pulse;
6) los errores de ffmpeg en Linux dicen qué dispositivo falló (ffmpeg 5 y 6 lo escriben distinto);
7) «Arrancar con Linux»: ~/.config/autostart/cam-ui.desktop;
8) no suspender: systemd-inhibit mientras hay algo en marcha;
9) instalar un paquete de Debian: pkexec si lo hay, si no una terminal con sudo / su."""
import os
import sys
import time
import shutil
import tempfile
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import camui  # noqa: E402
from _fake_v4l2 import FakeV4L2, HP, HP_META, USB  # noqa: E402

assert camui.DEV_OS == "linux", camui.DEV_OS
TMP = tempfile.mkdtemp(prefix="camui_linux_")
real_ioctl = camui._v4l2_ioctl

# 1) estructuras = kernel
if shutil.which("gcc") and os.path.isfile("/usr/include/linux/videodev2.h"):
    c = os.path.join(TMP, "chk.c")
    with open(c, "w") as f:
        f.write('#include <stdio.h>\n#include <stddef.h>\n#include <linux/videodev2.h>\n'
                'int main(void){printf("%zu %zu %zu %zu %lu %lu %lu %lu %zu %zu %zu %zu %zu %zu %zu",'
                'sizeof(struct v4l2_capability),sizeof(struct v4l2_fmtdesc),'
                'sizeof(struct v4l2_frmsizeenum),sizeof(struct v4l2_frmivalenum),'
                '(unsigned long)VIDIOC_QUERYCAP,(unsigned long)VIDIOC_ENUM_FMT,'
                '(unsigned long)VIDIOC_ENUM_FRAMESIZES,(unsigned long)VIDIOC_ENUM_FRAMEINTERVALS,'
                'offsetof(struct v4l2_capability,card),offsetof(struct v4l2_capability,bus_info),'
                'offsetof(struct v4l2_capability,device_caps),offsetof(struct v4l2_fmtdesc,pixelformat),'
                'offsetof(struct v4l2_frmsizeenum,discrete),offsetof(struct v4l2_frmivalenum,width),'
                'offsetof(struct v4l2_frmivalenum,discrete));return 0;}')
    subprocess.run(["gcc", "-o", c[:-2], c], check=True)
    kern = subprocess.run([c[:-2]], capture_output=True, text=True).stdout.split()
    import ctypes
    V = camui._v4l2()
    mine = [ctypes.sizeof(V[k]) for k in ("Cap", "FmtDesc", "FrmSize", "FrmIval")] + \
        [V[k] for k in ("QUERYCAP", "ENUM_FMT", "ENUM_FRAMESIZES", "ENUM_FRAMEINTERVALS")] + \
        [V["Cap"].card.offset, V["Cap"].bus_info.offset, V["Cap"].device_caps.offset,
         V["FmtDesc"].pixelformat.offset, V["FrmSize"].u.offset, V["FrmIval"].width.offset,
         V["FrmIval"].u.offset]
    assert [int(x) for x in kern] == mine, (kern, mine)
    print("1) estructuras y números de ioctl de V4L2 iguales que los del kernel ({0} valores) OK".format(
        len(mine)))
else:
    print("1) (sin gcc o sin cabeceras del kernel: no se comparan las estructuras)")

# 2) cámaras
fake = FakeV4L2(os.path.join(TMP, "dev"), {"video0": HP, "video1": HP_META, "video2": dict(USB, bus="usb-0000:00:14.0-1"),
                                           "video3": dict(USB, bus="usb-0000:00:14.0-2"), "video10": dict(HP_META)})
fake.install(camui)
cams = camui.v4l2_list_cameras()
assert [(c["name"], c["dev"]) for c in cams] == [
    ("HP Truevision HD", fake.folder + "/video0"), ("USB 2.0 Camera", fake.folder + "/video2"),
    ("USB 2.0 Camera", fake.folder + "/video3")], cams
lab = camui.label_devices(cams)
assert [(d["label"], d["spec"]) for d in lab] == [
    ("HP Truevision HD", fake.folder + "/video0"), ("USB 2.0 Camera #1", fake.folder + "/video2"),
    ("USB 2.0 Camera #2", fake.folder + "/video3")], lab
# en otro orden (enchufadas al revés), cada una conserva su número por el puerto
known = {d["alt"]: d["label"] for d in lab}
rev = [dict(c) for c in reversed(cams[1:])] + [dict(cams[0])]
lab2 = camui.label_devices(rev, known)
assert sorted((d["label"], d["alt"]) for d in lab2) == sorted((d["label"], d["alt"]) for d in lab), lab2
print("2) cámaras: solo las que dan imagen (no los nodos de metadatos), con su nombre limpio, dos "
      "iguales como «#1»/«#2» por su puerto USB (también enchufadas en otro orden), ffmpeg recibe "
      "/dev/videoN OK")

# 3) modos
m = camui.list_camera_modes(fake.folder + "/video0")
assert m == ["1280x720 @ 30 fps [mjpeg]", "1280x720 @ 10 fps [yuyv422]", "640x480 @ 30 fps [mjpeg]",
             "640x480 @ 30 fps [yuyv422]", "640x480 @ 15 fps [mjpeg]", "640x480 @ 15 fps [yuyv422]",
             "320x240 @ 30 fps [mjpeg]"], m
assert camui.pick_auto_mode(m, 30) == "1280x720 @ 30 fps [mjpeg]"
ms = camui.list_camera_modes(fake.folder + "/video2")
assert "1920x1080 @ 30 fps [mjpeg]" in ms and "1280x720 @ 20 fps [mjpeg]" in ms and \
    "640x480 @ 20 fps [mjpeg]" in ms and not [x for x in ms if x.startswith("3840")] and \
    len(ms) == 13 * 3, ms
print("3) modos con sus fps de verdad ({0} en la HP; {1} en la de «por pasos», hasta 1920x1080, 3 fps por tamaño como en Windows) OK".format(
    len(m), len(ms)))
camui._v4l2_ioctl = real_ioctl

# 4) micros
TXT = """Auto-detected sources for pulse:
  alsa_output.pci-0000_00_1b.0.analog-stereo.monitor [Monitor of Audio interno Estéreo analógico] (none)
* alsa_input.usb-046d_HD_Webcam-02.mono-fallback [HD Webcam Mono] (none)
  alsa_input.pci-0000_00_1b.0.analog-stereo [Audio interno Estéreo analógico] (none)
"""
src = camui.parse_pulse_sources(TXT)
assert [(d["name"], d["dev"]) for d in src] == [
    ("HD Webcam Mono", "alsa_input.usb-046d_HD_Webcam-02.mono-fallback"),
    ("Audio interno Estéreo analógico", "alsa_input.pci-0000_00_1b.0.analog-stereo")], src
assert camui.parse_pulse_sources(TXT.replace(" (none)", "")) == src     # sin «(none)», como antes
assert camui.parse_pulse_sources("Cannot list sources: Input/output error") == []
live = ""
for ff in ("/opt/ffmpeg51/bin/ffmpeg", shutil.which("ffmpeg")):
    if ff and os.path.isfile(ff) and shutil.which("pactl") and \
            subprocess.run(["pactl", "info"], capture_output=True).returncode == 0:
        out = subprocess.run([ff, "-hide_banner", "-sources", "pulse"], capture_output=True, text=True)
        got = camui.parse_pulse_sources(out.stdout + out.stderr)
        assert got and all(not d["dev"].endswith(".monitor") for d in got), out.stdout
        live += " | {0}: {1}".format(subprocess.run([ff, "-version"], capture_output=True, text=True)
                                      .stdout.split()[2], [d["name"] for d in got])
print("4) micros de PulseAudio: sin los «Monitor of…», el predeterminado primero, igual con y sin "
      "«(none)»{0} OK".format(live or " (sin PulseAudio aquí: solo el texto)"))

# 5) órdenes
v = camui._dshow_input("video", "/dev/video0", "640x480 @ 15 fps [mjpeg]")
assert v == ["-f", "v4l2", "-input_format", "mjpeg", "-video_size", "640x480", "-framerate", "15",
             "-i", "/dev/video0"], v
assert camui._dshow_input("video", "/dev/video0") == ["-f", "v4l2", "-i", "/dev/video0"]
a = camui._dshow_input("audio", "alsa_input.pci-0000_00_1b.0.analog-stereo")
assert a == ["-f", "pulse", "-fragment_size", "9600", "-i", "alsa_input.pci-0000_00_1b.0.analog-stereo"], a
assert camui._dshow_input("audio", "alsa:default") == ["-f", "alsa", "-i", "default"]
assert camui._dshow_input("video", "http://192.168.1.5:8080/video")[0] != "-f" or \
    "v4l2" not in camui._dshow_input("video", "http://192.168.1.5:8080/video")
print("5) órdenes de ffmpeg: -f v4l2 (formato, tamaño, fps), -f pulse (búfer de 50 ms), ALSA; las "
      "cámaras de red, como siempre OK")

# 6) errores
e6 = ("[in#0 @ 0x55] Error opening input: Device or resource busy\nError opening input file /dev/video2.\n"
      "Error opening input files: Device or resource busy")
e5 = ("[video4linux2,v4l2 @ 0x55] ioctl(VIDIOC_STREAMON): Device or resource busy\n"
      "/dev/video2: Device or resource busy")
assert camui.failing_spec(e6) == ("video", "/dev/video2") == camui.failing_spec(e5)
assert camui.is_busy_error(e6) and camui.is_busy_error(e5)
em = ("[video4linux2,v4l2 @ 0x55] Cannot find a proper format for codec 'h264' (id 27), pixel format "
      "'none' (id -1)\n/dev/video0: Invalid argument")
assert camui.is_mode_error(em) and camui.failing_spec(em) == ("video", "/dev/video0")
ea = "Error opening input file alsa_input.usb-046d_HD_Webcam-02.mono-fallback.\n"
assert camui.failing_spec(ea) == ("audio", "alsa_input.usb-046d_HD_Webcam-02.mono-fallback")
assert camui.failing_spec("Error opening input file video=HP Truevision HD.") == ("video", "HP Truevision HD")
print("6) los errores de ffmpeg 5 y 6 en Linux dicen qué cámara o micro falló, y si es «ocupada» o "
      "«modo no admitido» OK")

# 7) arrancar con Linux
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")
assert not camui.startup_get()
ok, err = camui.startup_set(True)
f7 = os.path.join(TMP, "config", "autostart", "cam-ui.desktop")
txt = open(f7, encoding="utf-8").read()
assert ok and camui.startup_get() and 'Exec="{0}" "{1}"'.format(sys.executable, camui.APP_FILE) in txt, txt
assert "[Desktop Entry]" in txt and "Type=Application" in txt
ok, err = camui.startup_set(False)
assert ok and not os.path.exists(f7) and not camui.startup_get()
print("7) «Arrancar con Linux»: ~/.config/autostart/cam-ui.desktop con este Python y este archivo; "
      "se quita al desactivarlo OK")

# 8) no suspender
bind = os.path.join(TMP, "bin")
os.makedirs(bind)
LOG8 = os.path.join(TMP, "inhibit.txt")
with open(os.path.join(bind, "systemd-inhibit"), "w") as f:
    f.write('#!/bin/sh\necho "$@" >> {0}\nexec sleep 60\n'.format(LOG8))
os.chmod(os.path.join(bind, "systemd-inhibit"), 0o755)
old_path = os.environ["PATH"]
os.environ["PATH"] = bind + os.pathsep + old_path
k = camui.KeepAwake()
k.set(True)
time.sleep(0.3)
p = k._inhib
assert p is not None and p.poll() is None and k.how == "systemd-inhibit"
args = open(LOG8).read()
assert "--what=sleep:idle" in args and "--who=cam-ui" in args and "--mode=block" in args and \
    "sleep infinity" in args, args
k.set(False)
assert p.poll() is not None and k._inhib is None
k.close()
# (registro de un usuario, Debian 12) si cam-ui lo para él mismo antes de 1 s (la vista previa se
# reinicia), no es un fallo: antes salía «no se pudo pedir que no se suspenda el equipo:» (vacío)
import logging
avisos = []
h = logging.Handler()
h.emit = lambda r: avisos.append(r.getMessage())
camui.log.addHandler(h)
k = camui.KeepAwake()
k.set(True)
time.sleep(0.2)
k.set(False)
k.set(True)
time.sleep(1.5)
assert not [a for a in avisos if "no se pudo pedir" in a], avisos
assert k._inhib is not None and k._inhib.poll() is None and k.how == "systemd-inhibit"
k.close()
camui.log.removeHandler(h)
# un systemd-inhibit que no puede (sin systemd: «Failed to connect to bus»): se nota y se suelta,
# sin parar la ventana esperándolo
with open(os.path.join(bind, "systemd-inhibit"), "w") as f:
    f.write('#!/bin/sh\necho "Failed to connect to bus: No such file or directory" >&2\nexit 1\n')
k = camui.KeepAwake()
t0 = time.time()
k.set(True)
assert time.time() - t0 < 0.1 and k.on
time.sleep(1.5)
assert k._inhib is None and k.how == "", (k._inhib, k.how)
k.set(False)
print("8) no suspender: systemd-inhibit (sleep e inactividad, «cam-ui») mientras hay algo en marcha; "
      "se suelta al parar OK")

# 9) instalar paquetes
LOG9 = os.path.join(TMP, "apt.txt")
with open(os.path.join(bind, "pkexec"), "w") as f:
    f.write('#!/bin/sh\necho "pkexec $@" >> {0}\n'.format(LOG9))
os.chmod(os.path.join(bind, "pkexec"), 0o755)
saved_path = os.environ["PATH"]
os.environ["PATH"] = bind                   # solo lo de mentira: ni pkexec ni terminal de verdad
ok, how = camui.start_apt_install(["ffmpeg"])
time.sleep(0.5)
assert ok and how == "pkexec" and open(LOG9).read().strip() == "pkexec apt-get install -y ffmpeg"
os.remove(os.path.join(bind, "pkexec"))
with open(os.path.join(bind, "x-terminal-emulator"), "w") as f:
    f.write('#!/bin/sh\necho "term $@" >> {0}\n'.format(LOG9))
os.chmod(os.path.join(bind, "x-terminal-emulator"), 0o755)
ok, how = camui.start_apt_install(["qv4l2"])
time.sleep(0.5)
t = open(LOG9).read().splitlines()[-1]
assert ok and how == "x-terminal-emulator" and t.startswith("term -e sh -c ") and \
    "sudo apt-get install -y qv4l2" in t and 'su -c "apt-get install -y qv4l2"' in t, t
# 9b) (pack 73) hay pkexec pero nadie que abra la ventana (XFCE sin «agente»): a la terminal
with open(os.path.join(bind, "pkexec"), "w") as f:
    f.write('#!/bin/sh\necho "No authentication agent found." >&2\nexit 127\n')
os.chmod(os.path.join(bind, "pkexec"), 0o755)
st9 = os.path.join(TMP, "algo")
ok, how = camui.start_root_script(st9 + ".sh", [st9])
time.sleep(0.5)
t = open(LOG9).read().splitlines()[-1]
assert ok and how == "x-terminal-emulator" and "sudo sh " in t and "terminal" in camui.root_where(how), (how, t)
assert not os.path.exists(st9 + ".rc")
# y si la ventana sale pero se cancela, se sabe (no se espera para siempre)
with open(os.path.join(bind, "pkexec"), "w") as f:
    f.write("#!/bin/sh\nexit 126\n")
ok, how = camui.start_root_script(st9 + ".sh", [st9])
time.sleep(0.7)
assert ok and how == "pkexec" and open(st9 + ".rc").read() == "126" and "contraseña" in open(st9 + ".log").read()
os.remove(os.path.join(bind, "pkexec"))
os.remove(os.path.join(bind, "x-terminal-emulator"))
ok, how = camui.start_apt_install(["qv4l2"])
assert not ok and camui.apt_install_cmd(["qv4l2"]) == "sudo apt install qv4l2"
os.environ["PATH"] = saved_path
print("9) instalar un paquete de Debian: con la ventana de contraseña (pkexec) o en una terminal "
      "(sudo, o su si el usuario no es administrador); sin nada, la orden para copiarla OK")
os.environ["PATH"] = old_path
shutil.rmtree(TMP, ignore_errors=True)
print("TODO OK unit_linux_devices")
