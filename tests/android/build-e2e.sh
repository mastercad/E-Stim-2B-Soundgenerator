#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
mkdir -p build/android-e2e
overlay=$(mktemp -d "$PWD/build/android-e2e/source.XXXXXX")
trap 'rm -rf -- "$overlay"' EXIT
cp -R assets core packaging p4a_recipes presets ui "$overlay/"
cp main.py "$overlay/application.py"
cp tests/android/scenario.py "$overlay/main.py"

export APP_SOURCE_DIR="$overlay"
export APP_ANDROID_ARCHS="${E2E_ARCHS:-x86_64,x86}"
export APP_PACKAGE_NAME=estim2bsoundgene2e
export BUILDOZER_BIN_DIR="$PWD/build/android-e2e/apk"
python -m buildozer android debug
