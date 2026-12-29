#include "m8-lorie-bootstrap-boundary.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

struct probe {
    M8LorieRole role;
    bool result;
    bool disrupt;
};

static _Atomic unsigned calls;
static bool register_stub(void *opaque) {
    const struct probe *p = opaque;
    atomic_fetch_add_explicit(&calls, 1, memory_order_relaxed);
    assert(m8_lorie_role_claimed(p->role));
    assert(!m8_lorie_bootstrap_ready(p->role));
    if (p->disrupt) assert(m8_lorie_role_begin(p->role));
    return p->result;
}

// The only start analogue uses the same ordering that the real patch
// inserts at both actual initial native entry points.
static bool begin(M8LorieRole role) {
    return m8_lorie_bootstrap_ready(role) && m8_lorie_role_begin(role);
}

static void good_server(void) {
    struct probe p = { M8_ROLE_SERVER, true, false };
    assert(!begin(M8_ROLE_SERVER) && !begin(M8_ROLE_RENDERER));
    assert(!m8_lorie_bootstrap_once((M8LorieRole)0, register_stub, &p));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, NULL, &p));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, NULL));
    assert(atomic_load(&calls) == 0);
    assert(m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
    assert(m8_lorie_bootstrap_ready(M8_ROLE_SERVER));
    assert(!m8_lorie_bootstrap_ready(M8_ROLE_RENDERER));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_RENDERER, register_stub, &p));
    assert(atomic_load(&calls) == 1);
    pid_t child = fork();
    assert(child >= 0);
    if (child == 0) {
        assert(!m8_lorie_bootstrap_ready(M8_ROLE_SERVER));
        assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
        _exit(0);
    }
    int status = 0;
    assert(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    assert(begin(M8_ROLE_SERVER));
    assert(!m8_lorie_bootstrap_ready(M8_ROLE_SERVER));
    assert(m8_lorie_role_publish(M8_ROLE_SERVER));
    assert(m8_lorie_role_retire(M8_ROLE_SERVER));
    assert(!begin(M8_ROLE_SERVER));
}

static void good_renderer(void) {
    struct probe p = { M8_ROLE_RENDERER, true, false };
    assert(m8_lorie_bootstrap_once(M8_ROLE_RENDERER, register_stub, &p));
    assert(!begin(M8_ROLE_SERVER));
    assert(begin(M8_ROLE_RENDERER));
    assert(atomic_load(&calls) == 1);
}

static void registration_failure(void) {
    struct probe p = { M8_ROLE_RENDERER, false, false };
    assert(!m8_lorie_bootstrap_once(M8_ROLE_RENDERER, register_stub, &p));
    assert(m8_lorie_role_claimed(M8_ROLE_RENDERER));
    // A claim surviving partial registration does not permit start.
    assert(!begin(M8_ROLE_RENDERER) && !begin(M8_ROLE_SERVER));
    p.result = true;
    assert(!m8_lorie_bootstrap_once(M8_ROLE_RENDERER, register_stub, &p));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
    assert(atomic_load(&calls) == 1);
}

static void preclaimed(void) {
    struct probe p = { M8_ROLE_SERVER, true, false };
    assert(m8_lorie_role_claim(M8_ROLE_SERVER));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
    assert(!begin(M8_ROLE_SERVER));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_RENDERER, register_stub, &p));
    assert(atomic_load(&calls) == 0);
}

static void interrupted_claim(void) {
    struct probe p = { M8_ROLE_SERVER, true, true };
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
    assert(!begin(M8_ROLE_SERVER));
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_stub, &p));
    assert(atomic_load(&calls) == 1);
}

struct contender { struct probe probe; bool won; };
static _Atomic bool go;
static void *contend(void *arg) {
    struct contender *c = arg;
    while (!atomic_load_explicit(&go, memory_order_acquire)) { }
    c->won = m8_lorie_bootstrap_once(c->probe.role, register_stub, &c->probe);
    return NULL;
}
static void concurrent(void) {
    struct contender a = {{M8_ROLE_SERVER, true, false}, false};
    struct contender b = {{M8_ROLE_RENDERER, true, false}, false};
    pthread_t t1, t2;
    assert(pthread_create(&t1, NULL, contend, &a) == 0);
    assert(pthread_create(&t2, NULL, contend, &b) == 0);
    atomic_store_explicit(&go, true, memory_order_release);
    assert(pthread_join(t1, NULL) == 0 && pthread_join(t2, NULL) == 0);
    assert(a.won != b.won && atomic_load(&calls) == 1);
    assert(m8_lorie_bootstrap_ready(a.won ? M8_ROLE_SERVER : M8_ROLE_RENDERER));
    assert(!m8_lorie_bootstrap_ready(a.won ? M8_ROLE_RENDERER : M8_ROLE_SERVER));
}

static void run(void (*scenario)(void)) {
    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) {
        scenario();
        _exit(0);
    }
    int status = 0;
    assert(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0);
}

int main(void) {
    run(good_server);
    run(good_renderer);
    run(registration_failure);
    run(preclaimed);
    run(interrupted_claim);
    run(concurrent);
    puts("M8_D4A_HOST_PRIVATE_BOOTSTRAP_ONE_SHOT=PASS");
    puts("M8_D4A_HOST_PARTIAL_REGISTRATION_START_DENIAL=PASS");
    puts("M8_D4A_HOST_EXACT_ROLE_AND_FORK_DENIAL=PASS");
    return 0;
}
