#!/usr/bin/env bash
# Compile the actual transformed workqueue against tiny host X-server type stubs.
# No Xlorie, ART, Android libraries, or device execution.
set -euo pipefail
[[ $# -eq 3 ]] || { echo "usage: $0 LORIE_DIR SCRATCH SCRIPT_DIR"; exit 2; }
root="$(realpath "$1")"
out="$(realpath -m "$2")"
scripts="$(realpath "$3")"
mkdir -p "$out/stubs"
cat > "$out/stubs/dixstruct.h" <<'EOF'
#pragma once
typedef struct _Client { int clientGone; } ClientRec, *ClientPtr;
typedef struct _WorkQueue { void *unused[4]; } WorkQueueRec, *WorkQueuePtr;
typedef int Bool;
#define TRUE 1
#define FALSE 0
extern WorkQueuePtr workQueue;
EOF
cat > "$out/stubs/dix.h" <<'EOF'
#pragma once
#include "dixstruct.h"
Bool QueueWorkProc(Bool (*function)(ClientPtr, void *), ClientPtr client, void *closure);
void ProcessWorkQueue(void);
void ProcessWorkQueueZombies(void);
void ClearWorkQueue(void);
EOF
cat > "$out/stubs/dix-config.h" <<'EOF'
#pragma once
// Upstream Android defines the attribute without glibc's extra inline token.
#undef __always_inline
#define __always_inline __attribute__((__always_inline__))
EOF
touch "$out/stubs/misc.h"
common=(-Wall -Wextra -Werror -pthread -fsanitize=address,undefined -fno-sanitize-recover=all -fno-pie)
for f in m8-lorie-process-role m8-lorie-bootstrap-boundary m8-lorie-server-resources; do
  gcc -std=gnu11 "${common[@]}" -I"$root" -c "$root/$f.c" -o "$out/$f.o"
done
g++ -std=gnu++17 "${common[@]}" -I"$root" -I"$out/stubs" -c "$root/workqueue.cpp" -o "$out/workqueue.o"
g++ -std=gnu++17 "${common[@]}" -I"$root" -I"$out/stubs" -no-pie \
  "$scripts/test-m8-lorie-server-resources.cpp" "$out"/*.o -Wl,--wrap=pthread_spin_init -o "$out/test"
ASAN_OPTIONS=detect_leaks=0 timeout 20s "$out/test"
