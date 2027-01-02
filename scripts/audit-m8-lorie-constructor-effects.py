#!/usr/bin/env python3
"""Review the observed pre-JNI effects, without loading either ELF."""
import collections
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

SOURCE_PINS = {
    "workqueue.cpp": "0a916dde8c21678a0a1b49627a36ab9da4516df2af03b19c2aaffb746f1f4670",
    "shmem.c": "4ac25c50fa8bf038703537a74bc7dcd2ece70ec6e55d264152cbeb38b23f0d53",
    "m8-lorie-server-connection.h": "35aa50e39279d90e7f036a25457653c07f16a5c359f69971609b9892e09c356a",
}
NAMES = (
    "init_have_lse_atomics", "__init_cpu_features", "check_syscall_support",
    "_GLOBAL__sub_I_cmdentrypoint.cpp", "(anonymous namespace)::initWorkQueue()",
    "__on_dlclose_late", "__on_dlclose",
)
CALLS = (
    ("getauxval@plt", "__system_property_get@plt", "strncmp@plt"),
    ("__system_property_get@plt", "strncmp@plt", "getauxval@plt", "getauxval@plt",
     "__init_cpu_features_constructor"),
    ("__open_2@plt", "read@plt", "close@plt", "strstr@plt", "sscanf@plt",
     "snprintf(char*, unsigned long pass_object_size1, char const*, ...)",
     "readlink@plt", "basename@plt", "strcmp@plt", "__errno@plt", "syscall@plt",
     "__stack_chk_fail@plt"),
    ("__cxa_atexit@plt",),
    ("pthread_spin_init@plt",),
    ("__emutls_unregister_key",),
    ("__cxa_finalize@plt",),
)
SIZES = (152, 140, 292, 28, 80, 8, 16)
SERVER_DTOR = "anvildesk_m8::ServerConnection::~ServerConnection()"
SHM_SNPRINTF = CALLS[2][5]


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_review(sources):
    for name, digest in SOURCE_PINS.items():
        require(sha(sources[name]) == digest, "source drift: " + name)
    queue = sources["workqueue.cpp"].decode()
    shm = sources["shmem.c"].decode()
    require("__attribute__((constructor)) void initWorkQueue()" in queue
            and "constexpr size_t kRingSize = 128;" in queue
            and "pthread_spin_init(&overflowLock, PTHREAD_PROCESS_PRIVATE);" in queue
            and "workQueue = &workQueueSentinel;" in queue, "queue source contract changed")
    require('read(status_fd, buf, sizeof(buf) - 1);' in shm
            and 'if (tracer_str || sscanf(tracer_str,' in shm
            and '__attribute__((unused, constructor))' in shm
            and 'syscall(SYS_shmat);' in shm, "shared-memory source contract changed")
    return dict(SOURCE_PINS)


def parse_symbols(text):
    by_name = collections.defaultdict(list)
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+(\S)\s+(.+)$", line)
        if m:
            a, n, k, name = m.groups()
            by_name[name].append((int(a, 16), int(n, 16), k))
    require(by_name, "no ELF symbols")
    return by_name


def symbol(symbols, name):
    values = symbols.get(name, [])
    require(len(values) == 1, "not a unique data/function symbol: " + name)
    return values[0]


def decode(text):
    instructions = []
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]+):\s+(\S+)(?:\s+(.*))?$", line)
        if m:
            address, op, operands = m.groups()
            instructions.append((int(address, 16), op,
                                 (operands or "").split("//", 1)[0].strip()))
    return instructions


def target(operands):
    m = re.search(r"\b0x([0-9a-f]+) <(.*)>$", operands)
    require(m is not None, "unresolved direct target: " + operands)
    return int(m[1], 16), m[2]


def external_calls(ins, start, end):
    calls = []
    for _, op, args in ins:
        require(op not in ("br", "blr") and not op.startswith(("bra", "blr")),
                "indirect transfer requires review")
        if op in ("b", "bl") or op.startswith(("b.", "bc.", "cb", "tb")):
            address, name = target(args)
            if not start <= address < end:
                require(op in ("b", "bl"), "external conditional transfer")
                calls.append((address, name))
    return calls


