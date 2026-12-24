#include "m8-renderer-handle-registry.h"
#include <cassert>
#include <future>
#include <sys/socket.h>
#include <unistd.h>
#include <chrono>
using namespace std::chrono_literals;
struct Resource {
    explicit Resource(int fd) : fd(fd) {}
    ~Resource() { close(fd); }
    int fd;
};
int main() {
    using Registry = anvildesk_m8::RendererHandleRegistry<Resource>;
    Registry registry;
    int pair[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    auto h = registry.publish(std::make_shared<Resource>(pair[0]));
    std::promise<void> admitted;
    auto entered = admitted.get_future();
    auto read = std::async(std::launch::async, [&] {
        auto lease = registry.acquire(h);
        assert(lease);
        admitted.set_value();
        char byte;
        return recv(lease.get()->fd, &byte, 1, 0);
    });
    assert(entered.wait_for(2s) == std::future_status::ready);
    auto ticket = registry.closeAdmission(h);
    assert(ticket && !registry.acquire(h) && !registry.closeAdmission(h));
    // An unsuccessful interrupt must not destroy a live entry or republish it.
    assert(shutdown(-1, SHUT_RDWR) == -1);
    assert(ticket.get()->fd == pair[0]);
    assert(read.wait_for(30ms) == std::future_status::timeout);
    auto retry = std::move(ticket);
    assert(!ticket && retry);
    assert(shutdown(retry.get()->fd, SHUT_RDWR) == 0);
    auto resource = retry.takeAfterDrain();
    assert(resource && !retry && read.get() == 0);
    assert(!retry.takeAfterDrain());
    auto old = resource->fd;
    resource.reset();
    char byte;
    assert(recv(old, &byte, 1, MSG_DONTWAIT) == -1);
    close(pair[1]);
    assert(!registry.acquire(h));
}
