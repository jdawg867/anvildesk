#!/usr/bin/env python3
"""Resolve and inspect the exact D4A loader roots. This never loads an ELF.

Inventory proof is deliberately narrower than a constructor/callee safety proof.
The platform dependency closure, ART registration, and load authority stay false.
"""
import collections
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

EXPECTED = {
    "init_array": (
        "init_have_lse_atomics",
        "__init_cpu_features",
        "check_syscall_support",
        "_GLOBAL__sub_I_cmdentrypoint.cpp",
        "(anonymous namespace)::initWorkQueue()",
    ),
    "fini_array": ("__on_dlclose_late", "__on_dlclose"),
}
DIRECT_NEEDED = (
    "libGLESv2.so", "libandroid.so", "libmediandk.so", "liblog.so",
    "libm.so", "libz.so", "libEGL.so", "libdl.so", "libc.so",
)
# This exact linked candidate has only ordinary RELA and PLT RELA.
# A new loader tag or relocation class requires explicit review, not silent
# fallthrough into an older audit that cannot account for new callbacks.
DYNAMIC_TAGS = frozenset(int(x, 16) for x in (
    "1 2 3 5 6 7 8 9 a b e 14 17 19 1a 1b 1c 1e "
    "6ffffef5 6ffffff0 6ffffff9 6ffffffb 6ffffffe 6fffffff"
).split())
RELOC_COUNTS = {
    "R_AARCH64_ABS64": 729,
    "R_AARCH64_GLOB_DAT": 314,
    "R_AARCH64_JUMP_SLOT": 1561,
    "R_AARCH64_RELATIVE": 6795,
}
APP_ROOTS = frozenset(EXPECTED["init_array"][3:])


def require(ok, why):
    if not ok:
        raise ValueError(why)


def parse_nm(text, sized=False):
    pattern = (r"^([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+(\S)\s+(.+)$"
               if sized else r"^([0-9a-fA-F]+)\s+(\S)\s+(.+)$")
    result = collections.defaultdict(list)
    for line in text.splitlines():
        m = re.match(pattern, line)
        if m:
            if sized:
                address, size, kind, name = m.groups()
            else:
                address, kind, name = m.groups()
                size = "0"
            require(kind not in ("i", "I"), "indirect-function symbol needs review: " + name)
            result[int(address, 16)].append((kind, name, int(size, 16)))
    require(bool(result), "empty symbol inventory")
    return result


def parse_relocations(text):
    rows = collections.defaultdict(list)
    counts = collections.Counter()
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+(R_AARCH64_\w+)\s*(.*)$", line)
        if m:
            offset, info, kind, remainder = m.groups()
            counts[kind] += 1
            rows[int(offset, 16)].append((int(info, 16), kind, remainder.strip()))
    require(dict(counts) == RELOC_COUNTS, "loader relocation counts or classes changed")
    return rows, dict(sorted(counts.items()))


def resolve(inv, symbols, relocations):
    require(tuple(inv["needed"]) == DIRECT_NEEDED, "direct dependency drift")
    require(int(inv["flags_1"], 16) == 9, "loader flags drift")
    require(inv["direct"] == {"init": None, "fini": None}, "direct init/fini callback drift")
    require({int(x, 16) for x in inv["dynamic_tags"]} == DYNAMIC_TAGS, "dynamic tag drift")
    nm = parse_nm(symbols)
    rel, counts = parse_relocations(relocations)
    roots = []
    seen = set()
    for array, expected in EXPECTED.items():
        slots = inv[array]
        require(len(slots) == len(expected), "loader slot count drift: " + array)
        for index, (slot, name) in enumerate(zip(slots, expected)):
            require(slot["resolution"] == "RELA_RELATIVE" and int(slot["raw_word"], 16) == 0,
                    "nonstandard loader slot")
            addr = int(slot["address"], 16)
            target = int(slot["relative_target"], 16)
            require(addr not in seen and addr % 8 == 0 and target % 4 == 0,
                    "duplicate or misaligned loader slot")
            seen.add(addr)
            if index:
                require(addr == int(slots[index - 1]["address"], 16) + 8, "noncontiguous array")
            entry = rel.get(addr, [])
            require(len(entry) == 1, "loader slot lacks unique relocation")
            info, kind, addend = entry[0]
            require(info == 1027 and kind == "R_AARCH64_RELATIVE"
                    and re.fullmatch(r"[0-9a-fA-F]+", addend) and int(addend, 16) == target,
                    "loader slot relocation mismatch")
            require(nm.get(target) == [("t", name, 0)], "loader root symbol drift: " + name)
            roots.append({
                "array": array, "slot_index": index, "slot_address": hex(addr),
                "target_address": hex(target), "symbol": name,
                "classification": "application_initializer" if name in APP_ROOTS else
                    ("runtime_finalizer" if array == "fini_array" else "runtime_initializer"),
                "execution_order_note": "forward" if array == "init_array" else "reverse",
            })
    require(len({r["target_address"] for r in roots}) == len(roots), "duplicate root targets")
    return {"sha256": inv["sha256"], "direct_needed": list(DIRECT_NEEDED),
            "relocation_counts": counts, "roots": roots,
            "constructor_execution_safety_verified": False,
            "transitive_device_dependencies_verified": False,
            "real_xlorie_load_authorized": False}


