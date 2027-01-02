#!/usr/bin/env bash
# Mock only the API responses. Tests never invoke real GitHub or device tools.
set -euo pipefail
selector="$(dirname "$0")/select-m8-art-provenance-run.sh"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export GITHUB_ACTIONS=true RUNNER_ENVIRONMENT=github-hosted
export GITHUB_REPOSITORY=jdawg867/anvildesk
export GITHUB_EVENT_NAME=pull_request
export PATH="$tmp:$PATH"
export EXPECTED_HEAD=1111111111111111111111111111111111111111
cat > "$tmp/gh" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1 $2 $3 $4" == 'api --method GET repos/jdawg867/anvildesk/actions/workflows/420367785/runs' ]]
python3 - <<'PY'
import json, os
head = os.environ["EXPECTED_HEAD"]
mode = os.environ["SELECTOR_FIXTURE"]
event = os.environ["GITHUB_EVENT_NAME"]
base = dict(id=10, run_number=10, head_sha=head, event=event,
    head_branch="feature/android-x11-display-input", workflow_id=420367785,
    head_repository=dict(full_name="jdawg867/anvildesk"), status="completed", conclusion="success")
rows = [dict(base, id=100, run_number=100, head_sha="2"*40),
        dict(base, id=101, run_number=101, workflow_id=1),
        dict(base, id=102, run_number=102, head_repository=dict(full_name="other/repo")),
        dict(base, id=103, run_number=103, event="workflow_dispatch"),
        dict(base, id=104, run_number=104, head_branch="other")]
if mode in ("success", "failure", "pending"):
    rows.extend([base, dict(base, id=11, run_number=11,
        status="in_progress" if mode == "pending" else "completed",
        conclusion="failure" if mode == "failure" else "success")])
print(json.dumps(dict(workflow_runs=rows)))
PY
MOCK
printf '#!/usr/bin/env bash\nexit 0\n' > "$tmp/sleep"
chmod 700 "$tmp/gh" "$tmp/sleep"
[[ "$(SELECTOR_FIXTURE=success bash "$selector" "$EXPECTED_HEAD" pull_request)" == 11 ]]
for mode in failure pending no_match; do
  if SELECTOR_FIXTURE="$mode" bash "$selector" "$EXPECTED_HEAD" pull_request >"$tmp/$mode.out" 2>"$tmp/$mode.log"; then
    echo "STOP: accepted $mode" >&2; exit 1
  fi
  [[ ! -s "$tmp/$mode.out" ]]
done
export GITHUB_EVENT_NAME=push
export GITHUB_REF=refs/heads/feature/android-x11-display-input
export GITHUB_SHA="$EXPECTED_HEAD"
[[ "$(SELECTOR_FIXTURE=success bash "$selector" "$EXPECTED_HEAD" push)" == 11 ]]
if GITHUB_SHA=2222222222222222222222222222222222222222 SELECTOR_FIXTURE=success \
  bash "$selector" "$EXPECTED_HEAD" push >"$tmp/wrong.out" 2>"$tmp/wrong.log"; then
  echo 'STOP: wrong hosted push revision accepted' >&2; exit 1
fi
[[ ! -s "$tmp/wrong.out" ]]
echo 'M8_ART_PROVENANCE_SELECTOR_NEGATIVE_CONTROLS=PASS'
