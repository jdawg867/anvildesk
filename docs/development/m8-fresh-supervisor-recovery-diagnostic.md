# M8-10D3E — fresh three-process epoch recovery

This opt-in diagnostic extends the D3D controlled supervisor-death tests.
It is not a production Xlorie restart path.

## Admission and retirement

- The diagnostic controller composes the existing two-peer gate with the
  exact supervisor endpoint, incarnation and death watch. A live generation
  requires both watched peers and the watched supervisor. Transport loss
  quarantines, never counts as death. A replacement ticket is blocked until
  all three exact death observations arrive, in either tested order.
- The dedicated supervisor explicitly arms one immutable epoch before
  forwarding any role claim or mapping. It inspects both remote peer INFO
  identities and their unclaimed state, watches both endpoints, retains
  the exact role/endpoint/incarnation pair and rejects stale epochs,
  mismatched roles, endpoint substitution and duplicate arm. Its
  process-local arm latch cannot reopen on service-object recreation.
- When the supervisor dies, the D3D peer receivers revoke their native
  ownership before orphan retirement. The coordinator receives exact peer
  death callbacks before starting a new diagnostic generation.

## Runtime test

The new instrumentation case first runs all three old processes with a
shared mapping. It retains the controller's original backing after all
three old endpoints die. A new supervisor and two new peers must report
different process incarnations and bind the new ticket; stale notifications
and old endpoint/role/generation requests are rejected before the new
native claim. After fresh admission, independent reads and writes on the
retained old mapping and on the new backing demonstrate separate memory.
The replacement processes are also explicitly retired at test end.

All four previous D3C/D3D cases remain required. A separate model case
checks exact three-participant death gating, reverse death order, transport
unavailability and stale notifications.

## Boundary

The same-UID controller still originates the diagnostic ticket; this is
not a production authentication protocol. Controlled recovery in the
hosted x86_64 emulator does not authorize production native loading,
automatic restart, reconnect, direct flip, opaque import or physical
ARM64 execution. No normal APK or physical handset is modified.
