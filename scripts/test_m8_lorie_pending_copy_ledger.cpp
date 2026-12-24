#include "m8-lorie-pending-copy-ledger.h"
#include <cassert>
#include <cstdio>

struct Buffer { int refs=1, pending=0, unregisters=0; };
static void retain(void* p, void*) {
    auto* b = static_cast<Buffer*>(p);
    assert(b->refs>0);
    ++b->refs; ++b->pending;
}
static void release(void* p, bool unregister, void*) {
    auto* b = static_cast<Buffer*>(p);
    assert(b->refs>0 && b->pending>0);
    --b->pending;
    if (unregister) {
        assert(b->pending==0 && b->unregisters==0);
        ++b->unregisters;
    }
    --b->refs;
}
int main() {
    M8PendingLedger l{};
    Buffer a,b,root,other;
    assert(m8_pending_can_replace(&l,0,0,0));
    assert(!m8_pending_add(&l,0,1,&a,&root,retain,nullptr));
    assert(!m8_pending_add(&l,9,1,&a,&root,retain,nullptr));
    assert(m8_pending_bind(&l,9));
    assert(!m8_pending_bind(&l,10));
    assert(!m8_pending_can_replace(&l,0,0,0));
    assert(!m8_pending_add(&l,9,1,&a,&a,retain,nullptr));
    assert(m8_pending_add(&l,9,1,&a,&root,retain,nullptr));
    assert(m8_pending_add(&l,9,2,&b,&root,retain,nullptr));
    assert(!m8_pending_add(&l,10,3,&b,&other,retain,nullptr));
    assert(!m8_pending_add(&l,9,4,&b,&other,retain,nullptr));
    assert(root.refs==3 && root.pending==2 && a.pending==1);
    // Root resize and source pixmap destruction do not unregister or free a pending buffer.
    assert(m8_pending_defer_remove(&l,&root));
    --root.refs;
    assert(m8_pending_defer_remove(&l,&a));
    --a.refs;
    assert(!m8_pending_add(&l,9,3,&b,&root,retain,nullptr));
    assert(!m8_pending_collect(&l,10,2,release,nullptr));
    assert(!m8_pending_collect(&l,9,3,release,nullptr));
    assert(root.pending==2 && a.pending==1 && !m8_pending_done(&l,1));
    assert(m8_pending_collect(&l,9,1,release,nullptr));
    assert(a.refs==0 && a.unregisters==1 && root.refs==1 && root.unregisters==0);
    assert(m8_pending_done(&l,1) && !m8_pending_done(&l,0) && !m8_pending_done(&l,2));
    assert(m8_pending_collect(&l,9,1,release,nullptr)); // repeated ACK is harmless
    assert(!m8_pending_collect(&l,9,0,release,nullptr));
    assert(!m8_pending_seal(&l,10));
    assert(m8_pending_seal(&l,9)); // disconnect alone is not a fence
    assert(root.pending==1 && b.pending==1);
    assert(!m8_pending_can_replace(&l,2,2,1));
    assert(!m8_pending_add(&l,9,3,&b,&other,retain,nullptr));
    assert(!m8_pending_add(&l,10,3,&b,&other,retain,nullptr));
    assert(m8_pending_collect(&l,9,2,release,nullptr)); // late old-mapping fence
    assert(root.refs==0 && root.unregisters==1 && b.refs==1 && b.pending==0);
    assert(!m8_pending_can_replace(&l,1,2,2));
    assert(!m8_pending_can_replace(&l,2,2,1));
    assert(m8_pending_can_replace(&l,2,2,2));
    assert(!m8_pending_add(&l,10,3,&b,&other,retain,nullptr)); // never recycle old queue
    M8PendingLedger empty{};
    assert(m8_pending_bind(&empty,17));
    assert(m8_pending_seal(&empty,17));
    assert(m8_pending_can_replace(&empty,0,0,0));
    assert(!m8_pending_bind(&empty,18)); // earlier peer saw mapping even with no copies
    M8PendingLedger full{};
    assert(m8_pending_bind(&full,4));
    Buffer x,y,z;
    for (uint64_t i=1;i<=M8_PENDING_COPY_CAPACITY;++i)
        assert(m8_pending_add(&full,4,i,&x,&y,retain,nullptr));
    assert(!m8_pending_add(&full,4,M8_PENDING_COPY_CAPACITY+1,&x,&z,retain,nullptr));
    assert(x.pending==M8_PENDING_COPY_CAPACITY && y.pending==M8_PENDING_COPY_CAPACITY && z.pending==0);
    assert(m8_pending_collect(&full,4,3,release,nullptr));
    assert(m8_pending_add(&full,4,M8_PENDING_COPY_CAPACITY+1,&x,&z,retain,nullptr));
    assert(m8_pending_defer_remove(&full,&x));
    --x.refs;
    assert(m8_pending_collect(&full,4,M8_PENDING_COPY_CAPACITY,release,nullptr));
    assert(x.pending==1 && x.unregisters==0 && y.pending==0);
    assert(m8_pending_collect(&full,4,M8_PENDING_COPY_CAPACITY+1,release,nullptr));
    assert(x.refs==0 && x.unregisters==1 && z.pending==0 && full.count==0);
    puts("M8_PENDING_COPY_LEDGER=PASS");
}
