# M8-10D3D — real supervisor death and interrupted native admission

The opt-in x86_64 emulator diagnostic has three non-exported processes:
server, renderer and a supervisor. The supervisor owns its own local
Binder lifetime token and sends the role and epoch from its own process.
The independent instrumentation controller registers the two peer endpoints
and exact death recipients through M8ProcessEpoch. Neither a PID nor
transport EOF is used as death proof.

The supervisor's exact lifetime-token death recipient sets a sticky
observation before waiting for the peer's Java owner lock. It immediately
attempts the exact lock-free D3B native epoch retirement, then completes
quarantine under the owner lock. A racing admission rechecks the death
observation before and after the native call. The process-local Java
admission latch is consumed even if the supervisor dies before native claim,
so creating a new Service object in the same process cannot reopen admission.

The dedicated diagnostic observer pauses a peer at named stages and allows
the instrumentation to prove actual token death and native inactive state
before the peer resumes. Paused operations are bounded and test-only.

The four exact instrumentation tests are:

- D3C regression: two peer deaths before fresh mapping.
- Supervisor death while both peers have active roles and published mappings:
  both native roles retire without manual quarantine or either peer dying.
- Supervisor death after death-watch installation but before native claim:
  no native claim is attempted on the interrupted peer.
- Supervisor death after mapping a candidate but before publication: native
  role is revoked while paused, candidate is explicitly unmapped, and no
  generation or marker is published on the interrupted peer.

Other active peer mappings remain readable only through diagnostic INFO;
no new ownership or map is allowed. Dedicated peers may retire themselves
as orphans only after exact supervisor death, quarantine and inactive native
state for their own incarnation and generation. The controller requires
both exact peer death callbacks before opening a replacement epoch.

This is controlled diagnostic coverage, not a production recovery protocol.
The three services and pause observer are unavailable in the normal APK.
The test does not prove atomic cross-process publication for every possible
death interleaving, new supervisor startup with a fresh backing or production
Xlorie runtime. No physical device, automatic production restart, native
production load, renderer reconnect, direct flip or opaque import is authorized.

Follow-up: [M8-10D3E fresh supervisor recovery](m8-fresh-supervisor-recovery-diagnostic.md)
adds the replacement-epoch and backing-isolation test; the production boundary is unchanged.
