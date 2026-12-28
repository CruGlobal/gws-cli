---
"gws-cli": patch
---

CI: recheck security advisories daily, dropping `deny.toml` ignores and bumping the lockfile once a fix is released. Remove the Audit workflow, which `cargo deny` already covers.
