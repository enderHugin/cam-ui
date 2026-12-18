"""Compartir la pantalla de un ordenador desde la página de «Cámara del móvil» (pack 63), en un navegador
de verdad (Chromium, con Playwright de Node; si no está, se dice y no se prueba nada). Pantalla, sonido
y micro de mentira de Chromium (el micro «oye» un tono de 1 kHz).

1) en un ordenador sale «Compartir la pantalla»; en un navegador que no sabe compartirla (los de
   los móviles), no sale;
2) se toca: llegan los fotogramas de la pantalla (a su tamaño) y su sonido, y arriba lo dice
   («Compartiendo la pantalla…», «🔊»);
3) con la página tapada (el navegador casi para sus temporizadores; aquí, se paran del todo),
   siguen llegando los fotogramas -- con la cámara, en cambio, se pararían (se comprueba también,
   para saber que la prueba prueba algo);
4) si no se marca «compartir el audio», va el sonido del micro (🎤, el tono de 1 kHz);
5) una pantalla quieta (no da fotogramas nuevos): se repite el último una vez por segundo, y cam-ui
   no la da por caída;
6) en un navegador sin MediaStreamTrackProcessor (Firefox, Safari): igual, sacando los fotogramas
   del <video>, también con la página tapada;
7) «Dejar de compartir» del navegador: la página se detiene («Detenido…»);
8) el nombre que se le pone: «PC Windows», «Mac», «PC Linux», «Chromebook»; y en el mosaico, «💻»;
9) desde «/add» en un ordenador: de primeras, la contraseña (sin pedir la cámara para leer un QR
   que está en la pantalla de otro PC); con ella, a la página de la cámara, y de ahí a compartir la
   pantalla, con el nombre del ordenador;
10) un navegador que no admite pedir el sonido de la pantalla (falla con TypeError): se comparte
   sin él, con el del micro."""
