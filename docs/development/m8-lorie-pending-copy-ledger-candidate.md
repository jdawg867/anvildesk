# M8-10C3C3C2A — exact GPU copy ownership and generation seal

Base: passed M8-10C3C3C1, commit `05bf87d9930c34287e85a8483ec42d65d32ec785`.
The upstream pin remains `fa3a8b430e2896a19f44c99a9cb056254615ae06`.
Changes are candidate-only migrations in an isolated upstream tree.

## Implemented

- A bounded, 32-record X-server-owned ledger retains the exact source and
  destination LorieBuffer references, including root, before a ring entry
  can be published. Admission fails if the ledger is full, serials do not
  advance, buffer identities are invalid, or the generation is sealed.
- The renderer's fence-backed completion watermark collects records once.
  It does not depend on current pixmap private data, a per-vblank pointer,
  or the old root's lifetime. Wrong-generation, regressing and future
  watermark values release no records.
- Pixmap destruction defers renderer removal for each buffer until its
  final pending ledger record completes; only then can it unregister and
  drop the last retained reference. Root GPU access checks the actual
  buffer's pending count rather than a global root count.
- Reference acquisition now uses the same 16-bit atomic width as actual
  LorieBuffer refcount storage and release.
- Reap on completion notification, server redraw, periodic server timer,
  submission and retirement. Forced Present acknowledgement can only
  request collection; it cannot release an unfenced record.
- The first renderer to receive the mapping binds the ledger to one generation, even if it never publishes a copy.
  Retirement seals that queue without treating socket closure or loss of
  a surface as a fence. Renderer replacement is denied while any record
  is unresolved or the ring is not proved empty. A fully drained old
  mapping can be handed to a replacement renderer, but its GPU-copy
  producer remains sealed for the rest of that X-server process.

## Verification

Host assertions exercise exact buffer retention across pixmap destruction
and root replacement, duplicate ACK, wrong-generation and future ACK,
regression, ledger exhaustion and slot reuse, multiple simultaneous
references, final deferred unregister, disconnect seal, delayed fence and
replacement denial/admission. CI runs C/C++ compilation, ASan/UBSan host
checks, all prior host steps, source digest and drift guards, actual pinned
ARM64 NDK link, and linked owner-function checks. No native load or APK
installation.

## Deliberate limitations / next checkpoint

The sealed queue policy is deliberately conservative: unresolved GPU
work may retain buffers and prevent reconnect until the old mapping
reports definite completion. Even after a drained reconnect GPU offload
stays disabled, since fresh generation mapping and old worker quiescence
are not yet established. A server restart clears the candidate process
state; it is not a proof of peer GL retirement.

M8-10C3C3C2B must reconcile the actual Xorg Present requeue, scrap/destroy,
idle fence and notification lifecycle with ledger completion. In this
intermediate candidate, the legacy Present call sites may still report
idle or success prematurely; they no longer force-free the retained
buffers, but buffer retention alone does not prevent client reuse.
Separate CPU-access and cross-process mutex failure-path ownership
remain unresolved. The existing fence publication is assumed to be from
the original mapping/worker; adversarial peer writes are not authenticated
by the serial ledger. Fresh shared mapping and end-to-end renderer
quiescence will be required before reconnect is runtime-authorized.
This is not evidence of working physical GPU retirement.

M8_PRESENT_IDLE_RUNTIME_VERIFIED=false

M8_GPU_PRODUCER_RUNTIME_VERIFIED=false

M8_NATIVE_LOAD_AUTHORIZED=false
