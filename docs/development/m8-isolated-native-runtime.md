# M8-10D1 — isolated Android native runtime harness

Accepted predecessor: M8-10C3C3C3C,
a3f0dae9cbedb8646c59abdba2dc90c84624724e. All 44 workflows passed.
This checkpoint introduces an independently linked executable, not an APK,
JNI bridge, or Xlorie load.

## Runtime boundary

The previous watchdog C implementation and header are used unchanged and
validated against their accepted SHA-256 digests. The supervisor is an
ordinary standalone executable. Its exact children fork and immediately
exec the same executable, inheriting only their explicitly selected
CLOEXEC descriptors; the parent never initializes the watchdog, EGL or
AHardwareBuffer. Each child sets PDEATHSIG and verifies its original
parent before exec. The supervisor uses exact waitpid ownership and
monotonic bounded waits; it can send SIGKILL only to an owned, not-yet-reaped
child. ECHILD/ownership loss is an error, not permission to signal another
process. Failure to reap is terminal, never fresh-generation authorization.

The first peer maps the first generation, locks a non-robust shared mutex,
then deliberately blocks with the actual watchdog armed. A distinct peer
maps the same state, sends readiness, closes its evidence pipe, and stays
alive on a separate control pipe. The supervisor must observe EOF, reap the
watchdog exit (121), confirm the second peer remains live and the old mutex
remains busy, then explicitly retire and reap the second peer. Only then
does it create an independent generation-two mapping while the old mapping
is still retained. A third exact child verifies and modifies the new map
under its own mutex; the old mapping is unchanged. The old mutex is never
reinitialized or unlocked by another owner. An independent stubborn-child
negative control verifies the supervisor timeout and forced exact reap.
Host uses memfd; Android uses ASharedMemory.

## Android-only platform probes

* Separate exact children allocate/map/write an RGBA AHardwareBuffer,
  transfer an actual handle on an AF_UNIX socket, end the sender's lifetime,
  and only then allow the receiver to map and verify the actual pixel
  pattern. CPU unlock failure stops the child rather than falsely
  releasing uncertain ownership.
* Another exact child creates its own EGL display/context/pbuffer, clears
  pixels, creates and waits for an actual EGL_KHR_fence_sync fence using
  the candidate's 100 ms wait budget, reads back RGBA, and tears down the
  child-only EGL context. Actual watchdog scopes guard these platform calls.
* These probes are independent: they do not draw the transferred AHB in
  EGL, exercise Xorg Present, or test a real Android activity's lifecycle.

The workflow first tests the process supervisor with ASan/UBSan on Linux.
It then builds PIE executables for arm64-v8a and x86_64 with NDK
29.0.14206865, API 26 and static C++ runtime. The ELF checks require
the actual Android platform imports and reject libXlorie, shared C++
runtime, JNI_OnLoad and unexpected libraries. Each artifact is SHA-256
verified. Only the x86_64 binary is executed at this checkpoint: in a fresh
API 35 GitHub-hosted emulator selected by serial, QEMU flag, ABI and SDK.
The runner refuses any preexisting ADB device, verifies the binary hash
again on the emulator, uses a unique scratch directory and collects
runtime/log evidence, then shuts down its own emulator. No application
installation, physical phone interaction, native library loading or merge.

## Gates and limitations

A pass requires the actual Android AHB transfer and EGL fence/readback gates,
not just the host model or a linked binary. The ARM64 artifact is link-only
and needs separately authorized physical-device evidence. KVM, SDK image,
driver and API availability can fail this workflow; do not reinterpret a
skipped, failed or unavailable emulator as runtime success. Platform
budgets are deliberately conservative, not performance claims. The
supervisor's process-local shared-memory creation and OS primitives are
still subject to the outer disposable runner deadline; a kernel/driver
uninterruptible stall cannot be proven recoverable by user-space timeouts.

D1 does not authorize production native loading, runtime restart,
renderer reconnect, direct flips or opaque DRI3 imports. Next, after D1 CI,
M8-10D2 should verify the exact ARM64 standalone artifact on a disposable
physical-device process under explicit device-test approval and design the
real isolated Xlorie runtime entry/ownership boundary. Do not reuse the host
waitpid contract for Android app/service processes without evidence.
