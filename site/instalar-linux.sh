#!/usr/bin/env bash
# instalar-linux.sh
# ---------------------------------------------------------------------------------------------
# cam-ui para Linux (Debian, Ubuntu, Mint...). En una terminal:
#     wget -qO- https://enderhugin.github.io/cam-ui/instalar-linux.sh | bash
# 1) Pone lo que hace falta del propio sistema, con apt (pide tu contraseña una vez): ffmpeg (lee
#    las cámaras y el micro, y graba) y python3-tk (las ventanas). Si ya están, no toca nada.
# 2) Instala cam-ui para tu usuario con el instalador de siempre (cam-ui-instalar.sh), pero con el
#    Python de tu sistema: el que trae su propio instalador no tiene buenas fuentes en Linux.
# Volver a ejecutarlo actualiza cam-ui sin tocar tus ajustes.
# ---------------------------------------------------------------------------------------------
set -euo pipefail
BASE="${CAMUI_BASE_URL:-https://enderhugin.github.io/cam-ui}"
BASE="${BASE%/}"
PY="${CAMUI_PYTHON:-/usr/bin/python3}"

printf '\n\033[33m  cam-ui para Linux\033[0m\n'
[ "$(uname -s)" = Linux ] || { echo "  Este instalador es para Linux."; exit 1; }

need=()
command -v ffmpeg >/dev/null 2>&1 || need+=(ffmpeg)
if ! [ -x "$PY" ] || ! "$PY" -c "import tkinter; tkinter.Tcl()" >/dev/null 2>&1; then
  need+=(python3 python3-tk)
fi
if [ "${#need[@]}" -gt 0 ]; then
  echo "  Hace falta instalar del sistema: ${need[*]}"
  if ! command -v apt-get >/dev/null 2>&1; then
    echo "  Instálalos con el gestor de paquetes de tu sistema y vuelve a ejecutar esto."
    exit 1
  fi
  CMD="apt-get update -qq || true; DEBIAN_FRONTEND=noninteractive apt-get install -y ${need[*]}"
  TTY=/dev/stdin; { : < /dev/tty; } 2>/dev/null && TTY=/dev/tty   # con "wget ... | bash", la terminal
  if [ "$(id -u)" = 0 ]; then
    sh -c "$CMD"
  elif command -v sudo >/dev/null 2>&1 && { sudo -n true 2>/dev/null || id -nG | grep -qw -e sudo -e admin -e wheel; }; then
    echo "  (pide tu contraseña)"
    sudo sh -c "$CMD" < "$TTY"
  else
    echo "  Tu usuario no es administrador: escribe la contraseña de root."
    su -c "$CMD" < "$TTY"
  fi
fi
command -v ffmpeg >/dev/null 2>&1 || { echo "  No se pudo instalar ffmpeg."; exit 1; }
"$PY" -c "import tkinter; tkinter.Tcl()" >/dev/null 2>&1 || { echo "  No se pudo instalar python3-tk."; exit 1; }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
if command -v curl >/dev/null 2>&1; then
  curl -fsSL --retry 2 -o "$T/instalar.sh" "$BASE/dl/cam-ui-instalar.sh"
else
  wget -q -O "$T/instalar.sh" "$BASE/dl/cam-ui-instalar.sh"
fi
# qué versión se va a instalar
"$PY" - "$BASE" <<'PYV' 2>/dev/null || true
import json, sys, urllib.request
j = json.load(urllib.request.urlopen(sys.argv[1] + "/dl/update.json", timeout=10))
print("  cam-ui pack {0} ({1})".format(j["pack"], j["version"]))
PYV
CAMUI_PYTHON="$PY" CAMUI_BASE_URL="$BASE" bash "$T/instalar.sh"
