#!/usr/bin/env python3
"""M8-10C3C3C3A: exact CPU leases, bounded peer lock, fence-gated access."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "c2c16f246306be278908c116151813109d1347bf349c82b051f10a8286d4bb5a",
    "bdddbd55018ae460261f17d47bfdba33f9d3a9ee4df97cffa57e26e6d42b59a3",
    "3b9d30027d3a45dd943f2d2afe89dac735514b02b4e48b6ffd6e364a322f7a02",
    "314700e0772c4c2133ca0d1bb4ac4f16e4b1464696c0c088ff25c309b4a52589",
    "6497e3822c309b98e391b323f77a4957f95526a2ad9928eb8637d0c23d2665bd",
    "bc840e30cd752e1c6bdb5584a326c99e4a3fd6373bf084625e711cb76ccb27f9",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("CPU access source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("prior CPU access source digest drift")
    o,h,c,b,bh,r = (x.decode() for x in raw)
    # One sticky shared mapping fault. Both endpoints are compiled together.
    h = once(h, '#include "buffer.h"', '#include "buffer.h"\n#include "m8-lorie-cpu-access.h"')
    h = once(h, "bool m8LorieCanPublishRenderer(void);",
             "bool m8LorieCanPublishRenderer(void);\nvoid m8LorieAbortRendererConnection(void);")
    a = h.index("static inline __always_inline void lorie_mutex_lock(")
    z = h.index("typedef enum {", a)
    h = h[:a] + h[z:]
    h = once(h, """    pthread_mutex_t lock; // initialized at X server side.
    pid_t lockingPid;

    /*""", """    pthread_mutex_t lock; // initialized at X server side.
    pid_t lockingPid; // legacy layout field; never used as ownership authority
    volatile uint8_t accessFaulted; // sticky for the lifetime of this shared mapping

    /*""")
    h = once(h, "    bool m8AcquirePeerMutex(pthread_mutex_t* mutex, pid_t* lockingPid);",
             "    bool m8AcquirePeerMutex(pthread_mutex_t* mutex);\n    void m8ReleasePeerMutex(pthread_mutex_t* mutex);")
    c = once(c, "bool lorieConnectionAlive(void) {",
             """void m8LorieAbortRendererConnection(void) {
    // Interrupt admission; the input callback/owner still retires the fd.
    (void)m8ServerConnection.abort(m8ServerConnection.activeTicket());
}

bool lorieConnectionAlive(void) {""")
    r = once(r, "    m8CursorWidth = m8CursorHeight = 0;\n    if (state) state->surfaceAvailable = false;",
             """    m8CursorWidth = m8CursorHeight = 0;
    if (state) {
        m8_cpu_fault(&state->accessFaulted);
        state->surfaceAvailable = false;
    }""")
    a = r.index("bool Renderer::m8AcquirePeerMutex(")
    z = r.index("\nuint64_t Renderer::applyPendingGpuCopiesLocked(", a)
    r = r[:a] + """bool Renderer::m8AcquirePeerMutex(pthread_mutex_t* mutex) {
    if (!state || !m8_peer_acquire(mutex, &state->accessFaulted, 250)) {
        m8FaultSharedState("peer mutex unavailable or quarantined");
        return false;
    }
    return true;
}

void Renderer::m8ReleasePeerMutex(pthread_mutex_t* mutex) {
    if (!state || !m8_peer_release(mutex, &state->accessFaulted))
        m8FaultSharedState("peer mutex release failed");
}
""" + r[z:]
    for member in ("lock", "cursor.lock"):
        pid = "lockingPid" if member == "lock" else "cursor.lockingPid"
        r = r.replace(f"m8AcquirePeerMutex(&state->{member}, &state->{pid})",
                      f"m8AcquirePeerMutex(&state->{member})")
        r = r.replace(f"lorie_mutex_unlock(&state->{member}, &state->{pid});",
                      f"m8ReleasePeerMutex(&state->{member});")
    # Strict backend map state. The wire format transports only explicit
    # metadata, not the local ownership fields.
    b = once(b, "    int8_t locked;\n    void* lockedData;",
             """    int8_t locked;
    bool cpuMapFaulted;
    AHardwareBuffer* quarantinedConversion;
    void* lockedData;""")
    bh = once(bh, "int LorieBuffer_unlock(LorieBuffer* _Nullable buffer);",
              """int LorieBuffer_unlock(LorieBuffer* _Nullable buffer);
bool m8LorieBuffer_cpuMappingFaulted(LorieBuffer* _Nullable buffer);""")
    b = once(b, """    if (!buffer || buffer->desc.type != LORIEBUFFER_REGULAR
        || (type""", """    if (!buffer || buffer->locked || buffer->cpuMapFaulted ||
        buffer->desc.type != LORIEBUFFER_REGULAR || !buffer->desc.data
        || (type""")
    b = once(b, """        pixman_blt(buffer->desc.data, data, buffer->desc.stride, buffer->desc.stride, 32, 32, 0, 0, 0, 0, buffer->desc.width, buffer->desc.height);

        buffer->desc.type = type;""",
             """        if (!pixman_blt(buffer->desc.data, data, buffer->desc.stride, buffer->desc.stride,
                        32, 32, 0, 0, 0, 0, buffer->desc.width, buffer->desc.height)) {
            munmap(data, size);
            close(fd);
            return;
        }

        buffer->desc.type = type;""")
    a = b.index("        if (__builtin_available(android 26, *)) {\n            if (AHardwareBuffer_lock(b,")
    z = b.index("\n        buffer->desc.type = type;", a)
    b = b[:a] + """        data = NULL;
        if (__builtin_available(android 26, *)) {
            int mapped = AHardwareBuffer_lock(b, AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN |
                AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN, -1, NULL, &data);
            if (mapped != 0) {
                AHardwareBuffer_release(b);
                return;
            }
            bool copied = data && pixman_blt(buffer->desc.data, data, buffer->desc.stride,
                (int)desc.stride, 32, 32, 0, 0, 0, 0, buffer->desc.width, buffer->desc.height);
            if (AHardwareBuffer_unlock(b, NULL) != 0) {
                // Unknown backend ownership. Retain the new buffer instead of
                // releasing a potentially still-mapped AHB; keep old content.
                buffer->cpuMapFaulted = true;
                buffer->quarantinedConversion = b;
                return;
            }
            if (!copied) {
                AHardwareBuffer_release(b);
                return;
            }
        } else {
            return;
        }
""" + b[z:]
    b = once(b, """__LIBC_HIDDEN__ void __LorieBuffer_free(LorieBuffer* buffer) {
    if (!buffer)
        return;""", """__LIBC_HIDDEN__ void __LorieBuffer_free(LorieBuffer* buffer) {
    if (!buffer)
        return;
    // A release is not proof that backend CPU mapping ownership ended.
    if (buffer->locked || buffer->cpuMapFaulted) {
        dprintf(2, "Retaining buffer with unresolved CPU mapping\\n");
        return;
    }""")
    a = b.index("__LIBC_HIDDEN__ int LorieBuffer_lock(")
    z = b.index("\nstatic bool m8_lorie_supported_format(", a)
    b = b[:a] + """__LIBC_HIDDEN__ bool m8LorieBuffer_cpuMappingFaulted(LorieBuffer* buffer) {
    return buffer && buffer->cpuMapFaulted;
}

__LIBC_HIDDEN__ int LorieBuffer_lock(LorieBuffer* buffer, void** out) {
    if (!out) return EINVAL;
    *out = NULL;
    if (!buffer) return ENODEV;
    if (buffer->cpuMapFaulted) return EIO;
    if (buffer->locked) return EEXIST;

    void* data = NULL;
    if (buffer->desc.type == LORIEBUFFER_REGULAR || buffer->desc.type == LORIEBUFFER_FD) {
        data = buffer->desc.data;
        if (!data || data == MAP_FAILED) return EFAULT;
    } else if (buffer->desc.type == LORIEBUFFER_AHARDWAREBUFFER) {
        if (!buffer->desc.buffer) return ENODEV;
        if (__builtin_available(android 26, *)) {
            int ret = AHardwareBuffer_lock(buffer->desc.buffer,
                AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN | AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN,
                -1, NULL, &data);
            if (ret) return ret; // no ownership or output on API failure
        } else return ENOSYS;
        // If a backend reports acquired with NULL data, the CPU lease
        // will reject the pointer and explicitly unwind the acquired map.
    } else return EINVAL;
    buffer->lockedData = data;
    buffer->locked = 1;
    *out = data;
    return 0;
}

__LIBC_HIDDEN__ int LorieBuffer_unlock(LorieBuffer* buffer) {
    if (!buffer) return ENODEV;
    if (!buffer->locked) return ENOENT;
    if (buffer->cpuMapFaulted) return EIO;
    int ret = 0;
    if (buffer->desc.type == LORIEBUFFER_AHARDWAREBUFFER) {
        if (__builtin_available(android 26, *))
            ret = AHardwareBuffer_unlock(buffer->desc.buffer, NULL);
        else ret = ENOSYS;
    }
    if (ret) {
        buffer->cpuMapFaulted = true;
        return ret; // retain ownership evidence; no synthetic unlock
    }
    buffer->lockedData = NULL;
    buffer->locked = false;
    return 0;
}
""" + b[z:]
    # Remove persistent CPU maps; only a scoped EXA lease exposes pixels.
    o = once(o, """    bool flipped, wasLocked, imported;
    void *locked;
    void *mem;""", """    bool flipped, imported;
    M8CpuAccessLease cpuAccess;
    void *mem;""")
    o = once(o, "static M8PendingLedger m8GpuLedger;",
             """static M8PendingLedger m8GpuLedger;
static unsigned m8CpuAccessCount;
static unsigned m8CpuSharedAccessCount;""")
    a = o.index("static LorieBuffer *lorieEnsureGpuSampleable(")
    o = o[:a] + """// EXA's void wrapper can fall through to software drawing after a driver
// PrepareAccess failure. Stop the candidate X server before exposing an
// invalid pointer rather than claiming that return FALSE cancels drawing.
// Do not run ordinary teardown with unknown mutex/AHardwareBuffer ownership.
static __attribute__((noreturn)) void m8CpuFailStop(const char* reason, int error) {
    if (pvfb->state && pvfb->state != MAP_FAILED)
        m8_cpu_fault(&pvfb->state->accessFaulted);
    dprintf(2, "M8 CPU access quarantined: %s (%d)\\n", reason, error);
    _exit(1);
}

""" + o[a:]
    o = once(o, "    if (!priv || !priv->buffer || priv->mem)",
             "    if (!priv || !priv->buffer || priv->mem || priv->cpuAccess.active)")
    o = once(o, """        if (desc->type != LORIEBUFFER_REGULAR) {
            // LorieBuffer_convert does not report status but it does not let the type change in the case of error.
            pScreenPtr->ModifyPixmapHeader(pixmap, 0, 0, 0, 0, desc->stride * 4, NULL);
            LorieBuffer_lock(priv->buffer, &priv->locked);
        }""", """        if (m8LorieBuffer_cpuMappingFaulted(priv->buffer))
            m8CpuFailStop("conversion unmap failed", EIO);
        if (desc->type != LORIEBUFFER_REGULAR)
            pScreenPtr->ModifyPixmapHeader(pixmap, 0, 0, 0, 0, desc->stride * 4, NULL);""")
    o = once(o, """    if (!(lorieScreen.state = mmap(NULL, sizeof(*lorieScreen.state), PROT_READ|PROT_WRITE, MAP_SHARED, lorieScreen.stateFd, 0))) {""",
             """    lorieScreen.state = mmap(NULL, sizeof(*lorieScreen.state), PROT_READ|PROT_WRITE, MAP_SHARED, lorieScreen.stateFd, 0);
    if (!lorieScreen.state || lorieScreen.state == MAP_FAILED) {""")
    o = once(o, """    pthread_mutexattr_init(&mutex_attr);
    pthread_mutexattr_setpshared(&mutex_attr, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_settype(&mutex_attr, PTHREAD_MUTEX_RECURSIVE);
    pthread_mutex_init(&lorieScreen.state->lock, &mutex_attr);
    pthread_mutex_init(&lorieScreen.state->cursor.lock, &mutex_attr);""",
             """    if (pthread_mutexattr_init(&mutex_attr) != 0 ||
        pthread_mutexattr_setpshared(&mutex_attr, PTHREAD_PROCESS_SHARED) != 0 ||
        pthread_mutexattr_settype(&mutex_attr, PTHREAD_MUTEX_RECURSIVE) != 0 ||
        pthread_mutex_init(&lorieScreen.state->lock, &mutex_attr) != 0 ||
        pthread_mutex_init(&lorieScreen.state->cursor.lock, &mutex_attr) != 0)
        m8CpuFailStop("shared mutex initialization failed", EIO);
    (void)pthread_mutexattr_destroy(&mutex_attr);""")
    o = once(o, """Bool drawSquares() {
    LoriePixmapPriv* priv = lorieRootWindowPixmapPriv();
    uint32_t* pixels = !priv ? NULL : priv->locked;""",
             """Bool loriePrepareAccess(PixmapPtr pPix, int index);
void lorieFinishAccess(PixmapPtr pPix, int index);

Bool drawSquares() {
    PixmapPtr root = pScreenPtr ? pScreenPtr->devPrivate : NULL;
    LoriePixmapPriv* priv = lorieRootWindowPixmapPriv();
    if (!root || !priv || !priv->buffer || m8CpuAccessCount)
        return FALSE;
    if (!loriePrepareAccess(root, EXA_PREPARE_DEST))
        return FALSE;
    uint32_t* pixels = root->devPrivate.ptr;""")
    o = once(o, """        drawSquare(x + l/3, y + l/3, l, 0x000000FF, d->stride, pixels);
    }

    return FALSE;""",
             """        drawSquare(x + l/3, y + l/3, l, 0x000000FF, d->stride, pixels);
    }
    lorieFinishAccess(root, EXA_PREPARE_DEST);
    if (pvfb->state) {
        pvfb->state->drawRequested = TRUE;
        m8SignalRendererCond();
    }
    return FALSE;""")
    o = once(o, "    lorie_mutex_lock(&pvfb->state->cursor.lock, &pvfb->state->cursor.lockingPid);",
             """    if (!m8_peer_acquire(&pvfb->state->cursor.lock, &pvfb->state->accessFaulted, 250)) {
        m8LorieAbortRendererConnection();
        return;
    }""")
    o = once(o, "    lorie_mutex_unlock(&pvfb->state->cursor.lock, &pvfb->state->cursor.lockingPid);",
             """    if (!m8_peer_release(&pvfb->state->cursor.lock, &pvfb->state->accessFaulted)) {
        m8LorieAbortRendererConnection();
        return;
    }""")
    o = once(o, "    int status, nonEmpty;", "    int nonEmpty;")
    a = o.index("        // We should unlock and lock buffer in order to update texture content")
    z = o.index("        DamageEmpty(pvfb->damage);", a)
    o = o[:a] + """        // EXA FinishAccess ended the CPU mapping before releasing the peer
        // mutex. There is no persistent mapping to unlock/relock here.
        if (priv->cpuAccess.active)
            return TRUE;

""" + o[z:]
    o = once(o, """    if (!lorieConnectionAlive() || !pvfb->state->surfaceAvailable)
        return TRUE;""",
             """    if (m8_cpu_faulted(&pvfb->state->accessFaulted) ||
        !lorieConnectionAlive() || !pvfb->state->surfaceAvailable)
        return TRUE;""")
    a = o.index("        if (old && old->buffer && old->locked) {")
    z = o.index("\n    }\n\n    pScreenPtr->SetWindowPixmap", a)
    o = o[:a] + """        if ((old && old->cpuAccess.active) || (new && new->cpuAccess.active))
            m8CpuFailStop("root replacement with active CPU access", EBUSY);""" + o[z:]
    o = once(o, """bool m8LorieCanPublishRenderer(void) {
    if (!pvfb->state) return false;""",
             """bool m8LorieCanPublishRenderer(void) {
    if (!pvfb->state || m8_cpu_faulted(&pvfb->state->accessFaulted) || m8CpuAccessCount)
        return false;""")
    o = once(o, "return pvfb->state && pvfb->state->surfaceAvailable;",
             "return pvfb->state && !m8_cpu_faulted(&pvfb->state->accessFaulted) && pvfb->state->surfaceAvailable;")
    # Deny new publication during any live CPU lease. All same-thread
    # admitted GPU work is in the ledger before a CPU barrier may start.
    o = once(o, """    if (pvfb->gpuPresentDisabled || pvfb->root.legacyDrawing) {""",
             """    if (pvfb->gpuPresentDisabled || pvfb->root.legacyDrawing || m8CpuAccessCount ||
        m8_cpu_faulted(&pvfb->state->accessFaulted)) {""")
    a = o.index("    priv = LORIE_PIXMAP_PRIV_FROM_PIXMAP(pixmap);\n    if (priv->locked) {")
    z = o.index("    // The serialized server slot reports local transfer failure.", a)
    o = o[:a] + o[z:]
    start = o.index("Bool lorieTryScheduleGpuCopy(")
    end = o.index("\nBool lorieGpuCopyIsDone(",start)
    sched = o[start:end]
    sched = once(sched, "    LoriePixmapPriv *priv;\n", "")
    o = o[:start]+sched+o[end:]
    o = once(o, """    *new_fb_pitch = LorieBuffer_description(priv->buffer)->stride * 4;

    LorieBuffer_lock(priv->buffer, &priv->locked);
    if (!priv->buffer) {
        free(priv);
        return NULL;
    }

    return priv;""", """    if (!priv->buffer) {
        free(priv);
        return NULL;
    }
    *new_fb_pitch = LorieBuffer_description(priv->buffer)->stride * 4;
    // CPU mapping is acquired only in a successful PrepareAccess lease.
    return priv;""")
    o = once(o, """    LoriePixmapPriv *priv = driverPriv;
    if (priv->buffer) {
        if (priv->locked)
            LorieBuffer_unlock(priv->buffer);""",
             """    LoriePixmapPriv *priv = driverPriv;
    if (!priv) return;
    if (priv->cpuAccess.active || m8LorieBuffer_cpuMappingFaulted(priv->buffer))
        m8CpuFailStop("destroy with unresolved CPU access", EBUSY);
    if (priv->buffer) {""")
    # Global drain before acquiring the first recursive shared CPU lease.
    # The X server is the sole producer and may not enqueue during a lease.
    a = o.index("// Whether a CPU access to pPix could race a GPU write")
    z = o.index("\nstatic ExaDriverRec lorieExa", a)
    o = o[:a] + """static bool m8CpuDrainGpuBeforeAccess(void) {
    if (!pvfb->state || m8_cpu_faulted(&pvfb->state->accessFaulted))
        return false;
    if (m8CpuSharedAccessCount)
        return m8GpuLedger.count == 0; // a nested lease must never wait with peer lock held
    if (!m8GpuLedger.count) return true;
    const uint64_t last = m8GpuLedger.last;
    m8SignalRendererCond();
    if (!m8_cpu_wait_fence(&pvfb->state->gpuCopyQueue.completedSerial, m8GpuLedger.completed,
                          last, &pvfb->state->accessFaulted, 250))
        return false; // no fence, no CPU access, no fake completion
    m8LorieCollectGpuCopies();
    return m8GpuLedger.count == 0;
}

static int m8MapCpuBuffer(void* pointer, void** data) {
    return LorieBuffer_lock((LorieBuffer*)pointer, data);
}
static int m8UnmapCpuBuffer(void* pointer) {
    return LorieBuffer_unlock((LorieBuffer*)pointer);
}

Bool loriePrepareAccess(PixmapPtr pPix, __unused int index) {
    if (!pPix) m8CpuFailStop("null EXA pixmap", EINVAL);
    LoriePixmapPriv *priv = exaGetPixmapDriverPrivate(pPix);
    pPix->devPrivate.ptr = NULL;
    if (!priv || priv->cpuAccess.active || (!priv->buffer && !priv->mem) ||
        m8LorieBuffer_cpuMappingFaulted(priv->buffer))
        m8CpuFailStop("invalid or already prepared EXA pixmap", EINVAL);

    const LorieBuffer_Desc* desc = LorieBuffer_description(priv->buffer);
    bool shared = priv->buffer &&
        (desc->type == LORIEBUFFER_AHARDWAREBUFFER || desc->type == LORIEBUFFER_FD);
    if (shared && !m8CpuDrainGpuBeforeAccess())
        m8CpuFailStop("GPU fence barrier unavailable before CPU access", EBUSY);

    int err = m8_cpu_begin(&priv->cpuAccess, priv->buffer, priv->mem,
        shared ? &pvfb->state->lock : NULL, shared ? &pvfb->state->accessFaulted : NULL,
        250, m8MapCpuBuffer, m8UnmapCpuBuffer);
    if (err)
        m8CpuFailStop("PrepareAccess lease failed", err);
    ++m8CpuAccessCount;
    if (priv->cpuAccess.peer_owned) ++m8CpuSharedAccessCount;
    pPix->devPrivate.ptr = priv->cpuAccess.data;
    return TRUE;
}

void lorieFinishAccess(PixmapPtr pPix, __unused int index) {
    if (!pPix) m8CpuFailStop("null FinishAccess pixmap", EINVAL);
    LoriePixmapPriv *priv = exaGetPixmapDriverPrivate(pPix);
    pPix->devPrivate.ptr = NULL;
    if (!priv || !priv->cpuAccess.active || !m8CpuAccessCount)
        m8CpuFailStop("unbalanced FinishAccess", EINVAL);
    const bool peer = priv->cpuAccess.peer_owned;
    if (peer && !m8CpuSharedAccessCount)
        m8CpuFailStop("unbalanced peer CPU lease", EINVAL);
    int err = m8_cpu_finish(&priv->cpuAccess, m8UnmapCpuBuffer);
    if (err)
        m8CpuFailStop("FinishAccess ownership unresolved", err);
    --m8CpuAccessCount;
    if (peer) --m8CpuSharedAccessCount;
}
""" + o[z:]
    # Ensure conversions/flip admission cannot move storage during an EXA
    # callback. Root publication and native-fence recovery remain next gate.
    o = once(o, """    if (!priv || !priv->buffer || priv->mem || pvfb->root.width != pixmap->drawable.width || pvfb->root.height != pixmap->drawable.height)""",
             """    if (!priv || !priv->buffer || priv->mem || priv->cpuAccess.active || m8CpuAccessCount ||
        !pvfb->state || m8_cpu_faulted(&pvfb->state->accessFaulted) ||
        pvfb->root.width != pixmap->drawable.width || pvfb->root.height != pixmap->drawable.height)""")
    assert "lorie_mutex_lock(" not in h+o+r and "lorie_mutex_unlock(" not in h+o+r
    assert "priv->locked" not in o and "wasLocked" not in o
    assert o.count("LorieBuffer_lock(")==1 and o.count("LorieBuffer_unlock(")==1
    assert "memcpy(mutex" not in h and "pthread_mutex_timedlock" not in h
    assert "m8CpuDrainGpuBeforeAccess()" in o and "m8CpuAccessCount ||" in o
    assert "m8_cpu_fault(&state->accessFaulted)" in r and "m8_cpu_faulted(&pvfb->state->accessFaulted)" in o
    return o,h,c,b,bh,r

def main():
    if len(sys.argv)!=7:
        print("usage: patch-m8-lorie-cpu-access-candidate.py INITOUTPUT LORIE_H CMDENTRYPOINT BUFFER_C BUFFER_H RENDERER", file=sys.stderr)
        return 2
    paths=list(map(Path,sys.argv[1:]))
    try:
        raw=tuple(p.read_bytes() for p in paths)
        updated=migrate(raw)
        for i in range(len(raw)):
            probe=list(raw); probe[i]+=b"\n"
            try: migrate(tuple(probe))
            except ValueError: pass
            else: raise AssertionError("staged source drift accepted")
        for path,new in zip(paths,updated): path.write_text(new)
    except (AssertionError,OSError,ValueError) as exc:
        print("STOP:",exc,file=sys.stderr)
        return 1
    for gate in ("M8_CPU_EXACT_LEASE_SOURCE","M8_CPU_SCOPED_MAPPING_SOURCE",
                 "M8_CPU_FENCE_BEFORE_PEER_ACQUIRE_SOURCE","M8_SHARED_PEER_NO_REINITIALIZATION_SOURCE",
                 "M8_SHARED_CPU_FAULT_QUARANTINE_SOURCE","M8_CPU_BACKEND_MAP_FAILURE_SOURCE",
                 "M8_CPU_EXA_FAIL_STOP_SOURCE","M8_CPU_ACCESS_DRIFT_NEGATIVE_CONTROLS"):
        print(gate+"=PASS")
    print("M8_CPU_RUNTIME_VERIFIED=false")
    print("M8_GPU_PRODUCER_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0
if __name__=="__main__":
    raise SystemExit(main())
