#include "m8-lorie-present-policy.h"
#include "m8-lorie-pending-copy-ledger.h"
#include <cassert>
#include <cstdio>

struct Buffer { int refs=1; };
static void retain(void* b, void*) { ++static_cast<Buffer*>(b)->refs; }
static void release(void* b, bool, void*) { --static_cast<Buffer*>(b)->refs; }

// Stand-in protocol observer. The exact decision helpers also compile into
// patched Xorg. This is not a display server, GPU or actual SyncFence test.
struct Present {
    uint64_t serial;
    bool pending = true, cancelled = false, attached = true, idleFence = true;
    bool orphan = false;
    int idle = 0, copy = 0, skip = 0;
    void poll(const M8PendingLedger& ledger, bool sameDestination) {
        if (orphan) {
            if (m8_pending_done(&ledger, serial)) {
                orphan = false; ++idle;
            }
            return;
        }
        if (!pending || !attached) return;
        switch (m8_present_finish(m8_pending_done(&ledger, serial), cancelled, sameDestination)) {
        case M8_PRESENT_WAIT: return;
        case M8_PRESENT_COPY: pending=false; ++idle; ++copy; return;
        case M8_PRESENT_SKIP: pending=false; ++idle; ++skip; return;
        }
    }
    void destroy(const M8PendingLedger& ledger) {
        auto action=m8_present_destroy_idle(pending,m8_pending_done(&ledger,serial),idleFence);
        attached=false; pending=false;
        if (action==M8_PRESENT_IDLE_SIGNAL) ++idle;
        else if (action==M8_PRESENT_IDLE_RETAIN) orphan=true;
    }
};
int main() {
    // Exhaust all local conditions: no fence, no successful/skip completion.
    for (unsigned i=0;i<8;++i) {
        bool done=i&1,cancel=i&2,same=i&4;
        auto result=m8_present_finish(done,cancel,same);
        assert(result==(!done?M8_PRESENT_WAIT:cancel||!same?M8_PRESENT_SKIP:M8_PRESENT_COPY));
        auto idle=m8_present_destroy_idle(cancel,done,same);
        assert(idle==(!cancel||!same?M8_PRESENT_IDLE_DESTROY:done?M8_PRESENT_IDLE_SIGNAL:M8_PRESENT_IDLE_RETAIN));
    }
    M8PendingLedger ledger{};
    Buffer src,dst,other;
    assert(m8_pending_bind(&ledger,44));
    assert(m8_pending_add(&ledger,44,1,&src,&dst,retain,nullptr));
    assert(m8_pending_add(&ledger,44,2,&src,&other,retain,nullptr));
    assert(m8_pending_add(&ledger,44,3,&src,&other,retain,nullptr));
    assert(m8_pending_add(&ledger,44,4,&src,&dst,retain,nullptr));
    Present normal{1}, superseded{2}, destroyed{3}, resized{4};
    // Scheduler failure, surface loss, cancels: none is a fence.
    normal.poll(ledger,true);
    superseded.cancelled=true;
    superseded.poll(ledger,true);
    destroyed.destroy(ledger);
    resized.poll(ledger,false);
    assert(destroyed.orphan && !destroyed.attached);
    assert(!normal.idle && !superseded.idle && !destroyed.idle && !resized.idle);
    assert(src.refs==5);
    assert(m8_pending_seal(&ledger,44));
    assert(!m8_pending_collect(&ledger,45,4,release,nullptr)); // successor cannot free old work
    assert(!m8_pending_collect(&ledger,44,5,release,nullptr)); // future watermark
    normal.poll(ledger,true);
    superseded.poll(ledger,true);
    destroyed.poll(ledger,true);
    resized.poll(ledger,false);
    assert(!normal.idle && !superseded.idle && !destroyed.idle && !resized.idle);
    assert(m8_pending_collect(&ledger,44,2,release,nullptr));
    normal.poll(ledger,true);
    superseded.poll(ledger,true);
    destroyed.poll(ledger,true);
    resized.poll(ledger,false);
    assert(normal.copy==1 && normal.idle==1 && superseded.skip==1 && superseded.idle==1);
    assert(destroyed.orphan && !destroyed.idle && !resized.idle);
    assert(m8_pending_collect(&ledger,44,4,release,nullptr));
    for(int repeat=0;repeat<3;++repeat) {
        normal.poll(ledger,true); superseded.poll(ledger,true);
        destroyed.poll(ledger,true); resized.poll(ledger,false);
    }
    assert(normal.copy==1 && normal.idle==1 && superseded.skip==1 && superseded.idle==1);
    assert(!destroyed.orphan && destroyed.idle==1 && !destroyed.copy && !destroyed.skip);
    assert(resized.skip==1 && resized.idle==1 && !resized.copy);
    assert(src.refs==1 && dst.refs==1 && other.refs==1);
    Present afterFence{4}; afterFence.destroy(ledger);
    assert(afterFence.idle==1 && !afterFence.orphan);
    Present noFence{3}; noFence.idleFence=false; noFence.destroy(ledger);
    assert(!noFence.idle && !noFence.orphan);
    puts("M8_PRESENT_FENCE_NOTIFICATION_POLICY=PASS");
}
