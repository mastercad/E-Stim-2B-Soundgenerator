#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME to the Android SDK directory}"
export ANDROID_AVD_HOME="${ANDROID_AVD_HOME:-${RUNNER_TEMP:-$PWD/build/android-e2e}/avds}"
mkdir -p "$ANDROID_AVD_HOME"
api=${1:?API required}
image=${2:?System image required}
target=${3:?Image target required}
arch=${4:?ABI required}
export ANDROID_SERIAL="emulator-${E2E_PORT:-5556}"
export E2E_RESULTS="${E2E_RESULTS:-build/android-e2e/results-$image}"
mkdir -p "$E2E_RESULTS"
tools="${E2E_SDK_TOOLS:-$sdk/cmdline-tools/latest/bin}"
adb=("$sdk/platform-tools/adb" -s "$ANDROID_SERIAL")
package="system-images;android-$image;$target;$arch"
name="estim_e2e_${image//./_}_$arch"

install_sdk_package() {
    local package=$1
    local attempt log
    for attempt in 1 2 3; do
        log="$E2E_RESULTS/sdk-${package//;/_}-attempt-$attempt.log"
        if "$tools/sdkmanager" --sdk_root="$sdk" "$package" 2>&1 | tee "$log"; then
            return 0
        fi
        if (( attempt == 3 )) || ! tail -c 65536 "$log" | grep -Ei 'Error reading Zip|Failed to download|timed out|connection reset|unexpected end|HTTP (502|503|504)' >/dev/null; then
            return 1
        fi
        echo "Retrying the Android SDK download for $package."
        sleep "$((attempt * 5))"
    done
}

if [[ "${E2E_INSTALL_EMULATOR:-}" == true ]]; then
    install_sdk_package platform-tools
    install_sdk_package emulator
fi
if "${adb[@]}" get-state >/dev/null 2>&1; then
    echo "$ANDROID_SERIAL is already in use" >&2
    exit 1
fi
if [[ ! -f "$sdk/system-images/android-$image/$target/$arch/package.xml" ]]; then
    install_sdk_package "$package"
fi
if ! "$sdk/emulator/emulator" -list-avds | grep -Fxq "$name"; then
    "$tools/avdmanager" create avd --name "$name" --package "$package" \
        --device pixel_6 --path "$ANDROID_AVD_HOME/$name.avd" <<<no
fi
if ! grep -Fxq "target=android-$image" "$ANDROID_AVD_HOME/$name.ini"; then
    echo "AVD $name must target android-$image. Check the Android SDK Command-Line Tools." >&2
    exit 1
fi
memory=2048
if (( api >= 36 )); then memory=4096; fi
"$sdk/emulator/emulator" -avd "$name" -port "${ANDROID_SERIAL#emulator-}" \
    -read-only -no-window -no-snapshot -no-boot-anim -no-audio -gpu swiftshader -cores 2 \
    -memory "$memory" -partition-size 2048 -skin 1080x2400 > "$E2E_RESULTS/emulator.log" 2>&1 &
emulator_pid=$!
cleanup() {
    timeout 10 "${adb[@]}" emu kill >/dev/null 2>&1 || kill "$emulator_pid" 2>/dev/null || true
    wait "$emulator_pid" 2>/dev/null || true
}
trap cleanup EXIT
deadline=$((SECONDS + 600))
while (( SECONDS < deadline )); do
    if [[ $(timeout 3 "${adb[@]}" shell getprop sys.boot_completed 2>/dev/null) == 1 ]]; then
        # A newly booted image can report completion while FallbackHome is still active.
        home=$(timeout 10 "${adb[@]}" shell am start -W -a android.intent.action.MAIN \
            -c android.intent.category.HOME 2>&1 || true)
        if [[ "$home" != *"Status: ok"* || "$home" == *FallbackHome* ]]; then
            sleep 2
            continue
        fi
        actual_api=$("${adb[@]}" shell getprop ro.build.version.sdk | tr -d '\r')
        actual_arch=$("${adb[@]}" shell getprop ro.product.cpu.abi | tr -d '\r')
        [[ "$actual_api" == "$api" && "$actual_arch" == "$arch" ]]
        if [[ "$target" == google_apis_ps16k ]]; then
            [[ $("${adb[@]}" shell getconf PAGE_SIZE | tr -d '\r') == 16384 ]]
            "${adb[@]}" root
            timeout 30 "${adb[@]}" wait-for-device
            "${adb[@]}" shell setprop bionic.linker.16kb.app_compat.enabled fatal
            "${adb[@]}" shell setprop pm.16kb.app_compat.disabled true
        fi
        bash tests/android/run-e2e.sh
        exit
    fi
    kill -0 "$emulator_pid" || break
    sleep 2
done
tail -80 "$E2E_RESULTS/emulator.log"
echo "Android $image did not boot in time" >&2
exit 1
