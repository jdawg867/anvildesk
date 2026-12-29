# M8-10D4B — static loader-root review

## Verified entry evidence

D4A commit `5626a7a48a1fbc97d5a2e27f139b8e6f86b48006` completed
47/47 workflows (2 push and 45 pull-request). Its exact push run
`52413659997`, artifact `18098273552`, SHA-256
`95cf31840d3463e5b909a7a5ace6ef4dee53e31670388b5d423122d53c5af9cf`,
was retrieved and digest-verified. The corresponding baseline and candidate
ELF SHA-256 digests were respectively
`a8381cdf490278924bc7a8342368413286c2e811814fa36d5253659a8c022ca6` and
`8182f6ec19a19746791c30af43d0d842b7f444225d650e7cbc8e4ba1138b62ad`.
These identify the already observed artifact; they are not assertions about
reproducibility across new CI builds.

All seven array slots in both inventories use ordinary
R_AARCH64_RELATIVE relocations and resolve to unique exact local text symbols.
There are no direct DT_INIT or DT_FINI entries in the observed ELF.

| Array and slot (file order) | Exact symbol | Scope |
| --- | --- | --- |
| INIT 0 | init_have_lse_atomics | compiler/runtime |
| INIT 1 | __init_cpu_features | compiler/runtime |
| INIT 2 | check_syscall_support | runtime |
| INIT 3 | _GLOBAL__sub_I_cmdentrypoint.cpp | application initialization |
| INIT 4 | (anonymous namespace)::initWorkQueue() | application initialization |
| FINI 0 | __on_dlclose_late | runtime finalization |
| FINI 1 | __on_dlclose | runtime finalization |

Initializers are normally traversed forward and finalizers in reverse order;
the table is file order, not evidence that any callback ran. In particular,
a denied JNI_OnLoad does not itself prevent ELF initializers from executing
earlier during dynamic loading.

The nine ordered DT_NEEDED names are libGLESv2.so, libandroid.so,
libmediandk.so, liblog.so, libm.so, libz.so, libEGL.so, libdl.so, libc.so.
Observed relocation counts in each linked ELF are ABS64 729, GLOB_DAT 314,
JUMP_SLOT 1561 and RELATIVE 6795. These are static observations, not proof of
the device namespace, dependency resolution, or absence of dependency IFUNCs.

## D4B gate

The existing compile-only workflow repeats the D4A build and captures baseline
root evidence before relinking. Both images must match their own SHA-256
inventory, and the audit requires the exact observed ordered root symbols,
unique slot relocations, direct dependencies, dynamic tag classes and
relocation counts. Any new tag, root, ambiguous symbol, indirect-function
symbol, or relocation class requires review. Eight negative controls against
each real inventory verify rejection of representative drift.

The NDK tools collect symbol sizes, range-limited disassembly of all seven
functions in each ELF, source-location hints, and control-transfer inventory.
Each decoded range must cover the full local function size. Symbolic names,
source-location hints and direct/indirect transfer listings are evidence for
subsequent manual callee review, not proofs of complete call graphs. The
companion reports are text and JSON only. The candidate binary is never
uploaded, copied to a phone or loaded. Existing D4A static checks remain.

## Admission disposition

D4B intentionally reports BLOCKED_REVIEW_REQUIRED even when the static audit
passes. The two application initializers require examination of actual callees,
state mutations and pre-JNI ownership. The runtime roots also require review.
The physical Fold 8 transitive dependency closure and namespace, dependency
constructor side effects, symbol interposition, role authority, ART registration
and failure containment remain unresolved. No loader entry point, APK,
production configuration or permission is changed. No device action occurs.

Next: review the exact disassembly and source of the application-side
initializers, then establish an explicitly read-only physical dependency
inventory before considering authorized diagnostic admission. No real Xlorie
load, production native load, production restart, renderer reconnect, direct
flip, opaque import, or in-process restart is authorized by this checkpoint.
