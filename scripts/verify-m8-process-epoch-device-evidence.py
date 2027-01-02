#!/usr/bin/env python3
"""Check a historical, operator-reported device record, not a loader policy.

This verifier does not contact a device, attest its state, authorize a
library load, or transfer evidence to a different binary. No application
or production code consumes this record.
"""
import copy
import json
import math
from pathlib import Path
import sys

EXPECTED_CASES = {
    "freshSupervisorAndPeersRecoverNewEpochAndBacking",
    "recoveryGateRequiresAllThreeExactDeaths",
    "supervisorDeathBeforeMappingPublicationDiscardsCandidate",
    "supervisorDeathBeforeNativeClaimDeniesAdmission",
    "supervisorDeathRevokesLivePeers",
    "twoPeersMustDieBeforeFreshMapping",
}
EXPECTED_ARTIFACT = {
    "git_head": "deab94db461e997491ef2df175850c36a4e9e11c",
    "build_run_id": 52394400835,
    "build_run_attempt": 1,
    "artifact_id": 18092865028,
    "artifact_zip_sha256": "6bbbf25608e1e573aed320de3272e4cfc66c1759548505b17959faf037eeeb38",
    "target_apk_sha256": "15528d95fe43a5873dbc4578b2853041d10b2ecd35b3b2cad98fcfcef41f08d1",
    "test_apk_sha256": "078aabfcd40336dfb3564b85e88a96f69a9f207fbda87c177aa04921fa5326f5",
    "jni_sha256": "77bcf8cb35248fa6047a8358effedd581de77b0e15e9d20cd42b27750eab7f2a",
    "signer_certificate_sha256": "b4226f732e413a594a4d408f7d6edeaddf500d8ce3d990eb068702a2a06f741e",
}
AUTHOR_DISABLED = (
    "real_xlorie_diagnostic_load", "production_native_load",
    "production_restart", "in_process_restart", "renderer_reconnect",
    "direct_flip", "opaque_dri3_import",
)
CLEAN_FLAGS = (
    "clean_start", "staged_apk_hashes_verified",
    "exact_apk_installation_verified", "target_removed",
    "test_removed", "scratch_removed",
)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def same(actual, expected, label):
    # Check types, not only Python equality (True == 1).
    if isinstance(expected, dict):
        require(type(actual) is dict and set(actual) == set(expected), label)
        for k, val in expected.items():
            same(actual[k], val, label + "." + k)
    else:
        require(type(actual) is type(expected) and actual == expected, label)


def read_record(path):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            require(key not in out, "duplicate JSON key: " + key)
            out[key] = value
        return out

    return json.loads(path.read_text(), object_pairs_hook=unique)


