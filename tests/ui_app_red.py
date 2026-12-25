# ui_app_red.py
"""(pack 76) La app de Android encuentra los cam-ui de la red, se empareja una vez y ya queda recordada; en
la aplicación de verdad (CamApp: xvfb-run -a python3 tests/ui_app_red.py) y con el código de verdad de la app
que habla con la red (Red.java, Confianza.java y Envio.java, que no tienen nada de Android), ejecutado con
Java. La app entera se prueba en emuladores, en GitHub (android/prueba_emulador.py).

1) la app pregunta por la red y cam-ui contesta quién es, aunque «En la red» esté apagada; a uno de fuera, no;
2) «Conectar»: el mismo código en los dos lados; al pulsar «Permitir», el móvil queda en la lista de Ajustes;
3) con eso pide su conexión y manda la pantalla, que aparece sola en el mosaico; si vuelve a pedirla, es la
   misma casilla; si se quitó, otra con el mismo nombre; y para la cámara, la página ya autorizada;
   3c) «Sincronizar» en la app abre la ventana en el PC y le da la página de la claqueta, sin QR;
   3b) un móvil apagado diez minutos sigue teniendo su conexión al volver (si su casilla sigue puesta);
4) cam-ui se cierra y se abre con otro certificado (otra IP): se sigue fiando, sin emparejar de nuevo; de otro
   cam-ui en la misma dirección, no;
5) olvidado en Ajustes: ya no entra. «No permitir»: tampoco, ni puede insistir enseguida;
6) alguien en medio con su propio certificado: los códigos no coinciden; y sin saber el número no se avanza;
   Una conexión que se queda a medias (un móvil sin wifi en ese momento) no deja fuera a los demás;
7) si el móvil deja de esperar, la ventana se cierra sola;
8) la página del móvil también le da el permiso a la app (k): entrar por ahí una vez vale."""
import os
import re
import sys
import json
import time
import shutil
import ssl
import socket
import threading
import faulthandler
import hashlib
import subprocess
import urllib.request

import numpy as np

from PIL import Image
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import camui  # noqa: E402

faulthandler.dump_traceback_later(400, exit=True)  # si se queda parada, que diga dónde
HOME = os.path.join(HERE, "_ui_app_red_home")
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
camui.list_devices = lambda: ([], [])
camui.SCREEN_CAPTURE = False


def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("", 0))
    p = s.getsockname()[1]
    s.close()
    return p


camui.LanFinder.__init__.__defaults__ = (free_port(socket.SOCK_DGRAM), None)
with open(camui.CONFIG, "w", encoding="utf-8") as f:
    json.dump({"version": 3, "fps": 30, "phonecam": {"port": free_port()}}, f)

# org.json: en Android viene puesto; aquí, de Maven
JAR = os.environ.get("ORG_JSON", os.path.join(HOME, "json.jar"))
SHA = "3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed"
try:
    if not os.path.exists(JAR):
        urllib.request.urlretrieve("https://repo1.maven.org/maven2/org/json/json/20240303/json-20240303.jar", JAR)
    with open(JAR, "rb") as f:
        assert hashlib.sha256(f.read()).hexdigest() == SHA, "org.json no es el que tiene que ser"
except OSError as e:
    print("(sin org.json: no se prueba nada: {0}) TODO OK ui_app_red".format(e))
    sys.exit(0)
