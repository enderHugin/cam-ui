# prueba_pagina.py
"""(probar.ps1) La página que abren los móviles, en el cam-ui del paquete."""
import ssl
import urllib.request

ctx = ssl.create_default_context()
ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
with urllib.request.urlopen("https://127.0.0.1:8555/add", timeout=15, context=ctx) as r:
    t = r.read().decode("utf-8", "replace")
print("  ", r.status, len(t), "bytes;", "cam-ui" in t)
assert r.status == 200 and "cam-ui" in t
