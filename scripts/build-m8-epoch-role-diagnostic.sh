#!/usr/bin/env bash
# Dedicated x86_64 emulator artifact; never part of a normal APK or Xlorie.
set -euo pipefail
cd "$(dirname "$0")/.."
ndk="${ANDROID_HOME:?Android SDK required}/ndk/29.0.14206865"
llvm="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
test -x "$llvm/x86_64-linux-android28-clang"
out=app/build/generated/m8-epoch-role-diagnostic/debug/jniLibs/x86_64
mkdir -p "$out"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
lib="$scratch/libm8_epoch_role_diag.so"
"$llvm/x86_64-linux-android28-clang" -std=gnu11 -O2 -Wall -Wextra -Werror \
  -fPIC -fvisibility=hidden -shared -Wl,--no-undefined,-z,noexecstack \
  -Wl,-soname,libm8_epoch_role_diag.so \
  scripts/m8-lorie-process-role.c scripts/m8-epoch-role-diagnostic.c \
  scripts/m8-epoch-role-diagnostic-jni.c -o "$lib"
"$llvm/llvm-readelf" -h "$lib" > "$scratch/header"
grep -E 'Machine:.*(Advanced Micro Devices X86-64|AMD x86-64)' "$scratch/header"
"$llvm/llvm-readelf" -d "$lib" > "$scratch/dynamic"
if grep -Ei 'NEEDED.*xlorie' "$scratch/dynamic"; then exit 1; fi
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
echo 'M8_D3C_DIAGNOSTIC_JNI_ELF_ISOLATION=PASS'
