# hacer_msix.py
"""Hace la carpeta del paquete de la Microsoft Store: Python y ffmpeg van dentro, no se baja
nada al instalar ni después. En Windows, con Python 3.12.10 (de él salen las ventanas, Tk, que el Python «embed» no trae):
    python tools/store/hacer_msix.py carpeta cam-ui.exe
Nombre, editor y autor salen de tools/store/identidad.json (los da Partner Center al reservar el nombre)."""
import compileall
import glob
import hashlib
import io
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

PY = '3.12.10'
# (con su versión: lo que se prueba es lo que se envía)
DEPS = ['numpy==2.6.0', 'pillow==13.0.0', 'cryptography==51.0.1', 'cffi==2.1.1', 'pycparser==3.13', 'qrcode==8.3.1', 'colorama==0.4.6',
        'pystray==0.19.5', 'six==1.17.0', 'certifi==2026.11.20', 'typing_extensions==4.16.0', 'winrt-runtime==4.2.1'] + [
        'winrt-Windows.%s==4!10.0.28000.3231' % n for n in ('ApplicationModel', 'Foundation', 'Foundation.Collections', 'Storage.Streams',
                                                            'Services.Store')]
# el «essentials» de gyan.dev: el mismo que pone el instalador de la web
FF = '9.1'
FF_URL = 'https://github.com/GyanD/codexffmpeg/releases/download/%s/ffmpeg-%s-essentials_build.zip' % (FF, FF)
FF_SHA = 'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd'
AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(os.path.dirname(AQUI))


def tam(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(d) for f in fs) / 1e6


def baja(url, sha=None):
    with urllib.request.urlopen(url, timeout=120) as r:
        d = r.read()
    h = hashlib.sha256(d).hexdigest()
    print('%s: %.1f MB, sha256 %s' % (url.rsplit('/', 1)[1], len(d) / 1e6, h))
    if sha and h != sha:
        raise SystemExit('no es el de siempre: ' + url)
    return zipfile.ZipFile(io.BytesIO(d))


def python(dst, lic):
    baja('https://www.python.org/ftp/python/%s/python-%s-embed-amd64.zip' % (PY, PY)).extractall(dst)
    sp = os.path.join(dst, 'Lib', 'site-packages')
    subprocess.check_call([sys.executable, '-m', 'pip', 'install', '-q', '--only-binary', ':all:', '--platform', 'win_amd64',
                           '--python-version', '3.12', '--target', sp] + DEPS)
    # Tk, del Python completo que ejecuta esto
    assert sys.version.split()[0] == PY, 'hace falta Python %s (este es %s)' % (PY, sys.version.split()[0])
    base = sys.base_prefix
    for n in ('_tkinter.pyd', 'tcl86t.dll', 'tk86t.dll', 'zlib1.dll'):
        src = os.path.join(base, 'DLLs', n)
        if os.path.isfile(src):
            shutil.copy(src, dst)
        elif n != 'zlib1.dll':
            raise SystemExit('falta ' + src)
    shutil.copytree(os.path.join(base, 'Lib', 'tkinter'), os.path.join(dst, 'Lib', 'tkinter'),
                    ignore=shutil.ignore_patterns('test', '__pycache__'))
    for n in ('tcl8.6', 'tk8.6'):
        shutil.copytree(os.path.join(base, 'tcl', n), os.path.join(dst, 'tcl', n),
                        ignore=shutil.ignore_patterns('demos', 'tzdata', 'msgs', '*.lib', '*.sh'))
    pth = [f for f in os.listdir(dst) if f.endswith('._pth')][0]
    with open(os.path.join(dst, pth), 'w') as f:
        f.write('%s.zip\n.\nLib\nLib\\site-packages\n..\\app\n' % pth[:-5])
    for r, ds, fs in os.walk(sp):
        for d in [d for d in ds if d in ('tests', 'test', '__pycache__')]:
            shutil.rmtree(os.path.join(r, d))
            ds.remove(d)
        for f in fs:
            if f.endswith(('.pyi', '.lib', '.a', '.h', '.pdb')):
                os.remove(os.path.join(r, f))
    shutil.rmtree(os.path.join(sp, 'bin'), ignore_errors=True)
    # licencias: la de cada librería, tal como viene en ella
    shutil.copy(os.path.join(dst, 'LICENSE.txt'), os.path.join(lic, 'Python.txt'))
    for n in ('tcl8.6', 'tk8.6'):
        for f in ('license.terms', 'LICENSE', 'license.txt'):
            if os.path.isfile(os.path.join(base, 'tcl', n, f)):
                shutil.copy(os.path.join(base, 'tcl', n, f), os.path.join(lic, n + '.txt'))
    faltan = []
    for d in sorted(glob.glob(os.path.join(sp, '*.dist-info'))):
        name = os.path.basename(d)[:-len('.dist-info')]
        got = [f for f in glob.glob(os.path.join(d, '**', '*'), recursive=True)
               if os.path.isfile(f) and re.search(r'licen[cs]e|copying|notice|authors', os.path.basename(f), re.I)]
        if not got:
            faltan.append(name)
        for f in got:
            out = os.path.join(lic, 'python', name, os.path.relpath(f, d).replace('licenses' + os.sep, ''))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy(f, out)
    print('librerias:', ', '.join(sorted(os.path.basename(d)[:-10] for d in glob.glob(os.path.join(sp, '*.dist-info')))))
    print('sin texto de licencia dentro:', faltan or 'ninguna')


