# M8 ART registration diagnostic — Samsung acceptance gate

Status: **isolated Samsung ART instrumentation PASS (1/1)**, NOT authorized for production native loading.
Repository: `jdawg867/anvildesk`, feature branch `feature/android-x11-display-input`,
draft PR #21. Real ART diagnostic execution was reported PASS on 2026-12-21.

## Separation

The dedicated Gradle flag `-PanvildeskM8ArtRegistrationDiagnostic=true`
changes the test target application ID to
`io.github.jdawg867.anvildesk.m8artdiag`, and the androidTest ID to
`io.github.jdawg867.anvildesk.m8artdiag.test`. Only the instrumentation
APK contains `libm8-art-registration-diagnostic.so`; the target APK must
not contain it. This is distinct from the installed production package
`io.github.jdawg867.anvildesk`. The diagnostic has no `JNI_OnLoad`
and is not the Lorie library.

## GitHub gate (no local checkout)

Wait for successful **M8 opt-in ART registration APK isolation** on the
exact intended commit in GitHub Actions. The workflow retains the APK pair
for three days, without deploying to a device. Record the run ID, GitHub
head SHA, and artifact digest. Do not reuse older unverified artifacts.

For an ADB-capable workstation, fetch the read-only verification script from
GitHub at the exact reviewed SHA. Use it to verify artifact provenance,
manifest, package identity, ARM64 architecture, JNI symbol, and absence of
the test library from the target APK:

```bash
# Fill values from the successful run; do not guess.
RUN_ID=<verified_run_id>
SHA=<full_40_character_head_sha>
gh api "repos/jdawg867/anvildesk/contents/scripts/verify-m8-art-registration-test-apks.sh?ref=$SHA" \
  --jq .content | base64 -d > /tmp/verify-m8-art-registration-test-apks.sh
bash /tmp/verify-m8-art-registration-test-apks.sh "$RUN_ID" "$SHA"
```

This command is **read-only**: it does not invoke ADB, install APKs, execute
JNI, or modify the phone. If provenance verification fails, stop.

## Controlled device gate (executed with explicit opt-in)

The explicitly selected `--run-on-device` procedure validates a single ADB serial, the Samsung `SM-G766U` model, supported
`arm64-v8a` ABI, API level, isolated signed APK pair, and absence of
conflicting diagnostic package installations. Preserve the existing phone
package and user data. Never `adb uninstall` the production package,
grant root privileges, install `libXlorie`, or invoke a native diagnostic
automatically during routine app startup.

The ART instrumentation test
`M8ArtRegistrationInstrumentedTest.rejectedRegistrationRecoversAndUnregisters`
has an explicit opt-in argument `m8ArtRegistrationDiagnostic=true`;
without it, the test skips. Even if it passes, that is only a diagnostic
result for ART registration behavior, not authorization to promote M8
native loading or merge PR #21.

## Samsung SM-G766U ART acceptance result — 2026-12-21

**Evidence source:** output supplied by the Samsung ADB operator in the
AnvilDesk development conversation. This section records that reported
physical-device observation; GitHub Actions alone did not execute the test.

- Device: Samsung `SM-G766U` / `xcover7pro`; Android API `37`; `arm64-v8a`.
- Wireless ADB serial: operator-selected device (not needed in permanent logs).
- Build commit: `a33d4a5a3ca30506d194b49075146cda1eddde59`.
- Diagnostic packaging run: `50927051562`, completed successfully.
- Artifact: `17492615654`; SHA-256 artifact ZIP digest:
  `7075e40f6b1e3e141c238106e7937c95a247d768e7fc2e48c0021122769e6d7f`.
- Corrected native diagnostic compiled with static C++ runtime; both build
  and packaged ELF dependency checks passed before device execution.
- Test class: `M8ArtRegistrationInstrumentedTest`;
  `rejectedRegistrationRecoversAndUnregisters`.
- Device output included `OK (1 test)`,
  `M8_ART_DIAGNOSTIC_DEVICE_EXECUTED=true`, and
  `M8_ART_DIAGNOSTIC_INSTRUMENTATION=PASS`.
- Independent wrapper checks reported
  `M8_PRODUCTION_APP_UNCHANGED=PASS` and
  `M8_DIAGNOSTIC_CLEANUP=PASS`.
- Previous first device attempt failed to load the diagnostic because
  `libc++_shared.so` was missing. This was a packaging/runtime-link
  issue, corrected in the successful build.
- No user-data changes, production library promotion, Lorie renderer
  execution, or PR merge is claimed or authorized here.

**Scope:** validates the isolated JNI registration failure/exception
recovery, registration/invocation and deregistration behavior through ART.
This is not acceptance of the complete Android X11 renderer/input system.

## Three-cycle Samsung ART repeatability acceptance — 2026-12-21

**Evidence source:** operator-supplied Samsung ADB terminal output;
GitHub Actions produced the diagnostic APK pair but did not execute
the physical-device test.

- Build commit: `23c022e2a5a9cc855cb33c61aea66249bba31e60`.
- Artifact build run: `50942753468`, artifact ID `17497982851`.
- ZIP artifact SHA-256 digest:
  `981aef7a69a538841864b0fdbad5a27c2d8cb4bab0bf237c19a16baff9e0fa4b`.
- The isolated `M8ArtRegistrationInstrumentedTest` executes three
  successive registration-failure/recovery/register/invoke/unregister
  cycles. All three Java assertions completed inside the one
  instrumentation test; Android reported `OK (1 test)`.
- Device output: `M8_ART_DIAGNOSTIC_DEVICE_EXECUTED=true` and
  `M8_ART_DIAGNOSTIC_INSTRUMENTATION=PASS`.
- Independent terminal wrapper: `M8_PRODUCTION_APP_UNCHANGED=PASS`
  and `M8_DIAGNOSTIC_CLEANUP=PASS`.
- The test did not load the production Lorie library, authorize
  production JNI/native loading, flash the device, or merge PR #21.

**Limit:** This is proof of isolated ART JNI registration repeatability,
not proof of production renderer lifecycle, Surface handling, or X11
display/input functionality.
