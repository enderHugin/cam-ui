#!/usr/bin/env bash
# construir.sh
# UxPlay para el cam-ui de Windows: lo compila y lo empaqueta con lo justo para funcionar en un Windows limpio.
# Se ejecuta en MSYS2 (UCRT64); lo hace GitHub: .github/workflows/uxplay-windows.yml
#   bash windows/uxplay/construir.sh carpeta-de-salida
#
# De GStreamer solo van las piezas que se usan, y de FFmpeg, uno propio con tres decodificadores (H.264, AAC y
# ALAC): el completo de MSYS2 son unos 200 MB con todo lo que arrastra.
set -euo pipefail
UXPLAY=026f9ba            # https://github.com/FDH2/UxPlay (1.74 y arreglos): se anuncia en la red sin Bonjour
AQUI="$(cd "$(dirname "$0")" && pwd)"
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"
P=/ucrt64
W="$(mktemp -d)"
cd "$W"

echo "== UxPlay $UXPLAY"
git clone -q https://github.com/FDH2/UxPlay.git fuente      # («UxPlay» y «uxplay» son la misma carpeta en Windows)
cd fuente
git checkout -q "$UXPLAY"
git archive --format=tar.gz --prefix=UxPlay/ -o "$W/uxplay-fuente.tar.gz" HEAD
sed 's/\r$//' "$AQUI/cam-ui.patch" | git apply --ignore-whitespace -
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DNO_MARCH_NATIVE=ON > cmake.log || { cat cmake.log; exit 1; }
grep -i "service discovery\|march" cmake.log
ninja -C build uxplay | tail -2
cd ..

FFV="$(pacman -Q mingw-w64-ucrt-x86_64-ffmpeg | sed 's/.* //; s/-[0-9]*$//')"
echo "== FFmpeg $FFV, solo H.264, AAC y ALAC"
curl -fsSL -o ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-$FFV.tar.xz"
tar xf ffmpeg.tar.xz
cd "ffmpeg-$FFV"
# (los mismos números de versión que los de MSYS2: su gst-libav los carga tal cual)
./configure --prefix="$W/ff" --enable-shared --disable-static --disable-everything --disable-autodetect \
  --disable-programs --disable-doc --disable-debug --enable-decoder=h264,aac,alac --enable-parser=h264,aac \
  --arch=x86_64 --target-os=mingw32 --extra-ldflags=-static-libgcc > /dev/null
make -j"$(nproc)" > make.log 2>&1 || { tail -30 make.log; exit 1; }
make install > /dev/null
cd ..

echo "== Juntarlo"
D="$W/uxplay"
mkdir -p "$D/gst"
cp fuente/build/uxplay.exe "$D/"
cp "$P/libexec/gstreamer-1.0/gst-plugin-scanner.exe" "$D/"
for x in coreelements app playback autodetect videoparsersbad libav videoconvertscale audioconvert audioresample \
         volume level jpeg multipart tcp typefindfunctions; do
  cp "$P/lib/gstreamer-1.0/libgst$x.dll" "$D/gst/"
done
# todas las DLL que hacen falta, una detrás de otra; las de FFmpeg, las nuestras
python "$AQUI/juntar_dll.py" "$D" "$W/ff/bin" "$P/bin"
strip --strip-unneeded "$D"/*.dll "$D"/gst/*.dll "$D"/*.exe 2>/dev/null || true

mkdir -p "$D/licencias"
cp fuente/LICENSE "$D/licencias/UxPlay-GPLv3.txt"
cp uxplay-fuente.tar.gz "$D/licencias/"
cp "$AQUI/cam-ui.patch" "$AQUI/construir.sh" "$AQUI/juntar_dll.py" "$D/licencias/"
cp "ffmpeg-$FFV/COPYING.LGPLv2.1" "$D/licencias/FFmpeg-GStreamer-GLib-LGPLv2.1.txt"
{
  echo "leeme.txt"
  echo "UxPlay para el cam-ui de Windows: recibe «Duplicar pantalla» de un iPhone o un iPad."
  echo "UxPlay es libre (GPLv3): su código está en licencias/uxplay-fuente.tar.gz (https://github.com/FDH2/UxPlay,"
  echo "$UXPLAY), con los cambios de cam-ui.patch, y se construye con construir.sh."
  echo "FFmpeg $FFV (LGPL 2.1, solo tres decodificadores): https://ffmpeg.org/releases/ffmpeg-$FFV.tar.xz"
  echo "Lo demás viene de MSYS2 (https://packages.msys2.org, con el código de cada uno):"
  for f in "$D"/*.dll "$D"/gst/*.dll; do
    n="$(basename "$f")"
    [ -f "$W/ff/bin/$n" ] && continue
    for q in "$P/bin/$n" "$P/lib/gstreamer-1.0/$n"; do [ -f "$q" ] && pacman -Qo "$q" 2>/dev/null | sed 's/.* owned by /  /'; done
  done | sort -u
} > "$D/leeme.txt"
cat "$D/leeme.txt"

rm -f "$OUT/uxplay-windows.zip"
(cd "$W" && find uxplay -exec touch -d "2026-12-25 00:00:00" {} + && zip -9 -q -r -X "$OUT/uxplay-windows.zip" uxplay)
ls -la "$OUT/uxplay-windows.zip"
du -sh "$D"
sha256sum "$OUT/uxplay-windows.zip"
