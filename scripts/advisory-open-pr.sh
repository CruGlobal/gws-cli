#!/usr/bin/env bash
# Copyright 2026 Cru
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Opens or refreshes the advisory-fix PR. Used by claude-advisory-fix.yml, in the job
# that holds RELEASE_TOKEN, so it must never build or run anything from a patch.
#
# Usage: advisory-open-pr.sh RECHECK_DIR [CLAUDE_DIR]
#   RECHECK_DIR  recheck.patch, result.json, summary.md, report.txt (advisory-recheck.py)
#   CLAUDE_DIR   fix.patch (on top of recheck.patch), verdict.txt
# Env: GH_TOKEN (RELEASE_TOKEN), BOT_TOKEN, BRANCH, ISSUE_TITLE, REVIEWER, RUN_URL

set -euo pipefail

recheck=$1
claude=${2:-}
BOT_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
base=$(git rev-parse HEAD)

# Labels and pings use BOT_TOKEN: RELEASE_TOKEN's owner can't be notified by its own comments.
hold() { # PR MESSAGE
  GH_TOKEN="$BOT_TOKEN" gh label create needs-human-review --color FBCA04 \
    --description "Automated change held for manual review" 2>/dev/null || true
  GH_TOKEN="$BOT_TOKEN" gh pr edit "$1" --add-label needs-human-review
  GH_TOKEN="$BOT_TOKEN" gh pr comment "$1" --body "@$REVIEWER $2"
}

verdict=MERGE
rationale=$(cat "$recheck/summary.md")
[ ! -s "$recheck/recheck.patch" ] || git apply --index "$recheck/recheck.patch"

if [ -n "$claude" ]; then
  verdict=$(head -n1 "$claude/verdict.txt" | tr -d '[:space:]')
  rationale="$rationale"$'\n\n'"$(tail -n +2 "$claude/verdict.txt")"
  tree=$(git write-tree)
  [ ! -s "$claude/fix.patch" ] || git apply --index "$claude/fix.patch"
  files=$(git diff --cached --name-only --no-renames "$tree")
  # scripts/ too: this job runs them with RELEASE_TOKEN.
  if [ "$verdict" != GIVEUP ] && grep -qE '^(\.github|scripts)/' <<< "$files"; then
    verdict=GIVEUP
    rationale="Claude's patch touched .github/ or scripts/, which this workflow refuses to apply."$'\n\n'"$rationale"
  fi
  # Ignoring an advisory is a judgment call; never auto-merge it.
  if [ "$verdict" = MERGE ] && grep -qx 'deny.toml' <<< "$files"; then
    verdict=HOLD
  fi
  if [ "$verdict" = GIVEUP ] || [ -z "$files" ]; then
    GH_TOKEN="$BOT_TOKEN" gh issue create --title "$ISSUE_TITLE" --assignee "$REVIEWER" --body "\`cargo deny check advisories\` fails on main and Claude could not fix it: $RUN_URL

$rationale

<details><summary>Report</summary>

\`\`\`
$(head -c 50000 "$recheck/report.txt")
\`\`\`
</details>"
    exit 0
  fi
fi

if git diff --cached --quiet; then
  echo "Nothing to change."
  exit 0
fi

title="fix(deps): resolve RustSec advisories"
if git diff --cached --quiet -- Cargo.lock Cargo.toml crates && [ -z "$claude" ]; then
  title="chore(deps): drop stale advisory ignores"
fi

pr=$(gh pr list --head "$BRANCH" --state open --json number --jq '.[0].number // empty')
if [ -n "$pr" ]; then
  git fetch -q origin "$BRANCH"
  theirs=$(git rev-parse FETCH_HEAD)
  authors=$(git log --format=%ae "$base..$theirs")
  if grep -qvxF "$BOT_EMAIL" <<< "$authors"; then
    echo "#$pr has commits from someone else; leaving it alone."
    exit 0
  fi
  if [ "$(git diff "$base...$theirs")" = "$(git diff --cached)" ]; then
    echo "#$pr already has this fix."
    state=$(gh pr view "$pr" --json labels,statusCheckRollup --jq \
      'if any(.labels[]; .name == "needs-human-review") then "held"
       elif any(.statusCheckRollup[]; .name == "CI Gate" and .conclusion == "FAILURE") then "failed" else "ok" end')
    [ "$state" != failed ] || hold "$pr" "CI fails on this automated fix, so it can't merge itself."
    exit 0
  fi
fi

body="🤖 Automated fix for RustSec advisories: $RUN_URL

Verdict: **$verdict**

$rationale"
issue=$(GH_TOKEN="$BOT_TOKEN" gh issue list --state open --search "\"$ISSUE_TITLE\" in:title" --json number --jq '.[0].number // empty')
[ -z "$issue" ] || body+=$'\n\n'"Closes #$issue"

git config user.name "github-actions[bot]"
git config user.email "$BOT_EMAIL"
git checkout -q -b "$BRANCH"
git commit -q -m "$title" -m "$rationale"
git push --force origin "$BRANCH"

if [ -n "$pr" ]; then
  GH_TOKEN="$BOT_TOKEN" gh pr edit "$pr" --title "$title" --body "$body" --remove-label needs-human-review
else
  pr=$(gh pr create --head "$BRANCH" --title "$title" --body "$body")
fi

if [ "$verdict" = MERGE ]; then
  gh pr merge "$pr" --auto --squash --delete-branch
else
  hold "$pr" "Claude held this fix for your review."
fi