def page_value(instruction, reg):
    _, op, args = instruction
    require(op == "adrp" and args.startswith(reg + ", "), "address setup drift")
    address, _ = target(args)
    require(address % 4096 == 0, "unaligned ADRP")
    return address


def immediate(instruction, op, prefix):
    _, actual, args = instruction
    require(actual == op and args.startswith(prefix), "instruction operand drift")
    value = args[len(prefix):]
    require(re.fullmatch(r"0x[0-9a-f]+|[0-9]+", value) is not None, "invalid immediate")
    return int(value, 0)


def expect(ins, index, op, args):
    require(ins[index][1:] == (op, args), "unexpected instruction: " + str(ins[index]))


def rel_target(text, address):
    rows = []
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+(R_AARCH64_\w+)\s*(.*)$", line)
        if m and int(m[1], 16) == address:
            rows.append((int(m[2], 16), m[3], m[4].strip()))
    require(len(rows) == 1 and rows[0][:2] == (1027, "R_AARCH64_RELATIVE")
            and re.fullmatch(r"[0-9a-fA-F]+", rows[0][2]), "unresolved workQueue GOT relocation")
    return int(rows[0][2], 16)


def inspect_stage(root_report, inventory, symbol_text, relocation_text, disassembly):
    require(root_report["sha256"] == inventory["sha256"], "D4A/D4B inventory SHA mismatch")
    require(tuple(r["symbol"] for r in root_report["roots"]) == NAMES, "loader root drift")
    syms = parse_symbols(symbol_text)
    decoded = []
    calls = []
    for i, (root, raw) in enumerate(zip(root_report["roots"], disassembly)):
        start = int(root["target_address"], 16)
        size = root["size"]
        require(size == SIZES[i] and symbol(syms, NAMES[i]) == (start, size, "t"), "root symbol size drift")
        ins = decode(raw)
        require([a for a, _, _ in ins] == list(range(start, start + size, 4)), "incomplete disassembly")
        edges = external_calls(ins, start, start + size)
        require(tuple(name for _, name in edges) == CALLS[i], "pre-JNI call set drift: " + NAMES[i])
        decoded.append(ins); calls.append(edges)

    # Exact C++ destructor registration arguments, not just a function name.
    c = decoded[3]
    require(tuple(x[1] for x in c) == ("nop", "adr", "adrp", "add", "adrp", "add", "b"),
            "server global constructor shape changed")
    destructor = symbol(syms, SERVER_DTOR)
    require(destructor[1:] == (4, "t") and c[1][2].startswith("x0, ")
            and target(c[1][2]) == (destructor[0], SERVER_DTOR), "destructor target drift")
    for i, reg, name in ((2, "x1", "m8ServerConnection"), (4, "x2", "__dso_handle")):
        value = page_value(c[i], reg) + immediate(c[i+1], "add", reg + ", " + reg + ", #")
        require(value == symbol(syms, name)[0], "atexit argument drift: " + name)

    # Exact workqueue write sequence: ring slots, private spinlock, sentinel/GOT.
    q = decoded[4]
    require(tuple(x[1] for x in q) == ("stp", "mov", "mov", "adrp", "add", "str", "add", "cmp",
        "b.ne", "adrp", "add", "mov", "bl", "adrp", "adrp", "add", "ldr", "str", "ldp", "ret"),
        "workqueue instruction shape changed")
    ring = symbol(syms, "(anonymous namespace)::ring")
    require(ring[1] == 128 * 32 and page_value(q[3], "x9") + immediate(q[4], "add", "x9, x9, #") == ring[0],
            "ring layout drift")
    for i, op, args in ((2,"mov","x8, xzr"), (5,"str","x8, [x9], #0x20"),
                         (6,"add","x8, x8, #0x1"), (7,"cmp","x8, #0x80"),
                         (11,"mov","w1, wzr"), (17,"str","x9, [x8]")):
        expect(q, i, op, args)
    require(target(q[8][2])[0] == q[5][0], "ring loop target drift")
    lock = symbol(syms, "(anonymous namespace)::overflowLock")
    require(page_value(q[9], "x0") + immediate(q[10], "add", "x0, x0, #") == lock[0], "spinlock target drift")
    sentinel = symbol(syms, "(anonymous namespace)::workQueueSentinel")
    require(page_value(q[14], "x9") + immediate(q[15], "add", "x9, x9, #") == sentinel[0], "sentinel target drift")
    m = re.fullmatch(r"x8, \[x8, #(0x[0-9a-f]+)\]", q[16][2])
    require(m is not None, "workQueue GOT address drift")
    got = page_value(q[13], "x8") + int(m[1], 16)
    require(rel_target(relocation_text, got) == symbol(syms, "workQueue")[0], "workQueue write target drift")

    # Correct D4B's coarse runtime label: this comes from upstream shmem.c.
    s = decoded[2]
    syscall = next(i for i, x in enumerate(s) if x[1] == "bl" and target(x[2])[1] == "syscall@plt")
    expect(s, syscall - 1, "mov", "w0, #0xc4")
    # errno reset precedes the variadic probe. The linked conditional state byte
    # write is verified; no runtime assertion is made about taking this path.
    expect(s, syscall - 2, "str", "wzr, [x0]")
    writes = [(i, x) for i, x in enumerate(s) if x[1] == "strb" and x[2].startswith("w9, [x8, #")]
    require(len(writes) == 1, "shared-memory flag write drift")
    i, x = writes[0]
    expect(s, i-1, "mov", "w9, #0x1")
    m = re.fullmatch(r"w9, \[x8, #(0x[0-9a-f]+)\]", x[2])
    require(m is not None and page_value(s[i-2], "x8") + int(m[1], 16) == symbol(syms, "syscall_supported")[0],
            "shared-memory flag symbol mismatch")

    # Confirm all observed direct-call targets without treating this as a
    # complete call graph. Capture four local callees for future manual review.
    local_callees = [(SERVER_DTOR, destructor[0], destructor[1])]
    for name, edges in (("__init_cpu_features_constructor", calls[1]),
                        (SHM_SNPRINTF, calls[2]), ("__emutls_unregister_key", calls[5])):
        a = next(a for a, n in edges if n == name)
        values = [v for v in syms.get(name, []) if v[0] == a]
        require(len(values) == 1 and values[0][2] == "t" and 0 < values[0][1] <= 65536,
                "local callee target drift: " + name)
        local_callees.append((name, a, values[0][1]))

    return {
        "sha256": root_report["sha256"],
        "all_seven_root_direct_transfers_reviewed": True,
        "root_direct_calls": {name: [n for _, n in edges] for name, edges in zip(NAMES, calls)},
        "project_owned_initializer_roots": [
            {"name": NAMES[2], "source": "lorie/shm/shmem.c", "effects": ["procfs reads", "conditional syscall probe", "errno and capability flag write"],
             "source_defects": ["read result unchecked and buffer not explicitly terminated", "inverted tracer_str check may pass NULL to sscanf", "variadic shmat probe omits required arguments"]},
            {"name": NAMES[3], "source": "lorie/cmdentrypoint.cpp", "effects": ["__cxa_atexit destructor registration for m8ServerConnection"]},
            {"name": NAMES[4], "source": "lorie/workqueue.cpp", "effects": ["128 ring sequence writes", "spinlock initialization with unchecked return", "global workQueue sentinel publication"]},
        ],
        "local_callees": [{"name": n, "address": hex(a), "size": z} for n, a, z in local_callees],
        "workqueue_got_address": hex(got),
        "constructor_safety_verified": False,
        "load_admission": "BLOCKED_REVIEW_REQUIRED",
    }


