# M8-10C3C3C2B — fence-backed Xorg Present completion

Base: M8-10C3C3C2A, `d3c87a96b9e879d4f2fb5cbe7cc60661ce984513` (40/40 GitHub workflows passed).
Termux-X11 remains pinned to `fa3a8b430e2896a19f44c99a9cb056254615ae06`.
The actual Xorg submodule is pinned to `65d790bd208ec380b196eb98f144abb0b32e334d`.

## Candidate changes

- A successful GPU submission retains its existing Present request on the
  exec/window lists. No per-copy timer allocation is required; there is no
  scheduler-failure fallthrough to a false completion or CPU replay.
- Pending requests are handled before the ordinary wait/flip/copy machinery.
  They may be re-executed only for a fence-backed serial. Completion
  notifications, ordinary redraw and the existing periodic timer perform
  bounded ledger polling and recheck. A missing notification cannot by
  itself abandon a request. Rechecks detach before signaling, choose the
  earliest ready GPU serial, and restart traversal after callbacks.
- A superseding request marks cancellation without triggering idle. After
  the fence, it reports Skip rather than Copy. Destination buffer identity
  and destination offsets are revalidated to avoid claiming success for an
  old root/window backing buffer. GPU damage is reported only after the
  fence for the still-matching destination.
- Window destruction aborts list membership, not a nonexistent driver
  timer. If unresolved and an idle fence exists, the already-allocated
  vblank is stripped of its pixmap, screen, window, CRTC, regions and
  notifications and reused as an orphan idle-fence node. The ledger
  retains exact GPU buffers separately. The actual Present fence wrapper
  observes SyncFence destruction; once fenced, the reaper signals it
  without any IdleNotify to the destroyed window, then frees it.
- Remove the legacy forced-ACK hook. Socket disconnect, lost surface,
  requeue failure and vblank discard are not GPU completion evidence.

## Evidence and gates

The candidate uses the same C-compatible decision helper in host tests
and actual Xorg. Tests cover all decision combinations, supersession,
destroy with/without idle fence, destination replacement, wrong/future
generation watermark, late fenced completion, repeated polls, and buffer
reference accounting. These are host protocol-policy tests, not Xorg/GL
execution. CI also validates exact staged-source and submodule pins,
regenerates the four Present patch sections against the actual pinned
sources, reapplies them with zero fuzz and verifies byte-exact output,
tests drift rejection, compiles C and C++ with sanitizers, and links
the isolated ARM64 Xlorie target. It checks actual link symbols and
rejects the removed forced-ACK hook. No APK package or device load.

## Deliberate limitations

A pending copy whose peer never supplies a valid completion can hold its
resources and idle fence indefinitely. This is intentional quarantine, not
a recovery guarantee: disconnect, surface loss and destruction cannot
prove peer GPU quiescence. The prior single-generation seal remains, so a
fresh mapping and safe reconnect/retirement are still required before
runtime authorization. No attempt is made to guarantee the physical
displayed pixels after an occlusion/clip change; identity and offset
checks are a conservative additional guard, not a complete clipping
protocol. Present/SyncFence reentrancy and X-server reset behavior still
require integration/device validation.

Next M8-10C3C3C3: CPU/EXA access ownership and shared peer mutex failure
paths, including ordering with queued GPU copies. Do not advance to
native runtime load before these and generation retirement are proven.

M8_PRESENT_IDLE_RUNTIME_VERIFIED=false

M8_GPU_PRODUCER_RUNTIME_VERIFIED=false

M8_NATIVE_LOAD_AUTHORIZED=false
