# M8-10C3C3B — X server outgoing transaction and connection candidate

Parent: 0dd6c4247bd6158c90a029b8441cc04ab7c56f79 (35 pull-request,
2 push workflows passed). All transformations target pinned upstream
fa3a8b430e2896a19f44c99a9cb056254615ae06. The prior renderer, receiver
and server-receive transformations and source drift gates are preserved.
JNI_OnLoad remains JNI_ERR. No native load, packaging or execution.

## Transport and ownership

- The server slot owns one nonblocking, CLOEXEC socket endpoint and an
  increasing pointer-width generation. Only a vacant slot accepts a
  replacement. The Java endpoint retains its blocking policy; Android
  ParcelFileDescriptor.fromFd duplicates it, and native closes its own
  original rather than ambiguously transferring ownership on exceptions.
- One mutex serializes entire event transactions, including clipboard
  tails, shared-state descriptors, and graphics handle payloads. Exact
  nonblocking sends use the same 3-second monotonic deadline per
  transaction and MSG_NOSIGNAL. Send failure aborts admission and
  shuts down, but retains the fd until input unregistration and queued
  X-server retirement. The opaque AHB call is on a nonblocking socket
  with thread-local SIGPIPE masking, checked result and deadline check;
  its internal driver/library progress is not independently bounded.
- Strict buffer transfer retains the pinned native wire record length
  but zeroes sender pointers, list links, GL handles, and other local
  fields. Metadata, fd extents, AHB description and format are checked.
  Buffer IDs begin at 1, are allocated atomically without wrap/reuse, and
  zero is rejected by sender/receiver. Registry membership stores IDs
  only, commits after successful transfer, and clears on retirement.
  Registry capacity is a conservative 4096 entries; exhaustion faults
  the connection rather than allocating unbounded state.
- The input callback's registration cookie is the generation, so even
  reuse of the same numeric fd cannot admit stale reads. The callback
  initiates shutdown, checks InputThreadUnregisterDev, then queues
  retirement on the X-server thread. Retirement uses an input_lock
  barrier outside the slot mutex, disables clipboard sync, releases the
  wakeup mapping, and closes only the matching retired fd. Failed
  unregistration or failed queue admission quarantines the interrupted
  slot and refuses replacement; a recovery/retry policy is still needed.
- Queued screen/touch/key/clipboard/sync/GPU/lock/wakeup work validates
  the ticket when dispatched, freeing stale malloc payloads and closing
  stale descriptor payloads. Wakeup-condition mapping occurs on the
  server thread without a second untagged queue hop. All four producer
  signals and mapping replacement/reset share a local mutex, preventing
  unmap during a signal. The placeholder is restored on retirement.
  Immediate X input events already admitted to Xorg's own queues and
  device key/button release reconciliation are outside this gate.

## Evidence

Host tests use real Unix socket pairs and concurrent threads: 128
header/payload/FD transfers, strict frame boundaries, registry
idempotence and cap, SIGPIPE suppression for both send paths,
backpressure deadline, numeric FD reuse/stale-generation rejection,
failure retaining fd, retirement closure, ID exhaustion, and C header
compatibility. Pinned source transformation and negative controls run
before ARM64 link; the pinned Xorg input callback lock, level trigger
and registration return types are checked in CI. No Android runtime
test, Xorg event loop execution, Java retirement acknowledgement, or
driver validation is represented by host/ELF results.

## Remaining gates

Confirm Xorg asynchronous unregister/removal behavior and queue lifetime
on real Android; input_lock barrier and generation comparison are not
an independent platform removal acknowledgement. Registration failure,
failed unregistration/queue quarantine recovery, Android fromFd API
behavior and AHB transfer backpressure must be exercised on device.
The old shared graphics state is reused across replacement; GPU producer
geometry, pending-reference accounting, queue generation/reset, cursor
fallback and shared mutex/CPU-access ownership are still C3C. No
successful GPU fence or buffer-lifetime guarantee follows from socket
shutdown. Keep runtime disabled until these and Java acknowledgement
are addressed.
