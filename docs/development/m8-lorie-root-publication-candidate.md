# M8-10C3C3C3B — root publication and mapping retirement

Predecessor: M8-10C3C3C3A (5caf1ede9e0e478b4e99c40cce1f7f3da87930c3),
42/42 workflow runs passed. This candidate extends the cumulative host/source
and pinned Android ARM64 link-only workflow; it never packages or loads Xlorie.

## Root publication

The X-server thread keeps an independent reference to the exact published
root backing, including when EXA destroys its pixmap. Pending-copy ledger
collection must also respect that ownership. A change requires a successfully
transferred buffer, the current generation, a drained GPU ledger, and the
shared peer mutex. The server publishes the atomic root ID before releasing
that mutex; the previous root reference and any deferred unregister are
handled after publication. The renderer must revalidate the exact ID while
holding the same mutex before consuming a draw request or sampling the
backing. Missing/mismatched buffers cannot acknowledge a request, and the
renderer must not resurrect a removed root. Resize allocates the candidate
and scratch GC before mutating screen state and publishes after the old
screen contents are copied into the replacement.

## Explicit restrictions

* Direct Present flip is disabled in both check and execution callbacks.
  Unexpected after-flip or unflip is fail-stop, not fake idle completion.
  The existing fenced GPU copy and ordinary software Present copy paths
  remain. Imported or borrowed backing is excluded from GPU copy offload
  because distinct IDs are not proof of physically distinct allocation.
  This is a conservative candidate, not full alias-aware acceleration.
* The shared mapping is spent when the first generation is bound, even if
  transmission is interrupted. Retirement quarantines it; no second peer is
  admitted even when the copy ledger is empty. Reconnection needs a new
  process/mapping and verified previous-peer quiescence. An actual peer-idle
  protocol is required before relaxing this gate.
* CPU/backend failures continue to use the predecessor fail-stop policy.
  The 250 ms peer/fence budget does not bound Android's native buffer lock,
  unlock, handle-transfer, EGL or socket/platform calls. Controlled recovery
  and native blocking isolation remain unimplemented. The CPU fallback for
  imported buffers needs device testing (including client fences and alias
  behavior). This checkpoint is not proof of Android runtime correctness.

## Validation

The host test covers exact retained root references during replacement,
pixmap retirement, failed and stale publication, a renderer snapshot raced
against root replacement under a real mutex, atomic draw request consumption,
all imported/borrowed admission combinations and irreversible mapping claim.
Exact predecessor source digests and negative controls guard the actual
four-file migration; the pinned Present flip contract is checked before
the ARM64 link. No native load, physical device access, merge or production
authorization. Next: native/backend blocking and peer lifecycle recovery
design/validation before runtime integration and before restoring flip or
reconnect.
