#!/usr/bin/env python3
"""M8-10C3C3C2B: fence-backed Present completion and detached idle fences."""
from hashlib import sha256
from pathlib import Path
import difflib
import re
import subprocess
import sys
import tempfile

PIN_PATCH = "de5c35d419135d38db9f68daf871b07593c437fa14568b7efeb61d9acd9348e9"
PIN_INIT = "4dddc8d4753ebc52739175a540a625ca43608877ac5720d75add6739ecccb156"
PINS = {
    "present_execute.c": "385c8df709f4d216b0e2400fba1a88fce268346f6abda50dc95a4c7dfaedaa27",
    "present_vblank.c": "ebb8c579d22674e3bae2bf877d2bd429180382fa36edcafa2daa63af6e43d744",
    "present_scmd.c": "1fcf6050bb954d89907558068459a4a4a1699e7680cb1c2c87cacb1bab372c26",
    "present_priv.h": "1f56ad333c64989b92db69b758e318db4e1376a302bb46927d239b2eb2ad539f",
}

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("Present source drift: " + old[:100])
    return s.replace(old, new, 1)

def check(patch, output, base):
    if sha256(patch).hexdigest() != PIN_PATCH or sha256(output).hexdigest() != PIN_INIT:
        raise ValueError("prior candidate source digest drift")
    if {k: sha256(v).hexdigest() for k, v in base.items()} != PINS:
        raise ValueError("pinned Xorg Present source digest drift")

def sections(patch):
    # Existing Termux patch uses +++ only file headers. Preserve all sections
    # except the four pinned Present files being changed.
    matches = list(re.finditer(r"(?m)^\+\+\+ \./([^\n]+)\n", patch))
    if not matches or matches[0].start() != 0:
        raise ValueError("unexpected upstream patch format")
    return [(m.group(1), patch[m.start():matches[i+1].start() if i+1 < len(matches) else len(patch)])
            for i,m in enumerate(matches)]

def apply_present(base, patch):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "present").mkdir()
        for name, raw in base.items():
            (root / "present" / name).write_bytes(raw)
        run = subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-p0"],
                             cwd=root, input=patch.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if run.returncode:
            raise ValueError("Present patch apply failed: " + run.stdout.decode(errors="replace"))
        return {name: (root / "present" / name).read_text() for name in base}

