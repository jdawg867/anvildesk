# M8-10D3I — physical ARM64 evidence acceptance and integration readiness

**Accepted: isolated D3G-R1 single suite and D3H three-cycle process-epoch
diagnostic on the Samsung Fold 8. Production promotion: BLOCKED.**

Repository `jdawg867/anvildesk`; branch `feature/android-x11-display-input`;
draft PR #21. Reviewed software and artifact source:
`deab94db461e997491ef2df175850c36a4e9e11c`.

## Exact scope and provenance

The [redacted, normalized D3H record](evidence/m8-d3h-fold8-process-epoch.json)
is derived from the operator-supplied terminal transcript. The original
transcript's SHA-256 is retained for identification; the serial, local
paths and raw terminal text are deliberately omitted. This is an
operator-reported device observation, independently checked for exact
test status, not a GitHub-hosted device run, signed attestation or proof
of arbitrary future builds.

- Samsung Fold 8, reported model `SM-F971U`, Android 17 (API 37),
  `arm64-v8a`. This is not the earlier XCover 7 Pro target.
- Exact successful [push packaging run](https://github.com/jdawg867/anvildesk/actions/runs/52394400835),
  attempt 1, [artifact 18092865028](https://github.com/jdawg867/anvildesk/actions/runs/52394400835/artifacts/18092865028).
  The archive was independently downloaded and its SHA-256 and all
  internal file hashes matched. Exact APK/JNI hashes and signer
  certificate are in the record. The PR packaging artifact has a
  different debug signer; it is **not** interchangeable.
- All 7 push and 45 PR workflows on the tested commit passed, including
  both x86_64 emulator suites and both ARM64 package-only jobs.
- D3G initially stopped before installation because Samsung's package
  manager rejected the trailing stdin dash. Its cleanup reported PASS.
  D3G-R1 instead pushed the exact APKs to a unique temporary directory
  and used explicit path, test-only, no-replacement installs.
  D3G-R1 reported all six cases PASS, cleanup PASS, exit 0.
- D3H reverified the same archive and APKs, obtained explicit operator
  approval, and repeated each six-case suite in a clean installation.
  Each cycle reported verified staged/installed hashes, exact six starts
  and six matching successes, instrumentation result -1, removal of
  both diagnostic APKs, and removal of its scratch directory.

| D3H cycle | Exact suite | Cleanup | Reported runner seconds |
|---|---|---|---:|
| 1 | 6/6 | PASS | 1.511 |
| 2 | 6/6 | PASS | 1.551 |
| 3 | 6/6 | PASS | 1.413 |
| Total | 18/18 | PASS | — |

The six cases exercise supervisor death and native revocation, death
before native claim, death before mapping publication, exact two-peer
retirement, the three-participant recovery gate, and a fresh supervisor
and peers with independent backing. The timing values are observed test
runner durations, not performance measurements or watchdog bounds.

The D2 standalone AHardwareBuffer transfer and EGL fence/readback
evidence is separate; it does not render that buffer in a real Lorie
renderer. The earlier ART registration diagnostic is also separate.
Neither is evidence of running the complete Xlorie DSO.

## Current production boundary — inspected at the tested commit

- `M8NativeLoadingPolicy.evaluate` returns NOT_AUTHORIZED and
  `mayLoadLibrary` unconditionally returns false.
- The manifest declares `:m8x11` disabled and non-exported.
  `M8X11ProcessService` has only a versioned read-only transaction and
  stops start requests with START_NOT_STICKY.
- `app/build.gradle.kts` rejects the production-candidate option
  unconditionally. The opt-in ARM64 process diagnostic includes only
  `libm8_epoch_role_diag.so`; it does not package Xlorie.
- The source-locked real Lorie role candidate separates command-only
  server registration from renderer view/activity registration in
  `m8CompileOnlyOnLoad` and requires a preclaimed process-local role.
  Its actual exported JNI_OnLoad is still the unconditional JNI_ERR
  stub. There is no executable reviewed loader for this body.
- Latest [watchdog candidate link job](https://github.com/jdawg867/anvildesk/actions/runs/52394410697)
  reports ARM64 link, private static C++ runtime and inspected
  JNI_OnLoad denial PASS, but backend runtime verified=false and
  APK packaged=false. Latest [production boundary job](https://github.com/jdawg867/anvildesk/actions/runs/52394410801)
  reports policy sealed, secondary service disabled and native load
  authorized=false. Those are real CI log observations for the **tested**
  source, not a newly executed physical Xlorie test.

## Remaining gates in order

| Gate | Status after D3I | Required proof |
|---|---|---|
| Diagnostic exact process identity, revocation, stale epoch denial, fresh backing | PASS for tested APK | Keep exact Binder death, quarantine on transport loss, one-shot admission, all three exact deaths and independent backing. Do not equate same-UID/PID with production authentication. |
| Real role-specific Xlorie bootstrap and DSO constructors | BLOCKED | Audit the actual ELF init/init-array and transitive dependencies, static C++/NODELETE lifetime and process-local role claim. Design a diagnostic-only, explicit admission/registration root with denied defaults; compile/link it without executing it. |
| Real ART role-partitioned registration/rollback | BLOCKED | Separate, test-only package and disposable role processes, verified classes/descriptors, wrong-role/no-admission rejection, global reference and exception rollback, actual load and failure evidence only after a separate reviewed authorization. |
| Native Xorg start/stop and exact Android ownership | BLOCKED | Prove readiness rather than a thread return, reviewed supported stop/join or terminal isolated-process retirement, exact three-party death watches and no reuse of uncertain globals/backing. Never infer death from EOF or PID; do not adopt host waitpid for Android services. |
| Real renderer/Surface/AHB/EGL lifecycle | BLOCKED | Actual owned-looper callback admission, thread-local JNIEnv, stale handle/FD rejection, callback and worker join, cleanup on failures/rotation/disconnect and complete peer retirement on Android; then demonstrate a fresh mapped frame, not simply separate AHB and EGL probes. |
| Authenticated guest display/input and production promotion | BLOCKED | Validate guest X11 connection and I/O under explicit control, app/rootfs isolation, repeated physical recovery and teardown, signed release artifact and reviewed change to production authorization. |

No in-process restart, automatic production restart, renderer reconnect,
direct flip or opaque DRI3 import is permitted. The watchdog's bounded
user-space containment is not proof that a wedged kernel/driver can be
stopped; NODELETE/process lifetime is not evidence of safe dlclose or
reload. A candidate load may run constructors even before JNI
registration; successful linking alone cannot justify it.

## Next: M8-10D4A — compile-only bootstrap boundary

Design and inspect a separate diagnostic loader/role bootstrap contract
while the real Xlorie JNI_OnLoad remains sealed. A Java System.loadLibrary
call would invoke JNI_OnLoad before a Java caller can claim a role in
that DSO; using dlopen as a shortcut likewise risks executing
initializers before admission. Review a controlled role-bound entry
strategy, actual link/export/constructor inventory, dependency closure,
deny paths and regression fixtures first. No APK execution or physical
device action at D4A. Only a separate review may authorize a later
diagnostic real Xlorie load.

The record verifier checks schema, pinned artifact identities and exact
six-case/three-cycle evidence consistency and rejects any production
authorization. The existing promotion-block workflow reruns the actual
Java policy/service guard and mutation tests. Neither verifier grants a
loader permission or re-executes a physical device test.

`M8_D3I_OPERATOR_REPORTED_PHYSICAL_DIAGNOSTIC_ACCEPTED=true`

`M8_D3I_REAL_XLORIE_LOAD_AUTHORIZED=false`

`M8_D3I_PRODUCTION_NATIVE_LOAD_AUTHORIZED=false`

`M8_D3I_PRODUCTION_RESTART_AUTHORIZED=false`
