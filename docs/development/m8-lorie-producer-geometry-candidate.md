# M8-10C3C3C1 — real X server GPU producer geometry candidate

Base: M8-10C3C3B, commit `99e2fc673594638283e4a1639e13746e41f4afb8`.
Upstream remains pinned to `fa3a8b430e2896a19f44c99a9cb056254615ae06`.
This candidate is applied only to the isolated upstream tree during CI. It is
not integrated into the installed application or authorized for device load.

## Admission changes

- Preserve 32-bit Present destination offsets up to the producer admission
  gate; only narrow after the signed 16-bit wire range check.
- Use the consumer's bounds policy for source/destination sizes, strides,
  distinct nonzero IDs, rectangles and cursor pixels. Unsupported clipping
  and offsets fall back to the existing CPU copy path.
- Reject full/invalid ring distance, exhausted serial space and impossible
  completion serial before conversion or registration. Observe the read
  index with acquire ordering; publish the completed entry with release.
  Return a locally selected serial, never reread a published shared slot.
- Check successful serialized local buffer transfer for both source and
  destination, including root, before acquiring deferred-copy references.
  Recheck connection and surface availability. This is not a peer-import ACK.
- Reject zero or future completion serials. Recompute cursor metadata from
  the actual fallback cursor and hide invalid images rather than using old
  dimensions with new pixels.

## Evidence

CI runs portable C/C++ compilation, deterministic 100,000-case parity
checks against the real receiver helpers, explicit boundary and wrap cases,
source digest drift rejection, an actual pinned NDK ARM64 Xlorie link, and
linked producer symbol checks. The workflow retains all prior staged host
checks. The link is not executed; no APK is built or installed by this workflow.

## Remaining safety gates

This is admission hardening, not a completed GPU producer or a runtime guarantee.
The upstream pending reference model still derives the source from the
current pixmap on acknowledgment, does not own the root destination for
the queued copy's full lifetime, and can release or complete on failed
Present requeue/surface loss before proof of GPU completion. A successful
socket transfer does not prove renderer import; disconnect can race
publication. Old queue entries/serials must not survive into a replacement
generation without proven retirement. Existing CPU-access and peer mutex
paths also require ownership and failure-path review.

Next M8-10C3C3C2: exact per-copy source/destination reference ledger,
generation-scoped completion and cancellation, retired queue handling and
Present requeue/scrap correctness. Then resolve CPU access and server-side
peer mutex failures before any runtime authorization.

M8_GPU_PRODUCER_RUNTIME_VERIFIED=false

M8_NATIVE_LOAD_AUTHORIZED=false
