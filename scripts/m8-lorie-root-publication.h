#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

// Server-thread-owned bookkeeping; the peer sees only the atomic root ID.
// A published generation is irreversible even after an interrupted send.
typedef struct {
    uintptr_t generation;
    void* buffer;
    uint64_t id;
    bool pixmap_retired;
} M8RootPublication;
typedef void (*M8RootRetain)(void*);
static inline bool m8_root_claim(M8RootPublication* root, uintptr_t generation) {
    if (!root || !generation || root->generation) return false;
    root->generation = generation;
    return true;
}
static inline uint64_t m8_root_id(const uint64_t* id) {
    return __atomic_load_n(id, __ATOMIC_ACQUIRE);
}
static inline bool m8_root_mark_retired(M8RootPublication* root, const void* buffer) {
    if (!buffer || root->buffer != buffer) return false;
    root->pixmap_retired = true;
    return true;
}
// Called only under the exact shared peer mutex, after draining GPU copies
// and transferring the new buffer to this generation. A live root reference
// cannot be dropped until the atomic root ID is changed, under that mutex.
static inline bool m8_root_replace(M8RootPublication* root, uintptr_t generation,
                                   void* buffer, uint64_t id, uint64_t* shared_id,
                                   M8RootRetain retain, M8RootPublication* old) {
    if (!root || !generation || root->generation != generation || !shared_id ||
        !old || old == root || (buffer != NULL) != (id != 0) ||
        (buffer && !retain) || m8_root_id(shared_id) != root->id ||
        (buffer && buffer == root->buffer && (id != root->id || root->pixmap_retired)) ||
        (buffer && buffer != root->buffer && id == root->id)) return false;
    *old = (M8RootPublication){0, NULL, 0, false};
    if (buffer == root->buffer) return true;
    if (buffer) retain(buffer);
    *old = *root;
    root->buffer = buffer;
    root->id = id;
    root->pixmap_retired = false;
    __atomic_store_n(shared_id, id, __ATOMIC_RELEASE);
    return true;
}
static inline void m8_root_request(volatile uint8_t* request) {
    __atomic_store_n(request, 1, __ATOMIC_RELEASE);
}
static inline bool m8_root_requested(const volatile uint8_t* request) {
    return __atomic_load_n(request, __ATOMIC_ACQUIRE) != 0;
}
// Renderer may consume a request only after rechecking its exact root ID
// under the peer mutex. A missing or stale root cannot consume it.
static inline bool m8_root_consume(const uint64_t* shared_id, uint64_t snapshot,
                                   volatile uint8_t* request) {
    if (!snapshot || m8_root_id(shared_id) != snapshot) return false;
    (void)__atomic_exchange_n(request, 0, __ATOMIC_ACQ_REL);
    return true;
}
static inline bool m8_root_offload_allowed(bool source_imported, bool destination_imported,
                                           bool source_borrowed, bool destination_borrowed) {
    // Separate protocol IDs do not establish distinct physical backing.
    return !source_imported && !destination_imported && !source_borrowed && !destination_borrowed;
}