SRC = os.path.join(os.path.dirname(HERE), "android", "src", "io", "github", "enderhugin", "camui", "pantalla")
with open(os.path.join(HOME, "R.java"), "w") as f:
    f.write('''import io.github.enderhugin.camui.pantalla.*;
import java.net.*; import java.nio.file.*; import java.util.*; import org.json.*;
public class R {
  static Red.Pc pc(String a) throws Exception { return Red.Pc.de(new JSONObject(new String(Files.readAllBytes(Paths.get(a)), "UTF-8"))); }
  public static void main(String[] a) throws Exception {
    if (a[0].equals("buscar")) {
      DatagramSocket s = new DatagramSocket(); s.setSoTimeout(3000);
      Red.preguntar(s, Arrays.asList("127.0.0.1", "8.8.8.8"), Integer.parseInt(a[1]));
      DatagramPacket d = new DatagramPacket(new byte[2048], 2048); s.receive(d);
      Red.Pc p = Red.oir(d, 1);
      p.host = "127.0.0.1";
      System.out.println(p.json().put("ver", p.ver).put("app", p.app).put("pack", p.pack));
    } else if (a[0].equals("pareja")) {
      Red.Pc p = pc(a[1]);
      Red.Pareja e = new Red.Pareja(p, "Android · Pixel 9");
      System.out.println("codigo " + e.codigo); System.out.flush();
      int n = Integer.parseInt(a[2]); String r = "espera";
      while (r.equals("espera") && n-- > 0) { Thread.sleep(300); r = e.mirar(); }
      System.out.println("fin " + r);
      if (r.equals("si")) Files.write(Paths.get(a[1]), p.json().toString().getBytes("UTF-8"));
    } else if (a[0].equals("mirar")) {
      for (int i = 2; i < a.length; i++) {
        Red.Pc p = Red.mirar(a[1], Integer.parseInt(a[i]), 1500);
        System.out.println("mirar " + (p == null ? "nada" : p.id.isEmpty() ? "antiguo" : p.nombre + " " + p.id + " " + p.pack));
      }
      System.out.println("vecinos " + Red.vecinos().size() + " " + Red.mirar("8.8.8.8", 53, 1500));
    } else if (a[0].equals("hola")) {
      Red.Pc p = pc(a[1]);
      Red.saludar(p, a.length > 2 ? a[2] : null, 4000);
      System.out.println("hola " + p.nombre + " " + p.id + " " + p.ca.length());
    } else if (a[0].equals("sincro")) {
      try { System.out.println("sincro " + Red.conexion(pc(a[1]), "Android · Pixel 9", "sync")); }
      catch (java.io.IOException e) { System.out.println("no: " + e.getMessage()); }
    } else {
      Red.Pc p = pc(a[1]);
      JSONObject r = Red.conexion(p, "Android · Pixel 9", a[0].equals("camara") ? "cam" : a[0].equals("propia") ? "camera" : "screen");
      System.out.println("conexion " + r);
      if (r == null || a.length < 3) return;
      Envio e = new Envio(p.base(), r.getString("sid"), a[3].isEmpty() ? r.getString("fp") : a[3], p.ca);
      byte[] j = Files.readAllBytes(Paths.get(a[2])); long n = System.currentTimeMillis() / 20; int ok = 0;
      for (int i = 0; i < 20; i++) { long t = 7000000 + System.nanoTime() / 1000000; if (e.fotograma(j, n + i, "enc=1;app=1", t - 40, t) == 200) ok++; Thread.sleep(50); }
      System.out.println("bien " + ok);
    } } }''')
subprocess.run(["javac", "-encoding", "UTF-8", "-cp", JAR, "-d", HOME] + [os.path.join(SRC, x + ".java") for x in
               ("Red", "Confianza", "Envio")] + [os.path.join(HOME, "R.java")], check=True)
root = tk.Tk()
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


class J:
    """La app: un programa de Java, sin parar cam-ui."""

    def __init__(self, *a):
        self.f = open(os.path.join(HOME, "j.txt"), "w+", encoding="utf-8")
        self.p = subprocess.Popen(["java", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp",
                                   JAR + os.pathsep + HOME, "R"] + list(a), stdout=self.f, stderr=self.f)

    def text(self):
        with open(self.f.name, encoding="utf-8") as g:
            return g.read()

    def until(self, pat, secs=15):
        assert pump(lambda: re.search(pat, self.text(), re.M), secs), (pat, self.text())
        return re.search(pat, self.text(), re.M)

    def end(self):
        assert pump(lambda: self.p.poll() is not None, 60)
        return self.text()


