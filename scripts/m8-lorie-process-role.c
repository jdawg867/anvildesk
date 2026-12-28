#include "m8-lorie-process-role.h"
#include <stdint.h>
#include <stdatomic.h>
#include <unistd.h>

enum { CLAIMED = 1, STARTING = 2, ACTIVE = 3, RETIRED = 4 };
_Static_assert(__atomic_always_lock_free(sizeof(uint64_t), 0),
               "process role requires lock-free atomic state");
static _Atomic uint64_t owner;
// Single atomic binds current PID, immutable role and monotonically advancing
// state. A fork of a claimed process inherits an unusable claim; no locks,
// PID signalling, PID-name heuristics or reset are involved.
static uint64_t word(M8LorieRole role, unsigned phase) {
    if (role != M8_ROLE_SERVER && role != M8_ROLE_RENDERER) return 0;
    const pid_t pid = getpid();
    if (pid <= 0) return 0;
    return ((uint64_t)pid << 5) | ((uint64_t)role << 3) | phase;
}
static bool advance(M8LorieRole role, unsigned from, unsigned to) {
    uint64_t expected = word(role, from);
    if (!expected) return false;
    const uint64_t next = (expected & ~UINT64_C(7)) | to;
    return atomic_compare_exchange_strong_explicit(&owner, &expected, next,
        memory_order_acq_rel, memory_order_acquire);
}
__attribute__((used, retain, noinline))
bool m8_lorie_role_claim(M8LorieRole role) {
    const uint64_t next = word(role, CLAIMED);
    uint64_t expected = 0;
    return next && atomic_compare_exchange_strong_explicit(&owner, &expected, next,
        memory_order_acq_rel, memory_order_acquire);
}
__attribute__((noinline))
bool m8_lorie_role_claimed(M8LorieRole role) {
    const uint64_t expected = word(role, CLAIMED);
    return expected && atomic_load_explicit(&owner, memory_order_acquire) == expected;
}
__attribute__((noinline))
bool m8_lorie_role_begin(M8LorieRole role) {
    return advance(role, CLAIMED, STARTING);
}
__attribute__((noinline))
bool m8_lorie_role_publish(M8LorieRole role) {
    return advance(role, STARTING, ACTIVE);
}
__attribute__((noinline))
bool m8_lorie_role_active(M8LorieRole role) {
    const uint64_t expected = word(role, ACTIVE);
    return expected && atomic_load_explicit(&owner, memory_order_acquire) == expected;
}
__attribute__((noinline))
bool m8_lorie_role_retire(M8LorieRole role) {
    return advance(role, STARTING, RETIRED) || advance(role, ACTIVE, RETIRED);
}
