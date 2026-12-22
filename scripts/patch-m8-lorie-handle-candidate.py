#!/usr/bin/env python3
"""Compile-only source migration of pinned Lorie JNI renderer handles.

This deliberately does not fix looper callback userdata, JNI thread affinity,
reentrant destroy, or the C++ runtime/link policy. Never package or load it.
"""
import hashlib
import importlib.util
from pathlib import Path
import re
import sys

ACTIVITY_BLOB = "2946a39899c23cb7f310eeeb3f7a22c5c19c05bc"
COMMAND_BLOB = "f294521d457d629ca9de4db6ceb93b0ea96d4ed2"
RAW = "auto* r = (LorieViewResources*) ptr;"
LEASE_METHODS = (
    "surfaceChanged", "setViewport", "setRendererZoom", "setZoomAnchor",
    "clearZoomAnchor", "setFollowCursorPan", "getCursorPosition", "sendSync",
    "setFiltering", "connect", "connected", "setClipboardSyncEnabled",
    "sendClipboardAnnounce", "sendClipboardEvent", "sendWindowChange",
    "sendMouseEvent", "sendTouchEvent", "sendStylusEvent",
    "requestStylusEnabled", "sendLockKeysState", "sendKeyEvent",
)


def git_blob(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def load_patch(filename: str):
    spec = importlib.util.spec_from_file_location(filename, Path(__file__).with_name(filename))
    if spec is None or spec.loader is None:
        raise ValueError("cannot import pinned local patch: " + filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.patch


def once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError("pinned source anchor drift: " + old)
    return source.replace(old, new, 1)


def migrate(activity_bytes: bytes, command_bytes: bytes) -> tuple[str, str]:
    if git_blob(activity_bytes) != ACTIVITY_BLOB or git_blob(command_bytes) != COMMAND_BLOB:
        raise ValueError("pinned upstream activity.cpp or cmdentrypoint.cpp blob drift")
    activity = activity_bytes.decode("utf-8")
    command = command_bytes.decode("utf-8")
    command = load_patch("patch-m8-x11-no-tcp.py")(command)
    command, activity = load_patch("patch-m8-jni-registration.py")(command, activity)
    activity = load_patch("patch-m8-renderer-looper-disconnect.py")(activity)

    if activity.count(RAW) != 23:
        raise ValueError("raw renderer JNI pointer inventory drift")
    methods_begin = activity.index("    static JNINativeMethod methods[] = {")
    methods_end = activity.index("    if (vm->AttachCurrentThread", methods_begin)
    methods = activity[methods_begin:methods_end]
    entries = list(re.finditer(r'\{"(\w+)",\s*"[^"]+"', methods))
    raw_methods = []
    for i, entry in enumerate(entries):
        end = entries[i + 1].start() if i + 1 < len(entries) else len(methods)
        count = methods[entry.start():end].count(RAW)
        if count:
            if count != 1:
                raise ValueError("multiple raw conversions in one JNI method")
            raw_methods.append(entry.group(1))
    if tuple(raw_methods) != ("nativeDestroy",) + LEASE_METHODS:
        raise ValueError("unexpected renderer JNI method inventory")
    send_text = activity.split("static void sendTextEvent(", 1)[1].split("extern char* __progname;", 1)[0]
    if send_text.count(RAW) != 1:
        raise ValueError("sendTextEvent raw pointer inventory drift")

    activity = once(activity, '#include "lorie.h"',
                    '#include "m8-renderer-handle-registry.h"\n#include "lorie.h"')
    activity = once(activity,
        "static jclass FindClassOrDie(",
        """// Compile-only experiment. No JNI registration or renderer execution.
using M8LorieHandleRegistry = anvildesk_m8::RendererHandleRegistry<LorieViewResources>;
static M8LorieHandleRegistry& m8RendererRegistry() {
    static M8LorieHandleRegistry registry;
    return registry;
}

static M8LorieHandleRegistry::Lease m8AcquireRenderer(jlong handle) {
    if (handle <= 0) return {};
    return m8RendererRegistry().acquire(static_cast<M8LorieHandleRegistry::Handle>(handle));
}

static jclass FindClassOrDie(""")
    activity = once(activity,
        "    return (jlong) (intptr_t) new (malloc(sizeof(LorieViewResources))) LorieViewResources(env, thiz);",
        """    auto handle = m8RendererRegistry().publish(std::make_shared<LorieViewResources>(env, thiz));
    // Xorg misc.h defines function-like max(a,b); parenthesize the member to avoid macro expansion.
    if (handle > static_cast<M8LorieHandleRegistry::Handle>((std::numeric_limits<jlong>::max)())) {
        m8RendererRegistry().invalidateAndDrain(handle);
        return 0;
    }
    return static_cast<jlong>(handle);""")
    activity = once(activity, """                auto* r = (LorieViewResources*) ptr;
                if (!r) return;
                r->~LorieViewResources();
                free(r);""",
        """                if (ptr <= 0) return;
                // Only the JNI handle lifetime is drained in this candidate.
                // Raw platform callbacks and destructor thread affinity are NOT safe yet.
                auto retired = m8RendererRegistry().invalidateAndDrain(
                    static_cast<M8LorieHandleRegistry::Handle>(ptr));
                retired.reset();""")
    activity, count = re.subn(
        r"(?m)^([ \t]*)" + re.escape(RAW),
        lambda m: m.group(1) + "auto m8Lease = m8AcquireRenderer(ptr);\n" +
                  m.group(1) + "auto* r = m8Lease.get();", activity)
    if count != 22 or RAW in activity:
        raise ValueError("not all JNI resource access sites were replaced")

    # Preserve the real function for C++ type checking / object emission,
    # but never expose its registration path as the actual JNI_OnLoad.
    activity = once(activity, "JNIEXPORT jint JNI_OnLoad(JavaVM *vm, __unused void *reserved) {",
                    "__attribute__((used)) static jint m8CompileOnlyOnLoad(JavaVM *vm, __unused void *reserved) {")
    activity += """
// Never use this candidate as a loadable renderer. Even a JNI loading
// attempt must not invoke the experimental registration body above.
JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {
    return JNI_ERR;
}
"""
    if activity.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("lease inventory mismatch")
    if activity.count("r->~LorieViewResources();") or activity.count("free(r);"):
        raise ValueError("old raw JNI destroy still present")
    if "return ((LorieViewResources*) data)->xcallback(fd, events);" not in activity:
        raise ValueError("callback ownership changed unexpectedly; separate migration required")
    return activity, command


def expect_rejection(activity: bytes, command: bytes) -> None:
    try:
        migrate(activity, command)
    except ValueError:
        return
    raise AssertionError("source drift or already-patched input was accepted")


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: patch-m8-lorie-handle-candidate.py ACTIVITY_CPP CMDENTRYPOINT_CPP", file=sys.stderr)
        return 2
    activity_path, command_path = map(Path, sys.argv[1:])
    try:
        activity_bytes, command_bytes = activity_path.read_bytes(), command_path.read_bytes()
        activity, command = migrate(activity_bytes, command_bytes)
        # Negative controls exercise the actual raw source pins. No file is
        # written until both inputs and the full output have been validated.
        expect_rejection(activity_bytes + b"\n", command_bytes)
        expect_rejection(activity_bytes, command_bytes + b"\n")
        expect_rejection(activity.encode(), command.encode())
        activity_path.write_text(activity, encoding="utf-8")
        command_path.write_text(command, encoding="utf-8")
    except (OSError, ValueError, AssertionError) as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        return 1
    print("M8_LORIE_PINNED_SOURCE_HANDLE_TRANSFORM=PASS")
    print("M8_LORIE_SOURCE_DRIFT_NEGATIVE_CONTROLS=PASS")
    print("M8_LORIE_JNI_HANDLE_LEASE_SITES=22")
    print("M8_LORIE_JNI_HANDLE_DESTROY_SITES=1")
    print("M8_LORIE_CALLBACK_MIGRATION_VERIFIED=false")
    print("M8_LORIE_NATIVE_LINK_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
