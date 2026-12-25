"""«Sincronizar» (packs 52 y 55): la medida de la claqueta, con grabaciones de verdad (H.264 + AAC en
MKV, como las que graba cam-ui) hechas aquí con lo que vería y oiría cada cámara.

La claqueta es un código (SYNC_CODE): diez trozos por segundo, cada uno blanco con pitido o negro
en silencio. Aquí: un mosaico de 3×3 con ocho cámaras que la ven cada una solo unos 3,5 s (se les
va enseñando el móvil, que se ve pequeño y se mueve), cada una con su retraso (0,08 a 1,1 s) y sus
fps (10, 15, 20 o 30: las lentas se repiten en el mosaico), y cada fotograma recoge la luz de su
intervalo. En la imagen, además, ruido, algo que se mueve, la luz que sube y baja y una luz que
parpadea sola. El micrófono oye la claqueta solo al principio y al final (el móvil se alejó).
Se sabe exactamente cuándo llega cada cosa, y se comprueba que se mide eso, al milisegundo:

0) el código: 1023 trozos, mitad encendidos, y ningún rato se confunde con otro;
1) el sonido: dónde empieza la claqueta, aunque solo se oiga una parte;
2) las ocho cámaras: lo que llega tarde cada una (± 12 ms), con lo poco que ve cada una; la novena,
   que no la ve nunca, «no vista» (nada de inventarse un número);
3) las correcciones («Retardo ms» y «Ajuste A/V») para que todas vayan con la más lenta; sin
   sonido, solo las cámaras entre sí;
4) la página de la claqueta lleva el mismo código que se busca en la grabación;
5) en directo (SyncLive): ✓ en orden, según se les enseña el móvil;
6) (pack 58) dos cámaras que ven la claqueta flojita: solas no salen («se parece poco»), pero
   si salieron ✓ en directo se buscan donde se las vio y salen bien (± 30 ms); a una que no la vio
   nunca no se le inventa nada aunque se le dé una pista, y una pista equivocada no cuela."""
import os
import re
import sys
import json
import wave
import shutil
import tempfile
import subprocess

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

