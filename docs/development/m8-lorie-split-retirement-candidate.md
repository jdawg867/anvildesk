# M8-10C3A — Split retirement and current-thread view JNI cleanup

Base 4e8741b635a3a58b974c1437612bf3310d58f23b: 28/28 PR workflows
and 2/2 push workflows succeeded. PR #21 remains draft.

The previous candidate could wait for a callback lease still blocked on a
socket read before issuing shutdown. The new registry separates closeAdmission
from takeAfterDrain, leaving the existing combined API available for earlier
models. A move-only invalidated ticket retains the entry and permits a retry.
The host test uses a real socketpair, a blocked reader and a failed shutdown
control: invalidate, verify admission closed, retain, interrupt, drain, close.

The source-pinned activity.cpp transform keeps a ticket in a pending map,
interrupts before draining, avoids waiting on an in-progress connection
mutex, and refuses a new connection once retirement begins. It removes the
stored constructor JNIEnv: the two view-owned global refs are released by
explicit retirement using a verified current JNI caller environment. Failed
interruption, owned-looper join or JNI environment verification keeps the
entry alive for retry. The destructor does not perform JNI operations.
An unpublishable handle has no Java retry owner; disposal fails closed on
unexpected cleanup failure.

This is a link-only candidate, not a verified runtime. Renderer::destroy
still needs GPU worker creation/join and resource release auditing, including
renderer-owned JNI globals, EGL, mapped state, buffers and wakeup cond FD.
The volatile renderer connection pointer, in-flight sends during replacement,
shutdown handling in protocol/ancillary receive paths, synchronous callback
reentry and Java UI dispatch/retirement acknowledgements remain open. A busy
retirement or connection transition may require explicit Java retry; the
existing void ABI does not provide acknowledgement. No actual APK, device
or native loading is authorized. The exported JNI_OnLoad still returns JNI_ERR.

Next: 10C3B descriptor and renderer worker ownership; continue isolated
validation before any production execution.
