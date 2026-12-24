#!/usr/bin/env python3
"""M8-10C3C3C2A: exact copy reference ledger and conservative generation seal."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "0e20a52cc67e9c1fb17447dd16c0af58286d4cf6bd76f494065b7a31183fa27f",
    "2f1144e218348cb634175f01e8e91b6fc4aefb70a127e3071b342381e59d48b8",
    "c13623471949a616efc6c70f310daf45aa773f5f96248fac2e4fec3c27d5cbf8",
    "57c60c420686dfd6cac1595fd323bf1db20ad57d08e5cabeae42be9eb8eb77a7",
    "6a196c60d824bed8e129a6bcd315101398c17b0a409f7e769e482f2416fbafe8",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("pending copy source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("pinned pending copy source drift")
    c, o, h, p, b = (x.decode() for x in raw)
    h = once(h, "bool m8LorieRegisterBufferChecked(LorieBuffer* buffer);",
             """bool m8LorieRegisterBufferChecked(LorieBuffer* buffer);
uintptr_t m8LorieCurrentRendererGeneration(void);
void m8LorieBindGpuProducer(uintptr_t generation);
void m8LorieCollectGpuCopies(void);
void m8LorieRetireGpuProducer(uintptr_t generation);
bool m8LorieCanPublishRenderer(void);""")
    c = once(c, "bool lorieConnectionAlive(void) {",
             """uintptr_t m8LorieCurrentRendererGeneration(void) {
    return m8ServerConnection.activeTicket().generation;
}

