#!/usr/bin/env bash
set -euo pipefail

sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME to the Android SDK directory}"
: "${E2E_APK:?Set E2E_APK to the test APK}"
: "${ANDROID_SERIAL:?Set ANDROID_SERIAL to the test emulator}"
adb=("$sdk/platform-tools/adb" -s "$ANDROID_SERIAL")
package=org.estim2b.estim2bsoundgene2e
output=${E2E_RESULTS:-build/android-e2e/results}
mkdir -p "$output"
logfile="$output/adb.log"
pid=
finish() {
    if [[ -n "$pid" ]]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    "${adb[@]}" exec-out screencap -p > "$output/final.png" || true
}
trap finish EXIT

"${adb[@]}" shell input keyevent 82
"${adb[@]}" shell settings put global window_animation_scale 0
"${adb[@]}" shell settings put global transition_animation_scale 0
deadline=$((SECONDS + 60))
until timeout 5 "${adb[@]}" shell pm path android | grep -q '^package:'; do
    if (( SECONDS >= deadline )); then
        "${adb[@]}" logcat -d -t 200 > "$logfile" || true
        echo "Android Package Manager did not become ready" >&2
        exit 1
    fi
    sleep 2
done
if "${adb[@]}" shell pm path "$package" | grep -q '^package:'; then
    "${adb[@]}" shell pm clear "$package"
fi
for attempt in 1 2 3; do
    if install_output=$("${adb[@]}" install --no-incremental --no-streaming -r "$E2E_APK" 2>&1); then
        printf '%s\n' "$install_output"
        break
    fi
    printf '%s\n' "$install_output" >&2
    if (( attempt == 3 )) || [[ "$install_output" != *"Failure calling service package: Broken pipe"* ]]; then
        "${adb[@]}" logcat -d -t 200 > "$logfile" || true
        exit 1
    fi
    sleep 5
done
"${adb[@]}" logcat -v brief -T 1 > "$logfile" &
pid=$!
for attempt in 1 2 3 4 5; do
    if start_output=$("${adb[@]}" shell am start -W -n "$package/org.kivy.android.PythonActivity" 2>&1) &&
            [[ "$start_output" == *"Status: ok"* ]]; then
        printf '%s\n' "$start_output"
        break
    fi
    printf '%s\n' "$start_output" >&2
    if (( attempt == 5 )) || [[ "$start_output" != *"Error type 3"* ]]; then
        exit 1
    fi
    sleep 3
done
tap_sent=false
back_sent=false
generator_tap_sent=false
background_sent=false
deadline=$((SECONDS + 120))
while (( SECONDS < deadline )); do
    if [[ "$tap_sent" = false ]] && grep -q 'ESTIM_E2E_WAITING_FOR_TAP' "$logfile"; then
        read -r x y < <(awk '/ESTIM_E2E_WAITING_FOR_TAP/ { print $(NF-1), $NF; exit }' "$logfile")
        # Keep the pointer down across a frame on a busy emulator.
        "${adb[@]}" shell input swipe "$x" "$y" "$x" "$y" 120
        tap_sent=true
    fi
    if [[ "$back_sent" = false ]] && grep -q 'ESTIM_E2E_WAITING_FOR_BACK' "$logfile"; then
        "${adb[@]}" shell input keyevent KEYCODE_BACK
        back_sent=true
    fi
    if [[ "$generator_tap_sent" = false ]] && grep -q 'ESTIM_E2E_WAITING_FOR_GENERATOR_TAP' "$logfile"; then
        read -r x y < <(awk '/ESTIM_E2E_WAITING_FOR_GENERATOR_TAP/ { print $(NF-1), $NF; exit }' "$logfile")
        "${adb[@]}" shell input swipe "$x" "$y" "$x" "$y" 120
        generator_tap_sent=true
    fi
    if [[ "$background_sent" = false ]] && grep -q 'ESTIM_E2E_WAITING_FOR_BACKGROUND' "$logfile"; then
        "${adb[@]}" shell input keyevent KEYCODE_HOME
        sleep 1
        "${adb[@]}" shell am start -W -n "$package/org.kivy.android.PythonActivity"
        background_sent=true
    fi
    if grep -q 'ESTIM_E2E_PASS' "$logfile"; then
        grep 'ESTIM_E2E_' "$logfile"
        [[ "$tap_sent" = true && "$back_sent" = true && "$generator_tap_sent" = true && "$background_sent" = true ]]
        exit
    fi
    if grep -Eq '^[IWEF]/python.*Traceback|>>> org\.estim2b\.estim2bsoundgene2e <<<' "$logfile"; then
        tail -100 "$logfile"
        exit 1
    fi
    sleep 1
done
tail -100 "$logfile"
echo "Android E2E test timed out" >&2
exit 1
