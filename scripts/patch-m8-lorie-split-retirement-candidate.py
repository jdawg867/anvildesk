#!/usr/bin/env python3
"""M8-10C3A: split invalidation and drain, current-thread view reference cleanup.

Only transforms the prior sealed real-source candidate. GPU worker and
descriptor synchronization are still unverified; never load this library.
"""
from hashlib import sha256
from pathlib import Path
import sys

PIN = "1ef2e8f2dfaf53576b484caac6e08fdfce08a67290aa803fadf5480a46f79f2e"
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("retirement source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("10C2 activity pin drift")
    s = raw.decode()
    s = once(s, "    // Legacy destruction is still blocked pending owned-worker retirement.\n    JNIEnv* env = nullptr;\n", "")
    s = once(s, "    std::atomic<bool> m8ConnectionLive{false};",
             """    std::atomic<bool> m8ConnectionLive{false};
    std::atomic<bool> m8Retiring{false};
    bool m8RetirementFinished = false;
    bool interruptBeforeDrain();
    bool finishRetirement(JNIEnv* current);""")
    # The static registry is deliberately process-lifetime: exit must never
    # implicitly destroy an unretired renderer from an arbitrary thread.
    s = once(s, "    static M8LorieHandleRegistry registry;\n    return registry;",
             "    static auto* registry = new M8LorieHandleRegistry();\n    return *registry;")
    start = s.index("static void m8RetireRenderer(jlong handle) {")
    end = s.index("\nstatic jclass FindClassOrDie", start)
    s = s[:start] + """__attribute__((noinline)) static void m8RetireRenderer(JNIEnv* env, jlong handle) {
    if (!env || handle <= 0 || m8InOwnedCallback || m8RendererLeaseDepth) {
        log(ERROR, "renderer destroy denied during callback or reentrant JNI lease");
        return;
    }
    using Handle = M8LorieHandleRegistry::Handle;
    using Ticket = M8LorieHandleRegistry::Retirement;
    struct Pending {
        explicit Pending(Ticket t) : ticket(std::move(t)) {}
        Ticket ticket;
        std::shared_ptr<LorieViewResources> drained;
    };
    static std::mutex lock;
    static auto* pending = new std::map<Handle, Pending>();
    // A reentry from a different native thread must not wait behind a join.
    // The void JNI ABI does not acknowledge retry yet; keep load denied.
    std::unique_lock<std::mutex> guard(lock, std::try_to_lock);
    if (!guard.owns_lock()) {
        log(ERROR, "renderer retirement busy; retry required");
        return;
    }
    const auto token = static_cast<Handle>(handle);
    auto it = pending->find(token);
    if (it == pending->end()) {
        auto ticket = m8RendererRegistry().closeAdmission(token);
        if (!ticket) return;
        it = pending->try_emplace(token, std::move(ticket)).first;
    }
    auto& retired = it->second;
    if (!retired.drained) {
        // The ticket retains the invalidated resource even if interrupt fails.
        // Never wait for a blocked read before signaling its descriptor.
        if (!retired.ticket.get()->interruptBeforeDrain()) {
            log(ERROR, "renderer interruption pending; retry required");
            return;
        }
        retired.drained = retired.ticket.takeAfterDrain();
    }
    if (!retired.drained->finishRetirement(env)) {
        log(ERROR, "renderer retirement pending owned-worker join or JNI cleanup");
        return;
    }
    pending->erase(it);
}

""" + s[end:]
    s = once(s, "    if (handle > static_cast<M8LorieHandleRegistry::Handle>((std::numeric_limits<jlong>::max)())) {\n        m8RendererRegistry().invalidateAndDrain(handle);\n        return 0;\n    }",
             """    if (!handle || handle > static_cast<M8LorieHandleRegistry::Handle>((std::numeric_limits<jlong>::max)())) {
        m8RendererRegistry().invalidateAndDrain(handle);
        // No Java owner received this handle, so no future retry is possible.
        if (!resource->finishRetirement(env)) std::terminate();
        return 0;
    }""")
    s = once(s, "    env = callerEnv; // current constructor thread; legacy destructor not approved",
             "    JNIEnv* const env = callerEnv; // constructor-local; never stored")
    start = s.index("LorieViewResources::~LorieViewResources() {")
    end = s.index("\nint LorieViewResources::xcallback", start)
    s = s[:start] + """LorieViewResources::~LorieViewResources() {
    // All active JNI/looper accesses must be retired explicitly. Destruction
    // itself never uses JNI or attempts to join an arbitrary worker.
    if (!m8RetirementFinished || thiz || activity || m8OwnedConnection)
        std::terminate();
}

bool LorieViewResources::finishRetirement(JNIEnv* current) {
    if (m8RetirementFinished) return true;
    JavaVM* vm = nullptr;
    if (!current || current->GetJavaVM(&vm) != JNI_OK || vm != callbackVm)
        return false;
    // Check that the incoming environment is the current thread's environment.
    void* observed = nullptr;
    if (!vm || vm->GetEnv(&observed, JNI_VERSION_1_6) != JNI_OK || observed != current)
        return false;
    if (!stopOwnedConnection()) return false;
    destroyed = true;
    // 10C3B must still audit Renderer::destroy's GPU worker and resource
    // release. These two view-owned global refs are distinct from its refs.
    renderer.destroy();
    if (thiz) {
        current->DeleteGlobalRef(thiz);
        thiz = nullptr;
    }
    if (activity) {
        current->DeleteGlobalRef(activity);
        activity = nullptr;
    }
    m8RetirementFinished = true;
    return true;
}

""" + s[end:]
    s = once(s, "bool LorieViewResources::stopOwnedConnectionLocked() {",
             """bool LorieViewResources::interruptBeforeDrain() {
    m8Retiring.store(true, std::memory_order_release);
    // Do not block behind a concurrent connect/worker join. The ticket
    // retains this instance and callers may retry the interruption.
    std::unique_lock<std::mutex> lock(m8ConnectionMutex, std::try_to_lock);
    if (!lock.owns_lock()) return false;
    m8ConnectionLive.store(false, std::memory_order_release);
    if (!m8OwnedConnection) return connFd == -1;
    if (connFd != m8OwnedConnection->fd || connFd < 0) return false;
    return shutdown(connFd, SHUT_RDWR) == 0 || errno == ENOTCONN;
}

bool LorieViewResources::stopOwnedConnectionLocked() {""")
    s = once(s, "    if (fd == connFd) return;\n    if (!stopOwnedConnectionLocked()) {",
             """    if (fd == connFd) return;
    if (m8Retiring.load(std::memory_order_acquire)) {
        if (fd >= 0) close(fd);
        return;
    }
    if (!stopOwnedConnectionLocked()) {""")
    s = once(s, "                m8RetireRenderer(ptr);", "                m8RetireRenderer(env, ptr);")
    if s.count(SEALED) != 1 or not s.rstrip().endswith(SEALED):
        raise ValueError("native deny-load gate drift")
    if s.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("JNI lease inventory drift")
    return s

def reject(raw):
    try:
        migrate(raw)
    except ValueError:
        return
    raise AssertionError("retirement drift accepted")

def main():
    if len(sys.argv) != 2:
        return 2
    p = Path(sys.argv[1])
    try:
        raw = p.read_bytes()
        transformed = migrate(raw)
        reject(raw + b"\n")
        reject(raw.replace(b"JNI_ERR;", b"JNI_OK;"))
        reject(transformed.encode())
        p.write_text(transformed)
    except (OSError, ValueError, AssertionError) as exc:
        print("STOP:", exc, file=sys.stderr)
        return 1
    for gate in ("M8_SPLIT_RETIREMENT_SOURCE", "M8_INTERRUPT_BEFORE_DRAIN_SOURCE",
                 "M8_INVALIDATED_TICKET_RETAINED_SOURCE", "M8_VIEW_REF_CURRENT_ENV_SOURCE",
                 "M8_RETIREMENT_SOURCE_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_GPU_RETIREMENT_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
