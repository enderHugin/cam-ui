# unit_phone_resume.py
"""(pack 73) Un móvil que mandaba imagen cuando se cerró cam-ui sigue valiendo al volver a abrirlo: se añade
solo otra vez, con su nombre. No valen los de hace muchas horas, los que nunca mandaron ni los olvidados."""
import json
import os
import sys
import time
import tempfile
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import camui  # noqa: E402

T = tempfile.mkdtemp()
for n in ("PHONECAM_CERT_FILE", "PHONECAM_KEY_FILE", "PHONECAM_CA_CERT_FILE", "PHONECAM_CA_KEY_FILE"):
    setattr(camui, n, os.path.join(T, n.lower() + ".pem"))
camui.PHONECAM_DEVICES_FILE = os.path.join(T, "devices.json")


def hub():
    q = deque()
    h = camui.PhoneCamHub(q, deque())
    h.start(18990)
    return h, q


h, q = hub()
a, b = h.new_session("Pantalla de Android"), h.new_session("Nunca mandó")
assert h.feed(a, b"x") and len(q) == 1
h.stop()
assert not h.feed(a, b"x")
assert oct(os.stat(h._live_file()).st_mode)[-3:] == "600" or os.name == "nt"

h, q = hub()
assert h.latest(b) is None and h.is_screen(a)
assert h.session_name(h.new_session("Pantalla de Android")) == "Pantalla de Android"   # el nombre está libre
assert h.feed(a, b"y") and [x[0] for x in q] == ["Pantalla de Android"] and a in q[0][1]
assert h.feed(a, b"z") and len(q) == 1
h.stop()
print("1) al reabrir, el móvil que mandaba vuelve solo con su nombre; el que nunca mandó, no OK")

d = json.load(open(h._live_file()))
d[a]["t"] = time.time() - camui.PHONECAM_RESUME_S - 5
json.dump(d, open(h._live_file(), "w"))
h, q = hub()
assert not h.feed(a, b"x")
c = h.new_session("Otro")
h.feed(c, b"x")
h.stop()
h, q = hub()
h.add_device("secreto", "Otro")
h.forget_device("secreto")
assert not h.feed(c, b"x")
h.stop()
open(h._live_file(), "w").write("{roto")
h, q = hub()
h.stop()
print("2) ni los de hace muchas horas, ni al olvidar un móvil; un archivo roto no molesta OK")
print("TODO OK unit_phone_resume")
