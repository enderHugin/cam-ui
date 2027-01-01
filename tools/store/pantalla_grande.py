# pantalla_grande.py
"""(probar.ps1) El Windows de GitHub arranca con una pantalla de 1024x768: la mayor que deje, hasta 1920x1080."""
import ctypes
from ctypes import wintypes as w


class DEVMODE(ctypes.Structure):
    _fields_ = [("nombre", w.WCHAR * 32), ("a", w.WORD * 2), ("dmSize", w.WORD), ("b", w.WORD), ("dmFields", w.DWORD),
                ("c", w.BYTE * 16), ("d", ctypes.c_short * 5), ("forma", w.WCHAR * 32), ("e", w.WORD), ("bits", w.DWORD),
                ("ancho", w.DWORD), ("alto", w.DWORD), ("f", w.DWORD), ("hz", w.DWORD), ("g", w.DWORD * 8)]


assert ctypes.sizeof(DEVMODE) == 220
u, modos, i = ctypes.windll.user32, [], 0
while True:
    m = DEVMODE()
    m.dmSize = 220
    if not u.EnumDisplaySettingsW(None, i, ctypes.byref(m)):
        break
    modos.append(m)
    i += 1
vale = [m for m in modos if m.ancho <= 1920 and m.alto <= 1080]
print("  pantallas posibles:", sorted({(m.ancho, m.alto) for m in modos}))
m = max(vale, key=lambda m: (m.ancho * m.alto, m.bits))
m.dmFields = 0x80000 | 0x100000                                  # ancho y alto
print("  se pone", (m.ancho, m.alto), "->", u.ChangeDisplaySettingsW(ctypes.byref(m), 0))