def read_inventory(evidence, stage):
    require(stage in ("baseline", "candidate"), "unknown stage")
    inv = json.loads((evidence / (stage + ".json")).read_text())
    return resolve(inv, (evidence / (stage + "-symbols.txt")).read_text(),
                   (evidence / (stage + "-relocations.txt")).read_text())


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def run(llvm, tool, args):
    return subprocess.run([str(llvm / tool), *args], text=True, stdout=subprocess.PIPE,
                          check=True).stdout


def inspect(evidence, stage, elf, llvm, outdir):
    report = read_inventory(evidence, stage)
    require(hashlib.sha256(elf.read_bytes()).hexdigest() == report["sha256"],
            "ELF does not match inspected inventory")
    outdir.mkdir(parents=True, exist_ok=True)
    sized = run(llvm, "llvm-nm", ["--numeric-sort", "--print-size", "--defined-only",
                                 "--demangle", str(elf)])
    sizes = parse_nm(sized, sized=True)
    (outdir / (stage + "-sized-symbols.txt")).write_text(sized)
    for i, root in enumerate(report["roots"]):
        address = int(root["target_address"], 16)
        entries = sizes.get(address, [])
        require(len(entries) == 1, "ambiguous sized symbol")
        kind, name, size = entries[0]
        require(kind == "t" and name == root["symbol"] and 0 < size <= 65536 and size % 4 == 0,
                "invalid root function size: " + root["symbol"])
        end = address + size
        prefix = outdir / (stage + "-" + str(i))
        disasm = run(llvm, "llvm-objdump", ["--disassemble", "--demangle",
                        "--no-show-raw-insn", "--disassemble-zeroes",
                        "--start-address=" + hex(address), "--stop-address=" + hex(end), str(elf)])
        (Path(str(prefix) + "-disassembly.txt")).write_text(disasm)
        lines = []
        for line in disasm.splitlines():
            m = re.match(r"^\s*([0-9a-fA-F]+):\s+(\S+)(?:\s+(.*))?$", line)
            if m:
                offset, op, operand = m.groups()
                lines.append((int(offset, 16), op, operand or ""))
        require([x[0] for x in lines] == list(range(address, end, 4)),
                "incomplete root disassembly: " + root["symbol"])
        # Inventory only, not a proof about indirect targets, tail calls,
        # external calls, relocation preemption, or transitive side effects.
        branches = []
        for offset, op, operand in lines:
            if (op.startswith(("b.", "bc.", "cb", "tb", "blr", "bra", "ret"))
                    or op in ("b", "bl", "br", "svc", "hvc", "smc", "brk")):
                branches.append({"address": hex(offset), "instruction": op, "operands": operand})
        source = run(llvm, "llvm-addr2line", ["--functions", "--demangle", "--inlines",
                     "-e", str(elf), hex(address)])
        (Path(str(prefix) + "-source.txt")).write_text(source)
        root.update({"size": size, "decoded_words": len(lines), "control_transfers": branches,
                     "source_location": source.strip(), "disassembly": prefix.name + "-disassembly.txt",
                     "callee_effects_verified": False})
        print(stage + " " + root["array"] + "[" + str(root["slot_index"]) + "] "
              + root["symbol"] + " size=" + str(size) + " transfers=" + str(len(branches)))
    write_json(outdir / (stage + "-roots.json"), report)
    print("M8_D4B_" + stage.upper() + "_SEVEN_ROOTS_DISASSEMBLED=PASS")


