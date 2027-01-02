#!/usr/bin/env python3
"""M8-10C1: migrate actual pinned Lorie callback JNI scope, no loading.

The preceding handle/link transforms authenticate the upstream source.
This stage does NOT yet fix raw looper userdata, FD races, worker retirement,
or the legacy destructor's GUI-thread JNIEnv. Never execute this candidate.
"""
from collections import Counter
from pathlib import Path
import re
import sys

START = "int LorieViewResources::xcallback(int fd, int events) {"
END = "void LorieViewResources::connect(jint fd) {"
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"
EVENTS = {
    "EVENT_CLIPBOARD_SEND", "EVENT_CLIPBOARD_REQUEST",
    "EVENT_SHARED_SERVER_STATE", "EVENT_ADD_BUFFER", "EVENT_REMOVE_BUFFER",
    "EVENT_WINDOW_FOCUS_CHANGED", "EVENT_SYNC_REPLY",
}

def once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError("pinned callback source anchor drift: " + old[:100])
    return source.replace(old, new, 1)

def section(source: str, start: str, end: str) -> str:
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError("pinned callback boundary drift")
    return source.split(start, 1)[1].split(end, 1)[0]

def migrate(source: str) -> str:
    if source.count(SEALED) != 1 or not source.rstrip().endswith(SEALED):
        raise ValueError("JNI load denial stub missing")
    if source.count("__attribute__((used, retain)) static jint m8CompileOnlyOnLoad(") != 1:
        raise ValueError("M8-10B retained native root missing")
    if source.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("M8-10A handle lease inventory drift")
    body = section(source, START, END)
    observed = Counter(re.findall(r"\bcase\s+(EVENT_[A-Z_]+)\s*:", body))
    if observed != Counter(EVENTS):
        raise ValueError("pinned callback event inventory drift")
    if len(re.findall(r"\benv->\w+\(", body)) != 17:
        raise ValueError("pinned callback JNI call inventory drift")
    if body.count("return xcallback(fd, ALOOPER_EVENT_HANGUP);") != 2:
        raise ValueError("pinned recursive error handling drift")
    source = once(source, '#include "m8-renderer-handle-registry.h"',
                  '#include "m8-renderer-handle-registry.h"\n#include "m8-renderer-jni-thread-env.h"')
    source = once(source, "    JNIEnv* env = nullptr;    // GUI-thread JNIEnv. Must be used only in GUI thread.",
                  """    // Legacy destruction is still blocked pending owned-worker retirement.
    JNIEnv* env = nullptr;
    JavaVM* callbackVm = nullptr; // immutable after construction; not a thread-bound env""")
    source = once(source, "    JavaVM* vm;\n    destroyed = false;", "    destroyed = false;")
    source = once(source, "    callerEnv->GetJavaVM(&vm);\n    vm->AttachCurrentThread(&env, nullptr);",
                  """    env = callerEnv; // current constructor thread; legacy destructor not approved
    if (callerEnv->GetJavaVM(&callbackVm) != JNI_OK)
        callbackVm = nullptr;""")
    # Preserve non-JNI event branches exactly. They will be reviewed together
    # with worker, descriptor and graphics ownership in the next checkpoint.
    non_jni = section(body, "                case EVENT_SHARED_SERVER_STATE: {",
                      "                case EVENT_WINDOW_FOCUS_CHANGED: {")
    non_jni = "                case EVENT_SHARED_SERVER_STATE: {" + non_jni
    replacement = r'''int LorieViewResources::xcallback(int fd, int events) {
    if (fd != connFd)
        return 0;
    // Bind to the CURRENT callback thread, never the saved constructor env.
    anvildesk_m8::AndroidJniThreadBackend backend(callbackVm);
    anvildesk_m8::ScopedAndroidCallbackEnv callbackScope(backend);
    JNIEnv* env = callbackScope.get();
    // Do not consume a pre-existing exception owned by another JNI caller.
    // Returning zero removes this callback; external retirement still owns FD.
    if (!env || env->ExceptionCheck())
        return 0;
    auto clearCallbackException = [&]() {
        if (env->ExceptionCheck()) {
            log(ERROR, "JNI exception in renderer callback");
            env->ExceptionClear();
        }
    };
    auto disconnectCallback = [&](bool notifyJava) -> int {
        // This is still the legacy registered-looper/FD cleanup path.
        // The next checkpoint must replace it with owned-worker retirement.
        if (fd != connFd)
            return 0;
        ALooper_removeFd(ALooper_forThread(), fd);
        close(connFd);
        connFd = -1;
        renderer.setSharedState(nullptr);
        renderer.removeAllBuffers();
        log(DEBUG, "disconnected");
        if (notifyJava && activity && MainActivity.clientConnectedStateChanged) {
            env->CallVoidMethod(activity, MainActivity.clientConnectedStateChanged);
            clearCallbackException();
        }
        return 0;
    };
    auto jniFailure = [&]() -> int {
        clearCallbackException();
        return disconnectCallback(false);
    };
    struct EventLocalFrame {
        JNIEnv* const current;
        const bool valid;
        explicit EventLocalFrame(JNIEnv* e)
            : current(e), valid(e->PushLocalFrame(16) == JNI_OK) {}
        ~EventLocalFrame() { if (valid) current->PopLocalFrame(nullptr); }
        EventLocalFrame(const EventLocalFrame&) = delete;
        EventLocalFrame& operator=(const EventLocalFrame&) = delete;
    };

    if (events & (ALOOPER_EVENT_ERROR | ALOOPER_EVENT_HANGUP))
        return disconnectCallback(true);
    if (connFd != -1) {
        lorieEvent e = {0};
        again:
        if (read(connFd, &e, sizeof(e)) == sizeof(e)) {
            // Each event releases its local references before the next event.
            EventLocalFrame frame(env);
            if (!frame.valid || env->ExceptionCheck())
                return jniFailure();
            switch(e.type) {
                case EVENT_CLIPBOARD_SEND: {
                    if (!e.clipboardSend.count)
                        break;
                    size_t capacity;
                    if (__builtin_add_overflow((size_t) e.clipboardSend.count, (size_t) 1, &capacity))
                        return disconnectCallback(true);
                    std::unique_ptr<char, decltype(&free)> clipboard(
                        (char*) calloc(capacity, 1), &free);
                    if (!clipboard)
                        return disconnectCallback(true);
                    const ssize_t received = read(connFd, clipboard.get(), e.clipboardSend.count);
                    if (received < 0 || static_cast<size_t>(received) != e.clipboardSend.count)
                        return disconnectCallback(true);
                    clipboard.get()[e.clipboardSend.count] = 0;
                    if (!thiz || !Charset.self || !Charset.forName || !Charset.decode || !CharBuffer.toString)
                        return jniFailure();
                    jclass viewClass = env->GetObjectClass(thiz);
                    if (!viewClass || env->ExceptionCheck()) return jniFailure();
                    jmethodID id = env->GetMethodID(viewClass, "setClipboardText", "(Ljava/lang/String;)V");
                    if (!id || env->ExceptionCheck()) return jniFailure();
                    jobject bb = env->NewDirectByteBuffer(clipboard.get(), strlen(clipboard.get()));
                    if (!bb || env->ExceptionCheck()) return jniFailure();
                    jstring encoding = env->NewStringUTF("UTF-8");
                    if (!encoding || env->ExceptionCheck()) return jniFailure();
                    jobject charset = env->CallStaticObjectMethod(Charset.self, Charset.forName, encoding);
                    if (!charset || env->ExceptionCheck()) return jniFailure();
                    jobject cb = env->CallObjectMethod(charset, Charset.decode, bb);
                    if (!cb || env->ExceptionCheck()) return jniFailure();
                    auto str = (jstring) env->CallObjectMethod(cb, CharBuffer.toString);
                    if (!str || env->ExceptionCheck()) return jniFailure();
                    env->CallVoidMethod(thiz, id, str);
                    if (env->ExceptionCheck()) return jniFailure();
                    break;
                }
                case EVENT_CLIPBOARD_REQUEST: {
                    if (!thiz) return jniFailure();
                    jclass viewClass = env->GetObjectClass(thiz);
                    if (!viewClass || env->ExceptionCheck()) return jniFailure();
                    jmethodID id = env->GetMethodID(viewClass, "requestClipboard", "()V");
                    if (!id || env->ExceptionCheck()) return jniFailure();
                    env->CallVoidMethod(thiz, id);
                    if (env->ExceptionCheck()) return jniFailure();
                    break;
                }
''' + non_jni + r'''                case EVENT_WINDOW_FOCUS_CHANGED: {
                    if (!thiz || !MainActivity.resetIme) return jniFailure();
                    env->CallVoidMethod(thiz, MainActivity.resetIme);
                    if (env->ExceptionCheck()) return jniFailure();
                    break;
                }
                case EVENT_SYNC_REPLY: {
                    if (!thiz) return jniFailure();
                    jclass viewClass = env->GetObjectClass(thiz);
                    if (!viewClass || env->ExceptionCheck()) return jniFailure();
                    jmethodID id = env->GetMethodID(viewClass, "onSyncReply", "(I)V");
                    if (!id || env->ExceptionCheck()) return jniFailure();
                    env->CallVoidMethod(thiz, id, (jint) e.sync.serial);
                    if (env->ExceptionCheck()) return jniFailure();
                    break;
                }
            }
        }
        int n;
        if (ioctl(connFd, FIONREAD, &n) >= 0 && n > sizeof(e))
            goto again;
    }
    return 1;
}

'''
    source = once(source, START + body, replacement)
    updated = section(source, START, END)
    if Counter(re.findall(r"\bcase\s+(EVENT_[A-Z_]+)\s*:", updated)) != Counter(EVENTS):
        raise ValueError("migrated callback lost an event branch")
    if "return xcallback(" in updated or "Clipboard content" in updated:
        raise ValueError("recursive callback or clipboard logging remains")
    if "return ((LorieViewResources*) data)->xcallback(fd, events);" not in source:
        raise ValueError("unreviewed raw platform callback ownership change")
    if source.count(SEALED) != 1 or not source.rstrip().endswith(SEALED):
        raise ValueError("native load protection changed")
    return source

