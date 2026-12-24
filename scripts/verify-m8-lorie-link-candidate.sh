#!/usr/bin/env bash
# Inspection only: never dlopen, invoke a JNI function, run an APK or upload the DSO.
set -euo pipefail
export LC_ALL=C
[[ $# -eq 2 ]] || { echo "usage: $0 BUILD_DIR NDK_DIR" >&2; exit 2; }
build="$1"
ndk="$2"
llvm="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
obj="$build/CMakeFiles/Xlorie.dir/lorie/activity.cpp.o"
mkdir -p m8-link-evidence
evidence=m8-link-evidence
for tool in llvm-nm llvm-readelf llvm-objdump; do test -x "$llvm/$tool"; done
test -s "$obj"
mapfile -t libs < <(find "$build" -type f -name libXlorie.so -print)
[[ "${#libs[@]}" -eq 1 ]] || { echo "STOP: expected exactly one linked library"; exit 1; }
lib="${libs[0]}"
test -s "$lib"

# Check the link command from the actual generated graph, not just the patch.
ninja -C "$build" -t commands Xlorie > "$evidence/ninja-commands.txt"
grep -E ' -o ([^ ]*/)?libXlorie[.]so( |$)' "$evidence/ninja-commands.txt" > "$evidence/link-command.txt"
[[ "$(wc -l < "$evidence/link-command.txt")" -eq 1 ]]
grep -F -- '-Wl,--no-undefined' "$evidence/link-command.txt"
grep -E -- '(-static-libstdc[+][+]|libc[+][+]_static[.]a|-lc[+][+]_static)' "$evidence/link-command.txt"
if grep -F -- '-nostdlib++' "$evidence/link-command.txt"; then exit 1; fi

# The object must actually have standard library references before linking.
"$llvm/llvm-nm" --demangle --undefined-only "$obj" > "$evidence/activity-undefined.txt"
grep -F 'std::' "$evidence/activity-undefined.txt"

"$llvm/llvm-readelf" -h "$lib" | tee "$evidence/elf-header.txt"
grep -E 'Machine:.*AArch64' "$evidence/elf-header.txt"
grep -E 'Type:.*DYN' "$evidence/elf-header.txt"
"$llvm/llvm-readelf" -dW "$lib" | tee "$evidence/dynamic.txt"
"$llvm/llvm-readelf" -lW "$lib" > "$evidence/program-headers.txt"
grep -E '[(]SONAME[)].*\[libXlorie[.]so\]' "$evidence/dynamic.txt"
if grep -Eq '[(](TEXTREL|RPATH|RUNPATH)[)]|[(]FLAGS[)].*TEXTREL' "$evidence/dynamic.txt"; then
  echo 'STOP: unexpected text relocation or runtime search path'; exit 1
fi
if grep -Eq '^[[:space:]]*GNU_STACK.*RWE' "$evidence/program-headers.txt"; then
  echo 'STOP: executable stack'; exit 1
fi
sed -n 's/.*(NEEDED).*\[\([^]]*\)\].*/\1/p' "$evidence/dynamic.txt" > "$evidence/needed.txt"
test -s "$evidence/needed.txt"
cat "$evidence/needed.txt"
# The experiment permits only the Android system DSOs used by this target
# and the static runtime's platform dependencies, not a separate C++ DSO.
while IFS= read -r dep; do
  case "$dep" in
    libc.so|libm.so|libdl.so|libandroid.so|libmediandk.so|liblog.so|libz.so|libEGL.so|libGLESv2.so) ;;
    *) echo "STOP: unexpected DT_NEEDED: $dep"; exit 1 ;;
  esac
done < "$evidence/needed.txt"

# Check that --gc-sections did not discard the actual migrated native root.
"$llvm/llvm-nm" --demangle --defined-only "$lib" > "$evidence/defined.txt"
grep -F 'm8CompileOnlyOnLoad(' "$evidence/defined.txt"
grep -F 'm8RendererRegistry()::registry' "$evidence/defined.txt"
"$llvm/llvm-nm" --demangle --dynamic --defined-only "$lib" > "$evidence/exports.txt"
if grep -E ' (std::|operator new|operator delete|__cxa_|_Unwind_)' "$evidence/exports.txt"; then
  echo 'STOP: C++ runtime implementation unexpectedly exported'; exit 1
fi
"$llvm/llvm-readelf" --dyn-syms -W "$lib" > "$evidence/dynsym.txt"
awk '$4 == "FUNC" && $5 == "GLOBAL" && $7 != "UND" && $8 == "JNI_OnLoad" {print}' \
  "$evidence/dynsym.txt" > "$evidence/onload.txt"
[[ "$(wc -l < "$evidence/onload.txt")" -eq 1 ]]
cat "$evidence/onload.txt"
"$llvm/llvm-objdump" -d --disassemble-symbols=JNI_OnLoad "$lib" | tee "$evidence/onload-disassembly.txt"
# The exported gate is compiled from "return JNI_ERR"; inspect its actual
# constant return and reject an unexpected call/branch into registration.
grep -Ei 'mov[[:space:]]+w0,[[:space:]]*#(-0x1|-1|0xffffffff|4294967295)([[:space:]]|$)' "$evidence/onload-disassembly.txt"
grep -E '[[:space:]]ret([[:space:]]|$)' "$evidence/onload-disassembly.txt"
if grep -Eq '[[:space:]](bl|blr|b|br|cbz|cbnz|tbz|tbnz|b[.][a-z]+)[[:space:]]' "$evidence/onload-disassembly.txt"; then
  echo 'STOP: JNI_OnLoad contains an unexpected control transfer'; exit 1
fi
sha256sum "$obj" "$lib"
echo 'M8_LORIE_ARM64_NATIVE_LINK=PASS'
echo 'M8_LORIE_PRIVATE_STATIC_CXX_RUNTIME=PASS'
echo 'M8_LORIE_REAL_HANDLE_ROOT_RETAINED=PASS'
echo 'M8_LORIE_JNI_ONLOAD_DENIAL_INSPECTED=PASS'
echo 'M8_LORIE_CALLBACK_MIGRATION_VERIFIED=false'
echo 'M8_LORIE_APK_PACKAGED=false'
echo 'M8_NATIVE_LOAD_AUTHORIZED=false'
