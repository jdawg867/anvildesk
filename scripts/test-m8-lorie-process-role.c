#include "m8-lorie-process-role.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

static _Atomic unsigned server_claims, renderer_claims, starts, publishes;
static M8LorieRole winner;
static void *claim(void *arg) {
    M8LorieRole role = *(M8LorieRole *)arg;
    if (m8_lorie_role_claim(role))
        atomic_fetch_add(role == M8_ROLE_SERVER ? &server_claims : &renderer_claims, 1);
    return NULL;
}
static void *begin(void *unused) {
    (void)unused;
    if (m8_lorie_role_begin(winner)) atomic_fetch_add(&starts, 1);
    return NULL;
}
static void *publish(void *unused) {
    (void)unused;
    if (m8_lorie_role_publish(winner)) atomic_fetch_add(&publishes, 1);
    return NULL;
}
static void join_child(pid_t pid) {
    int status = 0;
    assert(pid > 0 && waitpid(pid, &status, 0) == pid);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
}
int main(void) {
    M8LorieRole roles[2] = {M8_ROLE_SERVER, M8_ROLE_RENDERER};
    for (unsigned i = 0; i < 2; ++i) {
        assert(!m8_lorie_role_claimed(roles[i]));
        assert(!m8_lorie_role_begin(roles[i]));
        assert(!m8_lorie_role_publish(roles[i]));
        assert(!m8_lorie_role_active(roles[i]));
        assert(!m8_lorie_role_retire(roles[i]));
        pid_t child = fork();
        assert(child >= 0);
        if (!child) {
            assert(m8_lorie_role_claim(roles[i]));
            assert(m8_lorie_role_begin(roles[i]));
            // Failed startup permanently consumes the admission.
            assert(m8_lorie_role_retire(roles[i]));
            assert(!m8_lorie_role_publish(roles[i]));
            assert(!m8_lorie_role_begin(roles[i]));
            assert(!m8_lorie_role_claim(roles[i]));
            _exit(0);
        }
        join_child(child);
    }
    assert(!m8_lorie_role_claim((M8LorieRole)0));
    assert(!m8_lorie_role_claim((M8LorieRole)3));
    puts("M8_ROLE_UNCLAIMED_AND_FAILED_START_DENIAL=PASS");
    pthread_t threads[32];
    for (unsigned i = 0; i < 32; ++i) assert(!pthread_create(&threads[i], NULL, claim, &roles[i%2]));
    for (unsigned i = 0; i < 32; ++i) assert(!pthread_join(threads[i], NULL));
    assert(server_claims + renderer_claims == 1);
    winner = server_claims ? M8_ROLE_SERVER : M8_ROLE_RENDERER;
    M8LorieRole other = server_claims ? M8_ROLE_RENDERER : M8_ROLE_SERVER;
    assert(m8_lorie_role_claimed(winner) && !m8_lorie_role_claimed(other));
    assert(!m8_lorie_role_begin(other) && !m8_lorie_role_publish(winner));
    for (unsigned i = 0; i < 32; ++i) assert(!pthread_create(&threads[i], NULL, begin, NULL));
    for (unsigned i = 0; i < 32; ++i) assert(!pthread_join(threads[i], NULL));
    assert(starts == 1 && !m8_lorie_role_active(winner));
    for (unsigned i = 0; i < 32; ++i) assert(!pthread_create(&threads[i], NULL, publish, NULL));
    for (unsigned i = 0; i < 32; ++i) assert(!pthread_join(threads[i], NULL));
    assert(publishes == 1 && m8_lorie_role_active(winner));
    assert(!m8_lorie_role_active(other) && !m8_lorie_role_retire(other));
    puts("M8_ROLE_EXCLUSIVE_CONCURRENT_ADMISSION=PASS");
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        for (unsigned i = 0; i < 2; ++i) {
            assert(!m8_lorie_role_claim(roles[i]));
            assert(!m8_lorie_role_claimed(roles[i]));
            assert(!m8_lorie_role_begin(roles[i]));
            assert(!m8_lorie_role_publish(roles[i]));
            assert(!m8_lorie_role_active(roles[i]));
            assert(!m8_lorie_role_retire(roles[i]));
        }
        _exit(0);
    }
    join_child(child);
    assert(m8_lorie_role_active(winner));
    puts("M8_ROLE_FORK_INHERITANCE_DENIAL=PASS");
    assert(m8_lorie_role_retire(winner));
    assert(!m8_lorie_role_active(winner) && !m8_lorie_role_retire(winner));
    assert(!m8_lorie_role_claim(winner) && !m8_lorie_role_claim(other));
    assert(!m8_lorie_role_begin(winner) && !m8_lorie_role_publish(winner));
    puts("M8_ROLE_IRREVERSIBLE_RETIREMENT=PASS");
    return 0;
}
