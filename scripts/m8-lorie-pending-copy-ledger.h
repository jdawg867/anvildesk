#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define M8_PENDING_COPY_CAPACITY 32

// Single owner: the X server thread. No pointer into a pixmap/vblank is kept.
// A slot can outlive destruction of both pixmaps and its Present request.
typedef struct {
    uint64_t serial;
    void* src;
    void* dst;
    bool remove_src;
    bool remove_dst;
} M8PendingCopy;
typedef struct {
    uintptr_t generation;
    uint64_t last;
    uint64_t completed;
    size_t count;
    bool sealed;
    M8PendingCopy slots[M8_PENDING_COPY_CAPACITY];
} M8PendingLedger;
typedef void (*M8PendingRetain)(void*, void*);
typedef void (*M8PendingRelease)(void*, bool, void*);

static inline bool m8_pending_contains(const M8PendingLedger* ledger, const void* buffer) {
    if (!buffer) return false;
    for (size_t i = 0; i < M8_PENDING_COPY_CAPACITY; ++i) {
        const M8PendingCopy* r = &ledger->slots[i];
        if (r->serial && (r->src == buffer || r->dst == buffer)) return true;
    }
    return false;
}

static inline bool m8_pending_removed(const M8PendingLedger* ledger, const void* buffer) {
    for (size_t i = 0; i < M8_PENDING_COPY_CAPACITY; ++i) {
        const M8PendingCopy* r = &ledger->slots[i];
        if (r->serial && ((r->src == buffer && r->remove_src) ||
                          (r->dst == buffer && r->remove_dst))) return true;
    }
    return false;
}

// Bind before first sharing the mapping, even if no copy was yet queued.
static inline bool m8_pending_bind(M8PendingLedger* ledger, uintptr_t generation) {
    if (!generation || ledger->sealed ||
        (ledger->generation && ledger->generation != generation)) return false;
    ledger->generation = generation;
    return true;
}

static inline bool m8_pending_admit(const M8PendingLedger* ledger, uintptr_t generation,
                                    uint64_t serial) {
    return generation && !ledger->sealed && ledger->generation == generation &&
           ledger->count < M8_PENDING_COPY_CAPACITY && ledger->last != UINT64_MAX &&
           serial && serial == ledger->last + 1;
}

// No allocation after admission. Success transfers one retained reference
// for each exact buffer to the ledger, before shared ring publication.
static inline bool m8_pending_add(M8PendingLedger* ledger, uintptr_t generation, uint64_t serial,
                                  void* src, void* dst, M8PendingRetain retain, void* context) {
    if (!m8_pending_admit(ledger, generation, serial) || !src || !dst || src == dst || !retain ||
        m8_pending_removed(ledger, src) || m8_pending_removed(ledger, dst))
        return false;
    for (size_t i = 0; i < M8_PENDING_COPY_CAPACITY; ++i) {
        M8PendingCopy* r = &ledger->slots[i];
        if (r->serial) continue;
        retain(src, context);
        retain(dst, context);
        r->serial = serial;
        r->src = src;
        r->dst = dst;
        r->remove_src = r->remove_dst = false;
        ledger->generation = generation;
        ledger->last = serial;
        ++ledger->count;
        return true;
    }
    return false;
}

// Called before dropping a pixmap-owned reference. Actual unregister waits
// until the last ledger record referencing that exact buffer is fenced.
static inline bool m8_pending_defer_remove(M8PendingLedger* ledger, const void* buffer) {
    bool found = false;
    if (!buffer) return false;
    for (size_t i = 0; i < M8_PENDING_COPY_CAPACITY; ++i) {
        M8PendingCopy* r = &ledger->slots[i];
        if (!r->serial) continue;
        if (r->src == buffer) { r->remove_src = true; found = true; }
        if (r->dst == buffer) { r->remove_dst = true; found = true; }
    }
    return found;
}

// A completion is a fence-backed watermark from the owning mapping ONLY.
// Wrong generations, regressions, and impossible future serials release nothing.
static inline bool m8_pending_collect(M8PendingLedger* ledger, uintptr_t generation,
                                      uint64_t completed, M8PendingRelease release, void* context) {
    if (!generation || ledger->generation != generation || !release ||
        completed < ledger->completed || completed > ledger->last) return false;
    ledger->completed = completed;
    for (size_t i = 0; i < M8_PENDING_COPY_CAPACITY; ++i) {
        M8PendingCopy* r = &ledger->slots[i];
        if (!r->serial || r->serial > completed) continue;
        M8PendingCopy finished = *r;
        r->serial = 0;
        r->src = r->dst = NULL;
        r->remove_src = r->remove_dst = false;
        --ledger->count;
        release(finished.src, finished.remove_src && !m8_pending_contains(ledger, finished.src), context);
        release(finished.dst, finished.remove_dst && !m8_pending_contains(ledger, finished.dst), context);
    }
    return true;
}

static inline bool m8_pending_seal(M8PendingLedger* ledger, uintptr_t generation) {
    if (!generation || ledger->generation != generation) return false;
    ledger->sealed = true; // not a cancellation or fence
    return true;
}

static inline bool m8_pending_done(const M8PendingLedger* ledger, uint64_t serial) {
    return serial && serial <= ledger->completed && ledger->completed <= ledger->last;
}

// Until a replacement mapping is independently proven safe, keep the old
// queue sealed forever. A successor can see the old mapping only when empty,
// and must never enqueue work into it again.
static inline bool m8_pending_can_replace(const M8PendingLedger* ledger, uint32_t read,
                                           uint32_t write, uint64_t completed) {
    return !ledger->generation || (ledger->sealed && !ledger->count && read == write &&
           completed == ledger->last && ledger->completed == ledger->last);
}
