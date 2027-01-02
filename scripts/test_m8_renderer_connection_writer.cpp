#include "m8-renderer-connection-writer.h"
#include <array>
#include <cassert>
#include <cerrno>
#include <cstring>
#include <thread>
#include <unistd.h>
#include <vector>

using anvildesk_m8::RendererConnectionWriter;
struct Header { int id; int length; };
static void receiveExact(int fd, void* data, std::size_t size) {
    auto* bytes = static_cast<char*>(data);
    while (size) {
        auto n = recv(fd, bytes, size, 0);
        assert(n > 0);
        bytes += n;
        size -= static_cast<std::size_t>(n);
    }
}
int main() {
    RendererConnectionWriter writer;
    int p[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, p) == 0);
    const int oldFd = p[0];
    assert(writer.publish(oldFd, 1) && writer.matches(oldFd, 1));
    assert(!writer.publish(oldFd, 2));
    // Concurrent GPU-like and JNI-like producers; payloads cannot interleave.
    auto producer = [&](int id) {
        Header h{id, 16};
        std::array<char, 16> payload;
        payload.fill(static_cast<char>(id));
        for (int i = 0; i < 32; ++i)
            assert(writer.sendFrame(1, &h, sizeof(h), payload.data(), payload.size()));
    };
    std::thread a(producer, 1), b(producer, 2);
    int received[3]{};
    for (int i = 0; i < 64; ++i) {
        Header h{};
        receiveExact(p[1], &h, sizeof(h));
        assert(h.id == 1 || h.id == 2);
        assert(h.length == 16);
        std::array<char, 16> payload;
        receiveExact(p[1], payload.data(), payload.size());
        for (char v : payload) assert(v == h.id);
        ++received[h.id];
    }
    a.join(); b.join();
    assert(received[1] == 32 && received[2] == 32);
    assert(writer.revoke(oldFd, 1) && !writer.generation());
    close(p[0]); close(p[1]);
    // Reuse the exact descriptor number with a new generation (ABA test).
    int next[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, next) == 0);
    assert(next[0] == oldFd); // lowest available descriptor on Linux
    assert(!writer.publish(next[0], 1));
    assert(writer.publish(next[0], 2));
    const Header h{2, 0};
    assert(!writer.sendFrame(1, &h, sizeof(h)));
    assert(!writer.revoke(next[0], 1));
    char c;
    assert(recv(next[1], &c, 1, MSG_DONTWAIT) == -1 && errno == EAGAIN);
    assert(writer.sendFrame(2, &h, sizeof(h)));
    Header got{};
    receiveExact(next[1], &got, sizeof(got));
    assert(got.id == 2);
    // A full or partial nonblocking send must revoke the binding, not
    // permit later frames to follow a truncated payload.
    int small = 1024;
    assert(setsockopt(next[0], SOL_SOCKET, SO_SNDBUF, &small, sizeof(small)) == 0);
    std::vector<char> large(1024 * 1024, 'x');
    assert(!writer.sendFrame(2, &h, sizeof(h), large.data(), large.size()));
    assert(!writer.generation() && !writer.sendFrame(2, &h, sizeof(h)));
    assert(writer.revoke(next[0], 2));
    close(next[0]); close(next[1]);
    // Peer closed: no SIGPIPE; admission is closed on error.
    int last[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, last) == 0);
    assert(writer.publish(last[0], 3));
    close(last[1]);
    assert(!writer.sendFrame(3, &h, sizeof(h)) && !writer.generation());
    close(last[0]);
    // Verify the Lorie bootstrap wire format, including SCM_RIGHTS.
    int bootstrap[2], pipeFds[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, bootstrap) == 0);
    assert(pipe(pipeFds) == 0);
    assert(writer.bootstrapAndPublish(bootstrap[0], 4, &h, sizeof(h), pipeFds[0]));
    receiveExact(bootstrap[1], &got, sizeof(got));
    assert(got.id == h.id);
    char marker = 0;
    iovec iov{&marker, 1};
    alignas(cmsghdr) unsigned char control[CMSG_SPACE(sizeof(int))]{};
    msghdr msg{};
    msg.msg_iov = &iov;
    msg.msg_iovlen = 1;
    msg.msg_control = control;
    msg.msg_controllen = sizeof(control);
    assert(recvmsg(bootstrap[1], &msg, 0) == 1 && marker == '!');
    auto* cmsg = CMSG_FIRSTHDR(&msg);
    assert(cmsg && cmsg->cmsg_level == SOL_SOCKET && cmsg->cmsg_type == SCM_RIGHTS);
    int receivedFd = -1;
    std::memcpy(&receivedFd, CMSG_DATA(cmsg), sizeof(receivedFd));
    assert(receivedFd >= 0);
    assert(write(pipeFds[1], "Q", 1) == 1);
    assert(read(receivedFd, &marker, 1) == 1 && marker == 'Q');
    close(receivedFd); close(pipeFds[0]); close(pipeFds[1]);
    assert(writer.revoke(bootstrap[0], 4));
    close(bootstrap[0]); close(bootstrap[1]);
}
