# Plan: how the drill app uses Stockfish

What's left of the work started in December 2026. Delete this file, and the link to it in `README.md`, when it's done. Each item is its own commit, with tests, and with the README updated.

[PLAN_WHY.md](PLAN_WHY.md) plans the "Why?" button, which explains moves. Its last section affects items 2 and 3 here.

Order for both plans:

1. **The code map** (`PLAN_WHY.md`, step 1). Done: it's in `CLAUDE.md`. It describes only what exists, and each later step updates it.
2. **Saving the lines** (`PLAN_WHY.md`, step 2). Done.
3. **The shared board code** (`PLAN_WHY.md`, step 3). Done.
4. **Read less code per task.** Done: there's a reading rule in `CLAUDE.md`, and the tests are split by area.
5. **"Ask Stockfish" buttons.** Done.
6. **"Why?"** (`PLAN_WHY.md`, steps 4 and 5). **Next.** Put it in its own file, such as `static/why.js`, rather than adding it to `drill.js`.
7. **Reusing a best move** (item 2 here), if it still seems worth it.

The threads test (item 3 here) can happen at any time.

Read first:

- The comment at the top of `saved_scores.py`: how a move's delta is chosen, as numbered steps
- In `README.md`: "Rules for comparing scores", and "Search order" under "Choices"

Terms:

- **Delta:** how far a move is behind the best, in pawns. Don't call it a loss.
- **LC and SF:** Lichess's saved analyses, and our own Stockfish

## Done

- Split `judging.py`: `saved_scores.py` picks which saved score to trust, `judging.py` decides what to search, and `stockfish.py` runs the searches.
- Searches wait in order of urgency and are never interrupted. Stockfish keeps its memory between them.
- SF's results count before LC's, whatever their depth. Between LC's, the deeper evidence counts, and SF settles conflicts.
- The opponent's moves get a delta after saved scores run out.
- "Ask Stockfish" beside "Show top moves", and "Ask" beside the opponent's last move. They search only if SF hasn't answered yet, with the normal limits.

## Decided

- **Never interrupt a search that has started.** It wastes the work. Searches that haven't started can be dropped.
- **Keep two searches side by side for a check:** one for the best move, one for yours. One search can't promise both the true best move and a score for yours, unless it lists every legal move. Top 8 took about 6 times as long as top 1, so "top 8 first, then yours if it's missing" would be slower.
- **Don't search while you're thinking,** for now. It would save less than a second per check.
- **Keep the `loss` field in `history.jsonl`,** so that old entries still load. Everywhere else it's "delta".
- **SF never searches the same thing twice,** even if you ask. The longer search (`deeper_` settings) is only for settling a disagreement with LC, once per move.
- **"Ask Stockfish" covers only the best 8 moves,** also when you choose the opponent's. There can be 20 others, mostly rare. To ask about one of those, play it.

## 2. Reuse a best move SF has already found

- A check always searches for the best move, even if SF has already scored that position. This happens often once saved scores run out, because the position's score is found while you think.
- If SF's score for the position is saved at the normal depth or more, only your move needs a search. Don't use an LC score this way: its scores can all be shifted compared with SF's.
- The catch is calling a move bad early: that compares both searches depth by depth, but only the final depth is saved.
- `Judge` tracks searches in three dictionaries (`checks`, `listings`, `scorings`). Merging them would let a check use one that's still running.
- A check usually takes 1-2 seconds, so this saves little. Skip it if it makes the code much more complicated.

## 3. Test threads at equal time

Question: how many threads should each search get? It's 6 now (`threads` in `drill_config.toml`), so a check uses 12, on a processor with 8 cores and 16 threads.

**Don't compare the time to reach a depth.** With more threads, Stockfish looks at more lines at the same depth, so its depth 20 is probably better. 4 threads looked faster than 6, but that only measured time.

- **Compare** 4, 6 and 8 threads per search, two searches side by side as in the app, with the same time limit.
- **Measure** how close each delta is to one from a much longer search, and how much it varies between runs. Use several fresh runs each, on positions where SF was needed. `history.jsonl` has those.
- **Include top 8,** which runs alone and may do better with more threads.
- If the best setting isn't 6, think about the depth limit too: the same depth then takes a different time.
- It will take more than 30 seconds, so write a script, estimate how long it takes, and let Gabi run it. Close the drill app first.

Timings so far, in seconds to depth 20 after 1. e4 e5 2. d3 Nc6 3. Nf3, two runs each:

- **Top 1:** 1.04 and 0.77 with 6 threads, 1.22 and 1.13 with 12
- **Top 8:** 6.40 and 4.64 with 6 threads, 6.94 and 6.50 with 12

And for 4 checks along one line, one run each (two searches side by side):

- **6 threads per search:** 3.26 in total, or 2.75 when keeping the memory and swapping the two processes
- **4 threads per search:** 2.59, or 2.17

## Open concerns

- **Browser tests may time out now and then.** On 2 January 2027, `test_copy_moves` and `test_live_progress_then_late_verdict` each did once, then everything passed 6 times in a row. The cause is unknown. `test_refused_because_of_check` fails in about 1 run in 12, because a drag has no effect: see [BUG_DRAGS.md](BUG_DRAGS.md). If another test times out, read the file saved in `tests/failures/` before running the tests again or raising the time limit.
- **A depth 25 search can hold up the next one for up to 30 seconds,** since nothing is interrupted. If that's annoying, lower `deeper_seconds`.
- **The trust rules rest on a few dozen examples,** and will be rewritten. The known weak spots are listed in `saved_scores.py`.
- **The position's score can still be LC's after you've asked SF.** `SavedScores.position_score()` takes the deepest analysis. Only deltas put SF first.
- **Deltas worked out from two separate searches are rougher.** That includes many of the opponent's.

## Tools

- `uv run tests/run_tests.py`: all the tests, in about 30 seconds
- `uv run tests/play_real_line.py`: plays a line in the real app, with real scores and Stockfish but a temporary history. `--ask` clicks the "Ask" buttons at the end, and `--screenshot` saves a picture.
- `uv run time_depths.py`: the time to reach each depth, for top 1, top 8 and so on. A starting point for the threads test, but it runs one search at a time and measures only time.
