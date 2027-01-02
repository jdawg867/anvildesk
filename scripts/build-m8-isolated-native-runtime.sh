#!/usr/bin/env bash
# Standalone probe only. Never build/package/load Xlorie or an APK.
set -Eeuo pipefail
export LC_ALL=C
if [[ $# != 3 ]]; then
  echo "usage: $0 ABI NDK_DIRECTORY OUTPUT_DIRECTORY" >&2
  exit 2
fi
abi=$1
ndk=$2
out=$3
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo"
case "$abi" in
  arm64-v8a) triple=aarch64-linux-android; machine='AArch64' ;;
  x86_64) triple=x86_64-linux-android; machine='X86-64|x86-64|x86_64' ;;
  *) echo "unsupported standalone ABI: $abi" >&2; exit 2 ;;
esac
printf '%s\n' \
  '2f81254cb150c32ab82027c6d3118e11d9d4fa1d9b8b8256ba3131d2628d0f83  scripts/m8-native-call-watchdog.c' \
  '6d6556d0f4fc4d7fa169830510a5db86369d07c9c33a7bcfabf7fa9e1a8740a5  scripts/m8-native-call-watchdog.h' | sha256sum -c -
grep -Eq '^Pkg[.]Revision[[:space:]]*=[[:space:]]*29[.]0[.]14206865[[:space:]]*$' "$ndk/source.properties"
llvm="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
cc="$llvm/${triple}26-clang"
cxx="$llvm/${triple}26-clang++"
test -x "$cc" && test -x "$cxx" && test -x "$llvm/llvm-readelf" && test -x "$llvm/llvm-nm"
mkdir -p "$out"
out=$(cd "$out" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
common=(-O2 -Wall -Wextra -Werror -pthread -fPIE -fvisibility=hidden -Iscripts)
"$cc" -std=gnu99 "${common[@]}" -c scripts/m8-native-call-watchdog.c -o "$tmp/watchdog.o"
"$cxx" -std=c++17 "${common[@]}" -fno-exceptions -fno-rtti -static-libstdc++ \
  -pie -Wl,--no-undefined -Wl,-z,noexecstack \
  scripts/m8-isolated-native-runtime.cpp "$tmp/watchdog.o" -o "$out/m8-isolated-native-runtime" \
  -landroid -lEGL -lGLESv2
bin="$out/m8-isolated-native-runtime"
"$llvm/llvm-readelf" -h "$bin" | tee "$out/elf-header.txt"
grep -E "Machine:.*($machine)" "$out/elf-header.txt"
grep -E 'Type:.*DYN' "$out/elf-header.txt"
"$llvm/llvm-readelf" -dW "$bin" > "$out/dynamic.txt"
"$llvm/llvm-readelf" -lW "$bin" > "$out/program-headers.txt"
if grep -Eq '[(](TEXTREL|RPATH|RUNPATH)[)]|[(]FLAGS[)].*TEXTREL' "$out/dynamic.txt" ||
   grep -Eq '^[[:space:]]*GNU_STACK.*RWE' "$out/program-headers.txt"; then
  echo "unexpected native ELF flags" >&2
  exit 1
fi
sed -n 's/.*(NEEDED).*\[\([^]]*\)\].*/\1/p' "$out/dynamic.txt" > "$out/needed.txt"
test -s "$out/needed.txt"
for name in libandroid.so libEGL.so libGLESv2.so libc.so; do grep -Fx "$name" "$out/needed.txt"; done
while IFS= read -r name; do
  case "$name" in
    libandroid.so|libEGL.so|libGLESv2.so|libc.so|libm.so|libdl.so|liblog.so) ;;
    *) echo "unexpected native dependency: $name" >&2; exit 1 ;;
  esac
done < "$out/needed.txt"
"$llvm/llvm-nm" --defined-only "$bin" > "$out/defined.txt"
"$llvm/llvm-nm" --undefined-only "$bin" > "$out/undefined.txt"
for symbol in m8_native_call_begin m8_native_call_end; do grep -E " [tT] $symbol$" "$out/defined.txt"; done
for symbol in AHardwareBuffer_allocate AHardwareBuffer_lock AHardwareBuffer_unlock \
  AHardwareBuffer_sendHandleToUnixSocket AHardwareBuffer_recvHandleFromUnixSocket \
  ASharedMemory_create eglInitialize eglGetProcAddress glReadPixels; do
  grep -E " U $symbol(@[^[:space:]]+)?$" "$out/undefined.txt"
done
if grep -E ' JNI_OnLoad$' "$out/defined.txt" || grep -F 'libXlorie' "$out/needed.txt"; then
  echo "unexpected application-native entry/dependency" >&2
  exit 1
fi
{
  printf 'M8_CHECKPOINT=M8-10D1\nABI=%s\nANDROID_MIN_API=26\nNDK=29.0.14206865\n' "$abi"
  printf 'GIT_HEAD=%s\n' "$(git rev-parse HEAD)"
  sha256sum scripts/m8-isolated-native-runtime.cpp scripts/m8-native-call-watchdog.c scripts/m8-native-call-watchdog.h
  printf 'M8_D1_ANDROID_BINARY_LINK=PASS\nM8_D1_XLORIE_LOAD_AUTHORIZED=false\nM8_D1_PRODUCTION_RESTART_AUTHORIZED=false\n'
} > "$out/manifest.txt"
(cd "$out" && sha256sum m8-isolated-native-runtime > SHA256SUMS && sha256sum -c SHA256SUMS)
cat "$out/manifest.txt"
