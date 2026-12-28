#!/usr/bin/env python3
"""M8-10D3B: compile-only process-role partition of actual JNI entry points."""
from hashlib import sha256
from pathlib import Path
import re
import sys

PINS = (
    "efea834f15a7aa85511b3cf4e6d1ee9d447938bbb82ffb47a7c7602193f88941",
    "69ceaa4eebaabd5591d5efe2ceff77190fafaba429e11c0c15660923cbf3edf7",
    "725e8d4111f49f60aea175b09e6e90b8261fa10022e4388be2f8f08f2df943bc",
    "977bba55d9860e92e0b6355faa287af5d5b3ffbbf6c66094a08f7c242adef0b9",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("process role source drift: " + old[:120])
    return s.replace(old, new, 1)

def prepend(s, signature, check):
    return once(s, signature, signature + "\n    " + check)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("prior native watchdog source digest drift")
    c, a, h, cm = (x.decode() for x in raw)
    c = once(c, '#include "lorie.h"', '#include "lorie.h"\n#include "m8-lorie-process-role.h"')
    a = once(a, '#include "lorie.h"', '#include "lorie.h"\n#include "m8-lorie-process-role.h"')
    cm = once(cm, '        "lorie/m8-native-call-watchdog.c"',
              '        "lorie/m8-native-call-watchdog.c"\n        "lorie/m8-lorie-process-role.c"')
    c = prepend(c, "static jboolean start(JNIEnv *env, jobject self, jobjectArray args) {",
                "if (!m8_lorie_role_begin(M8_ROLE_SERVER)) return JNI_FALSE;")
    for signature, denial in (
        ("static jobject getXConnection(JNIEnv *env, __unused jobject cls) {", "nullptr"),
        ("static jobject getLogcatOutput(JNIEnv *env, __unused jobject cls) {", "nullptr"),
        ("static void reportFatalError(JNIEnv *env, __unused jobject cls, jstring message) {", ""),
    ):
        c = prepend(c, signature, "if (!m8_lorie_role_active(M8_ROLE_SERVER)) return" +
                    (" " + denial if denial else "") + ";")
    c = once(c, '    pthread_create(&t, nullptr, +[](void* cookie) -> void* {',
             '    if (pthread_create(&t, nullptr, +[](void* cookie) -> void* {')
    c = once(c, '''        log(INFO, "X server thread ended with status %d", serverStatus);
        return nullptr;
    }, vm);
    return JNI_TRUE;''', '''        log(INFO, "X server thread ended with status %d", serverStatus);
        (void)m8_lorie_role_retire(M8_ROLE_SERVER);
        return nullptr;
    }, vm) != 0) {
        (void)m8_lorie_role_retire(M8_ROLE_SERVER);
        return JNI_FALSE;
    }
    // Launch accepted, NOT a server-readiness or Binder admission proof.
    return m8_lorie_role_publish(M8_ROLE_SERVER) ? JNI_TRUE : JNI_FALSE;''')
    c = once(c, 'return m8ServerConnection.connected(); }}, // @CriticalNative',
             'return m8_lorie_role_active(M8_ROLE_SERVER) && m8ServerConnection.connected(); }}, // @CriticalNative')
    # Command registration reports success explicitly and never registers a renderer.
    h = once(h, 'void registerCmdEntryPointNatives(JNIEnv *env);',
             'bool registerCmdEntryPointNatives(JNIEnv *env);')
    c = once(c, 'void registerCmdEntryPointNatives(JNIEnv *env) {',
             '''bool registerCmdEntryPointNatives(JNIEnv *env) {
    if (!env || !m8_lorie_role_claimed(M8_ROLE_SERVER)) return false;''')
    c = once(c, '''    if (!cls) return; // Preserve pending ClassNotFoundException.
    if (env->RegisterNatives(cls, methods, sizeof(methods)/sizeof(methods[0])) != JNI_OK) {
        if (!env->ExceptionCheck())
            env->ThrowNew(env->FindClass("java/lang/UnsatisfiedLinkError"),
                          "M8 command JNI registration failed");
        return;
    }
}''', '''    if (!cls) return false;
    const bool ok = env->RegisterNatives(cls, methods, sizeof(methods)/sizeof(methods[0])) == JNI_OK;
    env->DeleteLocalRef(cls);
    return ok && !env->ExceptionCheck();
}''')
    a = prepend(a, "static jlong nativeInit(JNIEnv *env, jobject thiz) {",
                "if (!m8_lorie_role_begin(M8_ROLE_RENDERER)) return 0;")
    a = once(a, "    resource->m8Handle = static_cast<jlong>(handle);",
             """    resource->m8Handle = static_cast<jlong>(handle);
    if (!m8_lorie_role_publish(M8_ROLE_RENDERER)) {
        m8RendererRegistry().invalidateAndDrain(handle);
        if (!resource->finishRetirement(env)) m8RetainUnpublishedRenderer(resource);
        return 0;
    }""")
    a = once(a, "    pending->erase(it);",
             "    pending->erase(it);\n    (void)m8_lorie_role_retire(M8_ROLE_RENDERER);")
    # Guard shared helpers and all JNI lambdas, including pre-lease timestamp writes.
    a = prepend(a, "static M8RendererAccess m8AcquireRenderer(jlong handle) {",
                "if (!m8_lorie_role_active(M8_ROLE_RENDERER)) return M8RendererAccess(M8LorieHandleRegistry::Lease{});")
    a = prepend(a, "__attribute__((noinline)) static void m8RetireRenderer(JNIEnv* env, jlong handle) {",
                "if (!m8_lorie_role_active(M8_ROLE_RENDERER)) return;")
    a = prepend(a, "static int m8OwnedConnectionDispatch(int fd, int events, void* userdata) {",
                "if (!m8_lorie_role_active(M8_ROLE_RENDERER)) return 0;")
    for sig, ret in (
        ("static jboolean requestConnection(__unused jlong ptr) {", " JNI_FALSE"),
        ("static void startLogcat(JNIEnv *env, __unused jclass clazz, __unused jlong ptr, jint fd) {", ""),
        ("static void sendTextEvent(JNIEnv *env, __unused jobject thiz, jlong ptr, jbyteArray text) {", ""),
    ):
        a = prepend(a, sig, "if (!m8_lorie_role_active(M8_ROLE_RENDERER)) return" + ret + ";")
    # Exact inventory of registration ABI, checked before adding per-entry guards.
    renderer = ("nativeInit nativeDestroy surfaceChanged setViewport setRendererZoom setZoomAnchor "
                "clearZoomAnchor setFollowCursorPan getCursorPosition sendSync setFiltering connect "
                "connected startLogcat setClipboardSyncEnabled sendClipboardAnnounce sendClipboardEvent "
                "sendWindowChange sendMouseEvent sendTouchEvent sendStylusEvent requestStylusEnabled "
                "sendLockKeysState sendKeyEvent sendTextEvent requestConnection getLastInputTimestamp markUserActivity").split()
    assert re.findall(r'(?m)^            \{"(\w+)", "', a) == renderer + ["nativeSetLaunchWindowingModeFreeform"]
    assert re.findall(r'(?m)^            \{"(\w+)", "', c) == [
        "start", "getXConnection", "getLogcatOutput", "reportFatalError", "connected"]
    def gate_lambda(match):
        name = match.group(2)
        ret = " JNI_FALSE" if name in ("connected", "sendKeyEvent") else " 0" if name in (
            "getCursorPosition", "getLastInputTimestamp") else ""
        return match.group(1) + "\n                if (!m8_lorie_role_active(M8_ROLE_RENDERER)) return" + ret + ";"
    a, count = re.subn(r'(?m)^(            \{"(\w+)", "[^"]+", \(void \*\) \+\[\][^\n]* \{)$',
                        gate_lambda, a)
    assert count == 25  # 28 view methods, four named functions, plus one activity method.
    # Registration is partitioned BEFORE VM use. No process-name inference,
    # stdio redirect, thread launch or class lookup in an unclaimed process.
    root = a.index('__attribute__((used, retain)) static jint m8CompileOnlyOnLoad(')
    table = a.index('    static JNINativeMethod methods[] = {', root)
    a = a[:root] + '''__attribute__((used, retain)) static jint m8CompileOnlyOnLoad(JavaVM *vm, __unused void *reserved) {
    const bool server = m8_lorie_role_claimed(M8_ROLE_SERVER);
    const bool renderer = m8_lorie_role_claimed(M8_ROLE_RENDERER);
    if (server == renderer || !vm) return JNI_ERR;
    JNIEnv* env = nullptr;
    if (vm->GetEnv(reinterpret_cast<void**>(&env), JNI_VERSION_1_6) != JNI_OK || !env)
        return JNI_ERR;
    if (server)
        return registerCmdEntryPointNatives(env) ? JNI_VERSION_1_6 : m8RejectOnLoad(env);
    // Only the renderer role reaches the view/activity registration tables.
''' + a[table:]
    a = once(a, '''    if (vm->AttachCurrentThread(&env, nullptr) != JNI_OK || !env)
        return m8RejectOnLoad(env);
''', '')
    a = once(a, '''    jclass preflightCmd = env->FindClass("io/github/jdawg867/anvildesk/m8/M8CmdEntryPoint");
    if (!preflightCmd) return m8RejectOnLoad(env);
''', '')
    a = once(a, '    env->DeleteLocalRef(preflightCmd);\n', '')
    start = a.index('    registerCmdEntryPointNatives(env);')
    end = a.index('    return JNI_VERSION_1_6;', start)
    a = a[:start] + a[end:]
    assert a.count("registerCmdEntryPointNatives(env)") == 1
    assert "m8_lorie_role_claim(" not in a+c
    assert a.endswith("JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}\n")
    assert a.count("M8_ROLE_RENDERER)) return") >= 32
    return c, a, h, cm

def main():
    paths = [Path(x) for x in sys.argv[1:]]
    if len(paths) != 4:
        raise ValueError("expected command, activity, lorie header, CMake files")
    raw = tuple(p.read_bytes() for p in paths)
    result = migrate(raw)
    for index in range(len(raw)):
        bad = list(raw)
        bad[index] += b"\n"
        try:
            migrate(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("source drift accepted")
    for p, data in zip(paths, result):
        p.write_text(data)
    print("M8_D3B_ACTUAL_JNI_ROLE_PARTITION_SOURCE=PASS")
    print("M8_D3B_ACTUAL_SERVER_ENTRY_OWNERSHIP_SOURCE=PASS")
    print("M8_D3B_ACTUAL_RENDERER_ENTRY_OWNERSHIP_SOURCE=PASS")
    print("M8_D3B_ROLE_SOURCE_DRIFT_NEGATIVE_CONTROLS=PASS")
    print("M8_D3B_XLORIE_LOAD_AUTHORIZED=false")
    print("M8_D3B_PRODUCTION_RESTART_AUTHORIZED=false")

if __name__ == "__main__":
    main()
