#pragma once

#include <condition_variable>
#include <exception>
#include <mutex>
#include <pthread.h>

namespace anvildesk_m8 {
class RendererWorkerLifecycle;
inline thread_local const RendererWorkerLifecycle* currentRendererWorker = nullptr;

// One owner starts and retires an actual pthread. Readiness is distinct
// from creation; early return is distinct from a successful join.
class RendererWorkerLifecycle final {
public:
    using Entry = void* (*)(void*);
    using CreateFn = int (*)(pthread_t*, const pthread_attr_t*, Entry, void*);
    using JoinFn = int (*)(pthread_t, void**);
    RendererWorkerLifecycle() = default;
    RendererWorkerLifecycle(const RendererWorkerLifecycle&) = delete;
    RendererWorkerLifecycle& operator=(const RendererWorkerLifecycle&) = delete;
    ~RendererWorkerLifecycle() {
        if (created_) std::terminate();
    }
    bool start(Entry entry, void* arg, CreateFn create = pthread_create) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (startedOnce_ || !entry || !create) return false;
        entry_ = entry;
        arg_ = arg;
        if (create(&thread_, nullptr, &run, this) != 0) return false;
        created_ = startedOnce_ = true;
        return true;
    }
    bool waitForStartup() {
        if (currentRendererWorker == this) return false;
        std::unique_lock<std::mutex> lock(mutex_);
        if (!created_) return false;
        changed_.wait(lock, [&] { return ready_ || exited_; });
        return ready_ && !exited_;
    }
    bool markReady() {
        std::lock_guard<std::mutex> lock(mutex_);
        if (currentRendererWorker != this || !created_ || ready_ || exited_) return false;
        ready_ = true;
        changed_.notify_all();
        return true;
    }
    bool hasThread() const {
        std::lock_guard<std::mutex> lock(mutex_);
        return created_;
    }
    // Only after the caller has signaled the worker to stop. No mutex is
    // held across join; retain ownership on error and allow an owner retry.
    bool join(JoinFn joinThread = pthread_join) {
        pthread_t thread;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (!created_) return true;
            if (!joinThread || joining_ || currentRendererWorker == this ||
                pthread_equal(thread_, pthread_self())) return false;
            joining_ = true;
            thread = thread_;
        }
        const int rc = joinThread(thread, nullptr);
        std::lock_guard<std::mutex> lock(mutex_);
        joining_ = false;
        if (rc != 0) return false;
        created_ = false;
        return true;
    }
private:
    static void* run(void* opaque) {
        auto* self = static_cast<RendererWorkerLifecycle*>(opaque);
        currentRendererWorker = self;
        void* result = self->entry_(self->arg_);
        {
            std::lock_guard<std::mutex> lock(self->mutex_);
            self->exited_ = true;
            self->changed_.notify_all();
        }
        currentRendererWorker = nullptr;
        return result;
    }
    mutable std::mutex mutex_;
    std::condition_variable changed_;
    pthread_t thread_{};
    Entry entry_ = nullptr;
    void* arg_ = nullptr;
    bool created_ = false, startedOnce_ = false, ready_ = false,
         exited_ = false, joining_ = false;
};
} // namespace anvildesk_m8
