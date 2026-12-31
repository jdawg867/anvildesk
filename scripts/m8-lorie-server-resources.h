#ifndef ANVILDESK_M8_LORIE_SERVER_RESOURCES_H
#define ANVILDESK_M8_LORIE_SERVER_RESOURCES_H
#include <stdbool.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef bool (*M8LoriePrepareResources)(void);
// Private, process-lifetime, server-only latch. No reset, retry or loader.
__attribute__((visibility("hidden"))) bool m8_lorie_server_resources_once(M8LoriePrepareResources prepare);
__attribute__((visibility("hidden"))) bool m8_lorie_server_resources_preparing(void);
__attribute__((visibility("hidden"))) bool m8_lorie_server_resources_ready(void);
__attribute__((visibility("hidden"))) bool m8_lorie_prepare_server_workqueue(void);
#ifdef __cplusplus
}
#endif
#endif
