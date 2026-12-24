#include "m8-lorie-root-publication.h"
#include "m8-lorie-cpu-access.h"
#include <cassert>
#include <cstdio>
#include <thread>
#include <atomic>

struct Buffer { int refs; };
static void retain(void* p) { ++static_cast<Buffer*>(p)->refs; }
static void release(M8RootPublication old) {
    if (old.buffer) --static_cast<Buffer*>(old.buffer)->refs;
}
int main() {
    M8RootPublication root{}, old{};
    uint64_t wire = 0;
    volatile uint8_t draw = 0, fault = 0;
    pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
    Buffer a{1}, b{1};
    assert(!m8_root_claim(&root, 0));
    assert(m8_root_claim(&root, 1));
    assert(!m8_root_claim(&root, 2)); // even an empty or drained mapping is spent
    assert(!m8_root_replace(&root, 2, &a, 11, &wire, retain, &old));
    assert(!m8_root_replace(&root, 1, &a, 0, &wire, retain, &old));
    assert(m8_peer_acquire(&mutex, &fault, 250));
    assert(m8_root_replace(&root, 1, &a, 11, &wire, retain, &old));
    assert(a.refs == 2 && !old.buffer && m8_root_id(&wire) == 11);
    m8_root_request(&draw);
    assert(m8_peer_release(&mutex, &fault));
    // A previous root snapshot cannot acknowledge nor clear a new request.
    std::atomic<bool> snapshot{false}, changed{false};
    std::thread peer([&] {
        uint64_t id = m8_root_id(&wire);
        assert(id == 11);
        snapshot.store(true, std::memory_order_release);
        while (!changed.load(std::memory_order_acquire)) std::this_thread::yield();
        assert(m8_peer_acquire(&mutex, &fault, 250));
        assert(!m8_root_consume(&wire, id, &draw));
        assert(m8_root_requested(&draw));
        assert(m8_root_consume(&wire, 12, &draw));
        assert(!m8_root_requested(&draw));
        assert(m8_peer_release(&mutex, &fault));
    });
    while (!snapshot.load(std::memory_order_acquire)) std::this_thread::yield();
    assert(m8_root_mark_retired(&root, &a));
    --a.refs; // X pixmap destruction drops only its own reference
    assert(a.refs == 1);
    assert(!m8_root_replace(&root, 1, &a, 11, &wire, retain, &old));
    assert(!m8_root_replace(&root, 1, &b, 11, &wire, retain, &old));
    assert(m8_peer_acquire(&mutex, &fault, 250));
    assert(m8_root_replace(&root, 1, &b, 12, &wire, retain, &old));
    assert(old.buffer == &a && old.pixmap_retired && b.refs == 2 && a.refs == 1);
    m8_root_request(&draw);
    assert(m8_peer_release(&mutex, &fault));
    release(old); // only after publication under the peer mutex
    assert(a.refs == 0);
    changed.store(true, std::memory_order_release);
    peer.join();
    assert(m8_peer_acquire(&mutex, &fault, 250));
    assert(m8_root_replace(&root, 1, nullptr, 0, &wire, retain, &old));
    assert(m8_root_id(&wire) == 0 && old.buffer == &b && !old.pixmap_retired);
    assert(m8_peer_release(&mutex, &fault));
    release(old);
    assert(b.refs == 1 && !m8_root_claim(&root, 2));
    assert(m8_root_offload_allowed(false,false,false,false));
    for (unsigned i=1; i<16; ++i)
        assert(!m8_root_offload_allowed(i&1,i&2,i&4,i&8));
    pthread_mutex_destroy(&mutex);
    std::puts("M8_ROOT_PUBLICATION_AND_GENERATION=PASS");
}
