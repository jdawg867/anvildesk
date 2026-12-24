#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "m8-native-call-watchdog.h"
#include "m8-lorie-dri3-import-policy.h"
#include <assert.h>
#include <sys/mman.h>
static int early(void) {
    M8_NATIVE_SCOPE(scope, M8_NATIVE_RESOURCE, 500);
    return 17;
}
int main(void) {
    for (int i = 0; i < M8_NATIVE_MAX_SLOTS * 2; ++i) assert(early() == 17);
    int fd = memfd_create("m8-dri3-policy", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    assert(fd >= 0 && ftruncate(fd, 4096) == 0);
    assert(!m8_dri3_raw_fd_allowed(fd, 16, 16, 32, 64, 0)); // no shrink seal
    assert(fcntl(fd, F_ADD_SEALS, F_SEAL_SHRINK) == 0);
    assert(m8_dri3_raw_fd_allowed(fd, 16, 16, 32, 64, 0));
    assert(!m8_dri3_raw_fd_allowed(fd, 16, 16, 24, 64, 0));
    assert(!m8_dri3_raw_fd_allowed(fd, 16, 16, 32, 63, 0));
    assert(!m8_dri3_raw_fd_allowed(fd, 0, 16, 32, 64, 0));
    assert(!m8_dri3_raw_fd_allowed(fd, 16, 16, 32, 64, 1));
    assert(!m8_dri3_raw_fd_allowed(fd, 16, 16, 32, 64, 4096));
    assert(!m8_dri3_raw_fd_allowed(fd, 16, 160, 32, 64, 0));
    assert(ftruncate(fd, 512) < 0); // proven immutable lower extent
    close(fd);
    return 0;
}