def migrate(patch, output, base):
    check(patch, output, base)
    original = sections(patch.decode())
    selected = {f"present/{k}" for k in PINS}
    if sum(name in selected for name,_ in original) != len(PINS):
        raise ValueError("Present patch site inventory drift")
    stage = apply_present(base, "".join(s for name,s in original if name in selected))
    e, v, s, h = (stage[k] for k in ("present_execute.c", "present_vblank.c", "present_scmd.c", "present_priv.h"))
    h = once(h, "#include <stdbool.h>", '#include <stdbool.h>\n#include "m8-lorie-present-policy.h"')
    h = once(h, """    /* lorie: set when present_execute_copy offloaded the copy to the renderer's GPU context;
     * the vblank stays queued until the copy is acknowledged done. */
    Bool                gpu_copy_pending;
    uint64_t            gpu_copy_serial;
    /* No buffer pointers: ownership is retained in the server ledger. */""",
             """    /* The server ledger owns the exact buffers; this request owns only
     * protocol completion state and the existing Present idle fence. */
    Bool                gpu_copy_pending;
    Bool                gpu_copy_cancelled;
    uint64_t            gpu_copy_serial;
    uint64_t            gpu_copy_dst_id;
    int32_t             gpu_copy_x_off, gpu_copy_y_off;""")
    h = once(h, """                                     uint64_t *out_serial);
extern Bool lorieGpuCopyIsDone(uint64_t serial);
extern void lorieGpuCopyAck(uint64_t serial);""",
             """                                     uint64_t *out_serial, uint64_t *out_dst_id);
extern Bool lorieGpuCopyIsDone(uint64_t serial);
extern Bool m8LorieGpuCopyDestinationMatches(PixmapPtr dst, uint64_t buffer_id);
extern void m8PresentReapOrphanIdle(void);""")
    h = once(h, """/* lorie: implemented in lorie/cmdentrypoint.c. Avoids waiting forever on a GPU copy that a dead renderer will never finish. */
extern bool lorieConnectionAlive(void);
/* lorie: implemented in lorie/InitOutput.c. Renderer can be connected but still unable to
 * draw (e.g. activity backgrounded, no surface) - same "give up on this GPU copy" cases as
 * lorieConnectionAlive() need to check this too. */
extern bool lorieRendererAvailable(void);

/* lorie: implemented in present_scmd.c; re-executes any vblank whose GPU copy has finished. */""",
             """/* lorie: implemented in present_scmd.c; re-executes only a fenced
 * vblank and reaps detached idle fences. Connection/surface loss is
 * deliberately not a completion condition. */""")
    a = e.index("    /* lorie: renderer can be connected")
    b = e.index("\n    /* If present_flip failed", a)
    e = e[:a] + e[b:]
    a = e.index("    /* lorie: a GPU copy was already scheduled;")
    b = e.index("\n    screen_priv->flush(window);", a)
    e = e[:a] + """    if (lorieTryScheduleGpuCopy(vblank->pixmap, gpuCopyDst, vblank->update,
                                gpuCopyXOff, gpuCopyYOff, &vblank->gpu_copy_serial,
                                &vblank->gpu_copy_dst_id)) {
        /* No timer allocation is needed. The caller puts this request back
         * on the existing exec/window lists. Completion work and periodic
         * server polling re-execute it only after its ledger fence. */
        vblank->gpu_copy_x_off = gpuCopyXOff;
        vblank->gpu_copy_y_off = gpuCopyYOff;
        vblank->gpu_copy_pending = TRUE;
        vblank->queued = TRUE;
        return;
    }

    present_copy_region(&window->drawable, vblank->pixmap, vblank->update, vblank->x_off, vblank->y_off);
    /* The CPU copy's scratch GC owns the region. The GPU path instead
     * retains the region until its fenced completion or window destruction. */
    vblank->update = NULL;""" + e[b:]
    # Move pending completion ahead of the original wait/flip/copy machinery.
    # It must not resubmit, or fall through to the legacy notification path.
    s = once(s, """    if (present_execute_wait(vblank, crtc_msc))
        return;""", """    if (vblank->gpu_copy_pending) {
        PixmapPtr dst = screen->GetWindowPixmap(window);
        Bool fenced = lorieGpuCopyIsDone(vblank->gpu_copy_serial);
        Bool same = fenced && dst &&
            m8LorieGpuCopyDestinationMatches(dst, vblank->gpu_copy_dst_id) &&
            (int32_t)vblank->x_off + window->drawable.x - dst->screen_x == vblank->gpu_copy_x_off &&
            (int32_t)vblank->y_off + window->drawable.y - dst->screen_y == vblank->gpu_copy_y_off;
        M8PresentDecision decision = m8_present_finish(fenced, vblank->gpu_copy_cancelled, same);
        if (decision == M8_PRESENT_WAIT)
            return;

        /* Detach before signalling any client fence (which can invoke a
         * callback). A superseded copy may have written its original
         * destination; report damage only when that destination still matches. */
        xorg_list_del(&vblank->event_queue);
        xorg_list_del(&vblank->window_list);
        vblank->queued = FALSE;
        vblank->gpu_copy_pending = FALSE;
        if (same) {
            RegionPtr damage = vblank->update ? vblank->update : &window->clipList;
            if (vblank->update)
                RegionIntersect(damage, damage, &window->clipList);
            DamageDamageRegion(&window->drawable, damage);
        }
        screen_priv->flush(window);
        if (decision == M8_PRESENT_SKIP)
            present_vblank_scrap(vblank); /* now fenced: idle + drop pixmap, CompleteModeSkip */
        else
            present_pixmap_idle(vblank->pixmap, vblank->window, vblank->serial, vblank->idle_fence);
        present_execute_post(vblank, ust, crtc_msc);
        return;
    }

    if (present_execute_wait(vblank, crtc_msc))
        return;""")
    # An outstanding GPU request may survive CRTC removal. Do not dereference
    # the old CRTC when re-executing a fence-completed copy.
    s = once(s, """    if (vblank->crtc)
        (void) present_get_ust_msc(vblank->screen, vblank->crtc, &ust, &crtc_msc);""",
             """    if (vblank->gpu_copy_pending && (!vblank->crtc ||
        !RRCrtcExists(vblank->screen, vblank->crtc))) {
        present_window_priv_ptr win_priv = present_window_priv(vblank->window);
        crtc_msc = win_priv ? win_priv->msc : vblank->target_msc;
        ust = GetTimeInMicros();
    } else if (vblank->crtc)
        (void) present_get_ust_msc(vblank->screen, vblank->crtc, &ust, &crtc_msc);""")
    s = once(s, """    if (vblank && vblank->crtc) {
        screen_priv=present_screen_priv(vblank->crtc->pScreen);
    }""", """    if (!vblank->gpu_copy_pending && vblank->crtc) {
        screen_priv=present_screen_priv(vblank->crtc->pScreen);
    }""")
    a = s.index("/* lorie: called when the renderer notifies")
    b = s.index("\nstatic void\npresent_flip_idle", a)
    s = s[:a] + """/* X server thread only. Restart traversal after each completion: a
 * signalled idle fence can execute callbacks and mutate Present lists.
 * Ignore reentrant scans, not the enclosing work item. */
void
lorieRecheckGpuCopies(void)
{
    static Bool scanning;
    if (scanning)
        return;
    scanning = TRUE;
    if (present_exec_queue.next) {
        for (unsigned pass = 0; pass < M8_PRESENT_RECHECK_LIMIT; ++pass) {
            present_vblank_ptr vblank, ready = NULL;
            xorg_list_for_each_entry(vblank, &present_exec_queue, event_queue) {
                if (vblank->gpu_copy_pending && lorieGpuCopyIsDone(vblank->gpu_copy_serial) &&
                    (!ready || vblank->gpu_copy_serial < ready->gpu_copy_serial))
                    ready = vblank;
            }
            if (!ready)
                break;
            present_re_execute(ready);
        }
    }
    m8PresentReapOrphanIdle();
    scanning = FALSE;
}
""" + s[b:]
    # Queued GPU work has no driver vblank timer. Window destruction removes
    # it from the exec list without trying to abort a nonexistent timer.
    at = s.index("static void\npresent_scmd_abort_vblank(")
    end = s.index("\nstatic void\npresent_scmd_flip_destroy(", at)
    q = s[at:end]
    q = once(q, "    if (crtc == NULL)", """    xorg_list_for_each_entry(vblank, &present_exec_queue, event_queue) {
        if (vblank->event_id == event_id && vblank->gpu_copy_pending) {
            xorg_list_del(&vblank->event_queue);
            vblank->queued = FALSE;
            return;
        }
    }

    if (crtc == NULL)""")
    s = s[:at] + q + s[end:]
    # Scrap is a logical cancellation. Do not release the client's source
    # while the peer may still sample it, even if a later request overwrites it.
    a = v.index("    /* A discarded Present request must not retire an unfenced copy.")
    b = v.index("\n    present_pixmap_idle(", a)
    v = v[:a] + """    if (vblank->gpu_copy_pending) {
        vblank->gpu_copy_cancelled = TRUE;
        return;
    }
""" + v[b:]
    # A window-destroyed request cannot be re-executed. Reuse its allocation
    # as an orphan fence node (no pointer to destroyed X objects retained).
    v = once(v, '#include "present_priv.h"', """#include "present_priv.h"

/* Process-lifetime queue: resetting the Present extension or losing a
 * screen is not evidence that the renderer has fenced outstanding reads.
 * Nodes are existing vblank allocations stripped of all X object pointers
 * other than the owned idle-fence wrapper (which observes SyncFence death). */
static struct xorg_list m8_orphan_idle = { &m8_orphan_idle, &m8_orphan_idle };

void
m8PresentReapOrphanIdle(void)
{
    for (unsigned pass = 0; pass < M8_PRESENT_RECHECK_LIMIT; ++pass) {
        present_vblank_ptr node, ready = NULL;
        xorg_list_for_each_entry(node, &m8_orphan_idle, event_queue) {
            if (lorieGpuCopyIsDone(node->gpu_copy_serial)) {
                ready = node;
                break;
            }
        }
        if (!ready)
            return;
        xorg_list_del(&ready->event_queue);
        present_fence_set_triggered(ready->idle_fence);
        present_fence_destroy(ready->idle_fence);
        free(ready);
        /* Restart: signalling a fence can execute callbacks. */
    }
}""")
    a = v.index("    /* Destroying a vblank does not prove GPU completion;")
    b = v.index("\n    /* Remove vblank from window and screen lists */", a)
    v = v[:a] + """    M8PresentIdleDisposition idle = m8_present_destroy_idle(vblank->gpu_copy_pending,
        vblank->gpu_copy_pending && lorieGpuCopyIsDone(vblank->gpu_copy_serial),
        vblank->idle_fence != NULL);
    present_fence_ptr idle_fence = vblank->idle_fence;
    uint64_t gpu_serial = vblank->gpu_copy_serial;
    vblank->gpu_copy_pending = FALSE;
    vblank->idle_fence = NULL;
""" + v[b:]
    v = once(v, """    if (vblank->idle_fence)
        present_fence_destroy(vblank->idle_fence);

    if (vblank->notifies)
        present_destroy_notifies(vblank->notifies, vblank->num_notifies);

    free(vblank);""", """    if (vblank->notifies)
        present_destroy_notifies(vblank->notifies, vblank->num_notifies);

    if (idle == M8_PRESENT_IDLE_RETAIN) {
        /* The ledger keeps source/destination LorieBuffer refs. Only the
         * idle fence wrapper survives here; no pixmap/screen/window/CRTC or
         * notification list can be used after the parent window is freed. */
        *vblank = (present_vblank_rec) { 0 };
        vblank->gpu_copy_serial = gpu_serial;
        vblank->idle_fence = idle_fence;
        xorg_list_append(&vblank->event_queue, &m8_orphan_idle);
        return;
    }
    if (idle == M8_PRESENT_IDLE_SIGNAL)
        present_fence_set_triggered(idle_fence); /* no IdleNotify for destroyed window */
    present_fence_destroy(idle_fence);
    free(vblank);""")
    o = output.decode()
    o = once(o, "    PixmapPtr root = pScreenPtr && pScreenPtr->root ? pScreenPtr->GetWindowPixmap(pScreenPtr->root) : NULL;",
             "    PixmapPtr root;")
    o = once(o, "    m8LorieCollectGpuCopies();\n    loriePerformVblanks();",
             """    m8LorieCollectGpuCopies();
    lorieRecheckGpuCopies();
    loriePerformVblanks();
    // Fence callbacks and queued vblanks may replace the screen pixmap.
    root = pScreenPtr && pScreenPtr->root ? pScreenPtr->GetWindowPixmap(pScreenPtr->root) : NULL;""")
    o = once(o, "    m8LorieCollectGpuCopies(); // also collect when a Present vblank was destroyed",
             """    m8LorieCollectGpuCopies();
    lorieRecheckGpuCopies(); // recover a lost completion notification, including detached fences""")
    o = once(o, """                              uint64_t *out_serial) {
    LorieBuffer *srcBuffer, *dstBuffer;""",
             """                              uint64_t *out_serial, uint64_t *out_dst_id) {
    LorieBuffer *srcBuffer, *dstBuffer;""")
    o = once(o, """    if (out_serial) *out_serial = 0;
    if (!out_serial || !pixmap""", """    if (out_serial) *out_serial = 0;
    if (out_dst_id) *out_dst_id = 0;
    if (!out_serial || !out_dst_id || !pixmap""")
    o = once(o, "    *out_serial = nextSerial;\n    gpuCopyAttempts++;",
             "    *out_serial = nextSerial;\n    *out_dst_id = dstDesc->id;\n    gpuCopyAttempts++;")
    o = once(o, """void lorieGpuCopyAck(uint64_t serial) {
    // Legacy Present call sites still need cancellation/idle reconciliation.
    // They can request collection, but cannot release a particular record.
    if (serial) m8LorieCollectGpuCopies();
}""", """Bool m8LorieGpuCopyDestinationMatches(PixmapPtr dst, uint64_t buffer_id) {
    LoriePixmapPriv* priv = LORIE_PIXMAP_PRIV_FROM_PIXMAP(dst);
    const LorieBuffer_Desc* desc = priv && priv->buffer ? LorieBuffer_description(priv->buffer) : NULL;
    return buffer_id && desc && desc->id == buffer_id;
}""")
    assert "lorieGpuCopyAck" not in e+v+s+h+o and "gpuCopyStalled" not in e+s
    assert "queue_vblank" not in e[e.index("if (lorieTryScheduleGpuCopy"):e.index("present_copy_region",e.index("if (lorieTryScheduleGpuCopy"))]
    assert s.index("if (decision == M8_PRESENT_WAIT)") < s.index("if (decision == M8_PRESENT_SKIP)")
    assert v.index("if (vblank->gpu_copy_pending) {") < v.index("present_pixmap_idle(")
    assert "m8_present_destroy_idle" in v and "*vblank = (present_vblank_rec) { 0 };" in v
    new = dict(zip(("present_execute.c","present_vblank.c","present_scmd.c","present_priv.h"),(e,v,s,h)))
    # Regenerate only these hunks against the exact pinned submodule base.
    # Zero context avoids introducing whitespace-only context lines into a
    # tracked patch file. Exact input hashes + actual roundtrip apply are mandatory.
    replacements = {}
    for name in new:
        path = "./present/" + name
        diff = "".join(difflib.unified_diff(base[name].decode().splitlines(keepends=True),
                    new[name].splitlines(keepends=True), fromfile=path, tofile=path, n=0))
        if not diff:
            raise ValueError("no rewritten patch: " + name)
        replacements["present/"+name] = diff
    roundtrip = apply_present(base, "".join(replacements[name] for name,_ in original if name in selected))
    if roundtrip != new:
        raise ValueError("regenerated Present patch roundtrip drift")
    return "".join(replacements.get(name,old) for name,old in original), o

