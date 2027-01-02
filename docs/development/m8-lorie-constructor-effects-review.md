# M8-10D4C — constructor effect review

## Provenance

D4B commit `86331ab90a69c2b93e3deea8d4c43d763b12dd54` completed
47/47 workflows (2 push, 45 PR). Its exact push run `52418701912` reported
five initializer slots and two finalizer slots in both builds. The following
two artifacts from that same run were downloaded and independently SHA-256
verified:

- `18102380690` loader-root evidence:
  `3ca224c52b51aaf18e0984ec40323dea9a706f9227d1fe2dca1cfdff2ef0844c`.
- `18101197280` companion ELF inventory/relocations:
  `09711bd6870922fcc39bff32524a001ec75fca36b09cc04d7bc332c7ab853d4b`.

Both reports match the same baseline ELF SHA-256
`a8381cdf490278924bc7a8342368413286c2e811814fa36d5253659a8c022ca6`
and candidate ELF SHA-256
`8182f6ec19a19746791c30af43d0d842b7f444225d650e7cbc8e4ba1138b62ad`.
The pinned Termux-X11 source commit is
`fa3a8b430e2896a19f44c99a9cb056254615ae06`.

## Seven roots, three project-owned initializers

D4B's broad runtime classification included check_syscall_support. It is
actually upstream Lorie source (shm/shmem.c), not a compiler or CRT root.
D4C refines the source ownership without changing the D4B recorded evidence.

| Root | Direct observed effects or calls |
| --- | --- |
| init_have_lse_atomics | getauxval, property query, string comparison, LSE feature flag write |
| __init_cpu_features | property query, string comparison, auxiliary-vector reads, local CPU features initializer |
| check_syscall_support | process-status/executable reads, conditional syscall probe, errno and capability flag mutation |
| _GLOBAL__sub_I_cmdentrypoint.cpp | __cxa_atexit registration using the exact server object, DSO handle and destructor |
| (anonymous namespace)::initWorkQueue() | 128 sequence-word initializations, pthread_spin_init, workQueue sentinel store |
| __on_dlclose_late | tail transfer to emulated TLS unregister |
| __on_dlclose | tail transfer to __cxa_finalize |

The two images have the same seven direct-call name inventories. This is not a
complete call graph, a guarantee about indirect calls in callees, or evidence
that any function ran.

### Server connection

The exact 28-byte global initialization function takes the address of the
ServerConnection destructor, the statically initialized m8ServerConnection
instance, and __dso_handle, then tail-calls __cxa_atexit. The object's
shutdown callback registration executes before the export-only JNI gate.
The linked destructor's symbol size is four bytes. D4C originally assumed a
bare return; both actual CI builds rejected that assumption. D4C-R1 captures
and reports the real single instruction, accepts a bare return or an exact
local tail branch to the uniquely resolved libc++ mutex destructor (deduplicating
identical C++ ABI aliases), and captures that target's full body if present.
No runtime safety is inferred. Any unaccounted-for instruction or target fails
closed, and the disassembly is retained and printed before validation. This
also does not prove the effects of __cxa_atexit or __cxa_finalize.
Do not perform global destructor registration for the role-owned object before
admission. A future candidate must preserve explicit retirement and process
ownership; a process-lifetime allocation must not permit retry or reuse.

### Work queue

The 80-byte constructor initializes 128 sequence words at 32-byte strides,
calls pthread_spin_init with PTHREAD_PROCESS_PRIVATE and ignores its result,
and stores the sentinel through a GOT entry whose exact relative relocation
resolves to workQueue. It does this even in a renderer or unclaimed process.
Deferral must be server-only and occur after successful registration/claim
and before the server thread, including every queue caller. Failure must deny
publication and queue entry, not leave partially initialized storage in use.
Review QueueWorkProc, ProcessWorkQueue, ProcessWorkQueueZombies, and
ClearWorkQueue, including pre-start/retirement paths. No in-process queue reset.

### Shared-memory capability probe

The upstream source and 292-byte linked body include open/read/close of
/proc/self/status, tracer parsing, readlink of a process executable, and a
conditional variadic SYS_shmat probe with a capability-flag update.
The source ignores the read result and does not explicitly NUL-terminate
the buffer; the inverted tracer_str check short-circuits on a found field
and can pass NULL to sscanf on the other path. The variadic syscall invocation
omits the required shmat arguments. These are source-level defects; neither
branch execution nor exploitability was tested. The actual ARM64 body
contains the corresponding conditional syscall call and capability-byte
store. Do not merely move this unsafe constructor to a later phase.
The next compile-only candidate should eliminate the automatic probe and
explicitly define the isolated server capability policy; any later probing
must be separately reviewed, fully specified, and role-bound. Do not silently
change the production shared-memory implementation.

## Static enforcement and remaining blockers

The D4C audit verifies the exact source SHA-256 pins (workqueue.cpp, shmem.c,
ServerConnection header), actual server declaration, root sizes and direct
transfer inventories, ring/lock/sentinel and server registration address
operands, the workQueue GOT relocation, and the shared-memory flag target.
It rejects seven mutations per real ELF inventory plus three source drift
mutations. CI captures the exact candidate destructor, local CPU feature
initializer, local snprintf wrapper and emulated TLS unregister body for
subsequent review. No dynamic execution is performed.

Next checkpoint: D4D compile-only project-owned initializer containment.
Preserve D4A/D4B/D4C as pre-containment baseline checks, then evaluate a distinct
candidate with all three automatic roots removed, explicit server-only
initialization, and no new public loader. A reduction in constructor slots is
not sufficient on its own; verify queue admission, error containment,
irreversible role state, and unchanged JNI denial. Runtime/CRT callees,
actual Fold 8 dependency namespace and closure, VM/ART role authority, and
physical behavior are still unverified. D4C changes audit code only.
No real Xlorie load, production native load, restart, renderer reconnect,
opaque import, direct flip or in-process restart is authorized.

## D4C-R1 — recovery from failed audit

The D4C commit `f86ab8914e91239ec461d8e150c03139ce44a18c` completed
44/47 workflows. Both real ARM64 builds passed the seven-root effect and
source-pin reviews but failed at the server-destructor bare-return assumption.
The general CI unit-test step separately failed resolving Kotlin stdlib from
Maven Central with HTTP 429; it did not reach unit-test execution. No
production or test requirement is disabled for recovery.

D4C-R1 preserves every earlier exact check and adds six destructor drift
controls. The candidate is still compile-only. A tail branch is not equivalent
to a no-op; its local body is preserved for inspection, not executed. The
workflow uploads available text reports even if the audit rejects the body,
so the actual instructions are available for a future correction. D4D remains
blocked until the recovered audit and workflow suite pass.
