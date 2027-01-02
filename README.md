# chessbook

Practise chess openings against the moves you'll really face, judged by Stockfish scores.

## Goal

- **Play the opening without mistakes,** up to move 13 in the end. The player is rated around 1580, and wants to play quickly.
- **"Opening" just means the beginning of the game.** There's no fixed set of lines to memorize. Any move within 0.3 pawns of the best is good, and only real mistakes need work.
- **Start small:** practise the first N moves, and move on to N+1 once they're reliably clean.

This replaced an earlier approach: memorizing one chosen reply per position. `build_book.py` still works that way, but the [drill app](#the-drill-app) no longer uses its book.

## Setup

To run the [drill app](#the-drill-app) from a fresh clone. We've only used it on Linux (WSL).

1. **Install [uv](https://docs.astral.sh/uv/getting-started/installation/).** It fetches the Python packages each script needs.
2. **Install [Stockfish](https://stockfishchess.org/download/).** Typing `stockfish` in a terminal should start it. If it doesn't, put the full path to it as `command` in `drill_config.toml`.
3. **Set `threads` in `drill_config.toml`** to suit your processor. Two searches run at once, so the default of 6 uses 12 threads.
4. **Download the [scores file](#scores-file) (22.6 GB), then the [games file](#games-files) (3 GB).**
5. **Build the [scores index](#scores-index) and the [popularity index](#popularity-index).** These took about 12 and 18 minutes with 16 threads.
6. **Optional: add a Lichess token.** Create one [on Lichess](https://lichess.org/account/oauth/token), with no permissions ticked, and put it in `.env` as `LICHESS_TOKEN=...`. The app uses it to look up rare positions in the opening explorer. It's written to work without one, but we haven't tested that.
7. **Start the app** with `uv run drill.py`, and open http://localhost:5000.

Allow about 50 GB of free disk space, because building the scores index temporarily takes twice its final size. The app itself only needs the two indexes (about 12 GB), so you can delete `data/lichess/` once they're built, unless you want to rebuild them or run `advantage_timing.py`.

## How the drills are designed

Built for N from 4 up to about 6-8. For how to use the app, see [The drill app](#the-drill-app).

### Principles

- **Play on from any good move.** Good means within 0.3 of the best. The game continues from the move you played, and the app never sends you back to a "book move", since that would feel like a correction.
- **The opponent plays two kinds of moves:**
  - **Popular:** what players at your level (1400-1799) play, in proportion to how often. This includes popular mistakes.
  - **Good:** every move the scores index lists within 0.3 of the best, even if few people play it. Good moves found in neither source are skipped.
- **Your good moves become opponent moves.** If you play a move that isn't in the opponent's pool and it scores within 0.3 of the best, add it to the pool. The app can then play it against you when you're on the other side.
- **Judge each move after it's played:** first from saved scores (live cache and scores index). Stockfish runs only if they don't settle it. Before you've moved, it only looks at a position to find a missing score, or if you ask for the top moves or a check of the opponent's move. It also finds the opponent's move when nothing saved can.
- **Don't make the player wait for a verdict.** The opponent replies straight away, unless Stockfish has to find its move. A late verdict appears when it's ready, says which move it's about, and offers to go back if it was a mistake.
- **Live cache:** save everything looked up or computed while playing, with its source and depth. A shallower Stockfish result never replaces a deeper one. This also keeps verdicts the same from one day to the next.
- **Training history is separate from the cache.** The cache can be rebuilt, but the history can't.
- **Measure each move's delta:** how many pawns it is behind the best move, not just whether it was good. It's 0 for the best move and never negative, so lower is better. Report it separately for popular and good opponent moves, and for positions seen for the first time, to show whether practising one kind helps with the other.
- **Nudge, don't enforce.** There's no fixed end to a line: you can stop early, play past N, take moves back or change N at any time.

### Choices

The numbers are settings in `drill_config.toml`.

- **Mix:** each opponent move is a 50/50 draw between popular and good.
- **Few games:** popularity comes from local games at 1400-1799. Below 100 games, the app asks the opening explorer, at most once per action, and waits up to a second. If that fails, it uses the local games if there are at least 20, otherwise only good moves. If there are no saved good moves either, Stockfish runs the same search as "Show top moves", and the opponent plays one of the moves within 0.3 of the best. This can take 10 seconds, plus any search that's already running. The scores are saved.
- **One decimal:** scores are rounded to 0.1 as they come in from Lichess or Stockfish, because finer differences are mostly noise (see [How much scores vary](#how-much-scores-vary)). Everything after that uses the rounded scores, so the colors always match the numbers shown. Files keep full precision, so this can change later, and averages in the stats still show two decimals.
  - The goal is to tell good moves from mistakes, not to find the single best move, which isn't well defined without solving chess. So differences within the noise don't matter.
- **Green or red:** up to 0.3 behind the best is green, and anything more is red. Red means take it back, so that you don't practise positions that come after a bad move. The same 0.3 decides which moves the opponent treats as good.
- **Stockfish's limit:** depth 20 or 10 seconds, whichever comes first. Two searches run side by side, one for the best move and one for yours, and are compared at the same depth.
- **Search order:** a search that has started is never interrupted, since that would waste its work. The rest wait in order of urgency: first what you're waiting for (the opponent's move, "Show top moves" or an "Ask" button), then checks of your moves, missing scores, checks of the opponent's moves, and deeper searches. The newest goes first within each kind. If you leave a position, searches that were only for showing it are dropped, unless they've started.
  - The cost is that a deeper search can hold up the next one for up to 30 seconds.
- **Stockfish's memory** is kept from one search to the next, because most positions follow from the one before. In one test of 4 moves along a line (December 2026), checks took 2.75 seconds in total instead of 3.26.
- **Calling a move bad early:** Stockfish has no error bars, so `early_margins` sets how far past 0.3 a move has to be at each depth. The current values come from only 14 positions. `uv run measure_margins.py` (5 minutes) measures them better.
- **Small deltas add up** in the stats, instead of counting as zero. A first test with `uv run small_losses.py` suggests they're real, not just noise: over 4 moves, each pawn of small deltas cost about 0.9 pawns (578 lines, December 2026).
  - Only 19 of those lines had deltas adding up to more than 0.4.
  - It used saved scores of depth 30+. The app's own depth-20 checks are noisier.
  - The same scores are used on both sides of the comparison, which may push the result up.

### How stats are counted

Everything is worked out from `history.jsonl`, so these rules can change without losing data.

- **Your first try in each position counts, once per line.** Taking back a good move to explore costs nothing, and correcting a bad one doesn't erase it.
- **"Show top moves" or "Ask Stockfish" before moving counts as losing 1 pawn.** Afterwards it's free.
- **After you've chosen an opponent move,** the rest of that line is counted separately.
- **The main number is your total delta over your first N moves:** the average delta at each move number, from the last 50 tries, added up. Counting whole lines instead would leave out the ones you quit after a mistake.
- **Each delta counts as at most 2 pawns,** so that one blunder can't swamp the rest. Deltas over 1 pawn are also counted separately, since an average can hide them.
- **A perfect player wouldn't score exactly 0.** Deltas can't be negative, so errors in the scores only push the average up. That's why the stats show a typical player next to you, instead of a fixed target.
- **The typical player** is simulated from moves by 1400-1799 players, against the same opponent, by `uv run typical_player.py`. The first run (237 lines) gave a total delta of 0.54 at N=4, 0.71 at N=5, 0.89 at N=6 and 1.22 at N=8. These are probably slightly low, because that run counted moves missing from a saved list as the smallest delta they could have. The script now uses their own scores instead, so run it again to update `typical_player.json`.

### When to move up to N+1

You decide. The app doesn't suggest it yet, because we don't know how far below a typical player is good enough. After a few hundred lines, choose a rule from the real numbers. Ideas:

- **Move up when your delta stops improving.**
- **Compare it with your score changes:** how much the position's own score changed with each of your moves. Unlike deltas, these can go up as well as down, so errors mostly cancel over many moves.
  - The score after N moves is the starting score, plus all your changes, plus all the opponent's. Adding up only yours leaves out the opponent's mistakes.
  - Changes that go up on your own move are impossible with perfect scores, so they show how noisy the scores are.
  - The history has every move, so this can be worked out for old games too. Positions without a saved score would need Stockfish.

### Rules for comparing scores

- **Mix deltas from different sources, not scores.** A delta is normally measured from the best move of the same analysis. One analysis often scores the whole position higher, and that cancels out in the delta.
- **Each move has one delta.** Verdicts and the "Show top moves" arrows both use it, though while Stockfish is still searching, the arrows show its latest results. The exact steps are at the top of `saved_scores.py`.
- **Our own Stockfish comes first.** If it has scored a move, its delta counts, even if Lichess claims more depth or the search hit its time limit before depth 20. Lichess doesn't say which version or settings made an analysis, so its depths can't be compared with ours, and going past depth 20 [didn't change much](#how-much-scores-vary).
- **Otherwise there are two ways to get it from saved scores,** and the deeper one counts:
  - **Direct:** within one analysis of the position before the move. The deepest analysis that lists the move may not be the deepest one there is.
  - **Pair:** the best score before the move against the best score after it, each from its deepest analysis. It's as deep as the shallower of the two.
  - **Weak spot:** this compares depths that may come from different Stockfish versions, which isn't really valid. An old depth 40 can be worse than a new depth 30. Lichess doesn't say which version made an analysis, so we can't correct for it. Stockfish only gets to check it if the two also conflict, or if you ask.
- **If those two conflict,** let Stockfish check the move. That means they're more than 0.2 apart, or one is good and the other bad. Of the 538 different moves we'd played by January 2027, 28 had a verdict from Lichess scores that conflict like this. Those are checked when they come up again.
- **If there's only a pair and it's close to 0.3,** let Stockfish check that too.
- **A Stockfish result within 0.2 of either one settles the move.** If it's further from both, search again to depth 25 (or 30 seconds), but only the best move and the disputed ones. That happens once per disputed move, since the result is saved. It's skipped for the opponent's last move, where our first result is used.
  - This can't notice an unreliable score when nothing saved has the same move to compare it with. Running every search twice would, but costs twice the time.
  - Of the first 12 deeper searches, 9 were because of Lichess scores, mostly from depth 20-26. For 8 of the 11 moves in question, the result was closer to our first search than to Lichess.
- **If your move isn't on a saved list,** that doesn't make it bad, even if the list reaches past 0.3. Of 7,210 such moves that had a score of their own, 329 were within 0.3 of the best by that score (December 2026, positions popular at 1400-1799).
  - Another analysis of the position may list it, or the position after it may have its own score. If neither settles it, Stockfish checks it.
  - "Show top moves" still treats a list that reaches past 0.3 as complete, so it can miss a good move. "Ask Stockfish" doesn't.
- **"Choose opponent move" arrows** also use shallow scores and close calls, since Stockfish doesn't check those moves unless you ask.

### How much scores vary

Measured in December 2026, for the same move in the same position. This is why scores are rounded to 0.1, and why searches don't go deeper by default.

- **Our Stockfish against Lichess** (34 comparisons from 16 searches made while playing):
  - Deltas: 0.05 apart typically (median), and more than 0.15 apart in 9% of cases
  - Scores: 0.10 apart typically, and more than 0.15 apart in 35%
  - In 5 of the 34, the two unrounded deltas were on different sides of 0.3.
  - The sample is small, and the deltas look better than they are: a move that's best in both sources counts as perfect agreement.
- **Lichess against Lichess** (199 comparisons between saved analyses of the same positions): scores were 0.07 apart typically, and more than 0.15 apart in 21% of cases. We didn't measure deltas.
- **Our Stockfish against itself** (four runs at depth 20 after 1. e4 e6 2. d4 h6, a quiet position): each move's delta varied by 0.03 to 0.13 between runs. Sharper positions may vary more.
- **Going deeper didn't settle it.** In one run of that position, from depth 20 to 25, Bd3 and Nc3 stayed tied for best, but other deltas still jumped by up to 0.12 from one depth to the next. It took 12.6 seconds instead of 3.3, and no move changed between good and bad.

Why the same move gets different scores:

- **Depth,** and the starting point: a search from the position after a move sees one move further than a search of the same depth from before it.
- **Version:** Stockfish versions skip different lines and judge positions differently, so depths from different versions aren't comparable. The scores file doesn't say which version was used.
- **Threads:** with several, their timing differs from run to run, so they explore different lines.
- **Number of moves listed:** ranking several moves at once can change their scores slightly.

### Where the data runs out

Measured in games by 1400-1799 players, as the share of moves played that have a saved score, by move number:

- Moves 1-4: 97-100%
- Move 5: 90%
- Move 6: 78%
- Move 7: 63%
- Move 8: 37%
- Move 9: 20%
- Move 13: 1%

The share of positions seen 100+ times by those players falls sooner: 92% at move 3, 73% at move 4, 47% at move 5, 23% at move 6 and 8% at move 7.

In practice, the opponent's rarer moves make it run out sooner. In 261 simulated lines (80% popular and 20% good opponent moves), this is how often nothing saved settled one of your moves, so Stockfish would have to:

- Move 4: 3%
- Move 5: 12%
- Move 6: 19%
- Move 7: 28%
- Move 8: 52%

In the same lines, the share of your positions with fewer than 100 local games was 32% at move 4, 59% at move 5 and 84% at move 6. The opponent's positions should be similar, which is why the app keeps an online fallback.

About 40% of the listed good moves are played less than 5% of the time, and about 20% less than 1%, with no clear change between moves 2 and 7. That's why the opponent needs both kinds of moves.

## Usage

```bash
uv run fetch_evals.py
```

- `uv` installs the dependencies (`chess`, `requests`, `python-dotenv`) into an isolated environment.
- Put your Lichess token in `.env` as `LICHESS_TOKEN=...`. The script can run without one, but you're much more likely to be rate limited.
- To change the openings, edit `OPENINGS` at the top of the script.
- Each run overwrites `opening_evals.csv`.

To view one opening:

```bash
grep "Ruy Lopez" opening_evals.csv
```

## The data

`opening_evals.csv` covers 10 openings, each 5 full moves (10 turns) long: 100 rows, 83 unique positions. Columns:

- `opening`: opening name
- `ply`: turn number, counting White's and Black's turns separately
- `moves`: the moves so far
- `score`: in pawns, from White's point of view
- `mate`: turns to forced mate, if there is one (empty in the current data)
- `depth`: how far ahead the saved analysis searched
- `fen`: the position in standard text notation

All current scores fall between 0.00 and +0.55.

## The book to memorize

This is the earlier approach. The drill app doesn't use the book, only the game counts saved in `cache.jsonl`.

```bash
uv run build_book.py    # writes white.csv and black.csv
uv run score_moves.py   # optional: writes move_scores.csv
```

- `builder_config.toml`: settings for building the data, including the rule for choosing your move. Each one is explained in the file. The drill app has its own `drill_config.toml`.
- `cache.jsonl`: every Lichess response the book uses, with its request settings, plus scores the old drill app looked up. This is the source data, so keep it.
- `white.csv` and `black.csv`: one row per position where it's your move.
  - `moves`: the moves so far. Positions are rebuilt from these, so FENs aren't stored.
  - `reply`: the one move to memorize
  - `score`: in pawns, from White's point of view, using the configured rule
  - `also_good`: other moves tied with the reply
  - `reach_pct`: how often the opponent's choices lead here, assuming you play the book moves
  - `opening`: opening name, if Lichess has one
- `white_notes.txt` and `black_notes.txt`: positions where the book may be incomplete, as reported by the last build.
- `move_scores.csv`: the top-N score and the single score for each `reply` and `also_good` move.

How moves are chosen:

- **Yours:** score the top N candidates, treat those within `tie_margin` as tied, and take the most played. Remaining ties go to the higher score, then alphabetical order.
- **The opponent's:** keep every move scoring within `margin` of their best, however rarely it's played. Popularity plays no part, and the number of moves kept varies by position.
  1. Ask Lichess for their top `candidates` moves.
  2. Keep those within `margin` of the best.
  3. Score each of those on its own, combine the two scores with the same `score` rule as for your moves, and apply `margin` again.
  - If Lichess returns fewer moves than asked and all are within `margin`, or all `candidates` are, the list may be incomplete. The build reports these positions.

The same config and cache always give the same book. Re-running only fetches responses that aren't in the cache. Deleting the cache fetches everything again, and the results may differ.

Top-N and single scores often disagree. Across 121 moves in December 2026, the median difference was 0.05 and the largest 0.23, and neither was consistently deeper. That's why the default rule averages them.

What to expect:

- **The reply isn't always the top score.** A more popular move can be chosen over one that scores slightly higher, by less than `tie_margin`. Set `tie_margin = 0` for score only.
- **Opponent mistakes are left out.** Moves more than `margin` worse than their best have no prepared reply.

## The drill app

```bash
uv run drill.py    # then open http://localhost:5000
```

Drag pieces to play, and the opponent replies. It needs both indexes in `data/` and Stockfish (see [Setup](#setup)). Settings are in `drill_config.toml`. For the reasoning, see [How the drills are designed](#how-the-drills-are-designed).

- **Score:** the saved score of the position, from White's point of view. If there isn't one, Stockfish finds it, after it's done checking your last move, and the score updates live. The result is saved.
- **Verdict:** how far your last move was behind the best, in green or red. If nothing saved settles it, Stockfish checks it, and you see its depth and score change live. Wait for it or play on, as you like.
- **The opponent's last move:** on your turn, a small line above "Your move." shows how far it was behind the best and how often it's played at 1400-1799. If nothing saved has it, it's worked out from the score after your move and the score after theirs, once Stockfish has found both. Those come from two searches, so it's rougher than your own verdicts. If one of them isn't available, Stockfish checks the move itself, after everything more urgent. These checks don't count in your stats.
- **Late verdicts:** if an earlier move turns out to be bad after you've played on, it's listed with a "Go back" button. The move list is colored by verdict too.
- **Show top moves:** draws an arrow for each of the best moves in this position, up to 8, including bad ones. If the saved lists don't reach past 0.3 behind the best, Stockfish searches, and the arrows update live. Otherwise you see what's saved, which can be fewer than 8.
- **Ask Stockfish:** use this when Lichess's numbers look wrong or incomplete. It lists the 8 best moves with our own Stockfish, and the arrows update live. Moves that only Lichess listed are left out. When you choose the opponent's moves, it updates their arrows instead, and moves outside the best 8 keep the number they had.
  - It works once per position, since the answer is saved. After that, it's disabled.
  - It usually takes 5-10 seconds. If Stockfish disagrees with Lichess about a move, a longer search follows, for up to 30 seconds more.
- **Ask,** beside the opponent's last move: checks that move with our own Stockfish. It's only there if the number came from Lichess, or from two separate searches.
- **Practise my first N moves:** the arrows change N. New game turns green once you've made N moves.
- **Stats:** your delta by move number and situation, next to a typical player's, and the positions that cost you most.
- **Choose opponent move:** shows every move the opponent might play as an arrow, and as a button that adds how often it's played.
- **Arrows:** the number is the difference from the best move, for whoever is to move, so the best is 0. The best move is bright green, and the green gets darker down to -0.3. From -0.4, arrows go from reddish orange to full red at -1.0 and beyond. Gray with `?` means there's no score to go by.
- **Take back / Redo:** buttons or the left and right arrow keys. They go one player's move at a time, or two if the computer would move by itself at the first stop. They're ignored while the computer is about to reply.
- **Captured pieces:** left of the board, the opponent's captures at the top and yours at the bottom. `+2` means that player is ahead by 2 in piece values (pawn 1, knight and bishop 3, rook 5, queen 9). They're worked out from the moves each time, and hidden if the window is too narrow.
- **Check:** the king's square turns red. Any piece of the side to move can be dragged, and an illegal move snaps back. If that's because of check, the status line says so. This works the same when you choose the opponent's moves.
- **Copy moves:** copies the moves on the board as text, e.g. `1. e4 e5 2. Nf3`. Taken-back moves are left out.
- Pawns always promote to a queen.
- Checks still running when you close the app are finished the next time you start it.

Code:

- `drill.py`: the server. `static/` is the page: `drill.js` runs it, and `board.js` has the board, its arrows and requests to the server.
- `saved_scores.py`: the live cache, and which saved score to go by
- `scores.py`: rounding scores, comparing them, and turning them into text
- `judging.py`: verdicts, and what Stockfish should search
- `stockfish.py`: background searches, most urgent first
- `opponent.py`: the opponent's moves and the opening explorer
- `history.py`: the training history and stats
- `move_tools.py`: reading lists of moves, and piece values
- `move_words.py`: what a move does, in words. Only `explain.py` uses it so far.

Files it writes:

- `history.jsonl`: everything you do, and every verdict. It can't be rebuilt and isn't in git, so back it up yourself. The format is described at the top of `history.py`.
- `settings.json`: N, color and "Choose opponent move", as you last left them (git-ignored)
- `data/live_cache.jsonl`: explorer answers and Stockfish results. Since January 2027, those include the line Stockfish expects after every move it scored. Safe to delete, but getting it all back means searching again.

Tests, which take about 30 seconds, use fakes for Lichess and the saved data, and don't change your files:

```bash
uv run --with playwright playwright install chromium-headless-shell    # first time only
uv run tests/run_tests.py
```

To run one file, add e.g. `-k test_stats`. The fakes are in `tests/fakes.py`. When a browser test fails, what the page was showing, its requests and a screenshot are saved in `tests/failures/`.

To see the app with real scores and Stockfish, `uv run tests/play_real_line.py` plays a line in it, with a temporary history. `uv run time_depths.py` times how long Stockfish takes to reach each depth.

Two traps when testing or timing:

- Playwright's `wait_for_function` treats an async check as passed before it finishes. Wait for something synchronous, then use `evaluate()` for the async part.
- Use `time.monotonic()` for timing. The WSL clock can jump: `time.time()` once gave a reply time of -2.2 seconds.

## Lichess endpoints

### Cloud evaluation: engine scores

`GET https://lichess.org/api/cloud-eval?fen=...&multiPv=N`

- Looks up saved analysis. It does not run Stockfish for you.
- `multiPv` is how many of the best moves to return. The documented maximum is 5, but that is not an upper bound in practice: up to 20 worked for the starting position. Larger N gave shallower analysis (see below).
- It can't return more moves than people have saved. For 6 common positions whose longest saved list has 5 moves, asking for 6, 10 or 20 still gave those 5, identical to the scores file.
- `pvs` lists the candidates, best first. In each `moves` string, the first move is the candidate and the rest is the expected continuation.
- `cp` is hundredths of a pawn. Positive is good for White, even when it's Black's turn, so Black's best move has the lowest score.
- Moves are in computer notation: `f1e1` means Re1, and castling appears as the king moving onto its rook (`e1h1`).
- Returns 404 if the position isn't saved. Rare moves are more likely to be missing.
- Limit: 3,000 requests per day, according to the server source in December 2026. It is counted per account with a token, and by network without one.
- **Always send the token** (`Authorization: Bearer ...`). It doesn't change the results: moves, scores and depths were identical with and without it. It only affects how many requests you're allowed.
- HTTP 429 means rate limited. Without the token, some positions kept returning 429 while popular ones (after 1. e4 or 1. d4) still worked.
  - Likely reason: Cloudflare answers popular positions from its own copies, so they never reach Lichess's limiter. The `cf-cache-status` response header shows this: `HIT` is a copy, `MISS` went to Lichess.
  - One of the failing positions (1. f3) worked when we sent the token.
- On HTTP 429, the scripts wait 60 seconds and retry, up to 3 attempts. A limit that lasts longer than about 2 minutes therefore stops them. The drill app doesn't use this service. After a 429 from the opening explorer, it prints Lichess's message and uses local data for a minute.
- The script pauses 0.1s between requests. The full run that produced the CSV used 0.5s; 0.1s is a deliberate choice, but it hasn't been tested on a full run. If all 3 attempts fail, the script stops without changing the existing CSV.
- A second token on the same account shares the same limit.
- For bulk use, download the scores file (see [Local Lichess data](#local-lichess-data)).

### Opening explorer: real games

`GET https://explorer.lichess.ovh/lichess?fen=...&ratings=1400,1600&speeds=blitz,rapid`

- Shows how often real players choose each move, and the results.
- `ratings` values are the bottom of each band, so `1400,1600` covers roughly 1400-1800.
- `ratings` and `speeds` are optional filters in Lichess's API spec, but `lichess_api.py` expects both in the config. Changing either means fetching the game counts again, because the cache stores the settings with each response.
- We called it with the token; we didn't test it without one.
- We don't know its request limit. The 3,000 per day above is for cloud evaluation only.
- It usually answers in 0.1 to 0.2 seconds, or about 0.5 for the first request.
- It has more games than our file, which is about a tenth of one month, but not for everything: after unusual moves it often had none either.

## Local Lichess data

Large downloads go in `data/lichess/`. All of `data/` is git-ignored.

### Scores file

```bash
wget -c -P data/lichess https://database.lichess.org/lichess_db_eval.jsonl.zst
```

- 22.6 GB compressed, about 419 million positions. Unpacked it would be about 120 GB, estimated from the first 1 GB. There's no need to unpack it.
- One line per position: a `fen` without move counters, and `evals`, a list of saved analyses. Each analysis has a `depth` and its own number of moves in `pvs`, with scores in `cp` or `mate`.
- It has both kinds of score the book uses:
  - **Top N:** the scores of the moves within one analysis.
  - **Single:** look up the position after the move and take its best score.
- Checked for 1. e4: it has analyses with 1, 5, 10 and 20 moves, plus single scores for all 20 replies. The top-10 scores matched the API's.
- It holds positions people analysed on Lichess, not only ones from games. About 0.8% have impossible castling rights, so we never find them, but they can't come up in a game either.
- Lists can be short. In a sample, just over half of all positions list one move, while nearly all positions seen 100+ times list 5 or more. A list is complete if it reaches a move more than 0.3 behind the best. That was true for about 60% of those common positions and 29% overall.

### Scores index

```bash
uv run build_scores.py    # about 12 minutes; --share 0.01 for a quick sample
```

- Turns the scores file into `data/scores/` (11 GB), where any position can be looked up in milliseconds. It keeps every analysis and every listed move, but not the continuations.
- To look up a position: `Scores().analyses(board)` in `position_index.py`. It returns a list of `(depth, {move: score})`, in centipawns from White's point of view. Forced mates are stored as numbers near 32,000 (see `encode_mate()` in `scores.py`).
- Positions are stored as 64-bit hashes, so two could in theory share one. Entries with an illegal move are ignored, which catches most such cases.
- Checked against the original file: about 165,000 positions, all identical.
- The drill app uses it, but `build_book.py` doesn't yet.

### Games files

```bash
curl -f -r 0-2999999999 -o data/lichess/games_2026-11_first3GB.pgn.zst https://database.lichess.org/standard/lichess_db_standard_rated_2026-11.pgn.zst
```

- One file per month, around 30 GB compressed, with every speed mixed together. `-r` downloads only the start, which is enough for many questions. Ours has about 9.2 million games, roughly a tenth of November 2026.
- About 10% of the games in ours have Stockfish scores after each move, as `[%eval ...]` comments.

### Popularity index

```bash
uv run build_popularity.py    # about 18 minutes; --share 0.05 for a quick sample
```

- Counts every move played in every position up to move 13, from the 5.8 million rated blitz and rapid games in our file. Games with bots are left out.
- Counts are kept separately by speed and by the rating of the player making the move, in bands of 200.
- Writes `data/popularity/` (1.4 GB): 67 million positions, most of them seen only once. The format is described at the top of the script. To look up a position: `Popularity().moves(board, bands)` in `position_index.py`.

### Stockfish

- To install it, see [Setup](#setup). We use version 19, and took the measurements below on a machine with 16 threads and 11 GB of memory.
- Unlike the saved scores, it can list as many moves as you ask for in any position (`MultiPV`).
- **Results vary between runs** when it uses several threads. In one position, h3 scored +0.30 in one search and +0.60 in another, both at depth 19. The scores there only settled from about depth 26, after more than a minute.
- **Speed:** with two searches side by side, 6 threads each, it usually reached depth 12 in about 0.1 seconds, depth 16 in 0.5 and depth 20 in 2.
- **How far to trust each depth:** in 14 positions, deltas at depths 12 to 20 came out up to about 0.3-0.5 higher than the deep saved ones (95th percentile), and going deeper didn't clearly help. With so few positions, one or two outliers decide that figure. A second try with 9 positions gave 0.3-0.6. If a longer run agrees, the 0.3 margin from depth 16 in `early_margins` is too small.
- **The scores index can't measure this at shallow depths,** because it has hardly any analyses below depth 20. From depth 20 to 23, its deltas were up to about 0.17 higher than the deepest analysis of the same position (95th percentile, 725 comparisons).
- **Starting it can take seconds** while another search is using the processor. The app starts both engines when it opens, so that the first search isn't slow.

### Reading them quickly

`lichess_files.py` does this for other scripts, with a progress bar. `advantage_timing.py` still has its own copy of the code.

Both files are made of separately compressed chunks (about 6.6 MB each in the scores file). A 12-byte label before each one gives its compressed size, so a script can list all the chunks and unpack them on several cores. Chunks can end in the middle of a line, so the end of one has to be joined to the start of the next.

### Opening names

`openings/` holds `a.tsv` to `e.tsv` from [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings) (public domain): ECO code, name and moves. Nothing uses them yet.

## Interpreting scores

- **Scores are estimates.** Stockfish searches ahead, estimates the resulting positions and works backwards. Deeper is generally more reliable.
- **Depth belongs to the whole analysis,** so all moves in one response share it.
- **Different N can return different analyses.** Moves, order and scores may all change. Repeating the same N gave the same answer. For the starting position:
  - N=3: depth 75, top move e4 (+0.19)
  - N=5: depth 65, top move c4 (+0.19)
  - N=10: depth 50, top move d4 (+0.24)
  - N=15: depth 34, top move e4 (+0.24)
  - N=20: depth 32, top move Nf3 (+0.36)
- **Make one request with the largest N you need,** and only compare scores within that response.
- **The verdict is stable; the last few hundredths aren't.** Treat gaps under about 0.1 as ties.

## Choosing good moves

The new drills use one cutoff: within 0.3 of the best. These are earlier notes.

"Which moves are not suboptimal?" is more robust than "what are the top N, in order?", because near-ties can swap places without changing the answer.

Suggested approach (these cutoffs are rules of thumb):

- Start with moves within 0.15 of the best. Call 0.15 to 0.30 borderline, and anything beyond that worse.
- If there's a clear drop of 0.10 or more inside that range, cut there.
- If all N moves pass, the set may be incomplete.

How scores fall off depends on the position:

- **Quiet** (no urgent captures, checks or threats): usually a smooth decline, with several playable moves.
- **Forcing or sharp:** often a big drop after one or two moves. These are the positions worth memorizing.

A book line can be sound and still have only one good move at some point. Its steady score doesn't show that.

## Example: White's first move

There are 20 legal first moves: 16 pawn moves and 4 knight moves. `chess.Board().legal_moves` lists them.

Two ways to score them all:

- **One request** for the starting position with `multiPv=20`. All scores share one analysis, but it's shallow (depth 32).
- **20 requests**, one for the position after each move. These analyses are deeper (depth 46 to 70 for the 16 we fetched), but separate, so close calls are less reliable. We haven't fetched c3, a3, h4 or f4 this way.

Results:

- **Good:** e4, d4, Nf3, c4, g3 and e3. These six came out on top in every analysis that covered them all. e3 is the shakiest.
- **Playable but behind:** c3, Nc3, b3, a3, h3 and d3, at roughly 0.00 to -0.15.
- **Worst:** g4, at about -0.96.
- **Depth matters:** f3 scored -0.55 at depth 32 and -0.77 at depth 55.

## Punishing opponent mistakes

Two separate measurements:

- **How much it matters:** the score drop after the good moves (cloud evaluation).
- **How obvious it is:** how often real players find a good move (opening explorer).

The best positions to study have a big drop and are often missed. Examples from blitz and rapid games rated roughly 1400-1800:

- **Sicilian Najdorf, 5... Nxe4** (loses a knight): 98% capture it. Obvious.
- **Petrov, 3... Nxe4 4. Qe2 Nf6** (loses the queen): 90% find Nc6+. Mostly obvious.
- **Fried Liver, 5... Nxd5:** Nxf7 (+0.69) and d4 (+0.66) are strong, and the next best is -0.12. Over a third of players miss both. Worth studying.
- **Damiano, 2... f6:** only 13% find Nxe5 (+1.55), but Bc4 is still +1.26, so missing it costs little.

Limitations:

- Rare mistakes may have no saved analysis, or only a shallow one. Running Stockfish locally would fix that.
- The data gives the moves, not the reasons behind them.

## How soon players slip

The aim is to know good moves for long enough that opponents start failing. With best play the score stays about the same, so a big change means someone made mistakes.

```bash
uv run advantage_timing.py    # writes advantage_timing.csv
```

It finds the first move where either side is ahead by more than 1.5 pawns (`--threshold`), by speed and average rating. Games that end sooner count only up to their last move. It uses every core unless you set `--cores`.

The current results come from an earlier single-core version, using 900,705 games with scores. The multi-core version hasn't been run yet.

Rapid games, as the share where **either** player had fallen behind by move 5, 10 and 15, then the move by which half had:

- 1000-1199: 30%, 80%, 96%; move 7
- 1200-1399: 22%, 71%, 92%; move 8
- 1400-1599: 17%, 62%, 88%; move 9
- 1600-1799: 12%, 52%, 81%; move 10
- 1800-1999: 8%, 43%, 75%; move 11

If you're playing book moves, only the opponent is likely to slip, so it takes longer. **One** player's share is `1 - sqrt(1 - share)`, assuming both are equally likely to slip and don't affect each other:

- 1000-1199: 16%, 55%, 79%; move 10
- 1200-1399: 12%, 46%, 72%; move 11
- 1400-1599: 9%, 39%, 65%; move 12
- 1600-1799: 6%, 31%, 57%; move 14
- 1800-1999: 4%, 25%, 50%; move 16

Limits:

- Only games with saved scores count, and those may not be typical.
- It shows when a chance first appears, not whether it was taken. Several small slips can add up to 1.5, and a big mistake by the player who was ahead may not show.

## Where the book should end

These ideas are for the earlier approach. `build_book.py` ends at a fixed depth (`my_moves`). Ideas for replacing that, not built:

- **Look ahead through quiet positions,** because they can turn sharp later. Stop when a line is too rare (a minimum `reach_pct`) or at a maximum depth.
- **Then trim backwards,** ending each line at its last sharp position, where your best move is well ahead of the second best. Keep the quiet moves before it, since they're the route there.
- With a minimum reach of 1%, there can be at most 100 lines at any depth. Without a limit, the book multiplies with every move.
- One way to learn: raise the depth by 1 move at a time, and try the new positions before studying them.

Ready-made opening books (such as Polyglot `.bin` files) don't solve this. They mostly end where the games or analysis ran out.

## Possible next steps

Work in progress on how the app uses Stockfish is in [PLAN.md](PLAN.md).

To do first, one at a time and with the drill app closed, since both compete with it for the processor:

```bash
uv run measure_margins.py                 # 5 minutes
uv run typical_player.py --seconds 300    # 5 minutes
```

- **`measure_margins.py`** shows how far off Stockfish is at each depth. It only prints results. Use them to set `early_margins` in `drill_config.toml`, which now rests on 14 positions.
- **`typical_player.py`** replaces `typical_player.json`, which now rests on 237 lines and is roughest at moves 7 and 8. Restart the app to see the new numbers in the stats, and update the totals in [How stats are counted](#how-stats-are-counted).

Later:

- **Practise what you miss:** have the opponent steer towards positions you've missed, using `history.jsonl`.
- **"That was a slip" button,** so a mouse slip doesn't count as a miss.
- **Recheck verdicts** on misses and close calls with a deeper search, between sessions.
- **Suggest when to raise N** (see [When to move up to N+1](#when-to-move-up-to-n1)).
- **Test how long Stockfish needs.** Run it for different times, several times each, on positions with deep saved scores. That shows when its verdicts settle, and how close to a cutoff is too close to call.
- **Prepare for N above 8,** where few positions have saved scores. Between sessions, let Stockfish work through the positions likely to come next, including the opponent's good moves.
- **Try Maia** for the opponent's moves where there are too few games. It's an engine that predicts what players of a given rating would play.
- **Track missed chances:** a move can be safe and still miss the chance to punish a mistake.
- **Compare with real games:** how often the player reaches move N without a mistake in their own games.
- Switch `advantage_timing.py` to `lichess_files.py`.

Smaller ideas:

- List the most common opponent mistakes of 1.5 or more, with the best reply to each and how often players miss it. Both indexes make this possible.
- Measure one player's slips directly instead of using the formula.

`fetch_evals.py` only saves the single best score per position. The first-move and opponent-mistake results above came from throwaway scripts that aren't in this project, so tools for those still need to be written.
