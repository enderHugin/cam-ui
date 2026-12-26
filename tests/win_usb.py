# win_usb.py
"""Lo de enchufar una cámara (pack 84), en un Windows de verdad (el de GitHub, que no tiene cámaras USB):

1) la lista de conexiones de Windows (win_interfaces): se lee, y en menos de unos milisegundos;
2) algo que se enchufa de verdad: un disco virtual que se conecta y se desconecta. UsbWatch lo ve, y cuándo;
3) si está puesta la cámara virtual de OBS (tests/win_obs.py), ffmpeg la encuentra por su nombre alternativo, que
   es como abre cam-ui ahora todas (antes, solo las repetidas)."""
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

if sys.platform != "win32":
    print("solo en Windows (.github/workflows/instalar-obs.yml): nada que mirar aquí. OK")
    raise SystemExit

DISKS = "53f56307-b6bf-11d0-94f2-00a0c91efb8b"
cap = camui.capture_links()
t0 = time.perf_counter()
for _ in range(200):
    camui.win_interfaces()
ms = (time.perf_counter() - t0) * 5
disks = camui.win_interfaces(DISKS)
print("captura:", cap, "\ndiscos:", disks, flush=True)
assert disks and all(x.startswith("\\\\?\\") and DISKS in x for x in disks) and ms < 20
print("1) conexiones de Windows: {0} de captura y {1} discos; mirarlo cuesta {2:.2f} ms OK".format(
    len(cap), len(disks), ms), flush=True)

vhd = os.path.join(tempfile.mkdtemp(), "prueba.vhd")


def diskpart(*lines):
    f = vhd + ".txt"
    with open(f, "w") as h:
        h.write("\n".join(lines) + "\n")
    r = subprocess.run(["diskpart", "/s", f], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def mount(on):                                                  # (el «attach» de diskpart se suelta al cerrarse él)
    r = subprocess.run(["powershell", "-NoProfile", "-Command", "{0}-DiskImage -ImagePath '{1}'".format(
        "Mount" if on else "Dismount", vhd)], capture_output=True, text=True, timeout=120,
        env={k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"})
    assert r.returncode == 0, r.stdout + r.stderr


diskpart('create vdisk file="{0}" maximum=20 type=fixed'.format(vhd))
out = deque()
w = camui.UsbWatch(out, links=lambda: dict((x, x) for x in camui.win_interfaces(DISKS)),
                   listing=lambda: ([{"name": "Disco", "alt": "@" + x, "spec": x} for x in
                                     camui.win_interfaces(DISKS)], []), modes=lambda spec: [])
w.start()
time.sleep(1.5)
assert not out
for k in range(2):                                              # se enchufa, se desenchufa y se vuelve a enchufar
    t0 = time.time()
    mount(True)
    t1 = time.time()
    while not out and time.time() - t0 < 30:
        time.sleep(0.02)
    ev = out.popleft()
    new = [d for d in ev["video"] if camui.usb_link_of(d, ev["links"])]
    assert len(ev["links"]) == 1 and len(new) == 1 and not (ev["links"] & disks), ev
    print("2) conectado: visto {0:.1f} s después de acabar de conectarlo (tardó {1:.1f} s) OK".format(
        max(0.0, time.time() - t1), t1 - t0), flush=True)
    time.sleep(1.0)
    mount(False)
    time.sleep(2.0)
    assert not out, "lo desenchufado no se avisa"
w.close()

said = camui._run_ffmpeg(["-list_devices", "true", "-f", "dshow", "-i", "dummy"])
print("ffmpeg:", camui.FFMPEG, "\n" + said, flush=True)
# (la de OBS, sin OBS abierto, puede salir como «none»: no dice qué da hasta que se abre)
video, audio = camui.parse_dshow_devices(re.sub(r"\((none|video)[^)]*\)", "(video)", said))
video = camui.label_devices(video, video=True)
print("cámaras:", video, flush=True)
obs = next((d for d in video if "OBS" in d["name"]), None)
assert obs or camui.obs_install_dir() is None, "OBS está, pero no su cámara"
if obs:
    assert obs["spec"] == obs["alt"] and obs["alt"].startswith("@device"), obs

    def attempt(spec):
        r = subprocess.run([camui.FFMPEG, "-hide_banner", "-y"] + camui._dshow_input("video", spec, None) +
                           ["-frames:v", "10", "-f", "null", "-"], capture_output=True, text=True, timeout=60)
        said = re.sub(r"@ \w+", "", r.stderr).replace(spec, "ELLA")
        print("rc", r.returncode, said[-400:], flush=True)
        return r.returncode, said
    by_alt, by_name, wrong = attempt(obs["alt"]), attempt(obs["name"]), attempt(obs["alt"][:-6] + "00000}")
    # sin OBS abierto, su cámara no da imagen: ffmpeg la encuentra y no puede leerla. Lo que cuenta es que con el
    # nombre alternativo encuentra la misma que con su nombre, y con uno que no existe, no
    assert by_alt == by_name and "Could not find video device" not in by_alt[1], (by_alt, by_name)
    assert "Could not find video device" in wrong[1], wrong
    print("3) la cámara virtual de OBS: por su nombre alternativo, ffmpeg encuentra la misma que por su nombre OK")
print("TODO OK win_usb")
