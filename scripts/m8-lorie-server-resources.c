#include "m8-lorie-server-resources.h"
#include "m8-lorie-process-role.h"
#include "m8-lorie-bootstrap-boundary.h"
#include <stdint.h>
#include <stdatomic.h>
#include <unistd.h>

enum { PREPARING = 1, READY = 2, DENIED = 3 };
_Static_assert(__atomic_always_lock_free(sizeof(uint64_t), 0), "requires lock-free process state");
static _Atomic uint64_t resources;
static uint64_t word(unsigned phase) {
    pid_t pid = getpid();
    return pid > 0 ? ((uint64_t)pid << 2) | phase : 0;
}
static bool registered_starting(void) {
    return m8_lorie_bootstrap_registered(M8_ROLE_SERVER)
        && m8_lorie_role_starting(M8_ROLE_SERVER);
}
__attribute__((noinline))
bool m8_lorie_server_resources_once(M8LoriePrepareResources prepare) {
    uint64_t attempt = word(PREPARING), expected = 0;
    if (!attempt || !prepare || !registered_starting()) return false;
    if (!atomic_compare_exchange_strong_explicit(&resources, &expected, attempt,
            memory_order_acq_rel, memory_order_acquire)) return false;
    if (!registered_starting() || !prepare() || !registered_starting()) {
        atomic_store_explicit(&resources, (attempt & ~UINT64_C(3)) | DENIED, memory_order_release);
        (void)m8_lorie_role_retire(M8_ROLE_SERVER);
        return false;
    }
    atomic_store_explicit(&resources, (attempt & ~UINT64_C(3)) | READY, memory_order_release);
    return true;
}
__attribute__((noinline))
bool m8_lorie_server_resources_preparing(void) {
    uint64_t wanted = word(PREPARING);
    return wanted && atomic_load_explicit(&resources, memory_order_acquire) == wanted
        && registered_starting();
}
__attribute__((noinline))
bool m8_lorie_server_resources_ready(void) {
    uint64_t wanted = word(READY);
    return wanted && atomic_load_explicit(&resources, memory_order_acquire) == wanted
        && m8_lorie_bootstrap_registered(M8_ROLE_SERVER)
        && m8_lorie_role_live(M8_ROLE_SERVER);
}
