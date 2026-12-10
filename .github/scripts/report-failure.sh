#!/usr/bin/env bash
# Open an issue for a failed ingest run, or comment on the one already open.
set -euo pipefail
title="$1"
summary_file="$2"
run_url="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
body="$( [ -f "$summary_file" ] && cat "$summary_file" || echo "The run failed before writing a summary." )

Run: ${run_url}"
gh label create ingest-failure --color B60205 --description "A data load failed" --force >/dev/null
open_issue="$(gh issue list --label ingest-failure --state open --json number --jq '.[0].number // empty')"
if [ -n "$open_issue" ]; then
  gh issue comment "$open_issue" --body "$body"
else
  gh issue create --title "$title" --label ingest-failure --body "$body"
fi
