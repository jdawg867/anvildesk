#!/usr/bin/env python3
"""M8-10C3B1: sealed real-source connection writer, including GPU notices."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "c582b62cd60df7005be022fa4f0722f7750faf018cc45737087dc27f18c705f6",
    "499558facc1571902dc0490118c38deb7fa717943b8fd9796adb1d57e02b6ecd",
    "dbf2fd623ef78d38ee8db3516fe798c0362aa6a14c658eb2e78372fd597e56c8",
)
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("writer source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("10C3A activity / upstream renderer pins drift")
    a, r, h = (x.decode() for x in raw)
    a = once(a, '#include <cstdio>', '#include "m8-renderer-connection-writer.h"\n#include <cstdio>')
    r = once(r, '#include <EGL/egl.h>', '#include "m8-renderer-connection-writer.h"\n#include <EGL/egl.h>')
    h = once(h, "struct Renderer {",
             "namespace anvildesk_m8 { class RendererConnectionWriter; }\n\nstruct Renderer {")
    h = once(h, "    volatile int* connFdPtr = nullptr;",
             "    anvildesk_m8::RendererConnectionWriter* connectionWriter = nullptr; // set before worker creation")
    r = once(r, """    if (connFdPtr && *connFdPtr != -1) {
        lorieEvent e = { .type = EVENT_GPU_COPY_DONE };
        write(*connFdPtr, &e, sizeof(e));
    }""",
             """    if (connectionWriter) {
        const auto generation = connectionWriter->generation();
        lorieEvent e = { .type = EVENT_GPU_COPY_DONE };
        (void)connectionWriter->sendFrame(generation, &e, sizeof(e));
    }""")
    a = once(a, "#define sendEvent(r, ...) do { if ((r) && (r)->m8ConnectionLive.load(std::memory_order_acquire) && (r)->connFd != -1) { lorieEvent e = { __VA_ARGS__ }; write((r)->connFd, &e, sizeof(e)); } } while (0)",
             """#define sendEventAt(r, generation, ...) do { if ((r)) { lorieEvent e = { __VA_ARGS__ }; (void)(r)->m8Writer.sendFrame((generation), &e, sizeof(e)); } } while (0)
