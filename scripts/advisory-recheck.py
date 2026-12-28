#!/usr/bin/env python3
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
"""Fix RustSec advisories without judgment calls: lockfile bumps and stale ignores.

1. For each advisory failing `cargo deny check advisories`, try `cargo update` on the crate.
2. For each advisory ignored in deny.toml, drop the ignore (bumping the crate if
   needed) and keep that if the check still passes.

Edits the working tree. Writes to OUT_DIR:
  result.json   what changed, and advisories still failing
  summary.md    the same, for a PR body
  report.txt    cargo-deny's report if anything still fails

Usage: advisory-recheck.py OUT_DIR   (from the repo root; needs cargo and cargo-deny)
"""

import json
import re
import subprocess
import sys
from pathlib import Path

DENY_TOML = Path("deny.toml")
LOCK = Path("Cargo.lock")
IGNORE_RE = re.compile(r'^\s*\{\s*id\s*=\s*"(RUSTSEC-\d{4}-\d{4})"')
PACKAGE_RE = re.compile(r'^\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', re.M)


def check():
    """Return {key: finding} for each advisory error; key is the advisory id or yanked:<crate>."""
    run = subprocess.run(
        ["cargo", "deny", "--format", "json", "check", "advisories"], capture_output=True, text=True
    )
    found = {}
    for line in run.stderr.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        fields = item.get("fields", {})
        if item.get("type") != "diagnostic" or fields.get("severity") != "error":
            continue
        advisory = fields.get("advisory") or {}
        crates = {(g["Krate"]["name"], g["Krate"]["version"]) for g in fields.get("graphs", [])}
        if not crates:
            sys.exit(f"cargo-deny error with no crate: {fields.get('message')}")
        key = advisory.get("id") or "yanked:" + min(crates)[0]
        finding = found.setdefault(
            key,
            {"kind": fields["code"], "title": fields["message"], "cvss": advisory.get("cvss"), "crates": []},
        )
        finding["crates"] = sorted({*map(tuple, finding["crates"]), *crates})
    # A failure with no findings is a broken run (network, bad config), not a clean one.
    if (run.returncode != 0) != bool(found):
        sys.exit(f"cargo-deny exited {run.returncode} with {len(found)} findings:\n{run.stderr[-3000:]}")
    return found


def bump(finding):
    before = LOCK.read_text()
    for name, version in finding["crates"]:
        subprocess.run(["cargo", "update", "-p", f"{name}@{version}"], capture_output=True, text=True)
    # cargo may also re-pick versions for unrelated crates' dependencies; undo that if the lock stays valid.
    updated = LOCK.read_text()
    old = {PACKAGE_RE.match(block).groups(): block for block in before.split("\n\n") if PACKAGE_RE.match(block)}
    blocks = []
    for block in updated.split("\n\n"):
        match = PACKAGE_RE.match(block)
        blocks.append(old.get(match.groups(), block) if match else block)
    LOCK.write_text("\n\n".join(blocks).rstrip("\n") + "\n")
    locked = subprocess.run(["cargo", "metadata", "--locked", "--format-version", "1"], capture_output=True)
    if locked.returncode != 0:
        LOCK.write_text(updated)


def ignored_ids():
    return [m.group(1) for m in map(IGNORE_RE.match, DENY_TOML.read_text().splitlines()) if m]


def drop_ignore(text, advisory_id):
    """Remove an ignore entry, and the comment above it once no entry is left under it."""
    out, comments, dropped = [], [], False
    for line in text.splitlines(keepends=True):
        match = IGNORE_RE.match(line)
        if match and match.group(1) == advisory_id:
            dropped = True
            continue
        is_comment = line.lstrip().startswith("#")
        if dropped and not match:
            comments = []
        dropped = False
        if is_comment:
            comments.append(line)
        else:
            out += comments + [line]
            comments = []
    return "".join(out + comments)


def packages(text):
    return set(PACKAGE_RE.findall(text))


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    lock_before = LOCK.read_text()
    failing = check()
    fixed, unignored = [], []

    for key in sorted(failing):
        if key not in failing:
            continue  # an earlier bump fixed it too
        lock = LOCK.read_text()
        bump(failing[key])
        after = check()
        if key not in after and after.keys() <= failing.keys():
            fixed += sorted(failing.keys() - after.keys())
            failing = after
        else:
            LOCK.write_text(lock)

    for advisory_id in ignored_ids():
        lock, deny = LOCK.read_text(), DENY_TOML.read_text()
        DENY_TOML.write_text(drop_ignore(deny, advisory_id))
        after = check()
        if advisory_id in after:
            bump(after[advisory_id])
            after = check()
        if after.keys() <= failing.keys():
            unignored.append(advisory_id)
        else:
            LOCK.write_text(lock)
            DENY_TOML.write_text(deny)

    old, new = packages(lock_before), packages(LOCK.read_text())
    bumps = []
    for name in sorted({n for n, _ in old ^ new}):
        was = ", ".join(sorted(v for n, v in old - new if n == name)) or "(none)"
        now = ", ".join(sorted(v for n, v in new - old if n == name)) or "(removed)"
        bumps.append(f"{name} {was} -> {now}")

    lines = []
    if fixed:
        lines.append("Fixed: " + ", ".join(fixed))
    if unignored:
        lines.append("Ignores no longer needed: " + ", ".join(unignored))
    if bumps:
        lines.append("Lockfile: " + "; ".join(bumps))
    summary = "\n".join(f"- {line}" for line in lines)

    if LOCK.read_text() != lock_before:
        ids = fixed + unignored
        slug = re.sub(r"[^a-z0-9]+", "-", ids[0].lower())
        Path(f".changeset/advisory-{slug}.md").write_text(
            f'---\n"gws-cli": patch\n---\n\nUpdate dependencies for security advisories ({", ".join(ids)}): {"; ".join(bumps)}\n'
        )

    if failing:
        report = subprocess.run(
            ["cargo", "deny", "--color", "never", "check", "advisories"], capture_output=True, text=True
        )
        (out / "report.txt").write_text(report.stdout + report.stderr)
    result = {"fixed": fixed, "unignored": unignored, "bumps": bumps, "failing": failing}
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "summary.md").write_text(summary + "\n")
    print(summary or "Nothing to change.")
    print("Still failing: " + (", ".join(failing) or "none"))


if __name__ == "__main__":
    main()
