#!/usr/bin/env bash
set -euo pipefail
# READ-ONLY GitHub artifact preflight. Never calls adb or installs APKs.
# Usage: bash scripts/verify-m8-art-registration-test-apks.sh RUN_ID EXPECTED_HEAD_SHA
REPO='jdawg867/anvildesk'
ARTIFACT='m8-art-registration-test-apks-arm64'
TARGET_PACKAGE='io.github.jdawg867.anvildesk.m8artdiag'
TEST_PACKAGE="$TARGET_PACKAGE.test"
LIB='lib/arm64-v8a/libm8-art-registration-diagnostic.so'
[[ ( "$#" -eq 2 || "$#" -eq 3 ) && "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9a-f]{40}$ ]] || {
  echo 'Usage: verify-m8-art-registration-test-apks.sh RUN_ID EXPECTED_HEAD_SHA [--ci-push]' >&2
  exit 2
}
RUN_ID="$1"
EXPECTED_SHA="$2"
CI_PUSH=false
if [[ "$#" -eq 3 ]]; then
  [[ "$3" == --ci-push &&
     ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted &&
     ${GITHUB_EVENT_NAME:-} == push && ${GITHUB_REPOSITORY:-} == "$REPO" &&
     ${GITHUB_REF:-} == refs/heads/feature/android-x11-display-input &&
     ${GITHUB_SHA:-} == "$EXPECTED_SHA" ]] || {
    echo 'STOP: push provenance only allowed on its exact hosted CI revision' >&2
    exit 1
  }
  CI_PUSH=true
fi
for cmd in gh unzip readelf mktemp grep sha256sum; do
  command -v "$cmd" >/dev/null || { echo "STOP: missing $cmd" >&2; exit 1; }
done
# SDK path may be unset on Ubuntu even when build-tools are installed.
# Probe only known SDK locations; do not download/install anything.
AAPT=''
for SDK_ROOT in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" \
  "$HOME/Android/Sdk" "$HOME/Android/sdk" "$HOME/android-sdk" \
  /opt/android-sdk /usr/local/lib/android/sdk /usr/lib/android-sdk; do
  [[ -n "$SDK_ROOT" ]] || continue
  if [[ -x "$SDK_ROOT/build-tools/36.0.0/aapt" ]]; then
    AAPT="$SDK_ROOT/build-tools/36.0.0/aapt"
    break
  fi
done
if [[ -z "$AAPT" ]]; then
  echo 'STOP: Android SDK build-tools 36.0.0/aapt not found in known SDK directories' >&2
  echo 'Set ANDROID_HOME to your existing Android SDK directory, or install build-tools;36.0.0' >&2
  exit 1
fi
echo 'M8_ANDROID_AAPT_FOUND=PASS'
meta="$(gh api "repos/$REPO/actions/runs/$RUN_ID" \
  --jq '[.head_sha,.conclusion,.head_branch,.event,.workflow_id] | @tsv')"
expected_pr="$(printf '%s\tsuccess\tfeature/android-x11-display-input\tpull_request\t420367785' "$EXPECTED_SHA")"
expected_dispatch="$(printf '%s\tsuccess\tfeature/android-x11-display-input\tworkflow_dispatch\t420367785' "$EXPECTED_SHA")"
expected_push="$(printf '%s\tsuccess\tfeature/android-x11-display-input\tpush\t420367785' "$EXPECTED_SHA")"
if [[ "$CI_PUSH" == true ]]; then
  [[ "$meta" == "$expected_push" ]] || {
    echo 'STOP: hosted push run provenance mismatch' >&2
    exit 1
  }
else
  [[ "$meta" == "$expected_pr" || "$meta" == "$expected_dispatch" ]] || {
    echo 'STOP: CI run SHA/branch/conclusion/event/workflow mismatch' >&2
    exit 1
  }
fi
artifact_info="$(gh api "repos/$REPO/actions/runs/$RUN_ID/artifacts" \
  --jq ".artifacts[] | select(.name == \"$ARTIFACT\") | [.id,.digest,.expired,.workflow_run.head_sha] | @tsv")"
[[ -n "$artifact_info" && "$artifact_info" != *$'\n'* ]] || { echo 'STOP: diagnostic artifact missing or ambiguous' >&2; exit 1; }
IFS=$'\t' read -r artifact_id artifact_digest artifact_expired artifact_sha <<< "$artifact_info"
[[ "$artifact_id" =~ ^[0-9]+$ && "$artifact_digest" =~ ^sha256:[0-9a-f]{64}$ && \
   "$artifact_expired" == false && "$artifact_sha" == "$EXPECTED_SHA" ]] || {
  echo 'STOP: diagnostic artifact provenance invalid' >&2
  exit 1
}
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
# Download the exact authenticated artifact ID, verify the actual archive
# bytes against GitHub's digest, and extract only the two expected APK entries.
gh api "repos/$REPO/actions/artifacts/$artifact_id/zip" > "$tmp/artifact.zip"
printf '%s  %s\n' "${artifact_digest#sha256:}" "$tmp/artifact.zip" | sha256sum -c -
echo 'M8_ART_DIAGNOSTIC_ARCHIVE_SHA256=PASS'
unzip -tqq "$tmp/artifact.zip"
unzip -Z1 "$tmp/artifact.zip" > "$tmp/artifact-entries.txt"
mapfile -t targets < <(grep -E '(^|/)app-debug[.]apk$' "$tmp/artifact-entries.txt")
mapfile -t tests < <(grep -E '(^|/)app-debug-androidTest[.]apk$' "$tmp/artifact-entries.txt")
[[ "${#targets[@]}" -eq 1 && "${#tests[@]}" -eq 1 ]] || {
  echo 'STOP: expected exactly one target/test APK pair' >&2
  exit 1
}
[[ "${targets[0]}" =~ ^[a-zA-Z0-9_./-]+$ &&
   "${tests[0]}" =~ ^[a-zA-Z0-9_./-]+$ ]] || exit 1
TARGET="$tmp/app-debug.apk"
TEST="$tmp/app-debug-androidTest.apk"
unzip -p "$tmp/artifact.zip" "${targets[0]}" > "$TARGET"
unzip -p "$tmp/artifact.zip" "${tests[0]}" > "$TEST"
unzip -tqq "$TARGET"
unzip -tqq "$TEST"
[[ "$("$AAPT" dump badging "$TARGET" | grep -F "package: name='$TARGET_PACKAGE'" | wc -l)" -eq 1 ]] || exit 1
[[ "$("$AAPT" dump badging "$TEST" | grep -F "package: name='$TEST_PACKAGE'" | wc -l)" -eq 1 ]] || exit 1
# Avoid unzip | grep -q under pipefail: grep may exit before unzip finishes,
# causing SIGPIPE (141) and a false "library missing" result.
unzip -Z1 "$TARGET" > "$tmp/target-zip-entries.txt"
unzip -Z1 "$TEST" > "$tmp/test-zip-entries.txt"
if grep -Fq 'libm8-art-registration-diagnostic.so' "$tmp/target-zip-entries.txt"; then
  echo 'STOP: diagnostic library leaked into target APK' >&2
  exit 1
fi
if ! grep -Fxq "$LIB" "$tmp/test-zip-entries.txt"; then
  echo 'STOP: isolated ART library missing from instrumentation APK' >&2
  echo 'Instrumentation APK native library entries:' >&2
  grep -E '^lib/' "$tmp/test-zip-entries.txt" >&2 || true
  exit 1
fi
"$AAPT" dump xmltree "$TEST" AndroidManifest.xml > "$tmp/manifest.txt"
grep -Fq 'E: instrumentation' "$tmp/manifest.txt"
grep -Fq 'android:name(0x01010003)="androidx.test.runner.AndroidJUnitRunner"' "$tmp/manifest.txt"
grep -Fq "android:targetPackage(0x01010021)=\"$TARGET_PACKAGE\"" "$tmp/manifest.txt"
unzip -p "$TEST" "$LIB" > "$tmp/probe.so"
readelf -h "$tmp/probe.so" | grep -Eq 'Machine:.*AArch64'
readelf -Ws "$tmp/probe.so" > "$tmp/symbols.txt"
grep -Fq 'Java_io_github_jdawg867_anvildesk_m8_M8ArtRegistrationDiagnostic_runProbe' "$tmp/symbols.txt"
if grep -Eq '[[:space:]]JNI_OnLoad([[:space:]]|$)' "$tmp/symbols.txt"; then
  echo 'STOP: diagnostic unexpectedly exposes JNI_OnLoad' >&2
  exit 1
fi
echo "M8_ART_DIAGNOSTIC_RUN_ID=$RUN_ID"
echo "M8_ART_DIAGNOSTIC_ARTIFACT_ID=$artifact_id"
echo "M8_ART_DIAGNOSTIC_ARTIFACT_DIGEST=$artifact_digest"
echo 'M8_ART_DIAGNOSTIC_ARTIFACT_PREFLIGHT=PASS'
echo 'M8_ART_DIAGNOSTIC_TEST_ONLY_PACKAGE_ISOLATION=PASS'
echo 'M8_ART_DIAGNOSTIC_DEVICE_EXECUTED=false'
echo 'M8_NATIVE_LOAD_AUTHORIZED=false'
