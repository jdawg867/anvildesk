#pragma once
#include "m8-lorie-stream-receive.h"
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <type_traits>

namespace anvildesk_m8 {
constexpr size_t kServerDisplayNameMax = 1023;
constexpr unsigned kServerMaxFramesPerCallback = 8;

// Match the server's fixed 1024-byte output-name storage; preserve zero
// dimensions as a name-only/no-resize event. Limit real mode requests.
inline bool serverScreenSize(uint16_t width, uint16_t height, uint16_t hz, size_t nameLen) {
    return nameLen <= kServerDisplayNameMax && hz <= 1000 &&
        width <= 16384 && height <= 16384 &&
        ((!width || !height) || (width >= 64 && height >= 64 &&
          uint64_t(width) * height * 4 <= M8_LORIE_BUFFER_MAX_BYTES));
}
inline bool serverUnicode(uint32_t code) {
    return code <= 0x10ffffu && !(code >= 0xd800u && code <= 0xdfffu);
}
inline bool serverKey(uint16_t key, uint8_t down) {
    return key >= 8 && key <= 255 && down <= 1;
}
inline bool serverCoordinate(float value) {
    return std::isfinite(value) && value >= -1048576.f && value <= 1048576.f;
}
inline bool serverMouse(float x, float y, uint8_t detail, uint8_t down, uint8_t relative) {
    return serverCoordinate(x) && serverCoordinate(y) && detail <= 4 && down <= 1 && relative <= 1;
}
inline bool serverStylus(float x, float y, uint8_t buttons, uint8_t eraser, uint8_t mouse) {
    return serverCoordinate(x) && serverCoordinate(y) && !(buttons & ~7u) && eraser <= 1 && mouse <= 1;
}
// A single allocation owns the copied event and its NUL-terminated tail.
// The caller fixes the sender-side pointer (never dereference it).
template<typename Header>
Header* serverReadEventTail(int fd, const Header& event, size_t count, size_t cap, int64_t deadline) {
    static_assert(std::is_trivial<Header>::value, "wire header must be trivial");
    if (count > cap || count > SIZE_MAX - sizeof(Header) - 1) return nullptr;
    auto* result = static_cast<Header*>(std::calloc(1, sizeof(Header) + count + 1));
    if (!result) return nullptr;
    std::memcpy(result, &event, sizeof(Header));
    if (!m8_lorie_read_exact(fd, result + 1, count, deadline)) {
        std::free(result); return nullptr;
    }
    return result;
}
inline char* serverReadText(int fd, size_t count, size_t cap, int64_t deadline) {
    if (count > cap || count == SIZE_MAX) return nullptr;
    auto* text = static_cast<char*>(std::calloc(1, count + 1));
    if (!text) return nullptr;
    if (!m8_lorie_read_exact(fd, text, count, deadline)) { std::free(text); return nullptr; }
    return text;
}
} // namespace anvildesk_m8
