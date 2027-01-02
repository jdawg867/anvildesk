#include "m8-lorie-server-connection.h"
#include <cassert>
#include <thread>
#include <vector>
#include <array>
using namespace anvildesk_m8;
static void pair(int (&fd)[2]) {
    assert(socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0,fd)==0);
}
static int rawWrite(void* arg) {
    int fd=*static_cast<int*>(arg);
    return write(fd,"x",1)==1?0:-1;
}
int main() {
    int signalPair[2]; pair(signalPair); close(signalPair[1]);
    assert(!m8_lorie_opaque_send(rawWrite,&signalPair[0])); close(signalPair[0]);
    uint64_t counter=1,id=0;
    assert(m8_lorie_next_buffer_id(&counter,&id) && id==1);
    counter=UINT64_MAX-1;
    assert(m8_lorie_next_buffer_id(&counter,&id) && id==UINT64_MAX-1);
    assert(!m8_lorie_next_buffer_id(&counter,&id));
    ServerConnection slot;
    int a[2], b[2]; pair(a); pair(b);
    auto t=slot.publish(a[0]); assert(t.generation && slot.connected() && slot.alive());
    assert(!slot.publish(b[0]).generation);
    close(b[0]);close(b[1]);
    int pass=open("/dev/null",O_RDONLY|O_CLOEXEC); assert(pass>=0);
    std::array<std::thread,4> threads;
    for (unsigned i=0;i<threads.size();++i) threads[i]=std::thread([&,i]{
        for (int j=0;j<32;++j) assert(slot.transmit(t,[&](int fd,int64_t end) {
            unsigned char bytes[4]={static_cast<unsigned char>(i),static_cast<unsigned char>(j),0xaa,0xbb};
            return m8_lorie_send_exact(fd,bytes,2,end) &&
                   m8_lorie_send_exact(fd,bytes+2,2,end) &&
                   m8_lorie_send_one_fd(fd,pass,end);
        }));
    });
    std::array<std::array<bool,32>,4> seen{};
    for (int i=0;i<128;++i) {
        unsigned char h[4]; assert(m8_lorie_read_exact(a[1],h,4,m8_lorie_deadline(3000)));
        assert(h[0]<4 && h[1]<32 && h[2]==0xaa && h[3]==0xbb && !seen[h[0]][h[1]]);
        seen[h[0]][h[1]]=true;
        int got=m8_lorie_recv_fd(a[1],m8_lorie_deadline(3000)); assert(got>=0); close(got);
    }
    for (auto& th:threads) th.join();
    close(pass);
    int calls=0; auto success=[&](int,int64_t){++calls;return true;};
    assert(slot.registerBuffer(t,55,success) && slot.registerBuffer(t,55,success) && calls==1);
    assert(slot.unregisterBuffer(t,55,success) && slot.unregisterBuffer(t,55,success) && calls==2);
    assert(slot.registerBuffer(t,56,success) && calls==3);
    close(a[1]); // a failed transfer must not SIGPIPE or close owner descriptor
    assert(!slot.transmit(t,[](int fd,int64_t d){return m8_lorie_send_exact(fd,"x",1,d);}));
    assert(!slot.connected() && slot.current(t) && !slot.active(t));
    assert(fcntl(a[0],F_GETFD)>=0); pair(b); assert(!slot.publish(b[0]).generation);
    assert(slot.beginRetirement(t) && !slot.beginRetirement(t));
    assert(!slot.finishRetirement(t.generation+1) && fcntl(a[0],F_GETFD)>=0);
    assert(slot.finishRetirement(t.generation) && fcntl(a[0],F_GETFD)<0);
    auto next=slot.publish(b[0]); assert(next.generation>t.generation);
    assert(!slot.abort(t) && !slot.transmit(t,success));
    assert(slot.registerBuffer(next,56,success) && calls==4); // old registry cleared
    assert(slot.beginRetirement(next) && slot.finishRetirement(next.generation));close(b[1]);

    // Reuse the identical numeric descriptor, but not its old generation.
    pair(a); t=slot.publish(a[0]); const int oldFd=a[0];
    assert(slot.beginRetirement(t) && slot.finishRetirement(t.generation)); close(a[1]);
    pair(b);
    if (b[0]!=oldFd) {
        assert(b[1]!=oldFd);
        assert(dup2(b[0],oldFd)==oldFd); close(b[0]); b[0]=oldFd;
        assert(fcntl(b[0],F_SETFD,FD_CLOEXEC)==0);
    }
    next=slot.publish(b[0]); assert(next.fd==t.fd && next.generation!=t.generation);
    assert(!slot.current(t) && !slot.beginRetirement(t) && !slot.abort(t));
    assert(slot.beginRetirement(next) && slot.finishRetirement(next.generation));close(b[1]);

    // Backpressure: exact writer stops at the deadline and leaves fd ownership alone.
    pair(a); int cap=1024; assert(!setsockopt(a[0],SOL_SOCKET,SO_SNDBUF,&cap,sizeof(cap)));
    std::vector<char> data(1024*1024,'a'); assert(!m8_lorie_send_exact(a[0],data.data(),data.size(),m8_lorie_deadline(25)));
    assert(fcntl(a[0],F_GETFD)>=0); close(a[0]);close(a[1]);
    // Oversize registry fails admission before sending anything more.
    pair(a); t=slot.publish(a[0]);
    for (size_t i=1;i<=ServerConnection::kMaxRegistered;++i) assert(slot.registerBuffer(t,i,success));
    assert(!slot.registerBuffer(t,ServerConnection::kMaxRegistered+1,success));
    assert(slot.current(t) && !slot.active(t) && slot.beginRetirement(t) && slot.finishRetirement(t.generation));
    close(a[1]);
}
