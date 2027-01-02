#pragma once

#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <mutex>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/uio.h>

namespace anvildesk_m8 {
// Borrows an fd from the serialized connection owner. That owner must
// revoke admission before shutdown/close and retain the fd until readers join.
// No Java/GPU/connection-owner callbacks while holding this mutex.
class RendererConnectionWriter final {
public:
    bool publish(int fd, std::uint64_t generation) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (fd < 0 || fd_ >= 0 || !generation || generation <= generation_)
            return false;
        fd_ = fd;
        generation_ = generation;
        return true;
    }
    // Exact upstream bootstrap: fixed event followed by one '!' byte
    // carrying the wakeup-condition fd. No writer admission until both
    // transmissions succeed. The passed fd is borrowed, not consumed.
    bool bootstrapAndPublish(int fd, std::uint64_t generation, const void* header,
                             std::size_t size, int passedFd) {
        if (fd < 0 || passedFd < 0 || !header || !size ||
            size > static_cast<std::size_t>((std::numeric_limits<ssize_t>::max)()))
            return false;
        std::lock_guard<std::mutex> lock(mutex_);
        if (fd_ >= 0 || !generation || generation <= generation_) return false;
        if (send(fd, header, size, MSG_DONTWAIT | MSG_NOSIGNAL) != static_cast<ssize_t>(size)) {
            (void)shutdown(fd, SHUT_RDWR);
            return false;
        }
        char marker = '!';
        iovec piece{&marker, 1};
        alignas(cmsghdr) unsigned char control[CMSG_SPACE(sizeof(int))]{};
        msghdr message{};
        message.msg_iov = &piece;
        message.msg_iovlen = 1;
        message.msg_control = control;
        message.msg_controllen = sizeof(control);
        auto* cmsg = CMSG_FIRSTHDR(&message);
        cmsg->cmsg_level = SOL_SOCKET;
        cmsg->cmsg_type = SCM_RIGHTS;
        cmsg->cmsg_len = CMSG_LEN(sizeof(int));
        std::memcpy(CMSG_DATA(cmsg), &passedFd, sizeof(passedFd));
        if (sendmsg(fd, &message, MSG_DONTWAIT | MSG_NOSIGNAL) != 1) {
            (void)shutdown(fd, SHUT_RDWR);
            return false;
        }
        generation_ = generation;
        fd_ = fd;
        return true;
    }
    std::uint64_t generation() const {
        std::lock_guard<std::mutex> lock(mutex_);
        return fd_ >= 0 ? generation_ : 0;
    }
    bool matches(int fd, std::uint64_t generation) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return fd_ >= 0 && fd_ == fd && generation_ == generation;
    }
    // The owner may revoke an unpublished or already-failed binding.
    // A stale generation can never revoke a currently live binding.
    bool revoke(int fd, std::uint64_t generation) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (fd_ < 0) return true;
        if (fd_ != fd || generation_ != generation) return false;
        fd_ = -1;
        return true;
    }
    // Fail the matching mapped graphics generation, never a replacement.
    // The external owner still holds and closes this borrowed fd after join.
    bool abortGeneration(std::uint64_t expected) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!expected || fd_ < 0 || generation_ != expected) return false;
        (void)shutdown(fd_, SHUT_RDWR);
        fd_ = -1;
        return true;
    }
    // One serialized, nonblocking stream transaction (header + payload).
    // On partial send or backpressure abandon the connection, not the rest
    // of the frame. The external owner still closes only after reader join.
    bool sendFrame(std::uint64_t expected, const void* header, std::size_t headerSize,
                   const void* payload = nullptr, std::size_t payloadSize = 0) {
        if (!header || !headerSize || (payloadSize && !payload)) return false;
        const auto limit = static_cast<std::size_t>((std::numeric_limits<ssize_t>::max)());
        if (headerSize > limit || payloadSize > limit - headerSize) return false;
        std::lock_guard<std::mutex> lock(mutex_);
        if (!expected || fd_ < 0 || generation_ != expected) return false;
        iovec pieces[2] = {
            {const_cast<void*>(header), headerSize},
            {const_cast<void*>(payload), payloadSize}
        };
        msghdr message{};
        message.msg_iov = pieces;
        message.msg_iovlen = payloadSize ? 2 : 1;
        // No indefinite EINTR retry. Treat a failed transaction as a
        // broken stream; MSG_NOSIGNAL prevents process-wide SIGPIPE.
        const ssize_t sent = sendmsg(fd_, &message, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (sent == static_cast<ssize_t>(headerSize + payloadSize)) return true;
        (void)shutdown(fd_, SHUT_RDWR);
        fd_ = -1;
        return false;
    }
private:
    mutable std::mutex mutex_;
    int fd_ = -1;
    std::uint64_t generation_ = 0;
};
} // namespace anvildesk_m8
