# M8-10C3C3C3A — scoped CPU access candidate

Builds on M8-10C3C3C2B (Present fence-only completion). This is an isolated
host/source/ARM64 link checkpoint, not a runtime or packaging authorization.

## Contracts

- Each actual EXA PrepareAccess has an exact per-pixmap lease recording its
  acquired LorieBuffer map and process-shared mutex. FinishAccess unmaps before
  releasing precisely that mutex. External storage is borrowed, not unmapped.
  Persistent hardware/FD CPU mappings outside the lease are removed, including
  the diagnostic drawing path.
- Shared CPU admission drains the exact pending GPU serial ledger before taking
  the peer mutex. Regressing or future completions, a retired generation, and
  unresolved fences do not authorize access. A nested shared lease never waits
  for GPU progress while holding the peer lock. GPU submission is blocked
  during CPU leases.
- Peer mutexes use bounded monotonic trylock, with a sticky shared fault on
  timeout or invalid ownership. No timeout or disconnect permits reinitializing
  a live process-shared mutex. Renderer/server share that fault, and a faulted
  generation cannot admit a new renderer or further GPU copy submissions.
- Backend mapping validates API return/pointer and keeps uncertain unmap
  ownership quarantined. Conversion does not publish an AHB replacement until
  copy and unmap complete. Destruction/root replacement cannot erase a live
  lease.
- Pinned Xorg EXA falls back to software rendering after driver PrepareAccess
  failure and has a void wrapper which discards the result. The candidate
  therefore deliberately fail-stops the X server on an ambiguous lease/fence
  failure instead of returning false and permitting unknown CPU access.
  This is not a production recovery mechanism.

## Validation and remaining gates

The exact pinned source transformation rejects drift. The new host tests
exercise nested recursive ownership, independent borrowed storage, failed and
null mapping, retained failed-unmap ownership, real process-shared contention,
sticky failure and bounded completed-serial waiting; C and C++ compilation and
the accumulated previous M8 host/source/ARM64 link gates are required. The
250 ms admission budget is conservative, not a verified Android latency
guarantee; AHardwareBuffer lock/unlock and other native backend calls may still
block beyond it. A healthy slow peer may trigger fail-stop.

M8-10C3C3C3B must address root/flip/unflip publication and retirement ordering,
imported aliases and peer generation/quiescence, plus native/backend blocking
and controlled recovery. Actual Android CPU/GPU fence behavior, device
lifecycle, runtime performance and fault recovery remain unverified.

No APK packaging, loading or installation, no physical device operations and
no merge. The build emits M8_CPU_RUNTIME_VERIFIED=false and
M8_NATIVE_LOAD_AUTHORIZED=false.
