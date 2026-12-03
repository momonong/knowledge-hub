#!/usr/bin/env bash
set -euo pipefail

android_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
sdk_dir=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk_dir:?Set ANDROID_HOME to the Android SDK}"
: "${JAVA_HOME:?Set JAVA_HOME to JDK 17}"
: "${KNOWLEDGE_HUB_MVP_SIGNING_DIR:?Set KNOWLEDGE_HUB_MVP_SIGNING_DIR to the private trial signing directory}"

tools_dir="$sdk_dir/build-tools/37.0.0"
keystore="$KNOWLEDGE_HUB_MVP_SIGNING_DIR/mvp.p12"
password_file="$KNOWLEDGE_HUB_MVP_SIGNING_DIR/mvp-password"
for required in "$keystore" "$password_file"; do
    if [[ ! -r "$required" ]]; then
        printf 'Missing trial signing file: %s\n' "$required" >&2
        exit 1
    fi
done

export PATH="$JAVA_HOME/bin:$PATH"
gradle=${KNOWLEDGE_HUB_GRADLE:-"$android_dir/gradlew"}
"$gradle" -p "$android_dir" assembleMvp "$@"

unsigned=$(python3 - "$android_dir/build/outputs/apk/mvp/output-metadata.json" <<'PY'
import json
import sys
from pathlib import Path

metadata = Path(sys.argv[1])
build = json.loads(metadata.read_text())
output, = build["elements"]
filename = Path(output["outputFile"])
apk = metadata.parent / filename
if (build["applicationId"] != "com.momonong.knowledgehub.preview"
        or filename != Path(filename.name) or not apk.is_file()):
    raise SystemExit("Gradle metadata does not name the trial APK.")
print(apk)
PY
)

staging=$(mktemp -d "$android_dir/build/.mvp-sign.XXXXXXXX")
trap 'rm -rf "$staging"' EXIT
"$tools_dir/aapt2" dump badging "$unsigned" > "$staging/badging.txt"
if ! grep -q "^package: name='com\.momonong\.knowledgehub\.preview' " "$staging/badging.txt"; then
    printf 'Trial APK rejected: package identity does not match.\n' >&2
    exit 1
fi
"$tools_dir/zipalign" -P 16 -f 4 "$unsigned" "$staging/aligned.apk"
"$tools_dir/apksigner" sign --ks "$keystore" --ks-key-alias knowledge-hub-mvp \
    --ks-pass "file:$password_file" --out "$staging/knowledge-hub-mvp.apk" "$staging/aligned.apk"
"$tools_dir/apksigner" verify --verbose --print-certs "$staging/knowledge-hub-mvp.apk"
"$tools_dir/zipalign" -c -P 16 4 "$staging/knowledge-hub-mvp.apk"
mv "$staging/knowledge-hub-mvp.apk" "$android_dir/build/knowledge-hub-mvp.apk"
printf '%s\n' "$android_dir/build/knowledge-hub-mvp.apk"
