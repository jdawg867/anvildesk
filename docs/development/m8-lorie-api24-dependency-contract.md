# M8-10D4E — contained ARM64 static dependency contract

## Entry evidence

D4D-R1 commit `6bbf0fd2667e21955aeff52dff15c4c2e6eaa955` passed all
47 workflows (2 push, 45 PR). Push run `52877711281` and PR run
`52877717095` passed the exact transformed header gate, seven host
scenarios, 11 source and eight loader rejection controls, three removed
project initializer slots and two retained compiler/CRT slots in each
init/fini array. The push D4D artifact is `18294505163`, ZIP digest
`573f8ca6cb6d0d5cd56d08f5e9c8b7a935692c4b6b04710df4a5bf49ce51e033`.
The production promotion block passed. No native load was authorized.

## Static audit

After repeating every D4D gate, hash the exact contained libXlorie.so
and bind that hash to both same-workflow D4D reports. Audit its actual
AArch64 ELF64 dynamic symbol rows and GNU version need/definition records;
require the ordered direct dependencies to be exactly libGLESv2.so,
libandroid.so, libmediandk.so, liblog.so, libm.so, libz.so, libEGL.so,
libdl.so and libc.so. Inspect each corresponding ARM64 public API-24
NDK stub, pin SDK platform and NDK 29.0.14206865, verify SONAME and capture
the stub SHA-256 and declared dependencies. This is a static declaration
contract, not testing executable platform implementations.

Each undefined symbol is matched by name to an exported declaration.
For a versioned import require the exact named DT_NEEDED provider and
version; an unversioned import must have a default-visible version or
unversioned definition. No strong import may remain unmatched. Weak
unresolved symbols and multiple possible stub providers are retained as
review evidence, not claimed to resolve on Android. Symbol types are
reported, not a proof of binary or behavioral signature compatibility.
Dynamic lookup entry point imports are flagged; the literal/resolved
targets and function-pointer dispatch are not established. Stub
DT_NEEDED entries are recorded but are not a device transitive graph.

Nine negative controls reject ordered dependency drift, added shared
C++ runtime, stale D4D hash, authorization drift, missing/wrong SONAME
stub, missing strong import, wrong version, and non-default-only export
for an unversioned reference. A positive control records a missing weak
import. The synthetic ELF parser fixture exercises GNU provider/version
records and non-default exports without executing the fixture. Actual
NDK and candidate validation remains the CI gate.

The GitHub workflow uploads JSON and readelf text only. It does not
package or distribute the candidate or stub DSOs, run ldd, invoke dlopen,
install an APK or execute an ARM64 candidate.

## Remaining device-specific evidence

The Fold 8 (SM-F971U, reported Android 17, API 37) remains the physical
ARM64 device. A later explicitly authorized read-only acquisition must
identify the actual firmware/APEX instances, collect applicable public
library and linker namespace evidence, and inventory real platform DSOs
and recursive DT_NEEDED edges with hashes and versioned symbol exports.
Device-path presence alone does not establish app namespace accessibility,
driver dispatch, runtime lookup closure, constructor side effects or ART
registration. A subsequent isolated runtime diagnostic may be designed
only after the inventory and review gates; no device changes in D4E.

All actual load, production native-load and production restart gates
remain false. No production sources or service configuration are changed.
