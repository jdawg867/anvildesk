#!/usr/bin/env bash
# GitHub-hosted build/inspection only. No adb calls, emulator, or installation.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && $(uname -m) == x86_64 ]]
[[ ${M8_EXPECTED_HEAD:?exact source commit required} =~ ^[a-f0-9]{40}$ ]]
[[ "$(git rev-parse HEAD)" == "$M8_EXPECTED_HEAD" ]]
git diff --quiet
git diff --cached --quiet
out="${RUNNER_TEMP:?}/m8-d3f-arm64"
mkdir "$out"
aapt="${ANDROID_HOME:?}/build-tools/36.0.0/aapt"
signer="$ANDROID_HOME/build-tools/36.0.0/apksigner"
test -x "$aapt"
test -x "$signer"
p=app/src/main/java/io/github/jdawg867/anvildesk/m8
python3 scripts/verify-m8-native-promotion-block.py \
  app/src/main/AndroidManifest.xml "$p/M8X11ProcessService.java" \
  "$p/M8NativeLoadingPolicy.java" scripts/verify-m8-secondary-process.py
# Exercise the actual configuration guards, not just source-text inspection.
if gradle --no-daemon -PanvildeskM8ProcessDiagnosticAbi=arm64-v8a :app:tasks > "$out/abi-without-opt-in.txt" 2>&1; then
  echo "ABI override accepted without diagnostic opt-in" >&2; exit 1
fi
grep -F 'Process diagnostic ABI override requires anvildeskM8ProcessDiagnostic=true' "$out/abi-without-opt-in.txt"
if gradle --no-daemon -PanvildeskM8ProcessDiagnostic=true \
  -PanvildeskM8ProcessDiagnosticAbi=invalid :app:tasks > "$out/invalid-abi.txt" 2>&1; then
  echo "Invalid diagnostic ABI accepted" >&2; exit 1
fi
grep -F 'Unsupported process diagnostic ABI: invalid' "$out/invalid-abi.txt"
echo 'M8_D3F_EXPLICIT_ABI_OPT_IN=PASS'
# Stage the normal manifest/ZIP inventory before the diagnostic build overwrites debug outputs.
gradle --no-daemon :app:assembleDebug
target=app/build/outputs/apk/debug/app-debug.apk
tests=app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
"$aapt" dump xmltree "$target" AndroidManifest.xml > "$out/normal-manifest.txt"
unzip -Z1 "$target" > "$out/normal-apk.entries"
bash scripts/build-m8-epoch-role-diagnostic.sh arm64-v8a | tee "$out/native-elf.txt"
grep -Fx 'M8_PROCESS_DIAGNOSTIC_ABI=arm64-v8a' "$out/native-elf.txt"
grep -Fx 'M8_D3C_DIAGNOSTIC_JNI_ELF_ISOLATION=PASS' "$out/native-elf.txt"
staged=app/build/generated/m8-epoch-role-diagnostic/debug/jniLibs/arm64-v8a/libm8_epoch_role_diag.so
gradle --no-daemon -PanvildeskM8ProcessDiagnostic=true \
  -PanvildeskM8ProcessDiagnosticAbi=arm64-v8a \
  :app:assembleDebug :app:assembleDebugAndroidTest
install -m 0644 "$target" "$out/m8-process-epoch-arm64-target.apk"
install -m 0644 "$tests" "$out/m8-process-epoch-arm64-test.apk"
"$aapt" dump xmltree "$out/m8-process-epoch-arm64-target.apk" AndroidManifest.xml > "$out/target-manifest.txt"
"$aapt" dump xmltree "$out/m8-process-epoch-arm64-test.apk" AndroidManifest.xml > "$out/test-manifest.txt"
"$signer" verify --verbose --print-certs "$out/m8-process-epoch-arm64-target.apk" > "$out/target-signature.txt"
"$signer" verify --verbose --print-certs "$out/m8-process-epoch-arm64-test.apk" > "$out/test-signature.txt"
python3 scripts/verify-m8-process-epoch-arm64-package.py "$out" "$staged" | tee "$out/package-verification.txt"
# Freeze the exact six-case inventory alongside the pair, and cross-check the emulator runner.
python3 - "$out" <<'PY'
import ast
import re
import sys
from pathlib import Path
out = Path(sys.argv[1])
java = Path("app/src/m8ProcessDiagnosticTest/java/io/github/jdawg867/anvildesk/m8/M8EpochInstrumentedTest.java").read_text()
ci = Path("scripts/run-m8-process-epoch-ci.sh").read_text()
names = re.findall(r"@Test\s+public void (\w+)\(", java)
expected = ast.literal_eval(re.search(r"expected = (\{.*?\})", ci, re.S)[1])
assert len(names) == 6 and set(names) == expected
out.joinpath("expected-tests.txt").write_text("\n".join(sorted(names)) + "\n")
PY
{
  printf 'GIT_HEAD=%s\nGITHUB_RUN_ID=%s\nGITHUB_RUN_ATTEMPT=%s\n' "$M8_EXPECTED_HEAD" "${GITHUB_RUN_ID:?}" "${GITHUB_RUN_ATTEMPT:?}"
  echo 'ABI=arm64-v8a'
  echo 'TARGET_PACKAGE=io.github.jdawg867.anvildesk.m8processdiag'
  echo 'TEST_PACKAGE=io.github.jdawg867.anvildesk.m8processdiag.test'
  echo 'INSTRUMENTATION=io.github.jdawg867.anvildesk.m8processdiag.test/androidx.test.runner.AndroidJUnitRunner'
  echo 'TEST_CLASS=io.github.jdawg867.anvildesk.m8.M8EpochInstrumentedTest'
  echo 'EXPECTED_TEST_COUNT=6'
  cat "$out/package-verification.txt"
  echo 'M8_D3F_EXPLICIT_ABI_OPT_IN=PASS'
  echo 'M8_D3F_PACKAGING=PASS'
  echo 'M8_D3F_PHYSICAL_ARM64_RUNTIME_VERIFIED=false'
  echo 'M8_D3F_DEVICE_INSTALL_PERFORMED=false'
  echo 'M8_D3F_XLORIE_LOADED=false'
  echo 'M8_D3F_PRODUCTION_NATIVE_LOAD_AUTHORIZED=false'
  echo 'M8_D3F_PRODUCTION_RESTART_AUTHORIZED=false'
} > "$out/provenance.txt"
(
  cd "$out"
  find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%f\n' | sort | xargs -r sha256sum > SHA256SUMS
  sha256sum -c SHA256SUMS
)
cat "$out/provenance.txt"