def run_review(d4b, d4a, sources, output):
    pins = source_review(sources)
    output.mkdir(parents=True, exist_ok=True)
    reports = {}
    for stage in ("baseline", "candidate"):
        root = json.loads((d4b / (stage + "-roots.json")).read_text())
        inv = json.loads((d4a / (stage + ".json")).read_text())
        syms = (d4b / (stage + "-sized-symbols.txt")).read_text()
        rels = (d4a / (stage + "-relocations.txt")).read_text()
        dis = [(d4b / (stage + "-" + str(i) + "-disassembly.txt")).read_text() for i in range(7)]
        report = inspect_stage(root, inv, syms, rels, dis)
        # Negative controls against the actual linked reports.
        mutations = []
        bad = copy.deepcopy(root); bad["sha256"] = "0" * 64
        mutations.append((bad, inv, syms, rels, dis))
        mutations.append((root, inv, syms.replace(" d m8ServerConnection", " d unexpectedServerConnection"), rels, dis))
        got = int(report["workqueue_got_address"], 16)
        bad_rel = re.sub(r"(?m)^" + format(got, "016x") + r"\s+.*$", "", rels, count=1)
        require(bad_rel != rels, "negative control did not change GOT relocation")
        mutations.append((root, inv, syms, bad_rel, dis))
        for i, old, new in ((2, "syscall@plt", "unexpected@plt"), (3, "__cxa_atexit@plt", "unexpected@plt"),
                            (4, "pthread_spin_init@plt", "unexpected@plt"), (4, "#0x80", "#0x81")):
            bad = list(dis); bad[i] = bad[i].replace(old, new)
            require(bad[i] != dis[i], "negative control did not change disassembly")
            mutations.append((root, inv, syms, rels, bad))
        for args in mutations:
            try:
                inspect_stage(*args)
            except ValueError:
                continue
            raise ValueError("accepted constructor effect drift")
        report["negative_controls"] = len(mutations)
        report["source_sha256"] = pins
        (output / (stage + "-effects.json")).write_text(json.dumps(report, indent=2) + "\n")
        reports[stage] = report
        print(stage + " M8_D4C_ROOT_EFFECT_INVENTORY=PASS")
        print(stage + " M8_D4C_NEGATIVE_CONTROLS=" + str(len(mutations)))
    require(reports["baseline"]["root_direct_calls"] == reports["candidate"]["root_direct_calls"],
            "candidate effects changed from baseline")
    for name in sources:
        mutated = dict(sources); mutated[name] += b"\n"
        try:
            source_review(mutated)
        except ValueError:
            continue
        raise ValueError("accepted source drift")
    print("M8_D4C_SOURCE_PIN_NEGATIVE_CONTROLS=3")
    print("M8_D4C_PROJECT_OWNED_INITIALIZER_ROOTS=3")
    print("M8_D4C_LOAD_ADMISSION=BLOCKED_REVIEW_REQUIRED")


