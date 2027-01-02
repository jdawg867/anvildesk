#!/usr/bin/env python3
"""D4E: static API-24 import/ABI contract, never execute the candidate or stubs."""
import copy
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

NDK = "29.0.14206865"
NEEDED = ["libGLESv2.so", "libandroid.so", "libmediandk.so", "liblog.so", "libm.so",
          "libz.so", "libEGL.so", "libdl.so", "libc.so"]
LOOKUP = {"dlopen", "android_dlopen_ext", "dlsym", "dlvsym", "eglGetProcAddress"}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def elf(path):
    data = path.read_bytes()
    h = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
    require(h[0][:7] == b"\x7fELF\x02\x01\x01" and h[1:3] == (3, 183),
            f"{path}: not AArch64 ELF64 ET_DYN")
    shoff, entsize, count = h[6], h[11], h[12]
    require(entsize == 64 and count > 0 and shoff + count * entsize <= len(data),
            f"{path}: invalid sections")
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * entsize)
                for i in range(count)]

    def section(i):
        require(0 < i < count, "invalid linked section index")
        s = sections[i]
        require(s[1] != 8 and s[4] + s[5] <= len(data), "invalid file-backed section")
        return data[s[4]:s[4] + s[5]]

    def one(kind, optional=False):
        ids = [i for i, s in enumerate(sections) if s[1] == kind]
        require(len(ids) == 1 or optional and not ids, f"invalid section kind {kind:#x}")
        return ids[0] if ids else None

    def string(buf, i):
        require(0 <= i < len(buf), "invalid string offset")
        end = buf.find(b"\0", i)
        require(end >= i, "unterminated ELF string")
        return buf[i:end].decode("ascii")

    dynsym = one(11)
    ds = sections[dynsym]
    syms, strings = section(dynsym), section(ds[6])
    require(sections[ds[6]][1] == 3 and ds[9] == 24 and len(syms) % 24 == 0,
            "invalid dynamic symbols")
    n = len(syms) // 24
    require(n > 1, "empty dynamic symbol table")

    di = one(6)
    d = sections[di]
    dynamic, dstrings = section(di), section(d[6])
    require(d[6] == ds[6] and d[9] == 16 and len(dynamic) % 16 == 0,
            "invalid dynamic table")
    tags = {}
    for tag, val in struct.iter_unpack("<qQ", dynamic):
        if tag == 0:
            break
        tags.setdefault(tag, []).append(val)
    else:
        raise ValueError("unterminated dynamic table")
    require(len(tags.get(14, [])) == 1, "missing or duplicate SONAME")
    soname = string(dstrings, tags[14][0])
    needed = [string(dstrings, v) for v in tags.get(1, [])]

    # GNU symbol version definitions and needs use different name spaces.
    # The version index in each dynamic-symbol row determines which map is used.
    vers = one(0x6fffffff, True)
    if vers is not None:
        require(sections[vers][6] == dynsym and len(section(vers)) == 2 * n,
                "invalid version symbol table")
        indices = struct.unpack(f"<{n}H", section(vers))
    else:
        indices = [0] + [1] * (n - 1)
    needs, defs = {}, {}

    def records(kind, fmt, visit):
        i = one(kind, True)
        if i is None:
            return
        s = sections[i]
        require(s[6] == ds[6] and s[7] > 0, "invalid version section link/count")
        buf, pos = section(i), 0
        size = struct.calcsize(fmt)
        for index in range(s[7]):
            require(pos + size <= len(buf), "truncated version record")
            row = struct.unpack_from(fmt, buf, pos)
            step = row[-1]
            visit(buf, pos, row)
            if index + 1 == s[7]:
                require(step == 0, "version record count mismatch")
            else:
                require(step >= size and pos + step < len(buf), "bad version record chain")
                pos += step

    def need(buf, pos, row):
        ver, count, file, aux, _ = row
        require(ver == 1 and count > 0 and aux >= 16, "invalid version need")
        lib = string(strings, file)
        require(lib in needed, "version provider missing from DT_NEEDED")
        a = pos + aux
        for j in range(count):
            require(a + 16 <= len(buf), "truncated version need auxiliary")
            _, flags, v, name, step = struct.unpack_from("<IHHII", buf, a)
            idx = v & 0x7fff
            require(idx > 1 and idx not in needs, "duplicate version need index")
            needs[idx] = (lib, string(strings, name))
            if j + 1 == count:
                require(step == 0, "version need auxiliary count mismatch")
            else:
                require(step >= 16, "bad version need auxiliary chain")
                a += step

    def definition(buf, pos, row):
        ver, _, idx, count, _, aux, _ = row
        require(ver == 1 and count > 0 and aux >= 20, "invalid version definition")
        idx &= 0x7fff
        require(idx > 0 and idx not in defs, "duplicate version definition index")
        a = pos + aux
        for j in range(count):
            require(a + 8 <= len(buf), "truncated version definition auxiliary")
            name, step = struct.unpack_from("<II", buf, a)
            if j == 0:
                defs[idx] = string(strings, name)
            if j + 1 == count:
                require(step == 0, "version definition auxiliary count mismatch")
            else:
                require(step >= 8, "bad version definition auxiliary chain")
                a += step

    records(0x6ffffffe, "<HHIII", need)
    records(0x6ffffffd, "<HHHHIII", definition)
    require(vers is not None or not (needs or defs), "missing symbol version table")
    imports, exports = [], []
    for i, row in enumerate(struct.iter_unpack("<IBBHQQ", syms)):
        name, info, other, shndx, _, _ = row
        if i == 0:
            require(row == (0, 0, 0, 0, 0, 0), "non-null first symbol")
            continue
        binding, typ, vis = info >> 4, info & 15, other & 3
        idx, hidden = indices[i] & 0x7fff, bool(indices[i] & 0x8000)
        if binding == 0:
            continue
        name = string(strings, name)
        require(name, "unnamed nonlocal dynamic symbol")
        if shndx == 0:
            require(binding in (1, 2) and vis == 0 and idx != 0,
                    f"unsupported undefined symbol {name}")
            require(idx == 1 or idx in needs, f"unknown required version {name}")
            provider, version = needs.get(idx, (None, None))
            imports.append(dict(index=i, name=name, weak=binding == 2, type=typ,
                                provider=provider, version=version))
        elif binding in (1, 2, 10) and vis in (0, 3) and idx != 0:
            require(idx == 1 or idx in defs, f"unknown defined version {name}")
            exports.append(dict(name=name, version=defs.get(idx) if idx > 1 else None,
                                default=not hidden, type=typ))
    return dict(sha256=digest(data), soname=soname, needed=needed, imports=imports,
                exports=exports, version_needs=sorted([list(x) for x in needs.values()]))


