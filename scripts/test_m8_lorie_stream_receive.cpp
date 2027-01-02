#include "m8-lorie-stream-receive.h"
#include <cassert>
#include <chrono>
#include <dirent.h>
#include <thread>
#include <vector>
#include <array>

static void pair(int p[2]) { assert(socketpair(AF_UNIX, SOCK_STREAM, 0, p) == 0); }
static void sendFds(int fd, char marker, const std::vector<int>& fds) {
    iovec piece{&marker, 1};
    std::vector<unsigned char> storage(CMSG_SPACE(fds.size() * sizeof(int)));
    msghdr msg{};
    msg.msg_iov = &piece;
    msg.msg_iovlen = 1;
    msg.msg_control = storage.data();
    msg.msg_controllen = storage.size();
    auto* c = CMSG_FIRSTHDR(&msg);
    assert(c);
    c->cmsg_level = SOL_SOCKET;
    c->cmsg_type = SCM_RIGHTS;
    c->cmsg_len = CMSG_LEN(fds.size() * sizeof(int));
    memcpy(CMSG_DATA(c), fds.data(), fds.size() * sizeof(int));
    assert(sendmsg(fd, &msg, 0) == 1);
}
static int fdCount() {
    DIR* dir = opendir("/proc/self/fd");
    assert(dir);
    int count = 0;
    while (readdir(dir)) ++count;
    closedir(dir);
    return count;
}
int main() {
    int p[2];
    pair(p);
    std::thread fragment([&] {
        assert(write(p[1], "ab", 2) == 2);
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
        assert(write(p[1], "cdef", 4) == 4);
    });
    char bytes[6]{};
    assert(m8_lorie_read_exact(p[0], bytes, sizeof(bytes), m8_lorie_deadline(1000)));
    assert(!memcmp(bytes, "abcdef", sizeof(bytes)));
    fragment.join();
    assert(write(p[1], "x", 1) == 1);
    close(p[1]);
    assert(!m8_lorie_read_exact(p[0], bytes, 2, m8_lorie_deadline(1000)));
    close(p[0]);
    pair(p);
    auto started = std::chrono::steady_clock::now();
    assert(!m8_lorie_read_exact(p[0], bytes, 1, m8_lorie_deadline(40)));
    assert(std::chrono::steady_clock::now() - started < std::chrono::seconds(1));
    std::thread stop([&] {
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
        assert(shutdown(p[0], SHUT_RDWR) == 0);
    });
    assert(!m8_lorie_read_exact(p[0], bytes, 1, m8_lorie_deadline(1000)));
    stop.join();
    close(p[0]); close(p[1]);

    pair(p);
    int pipefd[2]; assert(pipe(pipefd) == 0);
    const int baseline = fdCount();
    sendFds(p[1], '!', {pipefd[0]});
    int accepted = m8_lorie_recv_fd(p[0], m8_lorie_deadline(1000));
    assert(accepted >= 0 && (fcntl(accepted, F_GETFD) & FD_CLOEXEC));
    assert(write(pipefd[1], "z", 1) == 1);
    char c;
    assert(read(accepted, &c, 1) == 1 && c == 'z');
    close(accepted);
    assert(fdCount() == baseline);
    sendFds(p[1], '?', {pipefd[0]});
    assert(m8_lorie_recv_fd(p[0], m8_lorie_deadline(1000)) == -1);
    assert(fdCount() == baseline);
    sendFds(p[1], '!', {pipefd[0], pipefd[1]});
    assert(m8_lorie_recv_fd(p[0], m8_lorie_deadline(1000)) == -1);
    assert(fdCount() == baseline);
    sendFds(p[1], '!', std::vector<int>(32, pipefd[0]));
    assert(m8_lorie_recv_fd(p[0], m8_lorie_deadline(1000)) == -1);
    assert(fdCount() == baseline);
    sendFds(p[1], '!', {pipefd[0]});
    assert(!m8_lorie_read_exact(p[0], &c, 1, m8_lorie_deadline(1000)));
    assert(fdCount() == baseline);
    assert(write(p[1], "!", 1) == 1);
    assert(m8_lorie_recv_fd(p[0], m8_lorie_deadline(1000)) == -1);
    assert(fdCount() == baseline);
    close(pipefd[0]); close(pipefd[1]); close(p[0]); close(p[1]);
    size_t size;
    assert(m8_lorie_layout_bytes(1920, 1080, 2048, &size) && size == 2048u * 1080u * 4u);
    assert(!m8_lorie_layout_bytes(-1, 1080, 2048, &size));
    assert(!m8_lorie_layout_bytes(1920, 1080, 1900, &size));
    assert(!m8_lorie_layout_bytes(16384, 16384, 16384, &size));
    assert(!m8_lorie_layout_bytes(INT_MAX, INT_MAX, INT_MAX, &size));
    assert(m8_lorie_extent_contains(8192, 4096, 4096));
    assert(!m8_lorie_extent_contains(8192, 4096, 4097));
    assert(!m8_lorie_extent_contains(8192, UINT64_MAX, 1));
}
