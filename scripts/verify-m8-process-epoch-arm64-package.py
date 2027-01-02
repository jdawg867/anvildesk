#!/usr/bin/env python3
"""Verify the build-only ARM64 process-epoch APK pair and its evidence."""
import hashlib
import re
import struct
import sys
import zipfile
from pathlib import Path

BASE = "io.github.jdawg867.anvildesk"
TARGET = BASE + ".m8processdiag"
TEST = TARGET + ".test"
RUNNER = "androidx.test.runner.AndroidJUnitRunner"
LIB = "lib/arm64-v8a/libm8_epoch_role_diag.so"
SERVICES = {
    BASE + ".m8.M8EpochPeerService$Server": ":m8d3server",
    BASE + ".m8.M8EpochPeerService$Renderer": ":m8d3renderer",
    BASE + ".m8.M8EpochSupervisorService": ":m8d3supervisor",
}
TRUE = "(type 0x12)0xffffffff"
FALSE = "(type 0x12)0x0"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def nodes(path):
    """Read aapt xmltree attributes scoped to their actual element."""
    result, stack = [], []
    for line in path.read_text().splitlines():
        element = re.match(r"^(\s*)E: ([^\s]+)", line)
        if element:
            level, tag = len(element[1]), element[2]
            while stack and stack[-1][0] >= level:
                stack.pop()
            node = (level, tag, {})
            result.append(node)
            stack.append(node)
            continue
        attr = re.match(r"^(\s*)A: ([^=(\s]+)(?:\([^)]*\))?=(.*)$", line)
        if attr:
            require(stack and len(attr[1]) > stack[-1][0], "orphan manifest attribute")
            name, value = attr[2], attr[3]
            attrs = stack[-1][2]
            require(name not in attrs, "duplicate manifest attribute " + name)
            quoted = re.match(r'^"([^"]*)"', value)
            attrs[name] = quoted[1] if quoted else value
    return result


def single(tree, tag):
    matches = [a for _, t, a in tree if t == tag]
    require(len(matches) == 1, "expected one manifest element " + tag)
    return matches[0]


def package(tree, expected, test_only):
    require(single(tree, "manifest").get("package") == expected,
            "wrong package: " + expected)
    app = single(tree, "application")
    require(app.get("android:testOnly", FALSE) == (TRUE if test_only else FALSE),
            "unexpected testOnly flag: " + expected)


def private_services(tree, diagnostic):
    services = [a for _, tag, a in tree if tag == "service"]
    for name, process in SERVICES.items():
        matches = [a for a in services if a.get("android:name") == name
                   or a.get("android:process") == process]
        if diagnostic:
            require(len(matches) == 1, "missing/duplicate diagnostic service: " + name)
            attrs = matches[0]
            require(attrs.get("android:name") == name
                    and attrs.get("android:process") == process
                    and attrs.get("android:exported") == FALSE
                    and attrs.get("android:enabled", TRUE) == TRUE,
                    "unsafe diagnostic service: " + name)
        else:
            require(not matches, "diagnostic service leaked into normal APK")
    sealed = [a for a in services if a.get("android:name") == BASE + ".m8.M8X11ProcessService"]
    require(len(sealed) == 1 and sealed[0].get("android:enabled") == FALSE
            and sealed[0].get("android:exported") == FALSE, "production service not sealed")


def native_entries(entries):
    require(len(entries) == len(set(entries)), "duplicate ZIP entry")
    return {n for n in entries if n.startswith("lib/") and not n.endswith("/")}


def arm64_elf(blob):
    require(len(blob) >= 64 and blob[:7] == b"\x7fELF\x02\x01\x01",
            "not little-endian ELF64")
    h = struct.unpack_from("<16sHHIQQQIHHHHHH", blob)
    require(h[1] == 3 and h[2] == 183, "not AArch64 ET_DYN")
    off, entsize, count = h[5], h[9], h[10]
    require(entsize == 56 and count > 0 and off + entsize * count <= len(blob),
            "invalid ELF program headers")
    loads = 0
    for i in range(count):
        kind, flags, pos, vaddr, _, filesz, memsz, align = struct.unpack_from(
            "<IIQQQQQQ", blob, off + i * entsize)
        if kind == 1:  # PT_LOAD
            loads += 1
            require(align >= 16384 and align & (align - 1) == 0
                    and pos % align == vaddr % align
                    and filesz <= memsz and pos + filesz <= len(blob)
                    and flags & 3 != 3, "unsafe or non-16K ELF load segment")
        if kind == 0x6474E551:  # PT_GNU_STACK
            require(flags & 1 == 0, "executable stack")
    require(loads >= 2, "no ELF load segment inventory")


def cert(path):
    text = path.read_text()
    digests = re.findall(r"^Signer #(\d+) certificate SHA-256 digest: ([0-9a-fA-F]{64})$",
                         text, re.M)
    require(len(digests) == 1 and digests[0][0] == "1", "not exactly one verified signer")
    return digests[0][1].lower()


def verify(out, staged_lib):
    normal = nodes(out / "normal-manifest.txt")
    target = nodes(out / "target-manifest.txt")
    test = nodes(out / "test-manifest.txt")
    package(normal, BASE, False)
    package(target, TARGET, True)
    package(test, TEST, True)
    private_services(normal, False)
    private_services(target, True)
    instrument = single(test, "instrumentation")
    require(instrument.get("android:name") == RUNNER
            and instrument.get("android:targetPackage") == TARGET,
            "wrong instrumentation runner or target")
    require(not any(t == "instrumentation" for _, t, _ in target),
            "instrumentation leaked into target")
    normal_entries = (out / "normal-apk.entries").read_text().splitlines()
    require(not any("m8_epoch_role_diag" in n.lower() or
                    ("xlorie" in n.lower() and n.endswith(".so")) for n in normal_entries),
            "diagnostic or Xlorie library leaked into normal APK")
    with zipfile.ZipFile(out / "m8-process-epoch-arm64-target.apk") as z:
        require(native_entries(z.namelist()) == {LIB}, "wrong target native inventory")
        blob = z.read(LIB)
    with zipfile.ZipFile(out / "m8-process-epoch-arm64-test.apk") as z:
        require(not native_entries(z.namelist()), "native code in instrumentation APK")
    require(blob == staged_lib.read_bytes(), "packaged JNI differs from exact build")
    arm64_elf(blob)
    target_cert = cert(out / "target-signature.txt")
    require(target_cert == cert(out / "test-signature.txt"), "APK signer mismatch")
    print("M8_D3F_NORMAL_APK_ISOLATION=PASS")
    print("M8_D3F_ARM64_TEST_ONLY_PACKAGE_ISOLATION=PASS")
    print("M8_D3F_PRIVATE_THREE_PROCESS_MANIFEST=PASS")
    print("M8_D3F_INSTRUMENTATION_TARGET_IDENTITY=PASS")
    print("M8_D3F_EXACT_ARM64_JNI_AND_16K_LOAD_ALIGNMENT=PASS")
    print("M8_D3F_APK_SIGNER_MATCH=PASS")
    print("JNI_SHA256=" + hashlib.sha256(blob).hexdigest())
    print("SIGNER_CERT_SHA256=" + target_cert)


if __name__ == "__main__":
    require(len(sys.argv) == 3, "usage: verifier EVIDENCE_DIR STAGED_JNI")
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
