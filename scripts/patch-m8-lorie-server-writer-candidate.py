#!/usr/bin/env python3
"""M8-10C3C3B: server stream writer, slot ownership and queued generation admission."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "59605bb4f8dbe2318e19c172b1a56adb1f424c46826235736b2265634b780653",
    "c484394e054fdb94c59a2473960506c52aad9513468c6c629860656e78e69847",
    "b440cc52690ff54edf72daa4349940060d7a7f77e6888ab288c84d4c5ff8ae17",
    "49bac055df8f6d4b666d2f66ed3697341f73008cdf57d93550d9e07918be7531",
)

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("server writer source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("pinned server writer source drift")
    c, o, b, h = (x.decode() for x in raw)
    c = once(c, '#include "m8-lorie-server-receive.h"',
             '#include "m8-lorie-server-receive.h"\n#include "m8-lorie-server-connection.h"\n#include <new>')
    c = once(c, "#include <inpututils.h>", "#include <inpututils.h>\n#include <input.h>")
    c = once(c, "__LIBC_HIDDEN__ volatile int conn_fd = -1;",
             """static anvildesk_m8::ServerConnection m8ServerConnection;
using M8ServerTicket = anvildesk_m8::ServerConnection::Ticket;""")
    c = once(c, "struct xorg_list registeredBuffers;\n", "")
    c = once(c, "    xorg_list_init(&registeredBuffers);\n", "")
    start = c.index("// Reuse upstream input-thread error retirement;")
    end = c.index("        ValuatorMask mask;", start)
    c = c[:start] + """// All work items admitted here execute on the X server thread, which
// also owns replacement publication. A queued old generation cannot
// execute against a newly published connection. Cleanup is ownership
// specific: malloc payload, received fd, or no heap object.
struct M8ServerInputWork {
    M8ServerTicket ticket;
    Bool (*run)(ClientPtr, void*);
    void* data;
    void (*discard)(void*);
};

static Bool m8RunServerInputWork(ClientPtr client, void* closure) {
    auto* work = static_cast<M8ServerInputWork*>(closure);
    if (m8ServerConnection.active(work->ticket)) (void)work->run(client, work->data);
    else if (work->discard) work->discard(work->data);
    delete work;
    return TRUE;
}

static bool m8QueueServerInputWork(M8ServerTicket ticket, Bool (*run)(ClientPtr, void*),
                                   void* data, void (*discard)(void*) = nullptr) {
    if (!m8ServerConnection.active(ticket)) return false;
    auto* work = new (std::nothrow) M8ServerInputWork{ticket, run, data, discard};
    if (!work) return false;
    if (!QueueWorkProc(m8RunServerInputWork, nullptr, work)) {
        delete work; return false;
    }
    return true; // caller transferred the payload only on success
}

static Bool m8FinishServerRetirement(__unused ClientPtr client, void* closure) {
    const auto generation = reinterpret_cast<uintptr_t>(closure);
    if (m8ServerConnection.retiring(generation)) {
        // Xorg InputReady holds input_lock while dispatching. The barrier
        // runs outside the slot mutex and after successful unregistration.
        input_lock();
        input_unlock();
        lorieEnableClipboardSync(FALSE);
        (void)m8ServerConnection.finishRetirement(generation);
    }
    return TRUE;
}

static void m8ServerRejectFrame(M8ServerTicket ticket) {
    if (!m8ServerConnection.beginRetirement(ticket)) return;
    // The upstream input callback is the sole unregistration owner.
    // Never hold the slot/writer mutex while invoking Xorg.
    if (!InputThreadUnregisterDev(ticket.fd)) {
        log(ERROR, "Input unregistration failed; retaining the interrupted slot");
        return;
    }
    if (!QueueWorkProc(m8FinishServerRetirement, nullptr, reinterpret_cast<void*>(ticket.generation))) {
        log(ERROR, "Cannot queue server retirement; retaining the interrupted slot");
        return; // no replacement or numeric-fd reuse on failed retirement
    }
    lorieWakeServer();
}