bool lorieConnectionAlive(void) {""")
    c = once(c, "        m8LorieRetireRendererWakeupCond();\n        (void)m8ServerConnection.finishRetirement(generation);",
             """        m8LorieRetireRendererWakeupCond();
        m8LorieRetireGpuProducer(generation);
        (void)m8ServerConnection.finishRetirement(generation);""")
    c = once(c, "                    lorieRecheckGpuCopies();",
             "                    m8LorieCollectGpuCopies();\n                    lorieRecheckGpuCopies();")
    c = once(c, "        const auto ticket = m8ServerConnection.publish(fd);",
             """        // Never pass an old, unresolved GPU queue mapping to a new peer.
        if (!m8LorieCanPublishRenderer()) {
            log(ERROR, "GPU producer queue quarantined; renderer replacement denied");
            close(fd);
            return TRUE;
        }
        const auto ticket = m8ServerConnection.publish(fd);""")
    c = once(c, "        lorieActivityConnected();",
             """        // Bind before sharing even an empty mapping; no old peer may
        // later consume a new generation's deferred copies.
        m8LorieBindGpuProducer(ticket.generation);
        lorieActivityConnected();""")
    b = once(b, "__sync_fetch_and_add((int*) buffer, 1);",
             "__sync_fetch_and_add((int16_t*) buffer, 1);")
    o = once(o, '#include "m8-lorie-producer-geometry.h"',
             '#include "m8-lorie-producer-geometry.h"\n#include "m8-lorie-pending-copy-ledger.h"')
    o = once(o, "    uint64_t rootGpuCopyPending;\n", "")
    o = once(o, "ScreenPtr pScreenPtr;", "static M8PendingLedger m8GpuLedger;\n\nScreenPtr pScreenPtr;")
    o = once(o, "    pvfb->current_msc++;\n    loriePerformVblanks();",
             "    pvfb->current_msc++;\n    m8LorieCollectGpuCopies();\n    loriePerformVblanks();")
    o = once(o, "static CARD32 lorieFramecounter(unused OsTimerPtr timer, unused CARD32 time, unused void *arg) {",
             """static CARD32 lorieFramecounter(unused OsTimerPtr timer, unused CARD32 time, unused void *arg) {
    m8LorieCollectGpuCopies(); // also collect when a Present vblank was destroyed""")
    anchor = "// Whether the renderer currently has a surface to draw into"
    pos = o.index(anchor)
    o = o[:pos] + """// Exact, bounded copy ownership lives on the X server thread, not in
// the vblank or the current pixmap. Only a fenced completion releases it.
static void m8RetainGpuBuffer(void* pointer, __unused void* context) {
    LorieBuffer* buffer = pointer;
    LorieBuffer_acquire(buffer);
    LorieBuffer_gpuCopyPendingInc(buffer);
}

static void m8ReleaseGpuBuffer(void* pointer, bool unregister, __unused void* context) {
    LorieBuffer* buffer = pointer;
    LorieBuffer_gpuCopyPendingDec(buffer);
    if (unregister)
        lorieUnregisterBuffer(buffer);
    LorieBuffer_release(buffer);
}

void m8LorieBindGpuProducer(uintptr_t generation) {
    // A successor may use the drained mapping for CPU-only presentation,
    // but can never rebind its sealed GPU queue.
    (void)m8_pending_bind(&m8GpuLedger, generation);
}

void m8LorieCollectGpuCopies(void) {
    // Once sealed and empty, freeze this ledger's completion watermark.
    // A replacement must not supply completion for the former generation.
    if (!pvfb->state || !m8GpuLedger.generation || (m8GpuLedger.sealed && !m8GpuLedger.count))
        return;
    uint64_t completed = __atomic_load_n(&pvfb->state->gpuCopyQueue.completedSerial, __ATOMIC_ACQUIRE);
    (void)m8_pending_collect(&m8GpuLedger, m8GpuLedger.generation, completed, m8ReleaseGpuBuffer, NULL);
}

void m8LorieRetireGpuProducer(uintptr_t generation) {
    // Socket shutdown, input callback drain, and surface loss do not fence GL.
    if (m8_pending_seal(&m8GpuLedger, generation))
        m8LorieCollectGpuCopies();
}

bool m8LorieCanPublishRenderer(void) {
    if (!pvfb->state) return false;
    m8LorieCollectGpuCopies();
    uint64_t completed = __atomic_load_n(&pvfb->state->gpuCopyQueue.completedSerial, __ATOMIC_ACQUIRE);
    uint32_t read = __atomic_load_n(&pvfb->state->gpuCopyQueue.readIndex, __ATOMIC_ACQUIRE);
    uint32_t write = __atomic_load_n(&pvfb->state->gpuCopyQueue.writeIndex, __ATOMIC_RELAXED);
    return m8_pending_can_replace(&m8GpuLedger, read, write, completed);
}

""" + o[pos:]
    a = o.index("Bool lorieTryScheduleGpuCopy(")
    z = o.index("\nBool loriePresentFlip(", a)
    schedule = o[a:z]
    schedule = once(schedule, "uint64_t *out_serial, void **out_dst_buffer)", "uint64_t *out_serial)")
    schedule = once(schedule, "    uint64_t nextSerial, completed;", "    uint64_t nextSerial, completed;\n    uintptr_t generation;")
    schedule = once(schedule, """    if (out_dst_buffer) *out_dst_buffer = NULL;
    if (!out_serial || !out_dst_buffer || !pixmap || !dst || pixmap == dst ||""",
                    "    if (!out_serial || !pixmap || !dst || pixmap == dst ||")
    schedule = once(schedule, "    if (!lorieConnectionAlive() || !lorieRendererAvailable()) {",
                    """    m8LorieCollectGpuCopies();
    generation = m8LorieCurrentRendererGeneration();
    if (!generation || !lorieConnectionAlive() || !lorieRendererAvailable()) {""")
    schedule = once(schedule, "pvfb->gpuCopySerialCounter, completed, &nextSerial)) {",
                    """pvfb->gpuCopySerialCounter, completed, &nextSerial) ||
        completed < m8GpuLedger.completed ||
        !m8_pending_admit(&m8GpuLedger, generation, nextSerial)) {""")
    schedule = once(schedule, """        !lorieConnectionAlive() || !lorieRendererAvailable()) {""",
                    """        generation != m8LorieCurrentRendererGeneration() ||
        !lorieConnectionAlive() || !lorieRendererAvailable()) {""")
    i = schedule.index("    // Extra reference:")
    j = schedule.index("    entry = &pvfb->state->gpuCopyQueue.entries[", i)
    schedule = schedule[:i] + """    // Fixed-capacity ledger admission retains both buffers, including root,
    // before publication. No per-vblank pointer or forced ACK releases them.
    if (!m8_pending_add(&m8GpuLedger, generation, nextSerial, srcBuffer, dstBuffer,
                        m8RetainGpuBuffer, NULL)) {
        gpuCopyAttempts++;
        return FALSE;
    }

""" + schedule[j:]
    i = schedule.index("Bool lorieGpuCopyIsDone(")
    schedule = schedule[:i] + """Bool lorieGpuCopyIsDone(uint64_t serial) {
    m8LorieCollectGpuCopies();
    return m8_pending_done(&m8GpuLedger, serial);
}

void lorieGpuCopyAck(uint64_t serial) {
    // Legacy Present call sites still need cancellation/idle reconciliation.
    // They can request collection, but cannot release a particular record.
    if (serial) m8LorieCollectGpuCopies();
}
"""
    o = o[:a] + schedule + o[z:]
    o = once(o, "        lorieUnregisterBuffer(priv->buffer);\n        LorieBuffer_release(priv->buffer);",
             """        if (!m8_pending_defer_remove(&m8GpuLedger, priv->buffer))
            lorieUnregisterBuffer(priv->buffer);
        LorieBuffer_release(priv->buffer);""")
    o = once(o, "return index == EXA_PREPARE_DEST || (pvfb->rootGpuCopyPending && !pvfb->root.legacyDrawing);",
             """return index == EXA_PREPARE_DEST || (!pvfb->root.legacyDrawing && priv &&
               LorieBuffer_hasGpuCopyPending(priv->buffer));""")
    old = "+        lorieGpuCopyAck(vblank->pixmap, vblank->gpu_copy_dst_buffer);"
    if p.count(old) != 4: raise ValueError("Present ACK sites drift")
    p = p.replace(old, "+        lorieGpuCopyAck(vblank->gpu_copy_serial);")
    p = once(p, "+                                        &vblank->gpu_copy_serial, &vblank->gpu_copy_dst_buffer)) {",
             "+                                        &vblank->gpu_copy_serial)) {")
    p = once(p, "+    void                *gpu_copy_dst_buffer; /* opaque LorieBuffer*, held for lorieGpuCopyAck */",
             "+    /* No buffer pointers: ownership is retained in the server ledger. */")
    p = once(p, "+                                     uint64_t *out_serial, void **out_dst_buffer);",
             "+                                     uint64_t *out_serial);")
    p = once(p, "+extern void lorieGpuCopyAck(PixmapPtr pixmap, void *dst_buffer);",
             "+extern void lorieGpuCopyAck(uint64_t serial);")
    p = once(p, """+        /* Failed to requeue for polling (e.g. OOM) - release our extra ref and treat the
+         * presumably still in-flight GPU copy as done; same best-effort fallback as above. */""",
             """+        /* Legacy Present requeue-failure notification still requires reconciliation.
+         * This call only polls the ledger; it never force-releases in-flight buffers. */""")
    p = once(p, """+    /* lorie: an offloaded copy into vblank->pixmap may still be in flight - ack it now, while
+     * the pixmap is still valid, or the extra buffer references lorieTryScheduleGpuCopy took
+     * leak forever. */""",
             """+    /* A discarded Present request must not retire an unfenced copy.
+     * The independent ledger retains both actual buffers even if the vblank
+     * or either pixmap is destroyed. */""")
    p = once(p, """+    /* lorie: same as in present_vblank_scrap() - must run before vblank->pixmap is dropped below,
+     * for the destroy paths that reach a still-pending vblank without going through scrap first. */""",
             """+    /* Destroying a vblank does not prove GPU completion; this only polls
+     * the independent fence-backed ledger. */""")
    assert "rootGpuCopyPending" not in o and "gpu_copy_dst_buffer" not in p
    assert schedule.index("m8_pending_add(") < schedule.index("__ATOMIC_RELEASE")
    assert schedule.index("m8_pending_admit(") < schedule.index("lorieEnsureGpuSampleable(")
    assert "m8_pending_defer_remove(&m8GpuLedger, priv->buffer)" in o
    assert c.index("m8LorieRetireGpuProducer(generation);") < c.index("finishRetirement(generation);")
    assert c.index("if (!m8LorieCanPublishRenderer())") < c.index("m8ServerConnection.publish(fd)")
    assert c.index("m8LorieBindGpuProducer(ticket.generation);") < c.index("lorieActivityConnected();")
    assert p.count("\n") == raw[3].count(b"\n")
    return c, o, h, p, b

def main():
    if len(sys.argv) != 6: return 2
    paths = list(map(Path, sys.argv[1:]))
    try:
        raw = tuple(p.read_bytes() for p in paths)
        updated = migrate(raw)
        for i in range(len(raw)):
            probe = list(raw)
            probe[i] += b"\n"
            try: migrate(tuple(probe))
            except ValueError: pass
            else: raise AssertionError("source drift accepted")
        for p, new in zip(paths, updated): p.write_text(new)
    except (AssertionError, OSError, ValueError) as exc:
        print("STOP:", exc, file=sys.stderr)
        return 1
    for gate in ("M8_EXACT_GPU_BUFFER_LEDGER_SOURCE", "M8_GPU_DEFERRED_UNREGISTER_SOURCE",
                 "M8_FENCE_ONLY_COPY_COLLECTION_SOURCE", "M8_GPU_GENERATION_SEAL_SOURCE",
                 "M8_GPU_BUFFER_REFCOUNT_WIDTH_SOURCE", "M8_PENDING_LEDGER_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_PRESENT_IDLE_RUNTIME_VERIFIED=false")
    print("M8_GPU_PRODUCER_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
