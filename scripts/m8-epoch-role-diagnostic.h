#ifndef ANVILDESK_M8_EPOCH_ROLE_DIAGNOSTIC_H
#define ANVILDESK_M8_EPOCH_ROLE_DIAGNOSTIC_H
#include <stdbool.h>
#include <stdint.h>
#include "m8-lorie-process-role.h"

// Diagnostic-only bridge. Generation is immutable for this process and
// cannot grant a role unless the exact D3B native gate accepts the claim.
bool m8_epoch_role_admit(M8LorieRole role, int64_t generation);
bool m8_epoch_role_active(M8LorieRole role, int64_t generation);
bool m8_epoch_role_retire(M8LorieRole role, int64_t generation);
#endif
