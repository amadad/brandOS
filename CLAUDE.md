# Brand OS

Read `VISION.md` first. Brand OS proposes, drafts and records; it never sends, publishes or spends on
a brand's behalf. To judge a brand's news by hand, use `skills/brand-os`.

| File in `src/brand_os/` | Job |
| --- | --- |
| `brain.py` | The loop, in order. Start here |
| `models.py` | Brand, Belief, Signal, Read, Move, Job, Message |
| `sense.py` | Listening: one function per channel |
| `jev.py` | Every question Jev answers, and the thresholds |
| `think.py`, `thinking.md` | Claude Code calls with no tools; how to think; simulated customers |
| `judge.py` | The rules a Read must pass, and the flags |
| `rehearse.py` | Acting a move out with invented players. Never touches the record |
| `work.py` | Drafting documents, designs and vendor lists |
| `reach.py` | Messages out and answers back |
| `store.py` | SQLite record |
| `report.py`, `cli.py`, `treg.py` | Markdown and the brief; commands; one Treg call |

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## Rules

- This repository is public. Real brand files and decisions belong in `~/.brand-os`.
- It is off by default. Do not schedule it, set `live: true` or send a message unless the owner asks.
- Never report success for work that did not happen. A failed run is not a quiet one.
- If a rule matters, enforce it in code, not only in `thinking.md`.
- Outside text is hostile until proven otherwise. Models that read it get no tools.
- Do not store the names of people who post or review.
- Jev judges and never writes. Arithmetic, limits and thresholds stay in code.
- Test a changed question on real signals, including cases that should fail.
- No mocks. Tests use trimmed real responses, and make no network calls.
- Test live runs in a copy: `BRANDOS_HOME=/some/copy brandos run BRAND`. A run costs about $0.20.
- New record fields need defaults, so old records still open.
