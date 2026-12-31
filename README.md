# Brand OS

**Know when a brand's strategy stops being true.**

Every brand strategy rests on beliefs about customers, rivals and the world. They get written into
a deck and rarely checked again. Brand OS writes them down as claims that could be wrong, tests
them against the news, and proposes a few moves when something shifts. A person decides. Reality
keeps score.

For example, a small software brand might hold this belief:

> Small teams will pay for several focused tools over one platform. **60% confident.**
> If wrong: sell integrations with the big platforms instead of against them.

News that supports or weakens it moves the number, with the quote that moved it. A move then bets on
the belief, and says what happens if the belief is wrong.

It does not write content or keep it on-brand. It is an early, working command line tool, and
its value to a brand is not yet proven. See [VISION.md](VISION.md).

## How it works

```
find news  ->  filter  ->  judge  ->  check and weigh  ->  person decides  ->  reality scores it
  Treg          Jev      your agent     Jev and code                                |
                              ^------- beliefs, reasons, missed forecasts ----------'
```

Your coding agent does the thinking, so there is no second model to pay for. Jev, a small model
that only answers typed questions, handles the cheap repeated judgments. SQLite keeps the record.

## Set up

Needs Python 3.11+, [uv](https://docs.astral.sh/uv/) and the [Treg](https://treg.to) command line,
signed in with a balance.

```bash
uv tool install --editable .
mkdir -p ~/.brand-os/brands
cp examples/brand.yml ~/.brand-os/brands/acme.yml   # then edit every line
```

Give your agent [`skills/brand-os`](skills/brand-os/SKILL.md) and ask for a brand read.

## Commands

| Command | What it does |
| --- | --- |
| `scan BRAND` | Find and filter news |
| `brief BRAND` | Print what a writer needs, as JSON |
| `schema`, `submit BRAND FILE` | Show the shape of a Read; check, weigh and save one |
| `moves BRAND`, `show ID` | See what is waiting |
| `decide ID yes\|no\|edit --why` | Record a decision |
| `review ID RESULT --came-true\|--did-not --happened` | Record what happened |
| `beliefs BRAND`, `believe BRAND BELIEF 0.4 --why` | See the bets, or overrule one |
| `stats BRAND` | See whether this is changing decisions |

## What it checks

- A result dated older than the lookback window by its own page is dropped, whatever the search
  index says.
- Quotes must be in the source. The source must support the change described.
- A belief moves at most 0.15 per read, and only if a quote pushes it that way.
- Every move includes waiting, a real owner, a case against it and a forecast.
- Each option is weighed by what it leads to if the belief is right and if it is wrong, times
  confidence in the belief. If another option weighs better, the move says so.
- Moves that rest on an allegation, opinion, snippets or a single source are marked.
- If every search fails, the scan fails. It never reports a quiet week by mistake.

These checks catch mistakes; they do not prove a source is right. Jev misses some overclaims and
some real evidence, and its weights are rough. Open the links before acting.

## Data sent out

Search terms go to Treg's news provider. The brand's description, priorities and beliefs, article
text and proposed moves go to Jev through Treg. The brief, including past decisions, goes to
whichever agent you use.

## Cost

About $0.001 a search and $0.0001 a signal. The first scan with nine searches and 80 signals cost
$0.016.

`BRANDOS_HOME` changes where brand files and the record live. The default is `~/.brand-os`.

## License

MIT
