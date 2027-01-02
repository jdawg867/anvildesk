# M8-10C3B2A — Real GPU worker startup and join candidate

Base eb1ef70889107e301de7670163c058a88c59bdc4: 30/30 PR workflows
and 3/3 push workflows passed. PR #21 remains draft.

The actual renderer previously treated a non-null EGLContext as proof of
thread creation, ignored pthread_create/pthread_join status, and entered
its first condition wait without locking the mutex. It also detached only
on the normal render-loop exit.

The new candidate uses a separately tracked pthread owner. Creation,
startup readiness, exit and join are distinct. Startup must acknowledge
successful initial EGL surface/context, shaders and texture before a
native renderer handle is published. Early startup returns signal failure
and detach from the JVM if attached. Local sync creation is tracked
individually. The thread enters its loop with stateLock held and broadcasts
change completion to waiting operations. Native GPU thread reentrant
renderer access/init/destruction is denied to avoid self-waits.

Renderer destruction signals stop, requires a successful join, and only
then retires the wakeup mapping/fd, initialized local synchronization
objects and renderer-owned JNI global refs using the current caller's
verified environment. Failed join or local synchronization teardown
retains the retired instance for external retry, including view refs.
The process-shared condition is not destroyed while a disconnected peer
may retain a mapping. The existing void Java retirement protocol still
does not provide retry acknowledgement.

The host test uses real pthreads and explicit failure injection: failed
create, early exit before readiness, duplicate start, self-join and
self-startup-wait denial, failed join with owner retention, stop and retry.
CI composes the pinned actual sources and links an ARM64 candidate with
JNI_OnLoad denial intact. No binary is packaged, loaded or executed.

Still open (10C3B2B): complete EGL/GL cleanup on partial startup failure,
default window/ImageReader/surface global ref ownership, pending window
and mapped state ownership, FBO cleanup, remaining shared graphics state
races, callback/UI dispatch and shutdown-related inbound protocol errors.
The candidate does not claim GPU resource retirement is runtime-verified.
Startup waits and driver calls may still block; physical runtime tests
remain gated. Native loading remains denied.