# El paquete va sin «Duplicar pantalla» del iPhone (decidido por Jaime, 2/1/2027); la versión de la web lo tiene. Tampoco
# se menciona: los textos que van dentro salen de los de siempre, sin lo que habla de ello.
FUERA = re.compile(r'duplicar\s+pantalla|uxplay|gstreamer', re.I)


def novedades(t):
    """NOVEDADES.md sin los puntos que hablan de ello (con lo que cuelgue de ellos) ni las versiones que se queden vacías."""
    partes = re.split(r'(?m)^(?=## )', t)
    out = [partes[0]]
    for p in partes[1:]:
        cab, *pts = re.split(r'(?m)^(?=- )', p)
        quedan = []
        for x in pts:
            uno, *sub = re.split(r'(?m)^(?=  - )', x)
            if not FUERA.search(uno):
                quedan.append(uno + ''.join(s for s in sub if not FUERA.search(s)))
        if quedan or not pts:
            fin = ''.join(quedan)
            out.append(cab + fin.rstrip('\n') + '\n\n')
    return ''.join(out).rstrip('\n') + '\n'


def licencias(t):
    """LICENCIAS.md sin el apartado de lo que solo lleva la versión de la web."""
    n, t = len(re.findall(r'(?m)^## Solo en la versión de la web', t)), re.sub(r'(?ms)^## Solo en la versión de la web.*?(?=^## |\Z)', '', t)
    assert n == 1, 'LICENCIAS.md: falta su apartado'
    return t.rstrip('\n') + '\n'


def texto(f, dst, cambia):
    with open(os.path.join(RAIZ, f), encoding='utf-8') as g:
        t = cambia(g.read())
    with open(os.path.join(dst, f), 'w', encoding='utf-8', newline='\n') as g:
        g.write(t)


def repasa(out):
    """Que no se haya colado nada: ni archivos ni textos. (camui.py es el mismo de la web: ahí está apagado.)"""
    mal = []
    for r, _d, fs in os.walk(out):
        for f in fs:
            p = os.path.join(r, f)
            if re.search(r'uxplay|gstreamer|^(lib)?gst|airplay', f, re.I):
                mal.append(p)
            elif f.lower().endswith(('.md', '.txt', '.xml', '.html')) and not p.startswith(os.path.join(out, 'python')):
                with open(p, encoding='utf-8', errors='replace') as g:
                    if FUERA.search(g.read()):
                        mal.append(p + ' (texto)')
    if mal:
        raise SystemExit('esto no va en el paquete: ' + ', '.join(mal))
    print('sin «Duplicar pantalla»: ni archivos ni textos')