PC, JPG = os.path.join(HOME, "pc.json"), os.path.join(HOME, "p.jpg")
Image.new("RGB", (480, 1040), (20, 160, 60)).save(JPG)
CODE = lambda: app._app_dlg.lbl_code.cget("text").replace(" ", "")
OPEN = lambda: getattr(app, "_app_dlg", None) is not None and app._app_dlg.alive
SHOTS = os.environ.get("SHOTS")
try:
    assert pump(lambda: app.phonecam.active and not app.busy and app.lan.listening, 30)
    hub = app.phonecam

    # 1)
    assert not app.lan.offer
    info = json.loads(J("buscar", str(app.lan.port)).until(r"^\{.*\}$").group(0))
    assert info["nombre"] and info["puerto"] == hub.port and info["id"] == hub.pc_id and len(hub.pc_id) == 32, info
    assert info["app"] == camui.PHONE_APP_VERSION and info["pack"] == camui.APP_PACK and info["ver"] == 0, info
    sent = []
    old_send, app.lan._send = app.lan._send, lambda m, to=None: sent.append(to)

    class Far:
        n = 0

        def recvfrom(self, _k):
            Far.n += 1
            if Far.n > 2:
                app.lan._sock = real
                raise socket.timeout()
            return b'{"camui":1,"id":"app","q":2}', ("8.8.8.8" if Far.n == 1 else "192.168.1.9", 999)
    real, app.lan._sock = app.lan._sock, Far()
    assert pump(lambda: Far.n > 2, 5) and pump(lambda: sent, 2)
    app.lan._send = old_send
    assert sent == [("192.168.1.9", 999)], sent
    json.dump({k: info[k] for k in ("id", "nombre", "host", "puerto")}, open(PC, "w"))
    print("1) la app encuentra a cam-ui ({0}, puerto {1}) con «En la red» apagada; a uno de fuera no se le "
          "contesta OK".format(info["nombre"], info["puerto"]))

    # (pack 78) «Refrescar»: uno a uno, por su dirección; un cam-ui de antes del 76, que no tiene /app/hello;
    # algo que no es cam-ui; y nadie
    class Old(camui._PhoneCamHandler):
        def do_GET(self):
            if self.path.startswith("/app/"):
                self.send_error(404)
                return
            super().do_GET()

    class Other(Old):
        def do_GET(self):
            self.send_error(404)
    ports = [hub.port]
    srvs = []
    for cls in (Old, Other):
        c_ = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c_.load_cert_chain(camui.PHONECAM_CERT_FILE, camui.PHONECAM_KEY_FILE)
        sv = camui._PhoneCamServer(("127.0.0.1", 0), cls)
        sv.hub = hub
        sv.socket = c_.wrap_socket(sv.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=sv.serve_forever, daemon=True).start()
        srvs.append(sv)
        ports.append(sv.server_port)
    o = J("mirar", "127.0.0.1", *[str(x) for x in ports + [free_port()]]).end()
    assert re.findall(r"^mirar (.*)$", o, re.M) == ["{0} {1} {2}".format(info["nombre"], hub.pc_id, camui.APP_PACK),
                                                    "antiguo", "nada", "nada"], o
    m = re.search(r"^vecinos (\d+) null$", o, re.M)
    assert m and int(m.group(1)) % 253 == 0, o               # las de su red, menos la suya
    [sv.shutdown() for sv in srvs]
    print("1b) «Refrescar»: lo encuentra por su dirección; al antiguo lo reconoce; a lo que no es cam-ui, no OK")

    # 2)
    j = J("pareja", PC, "60")
    code = j.until(r"^codigo (\d{6})$").group(1)
    assert pump(OPEN, 5) and CODE() == code, (code, OPEN() and CODE())
    if SHOTS:
        pump(lambda: False, 0.5)
        from PIL import ImageGrab
        t = app._app_dlg.top
        ImageGrab.grab((t.winfo_rootx(), t.winfo_rooty(), t.winfo_rootx() + t.winfo_width(),
                        t.winfo_rooty() + t.winfo_height()), xdisplay=os.environ["DISPLAY"]).save(
            os.path.join(SHOTS, "permitir.png"))
    assert not hub.list_devices()
    app._app_dlg.btn_yes.invoke()
    assert "fin si" in j.end(), j.text()
    devs = hub.list_devices()
    saved = json.load(open(PC))
    assert [d["name"] for _k, d in devs] == ["Android · Pixel 9"] and not OPEN(), devs
    assert saved["clave"] == devs[0][0] and hashlib.sha256(bytes.fromhex(saved["ca"])).hexdigest()[:32] == saved["id"]
    print("2) el mismo código en los dos ({0}); «Permitir», y «Android · Pixel 9» queda en la lista OK".format(code))

    # 3)
    lab = "📱 Pantalla de Android · Pixel 9"
    sids = []
    for k in range(3):
        o = J("pantalla", PC, JPG, "").end()
        assert "bien 20" in o, o
        sids.append(json.loads(re.search(r"^conexion (.*)$", o, re.M).group(1))["sid"])
        assert pump(lambda: lab in app.order, 20), app.order
        assert [x for x in app.order if "Pantalla de" in x] == [lab], app.order
        if k == 1:                              # se quita la casilla
            app.order.remove(lab)
    assert sids[0] == sids[1] != sids[2], sids
    r = json.loads(re.search(r"^conexion (.*)$", J("camara", PC).end(), re.M).group(1))
    ctx = camui.ssl._create_unverified_context()
    page = urllib.request.urlopen("https://127.0.0.1:{0}{1}".format(hub.port, r["path"]), context=ctx).read().decode()
    assert 'var dev = "{0}"'.format(saved["clave"]) in page
    assert "&k={0}\"".format(saved["clave"]) in page        # (8) la página le da ese permiso a la app
    assert len(hub.list_devices()) == 1
    print("3) manda su pantalla y sale «{0}»; otra vez, la misma casilla; quitada, otra igual; y la página de la "
          "cámara entra ya autorizada OK".format(lab))

    # 3b) el móvil se apaga (o sale de la wifi) diez minutos y vuelve: su conexión sigue valiendo
    old = time.time() - 600
    with hub._lk:
        hub._sessions[sids[2]]["ts"] = old
    hub.drop_stale()
    assert hub.latest(sids[2]) is not None, "se ha olvidado una pantalla que sigue en el mosaico"
    with open(JPG, "rb") as f:
        assert hub.feed(sids[2], f.read(), "enc=10;post=20;w=480;h=1040;n=3;scr=1;app=1", "cam-ui-pantalla", 1 << 50)
    app.order.remove(lab)                       # quitada del mosaico, sí se olvida
    with hub._lk:
        hub._sessions[sids[2]]["ts"] = old
    hub.drop_stale()
    assert hub.latest(sids[2]) is None
    print("3b) apagado diez minutos, su conexión sigue valiendo al volver; si se quitó la casilla, no OK")

    # 3c) la app dice la hora de cada imagen; y «Sincronizar» en ella abre la ventana aquí, sin QR
    sid = sids[2]
    assert "bien 20" in J("pantalla", PC, JPG, "").end()
    assert pump(lambda: lab in app.order, 20), app.order
    src = lambda: next((x for x in app.hub.sources.values() if x.label == lab), None)
    assert pump(lambda: src() is not None and app.previewing and not app.busy, 30)
    j = J("pantalla", PC, JPG, "")
    assert pump(lambda: src() is not None and src().clocked and len(src().transit) > 3, 20)
    assert "bien 20" in j.end(), j.text()
    assert 0.03 < np.median(list(src().transit)) < 0.4, list(src().transit)
    assert app._sync_dlg is None
    o = J("sincro", PC).end()
    r = json.loads(re.search(r"^sincro (.*)$", o, re.M).group(1))
    assert r["ok"] and r["fp"] == hub.cert_fp and app._sync_dlg is not None and app._sync_dlg.alive, o
    page = urllib.request.urlopen("https://127.0.0.1:{0}{1}".format(hub.port, r["path"]), context=ctx).read().decode()
    assert hub.sync.token in r["path"] and 'TOKEN = "{0}"'.format(hub.sync.token) in page and "camui-app:volver" in page
    r2 = json.loads(re.search(r"^sincro (.*)$", J("sincro", PC).end(), re.M).group(1))
    assert r2["path"] == r["path"]               # ya estaba abierta: la misma
    app._sync_dlg.close()
    assert app._sync_dlg is None and hub.sync.token is None
    app.recording = True
    o = J("sincro", PC).end()
    app.recording = False
    assert "no: Ese PC está grabando" in o and app._sync_dlg is None, o
    print("3c) la app dice la hora de cada imagen; «Sincronizar» en ella abre la ventana en el PC y le da la "
          "claqueta; si está grabando, lo dice OK")

    # 3d) (pack 80) la cámara desde la propia app: otra casilla, con el nombre del móvil, a la vez que su pantalla
    cam = "📱 Android · Pixel 9"
    cids = []
    for _k in range(2):
        o = J("propia", PC, JPG, "").end()
        assert "bien 20" in o, o
        cids.append(json.loads(re.search(r"^conexion (.*)$", o, re.M).group(1))["sid"])
        assert pump(lambda: cam in app.order and lab in app.order, 20), app.order
    assert cids[0] == cids[1] not in sids and not hub.is_screen(cids[0]), (cids, sids)
    with hub._lk:
        hub._sessions[cids[0]]["ts"] = old
    hub.drop_stale()
    assert hub.latest(cids[0]) is not None       # (con el móvil apagado un rato, tampoco se olvida)
    app.order.remove(cam)
    print("3d) la cámara desde la app sale como «{0}», aparte de su pantalla OK".format(cam))

    # 8) (la app entra con lo que lleva el enlace: la huella y el secreto; se queda con la CA)
    json.dump({"host": "127.0.0.1", "puerto": hub.port}, open(os.path.join(HOME, "pc2.json"), "w"))
    o = J("hola", os.path.join(HOME, "pc2.json"), hub.cert_fp).end()
    assert "hola {0} {1} {2}".format(info["nombre"], hub.pc_id, len(hub.ca_hex)) in o, o
    o = J("hola", os.path.join(HOME, "pc2.json"), "0" * 64).end()
    assert "no es ese cam-ui" in o, o
    print("8) con el enlace de la página, la app también se queda con ese cam-ui OK")

    # 4) otro certificado, la misma CA
    fp, port = hub.cert_fp, hub.port
    ipsave = camui._local_ips
    app._phonecam_disable()
    os.remove(camui.PHONECAM_CERT_FILE)
    app.cfgport = port
    hub.start(port)
    assert hub.cert_fp != fp and hub.port == port and hub.pc_id == saved["id"]
    o = J("pantalla", PC, JPG, fp).end()         # (con la huella de antes: vale por la CA)
    assert "bien 20" in o, o
    # otro cam-ui en la misma dirección
    hub.stop()
    keep = {}
    for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
        keep[n_] = getattr(camui, n_)
        setattr(camui, n_, keep[n_] + ".otro")
    hub.start(port)
    o = J("pantalla", PC, JPG, "").end()
    assert "no es ese cam-ui" in o and not re.search(r"^(conexion|bien) ", o, re.M), o
    hub.stop()
    for n_, v in keep.items():
        setattr(camui, n_, v)
    hub.start(port)
    assert "bien 20" in J("pantalla", PC, JPG, "").end()
    print("4) con otro certificado de ese mismo cam-ui entra sin emparejar otra vez; en otro cam-ui, no OK")

    # 5)
    hub.forget_device(saved["clave"])
    assert "conexion null" in J("pantalla", PC, JPG, "").end()
    j = J("pareja", PC, "60")
    j.until(r"^codigo (\d{6})$")
    assert pump(OPEN, 5)
    app._app_dlg.btn_no.invoke()
    assert "fin no" in j.end() and not hub.list_devices(), j.text()
    o = J("pareja", PC, "3").end()
    assert "codigo" not in o and "han dicho que no" in o, o
    assert not OPEN()
    hub._app_no.clear()
    print("5) olvidado ya no entra; «No permitir» no le da nada, y no puede insistir enseguida OK")

    # 6)
    na = "ab" * 16
    p, _w = hub.app_pair("10.0.0.5", hashlib.sha256(na.encode()).hexdigest(), "X")
    assert not hub.app_reveal(p["id"], "cd" * 16) and p["state"] == "nuevo" and not hub.app_q
    assert hub.app_pair("10.0.0.6", "0" * 64, "Y")[0] is not None        # (uno a medias no estorba)
    p, _w = hub.app_pair("10.0.0.5", hashlib.sha256(na.encode()).hexdigest(), "X")
    assert hub.app_reveal(p["id"], na) and hub.app_reveal(p["id"], na) and len(hub.app_q) == 1
    assert p["code"] == hub.app_code(hub.cert_fp, na, p["nb"])
    assert p["code"] != hub.app_code("0" * 64, na, p["nb"])
    assert hub.app_pair("10.0.0.6", "0" * 64, "Y") == (None, "ocupado")
    assert not hub.app_answer(dict(p, state="nuevo"), True) and not hub.list_devices()
    half = [socket.create_connection(("127.0.0.1", hub.port)) for _k in range(8)]
    time.sleep(0.2)
    t0 = time.time()
    urllib.request.urlopen("https://127.0.0.1:{0}/app/hello".format(hub.port), context=ctx, timeout=5).read()
    assert time.time() - t0 < 2.0
    [x.close() for x in half]
    print("6) sin el número de antes no se avanza; con otro certificado en medio, el código es otro OK")
    # 7)
    assert pump(OPEN, 5)
    camui.PhoneCamHub.APP_SEEN_S = 1.0
    assert pump(lambda: not OPEN(), 6)
    assert hub.app_pair("10.0.0.6", "0" * 64, "Y")[0] is not None
    print("7) el móvil deja de esperar: la ventana se cierra sola OK")
finally:
    try:
        app._stop_preview()
        pump(lambda: not app.busy, 10)
        app.eng.release_devices()
        app._phonecam_disable()
        app.lan.stop()
    except Exception:
        pass
    root.destroy()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_app_red")
sys.stdout.flush()
os._exit(0)                                 # (en Windows, el icono de la bandeja sigue ahí: aquí da igual)
