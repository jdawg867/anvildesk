# M8-10D3C — Binder/native role diagnostic (not Xlorie)

This checkpoint exercises the exact D3B process-role source in the existing
opt-in D3 Android diagnostic. The two non-exported debug services load a
separate x86_64 JNI library, `libm8_epoch_role_diag.so`. It is not Xlorie.
The production APK, Xlorie load stub, and production restart policy are
unchanged. No physical handset is required.

## Protocol

- The instrumentation supervisor uses the existing M8ProcessEpoch gate and
  registers both exact remote Binder endpoints and their death recipients
  before issuing the diagnostic admission transaction.
- Each fixed service role checks its peer incarnation, same UID, positive
  generation, and a live remote supervisor Binder token. The synchronous
  caller PID is only an extra consistency check, not a death signal or
  authorization by PID. The peer links to the supplied token's death before
  claiming its native role.
- The exact native gate allows one process-local role; the bridge binds the
  winning generation before publishing active state. Mapping requires this
  role and generation, the original supervisor token, and no quarantine.
- Transport unavailability is handled explicitly by the test supervisor:
  quarantine both still-live peers and retire their native gates. Existing
  mappings are retained solely for diagnostic INFO. A new claim or map is
  denied. Both exact peer death callbacks (not EOF or PID numerics) are needed
  before a replacement ticket and fresh mapping.
- The fresh peer processes must report new incarnations and successfully claim
  their own native role for the new generation; stale role/generation probes
  from the old ticket must remain inactive.

The native bridge and its host harness exercise wrong role, invalid generation,
concurrent claims, fork inheritance and retirement. Emulator instrumentation
also exercises invalid incarnation, wrong supervisor token, duplicate admission,
pre-admission mapping, quarantine and fresh two-peer generations.

## Limits

This is intentionally diagnostic-only: the service trusts the same-UID
instrumentation supervisor to enforce the two-peer epoch gate before ADMIT.
Binder token death is wired for local failure containment; this checkpoint
does not independently prove the token's hosting process identity, atomic
two-peer startup, or supervisor-death race coverage. No production JNI
registration, X server start, renderer initialization, Xlorie load, automatic
restart, reconnect, opaque import or direct flip is authorized. An emulator
pass does not certify those behaviors or physical ARM64 device execution.

Follow-up: [M8-10D3D supervisor death diagnostic](m8-supervisor-death-diagnostic.md)
adds controlled real supervisor-death cases while retaining this boundary.
