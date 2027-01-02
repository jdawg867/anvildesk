#!/usr/bin/env bash
# Only the disposable GitHub-hosted emulator created by this script.
# Never use a user's connected ADB device, install an APK or load Xlorie.
set -Eeuo pipefail
export LC_ALL=C
[[ $# == 2 ]] || { echo "usage: $0 ARTIFACT_DIRECTORY EVIDENCE_DIRECTORY" >&2; exit 2; }
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && ${RUNNER_OS:-} == Linux && $(uname -m) == x86_64 ]] ||
  { echo "STOP: this runner requires GitHub-hosted x86_64 Linux" >&2; exit 2; }
artifact=$(cd "$1" && pwd)
mkdir -p "$2"
evidence=$(cd "$2" && pwd)
sdk="${ANDROID_HOME:?ANDROID_HOME required}"
adb="$sdk/platform-tools/adb"
emulator="$sdk/emulator/emulator"
serial=emulator-5554
[[ -x "$adb" && -x "$emulator" && -c /dev/kvm ]]
[[ ${GITHUB_RUN_ID:-} =~ ^[0-9]+$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[0-9]+$ ]]
remote="/data/local/tmp/anvildesk-m8-d1-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
[[ ! -e "$evidence/emulator.log" ]]
grep -Fx 'ABI=x86_64' "$artifact/manifest.txt"
grep -Fx 'M8_D1_XLORIE_LOAD_AUTHORIZED=false' "$artifact/manifest.txt"
(cd "$artifact" && sha256sum -c SHA256SUMS)
expected=$(sha256sum "$artifact/m8-isolated-native-runtime" | awk '{print $1}')
[[ "$expected" =~ ^[a-f0-9]{64}$ ]]
cp "$artifact/manifest.txt" "$artifact/SHA256SUMS" "$evidence/"
export ANDROID_AVD_HOME="${RUNNER_TEMP:?}/m8-d1-avd"
mkdir -p "$ANDROID_AVD_HOME"
# Do not signal any preexisting emulator or device. Refuse the whole run.
timeout 15s "$adb" start-server
devices=$(timeout 15s "$adb" devices | awk 'NR>1 && NF {print $1}')
[[ -z "$devices" ]] || { echo "STOP: pre-existing ADB device" >&2; exit 2; }
# This is a dedicated ephemeral runner, not the user's machine.
sudo chown "$(id -u):$(id -g)" /dev/kvm
sudo chmod u+rw /dev/kvm
"$emulator" -accel-check | tee "$evidence/kvm.txt"
printf 'no\n' | avdmanager create avd --force -n anvildesk-m8-d1 \
  -k 'system-images;android-35;google_apis;x86_64' > "$evidence/avd-create.txt" 2>&1
