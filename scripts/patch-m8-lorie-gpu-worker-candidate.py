#!/usr/bin/env python3
"""M8-10C3B2A: actual GPU pthread ownership and startup/retirement gate."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "b32fa5ca4c662f8c0949d07ab9ffc8a1e87300ba80f603472f02a4eee02282e3",
    "8067ed4da916f785b45702d32f9711588d72db0f7b7f1e887fe8dea072b9118e",
    "a995f1f90cccb4d39190381914be7d51b58969a1442c64f62d8574e820d51925",
)
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("GPU worker source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("10C3B1 pins drift")
    a, r, h = (x.decode() for x in raw)
    h = once(h, "namespace anvildesk_m8 { class RendererConnectionWriter; }",
             "namespace anvildesk_m8 { class RendererConnectionWriter; class RendererWorkerLifecycle; }")
    a = once(a, '#include "m8-renderer-connection-writer.h"', '#include "m8-renderer-connection-writer.h"\n#include "m8-renderer-worker-lifecycle.h"')
    r = once(r, '#include "m8-renderer-connection-writer.h"', '#include "m8-renderer-connection-writer.h"\n#include "m8-renderer-worker-lifecycle.h"')
    h = once(h, "    pthread_t thread = 0;\n    volatile bool stopping = false;",
             """    anvildesk_m8::RendererWorkerLifecycle* worker = nullptr; // external owner deletes only after join
    bool stopping = false; // protected by stateLock, including loop entry
    // These owner-only flags track partial synchronization initialization.
    bool stateLockReady = false, stateCondReady = false;
    bool finishCondReady = false, bufferLockReady = false;""")
    h = once(h, "    void init(JNIEnv* env, jobject thiz);\n    void destroy();",
             "    bool init(JNIEnv* env, jobject thiz);\n    bool destroy(JNIEnv* current);")
    # Successful attachment must be paired on every startup exit.
    r = once(r, """        return nullptr;
    }

    EGLint major, minor;
    EGLint numConfigs;""",
             """        return nullptr;
    }
    struct ThreadAttachment {
        Renderer* self;
        ~ThreadAttachment() {
            if (self->rendererEnv && self->rendererEnv->ExceptionCheck()) self->rendererEnv->ExceptionClear();
            self->jvm->DetachCurrentThread();
            self->rendererEnv = nullptr;
        }
    } attachment{this};

    EGLint major, minor;
    EGLint numConfigs = 0;""")
    r = once(r, """    eglBindAPI(EGL_OPENGL_ES_API);

    if (eglChooseConfig(egl_display, configAttribs, &cfg, 1, &numConfigs) != EGL_TRUE &&
        (*alphaAttrib = 8) &&
        eglChooseConfig(egl_display, configAttribs, &cfg, 1, &numConfigs) != EGL_TRUE)
        return printEglError("eglChooseConfig failed", __LINE__);""",
             """    if (eglBindAPI(EGL_OPENGL_ES_API) != EGL_TRUE)
        return printEglError("eglBindAPI failed", __LINE__);
    if (eglChooseConfig(egl_display, configAttribs, &cfg, 1, &numConfigs) != EGL_TRUE || numConfigs < 1) {
        *alphaAttrib = 8;
        if (eglChooseConfig(egl_display, configAttribs, &cfg, 1, &numConfigs) != EGL_TRUE || numConfigs < 1)
            return printEglError("eglChooseConfig failed", __LINE__);
    }""")
    r = once(r, """    sfc = defaultSfc = eglCreateWindowSurface(egl_display, cfg, win, nullptr);

    eglMakeCurrent(egl_display, sfc, sfc, ctx);
    eglSwapInterval(egl_display, 0);""",
             """    sfc = defaultSfc = eglCreateWindowSurface(egl_display, cfg, win, nullptr);
    if (sfc == EGL_NO_SURFACE || eglMakeCurrent(egl_display, sfc, sfc, ctx) != EGL_TRUE)
        return printEglError("renderer startup surface/current failed", __LINE__);
    eglSwapInterval(egl_display, 0);""")
    r = once(r, '        log("Xlorie: GLESv2: Unable to create shader program.\\n");',
             '        return printEglError("renderer startup shader failed", __LINE__);')
    r = once(r, '        log("Xlorie: GLESv2: Unable to create bgra shader program.\\n");',
             '        return printEglError("renderer startup BGRA shader failed", __LINE__);')
    r = once(r, """    glGenTextures(1, &cursor.id);

    threadLoop();""",
             """    glGenTextures(1, &cursor.id);
    if (!cursor.id || !worker->markReady())
        return nullptr;
    threadLoop();""")
    start = r.index("void Renderer::init(JNIEnv* env, jobject view) {")
    end = r.index("int Renderer::getWakeupCondFd() const {", start)
    r = r[:start] + """bool Renderer::init(JNIEnv* env, jobject view) {
    if (!env || !view || worker || stateLockReady || thiz) return false;
    if (env->GetJavaVM(&jvm) != JNI_OK || !jvm) return false;
    thiz = env->NewGlobalRef(view);
    if (!thiz || env->ExceptionCheck()) return false;
    // Resolve the actual view class, not the upstream package name.
    jclass clazz = env->GetObjectClass(view);
    if (!clazz || env->ExceptionCheck()) return false;
    lorieViewClass = (jclass)env->NewGlobalRef(clazz);
    env->DeleteLocalRef(clazz);
    if (!lorieViewClass || env->ExceptionCheck()) return false;
    setRendererViewportMethod = env->GetMethodID(lorieViewClass, "setRendererViewport", "(IIIIFFFF)V");
    if (!setRendererViewportMethod || env->ExceptionCheck()) return false;

    if (pthread_mutex_init(&stateLock, nullptr) != 0) return false;
    stateLockReady = true;
    pthread_condattr_t condAttr;
    if (pthread_condattr_init(&condAttr) != 0) return false;
    if (pthread_condattr_setpshared(&condAttr, PTHREAD_PROCESS_SHARED) != 0) {
        pthread_condattr_destroy(&condAttr);
        return false;
    }
    stateCondFd = LorieBuffer_createRegion("renderer-cond", sizeof(pthread_cond_t));
    if (stateCondFd >= 0) {
        void* mapping = mmap(nullptr, sizeof(pthread_cond_t), PROT_READ | PROT_WRITE, MAP_SHARED, stateCondFd, 0);
        if (mapping != MAP_FAILED) stateCond = static_cast<pthread_cond_t*>(mapping);
    }
    const bool condOk = stateCond && pthread_cond_init(stateCond, &condAttr) == 0;
    pthread_condattr_destroy(&condAttr);
    if (!condOk) return false;
    stateCondReady = true;
    if (pthread_cond_init(&stateChangeFinishCond, nullptr) != 0) return false;
    finishCondReady = true;
    if (pthread_spin_init(&bufferLock, false) != 0) return false;
    bufferLockReady = true;
    stopping = false;
    worker = new anvildesk_m8::RendererWorkerLifecycle();
    if (!worker->start(+[](void* cookie) -> void* {
        return static_cast<Renderer*>(cookie)->initThread();
    }, this)) return false;
    // Do not publish a renderer to Java before the worker confirms EGL startup.
    return worker->waitForStartup();
}

