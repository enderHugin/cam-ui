#!/usr/bin/env bash
# construir.sh
# La cámara virtual de cam-ui, en 64 y 32 bits (un programa de 32 bits solo puede abrir la de 32).
#   bash windows/camara/construir.sh carpeta      necesita g++-mingw-w64
#   python3 windows/camara/empaquetar.py          la construye y deja camara.zip en la raíz, con su huella en camui.py
set -euo pipefail
O="$(realpath -m "${1:-.}")"; mkdir -p "$O"; cd "$(dirname "$0")"
for b in 64 32; do
  a=x86_64; x=; [ $b = 32 ] && { a=i686; x="-Wl,--enable-stdcall-fixup"; }
  $a-w64-mingw32-g++ -shared -O2 -s -Wall -Wno-unused-variable -fno-exceptions -fno-rtti -fno-threadsafe-statics -D_WIN32_WINNT=0x0601 -DWINVER=0x0601 \
    camara.cpp camara.def -o "$O/cam-ui-camara$b.dll" -static -static-libgcc -static-libstdc++ $x -Wl,--no-insert-timestamp,--disable-auto-image-base \
    -lstrmiids -lole32 -loleaut32 -luuid -ladvapi32 -lwinmm
  # (y el programa que la prueba: camara.yml)
  [ -z "${PRUEBA:-}" ] || $a-w64-mingw32-g++ -O2 -s prueba.cpp -o "$O/prueba$b.exe" -static -lstrmiids -lole32 -loleaut32 -luuid
  ls -l "$O/cam-ui-camara$b.dll"
done
