// Host-only renderer replacement barrier regression. No Android, JNI, or Lorie.
#include "m8-renderer-replacement-handoff.h"
#include <atomic>
#include <cassert>
#include <chrono>
#include <future>
#include <thread>
using namespace anvildesk_m8;
using namespace std::chrono_literals;

struct Previous {
    std::atomic<int> calls{0};
    std::atomic<bool> allow{false};
    bool shutdownAndRetire() {
        ++calls;
        return allow.load();
    }
};
struct Next {
    std::atomic<int> calls{0};
    bool registerCallback(std::uint64_t generation, int fd, int events,
                          void (*callback)(void*), void* client) {
        assert(generation == 22 && fd == 3 && events == 1);
        assert(callback != nullptr && client != nullptr);
        ++calls;
        return true;
    }
};
static void callback(void*) {}
int main() {
    Previous previous;
    Next next;
    int client = 1;
    RendererReplacementHandoff<Previous> gate(previous);
    assert(!gate.published());
    assert(!gate.registerReplacement(next, 22, 3, 1, callback, &client));
    assert(next.calls == 0);
    assert(!gate.retireAndPublish());
    assert(!gate.published());
    assert(previous.calls == 1);
    assert(!gate.registerReplacement(next, 22, 3, 1, callback, &client));
    assert(next.calls == 0);

    // Failed shutdown may be retried. Concurrent successful attempts
    // must publish only after retirement and must retire exactly once.
    previous.allow = true;
    std::thread a([&] { assert(gate.retireAndPublish()); });
    std::thread b([&] { assert(gate.retireAndPublish()); });
    a.join();
    b.join();
    assert(gate.published());
    assert(previous.calls == 2);
    assert(gate.registerReplacement(next, 22, 3, 1, callback, &client));
    assert(next.calls == 1);
    assert(gate.retireAndPublish());
    assert(previous.calls == 2);
    return 0;
}
