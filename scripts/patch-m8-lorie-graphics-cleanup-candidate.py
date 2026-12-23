#!/usr/bin/env python3
"""M8-10C3B2B: pinned worker-affine graphics resource retirement."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "f1f86dcf67821bce13c83181231e200af9544902b06b4488f3948e2ed6063e36",
    "68c7ce88dd82d9a89d1f6a7c2a576de10e6ba24a7be3783acee42043f692340f",
    "59bcc9a5ccce5abd941bf801008ecec26334f337d1f1aa0832b6689d16556c7c",
)
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("graphics cleanup source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("10C3B2A pins drift")
    a, r, h = (x.decode() for x in raw)
    a = once(a, '#include "m8-renderer-worker-lifecycle.h"',
             '#include "m8-renderer-worker-lifecycle.h"\n#include <vector>')
    a = once(a, "static jlong nativeInit(JNIEnv *env, jobject thiz) {",
             """// Startup failures have no Java retry token. Keep any incompletely
// retired resource alive without publishing a handle or aborting the app.
static void m8RetainUnpublishedRenderer(std::shared_ptr<LorieViewResources> resource) {
    static std::mutex lock;
    static auto* quarantine = new std::vector<std::shared_ptr<LorieViewResources>>();
    std::lock_guard<std::mutex> guard(lock);
    quarantine->push_back(std::move(resource));
    log(ERROR, "unpublished renderer cleanup incomplete; quarantined");
}

