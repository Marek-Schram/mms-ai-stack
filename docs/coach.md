# Screen coach (later work)

Marek approved screen recording (Dec 21, 2026). It is not built in this repo yet.

## Rules for when it is built
1. Capture runs on the Zenbook only. Frames stay on your machines.
2. Summaries go only to the local model (`privacy = "local"` lane).
3. Pause capture on password, bank, 2FA and private browsing windows. Store no frames of those.
4. Keep raw frames at most 24 hours. Keep only text summaries after that.
5. Draft skills land in `hermes/skills/_drafts/`. Nothing installs without Marek's yes.
6. Add tests that prove rules 3 and 4 before it records anything real.