def verify(r):
    require(type(r) is dict and set(r) == {
        "schema_version", "checkpoint", "source", "tested_artifact", "ci",
        "device", "diagnostic", "cycles", "summary", "authorizations",
    }, "record schema")
    same(r["schema_version"], 1, "schema version")
    same(r["checkpoint"], "M8-10D3H", "checkpoint")
    same(r["source"], {
        "kind": "operator_supplied_terminal_transcript",
        "operator_transcript_sha256": "053a8d2d4dfb5300917a5ce9dcd24030ad3cb1492db052cf7a221b1b47deb79d",
        "hosted_ci_executed_physical_tests": False,
    }, "source and limitations")
    same(r["tested_artifact"], EXPECTED_ARTIFACT, "tested artifact identity")
    same(r["ci"], {
        "push_success": 7,
        "pull_request_success": 45,
        "arm64_pr_packaging_run_id": 52394410588,
        "x86_64_push_emulator_run_id": 52394400704,
        "x86_64_pr_emulator_run_id": 52394410672,
    }, "historical CI evidence")
    same(r["device"], {
        "manufacturer": "samsung", "model": "SM-F971U",
        "abi": "arm64-v8a", "android_release": "17", "sdk": 37,
    }, "device scope")
    same(r["diagnostic"], {
        "target_package": "io.github.jdawg867.anvildesk.m8processdiag",
        "test_package": "io.github.jdawg867.anvildesk.m8processdiag.test",
        "runner": "androidx.test.runner.AndroidJUnitRunner",
        "test_class": "io.github.jdawg867.anvildesk.m8.M8EpochInstrumentedTest",
        "native_library": "libm8_epoch_role_diag.so",
    }, "isolated diagnostic identities")
    cycles = r["cycles"]
    require(type(cycles) is list and len(cycles) == 3, "three independent cycles")
    count = 0
    for n, cycle in enumerate(cycles, 1):
        require(type(cycle) is dict and set(cycle) == {
            "cycle", "cases", "instrumentation_code", "runner_seconds", *CLEAN_FLAGS,
        }, "cycle schema")
        same(cycle["cycle"], n, "unique ordered cycle")
        same(cycle["instrumentation_code"], -1, "instrumentation result")
        t = cycle["runner_seconds"]
        require(type(t) in (int, float) and math.isfinite(t) and t > 0,
                "reported runner duration")
        for flag in CLEAN_FLAGS:
            same(cycle[flag], True, "cycle cleanup/integrity: " + flag)
        cases = cycle["cases"]
        require(type(cases) is list and len(cases) == 6, "six exact cases")
        seen = set()
        for case in cases:
            require(type(case) is dict and set(case) == {"name", "starts", "passes"},
                    "case schema")
            name = case["name"]
            require(type(name) is str and name in EXPECTED_CASES and name not in seen,
                    "unexpected or repeated case")
            same(case["starts"], 1, "exact start")
            same(case["passes"], 1, "exact success")
            seen.add(name)
            count += 1
        require(seen == EXPECTED_CASES, "missing exact case")
    require(count == 18, "exact total")
    same(r["summary"], {
        "completed_cycles": len(cycles),
        "passed_test_executions": count,
        "exit_code": 0,
        "final_cleanup_verified": True,
        "physical_diagnostic_stability_verified": True,
        "production_apk_modified": False,
        "xlorie_loaded": False,
    }, "scope and totals")
    same(r["authorizations"], dict.fromkeys(AUTHOR_DISABLED, False),
         "all real/production authorizations disabled")


def negative_controls(record):
    changes = (
        lambda r: r["cycles"].pop(),
        lambda r: r["cycles"][1].update(cycle=1),
        lambda r: r["cycles"][0]["cases"].pop(),
        lambda r: r["cycles"][0]["cases"].__setitem__(1, r["cycles"][0]["cases"][0]),
        lambda r: r["cycles"][0]["cases"][0].update(passes=0),
        lambda r: r["cycles"][0]["cases"][0].update(starts=True),
        lambda r: r["cycles"][0].update(instrumentation_code=0),
        lambda r: r["cycles"][0].update(target_removed=False),
        lambda r: r["cycles"][1].update(scratch_removed=False),
        lambda r: r["summary"].update(passed_test_executions=24),
        lambda r: r["summary"].update(xlorie_loaded=True),
        lambda r: r["source"].update(hosted_ci_executed_physical_tests=True),
        lambda r: r["tested_artifact"].update(artifact_zip_sha256="0" * 64),
        lambda r: r["diagnostic"].update(target_package="io.github.jdawg867.anvildesk"),
    ) + tuple(lambda r, k=k: r["authorizations"].update({k: True})
              for k in AUTHOR_DISABLED)
    for change in changes:
        bad = copy.deepcopy(record)
        change(bad)
        try:
            verify(bad)
        except ValueError:
            continue
        raise ValueError("negative evidence/authorization mutation accepted")
    return len(changes)


def main():
    if len(sys.argv) != 2:
        raise ValueError("usage: verify-m8-process-epoch-device-evidence.py RECORD.json")
    record = read_record(Path(sys.argv[1]))
    verify(record)
    count = negative_controls(record)
    print("M8_D3I_HISTORICAL_EVIDENCE_RECORD_CONSISTENCY=PASS")
    print("M8_D3I_EXACT_RECORDED_CASES=18/18")
    print("M8_D3I_EVIDENCE_NEGATIVE_CONTROLS=PASS")
    print("M8_D3I_EVIDENCE_NEGATIVE_CONTROL_COUNT=" + str(count))
    print("M8_D3I_CI_PHYSICAL_DEVICE_EXECUTED=false")
    print("M8_D3I_REAL_XLORIE_LOAD_AUTHORIZED=false")
    print("M8_D3I_PRODUCTION_NATIVE_LOAD_AUTHORIZED=false")
    print("M8_D3I_PRODUCTION_RESTART_AUTHORIZED=false")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise SystemExit("STOP: " + str(error))
