# Brand OS

Read `VISION.md` first, including what must be proven before adding features. Beliefs, Reads and Moves are the units. Brand OS proposes and records; it
never acts. To run a read, use `skills/brand-os`.

| File | Job |
| --- | --- |
| `src/brand_os/models.py` | Brand, Belief, Signal, Read, Move |
| `src/brand_os/treg.py` | One call to the Treg catalog |
| `src/brand_os/sense.py` | News search |
| `src/brand_os/jev.py` | Every question Jev answers, and the thresholds |
| `src/brand_os/judge.py` | The rules a Read must pass, and the flags |
| `src/brand_os/store.py` | SQLite record |
| `src/brand_os/report.py` | Markdown, the brief and the scorecard |
| `src/brand_os/cli.py` | Commands |

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## Rules

- This repository is public. Real brand files and decisions belong in `~/.brand-os`.
- Never report success for work that did not happen. A failed scan is not a quiet one.
- If a rule matters, enforce it in `judge.py`, not only in the skill.
- Jev judges and never writes. Arithmetic, limits and thresholds stay in code.
- Test a changed Jev question on real signals, including cases that should fail.
- No mocks. Tests use rows captured from a real search.
- `brandos scan` and `brandos submit` spend money: about two cents and well under one.
- Production and publishing belong in `agentcy-cli`, not here.
