# M8 real Lorie renderer handle candidate — object-only boundary

Base: 1432e44dfd0fd133455cc8417b965d08ee10cb9a (24/24 PR workflows green).
Upstream: termux/termux-x11 fa3a8b430e2896a19f44c99a9cb056254615ae06.
PR #21 remains draft. No production source, package, manifest or loader changes.

The compile-only transform in scripts/patch-m8-lorie-handle-candidate.py locks the
two upstream source blobs, composes the previously reviewed no-TCP,
registration and disconnect patches, and replaces the actual activity.cpp
JNI raw pointer return/destroy/access boundary. It uses the existing native
RendererHandleRegistry directly, not another synthetic renderer.

- nativeInit publishes an opaque registry token rather than a raw pointer.
- 21 registered operations and the separate sendTextEvent function keep a
  registry lease alive through resource access (22 total).
- nativeDestroy invalidates the token and drains accepted JNI leases, then
  releases the resource; it no longer manually destroys and frees a pointer.
- Two upstream methods (requestConnection and startLogcat) have unused handle
  parameters and are not part of the renderer resource access inventory.
- The real JNI registration body is retained only for C++ compilation. The
  exported JNI_OnLoad in the candidate returns JNI_ERR; no library is linked,
  packaged, uploaded, installed or loaded by the candidate workflow.

## Compile and link distinction

The upstream xserver.cmake explicitly uses -nostdlib++ with a runtime-free
C++ subset (-fno-exceptions, -fno-rtti, no STL). The validated registry uses
standard-library ownership, mutexes, maps and condition variables. The
workflow configures the pinned NDK ARM64 build graph and asks Ninja for the
real activity.cpp relocatable object only, preserving upstream link policy.
A C++ object compile does not prove the library can link. A separate reviewed
decision is required: integrate a compatible C++ runtime intentionally, or
provide a verified runtime-free equivalent.

## Outstanding runtime blockers

The candidate is NOT safe to execute: raw looper callback userdata and stored
JNIEnv remain; callback/worker retirement and replacement publication must
be integrated before renderer destruction. Reentrant JNI destroy, Java-view
ownership, generation admission, descriptor ownership, global-reference
lifetime, and JNI exception/local-reference handling stay unverified.
No real Surface, rendering, Xorg server, or guest X11 execution is established.
The existing production native-load block remains mandatory. A successful
object build is only the first real-source migration subcheckpoint (10A).

Acceptance requires pinned source transform and drift rejection, a successful
actual ARM64 relocatable activity.cpp object compile, and unchanged
production protections. Main CI must also pass before accepting 10A.
