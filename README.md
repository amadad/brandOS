# Brand OS

An agent that watches the world for a brand and lines up what to do next.

You tell it what the brand stands for, what it is trying to do and what it is betting on. It
listens to news, customers, rivals and markets, works out what a change means, and sends you a
short message when something is worth deciding. You answer yes, no or change. If yes, it drafts the
work. Later it checks whether it was right.

The idea is described in Mark Kingsley's *Brands in the Age of AI* (Rockport, 2025). This is an
early version. It works, but its value to a brand is not yet proven. See [VISION.md](VISION.md).

## How it works

```
listen -> filter -> think -> simulated customers -> check and weigh -> message -> you decide
 Treg      Jev      Claude        react               Jev and code                    |
   ^                                                                                  v
   '------------- beliefs, reasons, results <- was it right? <- you use it <- it drafts the work
```

- **Listens** to news, chosen subreddits, reviews, Facebook and Instagram ads, Google search demand
  and stock or currency prices.
- **Thinks** about what separate events mean together, which of the brand's beliefs they strengthen
  or weaken, and which moments in the customer's journey nobody is watching.
- **Proposes** at most a few moves a week. Each says what happens if the belief behind it is right
  or wrong, argues against itself, and makes a forecast.
- **Drafts** documents, design concepts with first sketches, or a shortlist of vendors.

## Set up

Needs Python 3.11+, [uv](https://docs.astral.sh/uv/), [Claude Code](https://claude.com/claude-code)
signed in, and the [Treg](https://treg.to) command line signed in with a balance.

```bash
uv tool install --editable .
mkdir -p ~/.brand-os/brands
cp examples/brand.yml ~/.brand-os/brands/acme.yml   # then edit every line
```

## Use

```bash
brandos run acme                       # one full pass
brandos outbox acme                    # what it wants to tell you
brandos answer acme "yes"              # or "no, wrong quarter" or "change: only the small plan"
brandos work acme                      # draft what you approved
```

When a draft is ready it asks whether you used it: answer `used` or `dropped`. Later it asks whether
its forecast came true: answer `happened` or `didnt`, then how the move went, for example
`happened worked, two pilots signed`. Add the move's id if more than one is waiting.

| Command | What it does |
| --- | --- |
| `moves BRAND`, `show ID` | See every open move, or one in full |
| `beliefs BRAND`, `believe BRAND BELIEF 0.4 --why` | See the bets, or overrule one |
| `decide`, `review` | Record a decision or result without a message |
| `rehearse ID` | Act a move out with invented players before you decide |
| `question ID PLAYER "..."` | Ask one of those players why they did it |
| `stats BRAND` | See whether it is changing decisions, and what it costs |
| `scan`, `brief`, `guide`, `submit` | Let your own agent do the thinking. See [the skill](skills/brand-os/SKILL.md) |

## Rehearse a big move

`brandos rehearse ID` casts the brand, its customers and the people who could block or gain from a
move, then lets them act it out in rounds. Each knows only what has reached them. You get the
first, second and third effects, one change to the plan, who to ask first, and a page that replays
it. Add `--event "a rival cuts its price"` to see it go another way.

It is invented, not evidence. It is saved apart from the record and cannot change a belief, a move or
the brief. It takes a couple of minutes, runs only when you ask, and does not count toward
`daily_budget`. The idea began with [MiroFish](https://github.com/666ghj/MiroFish).

## Turning it on

It is off by default: nothing is scheduled and nothing is sent. To turn it on for a brand:

1. Set `live: true` in the brand file.
2. Set `BRANDOS_SEND` to a command that delivers a message. It gets the text on standard input and
   the owner's name in `BRANDOS_TO`.
3. Pass replies to `brandos answer BRAND "..."`. Check first that they come from the owner.
4. Run `brandos run BRAND` each morning with any scheduler.

A day with nothing to say sends nothing. A failed run says so, once a day. `daily_budget` is checked
before each run and while thinking. Drafting and commands you run by hand can go past it.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `BRANDOS_HOME` | `~/.brand-os` | Where brand files, the record and drafts live |
| `BRANDOS_THINKER` | `opus` | Claude model that judges |
| `BRANDOS_WORKER` | `sonnet` | Claude model that drafts and plays simulated customers |
| `BRANDOS_SEND` | none | Command that delivers messages |

## What it checks

- Quotes must be in the source, and the source must support the change described.
- A belief moves at most 0.15 at a time, or 0.05 on a single source, and only if a quote pushes it
  that way.
- Every move includes waiting. If another option weighs better than the one recommended, it says so.
- Moves that rest on an allegation, opinion, snippets or a single source are marked.
- News dated older than the lookback window by its own page is dropped.
- The model that reads outside text has no tools, so a hostile article cannot make it act.

These checks catch mistakes; they do not prove a source is right. Simulated customers are imagined,
not research. Open the links before acting.

## Privacy

Your brand file, record and drafts stay in `~/.brand-os`, outside this repository. Search terms go to
Treg and its providers. The brand's description, signals and moves go to Jev through Treg and to
Claude. Private facts in the brand file go to Claude.

Names of people who post or review are never stored as a field, though a post may mention someone.
Posts and reviews that turn out not to matter are not kept.

## Cost

In first tests a pass with new things to think about cost about $0.20 at list price, most of it for
Claude. A pass with nothing worth reading cost about $0.02. A document draft cost about $0.05, and
each design sketch $0.03.

## License

MIT
