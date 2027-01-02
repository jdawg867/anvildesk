#include "m8-lorie-producer-geometry.h"
#include "m8-lorie-shared-graphics.h"
#include <cassert>
#include <cstdio>
#include <random>

int main() {
    using namespace anvildesk_m8;
    uint64_t next = 99;
    assert(m8_producer_slot(UINT32_MAX, 0, 2, 0, 0, &next) && next == 1);
    assert(!m8_producer_slot(UINT32_MAX, 1, 2, 1, 0, &next) && next == 0);
    assert(!m8_producer_slot(1, 0, 2, 1, 0, &next));
    assert(!m8_producer_slot(0, 0, 0, 0, 0, &next));
    assert(!m8_producer_slot(0, 0, 1, UINT64_MAX, 0, &next));
    assert(!m8_producer_slot(0, 0, 1, 0, 1, &next));
    assert(!m8_producer_slot(0, 0, 1, 0, 0, nullptr));
    assert(m8_producer_slot(0, 0, 1, UINT64_MAX-1, 0, &next) && next == UINT64_MAX);
    assert(m8_producer_completed(1, 3, 2));
    assert(!m8_producer_completed(0, 3, 2));
    assert(!m8_producer_completed(3, 3, 2));
    assert(!m8_producer_completed(1, 3, 4));
    assert(m8_producer_geometry(10,10,10,10,10,11,1,2,INT16_MIN,INT16_MAX));
    assert(!m8_producer_geometry(10,10,10,10,10,10,1,2,INT16_MAX+1,0));
    assert(!m8_producer_geometry(10,10,10,10,10,10,1,2,0,INT16_MIN-1));
    assert(!m8_producer_geometry(10,10,9,10,10,10,1,2,0,0));
    assert(!m8_producer_geometry(10,10,10,10,10,10,1,1,0,0));
    assert(!m8_producer_geometry(10,10,10,10,10,10,0,2,0,0));
    assert(m8_producer_rect(1,1,10,10,-1,-1,10,10,9,9));
    assert(!m8_producer_rect(1,1,10,10,INT32_MAX,0,10,10,INT32_MAX,10));
    assert(!m8_producer_rect(0,0,10,10,INT32_MIN,0,10,10,10,10));
    size_t pixels = 0;
    assert(m8_producer_cursor(512,512,511,511,512*512));
    assert(!m8_producer_cursor(513,512,0,0,512*512));
    assert(!m8_producer_cursor(512,512,512,0,512*512));
    assert(!m8_producer_cursor(512,512,0,0,512*512-1));
    std::mt19937 rng(0x8c3c3c1);
    auto coord = [&] { return int32_t(rng()%133)-16; };
    unsigned accepted = 0, cursors = 0;
    for (unsigned i=0; i<100000; ++i) {
        int32_t x=coord(), y=coord(), x2=coord(), y2=coord(), dx=coord(), dy=coord();
        int32_t sw=coord(), sh=coord(), dw=coord(), dh=coord();
        bool result=m8_producer_rect(x,y,x2,y2,dx,dy,sw,sh,dw,dh);
        assert(result == copyRect(x,y,x2,y2,dx,dy,sw,sh,dw,dh));
        accepted += result;
        uint32_t w=rng()%600, h=rng()%600, hx=rng()%600, hy=rng()%600;
        size_t cap=rng()%(512*512+1);
        bool cursor=m8_producer_cursor(w,h,hx,hy,cap);
        assert(cursor == cursorPixels(w,h,hx,hy,cap,pixels));
        cursors += cursor;
        uint32_t r=rng(), n=rng()%40, count=0;
        bool slot=m8_producer_slot(r,r+n,16,3,2,&next);
        assert(slot == (queueCount(r,r+n,16,count) && count<16));
    }
    assert(accepted && cursors);
    printf("M8_PRODUCER_RECEIVER_PARITY=PASS (100000 cases; %u rects and %u cursors accepted)\n",accepted,cursors);
}
