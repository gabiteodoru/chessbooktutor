# Plan: a "Why?" button in the drill app

Written on 1 January 2027. Gabi wants to understand *why* a move is good or bad, by stepping through Stockfish's line and trying other moves along the way. `explain.py` is an experiment that does this outside the app.

How it should work is settled: see [Decided](#decided). Each step below is its own commit, with tests, and with the README updated. Delete this file when it's done. [PLAN.md](PLAN.md) has the rest of the Stockfish work.

Terms:

- **Line:** the moves Stockfish expects from a position, with best play by both sides. It never branches.
- **Depth:** how far a search looks ahead. Don't use it for a place along a line: that's "move N of the line".
- **Branch:** the line after a different move that you tried.
- **Delta, LC and SF:** as in `PLAN.md`.

## What Gabi asked for

- **Always save the line** when a Stockfish search ends. Only the final one, not one for every depth.
- **"Why?" buttons** start exploring the line, with back and forward buttons. Use arrow symbols (◀ ▶) instead of words, to keep them small.
- **You can always play a move instead.** If it's the line's next move, that just steps forward. If not, it opens a branch: from saved results if we have them, or else from a new search, which is saved too.
- **Each branch gets its own card,** as in `explain.py`. You can open as many as you like, including branches of branches.
- **Each move in words,** such as "takes the pawn on e5; check". Gabi likes this and expects it to grow, so it has its own file, `move_words.py`. It only states facts that follow from the rules, without asking Stockfish. It has no tests yet.
- **Orange arrows** from the piece that just moved to what it attacks, if that's worth more or undefended. They come from `find_targets()` in `move_words.py`, which misses discovered attacks and counts pinned defenders.
- **Suggested "what ifs"** at each position: popular moves at your level first, then captures and checks. `suggest()` in `explain.py` does this.
- **A pass,** called "Did nothing?" in `explain.py`: one side skips its turn, which shows what the other side threatens. Two passes in a row cancel out instead of opening a new branch. A pass has no delta, so it needs one search for the position after it, not a `Check`.
- **The sentence on whether the pieces explain the score,** on trial: Gabi wants to see how useful and accurate it is. It's `compareLead()` in `explain.html`. Known weak spots:
  - The cutoff, less than 1 pawn apart, is a guess. After 4... g6, White is 4 up in pieces with a score of 6.1, and it says that doesn't explain the score. "Explains part of it" would be fairer.
  - The line is cut off after 8 half-moves, which can be in the middle of an exchange.
- **Small icons of captured pieces, for both sides,** instead of numbers such as "White +1".

## Decided

Settled with Gabi on 1 January 2027. What's most useful is still being explored, so keep the parts separate and easy to move around: the tree of questions, the cards, drawing on the board, and describing moves.

**Starting and leaving**

- **Two buttons:** "Why ♙?" and "Why ♟?", for White's last move and Black's. The computer often replies instantly, so you usually press one after both sides have moved. Each goes straight to its own move, so you never have to take anything back first, and only that move is searched. Where the buttons go doesn't matter much.
- **The pressed button stays pressed.** Pressing it again brings back the game exactly as it was. Pressing the other one goes to the other move.
- **The game is frozen while you explore.** The computer doesn't move, and you play both sides. If it hadn't replied yet, it does so when you leave.
- **The board looks different,** such as a colored border, because playing a move now opens a branch.
- **No delay before the computer's move.** It would be stressful, and the buttons make it unnecessary.

**Moving around**

- **Back and forward always go one ply.** In the game, Take back and Redo go one or two, depending on "Choose opponent move". That switch makes no difference while exploring, and isn't changed by it.
- **The game card,** at the top, has the moves that were really played. Click any of them to ask about it.
- **A line card** has the moves Stockfish expects. A "Why?" button opens the one for its move, showing the position just after that move.
- **Playing the next move of the card you're on** is the same as pressing forward. Any other move, or a pass, opens a new line card.

**The cards**

- **They replace the side panel's contents** while you explore. The suggested "what ifs" go there too, not under the board.
- **Branches aren't indented.** Each is labelled with where it started, such as "instead of 3... d6".
- **Clicking a card's title folds it.** ✕ removes it with its branches, and if the board was showing one of them, it goes back to where that card started. The results stay saved.
- **Your cards are kept** if you leave and come back, until you play on.
- **Captured pieces:** only those taken since the line began, once per card, updated as you step.
- **Keep the blue arrow** for the line's next move, and the switch that hides it. Drop typing in moves.

**Left out for now**

- **Searching ahead.** Searches are never interrupted, so one for a move you don't ask about would hold up the one you do.
- **Win/draw/loss chances.** They assume engine-level play, so they could mislead at Gabi's level.
- **Saying that a move only looks bad at greater depth.** That needs the results from every depth, and only the last is saved.

## Steps

### 1. Write a map of the code

About 20 lines in `CLAUDE.md`: "to get X, call Y in file Z", plus rules such as "scores are centipawns from White's view". Details stay in the comment at the top of each file. Without a map, building `explain.py` meant reading most of the app to find these few things:

- `Popularity().moves(board, bands)` in `position_index.py`: `{move: times played}`
- `white_score(score)` in `stockfish.py`: a Stockfish score in our format
- `rounded_delta(board, best, score)` and `score_text(score)` in `saved_scores.py`
- `MATE` and `MAX_CP` in `position_index.py`: how mates are stored

### 2. Save the lines

Worth doing early, since lines we don't save can only be recovered by searching again.

- `Check.run()` and `Listing.run()` in `stockfish.py` get the line as `info["pv"]`, but keep only its first move. Keep all of it in `progress`, next to the scores.
- A check gives two lines: one for the best move, one for yours. A top 8 gives eight.
- A check's result comes from the last depth that both searches reached, so save the lines from that depth.
- `LiveCache.add_analysis()` and `Analysis` in `saved_scores.py` need a field for them, such as `"lines": {move: [moves]}`. Entries already in `data/live_cache.jsonl` have none, and must still load.

### 3. Refactor what the feature needs

- **`static/board.js`:** arrows, square highlights, lining the overlay up with the board, and server requests. `explain.html` has copies, because the versions in `drill.js` depend on its global variables (`myColor()`, for example).
- **Shared move helpers:** `read_moves()` and the piece values are in `drill.py` too, as well as in `explain.py` and `move_words.py`.
- **`scores.py`:** rounding, deltas, mates and score text, now spread over `saved_scores.py`, `position_index.py` and `stockfish.py`. Useful, but the feature doesn't depend on it.
- **Don't copy the search queue from `explain.py`.** It only exists because `stockfish.py` drops the lines. After step 2, a branch is just a `Check`: it gives the delta, your move's line and the best move's line.

### 4. Look up saved lines

One function that returns the line for a position or move, or nothing if it needs a search. To watch for:

- **Verdicts from Lichess have no line.** The scores index leaves the continuations out (see `build_scores.py`), and older SF results have none either. So "Why?" often needs a search first, even for a move that's already judged.
- **A line also covers the position after its first move,** at about one depth less.
- **New searches go through `Judge`,** which decides what to search. You're waiting for them, so their urgency is `WAITED_FOR`. They can still wait up to 30 seconds behind a deeper search, since nothing is interrupted.
- **`look_at()` drops searches for positions that aren't on the board.** Exploring needs its own rule.

### 5. Build "Why?"

- **Nothing you do while exploring may reach `history.jsonl`.** Moves, take-backs and verdicts there count in the stats. `finish()` in `judging.py` records a check unless it has `shown_at`.
- The left and right arrow keys already mean Take back and Redo. While exploring, they should step through the line.
- Show the line as the search gets deeper, even though only the last one is saved.

Then delete `explain.py` and `static/explain.html`, but keep `move_words.py`.

## The experiment: `explain.py`

`uv run explain.py "e4 e5 Nf3 f6"`, then open http://localhost:5001. It explains the last move. The page is `static/explain.html`. It uses the `[stockfish]` settings, and saves nothing. It was tried in a headless browser, but has no tests.

- **Questions form a tree.** Each has the moves before it (`base`), the move asked about, its line (`steps`) and its `children`. This worked well, and can be reused.
- **Each question takes two searches,** side by side: the position after the move, for the line, and the one before it, for the best move. Positions already searched are remembered until it closes.
- **The line can change while you're reading it.** `takeLine()` keeps moves that are on the board or have branches, and offers the newer line as a button instead.
- **Redraw the cards only when something changed.** Otherwise a click can be lost while Stockfish is working.
- **A pass** is the move `0000`. It isn't allowed while in check. Give Stockfish the resulting position, not the list of moves (`board.copy(stack=False)`).

## What we learned

About Stockfish:

- **Each search returns one line and one score** for every move it was asked to list. It doesn't report the branches it rejected.
- **Nor does it have proper scores for those.** It stops looking at a move once one good reply shows that it's worse than the best so far. So "why not that move?" always needs another search.
- **The score is the same all along a line,** as far as that search can tell. It drifts if you search again from further along: White was 2.0 better after 2... f6, and about 2.3 after 3. Nxe5.
- **Lines get less reliable further along.** Three depth 20 searches after 2... f6 disagreed from Black's next move on. The page cuts lines off after 8 half-moves. Forced lines are more stable: after 3... fxe5, four searches gave the same one.
- **Its memory didn't clearly help with branches.** After 3. Nxe5, it searched 15.7 and 7.3 million positions with the memory, and 9.2 and 2.6 million without. That's only two runs each, on a line where every result varied a lot.
- **Branches can be slow.** In that test, most searches after 3... fxe5 or 4... g6 hit a 5-second limit, some before reaching depth 20.

About explaining moves:

- **The explanation is often in a branch.** 2... f6 looks as if it defends the pawn. The line never shows why Black can't take back on e5: you have to try 3... fxe5 (4. Qh5+), then 4... g6 (5. Qxe5+, which attacks the king and the rook).
- **Popular moves make good suggestions.** 66% of players at Gabi's level play 3... fxe5 there.
- **Counting pieces explains only part of it.** In the 2... f6 line the pieces end up even, though White is 2.0 better. We have no good way to explain that yet.
- **Not known yet:** which parts help Gabi most. Ask what made moves click while trying `explain.py`, and where they were still asking "but why?".

## Effect on `PLAN.md`

- **Item 2 (reuse a best move):** saving only the final line rules out saving scores at every depth. So when a best move is reused, either skip calling a move bad early, or measure new margins. If your move's search runs out of time before the saved depth, search for the best move too, since scores from different depths don't compare well.
- **Item 2 helps in more cases than it says:** also when you take back a move that SF checked and try another, or return to such a position in a later game.
- **Item 3 (threads test):** also log `hashfull`, which says how full Stockfish's memory is. If it fills up, a larger `hash_mb` may help.
