#!/usr/bin/env python3
"""M8-10C3C3C3C: independent operation deadlines and conservative import admission."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "555279f1dcd36c15fdb0b3fd2247adccacfcf59a18c3d1a86b420bb1e2e2f2e9",
    "9856e1f6f22216054f6eb95fa16d2b3436a7cb42256853929f82daab577ac5d1",
    "617e7d1d9522f99bd0fd33975f2c5b8c102cf4f2e17aeb1f9f7fc88a2c7e4aca",
    "1a96c1092f377e25982808a13db5e3cfee9e6b7db627fb65ad20cd5edf175704",
    "f8fc1059f689a6efdf9ae9eed3c65ee3f65ce5d33b00f74a585059214d72d2ba",
    "feed5e076fa3585877a93aacba768b4cb4f67396f6df67f980f573541144ddcf",
    "1993e7a09c11d3b8337fe05ccb95f22120637fb771d0dc5ce4ffa2c83fb814f3",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("native watchdog source drift: " + old[:110])
    return s.replace(old, new, 1)

def guard(s, sig, kind, budget, name="nativeWatch"):
    return once(s, sig, sig + "\n    M8_NATIVE_SCOPE(" + name + ", M8_NATIVE_" + kind + ", M8_NATIVE_" + budget + "_MS);")

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("prior native watchdog source digest drift")
    o,h,c,b,r,a,cm = (x.decode() for x in raw)
    h = once(h, '#include "m8-lorie-root-publication.h"',
             '#include "m8-lorie-root-publication.h"\n#include "m8-native-call-watchdog.h"')
    b = once(b, '#include "buffer.h"', '#include "buffer.h"\n#include "m8-native-call-watchdog.h"')
    cm = once(cm, '        "lorie/buffer.c"','        "lorie/buffer.c"\n        "lorie/m8-native-call-watchdog.c"')
    # The detached monitor owns no JNI or EGL resource and is process-long;
    # the DSO must not be unloaded while its thread is executing.
    cm = once(cm, 'target_link_options(Xlorie PRIVATE "-Wl,--as-needed"',
              'target_link_options(Xlorie PRIVATE "-Wl,-z,nodelete" "-Wl,--as-needed"')
    buffer_scopes = (
        ("int LorieBuffer_createRegion(char const* name, size_t size) {", "RESOURCE", "RESOURCE"),
        ("static LorieBuffer* allocate(int32_t width, int32_t stride, int32_t height, int8_t format, int8_t type, AHardwareBuffer *buf, int fd, size_t size, off_t offset, bool takeFd) {", "RESOURCE", "RESOURCE"),
        ("__LIBC_HIDDEN__ LorieBuffer* LorieBuffer_allocate(int32_t width, int32_t height, int8_t format, int8_t type) {", "RESOURCE", "RESOURCE"),
        ("__LIBC_HIDDEN__ void LorieBuffer_convert(LorieBuffer* buffer, int8_t type, int8_t format) {", "CPU_MAPPING", "MAP"),
        ("__LIBC_HIDDEN__ void __LorieBuffer_free(LorieBuffer* buffer) {", "RESOURCE", "RESOURCE"),
        ("__LIBC_HIDDEN__ int LorieBuffer_lock(LorieBuffer* buffer, void** out) {", "CPU_MAPPING", "MAP"),
        ("__LIBC_HIDDEN__ int LorieBuffer_unlock(LorieBuffer* buffer) {", "CPU_MAPPING", "MAP"),
        ("__LIBC_HIDDEN__ bool m8LorieBuffer_sendStrict(LorieBuffer* buffer, int socketFd, int64_t deadline) {", "TRANSFER", "TRANSFER"),
        ("__LIBC_HIDDEN__ bool m8LorieBuffer_fdContains(int fd, uint64_t offset, size_t bytes) {", "RESOURCE", "RESOURCE"),
        ("static bool m8_lorie_recv_hardware(int fd, int64_t deadline, AHardwareBuffer** out) {", "TRANSFER", "TRANSFER"),
        ("__LIBC_HIDDEN__ bool m8LorieBuffer_recvStrict(int socketFd, int64_t deadline, LorieBuffer** outBuffer) {", "TRANSFER", "TRANSFER"),
        ("__LIBC_HIDDEN__ void LorieBuffer_attachToGL(LorieBuffer* buffer) {", "GRAPHICS", "GRAPHICS"),
        ("__LIBC_HIDDEN__ void LorieBuffer_bindTexture(LorieBuffer *buffer) {", "GRAPHICS", "GRAPHICS"),
        ("void LorieBuffer_describeAHardwareBuffer(AHardwareBuffer* buffer, AHardwareBuffer_Desc* outDesc) {", "RESOURCE", "RESOURCE"),
    )
    for sig,kind,budget in buffer_scopes:
        b = guard(b,sig,kind,budget)

    # The wrapper formerly let a client-controlled DRI3 socket execute the
    # platform receive with no framing deadline. It must not remain an
    # alternate entry into the trusted renderer transport.
    b = once(b, """int LorieBuffer_recvAHardwareBufferHandleFromUnixSocket(int socketFd, AHardwareBuffer** outBuffer) {
    if (__builtin_available(android 26, *))
        return AHardwareBuffer_recvHandleFromUnixSocket(socketFd, outBuffer);
    return -ENOSYS;
}""", """int LorieBuffer_recvAHardwareBufferHandleFromUnixSocket(int socketFd, AHardwareBuffer** outBuffer) {
    (void)socketFd;
    if (outBuffer) *outBuffer = NULL;
    return -ENOTSUP; // client socket import is not an admitted blocking owner
}""")
    b = once(b, """        return m8_lorie_send_exact(socketFd, &wire, sizeof(wire), deadline) &&
               m8_lorie_send_one_fd(socketFd, buffer->fd, deadline);""",
             """        return m8_lorie_send_exact(socketFd, &wire, sizeof(wire), deadline) &&
               m8_lorie_send_one_fd(socketFd, buffer->fd, deadline) &&
               m8_lorie_remaining_ms(deadline) > 0;""")
    b = once(b, """    *outBuffer = buffer;
    return true;

