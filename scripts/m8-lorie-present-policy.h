#pragma once
#include <stdbool.h>

// More than the 32-entry copy ledger; yield to the next event/tick if
// fence callbacks create additional work during this scan.
#define M8_PRESENT_RECHECK_LIMIT 64

// A local Present cancellation, surface loss, or scheduler failure is not
// evidence that the peer stopped reading the source buffer.
typedef enum {
    M8_PRESENT_WAIT,
    M8_PRESENT_COPY,
    M8_PRESENT_SKIP,
} M8PresentDecision;
static inline M8PresentDecision m8_present_finish(bool fenced, bool cancelled, bool same_destination) {
    if (!fenced) return M8_PRESENT_WAIT;
    return cancelled || !same_destination ? M8_PRESENT_SKIP : M8_PRESENT_COPY;
}

typedef enum {
    M8_PRESENT_IDLE_DESTROY, // ordinary destructor, no new signal
    M8_PRESENT_IDLE_SIGNAL, // fenced GPU copy; window was detached
    M8_PRESENT_IDLE_RETAIN, // move existing fence wrapper to orphan reaper
} M8PresentIdleDisposition;
static inline M8PresentIdleDisposition m8_present_destroy_idle(bool pending, bool fenced, bool has_fence) {
    if (!pending || !has_fence) return M8_PRESENT_IDLE_DESTROY;
    return fenced ? M8_PRESENT_IDLE_SIGNAL : M8_PRESENT_IDLE_RETAIN;
}