MUTEX_DTOR = "std::__ndk1::mutex::~mutex()"


def classify_server_destructor(ins, sized_symbols):
    require(len(ins) == 1, "server destructor is not one instruction")
    _, op, args = ins[0]
    if (op, args) == ("ret", ""):
        return {"kind": "RETURN_ONLY", "tail_target": None}
    require(op == "b", "unexpected server destructor instruction: " + op)
    address, name = target(args)
    require(name == MUTEX_DTOR, "unexpected server destructor target: " + name)
    # The C++ ABI can emit D1/D2 aliases at the same address and size.
    # Deduplicate identical demangled entries, not different targets.
    values = set(sized_symbols.get(MUTEX_DTOR, []))
    require(len(values) == 1, "ambiguous mutex destructor symbol")
    expected, size, kind = next(iter(values))
    require(address == expected and kind == "t" and 0 < size <= 65536 and size % 4 == 0,
            "mutex destructor target/size drift")
    return {"kind": "TAIL_BRANCH_TO_MUTEX_DESTRUCTOR", "tail_target": {
        "name": name, "address": hex(address), "size": size,
    }}


def destructor_negative_controls():
    symbols = {MUTEX_DTOR: [(0x2000, 32, "t"), (0x2000, 32, "t")]}
    require(classify_server_destructor([(0x1000, "ret", "")], symbols)["kind"] == "RETURN_ONLY",
            "return-only model failed")
    branch = [(0x1000, "b", "0x2000 <" + MUTEX_DTOR + ">")]
    require(classify_server_destructor(branch, symbols)["kind"] ==
            "TAIL_BRANCH_TO_MUTEX_DESTRUCTOR", "tail-branch model failed")
    negatives = [
        ([(0x1000, "nop", "")], symbols),
        ([(0x1000, "br", "x0")], symbols),
        ([(0x1000, "bl", "0x2000 <" + MUTEX_DTOR + ">")], symbols),
        ([(0x1000, "b", "0x2004 <" + MUTEX_DTOR + ">")], symbols),
        ([(0x1000, "b", "0x2000 <unexpected>")], symbols),
        (branch, {MUTEX_DTOR: [(0x2000, 32, "t"), (0x3000, 32, "t")]}),
    ]
    for code, syms in negatives:
        try:
            classify_server_destructor(code, syms)
        except ValueError:
            continue
        raise ValueError("accepted destructor drift")
    print("M8_D4C_R1_DESTRUCTOR_NEGATIVE_CONTROLS=6")


