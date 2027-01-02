# M8-10D4D — compile-only project-owned constructor containment

## Verified entry gate

D4C-R1 commit `0fc24d8bc45dad54e9877e0a8318fb107ce90f1b` passed all
47 workflows (2 push, 45 PR). Push run `52874520720` produced
constructor-review artifact `18292591064` (GitHub ZIP digest
`c71fff0dfd768628519280f7b636c3fa9009b0462ed4ec32a158496868055e85`).
The run logs confirm the single-instruction ServerConnection destructor
tail-branches to the local libc++ mutex destructor. Previous D4C's bare
return assumption was incorrect and the recovered audit passed.

D4D repeats every predecessor gate first. It transforms only the isolated
pinned upstream checkout after D4C capture. No production app or original
upstream source checkout is changed. The new ELF is a third compile-only
candidate, not an APK or an admitted executable.

## Explicit resource boundary

The original static ServerConnection object is replaced by a trivial,
static-storage-only slot: aligned byte storage plus a zero-initialized
pointer. The actual connection is constructed using placement new only
inside the exact server resource once callback. No C++ global destructor
registration or reset is permitted. Every existing slot operation checks
resource admission before forwarding, so unprepared and renderer callers
receive a denial/default ticket. A successful role retirement closes future
entry; admitted concurrent operations are not claimed to be synchronously
drained. Explicit ticket retirement remains available while the server role
is live. Whole-process death remains the only storage reclamation mechanism.

The new one-shot PID-bound C latch requires both the exact completed
registration latch and the server STARTING role. Only one attempt can run
the callback, readiness publishes after all preparations succeed, and a
failed/interrupted preparation retires the role permanently. A fork cannot
inherit access. The actual server JNI start gates registration and claims
STARTING before invoking it; a local scope guard retires any returned
unsuccessful start, including a later pre-launch failure. Renderer JNI
registration and start remain independently guarded and unchanged.

## Queue and shared memory

The actual upstream workqueue constructor becomes a private explicit
server preparation. Spinlock initialization is checked before any queue
publication, all 128 sequence words are initialized, and the sentinel is
published before readiness. All four public workqueue entry points return
without touching the ring or spinlock unless resources and role are live.
The preparation runs before the server thread is created. Storage is never
reset or destroyed on retirement; this is entry admission, not a complete
concurrent drain proof. The host harness compiles the actual transformed
queue against minimal X-server type stubs and tests the real connection slot,
including normal work, failure injection, concurrent initialization, role
and registration denial, fork and retirement. It is not an Xserver/ART test.

The unsafe upstream isProot/check_syscall_support constructor and all four
conditional direct SysV syscall branches are removed from this isolated
candidate. The hidden force ABI remains but a nonzero enable request sets
EPERM and cannot enable the removed path. The existing shared-memory
emulation path is retained, with all four public operations denied unless
server resources are live. This intentionally restrictive policy may change
behavior for callers expecting direct SysV or renderer SHM; that compatibility
has not been validated on the physical device. No production policy is changed.

## Link and loader gates

The source transformer verifies seven exact source hashes and reconstructs
the four D4A transformed roots from the pinned predecessor; 11 drift
controls must fail. CI runs seven host scenarios under ASAN/UBSAN, including
the real workqueue spin-init failure, and links the contained ARM64 candidate
with the original static-runtime and exported JNI_OnLoad denial verifier.
The actual command, queue, SHM and resource objects must have no init/fini
sections, new private functions must be hidden, and dynamic exports must
match the pre-containment candidate. SHM may not reference the removed
variadic syscall, and the command object may not register an atexit callback.

The loader inventory must reduce the init array from five to precisely
two named compiler runtime roots (init_have_lse_atomics and
__init_cpu_features), retaining the two named CRT finalizers and no direct
DT_INIT/DT_FINI. Each slot must resolve uniquely from actual standard relative
relocation evidence, with no new relocation classes or loader tags.
DT_NEEDED order and NODELETE flags remain unchanged. Eight negative
controls cover root/dependency/relocation drift. Reports only are uploaded.

No compiler/CRT or dependency constructor safety is asserted by this
reduction. The actual Fold 8 transitive dependency namespace, real server
resource execution, shared-memory compatibility, ART/role authority and
partial registration remain unverified. Production native load, production
restart, renderer reconnect, opaque import, direct flip and in-process
restart remain sealed. No phone action, dlopen or actual Xlorie runtime.

## D4D-R1 host fixture include recovery

For D4D commit `e3a31db0e46021c3e922bddf6496ce821de32c73`, both actual ARM64
workflow runs passed the exact source transformations and all eleven source
drift controls. Both stopped before the contained ARM64 relink at host fixture
compilation: quoted includes resolved the older repository process-role header
beside the test source instead of the transformed header under the isolated
upstream directory. This was a fixture provenance error, not a demonstrated
failure of the transformed resource model.

D4D-R1 stages the test translation unit alone away from the repository header
copies, compiles it with the transformed source directory, verifies generated
include dependencies for all five relevant project headers, rejects any
repository-side header selection, and links only the explicit host objects.
All existing source, host, object, ELF, export and JNI-denial checks remain.
The new provenance marker is a mandatory gate. This does not authorize a load
or establish ARM64 containment until the full recovery workflow passes.
