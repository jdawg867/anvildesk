# M8-10B — Real Lorie native link candidate (no loading)

Base: 82d6b2c46cade6771953a9185654479deb83794a. The M8-10A ARM64
activity.cpp relocatable object and all 25 PR workflows passed. PR #21
remains draft. The independently object-only workflow is unchanged.

The pinned upstream Xlorie build uses -nostdlib++ because its original
C++ code was runtime-free. The validated registry requires STL mutex,
condition variable, ownership and map support. For this **isolated** link
experiment use the pinned NDK's c++_static runtime in Xlorie only, not an
additional shared libc++ DSO. The eventual app-wide runtime strategy is
not yet approved (in particular multiple C++ DSOs and C++ ABI ownership
must be reviewed before shipping).

The source-locked link transform changes exactly the Xlorie link option
in the pinned xserver.cmake recipe: remove -nostdlib++, retain
--no-undefined, --as-needed and visibility settings, and hide symbols
from the libc++_static/libc++abi archives. It leaves -fno-exceptions and
-fno-rtti intact. The candidate registration function is marked retain
so link-time section collection cannot silently discard the code we
are trying to link. The exported JNI_OnLoad is still the separate
unconditional JNI_ERR stub.

Acceptance evidence:
- Strict pinned recipe hash and unchanged denial stub; reject source drift.
- Actual Xlorie target linked using the pinned NDK on ARM64/API 24.
- Real activity.cpp.o has C++ runtime references, the generated link
  command explicitly selects static C++ and retains --no-undefined.
- ARM64 ET_DYN library, expected SONAME, approved platform DT_NEEDED
  dependencies only (no libc++_shared), no text relocations, search path,
  or executable stack.
- Actual migrated registration root and registry present in the linked
  DSO, no exported runtime implementation symbols, isolated denied
  JNI_OnLoad disassembly inspected.
- Main CI and the existing native-load protection remain green.

No binary upload, APK packaging, deployment or execution is performed.
Static ELF inspection does not prove the library loads, works, or is safe.
Callback raw userdata, worker/looper teardown, JNI thread affinity,
reentrant destroy, Java ownership and native shutdown remain blocked
until 10C/10D. No production link, Gradle or manifest policy changes.