def crosscheck(base, candidate):
    for key in ("direct_needed", "relocation_counts"):
        require(base[key] == candidate[key], "loader inventory differs: " + key)
    require(base["sha256"] != candidate["sha256"], "candidate identical to baseline")
    for report in (base, candidate):
        require(len(report["roots"]) == 7, "incomplete root inventory")
    def identities(report):
        return [(r["array"], r["slot_index"], r["symbol"], r["classification"])
                for r in report["roots"]]
    require(identities(base) == identities(candidate), "root identity drift")
    return {"root_identities": identities(candidate), "direct_needed": candidate["direct_needed"],
            "baseline_sha256": base["sha256"], "candidate_sha256": candidate["sha256"],
            "application_initializer_count": len(APP_ROOTS),
            "load_admission": "BLOCKED_REVIEW_REQUIRED",
            "constructor_execution_safety_verified": False,
            "transitive_device_dependencies_verified": False,
            "role_authority_verified": False, "real_art_registration_verified": False,
            "real_xlorie_loaded": False, "real_xlorie_load_authorized": False,
            "production_native_load_authorized": False, "production_restart_authorized": False}


def compare(outdir):
    base, cand = (json.loads((outdir / (stage + "-roots.json")).read_text())
                  for stage in ("baseline", "candidate"))
    result = crosscheck(base, cand)
    require(all(r["decoded_words"] * 4 == r["size"] and not r["callee_effects_verified"]
                for report in (base, cand) for r in report["roots"]), "missing root disassembly")
    write_json(outdir / "loader-admission.json", result)
    print("M8_D4B_EXACT_SEVEN_LOADER_ROOT_IDENTITIES_UNCHANGED=PASS")
    print("M8_D4B_RELOCATION_CLASSES_AND_COUNTS_UNCHANGED=PASS")
    print("M8_D4B_APPLICATION_INITIALIZER_ROOTS=2")
    print("M8_D4B_LOAD_ADMISSION=BLOCKED_REVIEW_REQUIRED")
    print("M8_D4B_CONSTRUCTOR_EXECUTION_SAFETY_VERIFIED=false")
    print("M8_D4B_TRANSITIVE_DEVICE_DEPENDENCIES_VERIFIED=false")
    print("M8_D4B_REAL_XLORIE_LOAD_AUTHORIZED=false")
    print("M8_D4B_PRODUCTION_NATIVE_LOAD_AUTHORIZED=false")
    print("M8_D4B_PRODUCTION_RESTART_AUTHORIZED=false")


def negative_controls(evidence, stage):
    inv = json.loads((evidence / (stage + ".json")).read_text())
    symbols = (evidence / (stage + "-symbols.txt")).read_text()
    relocs = (evidence / (stage + "-relocations.txt")).read_text()
    # Real linked evidence is the positive fixture.
    resolve(inv, symbols, relocs)
    mutations = []
    bad = copy.deepcopy(inv); bad["init_array"][0]["relative_target"] = "0x4"
    mutations.append((bad, symbols, relocs))
    bad = copy.deepcopy(inv); bad["init_array"].reverse()
    mutations.append((bad, symbols, relocs))
    bad = copy.deepcopy(inv); bad["dynamic_tags"]["0x24"] = ["0x0"]
    mutations.append((bad, symbols, relocs))
    bad = copy.deepcopy(inv); bad["direct"]["init"] = "0x4"
    mutations.append((bad, symbols, relocs))
    bad = copy.deepcopy(inv); bad["needed"].append("extra.so")
    mutations.append((bad, symbols, relocs))
    mutations.append((inv, symbols.replace(EXPECTED["init_array"][0], "unexpected_root"), relocs))
    mutations.append((inv, symbols + "\n0000000000000004 i unexpected_ifunc\n", relocs))
    mutations.append((inv, symbols, relocs.replace("R_AARCH64_RELATIVE", "R_AARCH64_IRELATIVE", 1)))
    for i, (a, b, c) in enumerate(mutations):
        try:
            resolve(a, b, c)
        except ValueError:
            continue
        raise ValueError("accepted loader-root drift control " + str(i))
    print("M8_D4B_ROOT_NEGATIVE_CONTROLS=PASS")
    print("M8_D4B_ROOT_NEGATIVE_CONTROL_COUNT=" + str(len(mutations)))


def main():
    if len(sys.argv) == 7 and sys.argv[1] == "inspect":
        evidence, stage, elf, llvm, outdir = sys.argv[2:]
        inspect(Path(evidence), stage, Path(elf), Path(llvm), Path(outdir))
    elif len(sys.argv) == 3 and sys.argv[1] == "compare":
        compare(Path(sys.argv[2]))
    elif len(sys.argv) == 4 and sys.argv[1] == "negative-controls":
        negative_controls(Path(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "resolve-only":
        print(json.dumps(read_inventory(Path(sys.argv[2]), sys.argv[3]), indent=2))
    else:
        raise ValueError("usage: inspect EVIDENCE STAGE ELF LLVM OUT | compare OUT | negative-controls EVIDENCE STAGE | resolve-only EVIDENCE STAGE")


if __name__ == "__main__":
    main()
