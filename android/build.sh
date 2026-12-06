#!/usr/bin/env bash
# Builds iDrop.apk with the plain Android SDK tools (no Gradle, no internet needed).
set -euo pipefail
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-$HOME/Android/Sdk}"
BT="$SDK/build-tools/36.0.0"
JAR="$SDK/platforms/android-36/android.jar"
OUT=build
rm -rf "$OUT"; mkdir -p "$OUT/gen" "$OUT/classes"

echo "1/5 resources"
"$BT/aapt2" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2" link -o "$OUT/base.apk" -I "$JAR" --manifest AndroidManifest.xml --java "$OUT/gen" "$OUT/res.zip"

echo "2/5 compile"
javac --release 11 -encoding UTF-8 -Xlint:deprecation -Xlint:-options -classpath "$JAR" -d "$OUT/classes" \
      $(find src "$OUT/gen" -name '*.java')

echo "3/5 dex"
"$BT/d8" --release --min-api 29 --lib "$JAR" --output "$OUT" $(find "$OUT/classes" -name '*.class')

echo "4/5 package"
cp "$OUT/base.apk" "$OUT/unsigned.apk"
(cd "$OUT" && zip -q -j unsigned.apk classes.dex)
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "5/5 sign"
if [ ! -f idrop-release.keystore ]; then
    # First build on this computer: make your own signing key. Back up both files - app updates
    # must be signed with the same key, or phones refuse to install them over the old version.
    echo "    creating a new signing key (idrop-release.keystore + keystore.properties)"
    PASS=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")
    (umask 077; printf 'IDROP_KS_PASS=%s\n' "$PASS" > keystore.properties)
    keytool -genkeypair -keystore idrop-release.keystore -storetype PKCS12 -alias idrop -keyalg RSA \
        -keysize 3072 -validity 10000 -dname "CN=iDrop, O=iDrop" -storepass "$PASS" -keypass "$PASS" >/dev/null 2>&1
    chmod 600 idrop-release.keystore keystore.properties
fi
# shellcheck disable=SC1091
source ./keystore.properties   # sets IDROP_KS_PASS - keep this file and the keystore safe and backed up
export IDROP_KS_PASS
"$BT/apksigner" sign --ks idrop-release.keystore --ks-key-alias idrop --ks-pass env:IDROP_KS_PASS --v2-signing-enabled true --v3-signing-enabled true \
    --out iDrop.apk "$OUT/aligned.apk"
"$BT/apksigner" verify iDrop.apk
ls -la iDrop.apk
cp iDrop.apk ../iDrop.apk   # easy-to-find copy next to idrop.py
