#!/usr/bin/env python3
"""D4A: add an unreachable, private bootstrap root to the exact linked D3B model.

The predecessor transform revalidates its source digests before computing
the only acceptable input. The existing exported JNI_OnLoad remains denied.
"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

spec = spec_from_file_location("m8_d3b_role", Path(__file__).with_name(
    "patch-m8-lorie-process-role-candidate.py"))
if spec is None or spec.loader is None:
    raise SystemExit("missing predecessor transform")
prior = module_from_spec(spec)
spec.loader.exec_module(prior)

DENIAL = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}\n"
NAMES = ("cmdentrypoint.cpp", "activity.cpp", "lorie.h", "xserver.cmake")


def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("D4A source boundary drift: " + old[:120])
    return s.replace(old, new, 1)


def migrate(predecessor, current):
    expected = tuple(x.encode() for x in prior.migrate(predecessor))
    if tuple(current) != expected:
        raise ValueError("D4A actual source differs from exact D3B result")
    c, a, h, cm = (x.decode() for x in current)
    for name in ("m8CompileOnlyBootstrap", "m8_lorie_bootstrap_once",
                 "m8_lorie_bootstrap_ready"):
        if name in c+a+h+cm:
            raise ValueError("unexpected prior bootstrap implementation")
    if not a.endswith(DENIAL):
        raise ValueError("exported JNI_OnLoad denial drift")
    c = once(c, '#include "m8-lorie-process-role.h"',
             '#include "m8-lorie-process-role.h"\n#include "m8-lorie-bootstrap-boundary.h"')
    a = once(a, '#include "m8-lorie-process-role.h"',
             '#include "m8-lorie-process-role.h"\n#include "m8-lorie-bootstrap-boundary.h"')
    c = once(c, "static jboolean start(JNIEnv *env, jobject self, jobjectArray args) {\n"
             "    if (!m8_lorie_role_begin(M8_ROLE_SERVER)) return JNI_FALSE;",
             "static jboolean start(JNIEnv *env, jobject self, jobjectArray args) {\n"
             "    if (!m8_lorie_bootstrap_ready(M8_ROLE_SERVER)) return JNI_FALSE;\n"
             "    if (!m8_lorie_role_begin(M8_ROLE_SERVER)) return JNI_FALSE;")
    a = once(a, "static jlong nativeInit(JNIEnv *env, jobject thiz) {\n"
             "    if (!m8_lorie_role_begin(M8_ROLE_RENDERER)) return 0;",
             "static jlong nativeInit(JNIEnv *env, jobject thiz) {\n"
             "    if (!m8_lorie_bootstrap_ready(M8_ROLE_RENDERER)) return 0;\n"
             "    if (!m8_lorie_role_begin(M8_ROLE_RENDERER)) return 0;")
    cm = once(cm, '        "lorie/m8-lorie-process-role.c"',
              '        "lorie/m8-lorie-process-role.c"\n        "lorie/m8-lorie-bootstrap-boundary.c"')
    # This private retained root has no caller and no exported entrypoint.
    # The real future role authority / pre-load constructor audit is separate.
    a = once(a, DENIAL, '''static bool m8CompileOnlyRegister(void *context) {
    return m8CompileOnlyOnLoad(static_cast<JavaVM *>(context), nullptr) == JNI_VERSION_1_6;
}
__attribute__((used, retain, noinline)) static jint m8CompileOnlyBootstrap(JavaVM *vm, M8LorieRole role) {
    if (!vm) return JNI_ERR;
    return m8_lorie_bootstrap_once(role, m8CompileOnlyRegister, vm) ? JNI_VERSION_1_6 : JNI_ERR;
}

''' + DENIAL)
    if (not a.endswith(DENIAL) or a.count("m8CompileOnlyBootstrap(") != 1
            or a.count("m8_lorie_bootstrap_once(") != 1
            or c.count("m8_lorie_bootstrap_ready(") != 1
            or a.count("m8_lorie_bootstrap_ready(") != 1):
        raise ValueError("private root or start gate changed unexpectedly")
    return c, a, h, cm


def main():
    if len(sys.argv) != 6:
        raise ValueError("usage: patch SNAPSHOT_DIR CMD ACT HEADER CMAKE")
    saved = Path(sys.argv[1])
    paths = [Path(x) for x in sys.argv[2:]]
    predecessor = tuple((saved / n).read_bytes() for n in NAMES)
    current = tuple(p.read_bytes() for p in paths)
    result = migrate(predecessor, current)
    controls = 0
    for inputs in (predecessor, current):
        for i in range(len(inputs)):
            mutated = list(inputs)
            mutated[i] += b"\n"
            try:
                migrate(mutated, current) if inputs is predecessor else migrate(predecessor, mutated)
            except ValueError:
                controls += 1
            else:
                raise ValueError("D4A source drift accepted")
    for path, data in zip(paths, result):
        path.write_bytes(data.encode())
    print("M8_D4A_EXACT_PRIVATE_BOOTSTRAP_ROOT_SOURCE=PASS")
    print("M8_D4A_SERVER_RENDERER_BEGIN_AFTER_REGISTRATION_SOURCE=PASS")
    print("M8_D4A_SOURCE_DRIFT_NEGATIVE_CONTROLS=PASS")
    print("M8_D4A_SOURCE_DRIFT_NEGATIVE_CONTROL_COUNT=" + str(controls))
    print("M8_D4A_XLORIE_LOAD_AUTHORIZED=false")


if __name__ == "__main__":
    main()
