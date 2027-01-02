#!/usr/bin/env python3
"""M8-10C3C1: pinned inbound event/descriptor/buffer receive candidate."""
from hashlib import sha256
from pathlib import Path
import sys

PINS = (
    "d3b11fdb0ffe3478160aa215b06645efa691826c6dc9d2e9e5bab7192d09c1ec",
    "83fbff61f686b19e0f17bbe30ea8355a645145b9b4624f445a4b7ad107dff536",
    "6c77fcfc1bf192d20f7a30ab157d736cf53c9531563cb22ca59e7cc0be405175",
)
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("inbound protocol source drift: " + old[:100])
    return s.replace(old, new, 1)

def migrate(raw):
    if tuple(sha256(x).hexdigest() for x in raw) != PINS:
        raise ValueError("10C3B2B / upstream buffer pins drift")
    a, b, h = (x.decode() for x in raw)
    a = once(a, '#include "m8-renderer-connection-writer.h"',
             '#include "m8-renderer-connection-writer.h"\n#include "m8-lorie-stream-receive.h"')
    b = once(b, '#include <string.h>',
             '#include "m8-lorie-stream-receive.h"\n#include <sys/time.h>\n#include <string.h>')
    h = once(h, "#pragma once\n", "#pragma once\n#include <stdbool.h>\n#include <stdint.h>\n#include <stddef.h>\n")
    h = once(h, "void LorieBuffer_recvHandleFromUnixSocket(int socketFd, LorieBuffer* _Nullable * _Nullable outBuffer);",
             """void LorieBuffer_recvHandleFromUnixSocket(int socketFd, LorieBuffer* _Nullable * _Nullable outBuffer);
// Strict isolated candidate receiver; caller owns successful outBuffer.
bool m8LorieBuffer_recvStrict(int socketFd, int64_t deadline, LorieBuffer* _Nullable * _Nonnull outBuffer);
bool m8LorieBuffer_fdContains(int fd, uint64_t offset, size_t bytes);""")
    start = b.index("__LIBC_HIDDEN__ void LorieBuffer_recvHandleFromUnixSocket(")
    end = b.index("\n__LIBC_HIDDEN__ void LorieBuffer_attachToGL(", start)
    b = b[:start] + """__LIBC_HIDDEN__ bool m8LorieBuffer_fdContains(int fd, uint64_t offset, size_t bytes) {
    struct stat st;
    if (fd < 0 || fstat(fd, &st) != 0 || !bytes) return false;
    uint64_t extent = 0;
    if (S_ISREG(st.st_mode)) {
        if (st.st_size < 0) return false;
        extent = (uint64_t)st.st_size;
    } else if (S_ISCHR(st.st_mode)) {
        // Android's legacy ashmem can report zero through fstat.
        if (__builtin_available(android 26, *))
            extent = ASharedMemory_getSize(fd);
        if (!extent) {
            int ashmem = ioctl(fd, ASHMEM_GET_SIZE, 0);
            if (ashmem > 0) extent = (uint64_t)ashmem;
        }
    } else return false;
    return m8_lorie_extent_contains(extent, offset, bytes);
}

static bool m8_lorie_supported_format(uint32_t format) {
    return format == AHARDWAREBUFFER_FORMAT_B8G8R8A8_UNORM ||
           format == AHARDWAREBUFFER_FORMAT_R8G8B8X8_UNORM ||
           format == AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM;
}

// The NDK hardware-handle message is opaque. Preserve its wire protocol;
// limit each underlying blocking receive by the remaining frame deadline.
// This is a per-syscall timeout, not a proof of the platform call's total time.
static bool m8_lorie_recv_hardware(int fd, int64_t deadline, AHardwareBuffer** out) {
    *out = NULL;
    if (__builtin_available(android 26, *)) {
        struct timeval previous;
        socklen_t previousSize = sizeof(previous);
        int remaining = m8_lorie_remaining_ms(deadline);
        if (!remaining || getsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &previous, &previousSize) != 0 ||
            previousSize != sizeof(previous)) return false;
        struct timeval limit = { .tv_sec = remaining / 1000, .tv_usec = (remaining % 1000) * 1000 };
        if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit)) != 0) return false;
        int rc = AHardwareBuffer_recvHandleFromUnixSocket(fd, out);
        bool restored = setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &previous, sizeof(previous)) == 0;
        if (rc != 0 || !*out || !restored || !m8_lorie_remaining_ms(deadline)) {
            if (*out) AHardwareBuffer_release(*out);
            *out = NULL;
            return false;
        }
        return true;
    }
    return false;
}

__LIBC_HIDDEN__ bool m8LorieBuffer_recvStrict(int socketFd, int64_t deadline, LorieBuffer** outBuffer) {
    if (!outBuffer) return false;
    *outBuffer = NULL;
    // Same pinned native ABI as the sender, but no sender pointer, GL ID,
    // list link, refcount, fd number or mutable field is ever installed.
    LorieBuffer wire = {0};
    if (!m8_lorie_read_exact(socketFd, &wire, sizeof(wire), deadline)) return false;
    size_t size = 0;
    if ((wire.desc.type != LORIEBUFFER_FD && wire.desc.type != LORIEBUFFER_AHARDWAREBUFFER) ||
        !m8_lorie_supported_format(wire.desc.format) ||
        !m8_lorie_layout_bytes(wire.desc.width, wire.desc.height, wire.desc.stride, &size))
        return false;

    LorieBuffer* buffer = calloc(1, sizeof(*buffer));
    if (!buffer) return false;
    buffer->refcount = 1;
    buffer->fd = -1;
    buffer->desc.width = wire.desc.width;
    buffer->desc.height = wire.desc.height;
    buffer->desc.stride = wire.desc.stride;
    buffer->desc.id = wire.desc.id;
    buffer->desc.type = wire.desc.type;
    buffer->desc.format = wire.desc.format;
    xorg_list_init(&buffer->link);

    if (buffer->desc.type == LORIEBUFFER_FD) {
        long page = sysconf(_SC_PAGE_SIZE);
        if (wire.offset < 0 || page <= 0 || wire.offset % page || wire.size < size)
            goto fail;
        buffer->fd = m8_lorie_recv_fd(socketFd, deadline);
        if (buffer->fd < 0 || !m8LorieBuffer_fdContains(buffer->fd, (uint64_t)wire.offset, size))
            goto fail;
        void* data = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, buffer->fd, wire.offset);
        if (data == MAP_FAILED) goto fail;
        if (!data) { munmap(data, size); goto fail; }
        buffer->desc.data = data;
        buffer->size = size;
        buffer->offset = wire.offset;
    } else {
        if (!m8_lorie_recv_hardware(socketFd, deadline, &buffer->desc.buffer))
            goto fail;
        if (__builtin_available(android 26, *)) {
            AHardwareBuffer_Desc actual = {0};
            AHardwareBuffer_describe(buffer->desc.buffer, &actual);
            // Do not trust remote width, stride, format or layout metadata.
            if (actual.layers != 1 || actual.width != (uint32_t)buffer->desc.width ||
                actual.height != (uint32_t)buffer->desc.height ||
                actual.stride != (uint32_t)buffer->desc.stride ||
                actual.format != (uint32_t)buffer->desc.format ||
                !(actual.usage & AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE))
                goto fail;
        } else goto fail;
    }
    *outBuffer = buffer;
    return true;

fail:
    // All members below are receiver-owned, never taken from wire pointers.
    if (buffer->desc.type == LORIEBUFFER_FD) {
        if (buffer->desc.data) munmap(buffer->desc.data, buffer->size);
        if (buffer->fd >= 0) close(buffer->fd);
    }
    if (buffer->desc.buffer) {
        if (__builtin_available(android 26, *)) AHardwareBuffer_release(buffer->desc.buffer);
    }
    free(buffer);
    return false;
}

__LIBC_HIDDEN__ void LorieBuffer_recvHandleFromUnixSocket(int socketFd, LorieBuffer** outBuffer) {
    // Keep the existing ABI for any other caller but use fresh local ownership.
    LorieBuffer* received = NULL;
    (void)m8LorieBuffer_recvStrict(socketFd, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS), &received);
    if (outBuffer) *outBuffer = received;
    else if (received) LorieBuffer_release(received);
}
""" + b[end:]
    start = b.index("__LIBC_HIDDEN__ int ancil_recv_fd(int sock) {")
    # It is the last function in the pinned buffer source.
    if b[start:].rstrip().count("return ((int*) CMSG_DATA(cmsg))[0];") != 1:
        raise ValueError("ancillary receiver boundary drift")
    b = b[:start] + """__LIBC_HIDDEN__ int ancil_recv_fd(int sock) {
    return m8_lorie_recv_fd(sock, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS));
}
"""
    a = once(a, """    if (!result) (void)resource->m8Writer.revoke(fd, binding->generation);""",
             """    if (!result) {
        (void)resource->m8Writer.revoke(fd, binding->generation);
        // The binding still owns this descriptor until the callback joins.
        (void)shutdown(fd, SHUT_RDWR);
    }""")
    a = once(a, """        (void)m8Writer.revoke(fd, generation);
        log(DEBUG, "disconnected; pending external owned-worker retirement");""",
             """        (void)m8Writer.revoke(fd, generation);
        (void)shutdown(fd, SHUT_RDWR);
        log(DEBUG, "disconnected; pending external owned-worker retirement");""")
    start = a.index("    if (m8Writer.matches(fd, generation)) {\n        lorieEvent e = {0};")
    end = a.index("\n    return 1;\n}", start)
    old = a[start:end]
    switchStart = old.index("            switch(e.type) {")
    switchEnd = old.index("\n            }\n        }\n        int n;")
    eventSwitch = old[switchStart:switchEnd] + "\n            }"
    # One complete event per level-triggered looper callback, not FIONREAD
    # guessing. A fixed absolute deadline is shared by header and payload.
    eventSwitch = once(eventSwitch,
        """                    if (!e.clipboardSend.count)
                        break;
                    size_t capacity;
                    if (__builtin_add_overflow((size_t) e.clipboardSend.count, (size_t) 1, &capacity))
                        return disconnectCallback(true);""",
        """                    if (!e.clipboardSend.count) break;
                    if (e.clipboardSend.count > M8_LORIE_CLIPBOARD_MAX)
                        return disconnectCallback(true);
                    size_t capacity = (size_t)e.clipboardSend.count + 1;""")
    eventSwitch = once(eventSwitch,
        """                    const ssize_t received = read(fd, clipboard.get(), e.clipboardSend.count);
                    if (received < 0 || static_cast<size_t>(received) != e.clipboardSend.count)""",
        """                    if (!m8_lorie_read_exact(fd, clipboard.get(), e.clipboardSend.count, deadline) ||
                        !m8Writer.matches(fd, generation))""")
    eventSwitch = once(eventSwitch, "env->NewDirectByteBuffer(clipboard.get(), strlen(clipboard.get()))",
                       "env->NewDirectByteBuffer(clipboard.get(), (jlong)e.clipboardSend.count)")
    sectionStart = eventSwitch.index("                case EVENT_SHARED_SERVER_STATE:")
    sectionEnd = eventSwitch.index("                case EVENT_REMOVE_BUFFER:", sectionStart)
    eventSwitch = eventSwitch[:sectionStart] + """                case EVENT_SHARED_SERVER_STATE: {
                    int stateFd = m8_lorie_recv_fd(fd, deadline);
                    if (stateFd < 0) return disconnectCallback(true);
                    if (!m8LorieBuffer_fdContains(stateFd, 0, sizeof(lorie_shared_server_state))) {
                        close(stateFd);
                        return disconnectCallback(true);
                    }
                    void* mapping = mmap(nullptr, sizeof(lorie_shared_server_state), PROT_READ | PROT_WRITE, MAP_SHARED, stateFd, 0);
                    close(stateFd);
                    if (mapping == MAP_FAILED) return disconnectCallback(true);
                    if (!mapping) {
                        munmap(mapping, sizeof(lorie_shared_server_state));
                        return disconnectCallback(true);
                    }
                    if (!m8Writer.matches(fd, generation)) {
                        munmap(mapping, sizeof(lorie_shared_server_state));
                        return disconnectCallback(false);
                    }
                    renderer.setSharedState(static_cast<lorie_shared_server_state*>(mapping));
                    break;
                }
                case EVENT_ADD_BUFFER: {
                    LorieBuffer* buffer = nullptr;
                    if (!m8LorieBuffer_recvStrict(fd, deadline, &buffer) || !buffer)
                        return disconnectCallback(true);
                    if (!m8Writer.matches(fd, generation)) {
                        LorieBuffer_release(buffer);
                        return disconnectCallback(false);
                    }
                    renderer.addBuffer(buffer);
                    break;
                }
""" + eventSwitch[sectionEnd:]
    eventSwitch = eventSwitch[:-len("            }")] + """                default:
                    return disconnectCallback(true); // unknown wire event
            }"""
    # Remove the two old wrapper indentation levels.
    eventSwitch = "\n".join(line[8:] if line.startswith("        ") else line for line in eventSwitch.splitlines())
    a = a[:start] + """    if (!(events & ALOOPER_EVENT_INPUT) || !m8Writer.matches(fd, generation))
        return disconnectCallback(true);
    const int64_t deadline = m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS);
    lorieEvent e = {};
    if (!m8_lorie_read_exact(fd, &e, sizeof(e), deadline) || !m8Writer.matches(fd, generation))
        return disconnectCallback(true);
    EventLocalFrame frame(env);
    if (!frame.valid || env->ExceptionCheck()) return jniFailure();
""" + eventSwitch + a[end:]
    start = a.index("int LorieViewResources::xcallback(")
    end = a.index("bool LorieViewResources::interruptBeforeDrain()", start)
    cb = a[start:end]
    if "FIONREAD" in cb or "read(fd," in cb or "static LorieBuffer*" in cb or "ancil_recv_fd(" in cb:
        raise ValueError("legacy inbound read remains")
    if a.count(SEALED) != 1 or not a.rstrip().endswith(SEALED):
        raise ValueError("load denial drift")
    if a.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("JNI leases drift")
    return a, b, h

def reject(raw):
    try:
        migrate(raw)
    except ValueError:
        return
    raise AssertionError("inbound protocol drift accepted")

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
    for gate in ("M8_INBOUND_EVENT_FRAMING_SOURCE", "M8_INBOUND_BOUNDED_CLIPBOARD_SOURCE",
                 "M8_INBOUND_STRICT_ANCILLARY_SOURCE", "M8_INBOUND_LOCAL_BUFFER_OWNERSHIP_SOURCE",
                 "M8_INBOUND_FD_EXTENT_SOURCE", "M8_INBOUND_PROTOCOL_DRIFT_NEGATIVE_CONTROLS"):
        print(gate + "=PASS")
    print("M8_INBOUND_RUNTIME_VERIFIED=false")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
