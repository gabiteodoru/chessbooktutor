# chessbook

Practise chess openings against the moves you'll really face, judged by Stockfish scores.

## Goal

- **Play the opening without mistakes,** up to move 13 in the end. The player is rated around 1580, and wants to play quickly.
- **"Opening" just means the beginning of the game.** There's no fixed set of lines to memorize. Any move within 0.3 pawns of the best is good, and only real mistakes need work.
- **Start small:** practise the first N moves, and move on to N+1 once they're reliably clean.

This replaced an earlier approach: memorizing one chosen reply per position. The drill app and `build_book.py` still work the old way. **[This sprint](#this-sprint) describes what to build next.**

## This sprint

Get the new drills running in the app, with a new interface, for N up to about 6-8. The data for that is ready (see [Local Lichess data](#local-lichess-data)).

### Decided

- **Play on from any good move.** Good means within 0.3 of the best. The game continues from the move you played, and the app never sends you back to a "book move", since that would feel like a correction.
- **The opponent plays two kinds of moves:**
  - **Popular:** what players at your level (1400-1799) play, in proportion to how often. This includes popular mistakes.
  - **Good:** every move the scores index lists within 0.3 of the best, even if few people play it. Good moves found in neither source are skipped.
- **Your good moves become opponent moves.** If you play a move that isn't in the opponent's pool and it scores within 0.3 of the best, add it to the pool. The app can then play it against you when you're on the other side.
- **Judge each move after it's played:** first from saved scores (live cache, then scores index). Stockfish runs only if they don't settle it, never while you're thinking.
- **Never make the player wait.** The opponent replies straight away. A late verdict appears when it's ready, says which move it's about, and offers to go back if it was a mistake.
- **Live cache:** save everything looked up or computed while playing, with its source and depth. A shallower result never replaces a deeper one. This also keeps verdicts the same from one day to the next.
- **Training history is separate from the cache.** The cache can be rebuilt, but the history can't.
- **Track accuracy** and move from N to N+1 when it's high enough. Report it separately for popular and good opponent moves, and for positions seen for the first time, to show whether practising one kind helps with the other.

### Suggested, not confirmed

Starting values, best kept as settings:

- **Mix:** 80% popular moves, 20% good moves (all equally likely).
- **Moving to N+1:** 90% of the last 50 lines played with no mistakes, not counting reviews. For comparison, moves by 1400-1799 players would give roughly 55% clean lines at N=3 and 30% at N=5.
- **Three levels:** under 0.3 behind the best is fine, 0.3 to 1.0 is inaccurate, and over 1.0 is a mistake. Whether an inaccuracy counts against a clean line is still open.
- **Total loss per line:** at most about 0.5, because several small losses add up.
- **Review pile:** positions where you made a mistake come back later. Any good move counts as correct.
- **Stockfish's limit:** depth 20 or 10 seconds, whichever comes first. Between sessions, recheck mistakes and close calls with a deeper search.
- **Thin data:** when a position has fewer than about 100 games, use nearby rating bands, then the opening explorer.

### Rules for comparing scores

- **Compare your move and the best move from the same source,** and ideally the same analysis. A deep saved score and a quick local one can differ enough to flip a verdict.
- **Don't call a move a mistake when it's close to a cutoff.** Search longer, and if it's still unclear, count it as fine.
- **If a saved list reaches past 0.3 and your move isn't on it,** it isn't a good move, though we don't know how bad it is.
- **If your move isn't listed,** the position after it may have its own score in the index.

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

About 40% of the listed good moves are played less than 5% of the time, and about 20% less than 1%, with no clear change between moves 2 and 7. That's why the opponent needs both kinds of moves.

### Still to write

- Lookup for the popularity index. As in `Scores.analyses()`, ignore an entry if any of its moves is illegal in the position, in case two positions share a key.
- Choosing opponent moves, judging moves, and running Stockfish in the background. Tie each result to its position, since it can arrive after you've moved, taken back or started a new game.
- The live cache and the training history.
- The new interface, new tests, and an updated drill section in this file.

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

This is the earlier approach, which the drill app uses until the sprint is done.

```bash
uv run build_book.py    # writes white.csv and black.csv
uv run score_moves.py   # optional: writes move_scores.csv
```

- `builder_config.toml`: settings for building the data, including the rule for choosing your move. Each one is explained in the file. The drill app (below) reads the CSVs and has its own `drill_config.toml`.
- `cache.jsonl`: every Lichess response the book uses, with its request settings, plus scores the drill app has looked up. This is the source data, so keep it.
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

Play through the book by dragging pieces. Starting settings are in `drill_config.toml`.

- **Score:** shown for every position, from White's point of view. New positions are looked up on Lichess and saved in `cache.jsonl`. If Lichess has no analysis, it says "No score".
  - This is Lichess's score for the position itself, so it can differ slightly from `score` in the CSVs, which uses the configured rule.
- **Wrong moves** stay on the board. Take them back, or play on for either side.
- **Difference from the book move:** shown for wrong and also-good moves, as worse, better or the same. It's left out if Lichess has no score for either move, or if either score is a forced mate.
- **Show correct move:** draws an arrow for the book move.
- **Choose opponent move:** when off, the opponent plays a random book move, all equally likely. When on, you choose from arrows showing the score after each move, from White's point of view (`?` if it isn't saved). Both use only the opponent moves in the CSVs.
- **Take back / Redo:** buttons or the left and right arrow keys. They go one player's move at a time, or two if the computer would move by itself at the first stop. They're ignored while the computer is about to reply.
- **Copy moves:** copies the moves on the board as text, e.g. `1. e4 e5 2. Nf3`. Taken-back moves are left out.
- After the last book move in a line there is no correct move to show, but scores still work.
- Pawns always promote to a queen.

Files: `drill.py` is the server and `static/` is the page. `lichess_api.py` holds the Lichess and cache code shared with `build_book.py`.

Tests, which use a fake Lichess and don't change your data:

```bash
uv run --with playwright playwright install chromium-headless-shell    # first time only
uv run tests/test_drill.py
```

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
- On HTTP 429, the scripts wait 60 seconds and retry, up to 3 attempts. A limit that lasts longer than about 2 minutes therefore stops them. The drill app doesn't wait or retry.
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
- To look up a position: `Scores().analyses(board)` in `position_index.py`. It returns a list of `(depth, {move: score})`, in centipawns from White's point of view. Forced mates are stored as numbers near 32,000 (see `encode_mate()`).
- Positions are stored as 64-bit hashes, so two could in theory share one. Entries with an illegal move are ignored, which catches most such cases.
- Checked against the original file: about 165,000 positions, all identical.
- `drill.py` and `build_book.py` don't use it yet.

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
- Writes `data/popularity/` (1.4 GB): 67 million positions, most of them seen only once. The format is described at the top of the script. There's no lookup code yet.

### Stockfish

- Version 19 is in `~/stockfish-19/`, and the `stockfish` command runs it. The machine has 16 threads, and WSL has 11 GB of memory.
- Unlike the saved scores, it can list as many moves as you ask for in any position (`MultiPV`).
- **Results vary between runs** when it uses several threads. In one position, h3 scored +0.30 in one search and +0.60 in another, both at depth 19. The scores there only settled from about depth 26, after more than a minute.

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

After this sprint:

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
