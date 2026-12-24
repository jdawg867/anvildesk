#include "m8-native-call-watchdog.h"
#include <cassert>
#include <chrono>
#include <cstdio>
#include <thread>
#include <sys/wait.h>
#include <sys/mman.h>
#include <pthread.h>
#include <cerrno>
#include <unistd.h>

using namespace std::chrono_literals;
static void blocked_read() {
    int fds[2];
    assert(pipe(fds) == 0);
    char byte;
    // Keeping the writer alive makes this a real blocking syscall.
    (void)read(fds[0], &byte, 1);
    _exit(99);
}
static void expect(int code, void (*test)()) {
    pid_t p = fork();
    assert(p >= 0);
    if (!p) { test(); _exit(0); }
    int status = 0;
    assert(waitpid(p, &status, 0) == p);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == code);
}
// Host-only supervisor experiment. It owns both children and can reap
// them exactly. An Android callback, socket EOF or drained ledger is not
// equivalent to this proof. Never recover by resetting the old mutex.
struct Shared { pthread_mutex_t mutex; unsigned generation; };
static Shared* shared(unsigned generation) {
    auto* s = static_cast<Shared*>(mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE,
                                        MAP_SHARED | MAP_ANONYMOUS, -1, 0));
    assert(s != MAP_FAILED);
    pthread_mutexattr_t attr;
    assert(!pthread_mutexattr_init(&attr));
    assert(!pthread_mutexattr_setpshared(&attr, PTHREAD_PROCESS_SHARED));
    assert(!pthread_mutex_init(&s->mutex, &attr));
    assert(!pthread_mutexattr_destroy(&attr));
    s->generation = generation;
    return s;
}
static void supervisor_quiescence() {
    Shared* old = shared(1);
    int ready[2], peerExit[2];
    assert(!pipe(ready) && !pipe(peerExit));
    pid_t server = fork();
    assert(server >= 0);
    if (!server) {
        close(ready[0]);
        // Process-shared owner cannot be presumed released on fatal exit.
        assert(!pthread_mutex_lock(&old->mutex));
        char byte = 1;
        assert(write(ready[1], &byte, 1) == 1);
        M8_NATIVE_SCOPE(map, M8_NATIVE_CPU_MAPPING, 200);
        blocked_read();
    }
    close(ready[1]);
    char byte = 0;
    assert(read(ready[0], &byte, 1) == 1 && byte == 1);
    close(ready[0]);
    pid_t peer = fork();
    assert(peer >= 0);
    if (!peer) {
        close(peerExit[1]);
        assert(old->generation == 1);
        assert(pthread_mutex_trylock(&old->mutex) == EBUSY);
        assert(read(peerExit[0], &byte, 1) == 1);
        _exit(0);
    }
    close(peerExit[0]);
    int status;
    assert(waitpid(server, &status, 0) == server && WIFEXITED(status) &&
           WEXITSTATUS(status) == M8_NATIVE_CPU_MAPPING);
    // Exact worker death is insufficient while the other peer is still live.
    assert(waitpid(peer, &status, WNOHANG) == 0);
    assert(pthread_mutex_trylock(&old->mutex) == EBUSY);
    assert(write(peerExit[1], &byte, 1) == 1);
    close(peerExit[1]);
    assert(waitpid(peer, &status, 0) == peer && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    // Only now create independent backing. Old lock is never reinitialized,
    // unlocked by the supervisor, or presented to a new generation.
    Shared* fresh = shared(2);
    assert(fresh != old && fresh->generation == 2 && old->generation == 1);
    assert(!pthread_mutex_lock(&fresh->mutex));
    assert(!pthread_mutex_unlock(&fresh->mutex));
    assert(!pthread_mutex_destroy(&fresh->mutex));
    assert(!munmap(fresh, sizeof(Shared)) && !munmap(old, sizeof(Shared)));
    std::puts("M8_HOST_OWNED_PEER_REAP_FRESH_MAPPING=PASS");
}
int main() {
    supervisor_quiescence();
    expect(0, +[] {
        {
            M8_NATIVE_SCOPE(outer, M8_NATIVE_CONTROL, 1000);
            M8_NATIVE_SCOPE(inner, M8_NATIVE_CPU_MAPPING, 400);
            std::thread worker([] {
                M8_NATIVE_SCOPE(parallel, M8_NATIVE_GRAPHICS, 400);
            });
            worker.join();
            inner.finish();
            inner.arm(M8_NATIVE_RESOURCE, 400);
            inner.finish();
        }
        // Monitor must not expire disarmed slots or genuine idle.
        std::this_thread::sleep_for(500ms);
        M8_NATIVE_SCOPE(later, M8_NATIVE_TRANSFER, 500);
    });
    expect(M8_NATIVE_CPU_MAPPING, +[] {
        M8_NATIVE_SCOPE(map, M8_NATIVE_CPU_MAPPING, 100);
        blocked_read();
    });
    expect(M8_NATIVE_GRAPHICS, +[] {
        // An unrelated active guard may complete, but the expired graphics
        // guard must still terminate the process with its exact class code.
        std::thread worker([] {
            M8_NATIVE_SCOPE(graphics, M8_NATIVE_GRAPHICS, 120);
            blocked_read();
        });
        {
            M8_NATIVE_SCOPE(other, M8_NATIVE_CONTROL, 900);
            std::this_thread::sleep_for(20ms);
        }
        worker.join();
    });
    expect(M8_NATIVE_TRANSFER, +[] {
        M8_NATIVE_SCOPE(outer, M8_NATIVE_RETIREMENT, 1500);
        M8_NATIVE_SCOPE(inner, M8_NATIVE_TRANSFER, 80);
        blocked_read();
    });
    expect(M8_NATIVE_RETIREMENT, +[] {
        M8_NATIVE_SCOPE(retire, M8_NATIVE_RETIREMENT, 100);
        std::thread worker([] { blocked_read(); });
        worker.join();
    });
    expect(M8_NATIVE_WATCH_INVALID, +[] {
        auto a = m8_native_call_begin(M8_NATIVE_CONTROL, 500);
        auto stale = a;
        m8_native_call_end(&a);
        auto b = m8_native_call_begin(M8_NATIVE_CONTROL, 500);
        assert(stale.slot == b.slot && stale.ticket != b.ticket);
        m8_native_call_end(&stale);
    });
    expect(M8_NATIVE_WATCH_INVALID, +[] {
        auto owner = m8_native_call_begin(M8_NATIVE_CONTROL, 500);
        std::thread worker([&] { m8_native_call_end(&owner); });
        worker.join();
    });
    expect(M8_NATIVE_WATCH_INVALID, +[] {
        M8NativeCall slots[M8_NATIVE_MAX_SLOTS];
        for (auto& slot : slots) slot = m8_native_call_begin(M8_NATIVE_CONTROL, 5000);
        auto extra = m8_native_call_begin(M8_NATIVE_CONTROL, 5000);
        (void)extra;
    });
    // After the monitor exists in the parent, a child may exec but must not
    // use the inherited monitor state.
    { M8_NATIVE_SCOPE(parent, M8_NATIVE_CONTROL, 500); }
    expect(M8_NATIVE_WATCH_INVALID, +[] {
        M8_NATIVE_SCOPE(inherited, M8_NATIVE_CONTROL, 500);
    });
    std::puts("M8_NATIVE_CALL_WATCHDOG_PROCESS_FAILURE_CONTAINMENT=PASS");
}
