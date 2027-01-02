#!/usr/bin/env python3
"""D4D applies only after the exact D4A/D4B/D4C compile-only baseline."""
from hashlib import sha256
from importlib.util import spec_from_file_location, module_from_spec
from pathlib import Path
import re
import sys

PINS = {
    "m8-lorie-process-role.h": "d734d91ba8e1520f5b7a40e0f956a460cb1336994892d02180846d1844d99181",
    "m8-lorie-process-role.c": "bf3fbb8bb99c36206193353692cc4635277ab7e61081d293127a19386af624f6",
    "m8-lorie-bootstrap-boundary.h": "5a6f94b19e79738d42918a92e6a99cd17dc56d6da690b82db73a98c347568964",
    "m8-lorie-bootstrap-boundary.c": "03d4269cda0b9c2c3ccc8e679abae06a0e4f2147eb9f4a4de6402fa3d75be079",
    "m8-lorie-server-connection.h": "35aa50e39279d90e7f036a25457653c07f16a5c359f69971609b9892e09c356a",
    "workqueue.cpp": "0a916dde8c21678a0a1b49627a36ab9da4516df2af03b19c2aaffb746f1f4670",
    "shm/shmem.c": "4ac25c50fa8bf038703537a74bc7dcd2ece70ec6e55d264152cbeb38b23f0d53",
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def once(s, old, new):
    require(s.count(old) == 1, "D4D source drift: " + old[:100])
    return s.replace(old, new, 1)


def support(raw):
    require(set(raw) == set(PINS), "wrong source inventory")
    for n, data in raw.items():
        require(sha256(data).hexdigest() == PINS[n], "D4C source digest drift: " + n)
    out = {n: v.decode() for n, v in raw.items()}
    h = "m8-lorie-process-role.h"
    out[h] = once(out[h], '__attribute__((visibility("hidden"))) bool m8_lorie_role_active(M8LorieRole role);',
        '''__attribute__((visibility("hidden"))) bool m8_lorie_role_active(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_starting(M8LorieRole role);
__attribute__((visibility("hidden"))) bool m8_lorie_role_live(M8LorieRole role);''')
    c = "m8-lorie-process-role.c"
    out[c] += '''
__attribute__((noinline))
bool m8_lorie_role_starting(M8LorieRole role) {
    const uint64_t expected = word(role, STARTING);
    return expected && atomic_load_explicit(&owner, memory_order_acquire) == expected;
}
__attribute__((noinline))
bool m8_lorie_role_live(M8LorieRole role) {
    const uint64_t starting = word(role, STARTING), active = word(role, ACTIVE);
    const uint64_t state = atomic_load_explicit(&owner, memory_order_acquire);
    return starting && (state == starting || state == active);
}
'''
    h = "m8-lorie-bootstrap-boundary.h"
    out[h] = once(out[h], '__attribute__((visibility("hidden"))) bool m8_lorie_bootstrap_ready(M8LorieRole role);',
        '''__attribute__((visibility("hidden"))) bool m8_lorie_bootstrap_ready(M8LorieRole role);
// Registration evidence only, not role authority or current admission.
__attribute__((visibility("hidden"))) bool m8_lorie_bootstrap_registered(M8LorieRole role);''')
    out["m8-lorie-bootstrap-boundary.c"] += '''
__attribute__((noinline))
bool m8_lorie_bootstrap_registered(M8LorieRole role) {
    const uint64_t expected = word(role, REGISTERED);
    return expected && atomic_load_explicit(&bootstrap, memory_order_acquire) == expected;
}
'''
    q = out["workqueue.cpp"]
    q = once(q, "#include <pthread.h>", '#include <pthread.h>\n#include "m8-lorie-server-resources.h"')
    q = once(q, '''__attribute__((constructor)) void initWorkQueue() {
    for (size_t i = 0; i < kRingSize; i++)
        __atomic_store_n(&ring[i].sequence, i, __ATOMIC_RELAXED);
    pthread_spin_init(&overflowLock, PTHREAD_PROCESS_PRIVATE);''',
        '''bool prepareWorkQueue() {
    if (!m8_lorie_server_resources_preparing() || workQueue != nullptr) return false;
    if (pthread_spin_init(&overflowLock, PTHREAD_PROCESS_PRIVATE) != 0) return false;
    for (size_t i = 0; i < kRingSize; i++)
        __atomic_store_n(&ring[i].sequence, i, __ATOMIC_RELAXED);''')
    q = once(q, "    workQueue = &workQueueSentinel;\n}", "    workQueue = &workQueueSentinel;\n    return true;\n}")
    q = once(q, '''} // namespace

extern "C" {

Bool QueueWorkProc''', '''} // namespace

extern "C" {

__attribute__((noinline)) bool m8_lorie_prepare_server_workqueue(void) {
    return prepareWorkQueue();
}

Bool QueueWorkProc''')
    for signature, denial in (
        ("Bool QueueWorkProc(Bool (*function)(ClientPtr, void *), ClientPtr client, void *closure) {", " FALSE"),
        ("void ProcessWorkQueue(void) {", ""),
        ("void ProcessWorkQueueZombies(void) {", ""),
        ("void ClearWorkQueue(void) {", ""),
    ):
        q = once(q, signature, signature + "\n    if (!m8_lorie_server_resources_ready()) return" + denial + ";")
    require("constructor))" not in q and "initWorkQueue(" not in q, "automatic queue initializer survived")
    out["workqueue.cpp"] = q
    s = out["shm/shmem.c"]
    s = once(s, "#include <errno.h>", '#include <errno.h>\n#include "../m8-lorie-server-resources.h"')
    start = s.index("static uint8_t syscall_supported = 0;")
    end = s.index("// The lower 16 bits", start)
    s = s[:start] + '''// D4D isolated candidate: use the existing emulation path, never probe
// or opt into the direct SysV syscall path. Preserve the hidden ABI.
__LIBC_HIDDEN__ void android_shmem_sysv_shm_force(uint8_t enable) {
    if (enable) errno = EPERM;
}

''' + s[end:]
    s, count = re.subn(r"#ifdef ANDROID_LINUX_SHM\n    if \(syscall_supported\) \{\n.*?\n    \}\n#endif\n", "", s, flags=re.S)
    require(count == 4, "unexpected direct SHM syscall path inventory")
    for signature, denial in (
        ("int shmget(key_t key, size_t size, int flags)\n{", "-1"),
        ("void* shmat(int shmid, void const* shmaddr, int shmflg)\n{", "(void*) -1"),
        ("int shmdt(void const* shmaddr)\n{", "-1"),
        ("int shmctl(int shmid, int cmd, struct shmid_ds *buf)\n{", "-1"),
    ):
        s = once(s, signature, signature + "\n    if (!m8_lorie_server_resources_ready()) { errno = EPERM; return " + denial + "; }")
    require(not any(x in s for x in ("check_syscall_support", "isProot(", "syscall_supported", "syscall(SYS_", "constructor))")),
            "automatic or direct SHM syscall path survived")
    out["shm/shmem.c"] = s
    return out


def transform_roots(snapshot, current):
    spec = spec_from_file_location("d4a", Path(__file__).with_name("patch-m8-lorie-bootstrap-candidate.py"))
    require(spec is not None and spec.loader is not None, "missing exact D4A transform")
    d4a = module_from_spec(spec)
    spec.loader.exec_module(d4a)
    predecessor = tuple((snapshot / n).read_bytes() for n in d4a.NAMES)
    d3b = tuple(x.encode() for x in d4a.prior.migrate(predecessor))
    expected = tuple(x.encode() for x in d4a.migrate(predecessor, d3b))
    require(tuple(current) == expected, "actual D4A transformed source drift")
    c, a, h, cm = (x.decode() for x in current)
    c = once(c, '#include "m8-lorie-server-connection.h"',
              '#include "m8-lorie-server-connection.h"\n#include "m8-lorie-server-connection-slot.h"\n#include "m8-lorie-server-resources.h"')
    c = once(c, "static anvildesk_m8::ServerConnection m8ServerConnection;",
              '''static anvildesk_m8::ServerConnectionSlot m8ServerConnection;
static bool m8PrepareServerResources() {
    return m8_lorie_prepare_server_workqueue() && m8ServerConnection.prepare();
}''')
    c = once(c, "    if (!m8_lorie_role_begin(M8_ROLE_SERVER)) return JNI_FALSE;",
              '''    if (!m8_lorie_role_begin(M8_ROLE_SERVER)) return JNI_FALSE;
    // Every returned failure after begin permanently closes the role.
    struct M8StartGuard {
        bool launched = false;
        ~M8StartGuard() { if (!launched) (void)m8_lorie_role_retire(M8_ROLE_SERVER); }
    } startGuard;
    if (!m8_lorie_server_resources_once(m8PrepareServerResources)) return JNI_FALSE;''')
    c = once(c, "    return m8_lorie_role_publish(M8_ROLE_SERVER) ? JNI_TRUE : JNI_FALSE;",
              '''    startGuard.launched = m8_lorie_role_publish(M8_ROLE_SERVER);
    return startGuard.launched ? JNI_TRUE : JNI_FALSE;''')
    cm = once(cm, '        "lorie/m8-lorie-bootstrap-boundary.c"',
              '        "lorie/m8-lorie-bootstrap-boundary.c"\n        "lorie/m8-lorie-server-resources.c"')
    require(a.endswith(d4a.DENIAL) and c.count("m8_lorie_server_resources_once(") == 1
            and c.count("m8_lorie_prepare_server_workqueue(") == 1 and c.count("m8ServerConnection.prepare(") == 1,
            "D4D callback or sealed loader drift")
    return c, a, h, cm


def main():
    if len(sys.argv) != 4:
        raise ValueError("usage: SNAPSHOT_DIR LORIE_DIR XSERVER_CMAKE")
    snapshot, root, cmake = map(Path, sys.argv[1:])
    raw = {n: (root / n).read_bytes() for n in PINS}
    paths = [root / n for n in ("cmdentrypoint.cpp", "activity.cpp", "lorie.h")] + [cmake]
    current = tuple(p.read_bytes() for p in paths)
    result = support(raw)
    roots = transform_roots(snapshot, current)
    controls = 0
    for n in raw:
        bad = dict(raw); bad[n] += b"\n"
        try:
            support(bad)
        except ValueError:
            controls += 1
        else:
            raise ValueError("accepted source pin drift")
    for i in range(len(current)):
        bad = list(current); bad[i] += b"\n"
        try:
            transform_roots(snapshot, bad)
        except ValueError:
            controls += 1
        else:
            raise ValueError("accepted transformed root drift")
    for n, s in result.items():
        (root / n).write_bytes(s.encode())
    for p, s in zip(paths, roots):
        p.write_bytes(s.encode())
    print("M8_D4D_THREE_PROJECT_INITIALIZER_SOURCE_REMOVAL=PASS")
    print("M8_D4D_SERVER_ONLY_RESOURCE_ADMISSION_SOURCE=PASS")
    print("M8_D4D_SHM_EMULATION_ONLY_SOURCE=PASS")
    print("M8_D4D_SOURCE_NEGATIVE_CONTROLS=" + str(controls))
    print("M8_D4D_REAL_XLORIE_LOAD_AUTHORIZED=false")


if __name__ == "__main__":
    main()
