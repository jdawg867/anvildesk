#pragma once
#include "m8-lorie-stream-receive.h"

// The custom socket handshake could block on a client-controlled socket.
// No opaque AHB import is admitted until a disposable import owner exists.
// The standard raw path requires an already shrink-sealed regular FD so
// checking its extent cannot race a later client truncate. Never add seals
// or change an incoming file description on the client's behalf.
static inline bool m8_dri3_raw_fd_allowed(int fd, uint32_t width, uint32_t height,
                                         unsigned bpp, uint32_t stride_bytes,
                                         uint32_t offset) {
#if defined(F_GET_SEALS) && defined(F_SEAL_SHRINK)
    size_t bytes = 0;
    long page = sysconf(_SC_PAGE_SIZE);
    if (fd < 0 || bpp != 32 || stride_bytes % 4 || page <= 0 || offset % (uint64_t)page ||
        width > INT32_MAX || height > INT32_MAX || stride_bytes / 4 > INT32_MAX ||
        !m8_lorie_layout_bytes((int32_t)width, (int32_t)height, (int32_t)(stride_bytes/4), &bytes))
        return false;
    int flags = fcntl(fd, F_GETFL);
    int seals = fcntl(fd, F_GET_SEALS);
    struct stat st;
    return flags >= 0 && (flags & O_ACCMODE) == O_RDWR && seals >= 0 &&
           (seals & F_SEAL_SHRINK) && fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
           st.st_size >= 0 && m8_lorie_extent_contains((uint64_t)st.st_size, offset, bytes);
#else
    (void)fd; (void)width; (void)height; (void)bpp; (void)stride_bytes; (void)offset;
    return false; // no portability fallback without a proven extent
#endif
}