def programa(app, lic):
    for f in ('camui.py', 'LICENSE'):
        shutil.copy(os.path.join(RAIZ, f), app)
    texto('NOVEDADES.md', app, novedades)
    texto('LICENCIAS.md', app, licencias)
    shutil.copy(os.path.join(AQUI, 'arranca.py'), app)
    zipfile.ZipFile(os.path.join(RAIZ, 'camara.zip')).extractall(os.path.join(app, 'camara'))
    shutil.copy(os.path.join(RAIZ, 'assets', 'cam-ui.ico'), os.path.join(app, 'icon.ico'))
    with open(os.path.join(app, 'store.txt'), 'w') as f:
        f.write('Version de la Microsoft Store\n')
    shutil.copy(os.path.join(RAIZ, 'LICENSE'), os.path.join(lic, 'cam-ui.txt'))
    texto('LICENCIAS.md', lic, licencias)
    shutil.copy(os.path.join(RAIZ, 'LICENSE-jsQR'), os.path.join(lic, 'jsQR.txt'))
    with open(os.path.join(RAIZ, 'camui.py'), encoding='utf-8') as f:
        s = f.read()
    # ffmpeg
    os.makedirs(os.path.join(app, 'bin'))
    ff = baja(FF_URL, FF_SHA)
    for n in ff.namelist():
        b = n.rsplit('/', 1)[-1]
        if n.endswith('/bin/ffmpeg.exe'):
            with open(os.path.join(app, 'bin', b), 'wb') as f:
                f.write(ff.read(n))
        elif n.count('/') == 1 and b in ('LICENSE', 'README.txt'):
            with open(os.path.join(lic, 'ffmpeg-' + (b if b.endswith('.txt') else b + '.txt')), 'wb') as f:
                f.write(ff.read(n))
    return int(re.search(r'^APP_PACK = (\d+)', s, re.M).group(1))


def dibujos(dst):
    from PIL import Image
    os.makedirs(dst)
    ico = Image.open(os.path.join(RAIZ, 'assets', 'cam-ui.png')).convert('RGBA')

    def pon(nombre, w, h, k):
        im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        n = max(1, round(min(w, h) * k))
        im.alpha_composite(ico.resize((n, n), Image.LANCZOS), ((w - n) // 2, (h - n) // 2))
        im.save(os.path.join(dst, nombre))
    for e in (100, 200):
        pon('Square150x150Logo.scale-%d.png' % e, 150 * e // 100, 150 * e // 100, .62)
        pon('Square44x44Logo.scale-%d.png' % e, 44 * e // 100, 44 * e // 100, .9)
        pon('Wide310x150Logo.scale-%d.png' % e, 310 * e // 100, 150 * e // 100, .7)
        pon('StoreLogo.scale-%d.png' % e, 50 * e // 100, 50 * e // 100, 1)
    for n in (16, 24, 32, 48, 256):
        for x in ('', '_altform-unplated', '_altform-lightunplated'):
            pon('Square44x44Logo.targetsize-%d%s.png' % (n, x), n, n, 1)


def main():
    out, exe = sys.argv[1:3]
    shutil.rmtree(out, ignore_errors=True)
    app, py = os.path.join(out, 'app'), os.path.join(out, 'python')
    lic = os.path.join(app, 'licencias')
    os.makedirs(lic)
    shutil.copy(exe, os.path.join(out, 'cam-ui.exe'))
    pack = programa(app, lic)
    python(py, lic)
    for d in (os.path.join(py, 'Lib'), app):                    # ya compilado: el paquete no se puede escribir
        compileall.compile_dir(d, quiet=2, force=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    dibujos(os.path.join(out, 'Assets'))
    with open(os.path.join(AQUI, 'identidad.json'), encoding='utf-8') as f:
        ide = json.load(f)
    with open(os.path.join(AQUI, 'AppxManifest.xml'), encoding='utf-8') as f:
        m = f.read()
    for k, v in (('NOMBRE', ide['nombre']), ('EDITOR', ide['editor']), ('AUTOR', ide['autor']), ('TITULO', ide['titulo']),
                 ('VERSION', '1.%d.0.0' % pack)):
        m = m.replace('@%s@' % k, v)
    with open(os.path.join(out, 'AppxManifest.xml'), 'w', encoding='utf-8') as f:
        f.write(m)
    repasa(out)
    print('paquete 1.%d.0.0: %.0f MB sin comprimir' % (pack, tam(out)))
    for d in ('python', 'app/bin'):
        print('  %s: %.0f MB' % (d, tam(os.path.join(out, d))))


if __name__ == '__main__':
    main()
