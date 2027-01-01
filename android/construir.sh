#!/usr/bin/env bash
# construir.sh
# Construye cam-ui-pantalla.apk sin Gradle. Necesita ANDROID_HOME (build-tools y platforms;android-36) y Java.
#   bash android/construir.sh salida.apk        firma: $CLAVE (almacén PKCS12) y $CLAVE_PASS; sin ellas, una de usar y tirar
#   BUNDLETOOL=bundletool.jar bash android/construir.sh salida.aab      el paquete de Google Play: el mismo programa, pero
#       sin actualizarse solo (ni los permisos para eso): eso lo hace la tienda. Deja también salida.apks (para probarlo).
# Deja también salida.json: lo que mira la app instalada para saber si hay otra (Actualizar.java). Los dos van a site/.
# Para probar (prueba_emulador.py): WEB=http://... de dónde se actualiza, y VERSION="9.9 900".
set -euo pipefail
OUT="$(realpath -m "${1:-cam-ui-pantalla.apk}")"
CLAVE="${CLAVE:+$(realpath "$CLAVE")}"
BUNDLETOOL="${BUNDLETOOL:+$(realpath "$BUNDLETOOL")}"
cd "$(dirname "$0")"
: "${ANDROID_HOME:?falta ANDROID_HOME}"
BT="$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)"
JAR="$ANDROID_HOME/platforms/android-36/android.jar"
TIENDA=false; case "$OUT" in *.aab) TIENDA=true; : "${BUNDLETOOL:?falta BUNDLETOOL (bundletool.jar)}";; esac
WEB="${WEB:-https://enderhugin.github.io/cam-ui/}"
V="${VERSION:-$(cat VERSION)}"; VN="${V%% *}"; VC="${V##* }"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
"$BT/aapt2" compile --dir res -o "$W/res.zip"
sed "s|<application |<application $(case "$WEB" in http:*) echo 'android:usesCleartextTraffic="true" ';; esac)|" AndroidManifest.xml > "$W/AndroidManifest.xml"
if $TIENDA; then # fuera todo lo de actualizarse sola
  python3 - "$W/AndroidManifest.xml" <<'PY'
import re, sys
s = open(sys.argv[1], encoding="utf-8").read()
for p in ("REQUEST_INSTALL_PACKAGES", "UPDATE_PACKAGES_WITHOUT_USER_ACTION", "RECEIVE_BOOT_COMPLETED"):
    s, k = re.subn(r'\s*<uses-permission android:name="android\.permission\.%s" />' % p, "", s)
    assert k == 1, p
s, k = re.subn(r'\s*<service android:name="\.Actualizar".*?/>', "", s, flags=re.S)
assert k == 1
s, k = re.subn(r'\s*<receiver android:name="\.Actualizar\$Resultado".*?</receiver>', "", s, flags=re.S)
assert k == 1 and "Actualizar" not in s
open(sys.argv[1], "w", encoding="utf-8").write(s)
PY
fi
mkdir "$W/web"
printf '// Web.java\npackage io.github.enderhugin.camui.pantalla;\nfinal class Web { static final String BASE = "%s"; static final boolean TIENDA = %s; }\n' "$WEB" "$TIENDA" > "$W/web/Web.java"
"$BT/aapt2" link $($TIENDA && echo --proto-format) -o "$W/a.apk" -I "$JAR" --manifest "$W/AndroidManifest.xml" --min-sdk-version 24 --target-sdk-version 36 \
  --version-code "$VC" --version-name "$VN" --java "$W/gen" "$W/res.zip"
mkdir "$W/cls"
javac -nowarn -source 8 -target 8 -bootclasspath "$JAR:$BT/core-lambda-stubs.jar" -d "$W/cls" $(find src "$W/gen" "$W/web" -name '*.java') > "$W/javac.txt" 2>&1 || { cat "$W/javac.txt"; exit 1; }
"$BT/d8" --release --min-api 24 --lib "$JAR" --output "$W" $(find "$W/cls" -name '*.class')
$TIENDA || { (cd "$W" && zip -q -j a.apk classes.dex); "$BT/zipalign" -f 4 "$W/a.apk" "$W/b.apk"; }
if [ -z "${CLAVE:-}" ]; then
  CLAVE="$W/k.p12"; CLAVE_PASS=prueba
  keytool -genkeypair -keystore "$CLAVE" -storetype PKCS12 -storepass "$CLAVE_PASS" -alias camui -keyalg RSA -keysize 2048 -validity 100 -dname CN=prueba 2>/dev/null
fi
if $TIENDA; then
  ALIAS="$(keytool -list -keystore "$CLAVE" -storetype PKCS12 -storepass "$CLAVE_PASS" 2>/dev/null | sed -n 's/^\([^,]*\),.*PrivateKeyEntry.*/\1/p' | head -1)"
  mkdir -p "$W/m/dex" "$W/m/manifest"
  (cd "$W/m" && unzip -q ../a.apk && mv AndroidManifest.xml manifest/ && cp ../classes.dex dex/ && zip -q -r -X ../base.zip .)
  rm -f "$OUT"
  java -jar "$BUNDLETOOL" build-bundle --modules="$W/base.zip" --output="$OUT"
  jarsigner -keystore "$CLAVE" -storetype PKCS12 -storepass "$CLAVE_PASS" -sigalg SHA256withRSA -digestalg SHA-256 "$OUT" "$ALIAS" > "$W/firma.txt" 2>&1 || { cat "$W/firma.txt"; exit 1; }
  java -jar "$BUNDLETOOL" validate --bundle="$OUT" > "$W/valida.txt" 2>&1 || { cat "$W/valida.txt"; exit 1; }
  rm -f "${OUT%.aab}.apks"
  java -jar "$BUNDLETOOL" build-apks --mode=universal --bundle="$OUT" --output="${OUT%.aab}.apks" --ks="$CLAVE" --ks-pass="pass:$CLAVE_PASS" \
    --ks-key-alias="$ALIAS" --aapt2="$BT/aapt2"
  echo "$OUT: $VN ($VC) para Google Play, $(stat -c %s "$OUT") bytes, sha256 $(sha256sum "$OUT" | cut -d' ' -f1)"
  exit 0
fi
"$BT/apksigner" sign --ks "$CLAVE" --ks-type PKCS12 --ks-pass "pass:$CLAVE_PASS" --out "$OUT" "$W/b.apk"
rm -f "$OUT.idsig"
printf '{"version": %d, "nombre": "%s", "sha256": "%s", "tam": %d}\n' "$VC" "$VN" "$(sha256sum "$OUT" | cut -d' ' -f1)" "$(stat -c %s "$OUT")" > "${OUT%.apk}.json"
echo "$OUT: $VN ($VC), $(stat -c %s "$OUT") bytes"
