#!/usr/bin/env bash
# Build the HQ Android app with the Android SDK tools only: no Gradle, no libraries. Takes seconds.
#   android/build.sh [address] [file.apk]
# The address comes from ~/hq/board.json, and the signing key is made once in ~/hq/android. Neither is in this repo.
# Keep that key: without it an update does not install over the old app.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
HQ="${HQ_DIR:-$HOME/hq}"
SDK="${ANDROID_HOME:?set ANDROID_HOME to the Android SDK}"
newest() { ls -d "$1"/* | sort -V | tail -1; }
TOOLS="$(newest "$SDK/build-tools")" PLATFORM="$(newest "$SDK/platforms")/android.jar"
URL="${1:-https://$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["host"])' "$HQ/board.json")}"
APK="${2:-$HQ/android/hq-board.apk}"
[[ "$URL" =~ ^(https://[a-z0-9.-]+|http://127\.0\.0\.1)(:[0-9]+)?$ ]] || { echo "not an https address: $URL" >&2; exit 1; }
CLEAR=false; [[ "$URL" == http://* ]] && CLEAR=true # only a test build on this computer

KEYS="$HQ/android"; mkdir -p "$KEYS" "$(dirname "$APK")"
if [ ! -f "$KEYS/app.keystore" ]; then
  openssl rand -hex 24 > "$KEYS/password"
  keytool -genkeypair -keystore "$KEYS/app.keystore" -storepass:file "$KEYS/password" -alias hq -keyalg RSA -keysize 3072 \
    -validity 10000 -dname "CN=HQ board" 2>/dev/null
fi

OUT="$(mktemp -d)"; trap 'rm -rf "$OUT"' EXIT
sed -e "s|@URL@|$URL|" -e "s|@CLEAR@|$CLEAR|" AndroidManifest.xml > "$OUT/AndroidManifest.xml"
"$TOOLS/aapt2" compile --dir res -o "$OUT/res.zip"
"$TOOLS/aapt2" link -I "$PLATFORM" --manifest "$OUT/AndroidManifest.xml" --java "$OUT/gen" -o "$OUT/app.apk" "$OUT/res.zip" \
  --min-sdk-version 33 --target-sdk-version 36 --version-code "$(git rev-list --count HEAD)" --version-name "$(git rev-parse --short HEAD)"
mkdir "$OUT/classes"
javac -Xlint:all,-options,-classfile -Werror --release 17 -cp "$PLATFORM" -d "$OUT/classes" $(find src "$OUT/gen" -name '*.java')
"$TOOLS/d8" --release --min-api 33 --lib "$PLATFORM" --output "$OUT" $(find "$OUT/classes" -name '*.class')
(cd "$OUT" && zip -q app.apk classes.dex)
"$TOOLS/zipalign" -f 4 "$OUT/app.apk" "$OUT/aligned.apk"
"$TOOLS/apksigner" sign --ks "$KEYS/app.keystore" --ks-pass "file:$KEYS/password" --out "$APK" "$OUT/aligned.apk"
rm -f "$APK.idsig"
echo "$APK"
