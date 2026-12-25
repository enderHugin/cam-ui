"""El menú clásico de arriba y la pantalla de este PC como cámara (pack 64). En la aplicación de verdad
(CamApp con su ventana Tk; hace falta un display: xvfb-run -a python3 tests/ui_menubar.py).

1) arriba, «Archivo · Ver · Cámaras · Audio · Salida · Herramientas · Ayuda», encima de la barra
   de botones; se ve en los modos normal y compacto, no en mini ni en pantalla completa; Alt + la
   letra subrayada abre cada uno;
2) todo lo que estaba suelto sigue a mano: lo que había a la derecha de la barra (Registro,
   Diagnóstico, Actualizaciones, Acerca de, Abrir carpeta, Salir) está en el menú, y en la barra
   quedan Reiniciar y Sincronizar; cada pestaña, desde «Ver»;
3) «Cámaras → Añadir» lo junta todo: cámara de red, móvil (con su QR), pantalla de este PC, de
   otro ordenador (con las direcciones y, si falta, el aviso de la contraseña), de un Android
   (ScreenStream) y de un iPhone/iPad (recibir una emisión);
4) los menús se ponen al día al abrirse: «Grabar» / «Parar la grabación»;
5) la pantalla de este PC: en la lista (sin marcar, también en el primer arranque); desde el menú
   entra en el mosaico y llega su imagen (al tamaño de la pantalla); sin driver ni modos de
   captura que tocar."""
import os
import sys
import json
import time
import shutil
import socket

import tkinter as tk
from tkinter import ttk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(HERE, "_ui_menubar_home")
shutil.rmtree(HOME, ignore_errors=True)
os.makedirs(HOME)
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
camui.UPDATE_STATE = os.path.join(HOME, "actualizacion.json")
camui._UPDATE_ST = {}
camui.HERE = HOME
camui.CONFIG = os.path.join(HOME, "config.json")
camui.LOGFILE = os.path.join(HOME, "camui.log")
camui.SCREEN_CAPTURE = True                       # (en Linux, x11grab: la pantalla de Xvfb)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


camui.list_devices = lambda: ([], [])
root = tk.Tk()
root.withdraw()
app = camui.CamApp(root)                          # (sin config.json: el primer arranque)
app._tray_asked = True


def pump(cond, secs, step=0.03):
    t_end = time.time() + secs
    while time.time() < t_end:
        root.update()
        if cond():
            return True
        time.sleep(step)
    return False


def labels(m):
    out = []
    for i in range(m.index("end") + 1 if m.index("end") is not None else 0):
        if m.type(i) in ("command", "checkbutton", "radiobutton", "cascade"):
            out.append(m.entrycget(i, "label"))
    return out


def entry(m, startswith):
    for i in range(m.index("end") + 1):
        if m.type(i) != "separator" and str(m.entrycget(i, "label")).startswith(startswith):
            return i
    raise AssertionError("«{0}» no está en {1}".format(startswith, labels(m)))


def submenu(m, startswith):
    return root.nametowidget(m.entrycget(entry(m, startswith), "menu"))


def walk(w):
    yield w
    for c in w.winfo_children():
        for x in walk(c):
            yield x


