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
"""Add the advisory ignores Claude asked for to deny.toml, from data rather than its own edit.

Prints one line per reason a human should review the ignores; no output means none.

Usage: advisory-ignore.py RESULT_JSON IGNORES_JSON   (from the repo root)
  RESULT_JSON   from advisory-recheck.py
  IGNORES_JSON  [{"id": "RUSTSEC-...", "reason": "..."}]
"""

import json
import re
import sys
from pathlib import Path

DENY_TOML = Path("deny.toml")
ID_RE = re.compile(r"RUSTSEC-\d{4}-\d{4}")


def main():
    failing = json.loads(Path(sys.argv[1]).read_text())["failing"]
    entries = []
    for ignore in json.loads(Path(sys.argv[2]).read_text()):
        advisory_id = str(ignore["id"])
        finding = failing.get(advisory_id)
        if not ID_RE.fullmatch(advisory_id) or finding is None:
            print("Skipped an ignore for something that isn't a failing advisory.")
            continue
        reason = "".join(c if c.isprintable() else " " for c in str(ignore["reason"]))[:300].strip()
        if not reason:
            print(f"{advisory_id}: no reason given.")
        if finding["kind"] == "vulnerability" and "/AV:N/" in (finding["cvss"] or ""):
            print(f"{advisory_id}: vulnerability is exploitable over the network.")
        # A JSON string is a valid TOML string here: control characters are already gone.
        entries.append(f'    {{ id = "{advisory_id}", reason = {json.dumps(reason, ensure_ascii=False)} }},\n')
    if not entries:
        print("No usable ignores.")

    lines = DENY_TOML.read_text().splitlines(keepends=True)
    end = lines.index("]\n", lines.index("ignore = [\n"))
    lines[end:end] = entries
    DENY_TOML.write_text("".join(lines))


if __name__ == "__main__":
    main()