FPS = 30
W, H = 1280, 720
TW, TH = 426, 240
TILES = [((i % 3) * TW, (i // 3) * TH, TW, TH) for i in range(9)]
LABELS = ["Cam{0}".format(i + 1) for i in range(8)] + ["Lejos"]
NBITS = 430                                       # la claqueta duró 40 s (se terminó antes)
CODE = camui.SYNC_CODE[:NBITS]
BIT = camui.SYNC_BIT_S
A_LAG = 3.0                                       # el primer trozo, en el sonido de la grabación
LAT = [0.08, 0.15, 0.31, 0.47, 0.62, 0.85, 1.10, 0.20]       # lo que llega tarde cada cámara
CFPS = [30, 30, 20, 15, 10, 30, 15, 30]                      # sus fps
# lo que se ve de cada una va por detrás eso, y además (pack 81): la mitad de lo que tarda en recoger la luz y la
# mitad de lo que cada imagen se queda puesta. Una de 10 por segundo, 83 ms más; una de 30, 17
PUT = [((30 // f) + (30 // f) - 1) / 60.0 for f in CFPS]
SEEN = [a + b for a, b in zip(LAT, PUT)]
SEE = [(4 * c + 2.0, 4 * c + 5.5) for c in range(8)]         # cuándo (del código) se le enseña
HEAR = [(0.0, 12.0), (31.0, 40.0)]                           # cuándo lo oye el micrófono
TMP = tempfile.mkdtemp(prefix="camui_sync_")
F = camui._sync_on_time(CODE, BIT)


def lit_fraction(a, b):
    return (F(b) - F(a)) / (b - a)


def make(path, secs, audio=True, amp=None, noise=3, tone=False):
    rng = np.random.default_rng(11)
    bg = []
    for _ in TILES:
        b = rng.integers(50, 140, (TH, TW)).astype(np.float32)
        bg.append((b + np.roll(b, 1, 0) + np.roll(b, 1, 1)) / 3.0)
    n = int(secs * FPS)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
           "-s", "{0}x{1}".format(W, H), "-r", str(FPS), "-i", "-"]
    wav = path + ".wav"
    if audio:
        sr = 48000
        t = np.arange(int(secs * sr)) / float(sr)
        x = 0.01 * rng.standard_normal(len(t)) + 0.05 * np.sin(2 * np.pi * 200 * t)
        for s0 in np.arange(1.0, secs - 1, 2.3):               # «voz»
            i0, i1 = int(s0 * sr), int((s0 + 0.9) * sr)
            x[i0:i1] += 0.25 * np.convolve(rng.standard_normal(i1 - i0), np.ones(12) / 12.0, "same")
        rel = t - A_LAG
        near = np.zeros(len(t), bool)
        for a, b in HEAR:
            near |= (rel >= a) & (rel < b)
        if tone:                                               # el pitido de antes (pack 80)
            k = np.floor(rel / BIT).astype(int)
            on = (k >= 0) & (k < NBITS)
            on[on] = np.asarray(CODE)[k[on]] == 1
            g = np.convolve((on & near).astype(float), np.ones(144) / 144.0, "same")   # rampas de 3 ms
            x += 0.06 * g * np.sin(2 * np.pi * camui.SYNC_TONE_HZ * t)
        else:
            x += 0.06 * near * camui.sync_sound(rel, NBITS)
        pcm = (np.clip(x, -1, 1) * 32000).astype("<i2")
        with wave.open(wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
        cmd += ["-i", wav, "-c:a", "aac", "-b:a", "128k"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", path]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    held = [None] * 9                              # lo último que mandó cada cámara
    for i in range(n):
        ti = i / float(FPS)
        fr = np.zeros((H, W), np.uint8)
        for c, (x0, y0, w, h) in enumerate(TILES):
            per = FPS // CFPS[c] if c < 8 else 1
            if i % per == 0 or held[c] is None:   # una imagen nueva de esa cámara (las lentas se repiten)
                img = bg[c] * (1.0 + 0.08 * np.sin(2 * np.pi * ti / 7.0 + c))   # la luz sube y baja
                img = img + rng.normal(0, noise, (h, w))
                bx = int((i * 6 + c * 70) % (w - 60))                           # algo que se mueve
                img[150:200, bx:bx + 50] = 200
                if c == 8:                                                      # una luz que parpadea sola
                    img[20:40, 20:40] = 230 if (i // 7) % 2 else 30
                if c < 8:
                    s = ti - LAT[c] - A_LAG                                     # hora del código que ve
                    a, b = SEE[c]
                    if a - 0.5 <= s <= b + 0.5:                                 # el móvil, pequeño, se mueve
                        py = int(60 + 30 * np.sin((s - a) * 0.7))
                        px = int(150 + 25 * (s - a))
                        f = lit_fraction(s - per / float(FPS), s) if a <= s <= b else 0.0
                        img[py:py + 18, px:px + 9] = 15 + f * (225 if amp is None else amp[c])
                held[c] = np.clip(img, 0, 255).astype(np.uint8)
            fr[y0:y0 + h, x0:x0 + w] = held[c]
        p.stdin.write(fr.tobytes())
    p.stdin.close()
    assert p.wait() == 0
    if os.path.exists(wav):
        os.remove(wav)


try:
    # 0) el código
    code = camui.SYNC_CODE
    assert len(code) == 1023 and 480 <= sum(code) <= 540, (len(code), sum(code))
    assert max(len(r) for r in re.findall("0+|1+", "".join(map(str, code)))) <= 4

    def alike(cc, secs_, blur):
        """Lo que más se parece cada rato de secs_ a otro momento del código a menos de 6,5 s."""
        q = np.convolve(np.repeat(np.asarray(cc, float), 4), np.ones(blur) / blur, "same")
        n_, L = int(secs_ / BIT * 4), int(6.5 / BIT * 4)
        w = np.lib.stride_tricks.sliding_window_view(q, n_)
        w = w - w.mean(axis=1, keepdims=True)
        w = w / (np.linalg.norm(w, axis=1, keepdims=True) + 1e-9)
        return np.array([max((w[max(0, k - L):max(0, k - 5)] @ w[k]).max(initial=0),
                             (w[k + 6:k + L] @ w[k]).max(initial=0)) for k in range(0, len(w), 24)])
    reg, book = [1] * 10, []                          # la de antes: un registro de desplazamiento
    for _ in range(1023):
        book.append(reg[-1])
        reg = [reg[9] ^ reg[6]] + reg[:-1]
    n2, o2 = alike(code, 2.0, 6), alike(book, 2.0, 6)
    assert n2.max() < 0.72 and np.median(n2) < 0.55 < 0.65 < np.median(o2), (n2.max(), np.median(n2), np.median(o2))
    print("0) el código: {0} trozos, {1} encendidos; dos segundos cualesquiera se parecen a cualquier otro momento "
          "{2:.2f} de media y {3:.2f} como mucho (el de antes: {4:.2f} y {5:.2f}) OK".format(
              len(code), sum(code), np.median(n2), n2.max(), np.median(o2), o2.max()))

    secs = A_LAG + NBITS * BIT + camui.SYNC_TAIL_S + 1.0
    rec = os.path.join(TMP, "prueba.mkv")
    make(rec, secs)

    # 1) el sonido
    t0, x = camui.sync_read_audio(rec)
    a = camui.sync_audio_lag(t0, x, 16000, CODE)
    assert a is not None and abs(a[0] - A_LAG) < 0.0006, (a, A_LAG)      # (el .mkv guarda las horas al milisegundo)
    heard = sum(b - a_ for a_, b in HEAR)
    assert abs(a[1] - heard) <= 2, (a, heard)
    print("1) sonido: la claqueta empieza a {0:.5f} s (de verdad {1:.5f}); oída {2:.0f} s de {3:.0f} "
          "(desacuerdo {4:.3f} ms) OK".format(a[0], A_LAG, a[1], NBITS * BIT, a[2] * 1000))
    # 1b) con medio segundo de más o de menos, y casi sin oírse; con ruido solo, no se inventa nada
    rng1 = np.random.default_rng(4)
    for secs1, amp1 in ((1.2, 0.02), (3.0, 0.006)):
        tt = np.arange(30 * 16000) / 16000.0
        x1 = 0.02 * rng1.standard_normal(len(tt)) + 0.2 * np.sin(2 * np.pi * 300 * tt) + \
            amp1 * camui.sync_sound(tt - 4.1237, 250) * ((tt > 12) & (tt < 12 + secs1))
        a1 = camui.sync_audio_lag(0.0, x1.astype(np.float32), 16000, CODE[:250])
        assert a1 is not None and abs(a1[0] - 4.1237) < 0.0002, a1
    assert camui.sync_sound_lag(0.0, x1.astype(np.float32) * 0 + rng1.standard_normal(len(x1)).astype(np.float32), 16000, 250) is None
    old = os.path.join(TMP, "pitido.mkv")
    make(old, secs, tone=True)                     # (una página de antes, o un móvil que no puede)
    t0b, xb = camui.sync_read_audio(old)
    ab = camui.sync_audio_lag(t0b, xb, 16000, CODE)
    assert ab is not None and abs(ab[0] - A_LAG) < 0.004, ab
    print("1b) oyendo solo 1,2 s, o por debajo del ruido, también; con ruido solo, nada; y el pitido de antes "
          "sigue valiendo OK")

    # 2) las cámaras
    res = camui.analyze_sync(rec, TILES, W, H, LABELS, nbits=NBITS)
    assert res["audio"] and abs(res["audio"][0] - A_LAG) < 0.0006
    errs = []
    for c, lab in enumerate(LABELS):
        r = res["cams"][lab]
        if c == 8:
            assert r is None, (lab, r)
            continue
        assert r is not None, (lab, res["cams"])
        want = A_LAG + SEEN[c]
        e = (r[0] - want) * 1000
        errs.append(e)
        assert abs(e) <= 12.0, (lab, r, want, e)
        assert 2.0 <= r[1] <= 5.0, (lab, r)
    print("2) ocho cámaras, cada una viendo la claqueta ~3,5 s: error " + ", ".join(
        "{0:+.1f}".format(e) for e in errs) + " ms (lo que llegaban tarde: " +
        ", ".join("{0:.0f}".format(l * 1000) for l in SEEN) + " ms; a 30/20/15/10 fps); "
        "la que no la vio, sin número OK")

    # 3) correcciones
    delays = dict((l, 0) for l in LABELS)
    delays["Lejos"] = 150
    new, av, late = camui.sync_corrections(res, delays, 0)
    slow = max(SEEN) * 1000
    for c in range(8):
        assert abs(new[LABELS[c]] - (slow - SEEN[c] * 1000)) <= 20, (LABELS[c], new)
    assert abs(av - slow) <= 12 and new["Lejos"] == 150 + av, (av, new["Lejos"])
    res_ns = {"audio": None, "cams": res["cams"]}
    new3, av3, _ = camui.sync_corrections(res_ns, dict((l, 0) for l in LABELS[:8]), 40)
    assert av3 == 40 and new3["Cam7"] == 0 and abs(new3["Cam1"] - (slow - SEEN[0] * 1000)) <= 20, (new3, av3)
    print("3) correcciones: sonido +{0} ms, «Retardo» de cada una lo que le falta para ir con la más "
          "lenta; la que no se vio, igual respecto al sonido; sin sonido, solo entre cámaras "
          "OK".format(av))

    # 3c) (pack 61) las pistas de los móviles: lo suyo respecto al principal. Un móvil que oyó la
    # claqueta 40 ms ANTES que el micro principal (con +10 de lo suyo ya puesto) ha de quedar con
    # +50; uno que no la oyó, sin tocar; y sin sonido principal, respecto al vídeo
    rx = dict(res, xaudio={"📱 A": (res["audio"][0] - 0.040, 4.0, 0.001), "📱 B": None})
    new4, av4, _l4, x4 = camui.sync_corrections(rx, delays, 0, {"📱 A": 10, "📱 B": -30})
    assert (new4, av4) == (new, av) and abs(x4["📱 A"] - 50) <= 1 and "📱 B" not in x4, x4
    T = max(r[0] for l, r in res["cams"].items() if r and l in LABELS[:8])
    rx2 = {"audio": None, "cams": res["cams"], "xaudio": {"📱 A": (T - 0.120, 4.0, 0.001)}}
    new5, av5, _l5, x5 = camui.sync_corrections(rx2, dict((l, 0) for l in LABELS[:8]), 40,
                                                {"📱 A": 0})
    # tras ajustar: la claqueta en el vídeo a T + (ajuste nuevo - el de antes); en la del móvil, a
    # T - 120 + (av5 + x5 - (40 + 0)) ms: lo mismo
    assert abs((-120 + av5 + x5["📱 A"] - 40) - (av5 - 40)) <= 1, (av5, x5)
    print("3c) las pistas de los móviles: lo suyo respecto al principal (+{0} ms: oyó 40 ms antes, "
          "llevaba +10); la que no oyó, igual; sin sonido principal, respecto al vídeo ({1:+d}) "
          "OK".format(x4["📱 A"], x5["📱 A"]))

    # 3b) sin micro: las cámaras entre sí
    rec2 = os.path.join(TMP, "sin_sonido.mkv")
    make(rec2, secs, audio=False)
    res2 = camui.analyze_sync(rec2, TILES, W, H, LABELS, has_audio=True, nbits=NBITS)
    assert res2["audio"] is None
    rel = [(res2["cams"][LABELS[c]][0] - res2["cams"]["Cam1"][0] - (SEEN[c] - SEEN[0])) * 1000
           for c in range(8)]
    assert all(abs(e) <= 20 for e in rel), rel
    print("3b) sin micro: las ocho entre sí (error " + ", ".join("{0:+.1f}".format(e) for e in rel) +
          " ms) OK")

    # 4) la página de la claqueta lleva el mismo código
    page = camui.sync_page(token="abc", pcname="PC")
    m = re.search(rb'var CODE = "([01]+)";', page)
    assert m and [int(ch) for ch in m.group(1).decode()] == camui.SYNC_CODE[:camui.SYNC_MAX_BITS]
    mb = re.search(rb"var BIT = ([0-9.]+);", page)
    assert mb and float(mb.group(1)) == camui.SYNC_BIT_S, mb
    assert b"__SYNC_" not in page
    print("4) la página de la claqueta lleva el mismo código ({0} trozos) OK".format(len(m.group(1))))

    # 5) en directo (SyncLive): las imágenes de la vista previa, una a una, y cada segundo qué
    # cámaras ya han visto bastante claqueta -- ✓ en orden, según se les enseña el móvil
    PW, PH = 864, 486                                  # la vista previa (3×3 casillas de 288×162)
    ptiles = [((i % 3) * 426, (i // 3) * 240, 426, 240) for i in range(9)]
    live = camui.SyncLive(LABELS, ptiles, 1278, PW, PH)
    T0 = 1000.0                                        # hora del PC a la que empieza la claqueta
    live.t0 = T0
    LLAT = [0.4 + 0.1 * c for c in range(8)]           # en directo, lo que tarda cada casilla
    rng2 = np.random.default_rng(5)
    base = rng2.integers(40, 140, (PH, PW)).astype(np.float32)
    marks = {}
    t = T0 - 1.0
    k = 0
    while t < T0 + 36.0:
        img = base + rng2.normal(0, 2, (PH, PW))
        for c in range(8):
            x0, y0 = (c % 3) * 288, (c // 3) * 162
            s_ = t - T0 - LLAT[c]                      # hora del código que ve esa casilla
            a, b = SEE[c]
            if a - 0.3 <= s_ <= b + 0.3:
                f = lit_fraction(s_ - 1 / 30.0, s_) if a <= s_ <= b else 0.0
                px = x0 + 100 + int(6 * (s_ - a))
                img[y0 + 40:y0 + 52, px:px + 6] = 15 + 225 * f
        bx = int((k * 5) % 800)                        # algo que se mueve por todo
        img[300:330, bx:bx + 40] = 220
        g8 = np.clip(img, 0, 255).astype(np.uint8)
        live.tap(np.dstack([g8, g8, g8]), t)
        k += 1
        if k % 12 == 0:                                # cada 0,4 s
            live.check()
            for lab in live.ok:
                marks.setdefault(lab, t - T0)
        t += 1 / 30.0
    order = [LABELS[c] for c in range(8)]
    assert list(marks) == order, (marks, live.missing())
    for c in range(8):
        lab = LABELS[c]
        start = SEE[c][0] + LLAT[c]
        assert start + 1.0 <= marks[lab] <= start + 4.5, (lab, marks[lab], start)
    assert "Lejos" not in live.ok and live.missing() == ["Lejos"]
    print("5) en directo: las ocho, ✓ una tras otra según se les enseña el móvil (a los " +
          ", ".join("{0:.1f}".format(marks[LABELS[c]] - SEE[c][0] - LLAT[c]) for c in range(8)) +
          " s de empezar a verlo); «Lejos», sin ✓ OK")

    # 6) flojas: con lo visto en directo
    WEAK = {0: 16, 4: 14}                              # Cam1 (30 fps), Cam5 (10)
    rec3 = os.path.join(TMP, "flojas.mkv")
    make(rec3, secs, amp=[WEAK.get(c, 225) for c in range(8)], noise=8)
    plain = camui.analyze_sync(rec3, TILES, W, H, LABELS, nbits=NBITS)
    for c in WEAK:
        assert plain["cams"][LABELS[c]] is None, (LABELS[c], plain["cams"][LABELS[c]])
    OFF = 500.0                                        # hora del PC = hora de la grabación + OFF
    hint = dict((LABELS[c], A_LAG + SEEN[c] + OFF + 0.02) for c in range(8))   # (en directo, 20 ms off)
    hint["Lejos"] = A_LAG + 0.4 + OFF                  # una pista para la que no la vio nunca
    res3 = camui.analyze_sync(rec3, TILES, W, H, LABELS, nbits=NBITS, live=hint)
    e3 = []
    for c in WEAK:
        r = res3["cams"][LABELS[c]]
        assert r is not None and res3["info"][LABELS[c]].get("con_directo"), (LABELS[c], res3["info"])
        e3.append((r[0] - A_LAG - SEEN[c]) * 1000)
        assert abs(e3[-1]) <= 30, (LABELS[c], e3[-1])
    assert res3["cams"]["Lejos"] is None
    bad = dict(hint, Cam1=hint["Cam1"] + 0.3)          # pista equivocada (0,3 s)
    res4 = camui.analyze_sync(rec3, TILES, W, H, LABELS, nbits=NBITS, live=bad)
    assert res4["cams"]["Cam1"] is None, res4["cams"]["Cam1"]
    print("6) dos cámaras que la ven flojita: solas, no salen; con lo visto en directo, sí (error " +
          ", ".join("{0:+.1f}".format(e) for e in e3) + " ms); a la que no la vio, nada aunque se le "
          "dé pista; y una pista equivocada (0,3 s) no cuela OK")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print("TODO OK unit_sync")
