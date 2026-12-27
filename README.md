# chessbook

Fetches Lichess's saved Stockfish scores for common chess openings, plus notes on what those scores mean and how to use them.

## Goal and assumptions

- Explore openings: which moves are good at each position, and how to respond when an opponent leaves the book.
- Assume the good book moves are memorized. Forgetting them isn't a concern, so the interesting cases are opponent mistakes, especially ones that aren't obvious to punish.
- We want the set of good moves, not a strict ranking.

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
- **Wrong moves** stay on the board, with how much worse they score than the book move. Take them back, or play on for either side.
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
- `multiPv` is how many of the best moves to return. The documented maximum is 5, but that is not an upper bound in practice: up to 20 worked for the starting position. Larger N gave shallower analysis (see below), and we haven't tested N above 5 on other positions.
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
- For bulk use, download the [full database](https://database.lichess.org/#evals).

### Opening explorer: real games

`GET https://explorer.lichess.ovh/lichess?fen=...&ratings=1400,1600&speeds=blitz,rapid`

- Shows how often real players choose each move, and the results.
- `ratings` values are the bottom of each band, so `1400,1600` covers roughly 1400-1800.
- We called it with the token; we didn't test it without one.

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

## Possible next steps

- Save the top 5 moves for all 83 positions, and see how often there's a clear drop.
- For one opening, list common opponent mistakes, the best replies, and how often players miss them.
- Run Stockfish locally for positions Lichess doesn't have, and for all 20 first moves in one run at equal depth.
- Fetch the four missing first moves (c3, a3, h4 and f4), with the token.

`fetch_evals.py` only saves the single best score per position. The first-move and opponent-mistake results above came from throwaway scripts that aren't in this project, so tools for those still need to be written.
