# M8-10C3B2B — Real graphics cleanup candidate

Base 9a6c47ef30630262ed303fd92f1ef465407ae926: 31/31 PR workflows
and 3/3 push workflows passed. PR #21 remains draft.

The pinned activity.cpp/renderer.cpp/lorie.h transform adds a graphics
cleanup scope inside the attached GPU pthread, before its JVM detach guard.
It runs even on partial startup failure. The same ordered cleanup path
releases GL buffers/programs/cursor texture/FBO, mapped active and pending
state, unbinds EGL, destroys distinct EGL surfaces and context, releases EGL
thread ownership, releases native-window references, and finally releases the
default ImageReader or Java Surface/SurfaceTexture and their scoped JNI refs.
It deliberately does not terminate the process-wide EGL display. Shader IDs
created for program linkage are also released on success and failure.

ImageReader windows are borrowed from the reader and acquired once;
ANativeWindow_fromSurface already returns an acquired reference. The
renderer holds one default window reference and one for each real/pending
window. Failed EGL surface transitions preserve the unreleased handles;
GL work is suspended when the context cannot be made current. Active and
pending mapped state, and active/default EGL surfaces, use alias-aware
cleanup to avoid duplicate unmapping/destruction.

The worker cleanup result is read only after join. A reported retained
graphics cleanup failure blocks final retirement, even for a joined worker.
A startup failure with no published Java handle is quarantined rather than
destroying potentially live resources or terminating in the cleanup path.
The quarantine is process-lifetime, not a retry mechanism for EGL after its
owning pthread exits. This is deliberately conservative.

Host tests exercise ordered early-return cleanup, injected failures at each
stage, alias success/failure and partial retirement. GitHub additionally
composes and links the real ARM64 source; no device execution or package
loading. Host mocks do not establish Android driver behavior. GL deletion
and upstream LorieBuffer_release do not report all driver failures, native
ImageReader listener retirement must be confirmed on-device, and the
Java global-ref failure/low-memory path may rely on framework reclamation.
Remaining graphics shared-state races and generation affinity, inbound
framing/ancillary failures, callback/UI dispatch and Java retirement
acknowledgement remain open. No native loading is authorized.

Next: 10C3C shared-state and incoming protocol safety, then guarded runtime
validation after outstanding JNI/Java integration gates.
