#include "m8-epoch-role-diagnostic.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

static _Atomic unsigned winners;
static _Atomic int64_t winning_epoch;
static void *admit(void *arg) {
    int64_t epoch = *(int64_t *)arg;
    if (m8_epoch_role_admit(M8_ROLE_SERVER, epoch)) {
        atomic_store(&winning_epoch, epoch);
        atomic_fetch_add(&winners, 1);
    }
    return NULL;
}
static void reap(pid_t pid) {
    int status;
    assert(pid > 0 && waitpid(pid, &status, 0) == pid);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}
int main(void) {
    assert(!m8_epoch_role_active(M8_ROLE_SERVER, 1));
    assert(!m8_epoch_role_admit(M8_ROLE_SERVER, 0));
    assert(!m8_epoch_role_admit(M8_ROLE_SERVER, -1));
    assert(!m8_epoch_role_admit((M8LorieRole)3, 1));
    assert(!m8_epoch_role_retire(M8_ROLE_SERVER, 1));
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        assert(m8_epoch_role_admit(M8_ROLE_RENDERER, 9));
        assert(m8_epoch_role_active(M8_ROLE_RENDERER, 9));
        assert(!m8_epoch_role_active(M8_ROLE_SERVER, 9));
        assert(!m8_epoch_role_active(M8_ROLE_RENDERER, 8));
        assert(!m8_epoch_role_admit(M8_ROLE_SERVER, 10));
        assert(!m8_epoch_role_admit(M8_ROLE_RENDERER, 10));
        assert(!m8_epoch_role_retire(M8_ROLE_RENDERER, 8));
        assert(m8_epoch_role_retire(M8_ROLE_RENDERER, 9));
        assert(!m8_epoch_role_active(M8_ROLE_RENDERER, 9));
        assert(!m8_epoch_role_admit(M8_ROLE_RENDERER, 10));
        _exit(0);
    }
    reap(child);
    pthread_t threads[32];
    int64_t epochs[32];
    for (int i=0; i<32; ++i) {
        epochs[i] = i+1;
        assert(!pthread_create(&threads[i], NULL, admit, &epochs[i]));
    }
    for (int i=0; i<32; ++i) assert(!pthread_join(threads[i], NULL));
    assert(winners == 1 && winning_epoch > 0);
    for (int i=0; i<32; ++i)
        assert(m8_epoch_role_active(M8_ROLE_SERVER, epochs[i]) ==
               (epochs[i] == winning_epoch));
    assert(!m8_epoch_role_active(M8_ROLE_RENDERER, winning_epoch));
    child = fork();
    assert(child >= 0);
    if (!child) {
        assert(!m8_epoch_role_active(M8_ROLE_SERVER, winning_epoch));
        assert(!m8_epoch_role_retire(M8_ROLE_SERVER, winning_epoch));
        assert(!m8_epoch_role_admit(M8_ROLE_SERVER, winning_epoch+32));
        assert(!m8_epoch_role_admit(M8_ROLE_RENDERER, winning_epoch+32));
        _exit(0);
    }
    reap(child);
    assert(m8_epoch_role_active(M8_ROLE_SERVER, winning_epoch));
    assert(m8_epoch_role_retire(M8_ROLE_SERVER, winning_epoch));
    assert(!m8_epoch_role_active(M8_ROLE_SERVER, winning_epoch));
    assert(!m8_epoch_role_admit(M8_ROLE_SERVER, winning_epoch+32));
    puts("M8_D3C_NATIVE_EPOCH_ROLE_EXCLUSIVITY=PASS");
    return 0;
}
