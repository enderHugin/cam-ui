"""La página de la claqueta (packs 52 y 55) en un navegador de verdad (Chromium, con Playwright de
Node: hace falta «node» con el paquete «playwright»; si no está, se dice y no se prueba nada).

El servidor de «Cámara del móvil» de verdad (PhoneCamHub) sirve /sync; el navegador la abre, se
toca «Empezar», y aquí se hace de PC: al «go» se pone a grabar, se apunta «started», a los 12 s se
le pide que termine («terminando», como el botón «Terminar» del PC) y se apunta «done» con los
trozos que llegó a dar. En la página se anota, refresco a refresco, cuándo está la pantalla en
blanco: los cambios blanco/negro tienen que caer donde los del código (SYNC_CODE, a SYNC_BIT_S
cada trozo), ± un refresco de pantalla; y al acabar, la página enseña lo que dice el PC.

(pack 78) Y sigue parpadeando, a su hora, aunque el navegador dé mal la hora del sonido, o el móvil corte el
sonido a media claqueta o desde el principio (una llamada): el parpadeo iba atado a ese reloj y se paraba."""
import os
import sys
import json
import time
import shutil
import socket
import tempfile
import threading
import subprocess
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = tempfile.mkdtemp(prefix="camui_claqueta_")
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")
CODE = camui.SYNC_CODE
BIT = camui.SYNC_BIT_S
STOP_AFTER = 12.0                                     # «Terminar» en el PC a los 12 s