bool Renderer::destroy(JNIEnv* current) {
    if (!current || anvildesk_m8::currentRendererWorker) return false;
    if (worker && worker->hasThread()) {
        if (!stateLockReady || !stateCondReady) return false;
        if (pthread_mutex_lock(&stateLock) != 0) return false;
        stopping = true;
        pthread_cond_signal(stateCond);
        pthread_mutex_unlock(&stateLock);
        // A failed join retains every resource and the worker token.
        if (!worker->join()) return false;
    }
    delete worker;
    worker = nullptr;
    // No live worker or admitted API use may remain after this point.
    // The process-shared cond may still be mapped by the disconnected peer;
    // do not destroy that shared pthread object under a peer mapping.
    if (stateCond) {
        if (munmap(stateCond, sizeof(pthread_cond_t)) != 0) return false;
        stateCond = nullptr;
        stateCondReady = false;
    }
    if (stateCondFd >= 0) {
        close(stateCondFd);
        stateCondFd = -1; // do not retry close on a potentially recycled descriptor
    }
    if (bufferLockReady) {
        if (pthread_spin_destroy(&bufferLock) != 0) return false;
        bufferLockReady = false;
    }
    if (finishCondReady) {
        if (pthread_cond_destroy(&stateChangeFinishCond) != 0) return false;
        finishCondReady = false;
    }
    if (stateLockReady) {
        if (pthread_mutex_destroy(&stateLock) != 0) return false;
        stateLockReady = false;
    }
    // The current JNI caller was verified by finishRetirement. This releases
    // the renderer-owned refs only after successful join.
    if (thiz) { current->DeleteGlobalRef(thiz); thiz = nullptr; }
    if (lorieViewClass) { current->DeleteGlobalRef(lorieViewClass); lorieViewClass = nullptr; }
    setRendererViewportMethod = nullptr;
    ctx = EGL_NO_CONTEXT;
    return true;
}

