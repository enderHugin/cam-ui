# juntar_dll.py
"""Copia junto a los programas de una carpeta todas las DLL que necesitan (y las que necesitan esas...).
Uso: python juntar_dll.py carpeta donde-buscar [donde-buscar...]   (la primera que la tenga, gana)
Lo que no esté en ninguna es de Windows."""
import os
import re
import shutil
import subprocess
import sys

dest, places = sys.argv[1], sys.argv[2:]
todo = [os.path.join(r, f) for r, _d, fs in os.walk(dest) for f in fs if f.lower().endswith((".dll", ".exe"))]
have = {os.path.basename(p).lower() for p in todo}
system = set()
while todo:
    out = subprocess.run(["objdump", "-p", todo.pop()], capture_output=True, text=True, check=True).stdout
    for name in re.findall(r"DLL Name: (\S+)", out):
        if name.lower() in have or name.lower() in system:
            continue
        src = next((os.path.join(d, name) for d in places if os.path.isfile(os.path.join(d, name))), None)
        if src is None:
            system.add(name.lower())
            continue
        have.add(name.lower())
        todo.append(shutil.copy(src, dest))
print("DLL de Windows que usa:", " ".join(sorted(system)))