def validate(candidate, inventory, containment, stubs):
    require(candidate["soname"] == "libXlorie.so" and candidate["needed"] == NEEDED,
            "unexpected candidate SONAME or ordered direct dependencies")
    require(candidate["sha256"] == inventory["sha256"] == containment["contained_sha256"],
            "candidate not bound to D4D containment")
    require(inventory["needed"] == containment["direct_needed"] == NEEDED,
            "D4D dependency evidence drift")
    require(containment["project_owned_automatic_initializer_roots"] == 0 and
            containment["init_slots_after"] == containment["fini_slots_after"] == 2 and
            containment["real_xlorie_load_authorized"] is False,
            "missing contained predecessor or denial")
    require(list(stubs) == NEEDED, "missing or extra stub")
    for name, stub in stubs.items():
        require(stub["soname"] == name and stub["exports"], f"bad stub {name}")
    require(candidate["imports"] and any(not x["weak"] for x in candidate["imports"]),
            "missing candidate imports")
    for lib, version in candidate["version_needs"]:
        require(lib in stubs and any(e["version"] == version for e in stubs[lib]["exports"]),
                f"unavailable required version node {lib}:{version}")
    rows = []
    for imp in candidate["imports"]:
        require((imp["provider"] is None) == (imp["version"] is None), "partial import version")
        matches = []
        for lib, stub in stubs.items():
            if imp["provider"] is not None and lib != imp["provider"]:
                continue
            for e in stub["exports"]:
                # A versioned reference accepts an exact version even if non-default.
                # An unversioned reference may only use a default visible export.
                if e["name"] == imp["name"] and (
                    e["version"] == imp["version"] if imp["version"] is not None else e["default"]
                ):
                    matches.append(dict(soname=lib, version=e["version"], type=e["type"]))
        rows.append(dict(**imp, declared_api24_matches=matches))
    return rows


def review(candidate, inv, containment, stubs):
    rows = validate(candidate, inv, containment, stubs)
    missing = [r for r in rows if not r["weak"] and not r["declared_api24_matches"]]
    require(not missing, "unmatched strong imports: " + ", ".join(
        f"{r['name']}@{r['version']}:{r['provider']}" for r in missing))
    return rows


