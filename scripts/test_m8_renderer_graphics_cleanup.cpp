#include "m8-renderer-graphics-cleanup.h"
#include <cassert>
#include <vector>
using namespace anvildesk_m8;
struct Backend {
    std::vector<int> calls;
    int fail = 0;
    bool run(int n) { calls.push_back(n); return n != fail; }
    bool m8ReleaseGl() { return run(1); }
    bool m8ReleaseMappings() { return run(2); }
    bool m8UnbindEgl() { return run(3); }
    bool m8DestroySurfaces() { return run(4); }
    bool m8DestroyContext() { return run(5); }
    bool m8ReleaseEglThread() { return run(6); }
    bool m8ReleaseWindows() { return run(7); }
    bool m8ReleaseDefaultBacking() { return run(8); }
};
static void earlyReturn(Backend& b, bool& done) {
    GraphicsCleanupScope<Backend> cleanup(b, done);
    assert(!done);
    return; // partial startup failure
}
int main() {
    for (int failure = 0; failure <= 8; ++failure) {
        Backend b;
        b.fail = failure;
        bool complete = true;
        earlyReturn(b, complete);
        assert(complete == (failure == 0));
        assert(b.calls.size() == static_cast<unsigned>(failure ? failure : 8));
        for (unsigned i = 0; i < b.calls.size(); ++i)
            assert(b.calls[i] == static_cast<int>(i + 1));
    }
    int a = 10, b = 10;
    std::vector<int> released;
    auto release = [&](int v) { released.push_back(v); return true; };
    assert(releaseAliasedPair(a, b, 0, release));
    assert(!a && !b && released == std::vector<int>{10});
    assert(releaseAliasedPair(a, b, 0, release) && released.size() == 1);
    a = b = 11;
    assert(!releaseAliasedPair(a, b, 0, [](int) { return false; }));
    assert(a == 11 && b == 11);
    a = 12; b = 13;
    assert(!releaseAliasedPair(a, b, 0, [](int v) { return v == 12; }));
    assert(!a && b == 13);
    assert(releaseAliasedPair(a, b, 0, release) && !b);
}