def expect_rejection(source: str) -> None:
    try:
        migrate(source)
    except ValueError:
        return
    raise AssertionError("callback migration accepted source drift")

def main() -> int:
    if len(sys.argv) != 2:
        print("usage: patch-m8-lorie-callback-jni-candidate.py ACTIVITY_CPP", file=sys.stderr)
        return 2
    p = Path(sys.argv[1])
    try:
        original = p.read_text(encoding="utf-8")
        # The prior source-locked transforms must have run in this disposable checkout.
        updated = migrate(original)
        expect_rejection(original.replace(SEALED, SEALED.replace("JNI_ERR", "JNI_OK")))
        expect_rejection(original.replace("case EVENT_SYNC_REPLY:", "case EVENT_SYNC_REPLY_DRIFT:"))
        expect_rejection(updated)
        p.write_text(updated, encoding="utf-8")
    except (OSError, ValueError, AssertionError) as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        return 1
    print("M8_REAL_CALLBACK_EVENT_PATHS=7")
    print("M8_REAL_CALLBACK_THREAD_ENV_SOURCE=PASS")
    print("M8_REAL_CALLBACK_LOCAL_FRAME_SOURCE=PASS")
    print("M8_REAL_CALLBACK_RECURSIVE_DISCONNECT_REMOVED=PASS")
    print("M8_REAL_CALLBACK_SOURCE_DRIFT_NEGATIVE_CONTROLS=PASS")
    print("M8_LORIE_CALLBACK_MIGRATION_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
