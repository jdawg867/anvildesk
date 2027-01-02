#pragma once
#include "m8-lorie-server-connection.h"
#include "m8-lorie-server-resources.h"
#include <new>
#include <type_traits>

namespace anvildesk_m8 {
// Static-storage-only, zero-initialized, no destructor or atexit callback.
// Placement construction is permitted only inside the private once callback.
// No destructor/replacement is executed even on retirement; process death owns
// reclamation. The ready acquire synchronizes publication of connection_.
class __attribute__((visibility("hidden"))) ServerConnectionSlot final {
    static_assert(std::is_nothrow_default_constructible<ServerConnection>::value,
                  "server connection construction must not throw");
    alignas(ServerConnection) unsigned char storage_[sizeof(ServerConnection)];
    ServerConnection *connection_;
    ServerConnection *get() const {
        return m8_lorie_server_resources_ready() ? connection_ : nullptr;
    }
public:
    using Ticket = ServerConnection::Ticket;
    bool prepare() {
        if (!m8_lorie_server_resources_preparing() || connection_) return false;
        connection_ = ::new (static_cast<void *>(storage_)) ServerConnection{};
        return true;
    }
    Ticket publish(int fd) { auto *p = get(); return p ? p->publish(fd) : Ticket{}; }
    bool connected() const { auto *p = get(); return p && p->connected(); }
    Ticket activeTicket() const { auto *p = get(); return p ? p->activeTicket() : Ticket{}; }
    bool current(Ticket t) const { auto *p = get(); return p && p->current(t); }
    bool active(Ticket t) const { auto *p = get(); return p && p->active(t); }
    bool alive() const { auto *p = get(); return p && p->alive(); }
    template<class Transfer>
    bool transmit(Ticket t, Transfer transfer) {
        auto *p = get(); return p && p->transmit(t, transfer);
    }
    template<class Transfer>
    bool registerBuffer(Ticket t, uint64_t id, Transfer transfer) {
        auto *p = get(); return p && p->registerBuffer(t, id, transfer);
    }
    template<class Transfer>
    bool unregisterBuffer(Ticket t, uint64_t id, Transfer transfer) {
        auto *p = get(); return p && p->unregisterBuffer(t, id, transfer);
    }
    bool abort(Ticket t) { auto *p = get(); return p && p->abort(t); }
    bool beginRetirement(Ticket t) { auto *p = get(); return p && p->beginRetirement(t); }
    bool retiring(uintptr_t g) const { auto *p = get(); return p && p->retiring(g); }
    bool finishRetirement(uintptr_t g) { auto *p = get(); return p && p->finishRetirement(g); }
};
static_assert(std::is_trivial<ServerConnectionSlot>::value, "slot must require no dynamic initialization or destruction");
} // namespace anvildesk_m8
