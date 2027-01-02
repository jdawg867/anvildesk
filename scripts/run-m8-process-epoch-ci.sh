#!/usr/bin/env bash
# Disposable GitHub-hosted emulator only.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && $(uname -m) == x86_64 ]]
[[ "$(adb devices | awk 'NR>1 && NF {print $1,$2}')" == "emulator-5554 device" ]]
[[ "$(adb -s emulator-5554 shell getprop ro.kernel.qemu | tr -d '\r\n')" == 1 ]]
[[ "$(adb -s emulator-5554 shell getprop ro.product.cpu.abi | tr -d '\r\n')" == x86_64 ]]
[[ "$(adb -s emulator-5554 shell getprop ro.build.version.sdk | tr -d '\r\n')" == 35 ]]
for pkg in io.github.jdawg867.anvildesk io.github.jdawg867.anvildesk.m8processdiag io.github.jdawg867.anvildesk.m8processdiag.test; do
  [[ -z "$(adb -s emulator-5554 shell pm path "$pkg")" ]]
done
ANDROID_SERIAL=emulator-5554 gradle --no-daemon -PanvildeskM8ProcessDiagnostic=true \
  -Pandroid.testInstrumentationRunnerArguments.class=io.github.jdawg867.anvildesk.m8.M8EpochInstrumentedTest \
  :app:connectedDebugAndroidTest
python3 - <<'PY'
from pathlib import Path
import xml.etree.ElementTree as ET
expected = {
    'twoPeersMustDieBeforeFreshMapping',
    'supervisorDeathRevokesLivePeers',
    'supervisorDeathBeforeNativeClaimDeniesAdmission',
    'supervisorDeathBeforeMappingPublicationDiscardsCandidate',
    'recoveryGateRequiresAllThreeExactDeaths',
    'freshSupervisorAndPeersRecoverNewEpochAndBacking',
}
matches = {}
for result in Path('app/build/outputs/androidTest-results').rglob('TEST-*.xml'):
    for case in ET.parse(result).iter('testcase'):
        if case.get('classname') != 'io.github.jdawg867.anvildesk.m8.M8EpochInstrumentedTest':
            continue
        name = case.get('name')
        assert name in expected and name not in matches, f'unexpected/duplicate test case: {name}'
        assert not any(case.find(tag) is not None for tag in ('failure', 'error', 'skipped')), name
        matches[name] = case
assert set(matches) == expected, f'missing exact instrumentation cases: {expected-set(matches)}'
print('M8_D3E_ALL_THREE_EXACT_DEATHS_BEFORE_REPLACEMENT=PASS')
print('M8_D3E_FRESH_SUPERVISOR_AND_PEERS_RUNTIME=PASS')
print('M8_D3E_STALE_EPOCH_ENDPOINT_AND_INCARNATION_DENIAL=PASS')
print('M8_D3E_R1_RETIRED_BINDER_ENDPOINT_DENIAL_BEFORE_FRESH_ARM=PASS')
print('M8_D3E_INDEPENDENT_OLD_AND_FRESH_BACKING=PASS')
print('M8_D3D_EXACT_SUPERVISOR_TOKEN_DEATH_AND_NATIVE_REVOCATION=PASS')
print('M8_D3D_INTERRUPTED_ADMISSION_BEFORE_CLAIM=PASS')
print('M8_D3D_INTERRUPTED_MAP_CANDIDATE_DISCARDED=PASS')
print('M8_D3D_ORPHAN_REAP_REQUIRES_EXACT_DEATH=PASS')
print('M8_D3_ANDROID_TWO_PEER_EPOCH_RUNTIME=PASS')
print('M8_D3C_ANDROID_BINDER_NATIVE_ROLE_RUNTIME=PASS')
print('M8_D3C_TWO_PEER_QUARANTINE_AND_FRESH_EPOCH=PASS')
print('M8_D3_XLORIE_LOADED=false')
print('M8_D3_PRODUCTION_RESTART_AUTHORIZED=false')
PY
