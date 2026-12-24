#define _POSIX_C_SOURCE 200809L
#include "m8-native-call-watchdog.h"
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    uint64_t ticket;
    enum M8NativeCallKind kind;
    pthread_t owner;
    struct timespec deadline;
} M8NativeSlot;

static pthread_once_t once = PTHREAD_ONCE_INIT;
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed;
static pid_t owner_pid;
static uint64_t next_ticket = 1;
static M8NativeSlot slots[M8_NATIVE_MAX_SLOTS];

// _exit is intentionally used rather than exit/abort: no user cleanup or
// destructors may fake release of resources with unknown driver ownership.
static __attribute__((noreturn)) void fatal(int code) { _exit(code); }

static struct timespec now_monotonic(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0 || now.tv_sec < 0 ||
        now.tv_nsec < 0 || now.tv_nsec >= 1000000000L) fatal(M8_NATIVE_WATCH_INVALID);
    return now;
}
static int compare(struct timespec a, struct timespec b) {
    if (a.tv_sec != b.tv_sec) return a.tv_sec < b.tv_sec ? -1 : 1;
    return (a.tv_nsec > b.tv_nsec) - (a.tv_nsec < b.tv_nsec);
}
static struct timespec deadline_after(struct timespec now, unsigned ms) {
    // The watchdog is not a facility for arbitrary long-lived tasks.
    if (!ms || ms > 60000) fatal(M8_NATIVE_WATCH_INVALID);
    time_t sec;
    if (__builtin_add_overflow(now.tv_sec, (time_t)(ms / 1000), &sec))
        fatal(M8_NATIVE_WATCH_INVALID);
    now.tv_sec = sec;
    now.tv_nsec += (long)(ms % 1000) * 1000000L;
    if (now.tv_nsec >= 1000000000L) {
        now.tv_nsec -= 1000000000L;
        if (__builtin_add_overflow(now.tv_sec, (time_t)1, &sec)) fatal(M8_NATIVE_WATCH_INVALID);
        now.tv_sec = sec;
    }
    return now;
}
static void lock(void) {
    if (pthread_mutex_lock(&mutex)) fatal(M8_NATIVE_WATCH_INVALID);
}
static void unlock(void) {
    if (pthread_mutex_unlock(&mutex)) fatal(M8_NATIVE_WATCH_INVALID);
}
static void signal_change(void) {
    if (pthread_cond_signal(&changed)) fatal(M8_NATIVE_WATCH_INVALID);
}

// Monitor owns no application objects. The only critical section contains
// fixed-size bookkeeping and clock/cond operations, never JNI or a driver.
static void* monitor(void* unused) {
    (void)unused;
    lock();
    for (;;) {
        struct timespec now = now_monotonic();
        struct timespec nearest = {0, 0};
        bool any = false;
        for (unsigned i = 0; i < M8_NATIVE_MAX_SLOTS; ++i) {
            if (!slots[i].ticket) continue;
            if (compare(now, slots[i].deadline) >= 0) fatal(slots[i].kind);
            if (!any || compare(slots[i].deadline, nearest) < 0) {
                nearest = slots[i].deadline;
                any = true;
            }
        }
        int ret = any ? pthread_cond_timedwait(&changed, &mutex, &nearest)
                      : pthread_cond_wait(&changed, &mutex);
        if (ret && ret != ETIMEDOUT) fatal(M8_NATIVE_WATCH_INVALID);
    }
}
static void initialize(void) {
    __atomic_store_n(&owner_pid, getpid(), __ATOMIC_RELEASE);
    pthread_condattr_t condattr;
    pthread_attr_t threadattr;
    if (pthread_condattr_init(&condattr) ||
        pthread_condattr_setclock(&condattr, CLOCK_MONOTONIC) ||
        pthread_cond_init(&changed, &condattr) ||
        pthread_condattr_destroy(&condattr) ||
        pthread_attr_init(&threadattr) ||
        pthread_attr_setdetachstate(&threadattr, PTHREAD_CREATE_DETACHED))
        fatal(M8_NATIVE_WATCH_INVALID);
    pthread_t thread;
    if (pthread_create(&thread, &threadattr, monitor, NULL) ||
        pthread_attr_destroy(&threadattr)) fatal(M8_NATIVE_WATCH_INVALID);
}
static void verify_process(void) {
    pid_t owner = __atomic_load_n(&owner_pid, __ATOMIC_ACQUIRE);
    // The pinned X server/logcat fork children exec. Never let a child
    // inherit an armed watchdog or touch an inherited pthread lock.
    if (owner && owner != getpid()) fatal(M8_NATIVE_WATCH_INVALID);
}
M8NativeCall m8_native_call_begin(enum M8NativeCallKind kind, unsigned budget_ms) {
    if (kind < M8_NATIVE_CONTROL || kind > M8_NATIVE_RETIREMENT)
        fatal(M8_NATIVE_WATCH_INVALID);
    struct timespec deadline = deadline_after(now_monotonic(), budget_ms);
    verify_process();
    if (pthread_once(&once, initialize)) fatal(M8_NATIVE_WATCH_INVALID);
    verify_process();
    lock();
    if (compare(now_monotonic(), deadline) >= 0) fatal(kind);
    for (unsigned i = 0; i < M8_NATIVE_MAX_SLOTS; ++i) {
        if (slots[i].ticket) continue;
        if (!next_ticket || next_ticket == UINT64_MAX) fatal(M8_NATIVE_WATCH_INVALID);
        uint64_t ticket = next_ticket++;
        slots[i] = (M8NativeSlot){ticket, kind, pthread_self(), deadline};
        signal_change();
        unlock();
        return (M8NativeCall){ticket, i};
    }
    fatal(M8_NATIVE_WATCH_INVALID);
}
void m8_native_call_end(M8NativeCall* call) {
    if (!call) fatal(M8_NATIVE_WATCH_INVALID);
    if (!call->ticket) return; // explicit finish followed by scope destructor
    verify_process();
    if (__atomic_load_n(&owner_pid, __ATOMIC_ACQUIRE) != getpid())
        fatal(M8_NATIVE_WATCH_INVALID);
    lock();
    if (call->slot >= M8_NATIVE_MAX_SLOTS) fatal(M8_NATIVE_WATCH_INVALID);
    M8NativeSlot* slot = &slots[call->slot];
    if (slot->ticket != call->ticket || !pthread_equal(slot->owner, pthread_self()))
        fatal(M8_NATIVE_WATCH_INVALID);
    // Even if the monitor has not been scheduled yet, a late return must
    // not disarm a deadline or publish successful ownership/completion.
    struct timespec now = now_monotonic();
    for (unsigned i = 0; i < M8_NATIVE_MAX_SLOTS; ++i)
        if (slots[i].ticket && compare(now, slots[i].deadline) >= 0)
            fatal(slots[i].kind);
    slot->ticket = 0;
    call->ticket = 0;
    signal_change();
    unlock();
}