void handleLorieEvents(int fd, __unused int ready, void *cookie) {
    const M8ServerTicket ticket{fd, reinterpret_cast<uintptr_t>(cookie)};
    if (!m8ServerConnection.current(ticket)) return;
    if ((ready & X_NOTIFY_ERROR) || !m8ServerConnection.active(ticket))
        return m8ServerRejectFrame(ticket);
    const int64_t deadline = m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS);
    for (unsigned frame = 0; frame < anvildesk_m8::kServerMaxFramesPerCallback; ++frame) {
        if (!m8ServerConnection.active(ticket)) return m8ServerRejectFrame(ticket);
""" + c[end:]
    start = c.index("void handleLorieEvents(")
    end = c.index("void lorieSendClipboardData(", start)
    cb = c[start:end]
    cb = cb.replace("conn_fd != fd", "!m8ServerConnection.active(ticket)")
    cb = cb.replace("m8ServerRejectFrame(fd)", "m8ServerRejectFrame(ticket)")
    # All heap-owning queued events have the same transfer-on-success rule.
    cb = cb.replace("if (!QueueWorkProc(", "if (!m8QueueServerInputWork(ticket, ")
    cb = cb.replace("}, nullptr, copy))", "}, copy, free))")
    cb = cb.replace("handleTouchEvent, nullptr, copy))", "handleTouchEvent, copy, free))")
    cb = cb.replace("}, nullptr, data))", "}, data, free))")
    cb = cb.replace("}, nullptr, nullptr))", "}, nullptr))")
    cb = cb.replace("}, nullptr, (void*) payload))", "}, (void*) payload))")
    cb = cb.replace("}, nullptr, (void*) serial))", "}, (void*) serial))")
    cb = once(cb, """                lorieEnableClipboardSync(e.clipboardEnable.enable);
                break;""", """                if (!m8QueueServerInputWork(ticket, +[](__unused ClientPtr pClient, void* closure) -> Bool {
                    lorieEnableClipboardSync(reinterpret_cast<uintptr_t>(closure) != 0);
                    return TRUE;
                }, reinterpret_cast<void*>(static_cast<uintptr_t>(e.clipboardEnable.enable))))
                    return m8ServerRejectFrame(ticket);
                lorieWakeServer();
                break;""")
    cb = once(cb, "                lorieSetRendererWakeupCond(wakeupFd);",
              """                if (!m8QueueServerInputWork(ticket, +[](__unused ClientPtr pClient, void* closure) -> Bool {
                    lorieSetRendererWakeupCond(static_cast<int>(reinterpret_cast<intptr_t>(closure)));
                    return TRUE;
                }, reinterpret_cast<void*>(static_cast<intptr_t>(wakeupFd)), +[](void* closure) {
                    close(static_cast<int>(reinterpret_cast<intptr_t>(closure)));
                })) {
                    close(wakeupFd); return m8ServerRejectFrame(ticket);
                }
                lorieWakeServer();""")
    cb = once(cb, "                static int buttons_prev = 0;",
              """                static int buttons_prev = 0;
                static uintptr_t buttonsGeneration = 0;
                if (buttonsGeneration != ticket.generation) {
                    buttonsGeneration = ticket.generation; buttons_prev = 0;
                }""")
    assert "QueueWorkProc(" not in cb and "conn_fd" not in cb
    assert cb.count("m8QueueServerInputWork(ticket,") == 10
    c = c[:start] + cb + c[end:]
    start = c.index("void lorieSendClipboardData(")
    end = c.index("static jobject getLogcatOutput(", start)
    c = c[:start] + """static bool m8ServerSendEvent(const lorieEvent& event, const void* data = nullptr, size_t size = 0) {
    const auto ticket = m8ServerConnection.activeTicket();
    return m8ServerConnection.transmit(ticket, [&](int fd, int64_t deadline) {
        return m8_lorie_send_exact(fd, &event, sizeof(event), deadline) &&
               m8_lorie_send_exact(fd, data, size, deadline);
    });
}

void lorieSendClipboardData(const char* data) {
    if (!data) return;
    const auto ticket = m8ServerConnection.activeTicket();
    if (!ticket.generation) return;
    const size_t len = strnlen(data, M8_LORIE_CLIPBOARD_MAX + 1u);
    if (len > M8_LORIE_CLIPBOARD_MAX) {
        (void)m8ServerConnection.abort(ticket); return;
    }
    lorieEvent e = { .clipboardSend = { .t = EVENT_CLIPBOARD_SEND, .count = (uint32_t) len } };
    (void)m8ServerConnection.transmit(ticket, [&](int fd, int64_t deadline) {
        return m8_lorie_send_exact(fd, &e, sizeof(e), deadline) &&
               m8_lorie_send_exact(fd, data, len, deadline);
    });
}

void lorieSendSyncReply(uint32_t serial) {
    lorieEvent e = { .sync = { .t = EVENT_SYNC_REPLY, .serial = serial } };
    (void)m8ServerSendEvent(e);
}

void lorieRequestClipboard(void) {
    lorieEvent e = { .type = EVENT_CLIPBOARD_REQUEST };
    (void)m8ServerSendEvent(e);
}

bool lorieConnectionAlive(void) {
    return m8ServerConnection.alive();
}

void lorieSendSharedServerState(int memfd) {
    const auto ticket = m8ServerConnection.activeTicket();
    lorieEvent e = { .type = EVENT_SHARED_SERVER_STATE };
    (void)m8ServerConnection.transmit(ticket, [&](int fd, int64_t deadline) {
        int flags = fcntl(memfd, F_GETFL);
        return flags >= 0 && (flags & O_ACCMODE) == O_RDWR &&
            m8LorieBuffer_fdContains(memfd, 0, sizeof(lorie_shared_server_state)) &&
            m8_lorie_send_exact(fd, &e, sizeof(e), deadline) &&
            m8_lorie_send_one_fd(fd, memfd, deadline);
    });
}

void lorieRegisterBuffer(LorieBuffer* buffer) {
    if (!buffer) return;
    const auto ticket = m8ServerConnection.activeTicket();
    const auto* desc = LorieBuffer_description(buffer);
    if (!desc) return;
    lorieEvent e = { .type = EVENT_ADD_BUFFER };
    (void)m8ServerConnection.registerBuffer(ticket, desc->id, [&](int fd, int64_t deadline) {
        return m8_lorie_send_exact(fd, &e, sizeof(e), deadline) &&
               m8LorieBuffer_sendStrict(buffer, fd, deadline);
    });
}

void lorieUnregisterBuffer(LorieBuffer* buffer) {
    if (!buffer) return;
    const auto* desc = LorieBuffer_description(buffer);
    if (!desc) return;
    const auto ticket = m8ServerConnection.activeTicket();
    const auto wireId = static_cast<unsigned long>(desc->id);
    if (static_cast<uint64_t>(wireId) != desc->id) { (void)m8ServerConnection.abort(ticket); return; }
    lorieEvent e = { .removeBuffer = { .t = EVENT_REMOVE_BUFFER, .id = wireId } };
    (void)m8ServerConnection.unregisterBuffer(ticket, desc->id, [&](int fd, int64_t deadline) {
        return m8_lorie_send_exact(fd, &e, sizeof(e), deadline);
    });
}

extern "C" void DDXNotifyFocusChanged(void) {
    lorieEvent e = { .type = EVENT_WINDOW_FOCUS_CHANGED };
    (void)m8ServerSendEvent(e);
}

static jobject getXConnection(JNIEnv *env, __unused jobject cls) {
    int client[2] = {-1, -1};
    jclass ParcelFileDescriptorClass = env->FindClass("android/os/ParcelFileDescriptor");
    if (!ParcelFileDescriptorClass || env->ExceptionCheck()) return nullptr;
    // fromFd duplicates the native descriptor; native ownership stays
    // unambiguous even if the JNI call throws.
    jmethodID fromFd = env->GetStaticMethodID(ParcelFileDescriptorClass, "fromFd", "(I)Landroid/os/ParcelFileDescriptor;");
    if (!fromFd || env->ExceptionCheck()) return nullptr;
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, client) != 0) return nullptr;
    const int flags = fcntl(client[1], F_GETFL);
    // Only the server endpoint becomes nonblocking; the receiver's
    // platform hardware-buffer call retains its existing timeout policy.
    if (flags < 0 || fcntl(client[1], F_SETFL, flags | O_NONBLOCK) != 0) {
        close(client[0]); close(client[1]); return nullptr;
    }
    if (!QueueWorkProc(+[](__unused ClientPtr pClient, void *closure) -> Bool {
        const int fd = static_cast<int>(reinterpret_cast<intptr_t>(closure));
        const auto ticket = m8ServerConnection.publish(fd);
        if (!ticket.generation) { close(fd); return TRUE; }
        if (!InputThreadRegisterDev(fd, handleLorieEvents, reinterpret_cast<void*>(ticket.generation))) {
            if (m8ServerConnection.beginRetirement(ticket))
                (void)m8ServerConnection.finishRetirement(ticket.generation);
            return TRUE;
        }
        lorieActivityConnected();
        return TRUE;
    }, nullptr, reinterpret_cast<void*>(static_cast<intptr_t>(client[1])))) {
        close(client[0]); close(client[1]); return nullptr;
    }
    lorieWakeServer();
    jobject result = env->CallStaticObjectMethod(ParcelFileDescriptorClass, fromFd, client[0]);
    // Java owns only its duplicate. Native always releases its original;
    // the server observes EOF if duplication failed.
    close(client[0]);
    return result;
}

