#!/usr/bin/env python3
"""M8-10C3C3C1: X-side admission and wire geometry, not GPU retirement."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "d8787ad591e7f9c17ab1d984cbc6d08674350cb7c693a3d7acb806082cb1e0c5",
    "920cc3a93213671e9ebec894b04040891314df206a38e4c67bb5b2267fdafb92",
    "e8bb04f2c297f0185e415ffbc8ba69a01a5e004c4ad80193ee2ce51df45d6a81",
    "7fb260f0de0f8744c88c98c1d206c62fdcee4bbaa8a37397d07518a50e9b97ae",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("producer source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("pinned producer source drift")
    c, o, h, p = (x.decode() for x in raw)
    a = c.index("void lorieRegisterBuffer(LorieBuffer* buffer) {")
    b = c.index("\nvoid lorieUnregisterBuffer", a)
    c = c[:a] + """bool m8LorieRegisterBufferChecked(LorieBuffer* buffer) {
    if (!buffer) return false;
    const auto ticket = m8ServerConnection.activeTicket();
    const auto* desc = LorieBuffer_description(buffer);
    if (!desc) return false;
    lorieEvent e = { .type = EVENT_ADD_BUFFER };
    return m8ServerConnection.registerBuffer(ticket, desc->id, [&](int fd, int64_t deadline) {
        return m8_lorie_send_exact(fd, &e, sizeof(e), deadline) &&
               m8LorieBuffer_sendStrict(buffer, fd, deadline);
    });
}

void lorieRegisterBuffer(LorieBuffer* buffer) {
    (void)m8LorieRegisterBufferChecked(buffer);
}
""" + c[b:]
    h = once(h, "void lorieRegisterBuffer(LorieBuffer* buffer);",
             "void lorieRegisterBuffer(LorieBuffer* buffer);\nbool m8LorieRegisterBufferChecked(LorieBuffer* buffer);")
    o = once(o, '#include "lorie.h"', '#include "lorie.h"\n#include "m8-lorie-producer-geometry.h"')
    o = once(o, "return pvfb->state->surfaceAvailable;", "return pvfb->state && pvfb->state->surfaceAvailable;")
    a = o.index("static void lorieSetCursor(")
    b = o.index("    lorie_mutex_lock(&pvfb->state->cursor.lock", a)
    o = o[:a] + """static bool m8CursorBitsValid(CursorBitsPtr bits) {
    return bits && (bits->argb || (bits->source && bits->mask)) &&
           m8_producer_cursor(bits->width, bits->height, bits->xhot, bits->yhot,
                              sizeof(pvfb->state->cursor.bits) / sizeof(uint32_t));
}

