# What if? and chip plans

[← Back to the front page](../README.md)

| | `solio-minutes` | `solio-whatif` | `solio-chips` |
|---|---|---|---|
| For | Someone who may not play in the **coming** gameweek | Things that may happen in **later** gameweeks | When to use your chips |
| How | Solves the plan twice: with Solio's minutes and with yours | Makes branches in Solio and looks for the one best move now across all of them | Lets Solio make and solve chip plans, or solves yours |
| Time | About 1½ minutes | 3-20 minutes | About 7 minutes; yours about 2 minutes per plan |

Run `uv run solio` once first: names are checked against the player list it saves (for a week). In the examples, GW18 is the coming gameweek.

## Everything you can write

| What | Write | Where |
|---|---|---|
| He doesn't play | `Haaland out` | minutes |
| He probably doesn't play, else as Solio has it | `Haaland 80% out` | minutes |
| He comes from the bench (30 minutes) | `Haaland from the bench`, also `Haaland 80% from the bench` | minutes |
| Expected minutes | `Haaland 45` | minutes |
| Solio's own three chances: plays / on after about 60 minutes / full 90 | `Haaland 50/50/35` | minutes |
| Any of the above, together with later scenarios | the same with the gameweek: `Haaland 80% out GW18` | whatif |
| Injured, banned or rested later | `Haaland out GW20-23: 15%` | whatif |
| When someone is back (together 100%) | `Saka back: GW20 25%, GW21 25%, GW22 50%` | whatif |
| A team scores less and concedes more than expected (or `stronger`) | `Man Utd weaker by 20%: 30%` | whatif |
| A match may move, with Solio's percentages | `MCI-MUN moves` | whatif |
| The same with your own percentages | `MCI-MUN: GW26 40%, GW30 60%` | whatif |
| Exactly one of two matches moves | `FUL-LIV or IPS-CRY moves from GW30` | whatif |
| Keep someone, or never buy someone | `keep Haaland`, `avoid Saka` | cost |
| A chip plan | `WC32 BB34 TC35 FH29` | chips `--compare` |

- **Looser wording works too:** `gross injured gw19 to 22 15%`, `Man United worse: 30%` (20% weaker unless you say how much).
- **Names are never guessed:** a misspelled name gives a suggestion. Add the club when a name isn't unique: `Wilson (Fulham) out`.
- **Clubs** can be written in most common ways: `Spurs`, `Tottenham` or `TOT`. Names that can mean two clubs, like `City`, are refused.

## Someone may not play in the coming gameweek

```bash
uv run solio-minutes "Haaland out"
uv run solio-minutes "Haaland 30" "Saka 80% out"
uv run solio-minutes --show "..."                # only show how it is understood
```

With few minutes a player comes on but doesn't reach 60 minutes. If you changed projections in Solio yourself, nothing is done, because Solio can only
reset all of them together.

## Keep or avoid a player

```bash
uv run solio-cost "keep Haaland"                 # also "don't sell Haaland"
uv run solio-cost "keep Haaland" "avoid Saka"    # also "never buy Saka": each on its own, and both together
```

This shows how many points your plan loses if you insist, for example `Keep Haaland: costs 2.1 points`, with the transfers of each plan.

- It counts for the whole plan, from the coming gameweek to the last one.
- `keep` is for players in your team, `avoid` for players who are not. At most 5 players at a time.
- If the best plan already does what you want, it costs nothing.
- Solio counts your points without knowing why you want this, so a small cost can be worth it.
- It takes about 1 minute, plus about 45 seconds for each plan that has to be solved again.

## Later gameweeks

```bash
uv run solio-whatif "Haaland out GW20-23: 15%" "Saka back: GW20 25%, GW21 25%, GW22 50%"
uv run solio-whatif "Haaland 80% out GW18" "FUL-LIV or IPS-CRY moves from GW30"     # with other minutes in the coming gameweek
uv run solio-whatif --show "..."                 # only show the combinations
```

- All combinations are made (6 in the first example), weighted by how likely they are. The maximum is 16 (`--max`). Other minutes in the coming gameweek add none.
- Branches split in the gameweek where you would find out. The transfers for the coming gameweek are the same in all of them: that is the decision to make now.
- Afterwards it checks if that move changes when a scenario is certain. `--no-checks` skips this.
- 8 combinations take about 7 minutes plus 2-3 minutes per check; 16 take about 18 minutes without checks.

### Matches that may move

Solio counts such a match as certain in one gameweek. Its fixture board also shows how likely each gameweek is, and every `solio` run saves that. Matches are
often linked: when a cup final clashes with a gameweek, each semi-final moves exactly one match. That is what `FUL-LIV or IPS-CRY moves from GW30` is for.
A club never gets two moved matches in one gameweek.

With two pairs of matches there are quickly 12 or more combinations. `--best 5` solves only the five that represent all of them best, and saves the result as
`output/branched_<time>.json`:

```bash
uv run solio-whatif --best 5 "FUL-LIV or IPS-CRY moves from GW30" "EVE-TOT or MCI-MUN moves from GW30"     # about 4 minutes
```

A match that moves to a gameweek after the plan ends only counts as a missing match. Add `--weeks 19` (the maximum) to see further ahead, with more combinations
because more dates fit in the plan: `--best 8 --weeks 19` took about 10 minutes. The result is then `output/long_<time>.json`.

## Chip plans

```bash
uv run solio-chips                               # Solio makes about 10 chip plans and compares them
uv run solio-chips --chips WC,BB                 # only the chips you still have
uv run solio-chips --fixtures "FUL-LIV or IPS-CRY moves from GW30"      # for each likely way matches can move, one at a time (about 25 minutes)
uv run solio-chips --compare "WC32 BB34 TC35 FH29" --compare "WC21 FH24 TC25 BB35" --match "FUL-LIV GW25"     # your own plans, with the transfers
```

`WC` = wildcard, `FH` = free hit, `BB` = bench boost, `TC` = triple captain. `--match` says where a match that may move is played. Solio's answers differ a
little every time: see plans less than about 5 points apart as a tie.

## What happens in your Solio account

Branches, changed minutes, moved matches and locked or banned players are saved in **your Solio account** while a run is going. Don't change your plan there until it is done.

- `solio-cost` puts players on Solio's lists of locked and banned players (**Optimise → Constraints**). If you have players there yourself, it changes nothing.
- Afterwards they are removed, and the plan is compared with how it was.
- If a run is interrupted, the next run of `solio`, `solio-whatif`, `solio-minutes`, `solio-cost` or `solio-chips` cleans up. To do it right away: `uv run solio-whatif --clean`.
- If your plan already has branches of your own, `solio-whatif` changes nothing.
- If it ever can't clean up, it says so. You can then delete the branches in Solio yourself, and use **Projections → Reset Projections**. **Configure → Reset Plan**
  also works, but wipes everything you planned there, without undo.
