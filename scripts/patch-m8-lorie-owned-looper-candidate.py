#!/usr/bin/env python3
"""M8-10C2: source-only real Lorie owned-looper candidate.

Composes the tested dedicated worker, session admission gate and handle
registry. No packaging/loading. Legacy renderer FD pointer and JNI global
ref cleanup remain blocked; the real source must not be executed yet.
"""
from pathlib import Path
import sys

SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"
CONNECT = "void LorieViewResources::connect(jint fd) {"
CONNECT_END = "static void startLogcat("
RAW_USERDATA = "return ((LorieViewResources*) data)->xcallback(fd, events);"
SUPPORT = {
    "m8-android-owned-looper-thread.cpp":
        'throw std::logic_error("dedicated looper cannot join itself");',
    "m8-renderer-owned-looper-adapter.h":
        'throw std::logic_error("renderer callback owner cannot join itself");',
    "m8-renderer-session-owned-looper.h":
        'throw std::logic_error("renderer session owner cannot self-join");',
}

def once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError("owned-looper source anchor drift: " + old[:100])
    return source.replace(old, new, 1)

def support_patch(source: str, marker: str) -> str:
    # Xlorie deliberately compiles with -fno-exceptions. The isolated copies
    # reject self-join without throwing; original host/device models are intact.
    return once(source, marker, "return false;")