static void lorieSetCursor(DeviceIntPtr pDev, unused ScreenPtr pScr, CursorPtr pCurs, int x0, int y0) {
    if (!pvfb->state || !lorieCursorFromMouse(pDev))
        return;

    CursorBitsPtr bits = pCurs ? pCurs->bits : NULL;
    if (pCurs && !m8CursorBitsValid(bits)) {
        pCurs = rootCursor;
        bits = pCurs ? pCurs->bits : NULL;
    }
    // Validate and copy metadata from the same object, including fallback.
    if (!m8CursorBitsValid(bits))
        bits = NULL;

""" + o[b:]
    a = o.index("Bool lorieTryScheduleGpuCopy(")
    b = o.index("\nvoid lorieGpuCopyAck(", a)
    part = o[a:b]
    part = once(part, "int16_t x_off, int16_t y_off,", "int32_t x_off, int32_t y_off,")
    part = once(part, "    uint32_t writeIndex, readIndex;",
                """    uint32_t writeIndex, readIndex;
    uint64_t nextSerial, completed;

    if (out_serial) *out_serial = 0;
    if (out_dst_buffer) *out_dst_buffer = NULL;
    if (!out_serial || !out_dst_buffer || !pixmap || !dst || pixmap == dst ||
        !pvfb->state || !pScreenPtr || x_off < INT16_MIN || x_off > INT16_MAX ||
        y_off < INT16_MIN || y_off > INT16_MAX) {
        gpuCopyAttempts++;
        return FALSE;
    }""")
    # Reject a full or invalid ring before converting or registering either buffer.
    marker = "    if (!(srcBuffer = lorieEnsureGpuSampleable"
    at = part.index(marker)
    part = part[:at] + """    writeIndex = __atomic_load_n(&pvfb->state->gpuCopyQueue.writeIndex, __ATOMIC_RELAXED);
    readIndex = __atomic_load_n(&pvfb->state->gpuCopyQueue.readIndex, __ATOMIC_ACQUIRE);
    completed = __atomic_load_n(&pvfb->state->gpuCopyQueue.completedSerial, __ATOMIC_ACQUIRE);
    if (!m8_producer_slot(readIndex, writeIndex, LORIE_GPU_COPY_QUEUE_CAPACITY,
                          pvfb->gpuCopySerialCounter, completed, &nextSerial)) {
        gpuCopyAttempts++;
        return FALSE;
    }

""" + part[at:]
    start = part.index("    priv = LORIE_PIXMAP_PRIV_FROM_PIXMAP(pixmap);")
    end = part.index("    desc = LorieBuffer_description(srcBuffer);", start)
    flush = part[start:end]
    part = part[:start] + part[end:]
    part = once(part, "    dstDesc = LorieBuffer_description(dstBuffer);",
                """    dstDesc = LorieBuffer_description(dstBuffer);
    if (!desc || !dstDesc ||
        !m8_producer_geometry(desc->width, desc->height, desc->stride,
                              dstDesc->width, dstDesc->height, dstDesc->stride,
                              desc->id, dstDesc->id, x_off, y_off)) {
        gpuCopyAttempts++;
        return FALSE;
    }""")
    part = once(part, "        fullBox = (BoxRec)", """        if (pixmap->drawable.width > INT16_MAX || pixmap->drawable.height > INT16_MAX) {
            gpuCopyAttempts++;
            return FALSE;
        }
        fullBox = (BoxRec)""")
    part = once(part, "    if (numRects <= 0 || numRects > LORIE_GPU_COPY_MAX_RECTS)",
                "    if (!box || numRects <= 0 || numRects > LORIE_GPU_COPY_MAX_RECTS)")
    start = part.index("    writeIndex = pvfb->state->gpuCopyQueue.writeIndex;")
    end = part.index("    // Extra reference:", start)
    part = part[:start] + """    for (i = 0; i < numRects; ++i) {
        if (!m8_producer_rect(box[i].x1, box[i].y1, box[i].x2, box[i].y2,
                              x_off, y_off, desc->width, desc->height,
                              dstDesc->width, dstDesc->height)) {
            gpuCopyAttempts++;
            return FALSE;
        }
    }

""" + flush + """
    // The serialized server slot reports local transfer failure. Successful
    // transfer is not proof of peer import or generation-safe GPU retirement.
    if (!m8LorieRegisterBufferChecked(srcBuffer) || !m8LorieRegisterBufferChecked(dstBuffer) ||
        !lorieConnectionAlive() || !lorieRendererAvailable()) {
        gpuCopyAttempts++;
        return FALSE;
    }
""" + part[end:]
    part = once(part, "        lorieRegisterBuffer(dstBuffer);\n", "")
    part = once(part, "entry->serial = ++pvfb->gpuCopySerialCounter;",
                "entry->serial = nextSerial;\n    pvfb->gpuCopySerialCounter = nextSerial;")
    part = once(part, "entry->xOff = x_off;\n    entry->yOff = y_off;",
                "entry->xOff = (int16_t)x_off;\n    entry->yOff = (int16_t)y_off;")
    part = once(part, "*out_serial = entry->serial;", "*out_serial = nextSerial;")
    part = once(part, "return __atomic_load_n(&pvfb->state->gpuCopyQueue.completedSerial, __ATOMIC_ACQUIRE) >= serial;",
                """if (!pvfb->state) return FALSE;
    return m8_producer_completed(serial, pvfb->gpuCopySerialCounter,
        __atomic_load_n(&pvfb->state->gpuCopyQueue.completedSerial, __ATOMIC_ACQUIRE));""")
    o = o[:a] + part + o[b:]
    for axis in ("X", "Y"):
        lower = axis.lower()
        p = once(p, f"+    int16_t                     gpuCopy{axis}Off = (int16_t) (vblank->{lower}_off + window->drawable.{lower} - gpuCopyDst->screen_{lower});",
                 f"+    int32_t                     gpuCopy{axis}Off = gpuCopyDst ? (int32_t)vblank->{lower}_off + window->drawable.{lower} - gpuCopyDst->screen_{lower} : 0;")
    p = once(p, "+extern Bool lorieTryScheduleGpuCopy(PixmapPtr pixmap, PixmapPtr dst, RegionPtr update, int16_t x_off, int16_t y_off,",
             "+extern Bool lorieTryScheduleGpuCopy(PixmapPtr pixmap, PixmapPtr dst, RegionPtr update, int32_t x_off, int32_t y_off,")
    assert part.index("m8_producer_slot(") < part.index("lorieEnsureGpuSampleable(")
    assert part.index("m8_producer_rect(") < part.index("m8LorieRegisterBufferChecked(srcBuffer)")
    assert part.index("m8LorieRegisterBufferChecked(dstBuffer)") < part.index("LorieBuffer_acquire(srcBuffer)")
    assert part.index("entry->serial = nextSerial") < part.index("__ATOMIC_RELEASE")
    assert "*out_serial = entry->serial" not in part
    assert "bits = pCurs ? pCurs->bits : NULL;" in o
    assert p.count("\n") == raw[3].count(b"\n")
    return c, o, h, p

def main():
    if len(sys.argv) != 5: return 2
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
    for gate in ("M8_PRODUCER_RING_ADMISSION_SOURCE", "M8_PRODUCER_WIRE_GEOMETRY_SOURCE",
                 "M8_PRODUCER_CHECKED_REGISTRATION_SOURCE", "M8_PRODUCER_CURSOR_FALLBACK_SOURCE",
                 "M8_PRODUCER_GEOMETRY_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_GPU_PRODUCER_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
