# M8-10D4A — private compile-only Xlorie registration boundary

## Entry evidence

D3I recorded the physical Samsung Fold 8 (SM-F971U, Android 17 / API 37)
D3H diagnostic result (18/18), including cleanup. D3I commit
`b2c3b5721f8994c42c310fb2f290d0ead5715686` completed 47/47 workflows.
The physical result covers the diagnostic epoch role library, not real Xlorie.

## Candidate, not loader admission

This change extends the existing real-Xlorie ARM64 compile/link-only pipeline.
It preserves the D3B candidate and verifies it first, then reproduces the exact
D3B source transformation from the pinned pre-role snapshot. Eight source
drift controls must reject changes. The production application is untouched.

A retained but static, hidden and uncalled C++ root accepts a VM and one
requested role. A hidden C one-shot gate checks its own PID and role,
consumes a latch by compare-and-exchange, claims the existing D3B process
role, invokes the existing role-specific private registration body, and
publishes registration readiness only on success while the claim is intact.
Both actual native initial entry points require readiness before role begin.
No constructor, reset, retry, new JNI export, Java entry point, loader or
caller is introduced. The existing exported JNI_OnLoad still returns JNI_ERR
unconditionally. The root is structurally testable and intentionally unreachable.

A requested role is NOT an authenticated role authority. A registration failure
may leave partial ART registrations and an existing claim behind; the new
native-start gate denies both roles in that case. ART rollback, VM/thread
ownership and process-level authority remain unverified. The host harness
uses forked state and a synthetic callback, not an actual VM or Xlorie.

## Static ELF evidence

The workflow links the same pinned ARM64 target twice. After the existing
baseline checks, it inventories the baseline and candidate ELF program headers,
dynamic tags, direct DT_NEEDED order, initializer/finalizer slots, standard
relative relocations where available, raw relocation tables, symbol tables,
and the exported JNI_OnLoad disassembly. It checks that the added C object
has no init/fini array, dynamic export names are unchanged, direct dependencies
and init/fini slot counts are unchanged, the hidden candidate is linked and
the loader denial remains intact. Reports, rather than binaries, are uploaded.

Unchanged array counts and direct dependencies are **not** constructor
execution safety or transitive device dependency closure. Packed relocation
targets may remain unresolved; annotations explicitly report this. No
dlopen, System.loadLibrary, JNI invocation, APK installation or device run
is part of D4A. No physical test result is claimed.

## Remaining gates

A subsequent reviewed gate must account for every real initializer/finalizer
and transitive runtime dependency and establish an authenticated process-role
authority, VM registration/partial failure containment and loader admission
before any real-Xlorie diagnostic load is considered. Production native
loading, production restart, renderer reconnect, direct flip, opaque import
and in-process restart remain sealed. A green D4A is only compile/link and
static-inventory evidence; it does not authorize any of those operations.