def migrate(source: str) -> str:
    if source.count(SEALED) != 1 or not source.rstrip().endswith(SEALED):
        raise ValueError("native load denial stub drift")
    if source.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("renderer handle lease inventory drift")
    if source.count(RAW_USERDATA) != 1 or source.count("ALooper_addFd(ALooper_forThread(), fd,") != 1:
        raise ValueError("original callback registration drift")
    if source.count("anvildesk_m8::ScopedAndroidCallbackEnv callbackScope(backend);") != 1:
        raise ValueError("10C1 callback JNI scope missing")

    source = once(source, '#include "m8-renderer-jni-thread-env.h"',
        '#include "m8-renderer-jni-thread-env.h"\n#include "m8-android-owned-looper-thread.cpp"\n'
        '#include "m8-renderer-session-owned-looper.h"')
    source = once(source, "struct LorieViewResources {", """// Per-connection stable client context; never pass raw LorieViewResources
// as Android platform callback userdata. The owner retains its trampoline
// context, and this binding, until the owned poll thread has actually joined.
struct M8OwnedConnection {
    const jlong handle;
    const std::uint64_t generation;
    const int fd;
    anvildesk_m8::RendererSessionOwnedLooper owner;
    M8OwnedConnection(jlong h, std::uint64_t g, int f) : handle(h), generation(g), fd(f) {}
};

static thread_local unsigned m8RendererLeaseDepth = 0;
static thread_local bool m8InOwnedCallback = false;

struct LorieViewResources {""")
    source = once(source, "    volatile int connFd = -1;",
        """    volatile int connFd = -1; // renderer.connFdPtr ABI: full synchronization still blocked
    jlong m8Handle = 0; // assigned before publication to Java
    std::uint64_t m8ConnectionGeneration = 0;
    std::atomic<bool> m8ConnectionLive{false};
    std::mutex m8ConnectionMutex;
    std::unique_ptr<M8OwnedConnection> m8OwnedConnection;
    bool stopOwnedConnectionLocked();
    bool stopOwnedConnection();""")
    source = once(source, """static M8LorieHandleRegistry::Lease m8AcquireRenderer(jlong handle) {
    if (handle <= 0) return {};
    return m8RendererRegistry().acquire(static_cast<M8LorieHandleRegistry::Handle>(handle));
}""", """// A synchronous Java reentry must not invalidate/drain its own lease.
class M8RendererAccess final {
public:
    explicit M8RendererAccess(M8LorieHandleRegistry::Lease lease) : lease_(std::move(lease)) {
        if (lease_) ++m8RendererLeaseDepth;
    }
    ~M8RendererAccess() { if (lease_) --m8RendererLeaseDepth; }
    M8RendererAccess(const M8RendererAccess&) = delete;
    M8RendererAccess& operator=(const M8RendererAccess&) = delete;
    LorieViewResources* get() const noexcept { return lease_.get(); }
private:
    M8LorieHandleRegistry::Lease lease_;
};

static M8RendererAccess m8AcquireRenderer(jlong handle) {
    if (handle <= 0) return M8RendererAccess(M8LorieHandleRegistry::Lease{});
    return M8RendererAccess(m8RendererRegistry().acquire(
        static_cast<M8LorieHandleRegistry::Handle>(handle)));
}

static int m8OwnedConnectionDispatch(int fd, int events, void* userdata) {
    auto* binding = static_cast<M8OwnedConnection*>(userdata);
    if (!binding || fd != binding->fd || !binding->generation || m8InOwnedCallback)
        return 0;
    struct CallbackEntry {
        CallbackEntry() { m8InOwnedCallback = true; }
        ~CallbackEntry() { m8InOwnedCallback = false; }
    } entry;
    auto lease = m8AcquireRenderer(binding->handle);
    auto* resource = lease.get();
    if (!resource || !resource->m8ConnectionLive.load(std::memory_order_acquire))
        return 0;
    const int result = resource->xcallback(fd, events);
    if (!result) resource->m8ConnectionLive.store(false, std::memory_order_release);
    return result;
}

static void m8RetireRenderer(jlong handle) {
    if (handle <= 0 || m8InOwnedCallback || m8RendererLeaseDepth) {
        log(ERROR, "renderer destroy denied during callback or reentrant JNI lease");
        return;
    }
    using Handle = M8LorieHandleRegistry::Handle;
    // Process-lifetime quarantine: a failed join cannot free the worker,
    // userdata or renderer. Calling destroy again with the original token
    // retries; no invalidated handle is ever re-published.
    static std::mutex lock;
    static auto* pending = new std::map<Handle, std::shared_ptr<LorieViewResources>>();
    std::lock_guard<std::mutex> guard(lock);
    const auto token = static_cast<Handle>(handle);
    auto it = pending->find(token);
    if (it == pending->end()) {
        auto retired = m8RendererRegistry().invalidateAndDrain(token);
        if (!retired) return;
        it = pending->emplace(token, std::move(retired)).first;
    }
    if (!it->second->stopOwnedConnection()) {
        log(ERROR, "renderer retirement pending owned-worker join");
        return;
    }
    // 10C3 still must replace the legacy destructor's JNI reference cleanup.
    pending->erase(it);
}""")
    source = once(source,
        "    auto handle = m8RendererRegistry().publish(std::make_shared<LorieViewResources>(env, thiz));",
        """    auto resource = std::make_shared<LorieViewResources>(env, thiz);
    auto handle = m8RendererRegistry().publish(resource);""")
    source = once(source, "    return static_cast<jlong>(handle);",
        """    resource->m8Handle = static_cast<jlong>(handle);
    return resource->m8Handle;""")
    source = once(source, """    if (connFd != -1) {
        ALooper_removeFd(ALooper_forThread(), connFd);
        close(connFd);
        connFd = -1;
    }

    renderer.destroy();""", """    // When called here the nativeDestroy retirement path must already have
    // joined the poll worker. Never allow a joinable owner to be freed.
    if (!stopOwnedConnection()) std::terminate();

    renderer.destroy();""")
    source = once(source, """        // This is still the legacy registered-looper/FD cleanup path.
        // The next checkpoint must replace it with owned-worker retirement.
        if (fd != connFd)
            return 0;
        ALooper_removeFd(ALooper_forThread(), fd);
        close(connFd);
        connFd = -1;
        renderer.setSharedState(nullptr);
        renderer.removeAllBuffers();
        log(DEBUG, "disconnected");""", """        // Returning zero deregisters this callback on the owned looper.
        // Only the external owner may remove/close the FD and retire renderer buffers.
        if (fd != connFd)
            return 0;
        m8ConnectionLive.store(false, std::memory_order_release);
        log(DEBUG, "disconnected; pending external owned-worker retirement");""")
    source = once(source, """int LorieViewResources::xcallback(int fd, int events) {
    if (fd != connFd)
        return 0;""",
        """int LorieViewResources::xcallback(int fd, int events) {
    if (fd != connFd || !m8ConnectionLive.load(std::memory_order_acquire))
        return 0;""")
    if source.count(CONNECT) != 1 or source.count(CONNECT_END) != 1:
        raise ValueError("real connect method boundary drift")
    old_connect = source.split(CONNECT, 1)[1].split(CONNECT_END, 1)[0]
    if old_connect.count(RAW_USERDATA) != 1:
        raise ValueError("real connect callback registration drift")
    source = once(source, CONNECT + old_connect, """bool LorieViewResources::stopOwnedConnectionLocked() {
    m8ConnectionLive.store(false, std::memory_order_release);
    if (!m8OwnedConnection) return connFd == -1;
    // Interrupt the blocking socket read before waiting for the poll worker.
    // Keep the actual descriptor and context alive on any removal failure.
    if (connFd != m8OwnedConnection->fd || connFd < 0)
        return false;
    if (shutdown(connFd, SHUT_RDWR) < 0 && errno != ENOTCONN)
        return false;
    if (!m8OwnedConnection->owner.shutdownAndJoin()) return false;
    close(connFd);
    connFd = -1;
    renderer.setSharedState(nullptr);
    renderer.removeAllBuffers();
    m8OwnedConnection.reset();
    return true;
}

bool LorieViewResources::stopOwnedConnection() {
    if (m8InOwnedCallback) return false;
    std::lock_guard<std::mutex> lock(m8ConnectionMutex);
    return stopOwnedConnectionLocked();
}

void LorieViewResources::connect(jint fd) {
    // Never wait behind the join of our own callback worker. Java-side
    // deferred reentry and descriptor transfer acknowledgements need review.
    if (m8InOwnedCallback) return;
    std::lock_guard<std::mutex> lock(m8ConnectionMutex);
    if (fd == connFd) return;
    if (!stopOwnedConnectionLocked()) {
        if (fd >= 0) close(fd);
        return;
    }
    if (fd < 0) return;
    if (m8Handle <= 0 || m8ConnectionGeneration == (std::numeric_limits<std::uint64_t>::max)()) {
        close(fd);
        return;
    }
    // One generation and one callback userdata per worker. Never recycle a
    // generation or publish a new FD until the previous worker has joined.
    m8OwnedConnection = std::make_unique<M8OwnedConnection>(
        m8Handle, ++m8ConnectionGeneration, fd);
    connFd = fd;
    lorieEvent e = { .type = EVENT_RENDERER_WAKEUP_COND };
    if (write(connFd, &e, sizeof(e)) != sizeof(e)) {
        (void)stopOwnedConnectionLocked();
        return;
    }
    ancil_send_fd(connFd, renderer.getWakeupCondFd());
    m8ConnectionLive.store(true, std::memory_order_release);
    if (!m8OwnedConnection->owner.registerCallback(
            m8OwnedConnection->generation, fd,
            ALOOPER_EVENT_INPUT | ALOOPER_EVENT_ERROR | ALOOPER_EVENT_HANGUP,
            &m8OwnedConnectionDispatch, m8OwnedConnection.get())) {
        (void)stopOwnedConnectionLocked();
        return;
    }
    log(DEBUG, "XCB connection registered with owned poll worker");
}

""")
    source = once(source, """                if (ptr <= 0) return;
                // Only the JNI handle lifetime is drained in this candidate.
                // Raw platform callbacks and destructor thread affinity are NOT safe yet.
                auto retired = m8RendererRegistry().invalidateAndDrain(
                    static_cast<M8LorieHandleRegistry::Handle>(ptr));
                retired.reset();""", "                m8RetireRenderer(ptr);")
    source = once(source, "return r && r->connFd != -1;",
                  "return r && r->m8ConnectionLive.load(std::memory_order_acquire);")
    # Suppress new sends after callback admission closes. This is not a
    # synchronization proof for the legacy renderer.connFdPtr or an already
    # accepted send; the actual retire review still has to close that race.
    source = once(source, "(r)->connFd != -1", "(r)->m8ConnectionLive.load(std::memory_order_acquire) && (r)->connFd != -1")
    if source.count("r->connFd != -1") < 1:
        raise ValueError("real send FD inventory drift")
    source = source.replace("r->connFd != -1", "r->m8ConnectionLive.load(std::memory_order_acquire) && r->connFd != -1")
    if RAW_USERDATA in source or "ALooper_addFd(" in source or "ALooper_removeFd(" in source or "ALooper_forThread()" in source:
        raise ValueError("direct activity.cpp looper registration/removal not eliminated")
    if source.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("JNI lease count changed")
    if source.count(SEALED) != 1 or not source.rstrip().endswith(SEALED):
        raise ValueError("native load denial changed")
    return source