def capture_callees(output, elf, llvm, cmd, sized_symbols_path):
    report = json.loads((output / "candidate-effects.json").read_text())
    require(sha(elf.read_bytes()) == report["sha256"], "candidate binary SHA mismatch")
    require(cmd.read_text().count("static anvildesk_m8::ServerConnection m8ServerConnection;") == 1,
            "actual server object declaration changed")
    sized_symbols = parse_symbols(sized_symbols_path.read_text())
    destructor_negative_controls()

    def capture(callee, filename):
        start = int(callee["address"], 16)
        end = start + callee["size"]
        text = subprocess.run([str(llvm / "llvm-objdump"), "--disassemble", "--demangle",
            "--no-show-raw-insn", "--disassemble-zeroes", "--start-address=" + hex(start),
            "--stop-address=" + hex(end), str(elf)], check=True, text=True,
            stdout=subprocess.PIPE).stdout
        # Preserve the actual evidence before any shape validation.
        (output / filename).write_text(text)
        ins = decode(text)
        require([x[0] for x in ins] == list(range(start, end, 4)), "callee disassembly incomplete")
        return ins, text

    for i, callee in enumerate(report["local_callees"]):
        ins, text = capture(callee, "candidate-callee-" + str(i) + ".txt")
        if i == 0:
            print("M8_D4C_R1_SERVER_DESTRUCTOR_DISASSEMBLY_BEGIN")
            print(text, end="")
            print("M8_D4C_R1_SERVER_DESTRUCTOR_DISASSEMBLY_END", flush=True)
            outcome = classify_server_destructor(ins, sized_symbols)
            if outcome["tail_target"] is not None:
                body, body_text = capture(outcome["tail_target"], "candidate-mutex-destructor.txt")
                print("M8_D4C_R1_MUTEX_DESTRUCTOR_DISASSEMBLY_BEGIN")
                print(body_text, end="")
                print("M8_D4C_R1_MUTEX_DESTRUCTOR_DISASSEMBLY_END", flush=True)
                outcome["tail_body_instruction_count"] = len(body)
            outcome.update({"candidate_sha256": report["sha256"],
                            "runtime_effects_verified": False,
                            "real_xlorie_load_authorized": False})
            (output / "candidate-server-destructor-review.json").write_text(
                json.dumps(outcome, indent=2, sort_keys=True) + "\n")
            print("M8_D4C_R1_SERVER_DESTRUCTOR_KIND=" + outcome["kind"])
    print("M8_D4C_R1_SERVER_DESTRUCTOR_TARGET_CAPTURED=PASS")
    print("M8_D4C_LOCAL_CALLEES_CAPTURED=4")
    print("M8_D4C_RUNTIME_CALLEE_SAFETY_VERIFIED=false")
    print("M8_D4C_REAL_XLORIE_LOAD_AUTHORIZED=false")


def main():
    if len(sys.argv) == 8 and sys.argv[1] == "review":
        d4b, d4a, queue, shm, header, out = map(Path, sys.argv[2:])
        run_review(d4b, d4a, {"workqueue.cpp": queue.read_bytes(), "shmem.c": shm.read_bytes(),
                              "m8-lorie-server-connection.h": header.read_bytes()}, out)
    elif len(sys.argv) == 7 and sys.argv[1] == "capture":
        capture_callees(*map(Path, sys.argv[2:]))
    elif len(sys.argv) == 2 and sys.argv[1] == "destructor-selftest":
        destructor_negative_controls()
    else:
        raise ValueError("usage: review D4B D4A QUEUE SHM HEADER OUT | capture OUT ELF LLVM CMD SIZED_SYMBOLS | destructor-selftest")


if __name__ == "__main__":
    main()