""" + c[end:]
    c = once(c, "    if (conn_fd != -1)\n        return;",
             "    if (m8ServerConnection.connected())\n        return;")
    c = once(c, "return conn_fd != -1;", "return m8ServerConnection.connected();")
    o = once(o, """// Queued from handleLorieEvents (input thread) to run on the main thread, i.e. the same thread that
// signals rendererCond from lorieRedraw/lorieMoveCursor - so the swap and the unmap below can never race
// a signal.""", """// The generation-checked input work now invokes this on the server thread.
// Producer-side signal/swap lifetime reconciliation remains a separate gate.""")
    o = once(o, """    if (!QueueWorkProc(lorieSetRendererWakeupCondWorkProc, NULL, (void*) (intptr_t) fd)) {
        close(fd);
        log(ERROR, "Failed to queue renderer wakeup condition");
        return;
    }
    lorieWakeServer();""", """    // Called only from the generation-checked X-server input work item.
    (void)lorieSetRendererWakeupCondWorkProc(NULL, (void*) (intptr_t) fd);""")
    b = once(b, '#include "m8-lorie-stream-receive.h"',
             '#include "m8-lorie-stream-receive.h"\n#include "m8-lorie-stream-send.h"')
    h = once(h, "void LorieBuffer_sendHandleToUnixSocket(LorieBuffer* _Nonnull buffer, int socketFd);",
             """void LorieBuffer_sendHandleToUnixSocket(LorieBuffer* _Nonnull buffer, int socketFd);
bool m8LorieBuffer_sendStrict(LorieBuffer* _Nonnull buffer, int socketFd, int64_t deadline);""")
    start = b.index("__LIBC_HIDDEN__ void LorieBuffer_sendHandleToUnixSocket(")
    end = b.index("__LIBC_HIDDEN__ bool m8LorieBuffer_fdContains(", start)
    b = b[:start] + """static bool m8_lorie_supported_format(uint32_t format);

struct M8HardwareSend { AHardwareBuffer* buffer; int fd; };
static int m8_hardware_send_call(void* arg) {
    struct M8HardwareSend* send = arg;
    if (__builtin_available(android 26, *))
        return AHardwareBuffer_sendHandleToUnixSocket(send->buffer, send->fd);
    return -ENOSYS;
}

__LIBC_HIDDEN__ bool m8LorieBuffer_sendStrict(LorieBuffer* buffer, int socketFd, int64_t deadline) {
    if (!buffer || socketFd < 0 || !buffer->desc.id ||
        !m8_lorie_supported_format(buffer->desc.format)) return false;
    size_t size = 0;
    if (!m8_lorie_layout_bytes(buffer->desc.width, buffer->desc.height, buffer->desc.stride, &size))
        return false;
    // Preserve the pinned receiver's ABI, but never serialize local
    // pointers, GL handles, list links, refcounts or numeric fd values.
    LorieBuffer wire;
    memset(&wire, 0, sizeof(wire));
    wire.desc.width = buffer->desc.width;
    wire.desc.height = buffer->desc.height;
    wire.desc.stride = buffer->desc.stride;
    wire.desc.format = buffer->desc.format;
    wire.desc.type = buffer->desc.type;
    wire.desc.id = buffer->desc.id;
    wire.fd = -1;
    if (buffer->desc.type == LORIEBUFFER_FD) {
        long page = sysconf(_SC_PAGE_SIZE);
        int flags = fcntl(buffer->fd, F_GETFL);
        if (page <= 0 || buffer->offset < 0 || buffer->offset % page || buffer->size < size ||
            flags < 0 || (flags & O_ACCMODE) != O_RDWR ||
            !m8LorieBuffer_fdContains(buffer->fd, (uint64_t)buffer->offset, size)) return false;
        wire.offset = buffer->offset;
        wire.size = size;
        return m8_lorie_send_exact(socketFd, &wire, sizeof(wire), deadline) &&
               m8_lorie_send_one_fd(socketFd, buffer->fd, deadline);
    }
    if (buffer->desc.type != LORIEBUFFER_AHARDWAREBUFFER || !buffer->desc.buffer) return false;
    if (__builtin_available(android 26, *)) {
        AHardwareBuffer_Desc actual = {0};
        AHardwareBuffer_describe(buffer->desc.buffer, &actual);
        int flags = fcntl(socketFd, F_GETFL);
        // Opaque Android API must not operate on a blocking server socket.
        if (flags < 0 || !(flags & O_NONBLOCK) || actual.layers != 1 ||
            actual.width != (uint32_t)wire.desc.width || actual.height != (uint32_t)wire.desc.height ||
            actual.stride != (uint32_t)wire.desc.stride || actual.format != (uint32_t)wire.desc.format ||
            !(actual.usage & AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE)) return false;
        if (!m8_lorie_send_exact(socketFd, &wire, sizeof(wire), deadline) ||
            !m8_lorie_remaining_ms(deadline)) return false;
        struct M8HardwareSend request = {buffer->desc.buffer, socketFd};
        return m8_lorie_opaque_send(m8_hardware_send_call, &request) &&
            m8_lorie_remaining_ms(deadline) > 0;
    }
    return false;
}

__LIBC_HIDDEN__ void LorieBuffer_sendHandleToUnixSocket(LorieBuffer* buffer, int socketFd) {
    (void)m8LorieBuffer_sendStrict(buffer, socketFd, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS));
}

""" + b[end:]
    start = b.index("__LIBC_HIDDEN__ int ancil_send_fd(")
    end = b.index("__LIBC_HIDDEN__ int ancil_recv_fd(", start)
    b = b[:start] + """__LIBC_HIDDEN__ int ancil_send_fd(int sock, int fd) {
    return m8_lorie_send_one_fd(sock, fd, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS)) ? 0 : -1;
}

""" + b[end:]
    b = once(b, "    static uint64_t id = 0;",
             """    static uint64_t nextId = 1;
    uint64_t id = 0;
    if (!m8_lorie_next_buffer_id(&nextId, &id)) {
        if (takeFd && fd >= 0) close(fd);
        if (buf) {
            if (__builtin_available(android 26, *)) AHardwareBuffer_release(buf);
        }
        return NULL;
    }""")
    b = once(b, ".id = id++", ".id = id")
    b = once(b, "    if ((wire.desc.type != LORIEBUFFER_FD && wire.desc.type != LORIEBUFFER_AHARDWAREBUFFER) ||",
             "    if (!wire.desc.id || (wire.desc.type != LORIEBUFFER_FD && wire.desc.type != LORIEBUFFER_AHARDWAREBUFFER) ||")
    c = once(c, "static Bool m8FinishServerRetirement(",
             'extern "C" void m8LorieRetireRendererWakeupCond(void);\n\nstatic Bool m8FinishServerRetirement(')
    c = once(c, "        lorieEnableClipboardSync(FALSE);\n        (void)m8ServerConnection.finishRetirement(generation);",
             """        lorieEnableClipboardSync(FALSE);
        m8LorieRetireRendererWakeupCond();
        (void)m8ServerConnection.finishRetirement(generation);""")
    c = once(c, "        const auto ticket = m8ServerConnection.publish(fd);",
             """        if (!pScreenPtr || !pScreenPtr->devPrivate) { close(fd); return TRUE; }
        const auto ticket = m8ServerConnection.publish(fd);""")
    o = once(o, "static pthread_cond_t* volatile rendererCond = &rendererCondPlaceholder;",
             """static pthread_cond_t* rendererCond = &rendererCondPlaceholder;
static pthread_mutex_t m8RendererCondLock = PTHREAD_MUTEX_INITIALIZER;

static void m8SignalRendererCond(void) {
    pthread_mutex_lock(&m8RendererCondLock);
    pthread_cond_signal(rendererCond);
    pthread_mutex_unlock(&m8RendererCondLock);
}

void m8LorieRetireRendererWakeupCond(void) {
    pthread_mutex_lock(&m8RendererCondLock);
    pthread_cond_t* old = rendererCond;
    rendererCond = &rendererCondPlaceholder;
    if (old != &rendererCondPlaceholder) (void)munmap(old, sizeof(pthread_cond_t));
    pthread_mutex_unlock(&m8RendererCondLock);
}""")
    o = once(o, """    pthread_cond_t* old = rendererCond;
    rendererCond = newCond;
    pthread_cond_signal(newCond); // in case a signal was sent to `old` right before this swap

    if (old != &rendererCondPlaceholder)
        munmap(old, sizeof(pthread_cond_t));""",
             """    pthread_mutex_lock(&m8RendererCondLock);
    pthread_cond_t* old = rendererCond;
    rendererCond = newCond;
    pthread_cond_signal(newCond);
    if (old != &rendererCondPlaceholder) (void)munmap(old, sizeof(pthread_cond_t));
    pthread_mutex_unlock(&m8RendererCondLock);""")
    # Every original producer signal is routed through one local mapping lock.
    mark = "static Bool lorieSetRendererWakeupCondWorkProc"
    pos = o.index(mark)
    if o[pos:].count("pthread_cond_signal(rendererCond);") != 4:
        raise ValueError("renderer condition signal inventory drift")
    o = o[:pos] + o[pos:].replace("pthread_cond_signal(rendererCond);", "m8SignalRendererCond();")
    assert "conn_fd" not in c and "registeredBuffers" not in c
    assert "write(conn_fd" not in c and "LorieBuffer_sendHandleToUnixSocket(buffer, conn_fd)" not in c
    assert "if (!InputThreadUnregisterDev(ticket.fd))" in c and "input_lock();\n        input_unlock();" in c
    assert "m8ServerConnection.finishRetirement(generation)" in c
    assert "m8_lorie_send_exact(socketFd, &wire" in b and "write(socketFd, buffer" not in b
    return c, o, b, h

def main():
    if len(sys.argv) != 5: return 2
    paths = list(map(Path, sys.argv[1:]))
    try:
        raw = tuple(p.read_bytes() for p in paths)
        updated = migrate(raw)
        for i in range(len(raw)):
            probe = list(raw); probe[i] += b"\n"
            try: migrate(tuple(probe))
            except ValueError: pass
            else: raise AssertionError("drift accepted")
        for p, new in zip(paths, updated): p.write_text(new)
    except (AssertionError, OSError, ValueError) as exc:
        print("STOP:", exc, file=sys.stderr); return 1
    for gate in ("M8_SERVER_SERIALIZED_FRAME_SOURCE", "M8_SERVER_STRICT_BUFFER_SEND_SOURCE",
                 "M8_SERVER_GENERATION_SLOT_SOURCE", "M8_SERVER_OWNER_RETIREMENT_SOURCE",
                 "M8_SERVER_QUEUED_GENERATION_SOURCE", "M8_SERVER_WRITER_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_SERVER_PROTOCOL_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
