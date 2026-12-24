#include "m8-lorie-cpu-access.h"
#include <cassert>
#include <cstdio>
#include <thread>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

struct Buffer { int value=7; int maps=0, unmaps=0, lockError=0, unlockError=0; bool nullMap=false; };
static int map_buffer(void* p, void** data) {
    auto& b=*static_cast<Buffer*>(p);
    ++b.maps;
    if (b.lockError) return b.lockError;
    *data=b.nullMap?nullptr:&b.value;
    return 0;
}
static int unmap_buffer(void* p) {
    auto& b=*static_cast<Buffer*>(p);
    ++b.unmaps;
    return b.unlockError;
}
struct Shared { pthread_mutex_t mutex; volatile uint8_t fault; };
static void init(Shared* p, bool shared) {
    pthread_mutexattr_t attr;
    assert(pthread_mutexattr_init(&attr)==0);
    assert(pthread_mutexattr_settype(&attr,PTHREAD_MUTEX_RECURSIVE)==0);
    if (shared) assert(pthread_mutexattr_setpshared(&attr,PTHREAD_PROCESS_SHARED)==0);
    assert(pthread_mutex_init(&p->mutex,&attr)==0);
    assert(pthread_mutexattr_destroy(&attr)==0);
    p->fault=0;
}
static bool other_can_lock(Shared& s) {
    bool acquired=false;
    std::thread worker([&]{ int r=pthread_mutex_trylock(&s.mutex); acquired=r==0;
        if (acquired) assert(pthread_mutex_unlock(&s.mutex)==0);
    }); worker.join(); return acquired;
}
int main() {
    Shared s{}; init(&s,false);
    Buffer a,b;
    M8CpuAccessLease x{}, y{};
    assert(m8_cpu_begin(&x,&a,nullptr,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==0);
    assert(x.active && x.peer_owned && x.map_owned && x.data==&a.value && !other_can_lock(s));
    assert(m8_cpu_begin(&x,&a,nullptr,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==EINVAL);
    assert(m8_cpu_begin(&y,&b,nullptr,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==0);
    assert(m8_cpu_finish(&x,unmap_buffer)==0 && a.unmaps==1 && !other_can_lock(s));
    assert(m8_cpu_finish(&y,unmap_buffer)==0 && b.unmaps==1 && other_can_lock(s));
    assert(m8_cpu_finish(&y,unmap_buffer)==EINVAL);
    int external=9;
    assert(m8_cpu_begin(&x,&a,&external,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==0);
    assert(x.data==&external && !x.map_owned && x.peer_owned);
    assert(m8_cpu_finish(&x,unmap_buffer)==0 && a.maps==1 && a.unmaps==1);
    assert(pthread_mutex_destroy(&s.mutex)==0);
    init(&s,false);
    a.lockError=EIO;
    assert(m8_cpu_begin(&x,&a,nullptr,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==EIO);
    assert(!x.active && a.unmaps==1 && other_can_lock(s) && m8_cpu_faulted(&s.fault));
    assert(pthread_mutex_destroy(&s.mutex)==0);
    init(&s,false);
    a.lockError=0; a.nullMap=true;
    assert(m8_cpu_begin(&x,&a,nullptr,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==EFAULT);
    assert(!x.active && a.unmaps==2 && other_can_lock(s) && m8_cpu_faulted(&s.fault));
    assert(pthread_mutex_destroy(&s.mutex)==0);
    init(&s,false);
    a.nullMap=false;
    assert(m8_cpu_begin(&x,&a,nullptr,&s.mutex,&s.fault,50,map_buffer,unmap_buffer)==0);
    a.unlockError=EIO;
    assert(m8_cpu_finish(&x,unmap_buffer)==EIO);
    assert(x.active && x.map_owned && x.peer_owned && !x.data && m8_cpu_faulted(&s.fault));
    assert(!other_can_lock(s)); // no release to peer after unknown backend unmap
    assert(!m8_peer_acquire(&s.mutex,&s.fault,50));
    // Test-only cleanup of controlled fake backend; real failed mapping quarantines.
    a.unlockError=0;
    assert(m8_cpu_finish(&x,unmap_buffer)==0 && other_can_lock(s));
    assert(pthread_mutex_destroy(&s.mutex)==0);

    // Real process-shared mutex, with a live child owner. Timeout faults the
    // mapping but never reinitializes it or drops the other process's lock.
    auto* sh=static_cast<Shared*>(mmap(nullptr,sizeof(Shared),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0));
    assert(sh!=MAP_FAILED); init(sh,true);
    int ready[2], exitPipe[2]; assert(pipe(ready)==0 && pipe(exitPipe)==0);
    pid_t child=fork(); assert(child>=0);
    if (child==0) {
        close(ready[0]); close(exitPipe[1]);
        if (!m8_peer_acquire(&sh->mutex,&sh->fault,50)) _exit(2);
        char c='a'; if (write(ready[1],&c,1)!=1) _exit(3);
        if (read(exitPipe[0],&c,1)!=1) _exit(4);
        _exit(m8_peer_release(&sh->mutex,&sh->fault)?0:5);
    }
    close(ready[1]); close(exitPipe[0]); char c;
    assert(read(ready[0],&c,1)==1);
    int64_t start=m8_cpu_now_ms();
    assert(!m8_peer_acquire(&sh->mutex,&sh->fault,30));
    assert(m8_cpu_now_ms()-start>=25 && m8_cpu_faulted(&sh->fault));
    assert(pthread_mutex_trylock(&sh->mutex)==EBUSY);
    assert(write(exitPipe[1],&c,1)==1); int status=0;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==0);
    assert(!m8_peer_acquire(&sh->mutex,&sh->fault,50)); // sticky fault even after release
    assert(pthread_mutex_destroy(&sh->mutex)==0 && munmap(sh,sizeof(Shared))==0);
    close(ready[0]); close(exitPipe[1]);

    assert(m8_cpu_fence_decide(5,5,7)==M8_CPU_FENCE_WAIT);
    assert(m8_cpu_fence_decide(7,5,7)==M8_CPU_FENCE_READY);
    assert(m8_cpu_fence_decide(8,5,7)==M8_CPU_FENCE_INVALID);
    assert(m8_cpu_fence_decide(4,5,7)==M8_CPU_FENCE_INVALID);
    volatile uint64_t completion=5;
    volatile uint8_t fenceFault=0;
    std::thread fencer([&] {
        struct timespec delay={0,10000000}; nanosleep(&delay,nullptr);
        __atomic_store_n(&completion,7,__ATOMIC_RELEASE);
    });
    assert(m8_cpu_wait_fence(&completion,5,7,&fenceFault,250));
    fencer.join();
    assert(!m8_cpu_wait_fence(&completion,5,8,&fenceFault,10));
    assert(!m8_cpu_wait_fence(&completion,5,6,&fenceFault,50));
    m8_cpu_fault(&fenceFault);
    assert(!m8_cpu_wait_fence(&completion,5,7,&fenceFault,50));
    puts("M8_CPU_ACCESS_LEASE_AND_PEER_MUTEX=PASS");
}
