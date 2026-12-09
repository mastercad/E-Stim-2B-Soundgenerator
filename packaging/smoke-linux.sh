#!/usr/bin/env bash
set -euo pipefail

test_dir="$(mktemp -d)"
trap 'rm -rf -- "$test_dir"' EXIT
tar -xzf dist/estim2b-linux-x86_64.tar.gz -C "$test_dir"

status=0
xvfb-run -a timeout 15s "$test_dir/estim2b-linux-x86_64/start.sh" >"$test_dir/start.log" 2>&1 || status=$?
cat "$test_dir/start.log"
[[ "$status" == 124 ]]
grep -Fq 'Start application main loop' "$test_dir/start.log"
test -d "$test_dir/estim2b-linux-x86_64/sessions"
