# ui_sync_screens.py
"""«Sincronizar» con pantallas compartidas en el mosaico (pack 72; hace falta un display). El mismo mundo
de mentira que ui_sync.py, con dos cámaras, la pantalla de un móvil y la de otro ordenador (que nunca ven
la claqueta): termina sola en cuanto están las dos cámaras, sin esperar a las pantallas."""
import os

_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_sync.py"), encoding="utf-8").read()
_head = _src[:_src.index("\ntry:\n    assert pump(lambda: app.phonecam.active")].replace("_ui_sync_home", "_ui_sync_scr_home")
_a, _b = _head.index("CAMS = ["), _head.index("SHOW = [")
exec(compile(_head[:_a] + 'CAMS = [("Cam1", 0.10, 30), ("Cam2", 0.40, 30)]\n' + _head[_b:], __file__, "exec"))


def screen(name, **kw):
    sid, k = app.phonecam.new_session(name), 0
    while not stop.is_set():
        k += 1
        app.phonecam.feed(sid, jpeg(None, k, None), seq=k, **kw)
        time.sleep(0.05)


try:
    assert pump(lambda: app.phonecam.active and not app.busy, 15)
    for i, (name, lat, fps) in enumerate(CAMS):
        threading.Thread(target=camera, args=(app, i, name, lat, fps), daemon=True).start()
    threading.Thread(target=screen, args=("Pantalla de Galaxy",), daemon=True).start()
    threading.Thread(target=screen, args=("PC Windows",), kwargs={"screen": True}, daemon=True).start()
    assert pump(lambda: len(app.order) == 4 and app.previewing and not app.busy and
                app.eng.frame_count > 30, 90), app.order
    cams = [l for l in app.order if "Cam" in l]
    scr = [l for l in app.order if "Cam" not in l]
    app.sync_open()
    assert len(app._sync_devs()["rows"]) == 2, app._sync_devs()
    out = run_sync(app.phonecam.sync.token)
    assert sorted(out["marks"]) == sorted(cams), out["marks"]
    assert out["bits"] * BIT < 16, out["bits"]                       # sola, y pronto (no a los 80 s)
    assert "pantalla: no hace falta" in out["shown"], out["shown"]
    assert any(m.startswith("Listas 1 de 2") for m in out["msgs"]), out["msgs"]
    fin = out["final"]
    assert fin["state"] == "hecho" and fin["msg"].count("es una pantalla") == 2, fin
    assert app._sync_dlg.devs_head == "Medidas 2 de 2", app._sync_dlg.devs_head
    d = dict((l, int(app.cams[l].delay.get())) for l in app.order)
    assert abs((d[cams[0]] - d[cams[1]]) - 300) <= 60, d
    print("termina sola a los {0:.0f} s con las dos cámaras; las pantallas no cuentan ({1}) OK".format(
        out["bits"] * BIT, ", ".join(scr)))
finally:
    stop.set()
    try:
        app.eng.release_devices()
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_sync_screens")
