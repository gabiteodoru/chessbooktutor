# Plan: how the drill app uses Stockfish

What's left of the work started in December 2026. Delete this file, and the link to it in `README.md`, when it's done. Each item is its own commit, with tests, and with the README updated.

[PLAN_WHY.md](PLAN_WHY.md) plans the "Why?" button, which explains moves. Its last section affects items 2 and 3 here.

Order for both plans:

1. **The code map** (`PLAN_WHY.md`, step 1). Done: it's in `CLAUDE.md`. It describes only what exists, and each later step updates it.
2. **Saving the lines** (`PLAN_WHY.md`, step 2). Done.
3. **The shared board code** (`PLAN_WHY.md`, step 3). Done.
4. **Read less code per task** ([below](#next-read-less-code-per-task)). **Next**, before any feature.
5. **"Ask Stockfish" buttons** (item 1 here). Decide their layout together with that of "Why?", since they share the space. "Why?" may make the button beside the opponent's move unnecessary.
6. **"Why?"** (`PLAN_WHY.md`, steps 4 and 5). It can swap places with the buttons.
7. **Reusing a best move** (item 2 here), if it still seems worth it.

The threads test (item 3 here) can happen at any time.

## Next: read less code per task

Reading the source for the shared board code took Claude's context from about 30k to 100k tokens. Much of that wasn't needed: nearly all of `test_drill.py`, all of `judging.py`, and the README's Lichess sections. Two changes, each its own commit, with no change to how the app behaves.

**A. A reading rule in `CLAUDE.md`,** next to the code map:

- Start from the map, search for the function, and read only that part of the file.
- Read a whole file only when restructuring it, or if it's short.
- In the README, search for the section instead of reading it all.
- To add a test, read the shared helpers and the file for that area, not every test.

**B. Split `tests/test_drill.py`** (about 1,200 lines). It's already divided by `# ----` headings. Suggested files, all in `tests/`:

- **`fakes.py`:** `World`, the other fakes, and the helpers that several areas use: `after()`, `as_moves()`, `verdict()`, `play()` and `stats()`. Check which others are shared.
- **`conftest.py`:** the fixtures `world`, `browser`, `ui` and `choosing`, and the `Page` class.
- **`test_judging.py`, `test_opponent.py`, `test_stats.py`, `test_page.py` and `test_stockfish.py`:** the last has the search queue and the real Stockfish test. Some tests are under the wrong heading now, such as server tests among the browser ones, so move them where they belong.
- **One command for all the tests.** The dependencies are in the `# /// script` block of `test_drill.py`, and pytest doesn't read those. So keep one small script that has the block and runs the folder, and that passes on arguments such as `-k`. Keeping the name `test_drill.py` would save changing the docs, but `run_tests.py` is clearer.
- **Check that nothing was lost:** 91 tests passed before the split, in about 30 seconds.
- **Update** the code map, the README, "Tools" below, and the comment at the top of `play_real_line.py`, which all name `test_drill.py`.

To find things, search for headings and `def` lines first. Moving the tests does mean handling the whole file once.

Later, when building "Why?", put it in its own file, such as `static/why.js`, rather than adding it to `drill.js`.

Read first:

- The comment at the top of `saved_scores.py`: how a move's delta is chosen, as numbered steps
- In `README.md`: "Rules for comparing scores", and "Search order" under "Choices"

Terms:

- **Delta:** how far a move is behind the best, in pawns. Don't call it a loss.
- **LC and SF:** Lichess's saved analyses, and our own Stockfish

## Done

- Split `judging.py`: `saved_scores.py` picks which saved score to trust, `judging.py` decides what to search, and `stockfish.py` runs the searches.
- Searches wait in order of urgency and are never interrupted. Stockfish keeps its memory between them.
- The deeper evidence counts, and SF settles conflicts.
- The opponent's moves get a delta after saved scores run out.

## Decided

- **Never interrupt a search that has started.** It wastes the work. Searches that haven't started can be dropped.
- **Keep two searches side by side for a check:** one for the best move, one for yours. One search can't promise both the true best move and a score for yours, unless it lists every legal move. Top 8 took about 6 times as long as top 1, so "top 8 first, then yours if it's missing" would be slower.
- **Don't search while you're thinking,** for now. It would save less than a second per check.
- **Keep the `loss` field in `history.jsonl`,** so that old entries still load. Everywhere else it's "delta".

## 1. "Ask Stockfish" buttons

Gabi wants to be able to ask for a search explicitly, both when looking at their own best moves and when looking at the computer's move. The layout below was suggested, but not confirmed.

- **Next to "Show top moves":** a fresh top 8, with live arrows, even if the saved lists are complete. Before you've moved, it counts as help, like "Show top moves".
- **Beside the opponent's last move:** checks that move against the best one.
- **When you choose the opponent's moves:** refreshes those arrows instead.
- **All of them:** depth 25 or 30 seconds (the `deeper_` settings), and the result beats everything saved.

What to watch for in the code:

- `Judge.list_top()` returns straight away if the saved lists are complete, and `Judge.their_delta()` if there's any saved delta. Both need a way to search regardless.
- You're waiting for these, so their urgency is `WAITED_FOR`. But `deeper` now also means "settles a disagreement": `finish_listing()` saves such a search as unranked, and `look_at()` never drops it. A search from the button should be ranked, should settle every move it lists, and should be dropped if you leave before it starts.
- `SavedScores.weigh()` takes the deepest search that settled a move, and the oldest if they're equally deep. After asking again, the newest should win.
- A check of the opponent's move must stay out of the history (`shown_at` in `start_check()`).
- Open question: a top 8 doesn't cover every move the opponent might play, so some arrows could stay at `?`. `Listing(only=...)` can search chosen moves, but each extra one takes time.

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

- **A depth 25 search can hold up the next one for up to 30 seconds,** since nothing is interrupted. If that's annoying, lower `deeper_seconds`.
- **The trust rules rest on a few dozen examples,** and will be rewritten. The known weak spots are listed in `saved_scores.py`.
- **Deltas worked out from two separate searches are rougher.** That includes many of the opponent's.

## Tools

- `uv run tests/test_drill.py`: all the tests, in about 30 seconds
- `uv run tests/play_real_line.py`: plays a line in the real app, with real scores and Stockfish but a temporary history. Useful for the buttons. `--screenshot` saves a picture.
- `uv run time_depths.py`: the time to reach each depth, for top 1, top 8 and so on. A starting point for the threads test, but it runs one search at a time and measures only time.
