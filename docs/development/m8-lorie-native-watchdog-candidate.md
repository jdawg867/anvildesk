# M8-10C3C3C3C — native backend blocking containment

Predecessor: M8-10C3C3C3B, 6568c16483c6beda62a67953db11e4f7c41b8444;
all 43 push and PR workflows passed. This stage is host/source/ARM64
link-only. JNI_OnLoad denial, no packaging and no physical device access
remain mandatory.

## Containment contract

A native platform call can ignore a user-space polling deadline. The new
process-local monitor is independent of Xorg, renderer, registry, EGL,
JNI, peer and socket locks. A bounded 64-slot table tracks each exact
thread-owned monotonically ticketed operation using CLOCK_MONOTONIC.
Nested/concurrent scopes do not clear one another. A stale token, wrong
thread, slot exhaustion or monitor setup error fails closed. A late return
cannot silently disarm an expired deadline. The monitor performs only
bookkeeping and pthread clock/condition operations; it never attempts
thread cancellation, fake completion, peer unlock, driver cleanup, logging
or reconnection. Timeout terminates the process with _exit, not a return
from a blocked call. Exit classes:

| Code | Operation class |
|---|---|
| 120 | Control, startup, active callback |
| 121 | CPU buffer mapping/conversion |
| 122 | Resource allocation/release |
| 123 | Handle/protocol transfer |
| 124 | Graphics/fence/draw |
| 125 | Owner retirement/join |
| 126 | Invalid watchdog ownership, setup or inherited process |

Candidate outer budgets: CPU/resource 5 s, active transfer 4 s, graphics
8 s, control/retirement 12 s. Existing 250 ms peer-admission, 100 ms
EGL fence wait and 3 s framed I/O policies are not relaxed. The watchdog
covers actual buffer, GPU worker, JNI owner, shared-state, server connection
and condition-signal sites, with no armed startup lease during true idle.
The worker's startup lease is rearmed for retirement cleanup only after
the active loop exits. The process-lifetime detached monitor necessitates
NODELETE on the linked candidate DSO; do not attempt dlclose/reload.
Fork children may exec, but must never use inherited monitor state.

## External DRI3 restrictions

The legacy opaque client-socket AHardwareBuffer receive/handshake is denied
before any client-controlled write or native receive. Using a hard process
deadline there would create an avoidable client-triggered shutdown path.
Raw FD import requires one valid FD, 24/32-bit depth, 32 bpp, aligned
geometry and a pre-existing F_SEAL_SHRINK seal on an O_RDWR regular FD of
sufficient extent. No seals or flags are mutated on client-owned descriptors.
Missing seal support fails closed. A sealed extent is NOT proof of client
fence discipline, alias identity or safe CPU writes. Imported/borrowed
backing remains excluded from GPU offload; direct flips and renderer
reconnection remain denied. This can reject previously functioning DRI3
clients and is deliberately not a feature-complete production candidate.

## Test and recovery boundary

Host tests run real child processes that block in read or join, nested and
concurrent leases, stale slot/foreign-thread rejection, capacity exhaustion,
C early-return cleanup and post-fork rejection. A host supervisor experiment
owns and reaps both peer children: after the watchdog kills the lock owner,
the old shared mutex remains busy and a live peer still maps it. Only
after both exact children are reaped does the test allocate a distinct new
mapping; it never resets or unlocks the old mutex. A sealed memfd test
verifies geometry, extent, alignment and shrink denial. ASan/UBSan check
the actual host implementation; leak detection is deliberately off for
these _exit/process-lifetime tests.

Android process ownership is not the host waitpid model. Automatic restart
and real renderer quiescence remain unauthorized. This is process fail-stop
containment, not safe in-process exception recovery or a guarantee of
termination when the kernel/driver or scheduler is wedged. Monitor startup
itself and uninstrumented calls are not proven bounded, suspend time is not
included by CLOCK_MONOTONIC, and the proposed budgets/overhead require
device measurement. A timeout could stop the entire hosting process, even
if it was merely slow, and valid runtime cleanup is not claimed.

Next: M8-10D1 isolated runtime harness/process-ownership gate: narrow the
execution boundary to disposable processes, verify exact exit/reap and fresh
mapping, and obtain device evidence before any authorized native loading or
restart/reconnect/flip/opaque import enablement.
