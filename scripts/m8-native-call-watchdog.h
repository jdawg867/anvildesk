#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Exit codes are the only timeout report: no logging, JNI, EGL, allocator,
// socket, peer mapping, lock release or ordinary cleanup on the fatal path.
enum M8NativeCallKind {
    M8_NATIVE_CONTROL = 120,
    M8_NATIVE_CPU_MAPPING = 121,
    M8_NATIVE_RESOURCE = 122,
    M8_NATIVE_TRANSFER = 123,
    M8_NATIVE_GRAPHICS = 124,
    M8_NATIVE_RETIREMENT = 125,
    M8_NATIVE_WATCH_INVALID = 126,
};
enum {
    M8_NATIVE_MAP_MS = 5000,
    M8_NATIVE_RESOURCE_MS = 5000,
    M8_NATIVE_TRANSFER_MS = 4000, // outer cap; existing frame deadline is 3000
    M8_NATIVE_GRAPHICS_MS = 8000,
    M8_NATIVE_CONTROL_MS = 12000,
    M8_NATIVE_RETIREMENT_MS = 12000,
    M8_NATIVE_MAX_SLOTS = 64,
};
typedef struct {
    uint64_t ticket;
    unsigned slot;
} M8NativeCall;

// These functions fail-stop on invalid bookkeeping or expired ownership.
// No token cancels a platform call, and no timeout returns to the caller.
M8NativeCall m8_native_call_begin(enum M8NativeCallKind kind, unsigned budget_ms);
void m8_native_call_end(M8NativeCall* call);

#ifdef __cplusplus
} // extern C
class M8NativeCallScope final {
public:
    M8NativeCallScope(M8NativeCallKind kind, unsigned ms) : call_(m8_native_call_begin(kind, ms)) {}
    ~M8NativeCallScope() { finish(); }
    M8NativeCallScope(const M8NativeCallScope&) = delete;
    M8NativeCallScope& operator=(const M8NativeCallScope&) = delete;
    void finish() { m8_native_call_end(&call_); }
    void arm(M8NativeCallKind kind, unsigned ms) {
        finish();
        call_ = m8_native_call_begin(kind, ms);
    }
private:
    M8NativeCall call_;
};
#define M8_NATIVE_SCOPE(name, kind, ms) M8NativeCallScope name(kind, ms)
#else
// Clang/GNU C cleanup covers early returns and exits from a lexical scope.
// There is no longjmp/cancellation contract; a lost lease stays armed.
#define M8_NATIVE_SCOPE(name, kind, ms) \
    M8NativeCall name __attribute__((cleanup(m8_native_call_end))) = m8_native_call_begin(kind, ms)
#endif
