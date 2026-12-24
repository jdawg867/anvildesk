// M8-10D1: disposable executable, never JNI_OnLoad or libXlorie.
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "m8-native-call-watchdog.h"
#include <cerrno>
#include <climits>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __ANDROID__
#include <android/sharedmem.h>
#include <android/hardware_buffer.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#endif

namespace {
#define CHECK(expr) do { if (!(expr)) { std::fprintf(stderr, "M8_D1_FAIL:%s:%d: %s (errno=%d)\n", __FILE__, __LINE__, #expr, errno); return false; } } while (0)
constexpr unsigned childWaitMs = 15000, cleanupWaitMs = 3000;
constexpr uint32_t magic = 0x4d384431;
constexpr char readyByte = 'R', proceedByte = 'Q';

int64_t monotonic_ms() {
    timespec now{};
    if (clock_gettime(CLOCK_MONOTONIC, &now) || now.tv_sec < 0 ||
        static_cast<uint64_t>(now.tv_sec) > static_cast<uint64_t>(INT64_MAX / 1000 - 1)) return -1;
    return static_cast<int64_t>(now.tv_sec) * 1000 + now.tv_nsec / 1000000;
}
int64_t deadline(unsigned ms) {
    const auto now = monotonic_ms();
    return now < 0 || now > INT64_MAX - ms ? -1 : now + ms;
}
int remaining(int64_t end) {
    const auto now = monotonic_ms();
    if (now < 0 || end <= now) return 0;
    return end - now > INT_MAX ? INT_MAX : static_cast<int>(end - now);
}
struct Fd {
    int value = -1;
    Fd() = default;
    Fd(const Fd&) = delete;
    Fd& operator=(const Fd&) = delete;
    ~Fd() { reset(); }
    void reset(int next = -1) {
        if (value >= 0) (void)close(value); // never retry a potentially recycled FD
        value = next;
    }
};
bool make_pipe(Fd& readEnd, Fd& writeEnd) {
    int fds[2];
    if (pipe2(fds, O_CLOEXEC)) return false;
    readEnd.reset(fds[0]); writeEnd.reset(fds[1]);
    return true;
}
#ifdef __ANDROID__
bool make_socket(Fd& left, Fd& right) {
    int fds[2];
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, fds)) return false;
    left.reset(fds[0]); right.reset(fds[1]);
    return true;
}
#endif
bool byte_write(int fd, char byte) {
    ssize_t n;
    do { n = write(fd, &byte, 1); } while (n < 0 && errno == EINTR);
    return n == 1;
}
bool byte_read(int fd, char expected, bool eof = false) {
    const auto end = deadline(childWaitMs);
    while (int ms = remaining(end)) {
        pollfd item{fd, POLLIN, 0};
        int r = poll(&item, 1, ms);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0 || !(item.revents & (POLLIN | POLLHUP)) || (item.revents & POLLNVAL)) return false;
        char byte = 0;
        ssize_t n = read(fd, &byte, 1);
        if (n < 0 && errno == EINTR) continue;
        return eof ? n == 0 : n == 1 && byte == expected;
    }
    return false;
}
bool block_until_peer(int fd) {
    char byte = 0;
    ssize_t n;
    do { n = read(fd, &byte, 1); } while (n < 0 && errno == EINTR);
    return n == 1 && byte == proceedByte;
}