emulator_pid=
verified_device=false
remote_created=false
cleanup() {
  local rc=$?
  trap - EXIT
  set +e
  if [[ "$verified_device" == true ]]; then
    timeout 15s "$adb" -s "$serial" logcat -d -t 300 > "$evidence/logcat-tail.txt" 2>&1
    if [[ "$remote_created" == true ]]; then
      timeout 10s "$adb" -s "$serial" shell -T "rm -f '$remote/m8-isolated-native-runtime' && rmdir '$remote'" >> "$evidence/cleanup.txt" 2>&1 || true
    fi
    timeout 10s "$adb" -s "$serial" emu kill >> "$evidence/cleanup.txt" 2>&1 || true
  fi
  if [[ -n "$emulator_pid" ]]; then
    # Signal only a still-owned host child. The ephemeral runner is the
    # final containment boundary if an emulator cannot be shut down.
    if [[ $(ps -p "$emulator_pid" -o ppid= | tr -d ' ') == "$$" ]]; then
      kill -TERM "$emulator_pid" 2>/dev/null || true
      for _ in {1..10}; do
        [[ $(ps -p "$emulator_pid" -o ppid= | tr -d ' ') == "$$" ]] || break
        sleep 1
      done
      if [[ $(ps -p "$emulator_pid" -o ppid= | tr -d ' ') == "$$" ]]; then
        kill -KILL "$emulator_pid" 2>/dev/null || true
      fi
    fi
    wait "$emulator_pid" 2>/dev/null || true
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$emulator" -avd anvildesk-m8-d1 -port 5554 -no-window -no-audio -no-boot-anim \
  -no-snapshot -wipe-data -gpu swiftshader_indirect -accel on -memory 2048 -cores 2 \
  > "$evidence/emulator.log" 2>&1 &
emulator_pid=$!
timeout 240s "$adb" -s "$serial" wait-for-device
booted=false
for _ in {1..90}; do
  value=$(timeout 5s "$adb" -s "$serial" shell -T getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)
  if [[ "$value" == 1 ]]; then booted=true; break; fi
  kill -0 "$emulator_pid" 2>/dev/null || { echo "emulator exited before boot" >&2; exit 1; }
  sleep 2
done
[[ "$booted" == true ]]
devices=$(timeout 15s "$adb" devices | awk 'NR>1 && NF {print $1,$2}')
[[ "$devices" == "$serial device" ]]
getprop() { timeout 10s "$adb" -s "$serial" shell -T getprop "$1" | tr -d '\r\n'; }
[[ $(getprop ro.kernel.qemu) == 1 && $(getprop ro.product.cpu.abi) == x86_64 && $(getprop ro.build.version.sdk) == 35 ]]
verified_device=true
{
  printf 'serial=%s\nabi=%s\nsdk=%s\nqemu=%s\n' "$serial" "$(getprop ro.product.cpu.abi)" "$(getprop ro.build.version.sdk)" "$(getprop ro.kernel.qemu)"
  printf 'fingerprint=%s\nsha256=%s\n' "$(getprop ro.build.fingerprint)" "$expected"
} | tee "$evidence/device-identity.txt"
# No APK or application data. New scratch directory only; refuse collisions.
timeout 15s "$adb" -s "$serial" shell -T "mkdir '$remote'"
remote_created=true
timeout 30s "$adb" -s "$serial" push "$artifact/m8-isolated-native-runtime" "$remote/m8-isolated-native-runtime"
timeout 15s "$adb" -s "$serial" shell -T "chmod 700 '$remote/m8-isolated-native-runtime'"
actual=$(timeout 15s "$adb" -s "$serial" shell -T "sha256sum '$remote/m8-isolated-native-runtime'" | awk '{print $1}' | tr -d '\r\n')
[[ "$actual" == "$expected" ]]
timeout --kill-after=10s 120s "$adb" -s "$serial" shell -T "cd '$remote' && exec ./m8-isolated-native-runtime" | tee "$evidence/runtime.txt"
for gate in M8_D1_EOF_NOT_QUIESCENCE M8_D1_EXACT_CHILD_REAP M8_D1_FRESH_MAPPING_AFTER_REAP \
  M8_D1_SUPERVISOR_FORCED_REAP M8_D1_PROCESS_OWNERSHIP M8_D1_ANDROID_AHB_HANDLE_TRANSFER \
  M8_D1_ANDROID_EGL_FENCE_READBACK M8_D1_ANDROID_STANDALONE_RUNTIME; do
  grep -Fx "$gate=PASS" "$evidence/runtime.txt"
done
for gate in M8_D1_XLORIE_LOADED M8_D1_PRODUCTION_NATIVE_LOAD_AUTHORIZED M8_D1_PRODUCTION_RESTART_AUTHORIZED; do
  grep -Fx "$gate=false" "$evidence/runtime.txt"
done
echo 'M8_D1_HOSTED_ANDROID_X86_64_RUNTIME=PASS'
echo 'M8_D1_ARM64_DEVICE_RUNTIME_VERIFIED=false'
