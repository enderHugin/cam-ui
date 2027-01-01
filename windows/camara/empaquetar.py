# empaquetar.py
"""Construye la cámara (construir.sh) y la deja en camara.zip, en la raíz, que viaja con camui.py (py-installer.toml) y va en
el paquete de la tienda. Pone su huella en camui.py.    python3 windows/camara/empaquetar.py"""
import hashlib
import io
import os
import re
import subprocess
import tempfile
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(os.path.dirname(AQUI))
d = tempfile.mkdtemp()
subprocess.check_call(["bash", os.path.join(AQUI, "construir.sh"), d])
b = io.BytesIO()
with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for n in ("cam-ui-camara64.dll", "cam-ui-camara32.dll"):
        i = zipfile.ZipInfo(n, (2027, 1, 1, 0, 0, 0))             # (siempre igual: misma huella si no cambia nada)
        i.compress_type = zipfile.ZIP_DEFLATED
        with open(os.path.join(d, n), "rb") as f:
            z.writestr(i, f.read())
with open(os.path.join(RAIZ, "camara.zip"), "wb") as f:
    f.write(b.getvalue())
p = os.path.join(RAIZ, "camui.py")
with open(p, encoding="utf-8", newline="") as f:
    s = f.read()
s, k = re.subn(r'^CAMARA_SHA = ".*"$', 'CAMARA_SHA = "%s"' % hashlib.sha256(b.getvalue()).hexdigest(), s, flags=re.M)
s, m = re.subn(r"^CAMARA_SIZE = .*$", "CAMARA_SIZE = %d" % len(b.getvalue()), s, flags=re.M)
assert k == m == 1
with open(p, "w", encoding="utf-8", newline="") as f:
    f.write(s)
print("camara.zip:", len(b.getvalue()), "bytes")
