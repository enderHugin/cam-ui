"""La página de «Cámara del móvil» manda también el sonido del micro (pack 61), en un navegador de
verdad (Chromium, con Playwright de Node; si no está, se dice y no se prueba nada). Micro y cámara
de mentira de Chromium: el micro «oye» un archivo con un tono de 1 kHz.

1) se toca «Empezar»: llegan los fotogramas como siempre y, además, el sonido a /cam/audio/<sid>,
   seguido (sin huecos), a su ritmo (X-Camui-Rate) y con el tono de 1 kHz; arriba pone «🎤»; y
   tras «Cambiar cámara» sigue llegando, sin que su cuenta se descoloque (ningún salto);
2) en un navegador sin AudioWorklet (Safari viejo) igual, con el modo de antes (ScriptProcessor);
3) si no se da permiso de micro (se simula: Chromium sin ventanas no deja tocar «No permitir»), se
   sigue con la cámara sola (como antes) y arriba pone «sin
   micro»; no llega sonido."""
import os
import sys
import json
import time
import wave
import shutil
import socket
import tempfile
import subprocess
from collections import deque

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = tempfile.mkdtemp(prefix="camui_micro_")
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
  if (mode === 'noworklet') {
    await page.addInitScript(() => { delete window.AudioWorkletNode; });
  }
  if (mode === 'denied') {
    // como si se tocara «No permitir» al micro (Chromium sin ventanas no deja hacerlo de verdad):
    // pedir sonido falla como falla en un móvil; la cámara sola, sí
    await page.addInitScript(() => {
      const md = navigator.mediaDevices, real = md.getUserMedia.bind(md);
      md.getUserMedia = (c) => (c && c.audio) ?
        Promise.reject(new DOMException('Permission denied', 'NotAllowedError')) : real(c);
    });
  }
  await page.goto(url);
  await page.click('#start');
  await page.waitForTimeout(6000);
  if (mode === 'ok') {                     // «Cambiar cámara»: el sonido sigue (otro micro)
    await page.click('#flip');
    await page.waitForTimeout(5000);
  }
  const out = await page.evaluate(() => ({status: document.getElementById('status').textContent,
                                          worklet: !!window.AudioWorkletNode}));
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
    print("TODO OK ui_phone_page_audio")
    sys.exit(0)

WAV = os.path.join(HOME, "tono.wav")
with wave.open(WAV, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(48000)
    t = np.arange(48000 * 20) / 48000.0
    w.writeframes((0.5 * np.sin(2 * np.pi * 1000 * t) * 32767).astype("<i2").tobytes())

s_ = socket.socket()
s_.bind(("127.0.0.1", 0))
PORT = s_.getsockname()[1]
s_.close()
hub = camui.PhoneCamHub(deque(), deque())
ok, err = hub.start(port=PORT)
assert ok, err


def run(mode):
    sid = hub.new_session("Prueba " + mode)
    url = "https://127.0.0.1:{0}/cam?t={1}&sid={2}".format(PORT, hub.token, sid)
    r = subprocess.run(["node", "-e", NODE_JS, url, WAV, mode], capture_output=True, text=True,
                       timeout=120, cwd=HERE)
    line = [l for l in r.stdout.splitlines() if l.startswith(("RESULT ", "ERROR "))]
    assert line and line[-1].startswith("RESULT "), (r.stdout[-2000:], r.stderr[-2000:])
    return sid, json.loads(line[-1][7:])


def check_audio(sid, out, what):
    assert hub.latest(sid)[0] is not None, "no llegaron fotogramas"
    f = hub.audio_feed(sid)
    assert f is not None, "no llegó sonido ({0})".format(out)
    assert f.rate in (44100, 48000), f.rate
    assert "🎤" in out["status"], out["status"]
    # lo de los últimos 3 s (hasta 0,4 s antes del último trozo): seguido y a 1 kHz
    y = f.read(f.last - 3.4, 3 * 48000, 48000)
    lv = np.abs(y).reshape(-1, 480).max(axis=1)            # cada 10 ms
    assert lv.min() > 0.3, ("huecos", int((lv <= 0.3).sum()), lv.min())
    sp = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    hz = np.argmax(sp) * 48000.0 / len(y)
    assert abs(hz - 1000) < 5, hz
    print("   {0}: {1} Hz, tono a {2:.0f} Hz, seguido (lo menos, en 10 ms: {3:.2f}); arriba: «{4}»"
          .format(what, f.rate, hz, lv.min(), out["status"]))


try:
    sid, out = run("ok")
    assert out["worklet"]
    check_audio(sid, out, "con AudioWorklet, tras «Cambiar cámara»")
    assert hub.audio_feed(sid).jumps == 0, hub.audio_feed(sid).jumps
    print("1) al tocar «Empezar», llegan los fotogramas y también el sonido, seguido, a su ritmo, con "
          "el tono del micro; arriba pone «🎤»; y tras «Cambiar cámara» sigue, sin saltos OK")
    sid, out = run("noworklet")
    assert not out["worklet"]
    check_audio(sid, out, "sin AudioWorklet")
    print("2) en un navegador sin AudioWorklet, igual (con ScriptProcessor) OK")
    sid, out = run("denied")
    assert hub.latest(sid)[0] is not None, ("sin micro, tampoco llegó la imagen", out)
    assert hub.audio_feed(sid) is None
    assert "sin micro" in out["status"], out["status"]
    print("3) sin permiso de micro, se sigue con la cámara sola (llegan los fotogramas, no hay "
          "sonido) y arriba pone «{0}» OK".format(out["status"]))
finally:
    hub.stop()
    shutil.rmtree(HOME, ignore_errors=True)
print("TODO OK ui_phone_page_audio")
