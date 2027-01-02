#!/usr/bin/env python3
"""D4D: verify the contained linked ELF, never execute it."""
import collections
import copy
import json
from pathlib import Path
import re
import sys

BASE_INIT = ("init_have_lse_atomics", "__init_cpu_features", "check_syscall_support",
             "_GLOBAL__sub_I_cmdentrypoint.cpp", "(anonymous namespace)::initWorkQueue()")
EXPECTED = {"init_array": BASE_INIT[:2], "fini_array": ("__on_dlclose_late", "__on_dlclose")}
ALLOWED_RELOC = {"R_AARCH64_ABS64", "R_AARCH64_GLOB_DAT", "R_AARCH64_JUMP_SLOT", "R_AARCH64_RELATIVE"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def resolve(inv, symbols, relocs):
    names = collections.defaultdict(list)
    for line in symbols.splitlines():
        m = re.match(r"^([0-9a-fA-F]+)\s+(\S)\s+(.+)$", line)
        if m:
            address, kind, name = m.groups()
            require(kind not in ("i", "I"), "indirect function must be reviewed")
            names[int(address, 16)].append((kind, name))
    rows = collections.defaultdict(list)
    counts = collections.Counter()
    for line in relocs.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+(R_AARCH64_\w+)\s*(.*)$", line)
        if m:
            addr, info, kind, addend = m.groups()
            require(kind in ALLOWED_RELOC, "unexpected relocation class " + kind)
            rows[int(addr, 16)].append((int(info, 16), kind, addend.strip()))
            counts[kind] += 1
    require(counts and names, "empty symbol or relocation evidence")
    result = {}
    seen = set()
    for array, expected in EXPECTED.items():
        slots = inv[array]
        require(len(slots) == len(expected), "unexpected contained slot count: " + array)
        result[array] = []
        for index, (slot, name) in enumerate(zip(slots, expected)):
            a, t = int(slot["address"], 16), int(slot["relative_target"], 16)
            require(slot["resolution"] == "RELA_RELATIVE" and int(slot["raw_word"], 16) == 0
                    and a not in seen and a % 8 == 0 and t % 4 == 0, "unexpected root slot")
            if index:
                require(a == int(slots[index-1]["address"], 16) + 8, "noncontiguous root array")
            seen.add(a)
            r = rows.get(a, [])
            require(len(r) == 1 and r[0][:2] == (1027, "R_AARCH64_RELATIVE")
                    and re.fullmatch(r"[0-9a-fA-F]+", r[0][2]) and int(r[0][2], 16) == t,
                    "invalid contained root relocation")
            require(names[t] == [("t", name)], "unexpected contained root symbol: " + name)
            result[array].append(name)
    all_names = {name for entries in names.values() for _, name in entries}
    for name in BASE_INIT[2:]:
        require(name not in all_names, "removed application root symbol survived: " + name)
    for name in ("m8_lorie_server_resources_once", "m8_lorie_server_resources_ready",
                 "m8_lorie_server_resources_preparing", "m8_lorie_prepare_server_workqueue",
                 "m8_lorie_bootstrap_registered", "m8_lorie_role_starting", "m8_lorie_role_live"):
        require(name in all_names, "missing hidden linked boundary " + name)
    require(any(n.startswith("m8CompileOnlyBootstrap(") for n in all_names), "private bootstrap lost")
    return result, dict(sorted(counts.items()))


def compare(base, contained, syms, relocs):
    require(base["sha256"] != contained["sha256"], "contained image did not change")
    require(len(base["init_array"]) == 5 and len(base["fini_array"]) == 2, "wrong D4C baseline")
    require(base["needed"] == contained["needed"] and base["flags_1"] == contained["flags_1"],
            "direct dependency order or NODELETE flags changed")
    require(base["direct"] == contained["direct"] == {"init": None, "fini": None},
            "unexpected direct callback")
    require(set(base["dynamic_tags"]) == set(contained["dynamic_tags"]), "new/missing ELF loader tag")
    roots, relocations = resolve(contained, syms, relocs)
    return {"pre_containment_sha256": base["sha256"], "contained_sha256": contained["sha256"],
            "init_slots_before": 5, "init_slots_after": 2, "fini_slots_before": 2, "fini_slots_after": 2,
            "remaining_roots": roots, "relocation_counts": relocations,
            "direct_needed": contained["needed"], "project_owned_automatic_initializer_roots": 0,
            "runtime_constructor_safety_verified": False,
            "actual_server_resource_execution_verified": False,
            "transitive_device_dependencies_verified": False,
            "real_art_registration_verified": False, "real_xlorie_load_authorized": False,
            "production_native_load_authorized": False, "production_restart_authorized": False}


def main():
    if len(sys.argv) != 4:
        raise ValueError("usage: D4C_INVENTORY CONTAINED_PREFIX OUTPUT_JSON")
    base = json.loads(Path(sys.argv[1]).read_text())
    p = sys.argv[2]
    contained = json.loads(Path(p + ".json").read_text())
    syms = Path(p + "-symbols.txt").read_text()
    relocs = Path(p + "-relocations.txt").read_text()
    result = compare(base, contained, syms, relocs)
    tests = []
    bad = copy.deepcopy(contained); bad["needed"].append("unknown.so"); tests.append((bad, syms, relocs))
    bad = copy.deepcopy(contained); bad["init_array"].append(dict(bad["init_array"][0])); tests.append((bad, syms, relocs))
    bad = copy.deepcopy(contained); bad["direct"]["init"] = "0x1000"; tests.append((bad, syms, relocs))
    bad = copy.deepcopy(contained); bad["dynamic_tags"]["0x24"] = ["0x0"]; tests.append((bad, syms, relocs))
    bad = copy.deepcopy(contained); bad["init_array"][0]["relative_target"] = "0x4"; tests.append((bad, syms, relocs))
    tests.append((contained, syms.replace("init_have_lse_atomics", "unexpected_root"), relocs))
    tests.append((contained, syms + "\n0000000000000004 i unexpected_ifunc\n", relocs))
    tests.append((contained, syms, relocs.replace("R_AARCH64_RELATIVE", "R_AARCH64_IRELATIVE", 1)))
    for args in tests:
        try:
            compare(base, *args)
        except ValueError:
            continue
        raise ValueError("accepted contained loader drift")
    result["negative_controls"] = len(tests)
    Path(sys.argv[3]).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print("M8_D4D_PROJECT_INITIALIZER_SLOTS_REMOVED=3")
    print("M8_D4D_INIT_ARRAY_SLOTS=2")
    print("M8_D4D_FINI_ARRAY_SLOTS=2")
    print("M8_D4D_REMAINING_EXACT_COMPILER_CRT_ROOTS=PASS")
    print("M8_D4D_LOADER_NEGATIVE_CONTROLS=8")
    print("M8_D4D_REAL_XLORIE_LOAD_AUTHORIZED=false")


if __name__ == "__main__":
    main()