#define sendEvent(r, ...) do { if ((r)) { sendEventAt((r), (r)->m8Writer.generation(), __VA_ARGS__); } } while (0)""")
    a = once(a, "    Renderer renderer;", """    // Writer's lifetime encloses Renderer; GPU thread join remains a separate gate.
    anvildesk_m8::RendererConnectionWriter m8Writer;
    Renderer renderer;""")
    a = once(a, "    volatile int connFd = -1; // renderer.connFdPtr ABI: full synchronization still blocked",
             "    int connFd = -1; // accessed only under m8ConnectionMutex")
    a = once(a, "    std::atomic<bool> m8ConnectionLive{false};\n", "")
    a = once(a, "    int xcallback(int fd, int events);", "    int xcallback(int fd, int events, std::uint64_t generation);")
    a = once(a, """    if (!resource || !resource->m8ConnectionLive.load(std::memory_order_acquire))
        return 0;
    const int result = resource->xcallback(fd, events);
    if (!result) resource->m8ConnectionLive.store(false, std::memory_order_release);""",
             """    if (!resource || !resource->m8Writer.matches(fd, binding->generation))
        return 0;
    const int result = resource->xcallback(fd, events, binding->generation);
    if (!result) (void)resource->m8Writer.revoke(fd, binding->generation);""")
    a = once(a, """    renderer.init(callerEnv, view);
    renderer.connFdPtr = &connFd; // lets the renderer thread wake up a GPU copy waiter""",
             """    renderer.connectionWriter = &m8Writer; // immutable after starting GPU worker
    renderer.init(callerEnv, view);""")
    start = a.index("int LorieViewResources::xcallback(")
    end = a.index("bool LorieViewResources::interruptBeforeDrain()", start)
    callback = a[start:end]
    callback = once(callback, "int LorieViewResources::xcallback(int fd, int events) {\n    if (fd != connFd || !m8ConnectionLive.load(std::memory_order_acquire))",
                    "int LorieViewResources::xcallback(int fd, int events, std::uint64_t generation) {\n    if (!m8Writer.matches(fd, generation))")
    callback = once(callback, """        if (fd != connFd)
            return 0;
        m8ConnectionLive.store(false, std::memory_order_release);""",
                    """        (void)m8Writer.revoke(fd, generation);""")
    # Callback reads use the immutable owner binding, never the mutable fd.
    callback = callback.replace("connFd", "fd")
    callback = once(callback, "    if (fd != -1) {", "    if (m8Writer.matches(fd, generation)) {")
    a = a[:start] + callback + a[end:]
    if a.count("    m8ConnectionLive.store(false, std::memory_order_release);\n    if (!m8OwnedConnection) return connFd == -1;") != 2:
        raise ValueError("retirement admission drift")
    a = a.replace("    m8ConnectionLive.store(false, std::memory_order_release);\n    if (!m8OwnedConnection) return connFd == -1;",
                  """    if (!m8OwnedConnection) return connFd == -1 && !m8Writer.generation();
    if (!m8Writer.revoke(m8OwnedConnection->fd, m8OwnedConnection->generation))
        return false;""")
    a = once(a, """    if (write(connFd, &e, sizeof(e)) != sizeof(e)) {
        (void)stopOwnedConnectionLocked();
        return;
    }
    ancil_send_fd(connFd, renderer.getWakeupCondFd());
    m8ConnectionLive.store(true, std::memory_order_release);""",
             """    if (!m8Writer.bootstrapAndPublish(connFd, m8OwnedConnection->generation,
                                      &e, sizeof(e), renderer.getWakeupCondFd())) {
        (void)stopOwnedConnectionLocked();
        return;
    }""")
    start = a.index("static void sendTextEvent(")
    end = a.index("\nextern char* __progname;", start)
    a = a[:start] + """static void sendTextEvent(JNIEnv *env, __unused jobject thiz, jlong ptr, jbyteArray text) {
    lastInputTimestampMs = nowMs();
    auto m8Lease = m8AcquireRenderer(ptr);
    auto* r = m8Lease.get();
    const auto generation = r ? r->m8Writer.generation() : 0;
    if (!generation || !text) return;
    jsize length = env->GetArrayLength(text);
    if (length <= 0) return;
    jbyte* str = env->GetByteArrayElements(text, nullptr);
    if (!str) return;
    const char* p = reinterpret_cast<const char*>(str);
    std::size_t remaining = static_cast<std::size_t>(length);
    mbstate_t mbstate = {0};
    while (remaining) {
        wchar_t wc;
        size_t len = mbrtowc(&wc, p, remaining, &mbstate);
        if (len == (size_t)-1 || len == (size_t)-2 || !len) break;
        lorieEvent e = { .unicode = { .t = EVENT_UNICODE, .code = (uint32_t)wc } };
        if (!r->m8Writer.sendFrame(generation, &e, sizeof(e))) break;
        p += len;
        remaining -= len;
        usleep(2500);
    }
    env->ReleaseByteArrayElements(text, str, JNI_ABORT);
}
""" + a[end:]
    a = once(a, "return r && r->m8ConnectionLive.load(std::memory_order_acquire);",
             "return r && r->m8Writer.generation() != 0;")
    a = once(a, """                if (r && r->m8ConnectionLive.load(std::memory_order_acquire) && r->connFd != -1 && text) {
                    jsize length = env->GetArrayLength(text);
                    jbyte* str = env->GetByteArrayElements(text, nullptr);
                    sendEvent(r, .clipboardSend = { .t = EVENT_CLIPBOARD_SEND, .count = (uint32_t) length });
                    write(r->connFd, str, length);
                    env->ReleaseByteArrayElements(text, str, JNI_ABORT);
                }""",
             """                const auto generation = r ? r->m8Writer.generation() : 0;
                if (generation && text) {
                    jsize length = env->GetArrayLength(text);
                    jbyte* str = length ? env->GetByteArrayElements(text, nullptr) : nullptr;
                    if (length && !str) return;
                    lorieEvent e = { .clipboardSend = { .t = EVENT_CLIPBOARD_SEND, .count = (uint32_t)length } };
                    (void)r->m8Writer.sendFrame(generation, &e, sizeof(e), str, static_cast<size_t>(length));
                    if (str) env->ReleaseByteArrayElements(text, str, JNI_ABORT);
                }""")
    a = once(a, """                if (r && r->m8ConnectionLive.load(std::memory_order_acquire) && r->connFd != -1) {
                    const char *name = (!jname || width <= 0 || height <= 0) ? nullptr : env->GetStringUTFChars(jname, JNI_FALSE);
                    sendEvent(r, .screenSize = { .t = EVENT_SCREEN_SIZE, .width = (uint16_t) width, .height = (uint16_t) height, .framerate = (uint16_t) framerate, .name_size = (name ? strlen(name) : 0) });
                    if (name) {
                        write(r->connFd, name, strlen(name));
                        env->ReleaseStringUTFChars(jname, name);
                    }
                }""",
             """                const auto generation = r ? r->m8Writer.generation() : 0;
                if (generation) {
                    const bool includeName = jname && width > 0 && height > 0;
                    const char* name = includeName ? env->GetStringUTFChars(jname, nullptr) : nullptr;
                    if (includeName && !name) return;
                    const size_t size = name ? strlen(name) : 0;
                    lorieEvent e = { .screenSize = { .t = EVENT_SCREEN_SIZE, .width = (uint16_t)width, .height = (uint16_t)height, .framerate = (uint16_t)framerate, .name_size = size } };
                    (void)r->m8Writer.sendFrame(generation, &e, sizeof(e), name, size);
                    if (name) env->ReleaseStringUTFChars(jname, name);
                }""")
    # Snapshot the generation before synchronous JNI reentry or input handling.
    if a.count("                if (r && r->m8ConnectionLive.load(std::memory_order_acquire) && r->connFd != -1) {") != 3:
        raise ValueError("single-frame JNI input inventory drift")
    a = a.replace("                if (r && r->m8ConnectionLive.load(std::memory_order_acquire) && r->connFd != -1) {",
                  "                const auto generation = r ? r->m8Writer.generation() : 0;\n                if (generation) {")
    for event in ("mouse", "stylus", "key"):
        a = once(a, "sendEvent(r, ." + event + " =", "sendEventAt(r, generation, ." + event + " =")
    for marker in ("connFdPtr", "m8ConnectionLive", "r->connFd", "(r)->connFd", "write(connFd", "ancil_send_fd(connFd"):
        if marker in a or marker in r or marker in h:
            raise ValueError("unsynchronized writer remains: " + marker)
    if a.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("JNI leases drift")
    if a.count(SEALED) != 1 or not a.rstrip().endswith(SEALED):
        raise ValueError("load denial drift")
    return a, r, h

def reject(raw):
    try:
        migrate(raw)
    except ValueError:
        return
    raise AssertionError("drift accepted")

def main():
    if len(sys.argv) != 4:
        return 2
    paths = [Path(x) for x in sys.argv[1:]]
    try:
        raw = tuple(p.read_bytes() for p in paths)
        updated = migrate(raw)
        for i in range(3):
            altered = list(raw)
            altered[i] += b"\n"
            reject(altered)
        reject(tuple(s.encode() for s in updated))
        for p, s in zip(paths, updated):
            p.write_text(s)
    except (OSError, ValueError, AssertionError) as exc:
        print("STOP:", exc, file=sys.stderr)
        return 1
    for gate in ("M8_REAL_SHARED_WRITER_SOURCE", "M8_REAL_GPU_RAW_FD_REMOVED_SOURCE",
                 "M8_REAL_JNI_FRAMED_WRITES_SOURCE", "M8_REAL_WRITER_REVOKE_BEFORE_CLOSE_SOURCE",
                 "M8_REAL_CONNECTION_WRITER_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_GPU_RETIREMENT_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
