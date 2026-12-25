# ui_sync_screens.py
"""«Sincronizar» con pantallas compartidas en el mosaico (packs 72 y 74; hace falta un display). El mismo
mundo de mentira que ui_sync.py, con dos cámaras y cuatro pantallas:
- la de un Galaxy, quieta (manda una imagen por segundo) y que tarda 350 ms en llegar: no ve la claqueta,
  pero se mide sola con los relojes y queda a la vez que las cámaras;
- la del mismo móvil que enseña la claqueta: sale en ella de verdad, y vale lo que se ve (no lo que diga);
- otra del mismo móvil pero a 3 imágenes por segundo: saldría 100-200 ms de más; pasa a los relojes;
- la de un aparato que no dice lo que tarda: no se la espera, y se avisa.
Termina sola, y al acabar no queda nada pintado."""
import os

_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_sync.py"), encoding="utf-8").read()
_head = _src[:_src.index("\ntry:\n    assert pump(lambda: app.phonecam.active")].replace("_ui_sync_home", "_ui_sync_scr_home")
_a, _b = _head.index("CAMS = ["), _head.index("SHOW = [")
exec(compile(_head[:_a] + 'CAMS = [("Cam1", 0.10, 30), ("Cam2", 0.40, 30)]\n' + _head[_b:], __file__, "exec"))


LAT_G, LAT_S = 0.35, 0.22
ALIGN = globals().get("ALIGN", False)            # (ver ui_sync_alineado.py)
app.v_align.set(ALIGN)
app._align_changed()


def screen_quiet():
    sid, k = app.phonecam.new_session("Pantalla de Galaxy"), 0
    while not stop.is_set():
        k += 1
        app.phonecam.feed(sid, jpeg(None, 3, None), "enc={0};post=250;w=320;h=180".format(100 if k < 9 else 0),
                          seq=k, ip="10.0.0.5")
        time.sleep(0.1 if k < 9 else 1.0)


def screen_self():
    """La claqueta sale en su propia pantalla, entera, y llega LAT_S después."""
    sid, k = app.phonecam.new_session("Pantalla de Pixel"), 0
    while not stop.is_set():
        k += 1
        x, on = World.at(time.time() - LAT_S)
        b = io.BytesIO()
        Image.new("RGB", (180, 320), (250,) * 3 if on else (12,) * 3).save(b, format="JPEG")
        app.phonecam.feed(sid, b.getvalue(), "enc=10;post={0};w=180;h=320".format(210 if ALIGN else 999), seq=k, ip="127.0.0.1")
        time.sleep(0.04)


def screen_self_slow():
    """Otra del mismo móvil, pero a 3 imágenes por segundo: cada una se queda puesta de más."""
    sid, k = app.phonecam.new_session("Pantalla de Lento"), 0
    while not stop.is_set():
        k += 1
        x, on = World.at(time.time() - 0.3)
        b = io.BytesIO()
        Image.new("RGB", (180, 320), (250,) * 3 if on else (12,) * 3).save(b, format="JPEG")
        app.phonecam.feed(sid, b.getvalue(), "enc=50;post=220;w=180;h=320", seq=k, ip="127.0.0.1")
        time.sleep(0.33)


def screen_mute():
    sid, k = app.phonecam.new_session("PC Windows"), 0
    while not stop.is_set():
        k += 1
        app.phonecam.feed(sid, jpeg(None, k, None), seq=k, screen=True, ip="10.0.0.6")
        time.sleep(0.05)


try:
    assert pump(lambda: app.phonecam.active and not app.busy, 15)
    for i, (name, lat, fps) in enumerate(CAMS):
        threading.Thread(target=camera, args=(app, i, name, lat, fps), daemon=True).start()
    for f_ in (screen_quiet, screen_self, screen_self_slow, screen_mute):
        threading.Thread(target=f_, daemon=True).start()
    assert pump(lambda: len(app.order) == 6 and app.previewing and not app.busy and
                app.eng.frame_count > 30, 90), app.order
    L = dict((k, next(l for l in app.order if k in l)) for k in ("Cam1", "Cam2", "Galaxy", "Pixel", "Lento", "Windows"))
    app.sync_open()
    pump(lambda: False, 1.5)
    assert sorted(r_["n"] for r_ in app._sync_devs()["rows"]) == sorted(v for k, v in L.items() if k != "Windows")
    lates = {}
    real_corr = camui.sync_corrections

    def spy(res, *a):
        lates.update((l, r_[0]) for l, r_ in res["cams"].items() if r_)
        for l, r_ in res["cams"].items():        # (si alguna no sale, por qué: para el registro)
            if not r_:
                print("   («{0}» no salió: {1})".format(l, res["info"].get(l)))
        return real_corr(res, *a)
    camui.sync_corrections = spy
    out = run_sync(app.phonecam.sync.token)
    fin = out["final"]
    assert fin["state"] == "hecho", fin
    assert sorted(out["marks"]) == sorted(v for k, v in L.items() if k != "Windows"), out["marks"]
    assert out["bits"] * BIT < 22, out["bits"]                       # sola, y pronto (no a los 80 s)
    assert {"pantalla: no hace falta", "se mide sola"} <= out["shown"], out["shown"]
    assert not any("Galaxy" in m for m in out["msgs"][:-1]), out["msgs"]      # no se pide enseñarle nada
    assert all(L[k] in lates for k in ("Cam2", "Galaxy", "Pixel", "Lento")), (sorted(lates), fin["msg"], out["msgs"])
    # (las cámaras de mentira recogen la luz de todo su intervalo, 1/30 s: de media, medio más)
    base = lates[L["Cam1"]] - 0.10 - 1 / 60.0
    got = dict((k, (lates[L[k]] - base) * 1000) for k in ("Cam2", "Galaxy", "Pixel", "Lento"))
    want = {"Cam2": 400, "Galaxy": (LAT_G + camui.SYNC_SCREEN_GRAB_S) * 1000, "Pixel": LAT_S * 1000, "Lento": 300}
    if ALIGN:                                    # ya va descontado lo que dice cada uno que tarda
        want = {"Cam2": 400, "Galaxy": camui.SYNC_SCREEN_GRAB_S * 1000, "Pixel": 0, "Lento": 300 - 270}
    assert all(abs(got[k] - want[k]) < 75 for k in want), (got, want)
    d = dict((k, int(app.cams[l].delay.get())) for k, l in L.items())
    assert abs((d["Cam1"] - d["Galaxy"]) - (want["Galaxy"] - 117)) < 80, d
    assert fin["msg"].count("calculado con los relojes") == 2 and "no se sabe cuánto tarda" in fin["msg"], fin
    assert app._sync_dlg.devs_head == "Medidas 5 de 5", app._sync_dlg.devs_head
    assert all(x.painter is None for x in app.hub.sources.values())
    pump(lambda: False, 1.5)
    src = next(x for x in app.hub.sources.values() if x.label == L["Galaxy"])
    y = np.frombuffer(src._q[-1][3], np.uint8, 320 * 180).reshape(180, 320)[80:100, 130:190]
    assert y.std() < 3 and 60 < y.mean() < 90, (y.mean(), y.std())   # la imagen de verdad otra vez
    print("retardos medidos (ms) {0}, los de verdad {1}: termina sola a los {2:.0f} s OK".format(
        dict((k, int(v)) for k, v in got.items()), dict((k, int(v)) for k, v in want.items()), out["bits"] * BIT))
finally:
    stop.set()
    try:
        app.eng.release_devices()
        app._phonecam_disable()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_sync_screens" + (" (alineado)" if ALIGN else ""))