fail:""", """    if (!m8_lorie_remaining_ms(deadline)) goto fail;
    *outBuffer = buffer;
    return true;

fail:""")
    # No map or handle publication on a null successful native allocation.
    b = once(b, """        if (err != 0)
            return;

        if (__builtin_available(android 26, *))
            AHardwareBuffer_describe(b, &desc);""",
             """        if (err != 0 || !b)
            return;

        if (__builtin_available(android 26, *))
            AHardwareBuffer_describe(b, &desc);""")

    o = once(o, '#include "lorie.h"', '#include "lorie.h"\n#include "m8-lorie-dri3-import-policy.h"')
    for sig,kind,budget in (
        ("static void m8SignalRendererCond(void) {","CONTROL","CONTROL"),
        ("void m8LorieRetireRendererWakeupCond(void) {","RETIREMENT","RETIREMENT"),
        ("static Bool lorieSetRendererWakeupCondWorkProc(__unused ClientPtr client, void* closure) {","TRANSFER","TRANSFER"),
        ("void lorieActivityConnected(void) {","CONTROL","CONTROL"),
        ("static bool m8PublishRoot(PixmapPtr pixmap) {","CONTROL","CONTROL"),
    ):
        o = guard(o,sig,kind,budget)
    # Check raw storage before allocation. Deny the opaque client handshake
    # instead of using a process kill as a client-controlled import timeout.
    start = o.index("static PixmapPtr loriePixmapFromFds(")
    end = o.index("static int lorieGetFormats", start)
    o = o[:start] + """static PixmapPtr loriePixmapFromFds(ScreenPtr screen, CARD8 num_fds, const int *fds, CARD16 width, CARD16 height,
                                    const CARD32 *strides, const CARD32 *offsets, CARD8 depth, CARD8 bpp, CARD64 modifier) {
    const CARD64 RAW_MMAPPABLE_FD = 1274;
    if (!screen || num_fds != 1 || !fds || !strides || !offsets || (depth != 24 && depth != 32) ||
        (modifier != DRM_FORMAT_MOD_INVALID && modifier != DRM_FORMAT_MOD_LINEAR && modifier != RAW_MMAPPABLE_FD))
        return NULL; // includes opaque AHB socket imports
    M8_NATIVE_SCOPE(nativeWatch, M8_NATIVE_RESOURCE, M8_NATIVE_RESOURCE_MS);
    if (!m8_dri3_raw_fd_allowed(fds[0], width, height, bpp, strides[0], offsets[0]))
        return NULL;

    PixmapPtr pixmap = screen->CreatePixmap(screen, 0, 0, depth, 0);
    if (!pixmap) return NULL;
    LoriePixmapPriv* priv = exaGetPixmapDriverPrivate(pixmap);
    if (priv) {
        priv->imported = true;
        priv->buffer = LorieBuffer_wrapFileDescriptor(width, strides[0]/4, height,
            AHARDWAREBUFFER_FORMAT_B8G8R8A8_UNORM, fds[0], offsets[0]);
        if (priv->buffer) {
            screen->ModifyPixmapHeader(pixmap, width, height, 0, 0, strides[0], NULL);
            return pixmap;
        }
    }
    screen->DestroyPixmap(pixmap);
    return NULL;
}