// Sole reaper in the parent. No PID from an external message is admitted.
// An unreaped child cannot have its PID recycled. Check waitpid before a
// forced signal; ECHILD means ownership is no longer proven, never kill.
class Child {
    enum class Observation { Running, Reaped, Invalid };
    pid_t pid_ = -1;
    int status_ = 0;
    bool reaped_ = false, lost_ = false;
    Observation observe() {
        if (reaped_) return Observation::Reaped;
        if (lost_ || pid_ <= 0) return Observation::Invalid;
        pid_t observed;
        do { observed = waitpid(pid_, &status_, WNOHANG); } while (observed < 0 && errno == EINTR);
        if (observed == pid_) { reaped_ = true; return Observation::Reaped; }
        if (observed == 0) return Observation::Running;
        lost_ = true;
        return Observation::Invalid;
    }
    bool wait(unsigned ms) {
        const auto end = deadline(ms);
        for (;;) {
            const auto result = observe();
            if (result == Observation::Reaped) return true;
            if (result == Observation::Invalid || !remaining(end)) return false;
            timespec delay{0, 10000000};
            (void)nanosleep(&delay, nullptr);
        }
    }
public:
    Child() = default;
    Child(const Child&) = delete;
    Child& operator=(const Child&) = delete;
    ~Child() {
        if (pid_ > 0 && !reaped_ && !forceReap()) {
            // Do not claim cleanup if even a killed child cannot be reaped.
            // The child has PDEATHSIG; the outer runner is disposable too.
            std::fputs("M8_D1_CHILD_REAP_FAILED\n", stderr);
            _exit(2);
        }
    }
    bool spawn(const char* mode, const int* fds, unsigned count) {
        if (pid_ > 0 || !mode || count > 3 || (count && !fds)) return false;
        char numbers[3][24]{};
        char* argv[7]{const_cast<char*>("/proc/self/exe"), const_cast<char*>("--child"),
                      const_cast<char*>(mode), nullptr, nullptr, nullptr, nullptr};
        for (unsigned i = 0; i < count; ++i) {
            if (fds[i] < 0 || fcntl(fds[i], F_GETFD) < 0) return false;
            for (unsigned j = 0; j < i; ++j) if (fds[j] == fds[i]) return false;
            int n = std::snprintf(numbers[i], sizeof(numbers[i]), "%d", fds[i]);
            if (n <= 0 || static_cast<size_t>(n) >= sizeof(numbers[i])) return false;
            argv[3 + i] = numbers[i];
        }
        const pid_t parent = getpid();
        pid_t child = fork();
        if (child == 0) {
            // Parent never initializes the watchdog, EGL, or AHB. Child
            // immediately execs: no inherited monitor or driver state.
            if (prctl(PR_SET_PDEATHSIG, static_cast<unsigned long>(SIGKILL), 0UL, 0UL, 0UL) || getppid() != parent) _exit(127);
            for (unsigned i = 0; i < count; ++i)
                if (fcntl(fds[i], F_SETFD, 0) < 0) _exit(127);
            execv("/proc/self/exe", argv);
            _exit(127);
        }
        if (child < 0) return false;
        pid_ = child;
        return true;
    }
    bool running() { return observe() == Observation::Running; }
    bool reaped() const { return reaped_; }
    bool expectExit(int code, unsigned ms = childWaitMs) {
        if (!wait(ms)) return false;
        if (!WIFEXITED(status_) || WEXITSTATUS(status_) != code) {
            std::fprintf(stderr, "M8_D1_CHILD_UNEXPECTED pid=%d wait_status=%d expected_exit=%d\n",
                         static_cast<int>(pid_), status_, code);
            return false;
        }
        return true;
    }
    bool forceReap() {
        const auto state = observe();
        if (state == Observation::Reaped) return true;
        if (state != Observation::Running) return false;
        if (kill(pid_, SIGKILL) < 0 && errno != ESRCH) return false;
        return wait(cleanupWaitMs);
    }
    bool expectKilled() {
        return reaped_ && WIFSIGNALED(status_) && WTERMSIG(status_) == SIGKILL;
    }
};

