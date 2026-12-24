#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
package=estim2b-linux-x86_64
portaudio="$(ldconfig -p | awk '$1 == "libportaudio.so.2" && !found { print $NF; found = 1 }')"
if [[ "$(uname -m)" != x86_64 || ! -f "$portaudio" ]]; then
    echo "The Linux build requires x86_64 and libportaudio.so.2." >&2
    exit 1
fi

KIVY_LOG_MODE=PYTHON python -m PyInstaller --noconfirm --clean --onedir --name "$package" --specpath build \
    --additional-hooks-dir "$PWD/packaging/hooks" \
    --add-data "$PWD/assets:assets" \
    --add-data "$PWD/presets:presets" \
    --add-data "$PWD/buildozer.spec:." \
    --add-data "$PWD/ui/app.kv:ui" \
    --add-data "$PWD/ui/locales:ui/locales" \
    --add-binary "$portaudio:." \
    main.py

# Let the host's OpenGL drivers use the matching C++ runtime.
cpp_runtime="dist/$package/_internal/libstdc++.so.6"
if [[ -e "$cpp_runtime" ]]; then
    unlink "$cpp_runtime"
fi

cat > "dist/$package/start.sh" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export KIVY_HOME="${KIVY_HOME:-$PWD/.kivy}"
exec ./estim2b-linux-x86_64 "$@"
LAUNCHER
chmod +x "dist/$package/start.sh"
tar -C dist -czf "dist/$package.tar.gz" "$package"
