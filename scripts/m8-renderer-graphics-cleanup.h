#pragma once

namespace anvildesk_m8 {
// Release two handles that may be aliases of the SAME ownership reference.
// On failure keep the unretired handle(s). Distinct owned references with
// equal numeric values must NOT use this helper.
template<class T, class Release>
bool releaseAliasedPair(T& first, T& second, T empty, Release release) {
    if (first != empty) {
        const bool alias = first == second;
        if (!release(first)) return false;
        first = empty;
        if (alias) second = empty;
    }
    if (second != empty) {
        if (!release(second)) return false;
        second = empty;
    }
    return true;
}

// Every exit from the attached graphics worker, including incomplete
// startup, uses exactly this order. On an error do not run dependent
// teardown or claim the graphics ownership was retired.
template<class Backend>
bool retireGraphics(Backend& b) {
    return b.m8ReleaseGl() &&
           b.m8ReleaseMappings() &&
           b.m8UnbindEgl() &&
           b.m8DestroySurfaces() &&
           b.m8DestroyContext() &&
           b.m8ReleaseEglThread() &&
           b.m8ReleaseWindows() &&
           b.m8ReleaseDefaultBacking();
}

template<class Backend>
class GraphicsCleanupScope final {
public:
    GraphicsCleanupScope(Backend& backend, bool& complete)
        : backend_(backend), complete_(complete) { complete_ = false; }
    ~GraphicsCleanupScope() { complete_ = retireGraphics(backend_); }
    GraphicsCleanupScope(const GraphicsCleanupScope&) = delete;
    GraphicsCleanupScope& operator=(const GraphicsCleanupScope&) = delete;
private:
    Backend& backend_;
    bool& complete_;
};
} // namespace anvildesk_m8
