#!/usr/bin/env bash
# firmar.sh
# (en GitHub, android.yml) Si android/VERSION es más nueva que la app publicada, la construye firmada con la
# clave guardada en los secretos (CLAVE_P12, en base64, y CLAVE_PASS) y la deja en site/cam-ui-pantalla.apk.
# Escribe «nueva=si» en $GITHUB_OUTPUT si ha cambiado. Sin clave guardada no hace nada.
set -euo pipefail
cd "$(dirname "$0")/.."
FIRMA=74f4e7bd4d42405f0ce9f3c1243bb829f8e26f131d756a8ee136d32cd7950bbf     # huella del certificado de siempre
APK=site/cam-ui-pantalla.apk
BT="$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)"
hay="$("$BT/aapt2" dump badging "$APK" | sed -n "s/^package:.*versionCode='\([0-9]*\)'.*/\1/p")"
quiero="$(cut -d' ' -f2 android/VERSION)"
if [ "$quiero" -le "$hay" ]; then echo "publicada: $hay; no hay versión nueva"; exit 0; fi
if [ -z "${CLAVE_P12:-}" ] || [ -z "${CLAVE_PASS:-}" ]; then
  echo "::warning::Hay una versión nueva de la app ($quiero), pero faltan los secretos ANDROID_CLAVE_P12 y ANDROID_CLAVE_PASS"; exit 0
fi
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
printf %s "$CLAVE_P12" | base64 -d > "$T/k.p12"
CLAVE="$T/k.p12" bash android/construir.sh "$T/n.apk"
"$BT/apksigner" verify --print-certs "$T/n.apk" | grep -q "SHA-256 digest: $FIRMA" || { echo "::error::no es la clave de siempre: no se instalaría encima"; exit 1; }
cp "$T/n.apk" "$APK"; cp "$T/n.json" "${APK%.apk}.json"
echo "firmada: $quiero"
echo "nueva=si" >> "${GITHUB_OUTPUT:-/dev/null}"
