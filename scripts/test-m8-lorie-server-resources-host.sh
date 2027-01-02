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
# Quoted includes search the source's directory before -I. Compiling the
# fixture directly from scripts/ would pick up the *pre-containment* headers
# there. Stage only the fixture in an empty directory and prove its dependencies.
mkdir -p "$out/test-source"
if find "$out/test-source" -mindepth 1 -maxdepth 1 ! -name test-m8-lorie-server-resources.cpp -print -quit | grep -q .; then
  echo 'STOP: unexpected fixture-directory entry' >&2
  exit 1
fi
cp "$scripts/test-m8-lorie-server-resources.cpp" "$out/test-source/"
g++ -std=gnu++17 "${common[@]}" -I"$root" -I"$out/stubs" \
  -MMD -MF "$out/test.d" -c "$out/test-source/test-m8-lorie-server-resources.cpp" -o "$out/test.o"
for h in m8-lorie-server-connection-slot.h m8-lorie-server-connection.h m8-lorie-process-role.h m8-lorie-bootstrap-boundary.h m8-lorie-server-resources.h; do
  grep -F "$root/$h" "$out/test.d" >/dev/null
done
if grep -F "$scripts/m8-lorie-" "$out/test.d"; then
  echo 'STOP: pre-containment header selected' >&2
  exit 1
fi
echo 'M8_D4D_R1_TRANSFORMED_TEST_HEADER_PROVENANCE=PASS'
g++ "${common[@]}" -no-pie "$out/test.o" "$out/workqueue.o" \
  "$out/m8-lorie-process-role.o" "$out/m8-lorie-bootstrap-boundary.o" \
  "$out/m8-lorie-server-resources.o" -Wl,--wrap=pthread_spin_init -o "$out/test"
ASAN_OPTIONS=detect_leaks=0 timeout 20s "$out/test"
