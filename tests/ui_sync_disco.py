# ui_sync_disco.py
"""(pack 78) «Sincronizar» con el disco lleno, de verdad (un disco de memoria de medio MB; hace falta ser root y
Linux; si no, esa parte no se prueba). El mismo mundo de mentira que ui_sync.py, con tres cámaras. Caso real:
«parpadea, todo va bien hasta el último, y entonces se resetea» -- ffmpeg se quedaba sin sitio en la carpeta
temporal y se tiraba todo lo medido, diciendo que se había desconectado una cámara.

1) sin sitio en la carpeta temporal pero sí en otra: usa la otra, y termina bien;
2) sin sitio en ninguna: lo dice antes de empezar, con el disco y lo que queda;
3) el disco se llena a media prueba: se mide con lo que dio tiempo, se dice por qué se cortó, y el móvil para."""
import os
import subprocess

_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_sync.py"), encoding="utf-8").read()
_head = _src[:_src.index("\ntry:\n    assert pump(lambda: app.phonecam.active")].replace("_ui_sync_home", "_ui_sync_disco_home")
_a, _b = _head.index("CAMS = ["), _head.index("SHOW = [")
exec(compile(_head[:_a] + 'CAMS = [("Cam1", 0.10, 30), ("Cam2", 0.40, 30), ("Cam3", 0.20, 30)]\n' +
             _head[_b:].replace("SHOW = [(2.5 * i + 1.0, 2.5 * i + (5.0 if c[2] <= 10 else 4.0)) for i, c in enumerate(CAMS)]",
                                "SHOW = [(0.5, 5.5), (4.0, 9.0), (30.0, 34.0)]"), __file__, "exec"))
import tempfile  # noqa: E402
import collections  # noqa: E402

DISK = os.path.join(HOME, "lleno")
os.makedirs(DISK)
real_usage = shutil.disk_usage
real_tmp = tempfile.gettempdir()
U = collections.namedtuple("U", "total used free")
mounted = False
try:
    assert pump(lambda: app.phonecam.active and not app.busy, 15)
    for i, (name, lat, fps) in enumerate(CAMS):
        threading.Thread(target=camera, args=(app, i, name, lat, fps), daemon=True).start()
    assert pump(lambda: len(app.order) == 3 and app.previewing and not app.busy and app.eng.frame_count > 30, 90)
    L = dict((k, next(l for l in app.order if k in l)) for k in ("Cam1", "Cam2", "Cam3"))

    # 1) y 2) dónde se graba
    few = {real_tmp: 3 << 20}
    shutil.disk_usage = lambda p: U(1 << 40, 0, few.get(os.path.abspath(p), 50 << 30))
    d, why = camui.roomy_tmp("camui_sincronizar_", camui.SYNC_ROOM, HOME, os.path.expanduser("~"))
    assert d and d.startswith(HOME) and not why, (d, why)
    shutil.rmtree(d)
    shutil.disk_usage = lambda p: U(1 << 40, 0, 3 << 20)
    app.sync_open()
    pump(lambda: False, 1)
    tok = app.phonecam.sync.token
    req("GET", "/sync/state?t={0}&ready=1".format(tok))
    req("POST", "/sync/go?t={0}&run=0".format(tok))
    assert pump(lambda: app.phonecam.sync.state == "error", 10), app.phonecam.sync.state
    m = app.phonecam.sync.msg
    assert m.startswith("No queda sitio en el disco ") and "(quedan 3 MB)" in m, m
    assert app._sync is None and app.previewing
    print("1) sin sitio en la carpeta temporal, usa otra; 2) sin sitio en ninguna, lo dice antes de empezar: "
          "«{0}» OK".format(m))
    shutil.disk_usage = real_usage

    # 3)
    if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
        mounted = subprocess.run(["mount", "-t", "tmpfs", "-o", "size=500k", "tmpfs", DISK]).returncode == 0
    if not mounted:
        print("(sin permiso para montar un disco pequeño: 3 no se prueba)")
    else:
        camui.roomy_tmp = lambda prefix, need, *o: (tempfile.mkdtemp(prefix=prefix, dir=DISK), "")
        before = dict((k, int(app.cams[l].delay.get())) for k, l in L.items())
        out = {}
        th = threading.Thread(target=phone_clapper, args=(tok, out), daemon=True)
        th.start()
        assert pump(lambda: app.phonecam.sync.state == "grabando", 40)
        assert pump(lambda: app.phonecam.sync.state not in ("grabando", "preparando"), 60)
        t_cut = time.time() - World.epoch
        World.nbits = int(t_cut / BIT)                      # (la página de verdad para: ver ui_sync_page.py)
        assert pump(lambda: app.phonecam.sync.state in ("hecho", "error") and app._sync is None, 120)
        fin = (app.phonecam.sync.state, app.phonecam.sync.msg)
        assert fin[0] == "hecho", fin
        assert "está lleno" in fin[1] and "se ha medido con lo que dio tiempo" in fin[1].lower(), fin
        assert "desconectó" not in fin[1], fin
        after = dict((k, int(app.cams[l].delay.get())) for k, l in L.items())
        assert abs((after["Cam1"] - after["Cam2"]) - 300) < 60, (before, after)
        assert app._sync_dlg.devs_head.startswith("Medidas 2 de 3"), app._sync_dlg.devs_head
        assert pump(lambda: app.previewing and not app.busy, 40)
        assert os.listdir(DISK) == [], os.listdir(DISK)
        print("3) el disco se llena a los {0:.0f} s: quedan medidas las dos que ya la habían visto ({1}), se dice "
              "por qué, y sigue la vista previa OK".format(t_cut, after))
finally:
    shutil.disk_usage = real_usage
    stop.set()
    try:
        app.eng.release_devices()
        app._phonecam_disable()
    except Exception:
        pass
    if mounted:
        subprocess.run(["umount", "-l", DISK])
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_sync_disco")
