---
"gws-cli": patch
---

Delete discovery cache files older than 30 days, and clear the discovery cache on `gws auth logout`, to match the Google Cloud terms on AI access tools (no storing API info past 30 days or after disconnecting).