struct Shared {
    pthread_mutex_t mutex;
    uint32_t marker;
    uint32_t generation;
    uint32_t result;
};
struct Mapping {
    Fd fd;
    Shared* data = nullptr;
    Mapping() = default;
    Mapping(const Mapping&) = delete;
    Mapping& operator=(const Mapping&) = delete;
    ~Mapping() { if (data) (void)munmap(data, sizeof(Shared)); }
    bool create(uint32_t generation) {
        if (fd.value >= 0 || !generation) return false;
#ifdef __ANDROID__
        fd.reset(ASharedMemory_create("anvildesk-m8-d1", sizeof(Shared)));
#else
        fd.reset(memfd_create("anvildesk-m8-d1", MFD_CLOEXEC));
        if (fd.value >= 0 && ftruncate(fd.value, sizeof(Shared))) return false;
#endif
        if (fd.value < 0 || fcntl(fd.value, F_SETFD, FD_CLOEXEC)) return false;
        if (!attach(fd.value)) return false;
        pthread_mutexattr_t attr;
        if (pthread_mutexattr_init(&attr)) return false;
        int rc = pthread_mutexattr_setpshared(&attr, PTHREAD_PROCESS_SHARED);
        if (!rc) rc = pthread_mutex_init(&data->mutex, &attr); // ordinary, never reset
        if (pthread_mutexattr_destroy(&attr) || rc) return false;
        data->marker = magic;
        data->generation = generation;
        data->result = 0;
        return true;
    }
    bool attach(int handle) {
        void* p = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED, handle, 0);
        if (p == MAP_FAILED || !p) {
            if (!p) (void)munmap(p, sizeof(Shared));
            return false;
        }
        data = static_cast<Shared*>(p);
        return true;
    }
    bool matches(uint32_t generation) const {
        return data && data->marker == magic && data->generation == generation;
    }
};
bool mutexBusy(Shared* data) {
    int rc = pthread_mutex_trylock(&data->mutex);
    if (rc == 0) {
        // Negative control: only release a mutex that this caller acquired.
        (void)pthread_mutex_unlock(&data->mutex);
        return false;
    }
    return rc == EBUSY;
}
bool child_owner(const int* fds) {
    Mapping old;
    CHECK(old.attach(fds[0]) && old.matches(1));
    CHECK(!pthread_mutex_lock(&old.data->mutex));
    CHECK(byte_write(fds[1], readyByte));
    (void)close(fds[1]);
    M8_NATIVE_SCOPE(watch, M8_NATIVE_CPU_MAPPING, 800);
    // Exact acquired lock stays owned. The watchdog must stop this process;
    // unexpected EOF or a byte is not a substitute for that death.
    (void)block_until_peer(fds[2]);
    return false;
}
bool child_peer(const int* fds) {
    Mapping old;
    CHECK(old.attach(fds[0]) && old.matches(1) && mutexBusy(old.data));
    CHECK(byte_write(fds[1], readyByte));
    (void)close(fds[1]); // parent observes EOF but this peer remains alive
    CHECK(block_until_peer(fds[2]));
    CHECK(old.matches(1) && mutexBusy(old.data));
    return true;
}
bool child_fresh(const int* fds) {
    Mapping fresh;
    CHECK(fresh.attach(fds[0]) && fresh.matches(2));
    M8_NATIVE_SCOPE(watch, M8_NATIVE_CONTROL, M8_NATIVE_CONTROL_MS);
    CHECK(!pthread_mutex_lock(&fresh.data->mutex));
    fresh.data->result = 0xD1;
    CHECK(!pthread_mutex_unlock(&fresh.data->mutex));
    return true;
}
bool child_stubborn(const int* fds) {
    CHECK(byte_write(fds[0], readyByte));
    (void)close(fds[0]);
    (void)block_until_peer(fds[1]); // no watchdog in negative-control child
    return false;
}

bool process_probe() {
    Mapping old, fresh;
    Fd ownerReadyRead, ownerReadyWrite, ownerHoldRead, ownerHoldWrite;
    Fd peerReadyRead, peerReadyWrite, peerHoldRead, peerHoldWrite;
    Child owner, peer, next;
    CHECK(old.create(1) && make_pipe(ownerReadyRead, ownerReadyWrite) &&
          make_pipe(ownerHoldRead, ownerHoldWrite) &&
          make_pipe(peerReadyRead, peerReadyWrite) &&
          make_pipe(peerHoldRead, peerHoldWrite));
    const int ownerFds[]{old.fd.value, ownerReadyWrite.value, ownerHoldRead.value};
    CHECK(owner.spawn("owner", ownerFds, 3));
    ownerReadyWrite.reset(); ownerHoldRead.reset();
    CHECK(byte_read(ownerReadyRead.value, readyByte));
    const int peerFds[]{old.fd.value, peerReadyWrite.value, peerHoldRead.value};
    CHECK(peer.spawn("peer", peerFds, 3));
    peerReadyWrite.reset(); peerHoldRead.reset();
    CHECK(byte_read(peerReadyRead.value, readyByte) && byte_read(peerReadyRead.value, 0, true));
    CHECK(owner.expectExit(M8_NATIVE_CPU_MAPPING));
    CHECK(owner.reaped() && peer.running() && !peer.reaped() && mutexBusy(old.data));
    // No successor admission on transport EOF or merely the first owner death.
    std::puts("M8_D1_EOF_NOT_QUIESCENCE=PASS");
    CHECK(byte_write(peerHoldWrite.value, proceedByte) && peer.expectExit(0));
    CHECK(owner.reaped() && peer.reaped() && old.matches(1) && mutexBusy(old.data));
    std::puts("M8_D1_EXACT_CHILD_REAP=PASS");
    // Keep old backing alive while creating the genuinely independent map.
    // Do not destroy, reinitialize or unlock the old dead-owner mutex.
    CHECK(fresh.create(2) && fresh.data != old.data && fresh.matches(2) && old.matches(1));
    const int freshFds[]{fresh.fd.value};
    CHECK(next.spawn("fresh", freshFds, 1) && next.expectExit(0));
    CHECK(next.reaped() && pthread_mutex_lock(&fresh.data->mutex) == 0);
    const bool freshWritten = fresh.data->result == 0xD1;
    CHECK(pthread_mutex_unlock(&fresh.data->mutex) == 0);
    CHECK(freshWritten && old.data->result == 0 && mutexBusy(old.data));
    std::puts("M8_D1_FRESH_MAPPING_AFTER_REAP=PASS");
    return true;
}
bool forced_reap_probe() {
    Fd readyRead, readyWrite, holdRead, holdWrite;
    Child child;
    CHECK(make_pipe(readyRead, readyWrite) && make_pipe(holdRead, holdWrite));
    const int handles[]{readyWrite.value, holdRead.value};
    CHECK(child.spawn("stubborn", handles, 2));
    readyWrite.reset(); holdRead.reset();
    CHECK(byte_read(readyRead.value, readyByte));
    CHECK(child.running() && !child.expectExit(0, 100) && child.running());
    CHECK(child.forceReap() && child.expectKilled());
    std::puts("M8_D1_SUPERVISOR_FORCED_REAP=PASS");
    return true;
}

