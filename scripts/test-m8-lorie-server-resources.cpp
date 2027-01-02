#include "m8-lorie-server-connection-slot.h"
#include "m8-lorie-process-role.h"
#include "m8-lorie-bootstrap-boundary.h"
#include "m8-lorie-server-resources.h"
#include <atomic>
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>
extern "C" {
#include <dixstruct.h>
#include <dix.h>
WorkQueuePtr workQueue = nullptr;
int __real_pthread_spin_init(pthread_spinlock_t *, int);
}
static anvildesk_m8::ServerConnectionSlot connection;
static std::atomic<int> calls{0}, processed{0};
static bool fail_spin;
extern "C" int __wrap_pthread_spin_init(pthread_spinlock_t *p, int shared) {
    if (fail_spin) return EAGAIN;
    return __real_pthread_spin_init(p, shared);
}
static Bool task(ClientPtr, void *) { ++processed; return TRUE; }
static bool register_ok(void *) { return true; }
static bool register_bad(void *) { return false; }
static int context;
static void deny() {
    assert(!m8_lorie_server_resources_ready());
    assert(!connection.connected());
    assert(connection.activeTicket().fd == -1);
    assert(connection.publish(-1).fd == -1);
    assert(!QueueWorkProc(task, nullptr, nullptr));
    ProcessWorkQueue(); ProcessWorkQueueZombies(); ClearWorkQueue();
    assert(processed == 0);
}
static bool prepare() {
    ++calls;
    assert(m8_lorie_server_resources_preparing());
    deny();
    return m8_lorie_prepare_server_workqueue() && connection.prepare();
}
static void bare_claim() {
    deny();
    assert(!m8_lorie_server_resources_once(prepare));
    assert(!connection.prepare() && !m8_lorie_prepare_server_workqueue());
    assert(m8_lorie_role_claim(M8_ROLE_SERVER));
    assert(m8_lorie_role_begin(M8_ROLE_SERVER));
    assert(!m8_lorie_server_resources_once(prepare));
    assert(calls == 0 && workQueue == nullptr);
    deny();
}
static void failed_registration() {
    assert(!m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_bad, &context));
    // Even a direct role begin cannot manufacture completed registration.
    assert(m8_lorie_role_begin(M8_ROLE_SERVER));
    assert(!m8_lorie_server_resources_once(prepare));
    assert(calls == 0 && workQueue == nullptr);
    deny();
}
static void renderer() {
    assert(m8_lorie_bootstrap_once(M8_ROLE_RENDERER, register_ok, &context));
    assert(m8_lorie_bootstrap_ready(M8_ROLE_RENDERER));
    assert(m8_lorie_role_begin(M8_ROLE_RENDERER));
    assert(!m8_lorie_server_resources_once(prepare));
    assert(m8_lorie_role_publish(M8_ROLE_RENDERER));
    assert(!m8_lorie_server_resources_once(prepare));
    assert(calls == 0 && workQueue == nullptr);
    deny();
}
static void registered_start() {
    assert(m8_lorie_bootstrap_once(M8_ROLE_SERVER, register_ok, &context));
    assert(!m8_lorie_server_resources_once(prepare));
    assert(m8_lorie_bootstrap_ready(M8_ROLE_SERVER));
    assert(m8_lorie_role_begin(M8_ROLE_SERVER));
}
static void spin_failure() {
    registered_start();
    fail_spin = true;
    assert(!m8_lorie_server_resources_once(prepare));
    assert(calls == 1 && workQueue == nullptr);
    fail_spin = false;
    assert(!m8_lorie_role_live(M8_ROLE_SERVER));
    assert(!m8_lorie_role_publish(M8_ROLE_SERVER));
    assert(!m8_lorie_server_resources_once(prepare));
    assert(calls == 1);
    deny();
}
static void successful() {
    registered_start();
    assert(m8_lorie_server_resources_once(prepare));
    assert(calls == 1 && workQueue != nullptr && m8_lorie_server_resources_ready());
    assert(!m8_lorie_server_resources_once(prepare));
    assert(!connection.prepare() && !m8_lorie_prepare_server_workqueue());
    assert(QueueWorkProc(task, nullptr, nullptr));
    ProcessWorkQueue();
    assert(processed == 1);
    assert(m8_lorie_role_publish(M8_ROLE_SERVER));
    int fd[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, fd) == 0);
    auto ticket = connection.publish(fd[0]);
    assert(ticket.fd == fd[0] && connection.connected() && connection.active(ticket));
    assert(connection.transmit(ticket, [](int, int64_t){return true;}));
    // Fork inherits storage but never admission.
    pid_t child = fork(); assert(child >= 0);
    if (!child) {
        processed = 0;
        deny();
        assert(!m8_lorie_server_resources_once(prepare));
        _exit(0);
    }
    int status = 0;
    assert(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    assert(connection.beginRetirement(ticket));
    assert(connection.finishRetirement(ticket.generation));
    close(fd[1]);
    assert(QueueWorkProc(task, nullptr, nullptr));
    ClearWorkQueue();
    ProcessWorkQueue();
    assert(processed == 1);
    assert(m8_lorie_role_retire(M8_ROLE_SERVER));
    processed = 0;
    deny();
    assert(!m8_lorie_server_resources_once(prepare));
}
static void *contend(void *p) {
    *static_cast<bool *>(p) = m8_lorie_server_resources_once(prepare);
    return nullptr;
}
static void concurrent() {
    registered_start();
    bool a=false,b=false;
    pthread_t x,y;
    assert(pthread_create(&x,nullptr,contend,&a)==0);
    assert(pthread_create(&y,nullptr,contend,&b)==0);
    assert(pthread_join(x,nullptr)==0 && pthread_join(y,nullptr)==0);
    assert(a != b && calls == 1 && m8_lorie_server_resources_ready());
}
static bool retire_during_prepare() {
    assert(prepare());
    assert(m8_lorie_role_retire(M8_ROLE_SERVER));
    return true;
}
static void interrupted() {
    registered_start();
    assert(!m8_lorie_server_resources_once(retire_during_prepare));
    assert(calls == 1);
    deny();
}
static void run(void (*f)()) {
    pid_t p = fork(); assert(p >= 0);
    if (!p) { f(); _exit(0); }
    int status=0;
    assert(waitpid(p,&status,0)==p && WIFEXITED(status) && WEXITSTATUS(status)==0);
}
int main() {
    run(bare_claim); run(failed_registration); run(renderer); run(spin_failure);
    run(successful); run(concurrent); run(interrupted);
    puts("M8_D4D_HOST_REAL_QUEUE_AND_CONNECTION_SCENARIOS=7/7");
    puts("M8_D4D_HOST_SPIN_FAILURE_RETIRES_NO_RETRY=PASS");
    puts("M8_D4D_HOST_REGISTRATION_ROLE_FORK_DENIAL=PASS");
    puts("M8_D4D_HOST_CONCURRENT_ONCE=PASS");
}
