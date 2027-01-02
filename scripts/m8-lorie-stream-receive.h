#pragma once
/* Shared by the actual C buffer receiver and C++ event callback. */
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <time.h>
#include <unistd.h>

#define M8_LORIE_EVENT_TIMEOUT_MS 3000
#define M8_LORIE_CLIPBOARD_MAX (4u * 1024u * 1024u)
#define M8_LORIE_BUFFER_MAX_BYTES (256u * 1024u * 1024u)

static inline int64_t m8_lorie_now_ms(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -1;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}
static inline int64_t m8_lorie_deadline(int timeout_ms) {
    int64_t now = m8_lorie_now_ms();
    return now < 0 || timeout_ms <= 0 || now > INT64_MAX - timeout_ms ? -1 : now + timeout_ms;
}
static inline int m8_lorie_remaining_ms(int64_t deadline) {
    int64_t now = m8_lorie_now_ms();
    if (deadline < 0 || now < 0 || deadline <= now) return 0;
    return deadline - now > INT_MAX ? INT_MAX : (int)(deadline - now);
}
static inline bool m8_lorie_wait_readable(int fd, int64_t deadline) {
    while (true) {
        int remaining = m8_lorie_remaining_ms(deadline);
        if (!remaining) return false;
        struct pollfd item;
        item.fd = fd;
        item.events = POLLIN;
        item.revents = 0;
        int result = poll(&item, 1, remaining);
        if (result < 0 && errno == EINTR) continue;
        return result > 0 && !(item.revents & POLLNVAL) &&
               (item.revents & (POLLIN | POLLERR | POLLHUP));
    }
}

/* Return one positive data chunk and optionally exactly one descriptor.
 * No other control message is allowed. Close every delivered SCM_RIGHTS fd
 * on rejection, including truncated or extra control data. recvmsg closes
 * kernel-undeliverable excess descriptors when MSG_CTRUNC is set. */
static inline ssize_t m8_lorie_recv_chunk(int fd, void* bytes, size_t size,
                                         int64_t deadline, int* received_fd) {
    if (received_fd) *received_fd = -1;
    if (fd < 0 || !bytes || !size) return -1;
    while (m8_lorie_remaining_ms(deadline)) {
        union {
            struct cmsghdr alignment;
            unsigned char bytes[CMSG_SPACE(16 * sizeof(int))];
        } control;
        memset(&control, 0, sizeof(control));
        struct iovec piece;
        piece.iov_base = bytes;
        piece.iov_len = size;
        struct msghdr msg;
        memset(&msg, 0, sizeof(msg));
        msg.msg_iov = &piece;
        msg.msg_iovlen = 1;
        msg.msg_control = control.bytes;
        msg.msg_controllen = sizeof(control.bytes);
        ssize_t nr = recvmsg(fd, &msg, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
        if (nr < 0) {
            if (errno == EINTR) continue;
            if ((errno == EAGAIN || errno == EWOULDBLOCK) &&
                m8_lorie_wait_readable(fd, deadline)) continue;
            return -1;
        }
        int kept = -1;
        unsigned count = 0;
        bool valid = nr > 0 && !(msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC));
        for (struct cmsghdr* c = CMSG_FIRSTHDR(&msg); c; c = CMSG_NXTHDR(&msg, c)) {
            size_t offset = (size_t)((unsigned char*)c - control.bytes);
            if (offset > msg.msg_controllen || c->cmsg_len < CMSG_LEN(0) ||
                c->cmsg_len > msg.msg_controllen - offset) {
                valid = false;
                break;
            }
            if (c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_RIGHTS) {
                valid = false;
                continue;
            }
            size_t length = c->cmsg_len - CMSG_LEN(0);
            if (!length || length % sizeof(int)) valid = false;
            for (size_t i = 0; i < length / sizeof(int); ++i) {
                int got;
                memcpy(&got, CMSG_DATA(c) + i * sizeof(int), sizeof(got));
                ++count;
                if (got < 0) { valid = false; continue; }
                if (received_fd && kept < 0) kept = got;
                else close(got);
            }
        }
        if (received_fd) {
            int flags = kept >= 0 ? fcntl(kept, F_GETFD) : -1;
            if (!valid || nr != 1 || count != 1 || kept < 0 ||
                flags < 0 || !(flags & FD_CLOEXEC)) {
                if (kept >= 0) close(kept);
                return -1;
            }
            *received_fd = kept;
        } else if (!valid || count != 0) {
            return -1;
        }
        return nr;
    }
    return -1;
}
static inline bool m8_lorie_read_exact(int fd, void* bytes, size_t size, int64_t deadline) {
    unsigned char* at = (unsigned char*)bytes;
    if (size && !at) return false;
    while (size) {
        ssize_t n = m8_lorie_recv_chunk(fd, at, size, deadline, NULL);
        if (n <= 0 || (size_t)n > size) return false;
        at += n;
        size -= (size_t)n;
    }
    return true;
}
static inline int m8_lorie_recv_fd(int fd, int64_t deadline) {
    char marker = 0;
    int received = -1;
    if (m8_lorie_recv_chunk(fd, &marker, 1, deadline, &received) != 1 ||
        marker != '!') {
        if (received >= 0) close(received);
        return -1;
    }
    return received;
}

/* Legacy renderer uses four bytes per pixel. Impose a conservative
 * bounded device-candidate policy before allocating or mapping anything. */
static inline bool m8_lorie_layout_bytes(int32_t width, int32_t height,
                                          int32_t stride, size_t* out) {
    if (!out) return false;
    *out = 0;
    if (width <= 0 || height <= 0 || stride < width ||
        width > 16384 || height > 16384 || stride > 32768) return false;
    uint64_t n = (uint64_t)stride * (uint64_t)height * 4;
    if (!n || n > M8_LORIE_BUFFER_MAX_BYTES || n > SIZE_MAX) return false;
    *out = (size_t)n;
    return true;
}
static inline bool m8_lorie_extent_contains(uint64_t extent, uint64_t offset, size_t bytes) {
    return bytes && offset <= extent && (uint64_t)bytes <= extent - offset;
}
