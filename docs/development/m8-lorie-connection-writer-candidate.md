# M8-10C3B1 — Shared connection writer candidate

Base fda7223ab53ce2f540128a42a5df62584e375041: 29/29 PR workflows
and 15/15 push workflows passed. PR #21 remains draft.

The pinned transform composes the existing 10C3A source changes with
the actual upstream renderer.cpp and lorie.h. It replaces the volatile
shared descriptor pointer with a stable writer initialized before renderer
thread creation. The original connection owner continues owning the fd;
callbacks read through their immutable fd binding. The writer serializes
all JNI input frames (including clipboard/window payloads) and GPU copy
completion writes. A generation snapshot rejects stale sends after reuse.
Retirement revokes write admission before shutdown, join and descriptor
close. No gate lock is held while invoking Java or renderer operations.

Bootstrap preserves the existing event plus one '!' SCM_RIGHTS byte,
using nonblocking sends before publishing write admission. The stream
writer uses one nonblocking sendmsg per frame and shuts down/revokes on
failure or partial transfer instead of appending to a corrupted stream.
That is deliberately fail-closed, not a final backpressure policy: slow
consumers may disconnect rather than queue input. Unicode writes retain
their original generation, bound decoding to the passed array, and release
JNI array elements even on failure.

The host test exercises two concurrent producers, exact descriptor reuse,
stale-generation rejection, partial/backpressure and peer-close handling,
and the real bootstrap descriptor transfer. The GitHub workflow repeats
the host test, composes and links the sealed ARM64 candidate, and inspects
its native-load denial stub. Host and link tests are not GPU runtime proof.

Next (10C3B2): renderer worker creation/join/cleanup and remaining graphics
state ownership. Inbound protocol framing and ancillary receive error
paths remain unverified; shutdown may expose existing failure paths.
GPU completion notifications originating in old graphics state still need
generation/state-affinity validation. Java UI dispatch, connect handoff
and retirement acknowledgements remain open. Native loading, packaging
and device execution remain explicitly denied.
