# M8-10D3F — ARM64 process epoch diagnostic package

This build-only checkpoint prepares the existing six-case D3E-R1
diagnostic for a later, separately authorized physical ARM64 run.
The D3E-R1 hosted emulator results passed 46/46 workflows on
`72168ede6695cc4f7d4016eea8d96d59fae0325c`. Those results do not
establish physical-device behavior for the three-process APK.

## Isolation

- The original opt-in process diagnostic defaults to x86_64. An
  explicit `anvildeskM8ProcessDiagnosticAbi=arm64-v8a` is accepted
  only with `anvildeskM8ProcessDiagnostic=true`. Unsupported inputs
  fail configuration, and other diagnostic/production build switches
  remain incompatible.
- The ARM64 APKs use the same dedicated diagnostic IDs
  `io.github.jdawg867.anvildesk.m8processdiag` and
  `io.github.jdawg867.anvildesk.m8processdiag.test` so the already
  validated Java guards remain unchanged. Both ARM64 manifests are
  test-only; a device runner must explicitly use test-only installation.
  The three peer/supervisor services remain private and the production
  X11 service remains disabled and non-exported.
- The native artifact is built with pinned NDK 29, Android API 28
  and AArch64 clang, with 16 KiB-compatible ELF load segments.
  Only the three diagnostic JNI exports are accepted, with no Xlorie
  link or package entry. The exact unstripped bytes must be in the target
  APK, and the instrumentation APK contains no native library.
- The hosted workflow builds the normal APK first and verifies that
  no diagnostic service or JNI library enters it. The existing x86_64
  emulator workflow continues to exercise all six cases.

## Evidence artifact

`m8-d3f-arm64-process-epoch-package` contains the target and instrumentation
APKs, both manifest dumps and signature verification results, normal
APK isolation evidence, native ELF validation, the exact six-case
inventory, provenance (source commit, run and attempt, ABI, package and
runner identities, signer certificate and JNI digest), and SHA256SUMS.
The verifier requires identical APK signer certificates. GitHub uploads
the artifact only when all build and verification steps succeed.

The later device checkpoint must bind the exact successful workflow,
commit, artifact digest, APK digests, signer and manifest identities,
refuse existing diagnostic packages, obtain the user's explicit opt-in,
execute only the exact six diagnostic cases, retain their evidence, and
clean up only packages it installed. It must not install, update, start
or remove the production application. No ADB call, phone installation,
emulator execution, Xlorie load, or production restart is performed or
authorized by D3F itself.

Follow-up: [D3I physical evidence acceptance and integration readiness](m8-d3i-physical-evidence-and-integration-readiness.md)
records the exact D3G-R1 and D3H operator-reported ARM64 results. The
production boundary remains sealed.