def main():
    if len(sys.argv) != 4:
        print("usage: patch-m8-lorie-present-completion-candidate.py XSERVER_PATCH INITOUTPUT_C PRESENT_DIR", file=sys.stderr)
        return 2
    patch, output, present = map(Path, sys.argv[1:])
    try:
        raw = patch.read_bytes(), output.read_bytes(), {k:(present/k).read_bytes() for k in PINS}
        updated_patch, updated_output = migrate(*raw)
        for i in range(2):
            probe = list(raw); probe[i] += b"\n"
            try: check(*probe)
            except ValueError: pass
            else: raise AssertionError("prior source drift accepted")
        for name in PINS:
            probe = dict(raw[2]); probe[name] += b"\n"
            try: check(raw[0],raw[1],probe)
            except ValueError: pass
            else: raise AssertionError("Xorg source drift accepted")
        patch.write_text(updated_patch)
        output.write_text(updated_output)
    except (AssertionError, OSError, ValueError) as exc:
        print("STOP:", exc, file=sys.stderr)
        return 1
    for gate in ("M8_PRESENT_FENCE_ONLY_COMPLETION_SOURCE", "M8_PRESENT_NO_TIMER_REQUEUE_SOURCE",
                 "M8_PRESENT_SUPERSESSION_DEFERRED_IDLE_SOURCE", "M8_PRESENT_DETACHED_IDLE_FENCE_SOURCE",
                 "M8_PRESENT_DESTINATION_REVALIDATION_SOURCE", "M8_PRESENT_PATCH_ROUNDTRIP_SOURCE",
                 "M8_PRESENT_SOURCE_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_PRESENT_IDLE_RUNTIME_VERIFIED=false")
    print("M8_GPU_PRODUCER_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
