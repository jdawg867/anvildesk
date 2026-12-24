#pragma once
#include "m8-lorie-stream-receive.h"
#include <signal.h>
#include <pthread.h>

static inline bool m8_lorie_wait_writable(int fd, int64_t deadline) {
    while (true) {
        int remaining = m8_lorie_remaining_ms(deadline);
        if (!remaining) return false;
        struct pollfd p = {0, 0, 0};
        p.fd = fd; p.events = POLLOUT;
        int n = poll(&p, 1, remaining);
        if (n < 0 && errno == EINTR) continue;
        return n > 0 && (p.revents & POLLOUT) &&
            !(p.revents & (POLLERR | POLLHUP | POLLNVAL));
    }
}
static inline bool m8_lorie_send_exact(int fd, const void* data, size_t size, int64_t deadline) {
    if (fd < 0 || (size && !data) || size > (size_t)SSIZE_MAX) return false;
    const unsigned char* at = (const unsigned char*)data;
    while (size && m8_lorie_remaining_ms(deadline)) {
        ssize_t n = send(fd, at, size, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (n > 0 && (size_t)n <= size) { at += n; size -= (size_t)n; continue; }
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) &&
            m8_lorie_wait_writable(fd, deadline)) continue;
        return false;
    }
    return size == 0;
}
static inline bool m8_lorie_send_one_fd(int fd, int passed, int64_t deadline) {
    if (fd < 0 || passed < 0 || fcntl(passed, F_GETFD) < 0) return false;
    char marker = '!';
    struct iovec piece = {NULL, 0};
    piece.iov_base = &marker; piece.iov_len = 1;
    union { struct cmsghdr align; unsigned char bytes[CMSG_SPACE(sizeof(int))]; } control;
    memset(&control, 0, sizeof(control));
    struct msghdr msg;
    memset(&msg, 0, sizeof(msg));
    msg.msg_iov = &piece; msg.msg_iovlen = 1;
    msg.msg_control = control.bytes; msg.msg_controllen = sizeof(control.bytes);
    struct cmsghdr* h = CMSG_FIRSTHDR(&msg);
    h->cmsg_level = SOL_SOCKET; h->cmsg_type = SCM_RIGHTS;
    h->cmsg_len = CMSG_LEN(sizeof(int));
    memcpy(CMSG_DATA(h), &passed, sizeof(passed));
    while (m8_lorie_remaining_ms(deadline)) {
        ssize_t n = sendmsg(fd, &msg, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (n == 1) return true;
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) &&
            m8_lorie_wait_writable(fd, deadline)) continue;
        return false;
    }
    return false;
}

// Opaque Android handle send may use sendmsg without MSG_NOSIGNAL.
// Suppress only this thread's new SIGPIPE, preserving its previous mask
// and any signal already pending before the API call.
typedef int (*m8_lorie_opaque_send_fn)(void*);
static inline bool m8_lorie_opaque_send(m8_lorie_opaque_send_fn fn, void* context) {
    sigset_t only, previous, pending;
    if (!fn || sigemptyset(&only) || sigaddset(&only, SIGPIPE) ||
        pthread_sigmask(SIG_BLOCK, &only, &previous)) return false;
    if (sigpending(&pending) != 0) {
        (void)pthread_sigmask(SIG_SETMASK, &previous, NULL); return false;
    }
    int already = sigismember(&pending, SIGPIPE);
    int rc = fn(context);
    if (already == 0) {
        struct timespec zero = {0, 0};
        while (sigtimedwait(&only, NULL, &zero) < 0 && errno == EINTR) {}
    }
    return pthread_sigmask(SIG_SETMASK, &previous, NULL) == 0 && rc == 0;
}

// Zero is a sentinel in the shared graphics protocol. Reserve it and
// prevent process-local producer IDs from being reused after overflow.
static inline bool m8_lorie_next_buffer_id(uint64_t* next, uint64_t* out) {
    if (!next || !out) return false;
    uint64_t id = __atomic_load_n(next, __ATOMIC_RELAXED);
    for (;;) {
        if (!id || id == UINT64_MAX) return false;
        if (__atomic_compare_exchange_n(next, &id, id+1, false, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
            *out = id; return true;
        }
    }
}