""" + o[end:]

    # Existing compiler/link gates remain at the same pinned target. The
    # monitor is scoped around active calls, never the renderer's idle loop.
    for sig,kind,budget in (
        ("static bool waitForFence(EGLDisplay egl_display, EGLSync fence, EGLint flags) {","GRAPHICS","GRAPHICS"),
        ("bool Renderer::init(JNIEnv* env, jobject view) {","CONTROL","CONTROL"),
        ("bool Renderer::destroy(JNIEnv* current) {","RETIREMENT","RETIREMENT"),
        ("void Renderer::testCapabilities(int* legacy_drawing, int* gpu_present_disabled) {","GRAPHICS","GRAPHICS"),
        ("void Renderer::setSharedState(struct lorie_shared_server_state* newState, uint64_t generation) {","CONTROL","CONTROL"),
        ("void Renderer::addBuffer(LorieBuffer* buf) {","RESOURCE","RESOURCE"),
        ("void Renderer::removeBuffer(uint64_t id) {","RESOURCE","RESOURCE"),
        ("void Renderer::removeAllBuffers() {","RETIREMENT","RETIREMENT"),
        ("void Renderer::setWindow(JNIEnv *env, jobject jsfc) {","CONTROL","CONTROL"),
        ("void Renderer::applyPendingGpuCopies() {","GRAPHICS","GRAPHICS"),
        ("void Renderer::redrawLocked(bool* waitingForBuffers) {","GRAPHICS","GRAPHICS"),
    ):
        r = guard(r,sig,kind,budget)
    r = guard(r,"void* Renderer::initThread() {","CONTROL","CONTROL","lifetimeWatch")
    r = once(r, """    if (!cursor.id || !worker->markReady())
        return nullptr;
    threadLoop();
    return nullptr;""", """    if (!cursor.id || !worker->markReady())
        return nullptr;
    lifetimeWatch.finish(); // no active startup lease during idle
    threadLoop();
    // Declared before attachment and graphics guards: stays armed through
    // every retirement destructor, including EGL cleanup and JVM detach.
    lifetimeWatch.arm(M8_NATIVE_RETIREMENT, M8_NATIVE_RETIREMENT_MS);
    return nullptr;""")
    r = once(r, """        if (stopping)
            break;

        if (stateChanged) {""", """        if (stopping)
            break;

        M8_NATIVE_SCOPE(activeIteration, M8_NATIVE_GRAPHICS, M8_NATIVE_GRAPHICS_MS);
        if (stateChanged) {""")
    # Native setters can block on a worker that owns stateLock. Start the
    # deadline before acquiring it. Scope ends after unlocking.
    macro = '#define withStateLock(body) do { \\\n'
    r = once(r, macro, macro+'    M8_NATIVE_SCOPE(setterWatch, M8_NATIVE_CONTROL, M8_NATIVE_CONTROL_MS); \\\n')
    for sig,kind,budget in (
        ("static int m8OwnedConnectionDispatch(int fd, int events, void* userdata) {","CONTROL","CONTROL"),
        ("__attribute__((noinline)) static void m8RetireRenderer(JNIEnv* env, jlong handle) {","RETIREMENT","RETIREMENT"),
        ("static jlong nativeInit(JNIEnv *env, jobject thiz) {","CONTROL","CONTROL"),
        ("bool LorieViewResources::finishRetirement(JNIEnv* current) {","RETIREMENT","RETIREMENT"),
        ("int LorieViewResources::xcallback(int fd, int events, std::uint64_t generation) {","CONTROL","CONTROL"),
        ("bool LorieViewResources::stopOwnedConnection() {","RETIREMENT","RETIREMENT"),
        ("void LorieViewResources::connect(jint fd) {","CONTROL","CONTROL"),
    ):
        a = guard(a,sig,kind,budget)
    for sig,kind,budget in (
        ("static bool m8ServerSendEvent(const lorieEvent& event, const void* data = nullptr, size_t size = 0) {","TRANSFER","TRANSFER"),
        ("void lorieSendClipboardData(const char* data) {","TRANSFER","TRANSFER"),
        ("static Bool m8FinishServerRetirement(__unused ClientPtr client, void* closure) {","RETIREMENT","RETIREMENT"),
        ("void handleLorieEvents(int fd, __unused int ready, void *cookie) {","CONTROL","CONTROL"),
        ("void m8LorieAbortRendererConnection(void) {","CONTROL","CONTROL"),
        ("static jobject getXConnection(JNIEnv *env, __unused jobject cls) {","CONTROL","CONTROL"),
        ("bool m8LorieRegisterBufferChecked(LorieBuffer* buffer) {","TRANSFER","TRANSFER"),
        ("bool lorieSendSharedServerState(int memfd) {","TRANSFER","TRANSFER"),
        ("void lorieUnregisterBuffer(LorieBuffer* buffer) {","TRANSFER","TRANSFER"),
    ):
        c = guard(c,sig,kind,budget)

    c = once(c, """    if (!QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {
        const int fd = static_cast<int>(reinterpret_cast<intptr_t>(closure));
        if (!pScreenPtr""", """    if (!QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {
        M8_NATIVE_SCOPE(connectionWatch, M8_NATIVE_CONTROL, M8_NATIVE_CONTROL_MS);
        const int fd = static_cast<int>(reinterpret_cast<intptr_t>(closure));
        if (!pScreenPtr""")

    # Exact source inventory and ordering: no synthetic completion or native
    # load authorization changed by this stage.
    assert b.count("M8_NATIVE_SCOPE(") == len(buffer_scopes)
    assert b.count("AHardwareBuffer_recvHandleFromUnixSocket(") == 1
    assert "AHARDWAREBUFFER_SOCKET_FD" not in o and "m8_dri3_raw_fd_allowed(" in o
    assert r.index("lifetimeWatch.finish();") < r.index("    threadLoop();") < r.index("lifetimeWatch.arm(")
    assert r.index("pthread_cond_wait(stateCond, &stateLock);") < r.index("M8_NATIVE_SCOPE(activeIteration")
    assert r.count("M8_NATIVE_SCOPE(") == 14
    assert o.count("M8_NATIVE_SCOPE(") == 6 and a.count("M8_NATIVE_SCOPE(") == 7 and c.count("M8_NATIVE_SCOPE(") == 10
    assert "M8_NATIVE_SCOPE" not in cm and "-Wl,-z,nodelete" in cm
    assert "return JNI_ERR;" in a
    return (o,h,c,b,r,a,cm)

def main():
    if len(sys.argv) != 8:
        return 2
    paths = list(map(Path, sys.argv[1:]))
    try:
        raw = tuple(p.read_bytes() for p in paths)
        changed = migrate(raw)
        for i in range(len(raw)):
            probe = list(raw); probe[i] += b"\n"
            try: migrate(probe)
            except ValueError: pass
            else: raise AssertionError("source drift accepted")
        for p, content in zip(paths, changed):
            p.write_text(content)
    except (AssertionError, ValueError, OSError) as e:
        print("STOP:", e, file=sys.stderr)
        return 1
    for gate in ("M8_NATIVE_CPU_BACKEND_WATCH_SOURCE", "M8_NATIVE_HANDLE_DEADLINE_SOURCE",
                 "M8_NATIVE_ACTIVE_GRAPHICS_WATCH_SOURCE", "M8_NATIVE_IDLE_EXCLUSION_SOURCE",
                 "M8_NATIVE_OWNER_RETIRE_WATCH_SOURCE", "M8_NATIVE_DRI3_IMPORT_ADMISSION_SOURCE",
                 "M8_NATIVE_PROCESS_LIFETIME_DSO_SOURCE", "M8_NATIVE_WATCHDOG_SOURCE_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    for gate in ("M8_NATIVE_BACKEND_RUNTIME_VERIFIED", "M8_PROCESS_RESTART_AUTHORIZED",
                 "M8_DRI3_OPAQUE_IMPORT_AUTHORIZED", "M8_DIRECT_FLIP_AUTHORIZED",
                 "M8_RENDERER_RECONNECT_AUTHORIZED", "M8_NATIVE_LOAD_AUTHORIZED"):
        print(gate + "=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