#ifdef __ANDROID__
constexpr uint32_t ahbWidth = 16, ahbHeight = 8;
struct HardwareBuffer {
    AHardwareBuffer* value = nullptr;
    ~HardwareBuffer() {
        if (value) {
            M8_NATIVE_SCOPE(releaseWatch, M8_NATIVE_RESOURCE, M8_NATIVE_RESOURCE_MS);
            AHardwareBuffer_release(value);
        }
    }
};
uint32_t pixel(uint32_t x, uint32_t y) {
    return 0xff000000u | (y << 8) | x;
}
bool cpu_pattern(AHardwareBuffer* buffer, bool write) {
    CHECK(buffer);
    M8_NATIVE_SCOPE(mapWatch, M8_NATIVE_CPU_MAPPING, M8_NATIVE_MAP_MS);
    AHardwareBuffer_Desc d{};
    AHardwareBuffer_describe(buffer, &d);
    CHECK(d.width == ahbWidth && d.height == ahbHeight && d.layers == 1 &&
          d.stride >= ahbWidth && d.stride <= 32768 &&
          d.format == AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM);
    void* data = nullptr;
    CHECK(AHardwareBuffer_lock(buffer, write ? AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN :
        AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN, -1, nullptr, &data) == 0);
    bool ok = data && reinterpret_cast<uintptr_t>(data) % alignof(uint32_t) == 0;
    if (ok) {
        auto* words = static_cast<uint32_t*>(data);
        for (uint32_t y = 0; y < ahbHeight; ++y) {
            for (uint32_t x = 0; x < ahbWidth; ++x) {
                uint32_t& value = words[static_cast<size_t>(y) * d.stride + x];
                if (write) value = pixel(x, y);
                else if (value != pixel(x, y)) ok = false;
            }
        }
    }
    // A failed unlock is unknown mapping ownership. No normal release.
    if (AHardwareBuffer_unlock(buffer, nullptr) != 0) _exit(3);
    return ok;
}
bool child_ahb_send(const int* fds) {
    HardwareBuffer owned;
    {
        M8_NATIVE_SCOPE(allocateWatch, M8_NATIVE_RESOURCE, M8_NATIVE_RESOURCE_MS);
        AHardwareBuffer_Desc d{};
        d.width = ahbWidth; d.height = ahbHeight; d.layers = 1;
        d.format = AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM;
        d.usage = AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN | AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN |
                  AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE;
        if (AHardwareBuffer_allocate(&d, &owned.value) != 0 || !owned.value)
            _exit(5); // failed allocation is not successful ownership
    }
    CHECK(cpu_pattern(owned.value, true));
    CHECK(byte_write(fds[1], readyByte)); // exclude preparation from transfer window
    (void)close(fds[1]);
    CHECK(byte_read(fds[2], proceedByte));
    {
        M8_NATIVE_SCOPE(sendWatch, M8_NATIVE_TRANSFER, M8_NATIVE_TRANSFER_MS);
        CHECK(AHardwareBuffer_sendHandleToUnixSocket(owned.value, fds[0]) == 0);
    }
    return true; // releases sender's reference before exact child exit
}
bool child_ahb_receive(const int* fds) {
    HardwareBuffer owned;
    {
        M8_NATIVE_SCOPE(receiveWatch, M8_NATIVE_TRANSFER, M8_NATIVE_TRANSFER_MS);
        if (AHardwareBuffer_recvHandleFromUnixSocket(fds[0], &owned.value) != 0 || !owned.value)
            _exit(4); // partial native ownership is not known
    }
    (void)close(fds[0]);
    CHECK(byte_write(fds[1], readyByte));
    (void)close(fds[1]);
    CHECK(byte_read(fds[2], proceedByte)); // supervisor reaped sender first
    CHECK(cpu_pattern(owned.value, false));
    return true;
}
bool ahb_probe() {
    Fd sendFd, receiveFd, readyRead, readyWrite, gateRead, gateWrite;
    Fd sendReadyRead, sendReadyWrite, sendGateRead, sendGateWrite;
    Child sender, receiver;
    CHECK(make_socket(sendFd, receiveFd) && make_pipe(readyRead, readyWrite) &&
          make_pipe(gateRead, gateWrite) && make_pipe(sendReadyRead, sendReadyWrite) &&
          make_pipe(sendGateRead, sendGateWrite));
    const int sendFds[]{sendFd.value, sendReadyWrite.value, sendGateRead.value};
    CHECK(sender.spawn("ahb-send", sendFds, 3));
    sendFd.reset(); sendReadyWrite.reset(); sendGateRead.reset();
    CHECK(byte_read(sendReadyRead.value, readyByte));
    const int receiveFds[]{receiveFd.value, readyWrite.value, gateRead.value};
    CHECK(receiver.spawn("ahb-receive", receiveFds, 3));
    receiveFd.reset(); readyWrite.reset(); gateRead.reset();
    CHECK(byte_write(sendGateWrite.value, proceedByte));
    CHECK(byte_read(readyRead.value, readyByte) && sender.expectExit(0));
    CHECK(sender.reaped() && receiver.running() && byte_write(gateWrite.value, proceedByte));
    CHECK(receiver.expectExit(0));
    std::puts("M8_D1_ANDROID_AHB_HANDLE_TRANSFER=PASS");
    return true;
}
bool extension_present(const char* extensions, const char* wanted) {
    if (!extensions || !wanted || !*wanted) return false;
    const size_t length = std::strlen(wanted);
    for (const char* cursor = extensions; (cursor = std::strstr(cursor, wanted)); cursor += length)
        if ((cursor == extensions || cursor[-1] == ' ') &&
            (cursor[length] == ' ' || cursor[length] == '\0')) return true;
    return false;
}
bool child_egl() {
    M8_NATIVE_SCOPE(graphicsWatch, M8_NATIVE_GRAPHICS, M8_NATIVE_GRAPHICS_MS);
    EGLDisplay display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    CHECK(display != EGL_NO_DISPLAY);
    EGLint major = 0, minor = 0;
    CHECK(eglInitialize(display, &major, &minor) == EGL_TRUE);
    CHECK(eglBindAPI(EGL_OPENGL_ES_API) == EGL_TRUE);
    const EGLint configAttrs[]{EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_RED_SIZE, 8,
        EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
    EGLConfig config = nullptr;
    EGLint num = 0;
    CHECK(eglChooseConfig(display, configAttrs, &config, 1, &num) == EGL_TRUE && num == 1);
    const EGLint surfaceAttrs[]{EGL_WIDTH, 8, EGL_HEIGHT, 8, EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(display, config, surfaceAttrs);
    CHECK(surface != EGL_NO_SURFACE);
    const EGLint contextAttrs[]{EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, contextAttrs);
    CHECK(context != EGL_NO_CONTEXT && eglMakeCurrent(display, surface, surface, context) == EGL_TRUE);
    const char* extensions = eglQueryString(display, EGL_EXTENSIONS);
    CHECK(extension_present(extensions, "EGL_KHR_fence_sync"));
    auto create = reinterpret_cast<PFNEGLCREATESYNCKHRPROC>(eglGetProcAddress("eglCreateSyncKHR"));
    auto wait = reinterpret_cast<PFNEGLCLIENTWAITSYNCKHRPROC>(eglGetProcAddress("eglClientWaitSyncKHR"));
    auto destroy = reinterpret_cast<PFNEGLDESTROYSYNCKHRPROC>(eglGetProcAddress("eglDestroySyncKHR"));
    CHECK(create && wait && destroy);
    glViewport(0, 0, 8, 8);
    glClearColor(1.f, 0.f, 0.f, 1.f);
    glClear(GL_COLOR_BUFFER_BIT);
    EGLSyncKHR fence = create(display, EGL_SYNC_FENCE_KHR, nullptr);
    CHECK(fence != EGL_NO_SYNC_KHR);
    glFlush();
    const EGLint fenced = wait(display, fence, EGL_SYNC_FLUSH_COMMANDS_BIT_KHR, 100000000);
    CHECK(fenced == EGL_CONDITION_SATISFIED_KHR && destroy(display, fence) == EGL_TRUE);
    GLubyte rgba[4]{};
    glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    CHECK(glGetError() == GL_NO_ERROR && rgba[0] == 255 && rgba[1] == 0 && rgba[2] == 0 && rgba[3] == 255);
    CHECK(eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT) == EGL_TRUE);
    CHECK(eglDestroyContext(display, context) == EGL_TRUE);
    CHECK(eglDestroySurface(display, surface) == EGL_TRUE);
    CHECK(eglTerminate(display) == EGL_TRUE && eglReleaseThread() == EGL_TRUE);
    return true;
}
bool egl_probe() {
    Child child;
    CHECK(child.spawn("egl", nullptr, 0) && child.expectExit(0));
    std::puts("M8_D1_ANDROID_EGL_FENCE_READBACK=PASS");
    return true;
}
#endif

int run_child(int argc, char** argv) {
    if (argc < 3 || argc > 6) return 2;
    int fds[3]{};
    for (int i = 3; i < argc; ++i) {
        char* end = nullptr;
        errno = 0;
        long num = std::strtol(argv[i], &end, 10);
        if (errno || !end || end == argv[i] || *end || num < 0 || num > INT_MAX ||
            fcntl(static_cast<int>(num), F_GETFD) < 0) return 2;
        fds[i - 3] = static_cast<int>(num);
    }
    bool ok = false;
    const char* mode = argv[2];
    if (argc == 6 && !std::strcmp(mode, "owner")) ok = child_owner(fds);
    else if (argc == 6 && !std::strcmp(mode, "peer")) ok = child_peer(fds);
    else if (argc == 4 && !std::strcmp(mode, "fresh")) ok = child_fresh(fds);
    else if (argc == 5 && !std::strcmp(mode, "stubborn")) ok = child_stubborn(fds);
#ifdef __ANDROID__
    else if (argc == 6 && !std::strcmp(mode, "ahb-send")) ok = child_ahb_send(fds);
    else if (argc == 6 && !std::strcmp(mode, "ahb-receive")) ok = child_ahb_receive(fds);
    else if (argc == 3 && !std::strcmp(mode, "egl")) ok = child_egl();
#endif
    return ok ? 0 : 2;
}
} // namespace

