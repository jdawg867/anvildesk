#include "m8-epoch-role-diagnostic.h"
#include <stdatomic.h>

static _Atomic int64_t epoch;
static bool same_epoch(int64_t generation) {
    return generation > 0 &&
        atomic_load_explicit(&epoch, memory_order_acquire) == generation;
}
bool m8_epoch_role_admit(M8LorieRole role, int64_t generation) {
    if (generation <= 0 || !m8_lorie_role_claim(role)) return false;
    if (!m8_lorie_role_begin(role)) return false;
    // Only the winner can set the generation. Publication is the final
    // release transition; no role is active while this value is initialized.
    atomic_store_explicit(&epoch, generation, memory_order_release);
    return m8_lorie_role_publish(role);
}
bool m8_epoch_role_active(M8LorieRole role, int64_t generation) {
    return m8_lorie_role_active(role) && same_epoch(generation);
}
bool m8_epoch_role_retire(M8LorieRole role, int64_t generation) {
    return same_epoch(generation) && m8_lorie_role_retire(role);
}
