#!/usr/bin/env python3
"""M8-10C3C3C3B — exact root publication and single-generation quarantine."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "a4943d0618b6a3720adf0f53c037d1c4028d318e77ee3df5679877b40aa34245",
    "f0e66763f82817d0904bc84701cc4767f2240eebbddcc11c3475df366e699c0b",
    "2e32752541f11a425576d66196f1b539dce6246e653b6849479c5a3fdddd565d",
    "32668424a96154dc9123f022faa207b5cbcc0ce1a1ce1aefad95bd23aa969c0c",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("root publication source drift: " + old[:100])
    return s.replace(old, new, 1)

def section(s, first, last, new):
    a = s.index(first)
    b = s.index(last, a)
    return s[:a] + new + s[b:]

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("prior root publication source digest drift")
    o,h,c,r = (x.decode() for x in raw)
    h = once(h, '#include "m8-lorie-cpu-access.h"', '#include "m8-lorie-cpu-access.h"\n#include "m8-lorie-root-publication.h"')
    h = once(h, "void lorieSendSharedServerState(int memfd);", "bool lorieSendSharedServerState(int memfd);")
    h = once(h, "void m8LorieBindGpuProducer(uintptr_t generation);", "bool m8LorieBindGpuProducer(uintptr_t generation);")
    h = once(h, "    /* ID of root window texture to be drawn. */", "    /* Atomic root ID. Server changes it under lock, retaining exact backing. */")
    c = once(c, "void lorieSendSharedServerState(int memfd) {", "bool lorieSendSharedServerState(int memfd) {")
    c = once(c, """    (void)m8ServerConnection.transmit(ticket, [&](int fd, int64_t deadline) {
        int flags = fcntl(memfd, F_GETFL);""", """    return m8ServerConnection.transmit(ticket, [&](int fd, int64_t deadline) {
        int flags = fcntl(memfd, F_GETFL);""")
    c = once(c, """        m8LorieBindGpuProducer(ticket.generation);
        lorieActivityConnected();""", """        if (!m8LorieBindGpuProducer(ticket.generation)) {
            m8LorieAbortRendererConnection();
            return TRUE;
        }
        lorieActivityConnected();""")
    o = once(o, "static M8PendingLedger m8GpuLedger;", "static M8PendingLedger m8GpuLedger;\nstatic M8RootPublication m8PublishedRoot;")
    o = once(o, """void lorieActivityConnected(void) {
    pvfb->state->drawRequested = pvfb->state->cursor.updated = true;
    lorieSendSharedServerState(pvfb->stateFd);
    lorieRegisterBuffer(LORIE_BUFFER_FROM_PIXMAP(pScreenPtr->devPrivate));
}""", r"""static bool m8CpuDrainGpuBeforeAccess(void);

static void m8RetainRoot(void* buffer) {
    LorieBuffer_acquire((LorieBuffer*)buffer);
}

// Register before acquiring the shared peer mutex: the native transfer may
// block, and no socket operation may hold the peer's draw/content lock.
// The published root reference is independent of its X pixmap and ledger.
static bool m8PublishRoot(PixmapPtr pixmap) {
    LoriePixmapPriv* priv = LORIE_PIXMAP_PRIV_FROM_PIXMAP(pixmap);
    LorieBuffer* buffer = priv ? priv->buffer : NULL;
    const LorieBuffer_Desc* desc = LorieBuffer_description(buffer);
    uintptr_t generation = m8LorieCurrentRendererGeneration();
    if (pixmap && (!priv || !buffer || priv->imported || priv->mem || priv->cpuAccess.active ||
        !desc->id || (desc->type != LORIEBUFFER_FD && desc->type != LORIEBUFFER_AHARDWAREBUFFER)))
        return false;
    if (!generation || generation != m8PublishedRoot.generation || !lorieConnectionAlive() ||
        m8CpuAccessCount || m8_cpu_faulted(&pvfb->state->accessFaulted))
        return false;
    if (m8PublishedRoot.buffer == buffer)
        return !m8PublishedRoot.pixmap_retired;
    if (!m8CpuDrainGpuBeforeAccess() ||
        (buffer && !m8LorieRegisterBufferChecked(buffer)) ||
        generation != m8LorieCurrentRendererGeneration() || !lorieConnectionAlive())
        return false;
    if (!m8_peer_acquire(&pvfb->state->lock, &pvfb->state->accessFaulted, 250))
        return false;
    M8RootPublication old = {0};
    bool changed = m8_root_replace(&m8PublishedRoot, generation, buffer,
        buffer ? desc->id : 0, &pvfb->state->rootWindowTextureID, m8RetainRoot, &old);
    if (changed) m8_root_request(&pvfb->state->drawRequested);
    if (!changed || !m8_peer_release(&pvfb->state->lock, &pvfb->state->accessFaulted))
        m8CpuFailStop("root publication ownership unresolved", EIO);
    // A fenced old root cannot be sampled after the new ID was published.
    // Its X pixmap or pending ledger may own another reference.
    if (old.buffer) {
        if (old.pixmap_retired && !m8_pending_defer_remove(&m8GpuLedger, old.buffer))
            lorieUnregisterBuffer((LorieBuffer*)old.buffer);
        LorieBuffer_release((LorieBuffer*)old.buffer);
    }
    m8SignalRendererCond();
    return true;
}

void lorieActivityConnected(void) {
    // Claim occurred before transfer; even partial failure spends this mapping.
    if (!lorieSendSharedServerState(pvfb->stateFd) ||
        !m8PublishRoot(pScreenPtr->GetScreenPixmap(pScreenPtr))) {
        m8_cpu_fault(&pvfb->state->accessFaulted);
        m8LorieAbortRendererConnection();
        return;
    }
    pvfb->state->cursor.updated = true;
    m8SignalRendererCond();
}""")
    o = once(o, "        pvfb->state->drawRequested = TRUE;\n        m8SignalRendererCond();", "        m8_root_request(&pvfb->state->drawRequested);\n        m8SignalRendererCond();")
    o = once(o, """    if (m8_cpu_faulted(&pvfb->state->accessFaulted) ||
        !lorieConnectionAlive() || !pvfb->state->surfaceAvailable)
        return TRUE;""", """    if (m8_cpu_faulted(&pvfb->state->accessFaulted) || !lorieConnectionAlive())
        return TRUE;
    if (!root || root != pScreenPtr->GetScreenPixmap(pScreenPtr) ||
        !m8PublishRoot(root))
        m8CpuFailStop("root backing publication failed", EIO);
    if (!pvfb->state->surfaceAvailable)
        return TRUE;""")
    o = once(o, """        DamageEmpty(pvfb->damage);
        pvfb->state->drawRequested = TRUE;
    }

    if (pvfb->state->drawRequested || pvfb->state->cursor.moved || pvfb->state->cursor.updated) {
        pvfb->state->rootWindowTextureID = LorieBuffer_description(priv->buffer)->id;

        // Sending signal about pending root window changes to renderer thread.
        // We do not explicitly lock the pvfb->state->lock here because we do not want to wait
        // for all drawing operations to be finished.
        // Renderer thread will check the `drawRequested` flag right before going to sleep.
        m8SignalRendererCond();
    }""", """        DamageEmpty(pvfb->damage);
        m8_root_request(&pvfb->state->drawRequested);
    }

    if (m8_root_requested(&pvfb->state->drawRequested) || pvfb->state->cursor.moved || pvfb->state->cursor.updated)
        m8SignalRendererCond();""")
    o = once(o, """    pScreen->devPrivate = pScreen->CreatePixmap(pScreen, pScreen->width, pScreen->height, pScreen->rootDepth, CREATE_PIXMAP_USAGE_LORIEBUFFER_BACKED);

    pvfb->damage""", """    pScreen->devPrivate = pScreen->CreatePixmap(pScreen, pScreen->width, pScreen->height, pScreen->rootDepth, CREATE_PIXMAP_USAGE_LORIEBUFFER_BACKED);
    LoriePixmapPriv* initial = LORIE_PIXMAP_PRIV_FROM_PIXMAP(pScreen->devPrivate);
    if (!initial || !initial->buffer) {
        if (pScreen->devPrivate) pScreen->DestroyPixmap(pScreen->devPrivate);
        pScreen->devPrivate = NULL;
        return FALSE;
    }

    pvfb->damage""")
    # Avoid a fire-and-forget register at create/resize. Only m8PublishRoot
    # may make an independently retained backing visible to the peer.
    old = "    lorieRegisterBuffer(LORIE_BUFFER_FROM_PIXMAP(pScreenPtr->devPrivate));\n"
    if o.count(old) != 2: raise ValueError("legacy root registration inventory")
    o = o.replace(old, "")
    o = once(o, """static Bool lorieCloseScreen(ScreenPtr pScreen) {
    pScreenPtr = NULL;""", """static Bool lorieCloseScreen(ScreenPtr pScreen) {
    if (m8PublishedRoot.buffer && !m8PublishRoot(NULL))
        m8CpuFailStop("close with unresolved published root", EBUSY);
    pScreenPtr = NULL;""")
    o = once(o, """    bool isRoot = pWindow == pScreenPtr->root;""", """    bool isRoot = pScreenPtr && pWindow == pScreenPtr->root;""")
    o = once(o, """        if ((old && old->cpuAccess.active) || (new && new->cpuAccess.active))
            m8CpuFailStop("root replacement with active CPU access", EBUSY);""", """        if ((old && old->cpuAccess.active) || (new && new->cpuAccess.active))
            m8CpuFailStop("root replacement with active CPU access", EBUSY);
        if (newPixmap && newPixmap != pScreenPtr->GetScreenPixmap(pScreenPtr))
            m8CpuFailStop("non-screen pixmap selected as root", EINVAL);""")
    o = once(o, """    BoxRec box = { 0, 0, width, height };

    // Drain all pending vblanks.""", """    BoxRec box = { 0, 0, width, height };

    // Allocate and validate before modifying clip, dimensions or screen pixmap.
    if (!width || !height || m8CpuAccessCount) return FALSE;
    newPixmap = pScreen->CreatePixmap(pScreen, width, height, pScreen->rootDepth, CREATE_PIXMAP_USAGE_LORIEBUFFER_BACKED);
    if (!newPixmap) return FALSE;
    LoriePixmapPriv* candidate = LORIE_PIXMAP_PRIV_FROM_PIXMAP(newPixmap);
    if (!candidate || !candidate->buffer) {
        pScreen->DestroyPixmap(newPixmap);
        return FALSE;
    }
    GCPtr gc = GetScratchGC(newPixmap->drawable.depth, pScreen);
    if (!gc) {
        pScreen->DestroyPixmap(newPixmap);
        return FALSE;
    }
    if (m8PublishedRoot.generation && !m8CpuDrainGpuBeforeAccess())
        m8CpuFailStop("resize with unresolved GPU work", EBUSY);

    // Drain all pending vblanks.""")
    o = once(o, """    oldPixmap = pScreen->GetScreenPixmap(pScreen);
    newPixmap = pScreen->CreatePixmap(pScreen, width, height, pScreen->rootDepth, CREATE_PIXMAP_USAGE_LORIEBUFFER_BACKED);
    pScreen->SetScreenPixmap(newPixmap);""", """    oldPixmap = pScreen->GetScreenPixmap(pScreen);
    pScreen->SetScreenPixmap(newPixmap);""")
    o = once(o, """    if (oldPixmap) {
        GCPtr gc = GetScratchGC(newPixmap->drawable.depth, pScreen);
        if (gc) {
            ValidateGC(&newPixmap->drawable, gc);
            gc->ops->CopyArea(&oldPixmap->drawable, &newPixmap->drawable, gc, 0, 0, min(oldPixmap->drawable.width, newPixmap->drawable.width), min(oldPixmap->drawable.height, newPixmap->drawable.height), 0, 0);
            FreeScratchGC(gc);
        }
""", """    if (!oldPixmap)
        m8CpuFailStop("resize without old screen backing", EINVAL);
    if (oldPixmap) {
        ValidateGC(&newPixmap->drawable, gc);
        gc->ops->CopyArea(&oldPixmap->drawable, &newPixmap->drawable, gc, 0, 0, min(oldPixmap->drawable.width, newPixmap->drawable.width), min(oldPixmap->drawable.height, newPixmap->drawable.height), 0, 0);
        FreeScratchGC(gc);
""")
    o = once(o, """        TraverseTree(pScreen->root, lorieSetPixmapVisitWindow, oldPixmap);
        pScreen->DestroyPixmap(oldPixmap);""", """        TraverseTree(pScreen->root, lorieSetPixmapVisitWindow, oldPixmap);
        // Publish only after the new screen backing has been copied and
        // installed. The old pixmap is still live during the transition.
        if (m8PublishedRoot.generation && !m8PublishRoot(newPixmap))
            m8CpuFailStop("resize root publication failed", EIO);
        pScreen->DestroyPixmap(oldPixmap);""")
    o = once(o, """    if (unregister)
        lorieUnregisterBuffer(buffer);""", """    if (unregister && !m8_root_mark_retired(&m8PublishedRoot, buffer))
        lorieUnregisterBuffer(buffer);""")
    o = section(o, "void m8LorieBindGpuProducer(", "void m8LorieCollectGpuCopies(", """bool m8LorieBindGpuProducer(uintptr_t generation) {
    // The mapping can be transferred once, even if the transfer fails.
    // Socket close and a drained copy ledger do not prove peer quiescence.
    return m8_root_claim(&m8PublishedRoot, generation) && m8_pending_bind(&m8GpuLedger, generation);
}

""")
    o = once(o, """    if (m8_pending_seal(&m8GpuLedger, generation))
        m8LorieCollectGpuCopies();""", """    if (m8_pending_seal(&m8GpuLedger, generation))
        m8LorieCollectGpuCopies();
    if (generation && generation == m8PublishedRoot.generation)
        m8_cpu_fault(&pvfb->state->accessFaulted); // no old-peer mapping reuse""")
    o = once(o, """    if (!pvfb->state || m8_cpu_faulted(&pvfb->state->accessFaulted) || m8CpuAccessCount)
        return false;""", """    if (!pvfb->state || m8PublishedRoot.generation || m8_cpu_faulted(&pvfb->state->accessFaulted) || m8CpuAccessCount)
        return false;""")
    o = once(o, """    if (!(srcBuffer = lorieEnsureGpuSampleable(pixmap, LORIEBUFFER_AHARDWAREBUFFER)) ||""", """    LoriePixmapPriv* srcPriv = LORIE_PIXMAP_PRIV_FROM_PIXMAP(pixmap);
    LoriePixmapPriv* dstPriv = LORIE_PIXMAP_PRIV_FROM_PIXMAP(dst);
    if (!srcPriv || !dstPriv ||
        !m8_root_offload_allowed(srcPriv->imported, dstPriv->imported, srcPriv->mem != NULL, dstPriv->mem != NULL)) {
        gpuCopyAttempts++;
        return FALSE; // different wrapper IDs do not prove physical non-aliasing
    }

    if (!(srcBuffer = lorieEnsureGpuSampleable(pixmap, LORIEBUFFER_AHARDWAREBUFFER)) ||""")
    o = section(o, "Bool loriePresentFlip(", "static struct present_screen_info loriePresentInfo", """// Copy-only candidate. A direct flip needs a real renderer-idle
// acknowledgement before Present may return the client pixmap.
Bool loriePresentFlip(__unused RRCrtcPtr crtc, __unused uint64_t event_id, __unused uint64_t target_msc,
                      __unused PixmapPtr pixmap, __unused Bool sync_flip) {
    return FALSE;
}

void loriePresentAfterFlip(__unused RRCrtcPtr crtc, __unused uint64_t event_id, __unused uint64_t ust,
                           __unused uint64_t target_msc, __unused PixmapPtr pixmap) {
    m8CpuFailStop("unexpected direct flip in copy-only candidate", EINVAL);
}

void loriePresentUnflip(__unused ScreenPtr screen, __unused uint64_t event_id) {
    m8CpuFailStop("unexpected unflip without proven peer idle", EINVAL);
}

""")
    o = once(o, """        // check_flip is called only in present_check_flip_window during window reconfiguration.
        // The function should tell if pixmap can be used for flipping window.
        // Since there are no other drivers involved here we assume it always fits.
        .check_flip = TrueNoop,""", """        // No flip admission until there is a renderer-idle protocol.
        .check_flip = FalseNoop,""")
    o = once(o, """        if (!m8_pending_defer_remove(&m8GpuLedger, priv->buffer))
            lorieUnregisterBuffer(priv->buffer);""", """        bool retained = m8_root_mark_retired(&m8PublishedRoot, priv->buffer);
        bool queued = m8_pending_defer_remove(&m8GpuLedger, priv->buffer);
        if (!retained && !queued)
            lorieUnregisterBuffer(priv->buffer);""")
    # Renderer never samples removed root buffers. It only clears a request
    # after confirming the same current root under the peer lock.
    r = once(r, """    const uint64_t rootId = __atomic_load_n(&state->rootWindowTextureID, __ATOMIC_ACQUIRE);""",
             """    const uint64_t rootId = m8_root_id(&state->rootWindowTextureID);""")
    r = once(r, """    // Probably X server requested us to draw removed buffer and immediately requested to remove it. Let's display it one last time.
    if (!buffer)
        buffer = LorieBufferList_findById(&removedBuffers, rootId);
""", """    // Do not resurrect removed backing. A live root registration is retained
    // by the producer until a fenced root switch.
""")
    r = once(r, 'log("Buffer %llu not found", state->rootWindowTextureID);', 'log("Buffer %llu not found", (unsigned long long) rootId);')
    r = once(r, """            state->rootWindowTextureID, alignedExpectedW, expectedH, expectedW, expectedH,
            desc->width, desc->height);
        // Otherwise rendererShouldWait sees drawRequested or a pending cursor update and busy-spins
        // retrying this same mismatch instead of waiting for the buffer of the requested size.
        state->drawRequested = FALSE;""", """            (unsigned long long) rootId, alignedExpectedW, expectedH, expectedW, expectedH,
            desc->width, desc->height);
        // Waiting suppresses retries; never consume a newer request here.""")
    r = once(r, """    if (__atomic_load_n(&state->rootWindowTextureID, __ATOMIC_ACQUIRE) != rootId) {""",
             """    if (!m8_root_consume(&state->rootWindowTextureID, rootId, &state->drawRequested)) {""")
    r = once(r, """    state->drawRequested = FALSE;

    LorieBuffer_bindTexture(buffer);""", """    LorieBuffer_bindTexture(buffer);""")
    r = once(r, """        if (lastRequestedBufferId != state->rootWindowTextureID)
            *waitingForBuffers = false;
        lastRequestedBufferId = state->rootWindowTextureID;""", """        uint64_t requestedRoot = m8_root_id(&state->rootWindowTextureID);
        if (lastRequestedBufferId != requestedRoot)
            *waitingForBuffers = false;
        lastRequestedBufferId = requestedRoot;""")
    r = once(r, """    if (state)
        state->surfaceAvailable = state->drawRequested = state->cursor.updated = win != defaultWin;""", """    if (state) {
        state->surfaceAvailable = state->cursor.updated = win != defaultWin;
        if (win != defaultWin) m8_root_request(&state->drawRequested);
    }""")
    r = once(r, "state->drawRequested = true;", "m8_root_request(&state->drawRequested);")
    if r.count("state->drawRequested ||") != 2: raise ValueError("draw request load inventory")
    r = r.replace("state->drawRequested ||", "m8_root_requested(&state->drawRequested) ||")
    r = once(r, """    if (!m8ContextUsable) return !stateChanged && !windowChanged;""", """    if (state && !m8SharedStateFault && m8_cpu_faulted(&state->accessFaulted)) return false;
    if (!m8ContextUsable) return !stateChanged && !windowChanged;""")
    r = once(r, """        if (windowChanged)
            refreshContext();""", """        if (state && m8_cpu_faulted(&state->accessFaulted))
            m8FaultSharedState("server retired or quarantined shared mapping");
        if (windowChanged && !m8SharedStateFault)
            refreshContext();""")
    # Do not leave a pending window operation spinning on a faulted mapping.
    # Existing refreshContext handles ownership, but it cannot restore admission.
    r = once(r, """        if (windowChanged && !m8SharedStateFault)
            refreshContext();""", """        if (windowChanged)
            refreshContext();
        if (m8SharedStateFault && state)
            state->surfaceAvailable = false;""")
    r = once(r, """            // stateLock is still held; let the next window change retry.
            continue;""", """            // Never abort a socket generation with stateLock held.
            pthread_mutex_unlock(&stateLock);
            m8AbortFaultedSharedState();
            pthread_mutex_lock(&stateLock);
            continue;""")
    r = once(r, "while((buf = LorieBufferList_first(&addedBuffers))) {",
             "while(!m8SharedStateFault && (buf = LorieBufferList_first(&addedBuffers))) {")
    # Avoid spinning on queued adds when faulted; retirement owns those refs.
    r = once(r, "buffersChanged = !xorg_list_is_empty(&addedBuffers) || !xorg_list_is_empty(&removedBuffers);",
             "buffersChanged = (!m8SharedStateFault && !xorg_list_is_empty(&addedBuffers)) || !xorg_list_is_empty(&removedBuffers);")
    assert "rootWindowTextureID =" not in o+r
    assert "drawRequested =" not in o+r
    assert "TERMUX_X11_FORCE_FLIP" not in o
    assert "lorieRegisterBuffer(" not in o
    assert o.index("m8LorieRegisterBufferChecked(buffer)") < o.index("m8_peer_acquire(&pvfb->state->lock")
    assert o.index("m8_root_replace(") < o.index("LorieBuffer_release((LorieBuffer*)old.buffer)")
    return (o,h,c,r)

def main():
    if len(sys.argv) != 5:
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
        print("STOP:", e, file=sys.stderr); return 1
    for gate in ("M8_ROOT_EXACT_PUBLICATION_SOURCE", "M8_ROOT_RETAINED_BACKING_SOURCE",
                 "M8_ROOT_RESIZE_ALLOCATION_SOURCE", "M8_ROOT_RENDERER_RECHECK_SOURCE",
                 "M8_PRESENT_COPY_ONLY_SOURCE", "M8_IMPORTED_GPU_ALIAS_DENIAL_SOURCE",
                 "M8_MAPPING_SINGLE_GENERATION_SOURCE", "M8_ROOT_SOURCE_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_ROOT_RUNTIME_VERIFIED=false")
    print("M8_DIRECT_FLIP_AUTHORIZED=false")
    print("M8_RENDERER_RECONNECT_AUTHORIZED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
