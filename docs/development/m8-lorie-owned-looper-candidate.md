# M8-10C2 — Actual owned-looper connection candidate (link-only)

Base b9d4ce8e02bdbe3313c02a46ff09065fb58d9844: all 27 pull-request
workflows passed, plus 10C1 push build. PR #21 is draft.

The new disposable transform composes 10A/10B/10C1 and actual activity.cpp:
- DedicatedLooperThread + RendererOwnedLooperAdapter + RendererSessionOwnedLooper
  are reused, with only the disposable copies adapting self-join rejection
  to return false under the upstream -fno-exceptions rule.
- The platform registers the owner's stable trampoline context. Its client
  binding stores the opaque renderer handle, a monotonically increasing
  connection generation and FD, rather than LorieViewResources* userdata.
  The dispatch acquires a registry lease before accessing the renderer.
- Callback disconnect stops admission and returns zero; the external owner
  shuts down the socket to wake reads, removes/joins, then closes the FD
  and releases the context. Replacement is denied on failed retirement.
- nativeDestroy invalidates and drains JNI access, then attempts to join
  the connection owner. Failed join retains the resource in a pending
  retirement map keyed by the invalidated handle; a later destroy can retry.
  Callback-thread and synchronous JNI-lease reentrant destroy calls are
  refused instead of self-joining/draining. Deferred Java acknowledgements
  of retirement are still needed.
- Atomic connection-live flag rejects new sends after closure but does not
  serialize an already admitted send or renderer.connFdPtr. Actual worker
  joining and cross-thread fd use, render/GPU state, Java UI-thread delivery,
  blocking protocol reads, global refs and stored destructor JNIEnv remain
  unverified. Reentrant connect FD handoff also needs review.

The actual source is NOT authorized for execution. No production or APK
changes; no deployment, loading or binary upload. The fail-closed JNI_OnLoad
is unchanged. Existing object/link/callback workflows remain independent.
CI links real ARM64 Xlorie, inspects the retained actual worker symbols and
ELF dependency / deny-load gates. Source transforms and ELF inspection
are not runtime proof. 10C3 must resolve retirement + JNI/global-reference
and remaining actual descriptor/renderer ownership before device validation.