def controls(candidate, inv, contained, stubs):
    def reject(c, i, v, s):
        try:
            review(c, i, v, s)
        except ValueError:
            return
        raise ValueError("accepted mutated static dependency contract")

    bad = copy.deepcopy(candidate); bad["needed"].reverse()
    reject(bad, inv, contained, stubs)
    bad = copy.deepcopy(candidate); bad["needed"].append("libc++_shared.so")
    reject(bad, inv, contained, stubs)
    bad = copy.deepcopy(inv); bad["sha256"] = "0" * 64
    reject(candidate, bad, contained, stubs)
    bad = copy.deepcopy(contained); bad["real_xlorie_load_authorized"] = True
    reject(candidate, inv, bad, stubs)
    bad = copy.deepcopy(stubs); bad.pop(NEEDED[-1])
    reject(candidate, inv, contained, bad)
    bad = copy.deepcopy(stubs); bad[NEEDED[0]]["soname"] = "wrong.so"
    reject(candidate, inv, contained, bad)
    bad = copy.deepcopy(candidate)
    imp = next(x for x in bad["imports"] if not x["weak"])
    imp["name"] = "__m8_missing_strong_export__"
    reject(bad, inv, contained, stubs)
    bad = copy.deepcopy(candidate)
    imp = next(x for x in bad["imports"] if not x["weak"])
    imp["provider"], imp["version"] = NEEDED[0], "__M8_UNAVAILABLE_VERSION__"
    reject(bad, inv, contained, stubs)
    # Positive weak-missing and negative wrong-version/default cases are tested
    # explicitly rather than silently assigning a strong unresolved import.
    bad = copy.deepcopy(candidate)
    imp = dict(bad["imports"][0], index=max(x["index"] for x in bad["imports"]) + 1,
               name="__m8_optional_weak__", weak=True, provider=None, version=None)
    bad["imports"].append(imp)
    rows = review(bad, inv, contained, stubs)
    require(any(r["name"] == imp["name"] and not r["declared_api24_matches"] for r in rows),
            "optional missing weak symbol not recorded")
    bad = copy.deepcopy(candidate)
    imp = next(x for x in bad["imports"] if not x["weak"])
    imp.update(name="__m8_nondefault_only__", provider=None, version=None)
    altered = copy.deepcopy(stubs)
    altered[NEEDED[0]]["exports"].append(dict(name=imp["name"], version="M8_PRIVATE",
                                                default=False, type=2))
    reject(bad, inv, contained, altered)
    return 9


def main():
    require(len(sys.argv) == 6, "usage: ELF NDK_DIR CONTAINED_INVENTORY CONTAINMENT_JSON OUT")
    lib, ndk, inv, containment, out = map(Path, sys.argv[1:])
    require(re.search(r"^Pkg\.Revision\s*=\s*" + re.escape(NDK) + r"\s*$",
                      (ndk / "source.properties").read_text(), re.M), "wrong NDK revision")
    root = ndk / "toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/24"
    candidate, inventory, contained = elf(lib), json.loads(inv.read_text()), json.loads(containment.read_text())
    stubs = {name: elf(root / name) for name in NEEDED}
    # Preserve each raw static match even if strong resolution later fails.
    rows = validate(candidate, inventory, contained, stubs)
    result = dict(candidate_sha256=candidate["sha256"], ndk_revision=NDK, abi="arm64-v8a",
                  api=24, direct_needed=NEEDED, version_needs=candidate["version_needs"],
                  stubs={k: dict(sha256=v["sha256"], declared_needed=v["needed"],
                                 exported_symbol_rows=len(v["exports"])) for k, v in stubs.items()},
                  imports=rows, unresolved_weak=[r for r in rows if r["weak"] and not r["declared_api24_matches"]],
                  ambiguous=[r for r in rows if len({m["soname"] for m in r["declared_api24_matches"]}) > 1],
                  explicit_runtime_lookup_imports=[r["name"] for r in rows if r["name"] in LOOKUP],
                  static_contract_pass=False, device_transitive_dependency_closure_verified=False,
                  device_linker_namespace_verified=False, runtime_lookup_targets_verified=False,
                  runtime_constructor_safety_verified=False, real_art_registration_verified=False,
                  real_xlorie_loaded=False, real_xlorie_load_authorized=False,
                  production_native_load_authorized=False, production_restart_authorized=False)
    out.mkdir(parents=True, exist_ok=True)
    report = out / "api24-contract.json"
    report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    review(candidate, inventory, contained, stubs)
    count = controls(candidate, inventory, contained, stubs)
    result.update(static_contract_pass=True, negative_controls=count)
    report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print("M8_D4E_EXACT_D4D_CANDIDATE_BINDING=PASS")
    print("M8_D4E_DIRECT_NDK_API24_STUBS=9/9")
    print("M8_D4E_STRONG_IMPORTS=" + str(sum(not r["weak"] for r in rows)))
    print("M8_D4E_UNRESOLVED_WEAK_IMPORTS=" + str(len(result["unresolved_weak"])))
    print("M8_D4E_AMBIGUOUS_STUB_MATCHES=" + str(len(result["ambiguous"])))
    print("M8_D4E_NEGATIVE_CONTROLS=" + str(count))
    print("M8_D4E_DIRECT_API24_STATIC_CONTRACT=PASS")


if __name__ == "__main__":
    main()
