#pragma once
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <pthread.h>
#include <time.h>
#include <unistd.h>

namespace anvildesk_m8 {
inline bool queueCount(uint32_t read, uint32_t write, uint32_t capacity, uint32_t& count) {
    count = write - read; // unsigned wrap is intentional for the SPSC counters
    return capacity && count <= capacity;
}
inline bool entryHeader(uint64_t serial, uint64_t last, uint64_t src, uint64_t dst,
                        uint32_t count, uint32_t maxRects) {
    return serial > last && src && dst && src != dst && count && count <= maxRects;
}
inline bool dimensions(int32_t width, int32_t height, int32_t stride) {
    return width > 0 && height > 0 && stride >= width;
}
inline bool copyRect(int32_t x1, int32_t y1, int32_t x2, int32_t y2, int32_t dx, int32_t dy,
                     int32_t sw, int32_t sh, int32_t dw, int32_t dh) {
    if (sw <= 0 || sh <= 0 || dw <= 0 || dh <= 0 ||
        x1 < 0 || y1 < 0 || x2 <= x1 || y2 <= y1 || x2 > sw || y2 > sh) return false;
    const int64_t a = int64_t(x1) + dx, b = int64_t(y1) + dy;
    const int64_t c = int64_t(x2) + dx, d = int64_t(y2) + dy;
    return a >= 0 && b >= 0 && c <= dw && d <= dh;
}
inline bool cursorPixels(uint32_t width, uint32_t height, uint32_t hotX, uint32_t hotY,
                         size_t capacity, size_t& pixels) {
    pixels = 0;
    if (!width || !height || width > 512 || height > 512 ||
        hotX >= width || hotY >= height || size_t(width) > capacity / height) return false;
    pixels = size_t(width) * height;
    return true;
}
inline int64_t monotonicMillis() {
    timespec ts{};
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return -1;
    return int64_t(ts.tv_sec) * 1000 + ts.tv_nsec / 1000000;
}
// Never overwrite or reinitialize an opaque process-shared pthread object.
// A dead/stuck peer faults only its current mapping; owner performs retirement.
inline bool boundedSharedLock(pthread_mutex_t* mutex, unsigned maxMs) {
    const int64_t start = monotonicMillis();
    if (start < 0 || !maxMs) return false;
    for (;;) {
        const int result = pthread_mutex_trylock(mutex);
        if (!result) return true;
#ifdef EOWNERDEAD
        if (result == EOWNERDEAD) { (void)pthread_mutex_unlock(mutex); return false; }
#endif
        if (result != EBUSY) return false;
        const int64_t now = monotonicMillis();
        if (now < start || now - start >= maxMs) return false;
        timespec pause{0, 1000000};
        (void)nanosleep(&pause, nullptr);
    }
}
} // namespace anvildesk_m8
