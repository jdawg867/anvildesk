#pragma once
#include "m8-lorie-stream-send.h"
#include <atomic>
#include <array>
#include <mutex>
#include <cstdint>

namespace anvildesk_m8 {
class ServerConnection final {
public:
    struct Ticket { int fd = -1; uintptr_t generation = 0; };
    static constexpr size_t kMaxRegistered = 4096;
    enum class Phase { Empty, Active, Failed, Retiring };

    // Takes ownership only on success. The input registration receives
    // generation as its opaque token, never a pointer to transient memory.
    Ticket publish(int fd) {
        std::lock_guard<std::mutex> lock(mutex_);
        int flags = fd < 0 ? -1 : fcntl(fd, F_GETFL);
        int descriptor = fd < 0 ? -1 : fcntl(fd, F_GETFD);
        if (phase_ != Phase::Empty || flags < 0 || !(flags & O_NONBLOCK) ||
            descriptor < 0 || !(descriptor & FD_CLOEXEC) || sequence_ == UINTPTR_MAX) return {};
        ticket_ = {fd, ++sequence_};
        phase_ = Phase::Active; connected_.store(true, std::memory_order_release);
        return ticket_;
    }
    bool connected() const { return connected_.load(std::memory_order_acquire); }
    Ticket activeTicket() const {
        std::lock_guard<std::mutex> lock(mutex_);
        return phase_ == Phase::Active ? ticket_ : Ticket{};
    }
    bool current(Ticket t) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return same(t);
    }
    bool active(Ticket t) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return same(t) && phase_ == Phase::Active;
    }
    bool alive() const {
        std::lock_guard<std::mutex> lock(mutex_);
        if (phase_ != Phase::Active) return false;
        pollfd p{ticket_.fd, POLLIN | POLLRDHUP | POLLHUP | POLLERR, 0};
        int rc = poll(&p, 1, 0);
        return rc >= 0 && !(p.revents & (POLLRDHUP | POLLHUP | POLLERR | POLLNVAL));
    }
    // Only data-transfer callbacks may run under this lock, never X/Java
    // callbacks, registration/unregistration or external owner operations.
    template<class Transfer>
    bool transmit(Ticket t, Transfer transfer) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!same(t) || phase_ != Phase::Active) return false;
        if (transfer(ticket_.fd, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS))) return true;
        failLocked(); return false;
    }
    template<class Transfer>
    bool registerBuffer(Ticket t, uint64_t id, Transfer transfer) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!same(t) || phase_ != Phase::Active) return false;
        if (!id) { failLocked(); return false; }
        for (size_t i=0;i<count_;++i) if (ids_[i]==id) return true;
        if (count_ == ids_.size() || !transfer(ticket_.fd, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS))) {
            failLocked(); return false;
        }
        ids_[count_++] = id; return true;
    }
    template<class Transfer>
    bool unregisterBuffer(Ticket t, uint64_t id, Transfer transfer) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!same(t) || phase_ != Phase::Active) return false;
        for (size_t i=0;i<count_;++i) if (ids_[i]==id) {
            if (!transfer(ticket_.fd, m8_lorie_deadline(M8_LORIE_EVENT_TIMEOUT_MS))) {
                failLocked(); return false;
            }
            ids_[i] = ids_[--count_]; return true;
        }
        return true;
    }
    bool abort(Ticket t) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!same(t) || phase_ != Phase::Active) return false;
        failLocked(); return true;
    }
    // Called by the sole input callback on EOF/error. Admission closes
    // before unregister, while the numeric fd is still held by this slot.
    bool beginRetirement(Ticket t) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!same(t) || phase_ == Phase::Retiring) return false;
        phase_ = Phase::Retiring; connected_.store(false, std::memory_order_release);
        (void)shutdown(ticket_.fd, SHUT_RDWR); return true;
    }
    bool retiring(uintptr_t generation) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return generation && ticket_.generation == generation && phase_ == Phase::Retiring;
    }
    // Only the queued X-server owner may call after input unregistration.
    // If queuing fails, keep the retired slot and descriptor quarantined.
    bool finishRetirement(uintptr_t generation) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!generation || ticket_.generation != generation || phase_ != Phase::Retiring) return false;
        (void)close(ticket_.fd); // Linux close: do not retry a numeric fd
        ticket_ = {}; count_ = 0; phase_ = Phase::Empty; return true;
    }
private:
    bool same(Ticket t) const {
        return t.generation && t.fd >= 0 && t.generation == ticket_.generation && t.fd == ticket_.fd;
    }
    void failLocked() {
        phase_ = Phase::Failed; connected_.store(false, std::memory_order_release);
        (void)shutdown(ticket_.fd, SHUT_RDWR);
    }
    mutable std::mutex mutex_;
    Ticket ticket_{};
    uintptr_t sequence_ = 0;
    Phase phase_ = Phase::Empty;
    std::atomic<bool> connected_{false};
    std::array<uint64_t, kMaxRegistered> ids_{};
    size_t count_ = 0;
};
} // namespace anvildesk_m8
