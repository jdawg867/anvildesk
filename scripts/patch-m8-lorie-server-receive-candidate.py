#!/usr/bin/env python3
"""M8-10C3C3A: pinned X server input framing; no runtime enablement."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "d4393c4e1b05e3d011d791d88ca9035a074e54d3ed1d189a5e7292bd19a5543b",
    "2b58eca0790d82e473d9b1fb84cffeefb29b929ea7d915926b0c48664844c7b6",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("server receive source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("pinned server input source drift")
    c, o = (x.decode() for x in raw)
    c = once(c, "#include <cerrno>\n", '#include <cerrno>\n#include "m8-lorie-server-receive.h"\n')
    c = once(c, """    auto *e = (lorieEvent*) closure;
    double x = max(min((float) e->touch.x, pScreenPtr->width), 0);""",
             """    auto *e = (lorieEvent*) closure;
    if (!lorieTouch || !pScreenPtr || pScreenPtr->width <= 0 || pScreenPtr->height <= 0) {
        free(e); return TRUE;
    }
    double x = max(min((float) e->touch.x, pScreenPtr->width), 0);""")
    c = once(c, """void handleLorieEvents(int fd, __unused int ready, __unused void *ignored) {
    ValuatorMask mask;
    lorieEvent e = {0};
    valuator_mask_zero(&mask);

    if (ready & X_NOTIFY_ERROR) {
        LorieBuffer* buf;
        InputThreadUnregisterDev(fd);
        close(fd);
        conn_fd = -1;
        lorieEnableClipboardSync(FALSE);
        while ((buf = LorieBufferList_first(&registeredBuffers)))
            LorieBuffer_removeFromList(buf);
        return;
    }

    again:
    if (read(fd, &e, sizeof(e)) == sizeof(e)) {
        switch(e.type) {""", """// Reuse upstream input-thread error retirement; never dispatch a partial
// frame or use the global descriptor for its variable-length payload.
// Full server connection-generation ownership is a separate checkpoint.
static void m8ServerRejectFrame(int fd) {
    if (conn_fd != fd) return;
    LorieBuffer* buf;
    InputThreadUnregisterDev(fd);
    (void)shutdown(fd, SHUT_RDWR);
    close(fd);
    conn_fd = -1;
    lorieEnableClipboardSync(FALSE);
    while ((buf = LorieBufferList_first(&registeredBuffers)))
        LorieBuffer_removeFromList(buf);
}

void handleLorieEvents(int fd, __unused int ready, __unused void *ignored) {
    if (conn_fd != fd) return;
    if (ready & X_NOTIFY_ERROR) return m8ServerRejectFrame(fd);
    const int64_t deadline = m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS);
    // A finite batch limits input-thread monopolization; the registered
    // readable descriptor remains eligible for the next notification.
    for (unsigned frame = 0; frame < anvildesk_m8::kServerMaxFramesPerCallback; ++frame) {
        if (conn_fd != fd) return;
        ValuatorMask mask;
        lorieEvent e = {0};
        valuator_mask_zero(&mask);
        if (!m8_lorie_read_exact(fd, &e, sizeof(e), deadline) || conn_fd != fd)
            return m8ServerRejectFrame(fd);
        switch(e.type) {""")
    c = once(c, """                auto *copy = (lorieEvent*) calloc(1, sizeof(lorieEvent) + e.screenSize.name_size + 1);
                memcpy(copy, &e, sizeof(e));
                copy->screenSize.name = copy->screenSize.name_size ? (char*) (copy + 1) : nullptr;
                if (copy->screenSize.name_size)
                    read(fd, copy->screenSize.name, copy->screenSize.name_size);
                QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {""",
             """                if (!anvildesk_m8::serverScreenSize(e.screenSize.width, e.screenSize.height,
                                                   e.screenSize.framerate, e.screenSize.name_size))
                    return m8ServerRejectFrame(fd);
                auto* copy = anvildesk_m8::serverReadEventTail(fd, e, e.screenSize.name_size,
                    anvildesk_m8::kServerDisplayNameMax, deadline);
                if (!copy || conn_fd != fd) { free(copy); return m8ServerRejectFrame(fd); }
                copy->screenSize.name = copy->screenSize.name_size ? (char*) (copy + 1) : nullptr;
                if (!QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {""")
    c = once(c, """                    __android_log_print(ANDROID_LOG_ERROR, "tx11-request", "window changed: %d %d %s", e->screenSize.width, e->screenSize.height, e->screenSize.name);
                    lorieConfigureNotify(e->screenSize.width, e->screenSize.height, e->screenSize.framerate, e->screenSize.name_size, e->screenSize.name);
                    free(e);
                    return TRUE;
                }, nullptr, copy);""",
             """                    if (pScreenPtr) {
                        __android_log_print(ANDROID_LOG_ERROR, "tx11-request", "window changed: %d %d %s", e->screenSize.width, e->screenSize.height, e->screenSize.name ? e->screenSize.name : "");
                        lorieConfigureNotify(e->screenSize.width, e->screenSize.height, e->screenSize.framerate, e->screenSize.name_size, e->screenSize.name);
                    }
                    free(e);
                    return TRUE;
                }, nullptr, copy)) { free(copy); return m8ServerRejectFrame(fd); }""")
    c = once(c, """            case EVENT_TOUCH: {
                auto *copy = (lorieEvent*) calloc(1, sizeof(lorieEvent));
                memcpy(copy, &e, sizeof(e));
                QueueWorkProc(handleTouchEvent, nullptr, copy);""",
             """            case EVENT_TOUCH: {
                if (e.touch.type != XI_TouchBegin && e.touch.type != XI_TouchUpdate && e.touch.type != XI_TouchEnd)
                    return m8ServerRejectFrame(fd);
                auto *copy = (lorieEvent*) calloc(1, sizeof(lorieEvent));
                if (!copy) return m8ServerRejectFrame(fd);
                memcpy(copy, &e, sizeof(e));
                if (!QueueWorkProc(handleTouchEvent, nullptr, copy)) {
                    free(copy); return m8ServerRejectFrame(fd);
                }""")
    c = once(c, """            case EVENT_STYLUS: {
                static int buttons_prev = 0;""",
             """            case EVENT_STYLUS: {
                if (!anvildesk_m8::serverStylus(e.stylus.x, e.stylus.y, e.stylus.buttons, e.stylus.eraser, e.stylus.mouse))
                    return m8ServerRejectFrame(fd);
                if (!pScreenPtr) break;
                static int buttons_prev = 0;""")
    c = once(c, """            case EVENT_STYLUS_ENABLE: {
                lorieSetStylusEnabled(e.stylusEnable.enable);""",
             """            case EVENT_STYLUS_ENABLE: {
                if (e.stylusEnable.enable > 1) return m8ServerRejectFrame(fd);
                lorieSetStylusEnabled(e.stylusEnable.enable);""")
    c = once(c, """            case EVENT_MOUSE: {
                int flags;""",
             """            case EVENT_MOUSE: {
                if (!anvildesk_m8::serverMouse(e.mouse.x, e.mouse.y, e.mouse.detail, e.mouse.down, e.mouse.relative))
                    return m8ServerRejectFrame(fd);
                if (!pScreenPtr || !lorieMouse) break;
                int flags;""")
    c = once(c, """            case EVENT_UNICODE: {
                // UTF-32""",
             """            case EVENT_UNICODE: {
                if ((e.type == EVENT_KEY && !anvildesk_m8::serverKey(e.key.key, e.key.state)) ||
                    (e.type == EVENT_UNICODE && !anvildesk_m8::serverUnicode(e.unicode.code)))
                    return m8ServerRejectFrame(fd);
                // UTF-32""")
    c = once(c, """                    if (payload & 1) {
                        QueueKeyboardEvents""",
             """                    if (!lorieKeyboard) return TRUE;
                    if (payload & 1) {
                        QueueKeyboardEvents""")
    c = once(c, """            case EVENT_CLIPBOARD_ENABLE:
                lorieEnableClipboardSync(e.clipboardEnable.enable);""",
             """            case EVENT_CLIPBOARD_ENABLE:
                if (e.clipboardEnable.enable > 1) return m8ServerRejectFrame(fd);
                lorieEnableClipboardSync(e.clipboardEnable.enable);""")
    c = once(c, """                char *data = (char*) calloc(1, e.clipboardSend.count + 1);
                read(conn_fd, data, e.clipboardSend.count);
                data[e.clipboardSend.count] = 0;
                QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {""",
             """                char* data = anvildesk_m8::serverReadText(fd, e.clipboardSend.count,
                    M8_LORIE_CLIPBOARD_MAX, deadline);
                if (!data || conn_fd != fd) { free(data); return m8ServerRejectFrame(fd); }
                if (!QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {""")
    c = once(c, """                    lorieHandleClipboardData((const char*) closure);
                    return TRUE;
                }, nullptr, data);""",
             """                    lorieHandleClipboardData((const char*) closure);
                    return TRUE;
                }, nullptr, data)) { free(data); return m8ServerRejectFrame(fd); }""")
    c = once(c, """                int wakeupFd = ancil_recv_fd(fd);
                if (wakeupFd >= 0)
                    lorieSetRendererWakeupCond(wakeupFd);""",
             """                int wakeupFd = m8_lorie_recv_fd(fd, deadline);
                if (wakeupFd < 0) return m8ServerRejectFrame(fd);
                const int flags = fcntl(wakeupFd, F_GETFL);
                if (flags < 0 || (flags & O_ACCMODE) != O_RDWR ||
                    !m8LorieBuffer_fdContains(wakeupFd, 0, sizeof(pthread_cond_t)) || conn_fd != fd) {
                    close(wakeupFd); return m8ServerRejectFrame(fd);
                }
                lorieSetRendererWakeupCond(wakeupFd);""")
    c = once(c, """            case EVENT_LOCK_KEYS_STATE: {
                auto *copy = (lorieEvent*) calloc(1, sizeof(lorieEvent));
                memcpy(copy, &e, sizeof(e));
                QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {""",
             """            case EVENT_LOCK_KEYS_STATE: {
                if (e.lockKeysState.state & ~7u) return m8ServerRejectFrame(fd);
                auto *copy = (lorieEvent*) calloc(1, sizeof(lorieEvent));
                if (!copy) return m8ServerRejectFrame(fd);
                memcpy(copy, &e, sizeof(e));
                if (!QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {""")
    c = once(c, """                    lorieSyncLockKeysState(e->lockKeysState.state);
                    free(e);
                    return TRUE;
                }, nullptr, copy);""",
             """                    if (lorieKeyboard) lorieSyncLockKeysState(e->lockKeysState.state);
                    free(e);
                    return TRUE;
                }, nullptr, copy)) { free(copy); return m8ServerRejectFrame(fd); }""")
    # Scalar/no-data work items may also fail allocation; never acknowledge a
    # sync or silently dispatch half of a failed frame.
    for code in ("EVENT_KEY:", "EVENT_CLIPBOARD_ANNOUNCE:", "EVENT_GPU_COPY_DONE:", "EVENT_SYNC:"):
        start = c.index("            case " + code)
        end = c.index("                lorieWakeServer();", start)
        part = c[start:end]
        part = once(part, "                QueueWorkProc(", "                if (!QueueWorkProc(")
        suffix = part.rfind(");")
        if suffix == -1: raise ValueError("scalar work proc drift")
        part = part[:suffix] + ")) return m8ServerRejectFrame(fd);" + part[suffix+2:]
        c = c[:start] + part + c[end:]
    c = once(c, """        }

        int n;
        if (ioctl(fd, FIONREAD, &n) >= 0 && n > sizeof(e))
            goto again;
    }
}""",
             """            default:
                return m8ServerRejectFrame(fd); // unknown or wrong-direction event
        }
        int n = 0;
        if (ioctl(fd, FIONREAD, &n) < 0 || n <= 0) return;
        if (!m8_lorie_remaining_ms(deadline)) return;
    }
}""")
    o = once(o, """    int fd = (int) (intptr_t) closure;
    pthread_cond_t* newCond = mmap(NULL, sizeof(pthread_cond_t), PROT_READ|PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd); // mmap already keeps the region alive.
    if (newCond == MAP_FAILED) {""",
             """    int fd = (int) (intptr_t) closure;
    int flags = fcntl(fd, F_GETFL);
    if (flags < 0 || (flags & O_ACCMODE) != O_RDWR ||
        !m8LorieBuffer_fdContains(fd, 0, sizeof(pthread_cond_t))) {
        close(fd); return TRUE;
    }
    pthread_cond_t* newCond = mmap(NULL, sizeof(pthread_cond_t), PROT_READ|PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd); // mmap already keeps the region alive.
    if (newCond == MAP_FAILED || !newCond) {
        if (!newCond) munmap(newCond, sizeof(pthread_cond_t));""")
    o = once(o, """    QueueWorkProc(lorieSetRendererWakeupCondWorkProc, NULL, (void*) (intptr_t) fd);
    lorieWakeServer();""",
             """    if (!QueueWorkProc(lorieSetRendererWakeupCondWorkProc, NULL, (void*) (intptr_t) fd)) {
        close(fd);
        log(ERROR, "Failed to queue renderer wakeup condition");
        return;
    }
    lorieWakeServer();""")
    o = once(o, "    info = libxcvt_gen_mode_info(width, height, framerate, 0, 0);",
             "    info = libxcvt_gen_mode_info(width, height, framerate, 0, 0);\n    if (!info) return NULL;")
    o = once(o, "        RRModePtr mode = lorieCvt(width, height, framerate);",
             """        RRModePtr mode = lorieCvt(width, height, framerate);
        if (!mode) {
            log(ERROR, "Rejected unavailable display mode");
            return;
        }""")
    callback = c[c.index("void handleLorieEvents("):c.index("void lorieSendClipboardData(")]
    assert "read(fd," not in callback and "read(conn_fd," not in callback
    assert "ancil_recv_fd(" not in callback and "goto again" not in callback
    assert "m8_lorie_read_exact(fd, &e" in callback and "default:" in callback
    assert "serverReadEventTail" in callback and "serverReadText" in callback
    assert "m8LorieBuffer_fdContains" in callback and "m8LorieBuffer_fdContains" in o
    return c, o

def main():
    if len(sys.argv) != 3: return 2
    paths = list(map(Path, sys.argv[1:]))
    try:
        raw = tuple(p.read_bytes() for p in paths)
        updated = migrate(raw)
        for i in range(len(raw)):
            probe = list(raw); probe[i] += b"\n"
            try: migrate(tuple(probe))
            except ValueError: pass
            else: raise AssertionError("drift accepted")
        for p, content in zip(paths, updated): p.write_text(content)
    except (AssertionError, OSError, ValueError) as exc:
        print("STOP:", exc, file=sys.stderr); return 1
    for gate in ("M8_SERVER_EXACT_INPUT_FRAME_SOURCE", "M8_SERVER_BOUNDED_EVENT_PAYLOAD_SOURCE",
                 "M8_SERVER_INPUT_VALUE_VALIDATION_SOURCE", "M8_SERVER_WAKEUP_FD_EXTENT_SOURCE",
                 "M8_SERVER_WORK_QUEUE_FAILURE_SOURCE", "M8_SERVER_RECEIVE_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_SERVER_PROTOCOL_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
