# M8-10C3C3A — X server inbound protocol (link-only)

Accepted parent: e2e0da028cbcce1d8f4b29a67ad5b0aa5f11405c.
34 pull-request and 7 push workflows passed. The source chain still uses
the pinned termux/termux-x11 fa3a8b430e2896a19f44c99a9cb056254615ae06 tree.
The new patch pins the already transformed cmdentrypoint.cpp and original
InitOutput.c at exact SHA-256 values and rejects drift. It leaves the
production JNI load gate closed. No Android library execution or packaging.

## Change and verification

- Read the entire fixed event header, exact bounded string tails, and
  exactly one wakeup-condition fd via the shared strict receive helpers.
  Never read a frame tail using the global conn_fd. The same monotonic
  3-second deadline covers the callback's maximum eight-frame batch.
  Unknown/wrong-direction, malformed, timed-out or truncated frames enter
  the existing input-thread disconnect path. Callback fd comparison is
  not a complete connection-generation or synchronization mechanism.
- Limit the display name to the fixed server storage (1023 bytes + NUL);
  allow no-resize requests, otherwise 64..16384 px and at most 256 MiB of
  nominal RGBA pixels, refresh 0..1000 Hz. Clipboard cap is 4 MiB, the
  same as renderer. Relative/absolute pointer coordinates are finite and
  within +/-1048576; check event enums, key codes, Unicode scalar values,
  stylus and mouse flags, and lock-state bits. Validate allocation and
  work-queue admission before transferring ownership. Guard unavailable
  devices and mode results in the input/configuration paths.
- Strictly receive a CLOEXEC wakeup fd, require writable access and a
  sufficient backing extent before enqueueing and again before mmap.
  Close on enqueue or mapping failure; do not change the old mapping on
  mapping failure. Opaque process-shared pthread object contents, peer
  truncation after checks, work-item generations, and condition-variable
  retirement remain unverified.
- Host tests cover real fragmented socket headers and tails, two
  consecutive frames, oversize/overflow rejection, incomplete timeout,
  partial EOF, empty text, strict unexpected ancillary data and field
  bounds. CI builds and inspects the real ARM64 Xlorie link candidate
  after all preceding migrations; link success is not runtime validation.

## Source audit / next checkpoints

| Area | Observed in pinned source | Disposition |
|---|---|---|
| Input framing | Single read and unchecked tail lengths; raw screen-name pointer | Candidate patched here |
| Server sender | Independent unchecked writes for event and clipboard or buffer handle; unchecked ancillary/AHB transfer result; SIGPIPE exposure | C3B serialize outgoing transactions and handle transfer failures |
| Server ownership | Global volatile fd; replacement overwrites it; input error closes and edits registration list, while server also sends/lists buffers; queued work lacks generation | C3B explicitly audit and stage retirement ownership; current callback guard alone insufficient |
| Wakeup cond | Deferred mmap/swap/unmap with no generation association | Extent and enqueue cleanup here; C3B/C3C generation retirement |
| GPU producer | Acquire-publish is incomplete (plain read index); rectangle geometry not preflighted to receiver's strict rules; no serial overflow guard; state retained across replacement | C3C validate publisher and reconcile queue generations and pending refs |
| Cursor producer | Oversized cursor substitutes rootCursor but cached bits pointer still references the old cursor | C3C recompute after fallback; verify producer and consumer dimension agreement |
| Server mutex/CPU access | Shared mutex repair and timed acquisition are legacy; failed buffer lock can return after acquiring root mutex | C3C audit locking and access ownership |
| GPU disconnect | X Present may fall back on disconnect even when GPU completion unproven | Explicit device/lifetime validation required before enablement |

The reader still uses the existing input-thread retirement path; it does
not solve cross-thread fd reuse, registered-buffer list races or stale
queued X work. The finite callback loop assumes readable notifications
will be delivered again for remaining data; test real input-thread event
delivery and latency (a stalled frame can occupy the input thread for up
to 3 seconds). Input limits are conservative candidate decisions and
must be tested against real Android keyboards, stylus, display and
clipboard workloads. No production load is authorized.