try:
    assert pump(lambda: not app.busy and app.vdevs is not None, 20)
    root.deiconify()
    pump(lambda: False, 0.5)

    # 1) el menú, encima de la barra
    names = [b.cget("text") for b in app.menubar.winfo_children()]
    assert names == ["Archivo", "Ver", "Cámaras", "Audio", "Salida", "Herramientas", "Ayuda"], names
    assert app.menubar.winfo_ismapped() and app.menubar.winfo_y() < app.bar.winfo_y()
    for mode, shown in (("compact", True), ("mini", False), ("fullscreen", False),
                        ("normal", True)):
        app.set_mode(mode)
        pump(lambda: False, 0.3)
        assert bool(app.menubar.winfo_ismapped()) is shown, (mode, app.menubar.winfo_ismapped())
        if shown:
            assert app.menubar.winfo_y() < app.bar.winfo_y(), mode
    app.root.focus_force()
    pump(lambda: False, 0.2)
    root.event_generate("<Alt-KeyPress-c>", when="tail")
    assert pump(lambda: app._menus["Cámaras"].winfo_ismapped(), 3), "Alt+C no abre «Cámaras»"
    app._menus["Cámaras"].unpost()
    print("1) arriba el menú clásico ({0}), encima de la barra; en normal y compacto sí, en mini y "
          "pantalla completa no; Alt + la letra lo abre OK".format(" · ".join(names)))

    # 2) lo que había suelto
    bar_txt = [str(w.cget("text")) for w in walk(app.bar_inner) if isinstance(w, ttk.Button)]
    for gone in ("Registro", "Diagnóstico", "Actualizaciones", "Acerca de", "Abrir carpeta", "Salir"):
        assert not any(gone in t for t in bar_txt), (gone, bar_txt)
    assert any("Reiniciar" in t for t in bar_txt) and any("Sincronizar" in t for t in bar_txt)
    for menu_, items in (("Archivo", ("Abrir la carpeta", "Salir")),
                         ("Herramientas", ("Diagnóstico", "Ver el registro")),
                         ("Ayuda", ("Novedades y actualizaciones", "Acerca de")),
                         ("Cámaras", ("Sincronizar", "Reiniciar"))):
        m = app._menus[menu_]
        app._menu_fill(menu_)
        for it in items:
            entry(m, it)
    m = app._menus["Ver"]
    app._menu_fill("Ver")
    m.invoke(entry(m, "Pestaña «Audio»"))
    root.update()
    assert app.nb.index(app.nb.select()) == 3
    m.invoke(entry(m, "Pestaña «Cámaras»"))
    root.update()
    assert app.nb.index(app.nb.select()) == 0
    print("2) lo que había a la derecha de la barra está en el menú; en la barra quedan Reiniciar "
          "y Sincronizar; cada pestaña, desde «Ver» OK")

    # 3) «Cámaras → Añadir»
    app._menu_fill("Cámaras")
    add = submenu(app._menus["Cámaras"], "Añadir")
    got = labels(add)
    for it in ("Cámara de red", "Móvil o tableta", "Pantalla de este PC",
               "Pantalla de otro ordenador", "Pantalla de un Android", "Pantalla de un iPhone/iPad («Duplicar pantalla»)",
               "Pantalla de un iPhone/iPad u OBS"):
        assert any(x.startswith(it) for x in got), (it, got)
    add.invoke(entry(add, "Pantalla de un Android"))
    root.update()
    d = app._net_dlg
    assert d["name"].get() == "Android" and d["url"].get() == "http://", (d["name"].get(), d["url"].get())
    d["top"].destroy()
    add.invoke(entry(add, "Pantalla de un iPhone/iPad u OBS"))
    root.update()
    d = app._net_dlg
    assert camui._is_listen_spec(d["url"].get()) and "Larix" in d["push_info"].cget("text")
    d["top"].destroy()
    assert pump(lambda: app.phonecam.active, 10)
    add.invoke(entry(add, "Pantalla de otro ordenador"))
    root.update()
    r = app._radd
    assert r["urls"] and "Compartir la pantalla" in r["text"], r
    txt = " ".join(str(w.cget("text")) for w in walk(r["top"]) if isinstance(w, ttk.Label))
    assert "Aún no hay contraseña" in txt, txt
    r["top"].destroy()
    app.v_phonecampass.set("clave")
    add.invoke(entry(add, "Pantalla de otro ordenador"))
    root.update()
    txt = " ".join(str(w.cget("text")) for w in walk(app._radd["top"]) if isinstance(w, ttk.Label))
    assert "Aún no hay contraseña" not in txt
    app._radd["top"].destroy()
    add.invoke(entry(add, "Móvil o tableta"))
    root.update()
    imgs = [w for w in walk(app._radd["top"]) if isinstance(w, ttk.Label) and str(w.cget("image"))]
    try:
        import qrcode  # noqa: F401
        assert imgs, "sin QR"
    except ImportError:
        pass
    app._radd["top"].destroy()
    print("3) «Cámaras → Añadir»: cámara de red, móvil (con QR), pantalla de este PC, de otro "
          "ordenador (direcciones; aviso si falta la contraseña), de Android (ScreenStream) y de "
          "iPhone/iPad (recibir una emisión) OK")

    # 4) se ponen al día
    app._menu_fill("Archivo")
    assert app._menus["Archivo"].entrycget(0, "label").endswith("Grabar")
    app.recording = True
    app._menu_fill("Archivo")
    assert "Parar la grabación" in app._menus["Archivo"].entrycget(0, "label")
    app.recording = False
    print("4) los menús se ponen al día al abrirse («Grabar» / «Parar la grabación») OK")

    # 5) la pantalla de este PC
    lab = "🖥 Pantalla de este PC"
    assert lab in app.vdev and app.vdev[lab]["screen"] and lab not in app.order, (app.order,
                                                                                  sorted(app.vdev))
    assert not app.cams[lab].use
    app._menu_fill("Cámaras")
    add = submenu(app._menus["Cámaras"], "Añadir")
    add.invoke(entry(add, "Pantalla de este PC"))
    assert pump(lambda: app.previewing and not app.busy and lab in app._run_labels, 60), \
        app.status.cget("text")
    src = app.hub.sources.get(camui.CamHub.source_key({"spec": app.vdev[lab]["spec"]}))
    W, H = root.winfo_screenwidth(), root.winfo_screenheight()
    assert pump(lambda: src is not None and src.size == (W, H) and src.frames > 10, 30), \
        (src and src.size, src and src.err)
    app._select(lab)
    root.update()
    assert app.w_driver.instate(["disabled"]) and app.w_detect.instate(["disabled"])
    app._menu_fill("Cámaras")
    m = app._menus["Cámaras"]
    assert m.entrycget(entry(m, "Propiedades del driver"), "state") == "disabled"
    print("5) la pantalla de este PC: en la lista sin marcar (también en el primer arranque); desde "
          "el menú entra en el mosaico y llega su imagen ({0}x{1}); sin driver ni modos OK".format(W, H))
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
print("TODO OK ui_menubar")
