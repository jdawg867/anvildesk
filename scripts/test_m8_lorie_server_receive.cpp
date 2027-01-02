#include "m8-lorie-server-receive.h"
#include <cassert>
#include <thread>
#include <limits>
#include <sys/socket.h>
using namespace anvildesk_m8;
struct Header { uint8_t type; size_t size; char* pointer; };
int main() {
    assert(serverScreenSize(1920,1080,60,1023));
    assert(serverScreenSize(0,0,0,0));
    assert(!serverScreenSize(1,1080,60,0));
    assert(!serverScreenSize(1920,1080,60,1024));
    assert(!serverScreenSize(65535,1080,60,0));
    assert(!serverScreenSize(1920,1080,1001,0));
    assert(!serverScreenSize(16384,16384,60,0));
    assert(serverScreenSize(8192,8192,60,0));
    assert(!serverScreenSize(1024,1,60,0));
    assert(serverUnicode(0x10ffff) && !serverUnicode(0x110000) && !serverUnicode(0xd800));
    assert(serverKey(8,1) && serverKey(255,0) && !serverKey(7,1) && !serverKey(256,0) && !serverKey(8,2));
    auto nan=std::numeric_limits<float>::quiet_NaN(), inf=std::numeric_limits<float>::infinity();
    assert(serverMouse(1,-1,4,1,1) && !serverMouse(nan,1,4,1,1) && !serverMouse(1,inf,4,1,1) && !serverMouse(1,2,5,0,0));
    assert(!serverMouse(1e30f,0,0,0,1));
    assert(serverStylus(1,-2,7,0,1) && !serverStylus(1,2,8,0,0) && !serverStylus(inf,2,0,0,0));
    int s[2]; assert(socketpair(AF_UNIX,SOCK_STREAM,0,s)==0);
    Header a{1,5,reinterpret_cast<char*>(uintptr_t(1))};
    Header b{2,0,nullptr};
    std::thread writer([&]{
        auto* h=reinterpret_cast<const char*>(&a);
        assert(send(s[0],h,3,0)==3);
        usleep(1000);
        assert(send(s[0],h+3,sizeof(a)-3,0)==ssize_t(sizeof(a)-3));
        assert(send(s[0],"he",2,0)==2); usleep(1000);
        assert(send(s[0],"llo",3,0)==3);
        assert(send(s[0],&b,sizeof(b),0)==ssize_t(sizeof(b)));
    });
    Header received{};
    auto deadline=m8_lorie_deadline(1000);
    assert(m8_lorie_read_exact(s[1],&received,sizeof(received),deadline));
    auto* copy=serverReadEventTail(s[1],received,received.size,kServerDisplayNameMax,deadline);
    assert(copy && copy->size==5 && std::strcmp(reinterpret_cast<char*>(copy+1),"hello")==0);
    std::free(copy);
    assert(m8_lorie_read_exact(s[1],&received,sizeof(received),deadline) && received.type==2);
    writer.join();
    // Oversized claims must leave following bytes untouched; no giant allocation.
    assert(!serverReadEventTail(s[1],a,SIZE_MAX,SIZE_MAX,m8_lorie_deadline(100)));
    assert(!serverReadText(s[1],M8_LORIE_CLIPBOARD_MAX+1u,M8_LORIE_CLIPBOARD_MAX,m8_lorie_deadline(100)));
    assert(send(s[0],"x",1,0)==1);
    char* text=serverReadText(s[1],1,1,m8_lorie_deadline(200));
    assert(text && std::strcmp(text,"x")==0); std::free(text);
    text=serverReadText(s[1],0,1,m8_lorie_deadline(100));
    assert(text && !text[0]); std::free(text);
    assert(send(s[0],"y",1,0)==1);
    assert(!serverReadText(s[1],2,2,m8_lorie_deadline(20)));
    assert(send(s[0],"q",1,0)==1); assert(shutdown(s[0],SHUT_WR)==0);
    assert(!serverReadEventTail(s[1],a,5,5,m8_lorie_deadline(200)));
    close(s[0]); close(s[1]);
    assert(socketpair(AF_UNIX,SOCK_STREAM,0,s)==0);
    // Reject an FD accidentally attached to a normal payload.
    int fd=open("/dev/null",O_RDONLY); assert(fd>=0);
    char byte='!'; iovec v{&byte,1}; alignas(cmsghdr) unsigned char control[CMSG_SPACE(sizeof(int))]{};
    msghdr msg{}; msg.msg_iov=&v; msg.msg_iovlen=1; msg.msg_control=control; msg.msg_controllen=sizeof(control);
    cmsghdr* c=CMSG_FIRSTHDR(&msg); c->cmsg_level=SOL_SOCKET; c->cmsg_type=SCM_RIGHTS; c->cmsg_len=CMSG_LEN(sizeof(int));
    memcpy(CMSG_DATA(c),&fd,sizeof(fd));
    assert(sendmsg(s[0],&msg,0)==1);
    assert(!serverReadText(s[1],1,1,m8_lorie_deadline(100)));
    close(fd); close(s[0]); close(s[1]);
}
