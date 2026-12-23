#!/usr/bin/env python3
"""M8-10C3C2: transform only the exact previously accepted Lorie candidate."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "ab86240d26434cd3408dee428dae459d754db706c914e25cdda1bd4f9a99c8cd",
    "e6bf27300cf19f2884768484dad2d5fe4ea2793eeee9e5e9e10a7a084e86926a",
    "60f434abb88e64e764f0b25c3c804fe19dcca8aadbffaab3006ad01c8e86a3b0",
)
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("shared graphics drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("10C3C1 source pins drift")
    a, r, h = (x.decode() for x in raw)
    a = once(a, "renderer.setSharedState(static_cast<lorie_shared_server_state*>(mapping));",
             "renderer.setSharedState(static_cast<lorie_shared_server_state*>(mapping), generation);")
    h = once(h, "    void setSharedState(struct lorie_shared_server_state* newState);",
             "    void setSharedState(struct lorie_shared_server_state* newState, uint64_t generation = 0);")
    h = once(h, "    struct lorie_shared_server_state* pendingState = nullptr;",
             """    struct lorie_shared_server_state* pendingState = nullptr;
    uint64_t m8PendingStateGeneration = 0; // protected by stateLock
    uint64_t m8StateGeneration = 0; // graphics worker only
    bool m8SharedStateFault = false;
    uint32_t m8CursorWidth = 0, m8CursorHeight = 0, m8CursorHotX = 0, m8CursorHotY = 0;
    bool m8GpuPending() const;
    void m8FaultSharedState(const char* reason);
    void m8AbortFaultedSharedState();
    bool m8AcquirePeerMutex(pthread_mutex_t* mutex, pid_t* lockingPid);""")
    r = once(r, '#include "m8-renderer-graphics-cleanup.h"',
             '#include "m8-renderer-graphics-cleanup.h"\n#include "m8-lorie-shared-graphics.h"\n#include <memory>\n#include <new>')
    r = once(r, """static void waitForFence(EGLDisplay egl_display, EGLSync fence, EGLint flags) {
    if (eglClientWaitSyncKHR(egl_display, fence, flags, FENCE_TIMEOUT_NANOS) == EGL_TIMEOUT_EXPIRED_KHR)
        loge("GPU fence wasn't signalled within %lldns, proceeding without it", (long long) FENCE_TIMEOUT_NANOS);
    eglDestroySyncKHR(egl_display, fence);
}""", """static bool waitForFence(EGLDisplay egl_display, EGLSync fence, EGLint flags) {
    if (fence == EGL_NO_SYNC_KHR) return false;
    const EGLint result = eglClientWaitSyncKHR(egl_display, fence, flags, FENCE_TIMEOUT_NANOS);
    eglDestroySyncKHR(egl_display, fence);
    if (result != EGL_CONDITION_SATISFIED_KHR)
        loge("GPU fence failed or timed out; shared completion cannot be acknowledged");
    return result == EGL_CONDITION_SATISFIED_KHR;
}""")
    r = once(r, """    if (connectionWriter) {
        const auto generation = connectionWriter->generation();
        lorieEvent e = { .type = EVENT_GPU_COPY_DONE };
        (void)connectionWriter->sendFrame(generation, &e, sizeof(e));
    }""", """    if (connectionWriter && m8StateGeneration && !m8SharedStateFault) {
        lorieEvent e = { .type = EVENT_GPU_COPY_DONE };
        (void)connectionWriter->sendFrame(m8StateGeneration, &e, sizeof(e));
    }""")
    r = once(r, """void Renderer::setSharedState(struct lorie_shared_server_state* newState) {
    pthread_mutex_lock(&stateLock);
    pendingState = newState;""", """void Renderer::setSharedState(struct lorie_shared_server_state* newState, uint64_t generation) {
    pthread_mutex_lock(&stateLock);
    pendingState = newState;
    m8PendingStateGeneration = newState ? generation : 0;""")
    marker = "uint64_t Renderer::applyPendingGpuCopiesLocked() {"
    r = once(r, marker, """bool Renderer::m8GpuPending() const {
    return state && !m8SharedStateFault &&
        __atomic_load_n(&state->gpuCopyQueue.readIndex, __ATOMIC_ACQUIRE) !=
        __atomic_load_n(&state->gpuCopyQueue.writeIndex, __ATOMIC_ACQUIRE);
}

void Renderer::m8FaultSharedState(const char* reason) {
    if (!m8SharedStateFault) loge("Xlorie: shared graphics mapping rejected: %s", reason);
    m8SharedStateFault = true;
    m8CursorWidth = m8CursorHeight = 0;
    if (state) state->surfaceAvailable = false;
}

void Renderer::m8AbortFaultedSharedState() {
    // Only after the render path has attempted any outstanding fence and
    // released acquired peer mutexes. The owner still closes after join.
    if (m8SharedStateFault && connectionWriter && m8StateGeneration)
        (void)connectionWriter->abortGeneration(m8StateGeneration);
}

bool Renderer::m8AcquirePeerMutex(pthread_mutex_t* mutex, pid_t* lockingPid) {
    if (!anvildesk_m8::boundedSharedLock(mutex, 250)) {
        m8FaultSharedState("peer mutex unavailable");
        return false;
    }
    *lockingPid = getpid();
    return true;
}

""" + marker)
    r = once(r, """    if (!state || state->gpuCopyQueue.readIndex == state->gpuCopyQueue.writeIndex)
        return 0;

    while (state->gpuCopyQueue.readIndex != __atomic_load_n(&state->gpuCopyQueue.writeIndex, __ATOMIC_ACQUIRE)) {
        LorieGpuCopyEntry entry = state->gpuCopyQueue.entries[state->gpuCopyQueue.readIndex % LORIE_GPU_COPY_QUEUE_CAPACITY];
        LorieBuffer *src = findBufferWithRetry(entry.srcBufferId);
        LorieBuffer *dst = findBufferWithRetry(entry.dstBufferId);

        if (!src)
            log("rendererApplyPendingGpuCopies: source buffer %llu not found after waiting, skipping\\n", (unsigned long long) entry.srcBufferId);
        if (!dst)
            log("rendererApplyPendingGpuCopies: destination buffer %llu not found after waiting, skipping\\n", (unsigned long long) entry.dstBufferId);

        if (src && dst) {
            const LorieBuffer_Desc *srcDesc = LorieBuffer_description(src);
            const LorieBuffer_Desc *dstDesc = LorieBuffer_description(dst);
            int i;
""", """    if (!state || m8SharedStateFault) return 0;
    const uint32_t read = __atomic_load_n(&state->gpuCopyQueue.readIndex, __ATOMIC_ACQUIRE);
    const uint32_t write = __atomic_load_n(&state->gpuCopyQueue.writeIndex, __ATOMIC_ACQUIRE);
    uint32_t count = 0;
    if (!anvildesk_m8::queueCount(read, write, LORIE_GPU_COPY_QUEUE_CAPACITY, count)) {
        m8FaultSharedState("GPU queue overrun"); return 0;
    }
    if (!count) return 0;

    // Preflight a finite snapshot of the entire batch before issuing copy draws.
    // Never use a shared numRects or shared dimensions as a loop/index limit.
    LorieGpuCopyEntry entries[LORIE_GPU_COPY_QUEUE_CAPACITY]{};
    LorieBuffer* sources[LORIE_GPU_COPY_QUEUE_CAPACITY]{};
    LorieBuffer* destinations[LORIE_GPU_COPY_QUEUE_CAPACITY]{};
    uint64_t previous = __atomic_load_n(&state->gpuCopyQueue.completedSerial, __ATOMIC_ACQUIRE);
    for (uint32_t batch = 0; batch < count; ++batch) {
        auto& entry = entries[batch];
        memcpy(&entry, &state->gpuCopyQueue.entries[(read + batch) % LORIE_GPU_COPY_QUEUE_CAPACITY],
               sizeof(entry));
        if (!anvildesk_m8::entryHeader(entry.serial, previous, entry.srcBufferId, entry.dstBufferId,
                                       entry.numRects, LORIE_GPU_COPY_MAX_RECTS)) {
            m8FaultSharedState("invalid GPU copy header"); return 0;
        }
        previous = entry.serial;
        sources[batch] = findBufferWithRetry(entry.srcBufferId);
        destinations[batch] = findBufferWithRetry(entry.dstBufferId);
        if (!sources[batch] || !destinations[batch]) {
            m8FaultSharedState("GPU copy buffer unavailable"); return 0;
        }
        const auto* sd = LorieBuffer_description(sources[batch]);
        const auto* dd = LorieBuffer_description(destinations[batch]);
        if (!sd || !dd || !anvildesk_m8::dimensions(sd->width, sd->height, sd->stride) ||
            !anvildesk_m8::dimensions(dd->width, dd->height, dd->stride) ||
            !LorieBuffer_getGLTextureId(sources[batch]) || !LorieBuffer_getGLTextureId(destinations[batch]) ||
            LorieBuffer_getGLTextureId(sources[batch]) == LorieBuffer_getGLTextureId(destinations[batch])) {
            m8FaultSharedState("invalid GPU copy buffer geometry or texture"); return 0;
        }
        for (uint32_t i = 0; i < entry.numRects; ++i) {
            const auto& rect = entry.rects[i];
            if (!anvildesk_m8::copyRect(rect.x1, rect.y1, rect.x2, rect.y2, entry.xOff, entry.yOff,
                                        sd->width, sd->height, dd->width, dd->height)) {
                m8FaultSharedState("GPU copy rectangle out of bounds"); return 0;
            }
        }
    }
    for (uint32_t batch = 0; batch < count; ++batch) {
        const auto& entry = entries[batch];
        LorieBuffer* src = sources[batch];
        LorieBuffer* dst = destinations[batch];
        {
            const LorieBuffer_Desc *srcDesc = LorieBuffer_description(src);
            const LorieBuffer_Desc *dstDesc = LorieBuffer_description(dst);
            uint32_t i;
""")
    r = once(r, "                boundDstId = entry.dstBufferId;\n",
             """                boundDstId = entry.dstBufferId;
                if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) {
                    m8FaultSharedState("incomplete GPU copy framebuffer"); break;
                }
""")
    r = once(r, """        lastSerial = entry.serial;
        state->gpuCopyQueue.readIndex++;
    }

    if (fboSetUp)""", """        lastSerial = entry.serial;
    }
    if (!m8SharedStateFault)
        __atomic_store_n(&state->gpuCopyQueue.readIndex, read + count, __ATOMIC_RELEASE);

    if (fboSetUp)""")
    r = once(r, """    if (!state || state->gpuCopyQueue.readIndex == state->gpuCopyQueue.writeIndex)
        return;
    lorie_mutex_lock(&state->lock, &state->lockingPid);""", """    if (!m8GpuPending()) return;
    if (!m8AcquirePeerMutex(&state->lock, &state->lockingPid)) return;""")
    r = once(r, """        waitForFence(egl_display, fence, 0);
        // Only now that the GPU has actually finished (not just been told to start) is it safe to
        // let present_execute_copy release/idle the source pixmap back to the client.
        __atomic_store_n(&state->gpuCopyQueue.completedSerial, serial, __ATOMIC_RELEASE);
        notifyGpuCopyDone();""", """        if (!waitForFence(egl_display, fence, 0))
            m8FaultSharedState("GPU copy fence not signalled");
        if (!m8SharedStateFault) {
            __atomic_store_n(&state->gpuCopyQueue.completedSerial, serial, __ATOMIC_RELEASE);
            notifyGpuCopyDone();
        }""")
    r = once(r, """    if (state->gpuCopyQueue.readIndex != state->gpuCopyQueue.writeIndex)
        applyPendingGpuCopies();

    // The buffer""", """    if (m8GpuPending()) applyPendingGpuCopies();
    if (m8SharedStateFault) return;

    // The buffer""")
    r = once(r, """    auto cursorX = (float) state->cursor.x, cursorY = (float) state->cursor.y; // snapshot, cursor.x/y is updated lock-free""",
             """    auto cursorX = (float) __atomic_load_n(&state->cursor.x, __ATOMIC_RELAXED);
    auto cursorY = (float) __atomic_load_n(&state->cursor.y, __ATOMIC_RELAXED);""")
    r = once(r, """    lorie_mutex_lock(&state->lock, &state->lockingPid);
    // Share this draw's flush+fence below instead of a separate round trip per frame.
    uint64_t gpuCopySerial = applyPendingGpuCopiesLocked();
    state->drawRequested = FALSE;""", """    if (!m8AcquirePeerMutex(&state->lock, &state->lockingPid)) return;
    // Share this draw's flush+fence below instead of a separate round trip per frame.
    uint64_t gpuCopySerial = applyPendingGpuCopiesLocked();
    if (m8SharedStateFault) {
        if (gpuCopySerial) {
            EGLSync pending = eglCreateSyncKHR(egl_display, EGL_SYNC_FENCE_KHR, nullptr);
            glFlush();
            (void)waitForFence(egl_display, pending, 0);
        }
        lorie_mutex_unlock(&state->lock, &state->lockingPid);
        return;
    }
    state->drawRequested = FALSE;""")
    r = once(r, """    if (state->cursor.updated) {
        log("Xlorie: updating cursor\\n");
        lorie_mutex_lock(&state->cursor.lock, &state->cursor.lockingPid);
        state->cursor.updated = false;
        bindTexture(cursor.id);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, (GLsizei) state->cursor.width, (GLsizei) state->cursor.height, 0, GL_RGBA, GL_UNSIGNED_BYTE, state->cursor.bits);
        lorie_mutex_unlock(&state->cursor.lock, &state->cursor.lockingPid);
    }

    state->cursor.moved = FALSE;
    drawCursor(sourceWidth, sourceHeight, sourceLeft, sourceTop, cursorX, cursorY);""", """    if (state->cursor.updated && m8AcquirePeerMutex(&state->cursor.lock, &state->cursor.lockingPid)) {
        const uint32_t width = state->cursor.width, height = state->cursor.height;
        const uint32_t hotX = state->cursor.xhot, hotY = state->cursor.yhot;
        size_t pixels = 0;
        std::unique_ptr<uint32_t[]> image;
        if (anvildesk_m8::cursorPixels(width, height, hotX, hotY,
             sizeof(state->cursor.bits) / sizeof(state->cursor.bits[0]), pixels)) {
            image.reset(new (std::nothrow) uint32_t[pixels]);
            if (image) memcpy(image.get(), state->cursor.bits, pixels * sizeof(uint32_t));
        }
        state->cursor.updated = false;
        lorie_mutex_unlock(&state->cursor.lock, &state->cursor.lockingPid);
        // The GL upload sees only owned bytes and the validated local dimensions.
        m8CursorWidth = m8CursorHeight = 0;
        if (image) {
            bindTexture(cursor.id);
            glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, (GLsizei) width, (GLsizei) height,
                         0, GL_RGBA, GL_UNSIGNED_BYTE, image.get());
            if (glGetError() == GL_NO_ERROR) {
                m8CursorWidth = width; m8CursorHeight = height;
                m8CursorHotX = hotX; m8CursorHotY = hotY;
            }
        }
    }

    state->cursor.moved = FALSE;
    if (!m8SharedStateFault) drawCursor(sourceWidth, sourceHeight, sourceLeft, sourceTop, cursorX, cursorY);""")
    r = once(r, """    waitForFence(egl_display, fence, 0);
    if (gpuCopySerial) {
        __atomic_store_n(&state->gpuCopyQueue.completedSerial, gpuCopySerial, __ATOMIC_RELEASE);
        notifyGpuCopyDone();
    }
    state->waitForNextFrame = true;
    lorie_mutex_unlock(&state->lock, &state->lockingPid);

    if (eglSwapBuffers""", """    if (!waitForFence(egl_display, fence, 0))
        m8FaultSharedState("root draw fence not signalled");
    if (gpuCopySerial && !m8SharedStateFault) {
        __atomic_store_n(&state->gpuCopyQueue.completedSerial, gpuCopySerial, __ATOMIC_RELEASE);
        notifyGpuCopyDone();
    }
    state->waitForNextFrame = true;
    lorie_mutex_unlock(&state->lock, &state->lockingPid);
    if (m8SharedStateFault) return;

    if (eglSwapBuffers""")
    r = once(r, """    gpuCopyPending = state && state->gpuCopyQueue.readIndex != state->gpuCopyQueue.writeIndex;""",
             "    gpuCopyPending = m8GpuPending();")
    r = once(r, """    if (state) {
        if (lastRequestedBufferId != state->rootWindowTextureID)""", """    if (m8SharedStateFault) return true;
    if (state) {
        if (lastRequestedBufferId != state->rootWindowTextureID)""")
    r = once(r, """            state = pendingState;
            pendingState = nullptr;
            stateChanged = false;""", """            if (state != pendingState || m8StateGeneration != m8PendingStateGeneration) {
                m8SharedStateFault = false;
                m8CursorWidth = m8CursorHeight = 0;
                m8StateGeneration = m8PendingStateGeneration;
            }
            state = pendingState;
            pendingState = nullptr;
            m8PendingStateGeneration = 0;
            stateChanged = false;""")
    r = once(r, """        bool gpuCopyPending = state && state->gpuCopyQueue.readIndex != state->gpuCopyQueue.writeIndex;
        if (state && state->surfaceAvailable && !state->waitForNextFrame &&""", """        bool gpuCopyPending = m8GpuPending();
        if (state && !m8SharedStateFault && state->surfaceAvailable && !state->waitForNextFrame &&""")
    r = once(r, """        else if (gpuCopyPending)
            applyPendingGpuCopies();

        pthread_spin_lock(&bufferLock);""", """        else if (gpuCopyPending)
            applyPendingGpuCopies();
        m8AbortFaultedSharedState();

        pthread_spin_lock(&bufferLock);""")
    r = once(r, """    if (!state->cursor.width || !state->cursor.height || !state->cursor.visible)
        return;

    x = 2.f * (cursorX - sourceLeft - (float) state->cursor.xhot) / displayWidth - 1.f;
    y = 2.f * (cursorY - sourceTop - (float) state->cursor.yhot) / displayHeight - 1.f;
    w = 2.f * (float) state->cursor.width / displayWidth;
    h = 2.f * (float) state->cursor.height / displayHeight;""", """    if (!m8CursorWidth || !m8CursorHeight || !state->cursor.visible ||
        !std::isfinite(displayWidth) || !std::isfinite(displayHeight) ||
        displayWidth <= 0.f || displayHeight <= 0.f) return;

    x = 2.f * (cursorX - sourceLeft - (float) m8CursorHotX) / displayWidth - 1.f;
    y = 2.f * (cursorY - sourceTop - (float) m8CursorHotY) / displayHeight - 1.f;
    w = 2.f * (float) m8CursorWidth / displayWidth;
    h = 2.f * (float) m8CursorHeight / displayHeight;""")
    r = once(r, "    LorieBuffer *buffer = LorieBufferList_findById(&buffers, state->rootWindowTextureID);",
             """    const uint64_t rootId = __atomic_load_n(&state->rootWindowTextureID, __ATOMIC_ACQUIRE);
    LorieBuffer *buffer = LorieBufferList_findById(&buffers, rootId);""")
    r = once(r, "buffer = LorieBufferList_findById(&removedBuffers, state->rootWindowTextureID);",
             "buffer = LorieBufferList_findById(&removedBuffers, rootId);")
    r = once(r, "    // Share this draw's flush+fence below instead of a separate round trip per frame.",
             """    if (__atomic_load_n(&state->rootWindowTextureID, __ATOMIC_ACQUIRE) != rootId) {
        lorie_mutex_unlock(&state->lock, &state->lockingPid);
        return; // never draw the old root while acknowledging the new root
    }
    // Share this draw's flush+fence below instead of a separate round trip per frame.""")
    assert SEALED in a
    assert "lorie_mutex_lock(" not in r
    assert "state->gpuCopyQueue.readIndex++" not in r
    assert "GL_UNSIGNED_BYTE, state->cursor.bits" not in r
    assert "abortGeneration(m8StateGeneration)" in r
    assert "if (gpuCopySerial && !m8SharedStateFault)" in r
    return a, r, h

def main():
    if len(sys.argv) != 4:
        return 2
    paths = [Path(x) for x in sys.argv[1:]]
    try:
        raw = tuple(p.read_bytes() for p in paths)
        updated = migrate(raw)
        for i in range(3):
            probe = list(raw)
            probe[i] += b"\n"
            try:
                migrate(tuple(probe))
            except ValueError:
                pass
            else:
                raise AssertionError("drift accepted")
        for p, value in zip(paths, updated):
            p.write_text(value)
    except (OSError, AssertionError, ValueError) as exc:
        print("STOP:", exc, file=sys.stderr)
        return 1
    for gate in ("M8_SHARED_QUEUE_BOUNDED_SNAPSHOT_SOURCE", "M8_SHARED_GPU_RECTANGLE_PREFLIGHT_SOURCE",
                 "M8_SHARED_CURSOR_OWNED_UPLOAD_SOURCE", "M8_SHARED_PEER_MUTEX_BOUNDED_SOURCE",
                 "M8_SHARED_GENERATION_FAULT_AND_FENCE_SOURCE", "M8_SHARED_GRAPHICS_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_SHARED_GRAPHICS_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
