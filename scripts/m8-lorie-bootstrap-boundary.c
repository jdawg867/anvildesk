#include "m8-lorie-bootstrap-boundary.h"
#include <stdint.h>
#include <stdatomic.h>
#include <unistd.h>

enum { REGISTERING = 1, REGISTERED = 2, DENIED = 3 };
_Static_assert(__atomic_always_lock_free(sizeof(uint64_t), 0),
               "bootstrap requires lock-free process ownership");
// Zero-initialized C storage only: never a dynamic constructor.
static _Atomic uint64_t bootstrap;

static uint64_t word(M8LorieRole role, unsigned phase) {
    if (role != M8_ROLE_SERVER && role != M8_ROLE_RENDERER) return 0;
    const pid_t pid = getpid();
    if (pid <= 0) return 0;
    return ((uint64_t)pid << 5) | ((uint64_t)role << 3) | phase;
}

__attribute__((noinline))
bool m8_lorie_bootstrap_once(M8LorieRole role,
                             M8LorieRegistrationBody register_body, void *context) {
    const uint64_t attempt = word(role, REGISTERING);
    if (!attempt || !register_body || !context) return false;
    uint64_t expected = 0;
    if (!atomic_compare_exchange_strong_explicit(&bootstrap, &expected, attempt,
                                                memory_order_acq_rel,
                                                memory_order_acquire))
        return false;
    // The first well-formed attempt consumes the latch, even if claim fails.
    // The caller supplies only a role request, not authenticated authority.
    // A failure can leave JNI registrations behind; native begin stays denied.
    if (!m8_lorie_role_claim(role) || !register_body(context) ||
        !m8_lorie_role_claimed(role)) {
        atomic_store_explicit(&bootstrap, (attempt & ~UINT64_C(7)) | DENIED,
                              memory_order_release);
        return false;
    }
    atomic_store_explicit(&bootstrap, (attempt & ~UINT64_C(7)) | REGISTERED,
                          memory_order_release);
    return true;
}

__attribute__((noinline))
bool m8_lorie_bootstrap_ready(M8LorieRole role) {
    const uint64_t expected = word(role, REGISTERED);
    return expected && atomic_load_explicit(&bootstrap, memory_order_acquire) == expected
        && m8_lorie_role_claimed(role);
}