def reject(source: str) -> None:
    try:
        migrate(source)
    except ValueError:
        return
    raise AssertionError("owned-looper transform accepted drift")

def main() -> int:
    if len(sys.argv) != 2:
        print("usage: patch-m8-lorie-owned-looper-candidate.py ACTIVITY_CPP", file=sys.stderr)
        return 2
    p = Path(sys.argv[1])
    try:
        original = p.read_text(encoding="utf-8")
        updated = migrate(original)
        reject(original.replace(SEALED, SEALED.replace("JNI_ERR", "JNI_OK")))
        reject(original.replace(RAW_USERDATA, "return 0;"))
        reject(updated)
        # Prepare only disposable copies, after every source and self-join
        # anchor passed. The repository's accepted prototypes are unchanged.
        support = {}
        for name, marker in SUPPORT.items():
            path = p.with_name(name)
            raw = path.read_text(encoding="utf-8")
            support[path] = support_patch(raw, marker)
        for path, patched in support.items():
            path.write_text(patched, encoding="utf-8")
        p.write_text(updated, encoding="utf-8")
    except (OSError, ValueError, AssertionError) as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        return 1
    print("M8_REAL_OWNED_LOOPER_TRANSFORM=PASS")
    print("M8_REAL_PLATFORM_RAW_RENDERER_USERDATA_REMOVED=PASS")
    print("M8_REAL_OWNED_LOOPER_RETIRE_BEFORE_REPLACEMENT_SOURCE=PASS")
    print("M8_REAL_FAILED_JOIN_RETAINED_SOURCE=PASS")
    print("M8_REAL_REENTRANT_JOIN_DENIAL_SOURCE=PASS")
    print("M8_REAL_OWNED_LOOPER_DRIFT_NEGATIVE_CONTROLS=PASS")
    print("M8_LORIE_CALLBACK_MIGRATION_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
