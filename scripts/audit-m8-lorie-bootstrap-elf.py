#!/usr/bin/env python3
"""Inventory linked AArch64 ELF loader inputs without executing the image."""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inventory(path, llvm, prefix):
    data = path.read_bytes()
    header = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
    ident, kind, machine = header[:3]
    require(ident[:7] == b"\x7fELF\x02\x01\x01" and kind == 3 and machine == 183,
            "expected little-endian AArch64 ET_DYN")
    phoff, phentsize, phnum = header[5], header[9], header[10]
    require(phentsize == 56 and phnum > 0 and phoff + phentsize * phnum <= len(data),
            "invalid ELF program header table")
    ph = [struct.unpack_from("<IIQQQQQQ", data, phoff + i * phentsize)
          for i in range(phnum)]
    loads = [p for p in ph if p[0] == 1]
    require(loads and all(p[2] + p[5] <= len(data) and p[5] <= p[6] for p in loads),
            "invalid load segments")
    require(not any(p[1] & 3 == 3 for p in loads), "writable executable load segment")
    stacks = [p for p in ph if p[0] == 0x6474e551]
    require(len(stacks) == 1 and not stacks[0][1] & 1, "executable or absent stack declaration")

    def at(address, size):
        matches = [p[2] + address - p[3] for p in loads
                   if p[3] <= address and address + size <= p[3] + p[5]]
        require(len(matches) == 1 and matches[0] + size <= len(data),
                "dynamic address is not uniquely file-backed")
        return data[matches[0]:matches[0] + size]

    def executable(address):
        return any(p[1] & 1 and p[3] <= address < p[3] + p[5] for p in loads)

    dyn = [p for p in ph if p[0] == 2]
    require(len(dyn) == 1 and dyn[0][5] % 16 == 0, "invalid PT_DYNAMIC")
    raw = at(dyn[0][3], dyn[0][5])
    tags = {}
    terminated = False
    for offset in range(0, len(raw), 16):
        tag, val = struct.unpack_from("<qQ", raw, offset)
        if tag == 0:
            terminated = True
            break
        tags.setdefault(tag, []).append(val)
    require(terminated, "unterminated dynamic segment")

    def one(tag, default=None):
        vals = tags.get(tag, [])
        require(len(vals) <= 1, "duplicate singleton dynamic tag")
        return vals[0] if vals else default

    strings = at(one(5), one(10))

    def string(off):
        end = strings.find(b"\0", off)
        require(0 <= off < len(strings) and end >= off, "invalid dynamic string")
        return strings[off:end].decode("ascii")

    require(string(one(14)) == "libXlorie.so", "unexpected SONAME")
    needed = [string(v) for v in tags.get(1, [])]
    require(needed and len(needed) == len(set(needed)), "invalid direct DT_NEEDED")
    require(not any(t in tags for t in (15, 22, 29, 32, 33)),
            "unexpected RPATH, TEXTREL, RUNPATH or PREINIT")
    require(not one(30, 0) & 4, "DF_TEXTREL")
    require(one(0x6ffffffb, 0) & 8, "DF_1_NODELETE absent")
    require(not any(t in tags for t in (0x7ffffffd, 0x7fffffff)),
            "unexpected auxiliary/filter dependency")

    # Standard RELA entries can resolve direct relative relocations. Packed
    # Android relocations/RELR and symbolic targets remain raw evidence;
    # never interpret raw array words as proof of an invoked function.
    rel = {}
    if 7 in tags:
        require(one(9) == 24 and one(8) % 24 == 0, "invalid DT_RELA")
        buf = at(one(7), one(8))
        for pos in range(0, len(buf), 24):
            offset, info, addend = struct.unpack_from("<QQq", buf, pos)
            if info == 1027:
                require(offset not in rel, "duplicate relative relocation")
                rel[offset] = addend

    def array(addr_tag, size_tag):
        address, size = one(addr_tag), one(size_tag)
        require((address is None) == (size is None), "incomplete dynamic array")
        if address is None:
            return []
        require(size % 8 == 0 and size <= len(data), "invalid dynamic array size")
        buf = at(address, size)
        slots = []
        for offset in range(0, size, 8):
            slot = address + offset
            resolved = rel.get(slot)
            if resolved is not None:
                require(executable(resolved), "relative array target is not executable")
            slots.append({"address": hex(slot), "raw_word": hex(struct.unpack_from("<Q", buf, offset)[0]),
                          "relative_target": hex(resolved) if resolved is not None else None,
                          "resolution": "RELA_RELATIVE" if resolved is not None else "UNRESOLVED"})
        return slots

    direct = {}
    for tag, name in ((12, "init"), (13, "fini")):
        value = one(tag)
        if value is not None:
            require(executable(value), "direct initializer/finalizer is not executable")
        direct[name] = hex(value) if value is not None else None
    result = {"sha256": hashlib.sha256(data).hexdigest(), "needed": needed,
              "flags_1": hex(one(0x6ffffffb)), "direct": direct,
              "init_array": array(25, 27), "fini_array": array(26, 28),
              "dynamic_tags": {hex(t): [hex(v) for v in vals] for t, vals in sorted(tags.items())},
              "constructor_side_effects_verified": False,
              "transitive_device_dependency_closure_verified": False}
    prefix.parent.mkdir(parents=True, exist_ok=True)
    for tool, args, suffix in (
        ("llvm-readelf", ["-rW"], "-relocations.txt"),
        ("llvm-readelf", ["-SW"], "-sections.txt"),
        ("llvm-readelf", ["-dW"], "-dynamic.txt"),
        ("llvm-nm", ["--numeric-sort", "--defined-only", "--demangle"], "-symbols.txt"),
    ):
        with Path(str(prefix) + suffix).open("wb") as out:
            subprocess.run([str(llvm / tool), *args, str(path)], stdout=out, check=True)
    Path(str(prefix) + ".json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print("M8_D4A_ELF_INVENTORY=" + prefix.name)
    print("DIRECT_NEEDED=" + ",".join(needed))
    print("INIT_ARRAY_SLOTS=" + str(len(result["init_array"])))
    print("FINI_ARRAY_SLOTS=" + str(len(result["fini_array"])))
    return result


def compare(base, candidate):
    require(base["needed"] == candidate["needed"], "direct dependency order or membership changed")
    require(base["flags_1"] == candidate["flags_1"], "loader flags changed")
    for name in ("init", "fini"):
        require((base["direct"][name] is None) == (candidate["direct"][name] is None),
                "direct initializer/finalizer presence changed")
    for name in ("init_array", "fini_array"):
        require(len(base[name]) == len(candidate[name]), "dynamic array slot count changed: " + name)
    require(base["sha256"] != candidate["sha256"], "candidate binary did not change")
    print("M8_D4A_DIRECT_DEPENDENCY_INVENTORY_UNCHANGED=PASS")
    print("M8_D4A_DYNAMIC_INIT_FINI_SLOT_COUNTS_UNCHANGED=PASS")
    print("M8_D4A_CONSTRUCTOR_SIDE_EFFECTS_VERIFIED=false")
    print("M8_D4A_TRANSITIVE_DEVICE_DEPENDENCY_CLOSURE_VERIFIED=false")
    print("M8_D4A_REAL_XLORIE_LOAD_AUTHORIZED=false")


def selftest():
    base = {"sha256": "a", "needed": ["libc.so", "libm.so"], "flags_1": "0x8",
            "direct": {"init": None, "fini": None},
            "init_array": [{}], "fini_array": []}
    good = copy.deepcopy(base)
    good["sha256"] = "b"
    with contextlib.redirect_stdout(io.StringIO()):
        compare(base, good)
    cases = [
        ("needed", ["libm.so", "libc.so"]),
        ("needed", ["libc.so", "libm.so", "unexpected.so"]),
        ("flags_1", "0x0"),
        ("direct", {"init": "0x1000", "fini": None}),
        ("init_array", [{}, {}]),
        ("fini_array", [{}]),
        ("sha256", "a"),
    ]
    for field, value in cases:
        bad = copy.deepcopy(good)
        bad[field] = value
        try:
            compare(base, bad)
        except ValueError:
            continue
        raise ValueError("accepted loader inventory drift: " + field)
    print("M8_D4A_LOADER_COMPARISON_NEGATIVE_CONTROLS=PASS")
    print("M8_D4A_LOADER_COMPARISON_NEGATIVE_CONTROL_COUNT=" + str(len(cases)))


def main():
    if sys.argv[1] == "selftest" and len(sys.argv) == 2:
        selftest()
    elif sys.argv[1] == "inventory" and len(sys.argv) == 5:
        inventory(*(Path(x) for x in sys.argv[2:]))
    elif sys.argv[1] == "compare" and len(sys.argv) == 4:
        base, candidate = (json.loads(Path(x).read_text()) for x in sys.argv[2:])
        compare(base, candidate)
    else:
        raise ValueError("usage: inventory ELF LLVM_DIR PREFIX | compare BASE_JSON CANDIDATE_JSON")


if __name__ == "__main__":
    main()