int main(int argc, char** argv) {
    (void)setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc > 1 && !std::strcmp(argv[1], "--child"))
        return run_child(argc, argv);
    if (argc != 1) return 2;
    // Exact waitpid ownership requires SIGCHLD default and no other reaper.
    struct sigaction action{};
    action.sa_handler = SIG_DFL;
    if (sigemptyset(&action.sa_mask) || sigaction(SIGCHLD, &action, nullptr)) return 2;
    action.sa_handler = SIG_IGN;
    if (sigaction(SIGPIPE, &action, nullptr)) return 2;
    if (!process_probe() || !forced_reap_probe()) return 2;
    std::puts("M8_D1_PROCESS_OWNERSHIP=PASS");
#ifdef __ANDROID__
    if (!ahb_probe() || !egl_probe()) return 2;
    std::puts("M8_D1_ANDROID_STANDALONE_RUNTIME=PASS");
#else
    std::puts("M8_D1_ANDROID_STANDALONE_RUNTIME=NOT_RUN");
#endif
    std::puts("M8_D1_XLORIE_LOADED=false");
    std::puts("M8_D1_PRODUCTION_NATIVE_LOAD_AUTHORIZED=false");
    std::puts("M8_D1_PRODUCTION_RESTART_AUTHORIZED=false");
    return 0;
}
