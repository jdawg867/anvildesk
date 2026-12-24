#include "m8-lorie-shared-graphics.h"
#include "m8-renderer-connection-writer.h"
#include <cassert>
#include <climits>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/wait.h>
using namespace anvildesk_m8;
int main() {
    uint32_t count;
    assert(queueCount(8,8,8,count) && count == 0);
    assert(queueCount(UINT32_MAX-2,2,8,count) && count == 5);
    assert(queueCount(3,11,8,count) && count == 8);
    assert(!queueCount(3,12,8,count));
    assert(!queueCount(4,3,8,count));
    assert(entryHeader(2,1,12,13,16,16));
    assert(!entryHeader(2,1,12,13,17,16));
    assert(!entryHeader(2,2,12,13,1,16));
    assert(!entryHeader(0,0,12,13,1,16));
    assert(!entryHeader(2,1,12,12,1,16));
    assert(!entryHeader(2,1,0,13,1,16));
    assert(!entryHeader(2,1,12,13,0,16));
    assert(dimensions(64,64,64) && !dimensions(64,64,63) && !dimensions(0,64,64));
    assert(copyRect(2,3,64,64,-2,-3,64,64,64,64));
    assert(!copyRect(2,3,64,64,-3,-3,64,64,64,64));
    assert(!copyRect(0,0,64,65,0,0,64,64,64,64));
    assert(!copyRect(0,0,64,64,1,0,64,64,64,64));
    assert(!copyRect(0,0,1,1,INT_MAX,0,64,64,64,64));
    assert(!copyRect(2,2,2,3,0,0,64,64,64,64));
    size_t pixels;
    assert(cursorPixels(512,512,511,511,512*512,pixels) && pixels == 512*512);
    assert(cursorPixels(1,1,0,0,1,pixels) && pixels == 1);
    assert(!cursorPixels(513,1,0,0,512*512,pixels));
    assert(!cursorPixels(UINT32_MAX,UINT32_MAX,0,0,SIZE_MAX,pixels));
    assert(!cursorPixels(512,512,0,0,512*512-1,pixels));
    assert(!cursorPixels(1,1,1,0,1,pixels));
    assert(!cursorPixels(0,1,0,0,1,pixels));

    void* p=mmap(nullptr,sizeof(pthread_mutex_t),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    assert(p != MAP_FAILED);
    auto* mutex=static_cast<pthread_mutex_t*>(p);
    pthread_mutexattr_t attr;
    assert(!pthread_mutexattr_init(&attr));
    assert(!pthread_mutexattr_setpshared(&attr,PTHREAD_PROCESS_SHARED));
    assert(!pthread_mutex_init(mutex,&attr));
    assert(!pthread_mutexattr_destroy(&attr));
    assert(boundedSharedLock(mutex,20));
    pid_t child=fork(); assert(child>=0);
    if (!child) {
        const auto start=monotonicMillis();
        bool ok=!boundedSharedLock(mutex,25) && monotonicMillis()-start>=25;
        _exit(ok?0:1);
    }
    int status; assert(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==0);
    assert(!pthread_mutex_unlock(mutex));
    assert(boundedSharedLock(mutex,25)); assert(!pthread_mutex_unlock(mutex));
    assert(!pthread_mutex_destroy(mutex)); assert(!munmap(p,sizeof(*mutex)));

    int sockets[2]; assert(!socketpair(AF_UNIX,SOCK_STREAM,0,sockets));
    RendererConnectionWriter writer;
    assert(writer.publish(sockets[0],10));
    assert(!writer.abortGeneration(9)); assert(writer.matches(sockets[0],10));
    assert(writer.abortGeneration(10)); assert(!writer.generation());
    char c; assert(recv(sockets[1],&c,1,0)==0);
    assert(fcntl(sockets[0],F_GETFD)>=0); // writer never closes owner fd
    assert(writer.revoke(sockets[0],10));
    close(sockets[0]); close(sockets[1]);
    assert(!socketpair(AF_UNIX,SOCK_STREAM,0,sockets));
    assert(writer.publish(sockets[0],11)); assert(!writer.abortGeneration(10));
    assert(writer.sendFrame(11,"x",1)); assert(recv(sockets[1],&c,1,0)==1 && c=='x');
    assert(writer.revoke(sockets[0],11)); close(sockets[0]); close(sockets[1]);
}
