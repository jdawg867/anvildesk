# M8-10C3C1 — Real inbound protocol receive candidate

Base 8402c64255dbf8f0ca7bfec19a59cdfdf7a36c41: 32/32 PR workflows
and 3/3 push workflows passed. PR #21 remains draft.

The pinned actual activity/buffer source replaces the renderer's single
read/FIONREAD event heuristic with one complete event per level-triggered
callback. Header and ordinary payload/SCM_RIGHTS reads share a 3 s
monotonic deadline, handle fragmentation/EINTR, and reject EOF, unknown
events and unexpected ancillary data. Disconnect revokes write admission
and shuts down without closing the still-owned worker descriptor.
Clipboard data is capped at 4 MiB and the decoder receives the exact length.

Ancillary fd receive requires the existing '!' byte and exactly one
close-on-exec descriptor, rejecting and closing all delivered unexpected,
extra or truncated rights. The legacy ancillary receive ABI also delegates
to this checked routine, including its use by the server wakeup handoff.
State mapping checks the actual shared-memory extent and closes its fd
before transferring mapping ownership.

The buffer receiver accepts the existing pinned native wire ABI, but
constructs a new zero-initialized local object instead of copying sender
pointers, list links, refcount, GL IDs, fd numbers or lock state. Width,
height, stride, format, total byte count (256 MiB max), FD offset alignment
and actual mapping extent are checked. Hardware handles are received via
the existing Android platform API, then checked against its real dimensions,
stride, format, layers and sampled-image usage; owned handles/fds/mappings
are released on rejection. The receive socket timeout is set to the remaining
deadline for that opaque platform receive and restored afterward. This is
per-syscall, not a proven cumulative platform-call bound. The old void
buffer receive ABI delegates to strict receive; the renderer uses the
explicit success result. No interprocess raw pointer is installed.

Host socketpair tests cover split stream reads, partial EOF, timeout,
shutdown interruption, valid SCM_RIGHTS and CLOEXEC, malformed markers,
extra/truncated rights, unexpected rights on ordinary bytes, missing rights,
descriptor leak checks and bounded layout/extent arithmetic. Host tests
also compile the shared helper as C. CI links the actual ARM64 source
and verifies the load-denial stub; Android native execution is not allowed.

Limitations: the existing peer sends a native-layout wire struct (not a
portable authenticated protocol); a mutable shared-memory backing can
still shrink after the extent check; AHardwareBuffer transport and vendor
driver behavior need physical verification. The server event parser and
sender framing, shared graphics state/cursor/GPU-copy bounds and memory
ordering, duplicate buffer ID policy, Java callback/UI dispatch and
retirement acknowledgements are not runtime-verified. The caps/timeouts
are candidate policies and may need tuning for legitimate large workloads.
No phone operations, packaging or upload of native libraries. Next:
10C3C2 shared graphics state and GPU-copy generation/bounds.
