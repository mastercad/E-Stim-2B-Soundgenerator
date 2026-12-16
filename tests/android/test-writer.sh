#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/../.." && pwd)
classes=$(mktemp -d)
trap 'rm -rf "$classes"' EXIT

javac -d "$classes" \
    "$repo_root/tests/android/android/media/AudioTrack.java" \
    "$repo_root/packaging/android_src/org/estim2b/audio/AudioTrackWriter.java" \
    "$repo_root/tests/android/AudioTrackWriterTest.java"
java -cp "$classes" AudioTrackWriterTest