""" + r[end:]
    r = once(r, """    bool waitingForBuffers = false;
    while (!stopping) {""",
             """    bool waitingForBuffers = false;
    pthread_mutex_lock(&stateLock);
    while (!stopping) {""")
    r = once(r, "        pthread_cond_signal(&stateChangeFinishCond);",
             "        pthread_cond_broadcast(&stateChangeFinishCond);")
    r = once(r, """    munmap(stateCond, sizeof(pthread_cond_t));
    close(stateCondFd);
    jvm->DetachCurrentThread();""",
             """    // Wakeup mapping/descriptor and renderer globals belong to the
    // external retirement owner. JVM detach is scoped by initThread.""")
    a = once(a, "    bool destroyed = true;", "    bool destroyed = true;\n    bool m8InitReady = false;")
    a = once(a, "    if (handle <= 0) return M8RendererAccess(M8LorieHandleRegistry::Lease{});",
             "    if (handle <= 0 || anvildesk_m8::currentRendererWorker)\n        return M8RendererAccess(M8LorieHandleRegistry::Lease{});")
    a = once(a, "    if (!env || handle <= 0 || m8InOwnedCallback || m8RendererLeaseDepth) {",
             "    if (!env || handle <= 0 || m8InOwnedCallback || m8RendererLeaseDepth || anvildesk_m8::currentRendererWorker) {")
    a = once(a, "static jlong nativeInit(JNIEnv *env, jobject thiz) {",
             "static jlong nativeInit(JNIEnv *env, jobject thiz) {\n    if (!env || anvildesk_m8::currentRendererWorker) return 0;")
    a = once(a, """    auto resource = std::make_shared<LorieViewResources>(env, thiz);
    auto handle = m8RendererRegistry().publish(resource);""",
             """    auto resource = std::make_shared<LorieViewResources>(env, thiz);
    if (!resource->m8InitReady) {
        if (!resource->finishRetirement(env)) std::terminate();
        return 0;
    }
    auto handle = m8RendererRegistry().publish(resource);""")
    start = a.index("LorieViewResources::LorieViewResources(JNIEnv *callerEnv, jobject view) {")
    end = a.index("\nLorieViewResources::~LorieViewResources()", start)
    a = a[:start] + """LorieViewResources::LorieViewResources(JNIEnv *callerEnv, jobject view) {
    JNIEnv* const env = callerEnv;
    if (!env || env->GetJavaVM(&callbackVm) != JNI_OK || !callbackVm) return;
    renderer.connectionWriter = &m8Writer;
    if (!renderer.init(env, view)) return;
    thiz = env->NewGlobalRef(view);
    if (!thiz || env->ExceptionCheck()) return;
    jclass cls = env->GetObjectClass(view);
    if (!cls || env->ExceptionCheck()) return;
    jfieldID activityField = env->GetFieldID(cls, "activity", "Lio/github/jdawg867/anvildesk/m8/M8NativeActivityBridge;");
    env->DeleteLocalRef(cls);
    if (!activityField || env->ExceptionCheck()) return;
    jobject owningActivity = env->GetObjectField(view, activityField);
    if (env->ExceptionCheck()) return;
    if (owningActivity) {
        activity = env->NewGlobalRef(owningActivity);
        env->DeleteLocalRef(owningActivity);
        if (!activity || env->ExceptionCheck()) return;
    }
    destroyed = false;
    m8InitReady = true;
}

""" + a[end:]
    a = once(a, "    if (!current || current->GetJavaVM(&vm) != JNI_OK || vm != callbackVm)",
             "    if (!current || current->GetJavaVM(&vm) != JNI_OK || (callbackVm && vm != callbackVm))")
    a = once(a, """    // 10C3B must still audit Renderer::destroy's GPU worker and resource
    // release. These two view-owned global refs are distinct from its refs.
    renderer.destroy();""",
             """    // A failed GPU join or synchronization cleanup retains this retired
    // instance and both view-owned JNI refs for an external retry.
    if (!renderer.destroy(current)) return false;""")
    if a.count(SEALED) != 1 or not a.rstrip().endswith(SEALED):
        raise ValueError("load denial drift")
    if a.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("JNI lease inventory drift")
    if "pthread_join(thread" in r or "if (!ctx)\n        return;" in r:
        raise ValueError("old GPU retirement remains")
    return a, r, h

def reject(raw):
    try:
        migrate(raw)
    except ValueError:
        return
    raise AssertionError("GPU worker drift accepted")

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
    for gate in ("M8_GPU_WORKER_STARTUP_GATE_SOURCE", "M8_GPU_JOIN_OWNERSHIP_SOURCE",
                 "M8_GPU_CURRENT_THREAD_DETACH_SOURCE", "M8_GPU_CONDITION_MUTEX_SOURCE",
                 "M8_GPU_REFS_AFTER_JOIN_SOURCE", "M8_GPU_WORKER_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_GPU_RETIREMENT_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
