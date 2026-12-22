#!/usr/bin/env bash
# construir.sh
# Construye cam-ui-pantalla.apk sin Gradle. Necesita ANDROID_HOME (build-tools y platforms;android-35) y Java.
#   bash android/construir.sh salida.apk        firma: $CLAVE (almacén PKCS12) y $CLAVE_PASS; sin ellas, una de usar y tirar
set -euo pipefail
OUT="$(realpath -m "${1:-cam-ui-pantalla.apk}")"
cd "$(dirname "$0")"
: "${ANDROID_HOME:?falta ANDROID_HOME}"
BT="$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)"
JAR="$ANDROID_HOME/platforms/android-35/android.jar"
VN="$(cut -d' ' -f1 VERSION)"; VC="$(cut -d' ' -f2 VERSION)"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
"$BT/aapt2" compile --dir res -o "$W/res.zip"
"$BT/aapt2" link -o "$W/a.apk" -I "$JAR" --manifest AndroidManifest.xml --min-sdk-version 24 --target-sdk-version 34 \
  --version-code "$VC" --version-name "$VN" --java "$W/gen" "$W/res.zip"
mkdir "$W/cls"
javac -nowarn -source 8 -target 8 -bootclasspath "$JAR:$BT/core-lambda-stubs.jar" -d "$W/cls" $(find src "$W/gen" -name '*.java') > "$W/javac.txt" 2>&1 || { cat "$W/javac.txt"; exit 1; }
"$BT/d8" --release --min-api 24 --lib "$JAR" --output "$W" $(find "$W/cls" -name '*.class')
(cd "$W" && zip -q -j a.apk classes.dex)
"$BT/zipalign" -f 4 "$W/a.apk" "$W/b.apk"
if [ -z "${CLAVE:-}" ]; then
  CLAVE="$W/k.p12"; CLAVE_PASS=prueba
  keytool -genkeypair -keystore "$CLAVE" -storetype PKCS12 -storepass "$CLAVE_PASS" -alias camui -keyalg RSA -keysize 2048 -validity 100 -dname CN=prueba 2>/dev/null
fi
"$BT/apksigner" sign --ks "$CLAVE" --ks-type PKCS12 --ks-pass "pass:$CLAVE_PASS" --out "$OUT" "$W/b.apk"
rm -f "$OUT.idsig"
echo "$OUT: $VN ($VC), $(stat -c %s "$OUT") bytes"
