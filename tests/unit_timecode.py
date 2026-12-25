# unit_timecode.py
"""El timecode de la claqueta (pack 82, idea de Jaime Luis Olguín Mesina): cada octava, una aguja de reloj.

1) lo que suena en la página es, muestra a muestra, lo que calcula cam-ui (con node, a 44100 y a 48000 Hz);
2) en cualquier momento, con lo oído en un tercio de segundo, se sabe por dónde va: por las cuentas, sin buscar;
   con eco, alguien hablando y un altavoz que distorsiona;
3) las agujas se corrigen: la rápida dice la fracción de segundo; la de en medio, el segundo, y la lenta, la
   vuelta de 32 s; juntas, los 17 minutos enteros, sin repetirse;
4) con voz, música o ruido y sin claqueta, casi ninguna lectura sale clara, y las que salen no cuadran entre sí."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

SR = 16000


def room(y, rng):
    """Un altavoz pequeño (distorsiona, sin graves) y el eco de una habitación (0,4 s)."""
    y = np.tanh(2.0 * y + (y * 1.0) ** 2)
    n = int(0.4 * SR)
    h = (rng.random(n) < 0.05) * rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n) * 0.25 * (np.arange(n) > 60)
    h[0] = 1.0
    m = 1 << int(np.ceil(np.log2(len(y) + n)))
    f = np.fft.rfftfreq(m, 1.0 / SR)
    return np.fft.irfft(np.fft.rfft(y, m) * np.fft.rfft(h, m) * (f / (f + 400.0)) ** 2, m)[:len(y)]


def voice(n, rng):
    f = np.fft.rfftfreq(n, 1.0 / SR)
    v = np.fft.irfft(np.fft.rfft(rng.standard_normal(n)) / (1 + (f / 900.0) ** 2) * (f > 90), n)
    return v / v.std() * np.clip(0.6 + 0.5 * np.sin(2 * np.pi * 3.1 * np.arange(n) / SR + rng.uniform(0, 6)), 0, None)


# 1) la página
node = shutil.which("node")
if node:
    page = camui.sync_page("abc", "PC").decode("utf-8")
    a = page.index("var tuneBuf")
    js = ("var CODE=" + json.dumps("".join(map(str, camui.SYNC_CODE[:camui.SYNC_MAX_BITS]))) + ";var BIT=" +
          repr(camui.SYNC_BIT_S) + ";var ctx={createBuffer:function(c,n,r){var d=new Float32Array(n);"
          "return {getChannelData:function(){return d}}}};" + page[a:page.index("go.onclick", a)] +
          "var R=+process.argv[1];var t=Date.now();var x=tune(R).getChannelData(0);console.log(Date.now()-t);"
          "require('fs').writeFileSync(process.argv[2],Buffer.from(x.buffer));")
    tmp = os.path.join(tempfile.mkdtemp(prefix="camui_tc_"), "tune.f32")
    for rate in (44100, 48000):
        p = subprocess.run([node, "-e", js, "--", str(rate), tmp], capture_output=True, text=True, timeout=120)
        assert p.returncode == 0, p.stderr[-500:]
        x = np.fromfile(tmp, "<f4")
        y = camui.sync_sound(np.arange(len(x)) / float(rate))
        worst = float(np.abs(x - y)[:-2].max())
        assert worst < 2e-5 and abs(len(x) / float(rate) - camui.SYNC_MAX_BITS * camui.SYNC_BIT_S) < 0.001, worst
        assert np.abs(x).max() <= 1.0
    print("1) la página y el PC, la misma onda muestra a muestra (se llevan {0:.0e} como mucho; la página tarda {1} ms "
          "en hacerla) OK".format(worst, p.stdout.strip()))

# 2) y 3) un vistazo cualquiera
for vol, least in ((0.06, 0.93), (0.3, 0.8)):
    rng = np.random.default_rng(5)
    good, errs = 0, []
    N = 120
    top = camui.SYNC_MAX_BITS * camui.SYNC_BIT_S
    for _ in range(N):
        at = rng.uniform(1.2, top - 0.2)
        n = int(1.0 * SR)
        x = room(camui.sync_sound(at - 1.0 + np.arange(n) / float(SR)), rng)
        x = x / x.std() * 0.3 + vol * voice(n, rng)
        x = x[-int(0.36 * SR):].astype(np.float32)             # solo se le da esto: un tercio de segundo
        s, h, q = camui.clock_read(x, SR, (len(x) - int(round(0.12 * SR))) / float(SR))[-1]
        e = (h + (len(x) - 1) / float(SR) - s) - (at - 1.0 / SR)
        if abs(e) < 0.03:
            good += 1
            errs.append(e * 1000)
    assert good >= least * N, (vol, good)
    assert abs(np.median(errs)) < 4 and np.percentile(np.abs(errs), 90) < 12, errs
    print("2) oyendo un tercio de segundo en cualquier momento, voz al {0:.0f} %: la hora entera bien {1} de {2} "
          "veces, a {3:.1f} ms OK".format(vol * 100 / 0.3, good, N, float(np.median(np.abs(errs)))))
T = camui.CLOCK_HANDS[0]
for t in (3.21, 35.21, 515.21, 1020.9):                       # (más allá de lo que dura hoy la claqueta)
    x = sum(np.sin(2 * np.pi * camui.clock_turns(t - 0.36 + np.arange(5760) / float(SR), h)) for h in range(3)) / 3
    s, h, q = camui.clock_read(x.astype(np.float32), SR, 0.24)[-1]
    assert abs(h + 0.36 - s - t) < 0.01 and q > 0.5, (t, s, h, q)
print("3) las tres agujas juntas dicen la hora entre 0 y {0:.0f} s sin repetirse OK".format(T))

# 4) sin claqueta
rng = np.random.default_rng(6)
n = 40 * SR
t = np.arange(n) / float(SR)
music = 0.2 * np.sin(2 * np.pi * 440 * 2 ** (np.floor(t * 4) * 5 % 13 / 12.0) * t)
for name, x in (("voz", 0.3 * voice(n, rng)), ("voz y música", 0.2 * voice(n, rng) + music), ("ruido", 0.1 * rng.standard_normal(n))):
    x = (x + 0.01 * rng.standard_normal(n)).astype(np.float32)
    R = camui.clock_read(x, SR, 0.2)
    clear = [r for r in R if r[2] > 0.12]
    assert len(clear) < 0.1 * len(R), (name, len(clear), len(R))
    assert camui.sync_sound_lag(0.0, x, SR) is None, name
print("4) con voz, música o ruido y sin claqueta, no se inventa ninguna OK")
print("TODO OK unit_timecode")