NODE_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const url = process.argv[1], fault = process.argv[2] || '';
  const browser = await chromium.launch({args: ['--autoplay-policy=no-user-gesture-required']});
  const ctx = await browser.newContext({ignoreHTTPSErrors: true});
  const page = await ctx.newPage();
  await page.addInitScript(() => {
    window.__flash = [];
    let last = null;
    const tick = (now) => {
      const f = document.getElementById('flash');
      if (f) {
        const on = f.style.display === 'block';
        if (on !== last) { window.__flash.push([now, on]); last = on; }
      }
      if (document.getElementById('ui') && document.getElementById('ui').className === 'quiet') {
        window.__during = document.getElementById('msg').textContent;
      }
      const h = document.querySelector('#devs .h');
      if (h && document.getElementById('ui').className === 'quiet' && !window.__devsQuiet &&
          h.textContent.indexOf('Faltan') === 0) {
        window.__devsQuiet = [h.textContent, getComputedStyle(h).color];
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await page.addInitScript((fault) => {
    const AC = window.AudioContext;
    if (fault === 'hora') {                    // una hora del sonido que no es
      AC.prototype.getOutputTimestamp = function () { return {contextTime: 5, performanceTime: 9e8}; };
    }
    if (fault === 'error') {                   // ... o que ni se puede preguntar
      AC.prototype.getOutputTimestamp = function () { throw new Error('no'); };
    }
    if (fault === 'corte' || fault === 'mudo') {
      AC.prototype.getOutputTimestamp = undefined;       // (como en un iPhone: solo se sabe por currentTime)
      window.AudioContext = function (o) {
        const c = new AC(o), real = c.suspend.bind(c);
        const cut = () => { c.resume = () => Promise.resolve(); real(); };
        const iv = setInterval(() => {
          const ui = document.getElementById('ui'), quiet = ui && ui.className === 'quiet';
          if (fault === 'mudo' && document.getElementById('big').textContent === '1') { clearInterval(iv); cut(); }
          if (fault === 'corte' && quiet) { clearInterval(iv); setTimeout(cut, 3000); }
        }, 20);
        return c;
      };
    }
  }, fault);
  await page.goto(url);
  const title = await page.textContent('#title');
  await page.click('#go');
  await page.waitForFunction(() => document.getElementById('msg').textContent.indexOf('Prueba hecha') >= 0,
                             null, {timeout: 90000});
  const out = await page.evaluate(() => ({
    flashes: window.__flash,
    during: window.__during || '',
    origin: performance.timeOrigin,
    msg: document.getElementById('msg').textContent,
    devsHead: (document.querySelector('#devs .h') || {}).textContent || null,
    devsRows: Array.prototype.map.call(document.querySelectorAll('#devs .r'),
                                       function (r) { return r.textContent; }),
    devsQuiet: window.__devsQuiet || null,
    button: document.getElementById('go').textContent,
    outTs: !!(window.AudioContext && AudioContext.prototype.getOutputTimestamp)}));
  out.title = title;
  console.log('RESULT ' + JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log('ERROR ' + e); process.exit(1); });
"""


def node_ok():
    if not shutil.which("node"):
        return False
    r = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, cwd=HERE)
    return r.returncode == 0


if not node_ok():
    print("(sin node + playwright: no se prueba la página en un navegador)")
    print("TODO OK ui_sync_page")
    sys.exit(0)

s_ = socket.socket()
s_.bind(("127.0.0.1", 0))
PORT = s_.getsockname()[1]
s_.close()
hub = camui.PhoneCamHub(deque(), deque())
hub.start(port=PORT)
b = hub.sync


def broken(fault):
    """La claqueta con esa avería: (cambios que tenían que verse, los que se vieron a su hora)."""
    out, bits, t_stop = {}, [0], None
    url_ = "https://127.0.0.1:{0}/sync?t={1}".format(PORT, b.open())

    def run_():
        r_ = subprocess.run(["node", "-e", NODE_JS, url_, fault], capture_output=True, text=True, timeout=150, cwd=HERE)
        out["o"] = r_.stdout + r_.stderr
    th_ = threading.Thread(target=run_, daemon=True)
    th_.start()
    while th_.is_alive():
        for kind, _run, t, extra in b.take():
            if kind == "go":
                b.set("grabando", new_run=True)
            elif kind == "started":
                t_stop = time.time() + STOP_AFTER
            elif kind == "done":
                bits[0] = extra or 0
                b.set("hecho", "Prueba hecha")
        if t_stop and time.time() > t_stop:
            t_stop = None
            b.set("terminando")
            t_done = time.time() + 8              # (si la página se ha quedado parada, tampoco termina)
        if b.state == "terminando" and time.time() > t_done:
            b.set("hecho", "Prueba hecha")
        time.sleep(0.05)
    line_ = [l for l in out["o"].splitlines() if l.startswith("RESULT ")]
    assert line_, out["o"][-1500:]
    res_ = json.loads(line_[0][7:])
    n = int(STOP_AFTER / BIT) - 3
    want_ = [(k * BIT, CODE[k] == 1) for k in range(1, n) if CODE[k] != CODE[k - 1]]
    got_ = [(t / 1000.0, on) for t, on in res_["flashes"]]
    best = 0
    for t0_ in [t - w for t, on in got_ for w, o in want_[:12] if o == on] or [0]:    # (dónde encaja)
        best = max(best, sum(1 for w, o in want_ if any(o == on and abs(t - t0_ - w) < 0.05 for t, on in got_)))
    return len(want_), best, res_["during"]


def cut_short():
    """En el PC se corta la prueba a los 3 s de empezar: (s que la página siguió parpadeando, lo que dice)."""
    out, t_err = {}, None
    url_ = "https://127.0.0.1:{0}/sync?t={1}".format(PORT, b.open())
    th_ = threading.Thread(target=lambda: out.update(r=subprocess.run(
        ["node", "-e", NODE_JS, url_], capture_output=True, text=True, timeout=150, cwd=HERE)), daemon=True)
    th_.start()
    t_stop = None
    while th_.is_alive():
        for kind, _run, t, _extra in b.take():
            if kind == "go":
                b.set("grabando", new_run=True)
            elif kind == "started":
                t_stop = time.time() + 3
        if t_stop and time.time() > t_stop:
            t_stop, t_err = None, time.time()
            b.set("error", "Prueba hecha: se corto")
        time.sleep(0.05)
    r_ = json.loads([l for l in out["r"].stdout.splitlines() if l.startswith("RESULT ")][0][7:])
    last = max(t for t, on in r_["flashes"]) + r_["origin"]
    return last / 1000.0 - t_err, r_


try:
    for fault, what, least in (("hora", "el navegador da mal la hora del sonido", 0.98),
                               ("error", "el navegador no sabe decir la hora del sonido", 0.98),
                               ("corte", "el móvil corta el sonido a media claqueta", 0.9),
                               ("mudo", "el móvil no deja sonar desde el principio", 0.9)):
        n_, k_, said = broken(fault)
        assert k_ >= least * n_, (fault, n_, k_, said)
        assert ("sin sonido" in said) == (fault in ("corte", "mudo")), (fault, said)
        print("0) {0}: sigue parpadeando ({1} de {2} cambios, a su hora) OK".format(what, k_, n_))
    late, r_ = cut_short()
    assert late < 1.5 and r_["button"] == "Otra vez" and "se corto" in r_["msg"], (late, r_)
    time.sleep(1.0)
    print("0) si la prueba se corta en el PC, el móvil también para (a los {0:.1f} s), lo dice y ofrece "
          "«Otra vez» OK".format(max(0.0, late)))
    token = b.open()
    url = "https://127.0.0.1:{0}/sync?t={1}".format(PORT, token)
    out = {}

    def run_node():
        r = subprocess.run(["node", "-e", NODE_JS, url], capture_output=True, text=True,
                           timeout=150, cwd=HERE)
        out["stdout"], out["stderr"] = r.stdout, r.stderr
    th = threading.Thread(target=run_node, daemon=True)
    th.start()
    marks = {}
    t_end = time.time() + 140
    while th.is_alive() and time.time() < t_end:
        for kind, run, t, extra in b.take():
            marks.setdefault(kind, (run, t, extra))
            if kind == "go":
                b.set("grabando", new_run=True)          # el PC ya graba la prueba
            elif kind == "started":                      # en directo: una de tres lista
                b.set_devs({"phase": "directo", "sound": None, "rows": [
                    {"n": "USB2.0 PC CAMERA #3", "st": "ok", "ms": 0},
                    {"n": "Cam <B>", "st": "falta", "ms": None},
                    {"n": "Otra", "st": "falta", "ms": None}]})
            elif kind == "done":
                b.set_devs({"phase": "medido", "sound": 0, "sound_now": 489, "rows": [
                    {"n": "USB2.0 PC CAMERA #3", "st": "ok", "ms": -408, "now": 489},
                    {"n": "Cam <B>", "st": "ok", "ms": 489, "now": 489},
                    {"n": "Otra", "st": "no", "ms": None}]})
                b.set("hecho", "Prueba hecha: todo bien.")
        if "started" in marks and "done" not in marks and b.state == "grabando" and \
                time.time() > marks["started"][1] + STOP_AFTER:
            b.set("terminando")                          # «Terminar» en el PC
        time.sleep(0.05)
    th.join(5)
    line = [l for l in (out.get("stdout") or "").splitlines() if l.startswith("RESULT ")]
    assert line, (out.get("stdout"), (out.get("stderr") or "")[-2000:])
    res = json.loads(line[0][len("RESULT "):])
    assert "go" in marks and "started" in marks and "done" in marks, marks
    assert marks["started"][0] == marks["done"][0] == b.run, (marks, b.run)
    bits = marks["done"][2]
    assert bits is not None and abs(bits * BIT - (STOP_AFTER + 0.4)) < 1.5, (bits, marks)
    assert res["title"].startswith("Claqueta de cam-ui"), res["title"]
    print("1) la página abre, «Empezar» llega al PC (go), al grabar el PC empieza (started), y al "
          "pedirle el PC que termine, para y dice hasta dónde llegó (done: {0} trozos, {1:.1f} s) "
          "OK".format(bits, bits * BIT))

    fl = res["flashes"]
    ch = [(t / 1000.0, on) for t, on in fl]
    ch = ch[next(i for i, (_t, on) in enumerate(ch) if on):]            # desde el primer blanco
    t0 = ch[0][0]
    # los cambios del código (en s desde su principio), hasta los trozos que dio
    want = [(k * BIT, CODE[k] == 1) for k in range(1, bits) if CODE[k] != CODE[k - 1]]
    got = [(t - t0, on) for t, on in ch[1:] if t - t0 < (bits - 0.5) * BIT]
    assert len(got) == len(want), (len(got), len(want))
    err = [g - w for (g, _o1), (w, _o2) in zip(got, want)]
    assert all(o1 == o2 for (_g, o1), (_w, o2) in zip(got, want))
    assert max(abs(e) for e in err) <= 0.034, max(abs(e) for e in err)
    print("2) en la pantalla: {0} cambios blanco/negro, todos donde los del código (el peor, a "
          "{1:.0f} ms: un refresco de pantalla) OK".format(len(got), 1000 * max(abs(e) for e in err)))

    began = b.began(b.run)                    # (pack 74) lo que el PC cree, para medir las pantallas
    assert began is not None
    e_ = (began - (res["origin"] / 1000.0 + t0)) * 1000
    assert abs(e_) < 45, e_
    print("2b) el PC sabe a qué hora empezó la claqueta en el móvil (se equivoca en {0:.0f} ms) OK".format(e_))

    assert "Prueba hecha" in res["msg"] and res["button"] == "Otra vez", res
    print("3) al acabar, la página enseña lo que dice el PC y ofrece «Otra vez» OK")
    q = res["devsQuiet"]
    assert q and q[0] == "Faltan 2 de 3", q
    rgb = [int(v) for v in q[1][q[1].index("(") + 1:q[1].index(")")].split(",")[:3]]
    assert max(rgb) < 120, q                      # mientras parpadea, apagado: no estorba
    assert res["devsHead"] == "Medidas 2 de 3 \u00b7 sin medir: 1", res["devsHead"]
    rows = res["devsRows"]
    assert len(rows) == 4 and "Cam <B>" in rows[1] and "+489 ms" in rows[1], rows
    assert "no se vio" in rows[2] and rows[3].startswith("Sonido") and "a la vez" in rows[3], rows
    print("3b) el mapa en el móvil: parpadeando, «Faltan 2 de 3» en apagado; al acabar, «{0}», una "
          "línea por cámara (✓ / no se vio, lo que tarda de por sí) y el sonido «a la vez» OK".format(
              res["devsHead"]))

    b.close()
    import urllib.request
    import urllib.error
    import ssl
    try:
        urllib.request.urlopen("https://127.0.0.1:{0}/sync/state?t={1}".format(PORT, token),
                               timeout=5, context=ssl._create_unverified_context())
        raise SystemExit("debería dar 403 tras cerrar")
    except urllib.error.HTTPError as e:
        assert e.code == 403
    print("4) cerrada la sincronización en el PC, la página ya no vale (403) OK")
finally:
    hub.stop()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_sync_page")
