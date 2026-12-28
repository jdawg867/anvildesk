#!/usr/bin/env bash
# Opt-in diagnostic only; x86_64 emulator default or explicit ARM64 package.
set -euo pipefail
cd "$(dirname "$0")/.."
ndk="${ANDROID_HOME:?Android SDK required}/ndk/29.0.14206865"
llvm="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
[[ $# -le 1 ]]
abi="${1-x86_64}"
page_flags=()
case "$abi" in
  x86_64)
    compiler=x86_64-linux-android28-clang
    machine='Machine:.*(Advanced Micro Devices X86-64|AMD x86-64)'
    ;;
  arm64-v8a)
    compiler=aarch64-linux-android28-clang
    machine='Machine:.*AArch64'
    page_flags=(-Wl,-z,max-page-size=16384)
    ;;
  *) echo "Unsupported epoch diagnostic ABI: $abi" >&2; exit 1 ;;
esac
test -x "$llvm/$compiler"
out=app/build/generated/m8-epoch-role-diagnostic/debug/jniLibs/$abi
mkdir -p "$out"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
lib="$scratch/libm8_epoch_role_diag.so"
"$llvm/$compiler" -std=gnu11 -O2 -Wall -Wextra -Werror \
  -fPIC -fvisibility=hidden -shared -Wl,--no-undefined,-z,noexecstack "${page_flags[@]}" \
  -Wl,-soname,libm8_epoch_role_diag.so \
  scripts/m8-lorie-process-role.c scripts/m8-epoch-role-diagnostic.c \
  scripts/m8-epoch-role-diagnostic-jni.c -o "$lib"
"$llvm/llvm-readelf" -h "$lib" > "$scratch/header"
grep -E "$machine" "$scratch/header"
grep -E 'Class:.*ELF64' "$scratch/header"
grep -E 'Type:.*DYN' "$scratch/header"
"$llvm/llvm-readelf" -d "$lib" > "$scratch/dynamic"
if grep -Ei 'NEEDED.*xlorie|TEXTREL|RPATH|RUNPATH' "$scratch/dynamic"; then exit 1; fi
if [[ "$abi" == arm64-v8a ]]; then
  # Native linkage must be limited to the Android C runtime/system libraries.
  if grep 'NEEDED' "$scratch/dynamic" | grep -Ev '\[(libc|libm|libdl)\.so\]'; then exit 1; fi
  grep -E 'NEEDED.*\[libc\.so\]' "$scratch/dynamic"
fi
"$llvm/llvm-nm" --defined-only "$lib" > "$scratch/defined"
for symbol in claim begin publish active retire; do
  grep -E " [tT] m8_lorie_role_${symbol}$" "$scratch/defined"
done
"$llvm/llvm-nm" --dynamic --defined-only --format=posix "$lib" > "$scratch/exports"
awk '$2=="T" || $2=="W" {print $1}' "$scratch/exports" | LC_ALL=C sort > "$scratch/actual"
printf '%s\n' \
  Java_io_github_jdawg867_anvildesk_m8_M8EpochNative_active \
  Java_io_github_jdawg867_anvildesk_m8_M8EpochNative_admit \
  Java_io_github_jdawg867_anvildesk_m8_M8EpochNative_retire > "$scratch/expected"
diff -u "$scratch/expected" "$scratch/actual"
if grep -E 'm8_lorie_role_|m8_epoch_role_|JNI_OnLoad|Xlorie' "$scratch/exports"; then exit 1; fi
install -m 0644 "$lib" "$out/libm8_epoch_role_diag.so"
sha256sum "$out/libm8_epoch_role_diag.so"
echo "M8_PROCESS_DIAGNOSTIC_ABI=$abi"
echo 'M8_D3C_DIAGNOSTIC_JNI_ELF_ISOLATION=PASS'
