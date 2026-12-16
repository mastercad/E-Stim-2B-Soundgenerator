#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
export KIVY_NO_FILELOG=1
result=0
for width in 320 412; do
    for language in de en fr es-419 pt-BR ru zh-Hant; do
        options=()
        if [[ -n ${LAYOUT_SCREENSHOTS:-} ]]; then
            options+=(--screenshots "$LAYOUT_SCREENSHOTS/$language/$width")
        fi
        printf 'Checking %s at %s dp\n' "$language" "$width"
        timeout -k 5 35 python -u tests/check-layout.py "$language" "$width" "${options[@]}" || result=1
    done
done
exit "$result"
