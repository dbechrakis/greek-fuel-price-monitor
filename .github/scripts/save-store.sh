#!/usr/bin/env bash
# Commit what a run changed in the store folder to the `data` branch.
# Two workflows can save at the same time. They write different tables, so the second one rebases and tries again.
set -euo pipefail
cd store
git add -A
if git diff --cached --quiet; then
  echo "nothing changed in the store"
  exit 0
fi
git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
  commit -q -m "$1" -m "Run: ${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
for attempt in 1 2 3 4; do
  if git push -q origin HEAD:data; then
    git show --stat --format="saved %h: %s" HEAD
    exit 0
  fi
  sleep $((attempt * 5))
  git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
    pull -q --rebase origin data
done
echo "the store could not be pushed" >&2
exit 1