static jlong nativeInit(JNIEnv *env, jobject thiz) {""")
    if a.count("if (!resource->finishRetirement(env)) std::terminate();") != 2:
        raise ValueError("unpublished renderer retirement inventory drift")
    a = a.replace("if (!resource->finishRetirement(env)) std::terminate();",
                  "if (!resource->finishRetirement(env)) m8RetainUnpublishedRenderer(resource);")
    r = once(r, '#include "m8-renderer-worker-lifecycle.h"',
             '#include "m8-renderer-worker-lifecycle.h"\n#include "m8-renderer-graphics-cleanup.h"')
    h = once(h, "struct Renderer {", "struct AImageReader;\n\nstruct Renderer {")
    h = once(h, "    ANativeWindow *defaultWin = nullptr, *win = nullptr;",
             """    // defaultWin owns one ref; win aliases it or owns a real-window ref.
    ANativeWindow *defaultWin = nullptr, *win = nullptr;
    AImageReader* defaultReader = nullptr;
    jobject defaultTexture = nullptr, defaultSurface = nullptr;
    jmethodID defaultTextureRelease = nullptr, defaultSurfaceRelease = nullptr;
    bool m8BackingFailed = false;
    bool m8ContextUsable = false; // graphics worker only
    bool m8GraphicsCleanupComplete = true; // observed by owner only after join""")
    h = once(h, "    void releaseWinAndSurface(ANativeWindow** anw, EGLSurface* esfc);",
             """    bool releaseWinAndSurface(ANativeWindow** anw, EGLSurface* esfc);
    ANativeWindow* createDefaultWindow(JNIEnv* env);
    bool m8ReleaseGl();
    bool m8ReleaseMappings();
    bool m8UnbindEgl();
    bool m8DestroySurfaces();
    bool m8DestroyContext();
    bool m8ReleaseEglThread();
    bool m8ReleaseWindows();
    bool m8ReleaseDefaultBacking();""")
    start = r.index("// The window the context is kept current on")
    end = r.index("void* Renderer::initThread()", start)
    r = r[:start] + """// Called only on the attached graphics pthread. Its pending JNI
// exception belongs to this worker, not a Java caller.
static bool releaseDefaultJavaObject(JNIEnv* env, jobject object, jmethodID release) {
    if (!object) return true;
    if (!env || !release) return false;
    if (env->ExceptionCheck()) env->ExceptionClear();
    env->CallVoidMethod(object, release);
    if (!env->ExceptionCheck()) return true;
    env->ExceptionClear();
    return false;
}

// Both branches return one OWNED native-window reference. The ImageReader
// owns its borrowed window; the fallback fromSurface already acquires one.
ANativeWindow* Renderer::createDefaultWindow(JNIEnv* env) {
    if (__builtin_available(android 24, *)) {
        AImageReader* reader = nullptr;
        ANativeWindow* borrowed = nullptr;
        if (AImageReader_new(1, 1, AIMAGE_FORMAT_RGBA_8888, 2, &reader) == AMEDIA_OK && reader) {
            AImageReader_ImageListener listener = { .context = nullptr, .onImageAvailable = [](void*, AImageReader* reader) {
                AImage* image = nullptr;
                if (AImageReader_acquireLatestImage(reader, &image) == AMEDIA_OK && image)
                    AImage_delete(image);
            } };
            if (AImageReader_setImageListener(reader, &listener) == AMEDIA_OK &&
                AImageReader_getWindow(reader, &borrowed) == AMEDIA_OK && borrowed) {
                ANativeWindow_acquire(borrowed);
                defaultReader = reader;
                return borrowed;
            }
        }
        if (reader) AImageReader_delete(reader);
    }

    if (!env || env->PushLocalFrame(8) != JNI_OK) return nullptr;
    struct LocalFrame {
        JNIEnv* env;
        ~LocalFrame() { env->PopLocalFrame(nullptr); }
    } frame{env};
    jclass textureClass = env->FindClass("android/graphics/SurfaceTexture");
    if (!textureClass || env->ExceptionCheck()) return nullptr;
    jclass surfaceClass = env->FindClass("android/view/Surface");
    if (!surfaceClass || env->ExceptionCheck()) return nullptr;
    jmethodID textureCtor = env->GetMethodID(textureClass, "<init>", "(Z)V");
    if (!textureCtor || env->ExceptionCheck()) return nullptr;
    defaultTextureRelease = env->GetMethodID(textureClass, "release", "()V");
    if (!defaultTextureRelease || env->ExceptionCheck()) return nullptr;
    jmethodID surfaceCtor = env->GetMethodID(surfaceClass, "<init>", "(Landroid/graphics/SurfaceTexture;)V");
    if (!surfaceCtor || env->ExceptionCheck()) return nullptr;
    defaultSurfaceRelease = env->GetMethodID(surfaceClass, "release", "()V");
    if (!defaultSurfaceRelease || env->ExceptionCheck()) return nullptr;
    jobject texture = env->NewObject(textureClass, textureCtor, JNI_TRUE);
    if (!texture || env->ExceptionCheck()) return nullptr;
    defaultTexture = env->NewGlobalRef(texture);
    if (!defaultTexture) {
        if (!releaseDefaultJavaObject(env, texture, defaultTextureRelease)) m8BackingFailed = true;
        return nullptr;
    }
    if (env->ExceptionCheck()) return nullptr;
    jobject surface = env->NewObject(surfaceClass, surfaceCtor, texture);
    if (!surface || env->ExceptionCheck()) return nullptr;
    defaultSurface = env->NewGlobalRef(surface);
    if (!defaultSurface) {
        if (!releaseDefaultJavaObject(env, surface, defaultSurfaceRelease)) m8BackingFailed = true;
        return nullptr;
    }
    if (env->ExceptionCheck()) return nullptr;
    return ANativeWindow_fromSurface(env, surface);
}

""" + r[end:]
    r = once(r, "    xorg_list_init(&removedBuffers);\n\n    egl_display",
            """    xorg_list_init(&removedBuffers);
    // Declared after the JVM attachment guard: cleanup runs BEFORE detach
    // on every path, including a return before successful startup.
    anvildesk_m8::GraphicsCleanupScope<Renderer> graphics(*this, m8GraphicsCleanupComplete);

    egl_display""")
    r = once(r, "    ANativeWindow_acquire(defaultWin);\n\n", "")
    r = once(r, '        return printEglError("renderer startup surface/current failed", __LINE__);\n    eglSwapInterval',
             '        return printEglError("renderer startup surface/current failed", __LINE__);\n    m8ContextUsable = true;\n    eglSwapInterval')
    r = once(r, "    if (!worker->join()) return false;\n    }\n    delete worker;",
             """    if (!worker->join()) return false;
    }
    // Worker-thread EGL retirement cannot be retried safely on a random
    // caller. Quarantine the joined instance on incomplete graphics cleanup.
    if (!m8GraphicsCleanupComplete) {
        loge("GPU graphics cleanup incomplete; retaining retired renderer");
        return false;
    }
    delete worker;""")
    # fromSurface already owns one ref; pending owns it independently of win.
    r = once(r, """    ANativeWindow* newWin = jsfc ? ANativeWindow_fromSurface(env, jsfc) : nullptr;
    if (newWin)
        ANativeWindow_acquire(newWin);""",
             """    ANativeWindow* newWin = jsfc ? ANativeWindow_fromSurface(env, jsfc) : nullptr;
    if (newWin && newWin == defaultWin) {
        ANativeWindow_release(newWin);
        newWin = nullptr;
    }""")
    start = r.index("void Renderer::releaseWinAndSurface(")
    end = r.index("\nvoid Renderer::setViewport(", start)
    r = r[:start] + """bool Renderer::releaseWinAndSurface(ANativeWindow** anw, EGLSurface* esfc) {
    if (esfc) {
        // Keep the old surface and its window if we cannot return to the
        // default context or destroy it. Never overwrite a failed handle.
        if (*esfc != EGL_NO_SURFACE && *esfc != defaultSfc &&
            eglGetCurrentSurface(EGL_DRAW) == *esfc)
            eglSwapBuffers(egl_display, *esfc);
        if (eglMakeCurrent(egl_display, defaultSfc, defaultSfc, ctx) != EGL_TRUE) {
            m8ContextUsable = false;
            vprintEglError("eglMakeCurrent default failed", __LINE__);
            return false;
        }
        m8ContextUsable = true;
        if (*esfc != EGL_NO_SURFACE && *esfc != defaultSfc &&
            eglDestroySurface(egl_display, *esfc) != EGL_TRUE) {
            vprintEglError("eglDestroySurface failed", __LINE__);
            return false;
        }
        *esfc = defaultSfc;
    }
    if (anw && *anw && *anw != defaultWin) {
        ANativeWindow_release(*anw);
        *anw = defaultWin;
    }
    return true;
}
""" + r[end:]
    r = once(r, """    releaseWinAndSurface(&win, &sfc);

    if (pendingWin && (width <= 0 || height <= 0)) {
        log("Xlorie: We've got invalid surface. Probably it became invalid before we started working with it.\\n");
        releaseWinAndSurface(&pendingWin, nullptr);
    }""",
             """    if (!releaseWinAndSurface(&win, &sfc)) {
        if (pendingWin) ANativeWindow_release(pendingWin);
        pendingWin = nullptr;
        windowChanged = FALSE;
        if (state) state->surfaceAvailable = false;
        notifyGpuCopyDone();
        return;
    }

    if (pendingWin && (width <= 0 || height <= 0)) {
        log("Xlorie: rejecting invalid pending surface");
        ANativeWindow_release(pendingWin);
        pendingWin = nullptr;
    }""")
    r = once(r, """        win = defaultWin;
        eglMakeCurrent(egl_display, defaultSfc, defaultSfc, ctx);""",
             """        win = defaultWin;
        sfc = defaultSfc; // releaseWinAndSurface already made it current""")
    r = once(r, """    if (sfc == EGL_NO_SURFACE)
        return vprintEglError("eglCreateWindowSurface failed", __LINE__);

    if (eglMakeCurrent(egl_display, sfc, sfc, ctx) != EGL_TRUE) {
        if (state)
            state->surfaceAvailable = false;
        notifyGpuCopyDone();
        return vprintEglError("eglMakeCurrent failed", __LINE__);
    }""",
             """    if (sfc == EGL_NO_SURFACE) {
        (void)releaseWinAndSurface(&win, &sfc);
        if (state) state->surfaceAvailable = false;
        notifyGpuCopyDone();
        return vprintEglError("eglCreateWindowSurface failed", __LINE__);
    }

    if (eglMakeCurrent(egl_display, sfc, sfc, ctx) != EGL_TRUE) {
        // Fall back to the default if possible, otherwise retain the
        // new surface/window and suspend GL work until recovery/retirement.
        m8ContextUsable = false;
        (void)releaseWinAndSurface(&win, &sfc);
        if (state) state->surfaceAvailable = false;
        notifyGpuCopyDone();
        return vprintEglError("eglMakeCurrent failed", __LINE__);
    }
    m8ContextUsable = true;""")
    r = once(r, """    pthread_spin_lock(&bufferLock);
    buffersChanged = !xorg_list_is_empty(&addedBuffers)""",
             """    if (!m8ContextUsable) return !stateChanged && !windowChanged;
    pthread_spin_lock(&bufferLock);
    buffersChanged = !xorg_list_is_empty(&addedBuffers)""")
    r = once(r, """            if (state)
                state->surfaceAvailable = win != defaultWin;
            else if (win != defaultWin) {""",
             """            if (state)
                state->surfaceAvailable = m8ContextUsable && win != defaultWin &&
                    sfc != defaultSfc && eglGetCurrentSurface(EGL_DRAW) == sfc;
            else if (m8ContextUsable && win != defaultWin &&
                     sfc != defaultSfc && eglGetCurrentSurface(EGL_DRAW) == sfc) {""")
    r = once(r, """        if (windowChanged)
            refreshContext();

        // Attach all pending buffers to GL.""",
             """        if (windowChanged)
            refreshContext();
        if (!m8ContextUsable) {
            pthread_cond_broadcast(&stateChangeFinishCond);
            // stateLock is still held; let the next window change retry.
            continue;
        }

        // Attach all pending buffers to GL.""")
    start = r.index("    // Runs on the renderer thread: safe to touch GL/EGL here")
    end = r.index("\nstatic GLuint loadShader(", start)
    r = r[:start] + """    // The cleanup scope in initThread owns all graphics retirement.
}

bool Renderer::m8ReleaseGl() {
    const bool hasGl = g_texture_program || g_texture_program_bgra || cursor.id || gpuCopyFbo ||
        !xorg_list_is_empty(&addedBuffers) || !xorg_list_is_empty(&buffers) ||
        !xorg_list_is_empty(&removedBuffers);
    // An early EGL startup failure before GL allocation requires no GL calls.
    if (!hasGl) return true;
    if (ctx == EGL_NO_CONTEXT) return false;
    if (eglGetCurrentContext() != ctx || eglGetCurrentDisplay() != egl_display) {
        if (defaultSfc == EGL_NO_SURFACE ||
            eglMakeCurrent(egl_display, defaultSfc, defaultSfc, ctx) != EGL_TRUE)
            return false;
    }
    removeAllBuffers();
    pthread_spin_lock(&bufferLock);
    LorieBuffer* buf;
    while ((buf = LorieBufferList_first(&removedBuffers)))
        LorieBuffer_release(buf);
    pthread_spin_unlock(&bufferLock);
    if (gpuCopyFbo) { glDeleteFramebuffers(1, &gpuCopyFbo); gpuCopyFbo = 0; }
    if (g_texture_program) { glDeleteProgram(g_texture_program); g_texture_program = 0; }
    if (g_texture_program_bgra) { glDeleteProgram(g_texture_program_bgra); g_texture_program_bgra = 0; }
    if (cursor.id) { glDeleteTextures(1, &cursor.id); cursor.id = 0; }
    return true;
}

bool Renderer::m8ReleaseMappings() {
    // pendingState may alias state, so retire any mapping exactly once.
    return anvildesk_m8::releaseAliasedPair(state, pendingState,
        static_cast<lorie_shared_server_state*>(nullptr),
        [](lorie_shared_server_state* mapping) { return munmap(mapping, sizeof(*mapping)) == 0; });
}

bool Renderer::m8UnbindEgl() {
    const EGLContext observed = eglGetCurrentContext();
    if (observed != EGL_NO_CONTEXT) {
        if (observed != ctx || eglGetCurrentDisplay() != egl_display ||
            eglMakeCurrent(egl_display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT) != EGL_TRUE)
            return false;
    }
    m8ContextUsable = false;
    return true;
}

bool Renderer::m8DestroySurfaces() {
    return anvildesk_m8::releaseAliasedPair(sfc, defaultSfc, EGL_NO_SURFACE,
        [&](EGLSurface surface) { return egl_display != EGL_NO_DISPLAY &&
                                  eglDestroySurface(egl_display, surface) == EGL_TRUE; });
}

bool Renderer::m8DestroyContext() {
    if (ctx == EGL_NO_CONTEXT) return true;
    if (egl_display == EGL_NO_DISPLAY || eglDestroyContext(egl_display, ctx) != EGL_TRUE)
        return false;
    ctx = EGL_NO_CONTEXT;
    return true;
}

bool Renderer::m8ReleaseEglThread() {
    // EGLDisplay is shared process-wide. Do not call eglTerminate here.
    return eglReleaseThread() == EGL_TRUE;
}

bool Renderer::m8ReleaseWindows() {
    // pendingWin is a SEPARATE acquired reference even if its pointer
    // happens to equal win. win == defaultWin is only a borrowed alias.
    if (pendingWin) { ANativeWindow_release(pendingWin); pendingWin = nullptr; }
    if (win && win != defaultWin) ANativeWindow_release(win);
    win = nullptr;
    if (defaultWin) { ANativeWindow_release(defaultWin); defaultWin = nullptr; }
    return true;
}

bool Renderer::m8ReleaseDefaultBacking() {
    // Destroy the backing only after EGL surfaces and owned windows.
    if (defaultReader) {
        AImageReader_delete(defaultReader);
        defaultReader = nullptr;
    }
    if (defaultSurface) {
        if (!releaseDefaultJavaObject(rendererEnv, defaultSurface, defaultSurfaceRelease)) return false;
        rendererEnv->DeleteGlobalRef(defaultSurface);
        defaultSurface = nullptr;
    }
    if (defaultTexture) {
        if (!releaseDefaultJavaObject(rendererEnv, defaultTexture, defaultTextureRelease)) return false;
        rendererEnv->DeleteGlobalRef(defaultTexture);
        defaultTexture = nullptr;
    }
    return !m8BackingFailed;
}
""" + r[end:]
    # Shader IDs are per-program construction temporaries, not lifetime leaks.
    r = once(r, """    if (!pixelShader || !vertexShader) {
        return 0;
    }

    program = glCreateProgram();
    if (!program)
        return 0;

    glAttachShader(program, vertexShader);
    glAttachShader(program, pixelShader);
    glLinkProgram(program);""",
             """    if (!pixelShader || !vertexShader) {
        if (vertexShader) glDeleteShader(vertexShader);
        if (pixelShader) glDeleteShader(pixelShader);
        return 0;
    }

    program = glCreateProgram();
    if (!program) {
        glDeleteShader(vertexShader);
        glDeleteShader(pixelShader);
        return 0;
    }

    glAttachShader(program, vertexShader);
    glAttachShader(program, pixelShader);
    glLinkProgram(program);
    glDeleteShader(vertexShader);
    glDeleteShader(pixelShader);""")
    if a.count(SEALED) != 1 or not a.rstrip().endswith(SEALED):
        raise ValueError("load denial drift")
    if a.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("JNI leases drift")
    if r.count("ANativeWindow_acquire(") != 1 or r.count("AImageReader_delete(") != 2:
        raise ValueError("window ownership inventory drift")
    return a, r, h

def reject(raw):
    try:
        migrate(raw)
    except ValueError:
        return
    raise AssertionError("graphics cleanup drift accepted")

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
    for gate in ("M8_GRAPHICS_ALL_EXIT_CLEANUP_SOURCE", "M8_GRAPHICS_WINDOW_BACKING_OWNERSHIP_SOURCE",
                 "M8_GRAPHICS_ALIASED_TEARDOWN_SOURCE", "M8_GRAPHICS_FAILED_CLEANUP_RETAINED_SOURCE",
                 "M8_GRAPHICS_SHADER_FBO_CLEANUP_SOURCE", "M8_GRAPHICS_CLEANUP_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_GPU_RETIREMENT_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
