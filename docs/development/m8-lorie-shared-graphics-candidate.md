# M8-10C3C2 — Shared graphics receiver bounds (link-only)

Accepted parent: M8-10C3C1, 89fec40de7a6689acd3e2be4c87592d8652ab8cd.
All 33 pull-request and 2 push workflows passed before this change.

The isolated upstream transform follows the existing migration chain and
pins activity.cpp, renderer.cpp and lorie.h after inbound validation.
It retains JNI_OnLoad = JNI_ERR and does not package, load or execute the
Android library.

## Receiver rules

- Read the single-producer queue counters once with acquire semantics.
  Unsigned wrap is allowed; a distance greater than the fixed eight-entry
  capacity rejects the mapping. Each batch is finite and copied into
  local storage before use. Each entry requires a strictly increasing
  nonzero serial, distinct nonzero buffer IDs, and 1–16 rectangles.
- Resolve receiver-owned buffer descriptions, validate stride and both
  source and translated destination bounds with widened arithmetic, and
  reject missing or aliasing texture IDs before copy draws. Check the
  framebuffer status before use. Only publish completion after a
  successfully signalled fence; a fault suppresses completion even for
  earlier entries from the same batch.
- Cursor dimensions and hotspot are captured under the cursor mutex.
  The fixed 512x512 RGBA backing capacity limits the byte count; upload
  only a checked receiver-owned pixel snapshot, then use its cached
  dimensions. Invalid cursor metadata or allocation failure hides the
  cursor until another valid update.
- Root selection is rechecked under the peer lock. Renderer-only
  acquisition uses a monotonic 250 ms trylock deadline, without
  overwriting or reinitializing peer pthread state.
- A fault stops shared graphics work for this mapping and aborts only
  its captured writer generation after attempting outstanding fences
  and releasing acquired peer locks. The owner retains the descriptor
  until reader retirement/join. Fresh mapping adoption clears the fault
  and cursor cache. Host tests verify stale-generation rejection and
  descriptor ownership.

## Limits and next gate

These are receiver-side checks, not a hardened hostile-peer IPC
boundary. Shared backing may still be modified/truncated by another
process, pthread object contents are trusted platform ABI, producer
serialization and synchronization need independent audit, and a
timed-out driver fence does not prove GPU work retired. No success
serial is sent on timeout; actual GPU/resource lifetime and Android
callback/Java retirement acknowledgement remain unverified.
Strict rectangles, distinct texture IDs, hotspot validation and the
250 ms mutex / existing 100 ms fence policies may reject real device
cases and require testing; no production enablement is authorized.
Host bounds, wrap, contention and socket tests plus actual ARM64 ELF
linking are the current gate. Physical-device graphics tests remain
pending.
