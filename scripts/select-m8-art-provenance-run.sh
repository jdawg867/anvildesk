#!/usr/bin/env bash
# Read-only exact-revision producer selection. No artifact or device operations.
set -euo pipefail
repo=jdawg867/anvildesk
branch=feature/android-x11-display-input
workflow=420367785
[[ "$#" == 2 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
  echo 'usage: selector EXPECTED_HEAD_SHA push|pull_request|workflow_dispatch' >&2
  exit 2
}
sha="$1"
event="$2"
case "$event" in push|pull_request|workflow_dispatch) ;; *) exit 2 ;; esac
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted &&
   ${GITHUB_REPOSITORY:-} == "$repo" && ${GITHUB_EVENT_NAME:-} == "$event" ]] || {
  echo 'STOP: selector requires the matching GitHub-hosted workflow event' >&2
  exit 1
}
if [[ "$event" != pull_request ]]; then
  [[ ${GITHUB_REF:-} == "refs/heads/$branch" && ${GITHUB_SHA:-} == "$sha" ]] || exit 1
fi
for ((attempt=1; attempt<=75; attempt++)); do
  # Filter again locally even if the server-side filters return unexpected rows.
  selection="$(gh api --method GET "repos/$repo/actions/workflows/$workflow/runs" \
    -f head_sha="$sha" -f branch="$branch" -f event="$event" -F per_page=50 |
    python3 -c '
import json, sys
sha, event, repo, branch, workflow = sys.argv[1:]
rows = json.load(sys.stdin)["workflow_runs"]
matches = [r for r in rows if r.get("head_sha") == sha
    and r.get("head_branch") == branch and r.get("event") == event
    and r.get("workflow_id") == int(workflow)
    and (r.get("head_repository") or {}).get("full_name") == repo]
if not matches:
    print("WAIT")
else:
    r = max(matches, key=lambda x: (int(x["run_number"]), int(x["id"])))
    if r["status"] != "completed":
        print("WAIT")
    elif r["conclusion"] != "success":
        print("FAILED")
    else:
        print(int(r["id"]))
' "$sha" "$event" "$repo" "$branch" "$workflow")"
  case "$selection" in
    WAIT)
      echo "Waiting for exact $event ART producer ($attempt/75)" >&2
      if ((attempt < 75)); then sleep 20; fi
      ;;
    FAILED)
      echo 'STOP: exact latest ART producer completed unsuccessfully' >&2
      exit 1
      ;;
    *)
      [[ "$selection" =~ ^[0-9]+$ ]] || exit 1
      printf '%s\n' "$selection"
      exit 0
      ;;
  esac
done
echo 'STOP: exact current-revision ART producer did not complete before deadline' >&2
exit 1
