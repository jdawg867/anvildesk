#ifndef ANVILDESK_M8_LORIE_PROCESS_ROLE_H
#define ANVILDESK_M8_LORIE_PROCESS_ROLE_H
#include <stdbool.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef enum { M8_ROLE_SERVER = 1, M8_ROLE_RENDERER = 2 } M8LorieRole;
// Internal candidate-only API. No JNI, role discovery, reset, or restart path.
// Claim is exercised by the standalone host harness; no Xlorie entry calls it.
__attribute__((visibility("hidden"))) bool m8_lorie_role_claim(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_claimed(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_begin(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_publish(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_active(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_retire(M8LorieRole role);
#ifdef __cplusplus
}
#endif
#endif