import io
import os
import sys
import json
import time
import wave
import shutil
import socket
import tempfile
import threading
import subprocess
from collections import deque

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = tempfile.mkdtemp(prefix="camui_pantalla_")
for n_ in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n_, os.path.join(HOME, n_.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(HOME, "devices.json")

NODE_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, wav, mode] = process.argv.slice(1);
  const args = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
                '--autoplay-policy=no-user-gesture-required',
                '--use-file-for-fake-audio-capture=' + wav];
  const browser = await chromium.launch({args: args});
  const ctx = await browser.newContext({ignoreHTTPSErrors: true});
  const page = await ctx.newPage();
  const mark = (name) => console.log('MARK ' + name + ' ' + Date.now());
  if (mode === 'mobile') {
    await page.addInitScript(() => { delete MediaDevices.prototype.getDisplayMedia; });
  }
  if (mode === 'noaudio') {          // no se marcó «compartir el audio»
    await page.addInitScript(() => {
      const md = MediaDevices.prototype, real = md.getDisplayMedia;
      md.getDisplayMedia = function (c) {
        return real.call(this, c).then(s => { s.getAudioTracks().forEach(t => { s.removeTrack(t); t.stop(); }); return s; });
      };
    });
  }
  if (mode === 'noaudioopt') {       // no admite «audio» al pedir la pantalla
    await page.addInitScript(() => {
      const md = MediaDevices.prototype, real = md.getDisplayMedia;
      md.getDisplayMedia = function (c) {
        if (c && c.audio) { return Promise.reject(new TypeError('audio not supported')); }
        return real.call(this, c);
      };
    });
  }
  if (mode === 'static') {           // la pantalla no cambia: un fotograma y ya
    await page.addInitScript(() => {
      const Real = window.MediaStreamTrackProcessor;
      window.MediaStreamTrackProcessor = function (o) {
        const rd = new Real(o).readable.getReader();
        let n = 0;
        return {readable: {getReader: () => ({
          read: () => (n++ === 0 ? rd.read() : new Promise(() => {})),
          cancel: () => rd.cancel()})}};
      };
    });
  }
  if (mode === 'nomstp') {
    await page.addInitScript(() => { delete window.MediaStreamTrackProcessor; });
  }
  if (mode === 'add') {
    await page.addInitScript(() => {
      window.__gum = 0;
      const md = MediaDevices.prototype, real = md.getUserMedia;
      md.getUserMedia = function (c) { window.__gum++; return real.call(this, c); };
    });
    await page.goto(url);
    await page.waitForTimeout(1000);
    const pwShown = await page.evaluate(() => getComputedStyle(document.getElementById('pwbox')).display !== 'none');
    const gum = await page.evaluate(() => window.__gum);
    const st0 = await page.evaluate(() => document.getElementById('status').textContent);
    await page.fill('#pw', 'clave-de-prueba');
    await Promise.all([page.waitForNavigation(), page.click('#pwok')]);
    await page.waitForSelector('#screen');
    await page.click('#screen');
    await page.waitForTimeout(3000);
    const st1 = await page.evaluate(() => document.getElementById('status').textContent);
    console.log('RESULT ' + JSON.stringify({pw: pwShown, gum: gum, st0: st0, status: st1, url: page.url()}));
    await browser.close();
    return;
  }
  await page.goto(url);
  const shown = await page.evaluate(() => getComputedStyle(document.getElementById('scrwrap')).display !== 'none');
  if (mode === 'mobile') {
    console.log('RESULT ' + JSON.stringify({shown: shown}));
    await browser.close();
    return;
  }
  await page.click(mode === 'cam' ? '#start' : '#screen');
  mark('start');
  await page.waitForTimeout(4500);
  mark('tapada');
  // «tapada»: el navegador casi para los temporizadores de la página; aquí, del todo
  await page.evaluate(() => {
    for (let i = 1; i < 20000; i++) { clearInterval(i); clearTimeout(i); }
    window.setInterval = () => 0;
    window.setTimeout = () => 0;
  });
  await page.waitForTimeout(4500);
  mark('fin');
  const st1 = await page.evaluate(() => document.getElementById('status').textContent);
  let st2 = '';
  if (mode === 'screen') {            // «Dejar de compartir» del navegador
    await page.evaluate(() => { const t = stream.getVideoTracks()[0]; t.stop(); t.dispatchEvent(new Event('ended')); });
    await page.waitForTimeout(500);
    st2 = await page.evaluate(() => document.getElementById('status').textContent);
  }
  console.log('RESULT ' + JSON.stringify({shown: shown, status: st1, after: st2}));
  await browser.close();
})().catch(e => { console.log('ERROR ' + e); process.exit(1); });
"""


def node_ok():
    if not shutil.which("node"):
        return False
    r = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, cwd=HERE)
    return r.returncode == 0


# 8) (sin navegador) el nombre y el icono
UAS = {"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/150.0 Safari/537.36":
       "PC Windows",
       "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15":
       "Mac",
       "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/150.0 Safari/537.36": "PC Linux",
       "Mozilla/5.0 (X11; CrOS x86_64 15000.0.0) AppleWebKit/537.36 Chrome/150.0": "Chromebook",
       "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15": "iPhone"}
for ua, want in UAS.items():
    assert camui._phonecam_device_label(ua) == want, (ua, camui._phonecam_device_label(ua))
assert camui._phone_icon("PC Windows") == "💻" and camui._phone_icon("Mac") == "💻"
assert camui._phone_icon("Chromebook #2") == "💻" and camui._phone_icon("iPhone") == "📱"
assert camui._phone_icon("Pcholo") == "📱" and camui._phone_icon("Macarena") == "📱"
if shutil.which("node"):
    js = camui._PHONECAM_DEVICE_JS + r"""
    const out = {};
    for (const [ua, mtp] of JSON.parse(process.argv[1])) {
      Object.defineProperty(globalThis, 'navigator', {value: {userAgent: ua, maxTouchPoints: mtp},
                                                      configurable: true, writable: true});
      camuiDeviceLabel(x => { out[ua + '|' + mtp] = x; });
    }
    console.log(JSON.stringify(out));
    """
    cases = [[ua, 0] for ua in UAS] + [[list(UAS)[1], 5]]
    r = subprocess.run(["node", "-e", js, json.dumps(cases)], capture_output=True, text=True)
    got = json.loads(r.stdout)
    for ua, want in UAS.items():
        assert got[ua + "|0"] == want, (ua, got[ua + "|0"])
    assert got[list(UAS)[1] + "|5"] == "iPad"          # (un iPad que se hace pasar por Mac)
print("8) el nombre de un ordenador: «PC Windows», «Mac», «PC Linux», «Chromebook» (en la página y "
      "en cam-ui); en el mosaico, con «💻» OK")

if not node_ok():
    print("(sin node + playwright: no se prueba la página en un navegador)")
    print("TODO OK ui_screen_share_page")
    sys.exit(0)

WAV = os.path.join(HOME, "tono.wav")
with wave.open(WAV, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(48000)
    t = np.arange(48000 * 30) / 48000.0
    w.writeframes((0.5 * np.sin(2 * np.pi * 1000 * t) * 32767).astype("<i2").tobytes())

s_ = socket.socket()
s_.bind(("127.0.0.1", 0))
PORT = s_.getsockname()[1]
s_.close()
hub = camui.PhoneCamHub(deque(), deque())
ok, err = hub.start(port=PORT)
assert ok, err


def run(mode):
    """Lanza el navegador; mientras, mira cada 50 ms qué fotograma tiene cam-ui de esa sesión."""
    sid = hub.new_session("Prueba " + mode)
    url = "https://127.0.0.1:{0}/cam?t={1}&sid={2}".format(PORT, hub.token, sid)
    seen = []
    done = threading.Event()

    def watch():
        while not done.is_set():
            r = hub.latest(sid)
            if r is not None and r[0] is not None:
                seen.append((time.time(), r[1]))
            time.sleep(0.05)
    th = threading.Thread(target=watch, daemon=True)
    th.start()
    try:
        r = subprocess.run(["node", "-e", NODE_JS, url, WAV, mode], capture_output=True, text=True,
                           timeout=120, cwd=HERE)
    finally:
        done.set()
        th.join()
    lines = r.stdout.splitlines()
    res = [l for l in lines if l.startswith(("RESULT ", "ERROR "))]
    assert res and res[-1].startswith("RESULT "), (r.stdout[-2000:], r.stderr[-2000:])
    marks = dict((l.split()[1], int(l.split()[2]) / 1000.0) for l in lines if l.startswith("MARK "))
    return sid, json.loads(res[-1][7:]), marks, seen


def new_frames(seen, t0, t1):
    """Fotogramas nuevos (cambia gen) que llegaron entre t0 y t1."""
    gens = [g for t, g in seen if t0 <= t <= t1]
    return len(set(gens)) - 1 if gens else 0


try:
    sid, out, _m, _s = run("mobile")
    assert out["shown"] is False, out
    print("1) en un navegador que no sabe compartir la pantalla (los de los móviles), no sale el botón;")

    sid, out, m, seen = run("screen")
    assert out["shown"] is True
    a = new_frames(seen, m["start"] + 1.0, m["tapada"])
    b = new_frames(seen, m["tapada"] + 0.5, m["fin"])
    jpeg = hub.latest(sid)[0]
    size = Image.open(io.BytesIO(jpeg)).size
    f = hub.audio_feed(sid)
    print("   pantalla: {0} fotogramas en 3,5 s; tapada: {1} en 4 s; tamaño {2}; arriba: «{3}»".format(
        a, b, size, out["status"]))
    assert "Compartiendo la pantalla" in out["status"] and "🔊" in out["status"], out
    assert f is not None and f.rate in (44100, 48000), f
    assert size == (1280, 720), size
    assert a >= 20, a
    print("   en un ordenador sí sale «Compartir la pantalla» OK")
    print("2) se toca: llegan los fotogramas de la pantalla (a su tamaño, {0}x{1}) y su sonido; arriba "
          "«Compartiendo la pantalla…» y «🔊» OK".format(*size))
    assert b >= 20, ("con la página tapada se pararon los fotogramas", b)
    assert "Detenido" in out["after"], out
    sid_c, out_c, m_c, seen_c = run("cam")
    a_c = new_frames(seen_c, m_c["start"] + 1.0, m_c["tapada"])
    b_c = new_frames(seen_c, m_c["tapada"] + 1.0, m_c["fin"])
    print("   (con la cámara: {0} y, tapada, {1})".format(a_c, b_c))
    assert a_c >= 20 and b_c <= 2, (a_c, b_c)
    print("3) con la página tapada (temporizadores parados) siguen llegando ({0} en 4 s); con la "
          "cámara se paran ({1}): la prueba prueba algo OK".format(b, b_c))

    sid, out, m, seen = run("noaudio")
    f = hub.audio_feed(sid)
    assert "🎤" in out["status"], out
    y = f.read(f.last - 2.4, 2 * 48000, 48000)
    sp = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    hz = np.argmax(sp) * 48000.0 / len(y)
    assert abs(hz - 1000) < 5 and np.abs(y).max() > 0.3, (hz, np.abs(y).max())
    sid10, out10, m10, seen10 = run("noaudioopt")
    assert "Compartiendo la pantalla" in out10["status"] and "🎤" in out10["status"], out10
    assert new_frames(seen10, m10["start"] + 1.0, m10["tapada"]) >= 20
    print("10) un navegador que no admite pedir el sonido de la pantalla: se comparte sin él, con el "
          "micro («{0}») OK".format(out10["status"]))
    print("4) sin «compartir el audio», va el micro: «{0}», tono de {1:.0f} Hz OK".format(
        out["status"], hz))

    sid, out, m, seen = run("static")
    b = new_frames(seen, m["start"] + 1.5, m["fin"])
    gap = max(t2 - t1 for (t1, g1), (t2, g2) in zip(seen, seen[1:]) if g2 != g1) if seen else 99
    last_new = max(t for (t, g), (t0_, g0) in zip(seen[1:], seen) if g != g0)
    print("   pantalla quieta: {0} repeticiones en {1:.1f} s".format(b, m["fin"] - m["start"] - 1.5))
    assert 5 <= b <= 12, b
    assert m["fin"] - last_new < 1.6, "dejó de repetir"
    assert hub.latest(sid)[2] > time.time() - 30
    print("5) una pantalla quieta: se repite el último fotograma una vez por segundo ({0} en 7,5 s), "
          "también tapada; cam-ui no la da por caída OK".format(b))

    sid, out, m, seen = run("nomstp")
    a = new_frames(seen, m["start"] + 1.0, m["tapada"])
    b = new_frames(seen, m["tapada"] + 0.5, m["fin"])
    print("   sin MediaStreamTrackProcessor: {0} fotogramas; tapada, {1}".format(a, b))
    assert a >= 20 and b >= 20, (a, b)
    print("6) en un navegador sin MediaStreamTrackProcessor, igual (del <video>), también tapada OK")
    print("7) «Dejar de compartir» del navegador: la página se detiene OK")

    hub.password = "clave-de-prueba"
    before = set(hub._sessions)
    r = subprocess.run(["node", "-e", NODE_JS, "https://127.0.0.1:{0}/add".format(PORT), WAV, "add"],
                       capture_output=True, text=True, timeout=120, cwd=HERE)
    res = [l for l in r.stdout.splitlines() if l.startswith(("RESULT ", "ERROR "))]
    assert res and res[-1].startswith("RESULT "), (r.stdout[-2000:], r.stderr[-2000:])
    out = json.loads(res[-1][7:])
    assert out["pw"] is True and out["gum"] == 0, out
    assert "/cam?" in out["url"] and "Compartiendo la pantalla" in out["status"], out
    new = [hub._sessions[k] for k in set(hub._sessions) - before]
    assert len(new) == 1 and new[0]["name"] == "PC Linux", [x["name"] for x in new]
    sid9 = [k for k in set(hub._sessions) - before][0]
    assert hub.latest(sid9)[0] is not None
    print("9) desde «/add» en un ordenador: de primeras la contraseña («{0}»), sin pedir la cámara; "
          "con ella, a la página de la cámara y a compartir la pantalla, como «{1}» OK".format(
              out["st0"], new[0]["name"]))
finally:
    hub.stop()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_screen_share_page")
