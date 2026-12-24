#include "m8-renderer-worker-lifecycle.h"
#include <atomic>
#include <cassert>
#include <cerrno>
#include <condition_variable>
#include <mutex>

using anvildesk_m8::RendererWorkerLifecycle;
using anvildesk_m8::currentRendererWorker;
using Entry = RendererWorkerLifecycle::Entry;
static int failCreate(pthread_t*, const pthread_attr_t*, Entry, void*) {
    return EAGAIN;
}
static int failJoin(pthread_t, void**) { return EBUSY; }
static void* earlyExit(void* opaque) {
    assert(currentRendererWorker == static_cast<RendererWorkerLifecycle*>(opaque));
    return nullptr;
}
struct Run {
    RendererWorkerLifecycle worker;
    std::mutex mutex;
    std::condition_variable cv;
    bool stopping = false;
    std::atomic<bool> exited{false};
    static void* entry(void* opaque) {
        auto& self = *static_cast<Run*>(opaque);
        assert(currentRendererWorker == &self.worker);
        assert(!self.worker.join());
        assert(!self.worker.waitForStartup());
        assert(self.worker.markReady());
        assert(!self.worker.markReady());
        std::unique_lock<std::mutex> lock(self.mutex);
        self.cv.wait(lock, [&] { return self.stopping; });
        self.exited.store(true);
        return nullptr;
    }
};
int main() {
    RendererWorkerLifecycle fail;
    assert(!fail.markReady());
    assert(!fail.start(earlyExit, &fail, failCreate));
    assert(!fail.hasThread() && !fail.waitForStartup() && fail.join());

    RendererWorkerLifecycle early;
    assert(early.start(earlyExit, &early));
    assert(!early.waitForStartup() && early.hasThread());
    assert(!early.join(failJoin) && early.hasThread());
    assert(early.join() && !early.hasThread() && early.join());
    assert(!early.start(earlyExit, &early));

    Run run;
    assert(run.worker.start(Run::entry, &run));
    assert(run.worker.waitForStartup() && run.worker.hasThread());
    assert(!run.worker.start(Run::entry, &run));
    assert(!run.worker.join(failJoin) && run.worker.hasThread());
    assert(!run.exited.load());
    {
        std::lock_guard<std::mutex> lock(run.mutex);
        run.stopping = true;
        run.cv.notify_all();
    }
    assert(run.worker.join() && run.exited.load() && !run.worker.hasThread());
    assert(!currentRendererWorker && run.worker.join());
}
