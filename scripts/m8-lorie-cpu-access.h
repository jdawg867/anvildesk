#pragma once
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

// A shared mapping's fault is sticky. No timeout is proof of peer death,
// and no code may overwrite/reinitialize a live process-shared mutex.
static inline bool m8_cpu_faulted(const volatile uint8_t* fault) {
    return fault && __atomic_load_n(fault, __ATOMIC_ACQUIRE) != 0;
}
static inline void m8_cpu_fault(volatile uint8_t* fault) {
    if (fault) __atomic_store_n(fault, 1, __ATOMIC_RELEASE);
}
static inline int64_t m8_cpu_now_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0 || ts.tv_sec < 0 ||
        (uint64_t)ts.tv_sec > (uint64_t)(INT64_MAX / 1000 - 1)) return -1;
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}
static inline bool m8_cpu_pause_until(int64_t start, unsigned budget) {
    int64_t now = m8_cpu_now_ms();
    if (start < 0 || !budget || now < start || (uint64_t)(now - start) >= budget) return false;
    struct timespec pause = {0, 1000000};
    (void)nanosleep(&pause, NULL);
    return true;
}
static inline bool m8_peer_acquire(pthread_mutex_t* mutex, volatile uint8_t* fault, unsigned budget) {
    if (!mutex || !fault || !budget || m8_cpu_faulted(fault)) return false;
    int64_t start = m8_cpu_now_ms();
    if (start < 0) { m8_cpu_fault(fault); return false; }
    do {
        if (m8_cpu_faulted(fault)) return false;
        int ret = pthread_mutex_trylock(mutex);
        if (!ret) {
            if (!m8_cpu_faulted(fault)) return true;
            (void)pthread_mutex_unlock(mutex);
            return false;
        }
#ifdef EOWNERDEAD
        if (ret == EOWNERDEAD) {
            // Robust owner-death returns ownership, not valid contents.
            m8_cpu_fault(fault);
            (void)pthread_mutex_unlock(mutex);
            return false;
        }
#endif
        if (ret != EBUSY) break;
    } while (m8_cpu_pause_until(start, budget));
    m8_cpu_fault(fault);
    return false;
}
static inline bool m8_peer_release(pthread_mutex_t* mutex, volatile uint8_t* fault) {
    if (!mutex || pthread_mutex_unlock(mutex) != 0) {
        m8_cpu_fault(fault);
        return false;
    }
    return true; // release remains necessary even on a faulted mapping
}

typedef int (*M8CpuMap)(void*, void**);
typedef int (*M8CpuUnmap)(void*);
typedef struct {
    void* buffer;
    void* data;
    pthread_mutex_t* peer;
    volatile uint8_t* fault;
    bool active;
    bool peer_owned;
    bool map_owned;
} M8CpuAccessLease;

// Only the server-thread owner calls this. On uncertain unmap/release,
// preserve evidence and ownership; do NOT advertise a reusable lease.
static inline int m8_cpu_finish(M8CpuAccessLease* lease, M8CpuUnmap unmap) {
    if (!lease || !lease->active) return EINVAL;
    lease->data = NULL;
    if (lease->map_owned) {
        int err = unmap ? unmap(lease->buffer) : EINVAL;
        if (err) { m8_cpu_fault(lease->fault); return err; }
        lease->map_owned = false;
    }
    if (lease->peer_owned) {
        if (!m8_peer_release(lease->peer, lease->fault)) return EIO;
        lease->peer_owned = false;
    }
    memset(lease, 0, sizeof(*lease));
    return 0;
}

// borrowed is external storage (not an acquired LorieBuffer mapping).
// A real successful map must have non-null data. Roll back only what
// this invocation acquired, in map-before-peer release order.
static inline int m8_cpu_begin(M8CpuAccessLease* lease, void* buffer, void* borrowed,
                              pthread_mutex_t* peer, volatile uint8_t* fault, unsigned budget,
                              M8CpuMap map, M8CpuUnmap unmap) {
    if (!lease || lease->active || (!borrowed && (!buffer || !map || !unmap)) ||
        (peer && !fault)) return EINVAL;
    if (peer && !m8_peer_acquire(peer, fault, budget)) return EBUSY;
    lease->active = true;
    lease->buffer = buffer;
    lease->peer = peer;
    lease->fault = fault;
    lease->peer_owned = peer != NULL;
    if (borrowed) { lease->data = borrowed; return 0; }
    void* data = NULL;
    int err = map(buffer, &data);
    if (!err) {
        lease->map_owned = true;
        if (data) { lease->data = data; return 0; }
        err = EFAULT;
    }
    // Publish the quarantine before releasing a peer lock: this caller
    // will fail-stop and must not leave a gap for renderer access.
    m8_cpu_fault(lease->fault);
    int cleanup = m8_cpu_finish(lease, unmap);
    return cleanup ? cleanup : err;
}

// Exact serial snapshot policy for the next CPU barrier. A future or
// regressing completion never authorizes CPU reuse.
typedef enum { M8_CPU_FENCE_WAIT, M8_CPU_FENCE_READY, M8_CPU_FENCE_INVALID } M8CpuFenceDecision;
static inline M8CpuFenceDecision m8_cpu_fence_decide(uint64_t completed, uint64_t floor, uint64_t last) {
    if (floor > last || completed < floor || completed > last) return M8_CPU_FENCE_INVALID;
    return completed == last ? M8_CPU_FENCE_READY : M8_CPU_FENCE_WAIT;
}

static inline bool m8_cpu_wait_fence(const volatile uint64_t* serial, uint64_t floor, uint64_t last,
                                     const volatile uint8_t* fault, unsigned budget) {
    if (!serial || !fault || !budget || m8_cpu_faulted(fault)) return false;
    int64_t start = m8_cpu_now_ms();
    if (start < 0) return false;
    do {
        if (m8_cpu_faulted(fault)) return false;
        uint64_t done = __atomic_load_n(serial, __ATOMIC_ACQUIRE);
        M8CpuFenceDecision decision = m8_cpu_fence_decide(done, floor, last);
        if (decision == M8_CPU_FENCE_INVALID) return false;
        if (decision == M8_CPU_FENCE_READY) return true;
    } while (m8_cpu_pause_until(start, budget));
    return false;
}
