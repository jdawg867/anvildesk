#ifndef ANVILDESK_M8_LORIE_BOOTSTRAP_BOUNDARY_H
#define ANVILDESK_M8_LORIE_BOOTSTRAP_BOUNDARY_H
#include "m8-lorie-process-role.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef bool (*M8LorieRegistrationBody)(void *context);
// Private compile-only boundary. Neither a loader nor a source of authority.
// A reviewed future owner must establish the real role before calling it.
// No public JNI/DSO entry exists, no reset/retry, no constructor.
__attribute__((visibility("hidden"))) bool m8_lorie_bootstrap_once(
    M8LorieRole role, M8LorieRegistrationBody register_body, void *context);
// Required immediately before either native SERVER or RENDERER begin.
// A partially registered method must not start its role.
__attribute__((visibility("hidden"))) bool m8_lorie_bootstrap_ready(M8LorieRole role);
#ifdef __cplusplus
}
#endif
#endif
