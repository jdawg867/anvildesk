#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Called by the single X server producer. Peer counters are snapshots,
// not an authorization to reuse a buffer or retire a connection.
static inline bool m8_producer_slot(uint32_t read, uint32_t write, uint32_t capacity,
                                    uint64_t last, uint64_t completed, uint64_t* next) {
    if (!next) return false;
    *next = 0;
    if (!capacity || write - read >= capacity || last == UINT64_MAX || completed > last)
        return false;
    *next = last + 1;
    return true;
}
static inline bool m8_producer_geometry(int32_t sw, int32_t sh, int32_t ss,
                                        int32_t dw, int32_t dh, int32_t ds,
                                        uint64_t src, uint64_t dst, int32_t dx, int32_t dy) {
    return sw > 0 && sh > 0 && ss >= sw && dw > 0 && dh > 0 && ds >= dw &&
           src && dst && src != dst &&
           dx >= INT16_MIN && dx <= INT16_MAX && dy >= INT16_MIN && dy <= INT16_MAX;
}
static inline bool m8_producer_rect(int32_t x1, int32_t y1, int32_t x2, int32_t y2,
                                    int32_t dx, int32_t dy,
                                    int32_t sw, int32_t sh, int32_t dw, int32_t dh) {
    if (sw <= 0 || sh <= 0 || dw <= 0 || dh <= 0 ||
        x1 < 0 || y1 < 0 || x2 <= x1 || y2 <= y1 || x2 > sw || y2 > sh)
        return false;
    return (int64_t)x1 + dx >= 0 && (int64_t)y1 + dy >= 0 &&
           (int64_t)x2 + dx <= dw && (int64_t)y2 + dy <= dh;
}
static inline bool m8_producer_cursor(uint32_t w, uint32_t h, uint32_t x, uint32_t y,
                                      size_t capacity) {
    return w && h && w <= 512 && h <= 512 && x < w && y < h &&
           (size_t)w <= capacity / h;
}
static inline bool m8_producer_completed(uint64_t serial, uint64_t last, uint64_t completed) {
    return serial && serial <= completed && completed <= last;
}
