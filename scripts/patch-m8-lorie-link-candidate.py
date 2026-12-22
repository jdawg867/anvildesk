#!/usr/bin/env python3
"""Enable a private static NDK C++ runtime in the M8 link-only candidate.

Never run this against production or package/load the resulting library.
The upstream object-only candidate workflow remains independently unchanged.
"""
import hashlib
from pathlib import Path
import sys

RECIPE_BLOB = "6faa56284de02b960b6b3d33959470fe7dbd0f82"
OLD_LINK = 'target_link_options(Xlorie PRIVATE "-Wl,--as-needed" "-Wl,--no-undefined" "-fvisibility=hidden" "-nostdlib++")'
NEW_LINK = ('target_link_options(Xlorie PRIVATE "-Wl,--as-needed" "-Wl,--no-undefined" '
            '"-fvisibility=hidden" "-Wl,--exclude-libs,libc++_static.a" '
            '"-Wl,--exclude-libs,libc++abi.a")')
OLD_ROOT = "__attribute__((used)) static jint m8CompileOnlyOnLoad("
NEW_ROOT = "__attribute__((used, retain)) static jint m8CompileOnlyOnLoad("
SEALED = "JNIEXPORT jint JNI_OnLoad(JavaVM*, void*) {\n    return JNI_ERR;\n}"


def git_blob(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def migrate(recipe_bytes: bytes, activity: str) -> tuple[str, str]:
    if git_blob(recipe_bytes) != RECIPE_BLOB:
        raise ValueError("pinned xserver.cmake blob drift")
    recipe = recipe_bytes.decode("utf-8")
    if recipe.count(OLD_LINK) != 1:
        raise ValueError("upstream link policy drift")
    if activity.count(OLD_ROOT) != 1 or activity.count(SEALED) != 1:
        raise ValueError("candidate registration root or denied JNI_OnLoad drift")
    if activity.count("auto m8Lease = m8AcquireRenderer(ptr);") != 22:
        raise ValueError("candidate renderer handle inventory drift")
    if activity.count("static_cast<M8LorieHandleRegistry::Handle>(ptr));") != 1:
        raise ValueError("candidate nativeDestroy inventory drift")
    if not activity.rstrip().endswith(SEALED):
        raise ValueError("candidate must end with fail-closed JNI_OnLoad")
    recipe = recipe.replace(OLD_LINK, NEW_LINK, 1)
    activity = activity.replace(OLD_ROOT, NEW_ROOT, 1)
    return recipe, activity


def expect_rejection(recipe: bytes, activity: str) -> None:
    try:
        migrate(recipe, activity)
    except ValueError:
        return
    raise AssertionError("link transformation accepted source drift")


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: patch-m8-lorie-link-candidate.py XSERVER_CMAKE ACTIVITY_CPP", file=sys.stderr)
        return 2
    recipe_path, activity_path = map(Path, sys.argv[1:])
    try:
        raw, activity = recipe_path.read_bytes(), activity_path.read_text(encoding="utf-8")
        recipe, updated = migrate(raw, activity)
        expect_rejection(raw + b"\n", activity)
        expect_rejection(raw, activity.replace(SEALED, SEALED.replace("JNI_ERR", "JNI_OK")))
        expect_rejection(raw, updated)
        expect_rejection(recipe.encode(), activity)
        recipe_path.write_text(recipe, encoding="utf-8")
        activity_path.write_text(updated, encoding="utf-8")
    except (OSError, ValueError, AssertionError) as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        return 1
    print("M8_LORIE_STATIC_RUNTIME_CANDIDATE_PATCH=PASS")
    print("M8_LORIE_LINK_POLICY_DRIFT_NEGATIVE_CONTROLS=PASS")
    print("M8_NATIVE_LOAD_AUTHORIZED=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
