# chessbook

See `README.md` for goals, Lichess API behavior, and how to interpret scores.

## Code map (drill app)

Update this when you add or move something listed here. Details are in the comment at the top of each file. The README lists what each file is for, under "The drill app".

Read only what the task needs:

- Start from this map, search for the function, and read only that part of the file.
- Read a whole file only when restructuring it, or if it's short.
- In the README, search for the section instead of reading it all.
- To add a test, read the shared helpers and the tests for that area, not every test.

To get:

- **How often moves are played:** `Popularity().moves(board, bands)` in `position_index.py` gives `{move: times played}`. `Opponent.popular(board)` in `opponent.py` also asks Lichess's explorer when there are few games.
- **A move's delta, from saved scores only:** `SavedScores.settled_delta(board, move)` in `saved_scores.py`, or `shown_delta()` to accept rougher evidence. The app's `SavedScores` is `judge.saved`.
- **A move's delta, with a search if needed:** `Judge.verdict(board, move)` in `judging.py` for your moves, which also **records it in the history**. `Judge.their_delta()` is for the opponent's, and doesn't.
- **A position's score:** `SavedScores.position_score(board)`, or `Judge.line_score(board)` to search if needed.
- **The best moves:** `SavedScores.top_moves(board)`, or `Judge.list_top(board)` to search if needed.
- **Our own Stockfish's answer, not Lichess's:** `Judge.list_top(board, ask=True)` and `Judge.ask_their_delta(board, move)` search unless it's saved. `SavedScores.listed_by_stockfish(board)` and `from_stockfish(board, move)` say whether it is.
- **A new kind of search:** subclass `Search` in `stockfish.py`, and have `Judge` submit it. `Check` compares a move with the best, and `Listing` lists the best moves.
- **Saved Stockfish results:** `LiveCache.add_analysis()` and `.analyses()` in `saved_scores.py`. Each `Analysis` has `lines`, the moves Stockfish expects after each move it scored. Lichess's analyses and older ones of ours have none.
- **Conversions:** all in `scores.py`. `white_score(score)` turns a Stockfish score into ours, `rounded_delta(board, best, score)` compares two scores, and `score_text(score)` is for showing one.
- **A move in words:** `describe_move(board, move)` in `move_words.py`. `name_move()` there gives names such as `2... Nc6`.
- **A board from a list of moves:** `read_moves(moves)` in `move_tools.py`, where `0000` is a pass. Piece values and `piece_lead(board)` are there too.
- **A server route:** `create_app()` in `drill.py`. The page calls it with `request()` in `static/board.js`.
- **Drawing on the board:** `drawArrow()`, `tint()` and `clearOverlay()` in `static/board.js`, which `explain.html` uses too. It knows nothing about the game.
- **The page:** in `static/drill.js`, `refresh()` loads a position and gets the computer's reply, `play()` makes a move, and `draw()` redraws the panel and arrows.
- **Fakes for tests:** `World` in `tests/fakes.py` is the whole app with fake scores, games and Stockfish. The helpers that several test files use are there too, and the fixtures are in `tests/conftest.py`.
- **The tests for an area:** `test_judging.py`, `test_opponent.py`, `test_stats.py`, `test_moves.py`, `test_stockfish.py` and `test_page.py` (in a browser), all in `tests/`. `uv run tests/run_tests.py` runs them all, and `-k test_stats` after it runs one file.

Rules:

- Scores are centipawns from White's view. Deltas are centipawns for the player who moved, and never negative. Both become pawns only when sent to the page.
- Mates are stored as scores near 32,000 (`MATE`, `MAX_CP` and `encode_mate()` in `scores.py`). `lichess_api.py` has a different `MATE`, for the old book only.
- Positions are identified by `board.epd()`, and moves are sent and saved in computer notation (`e2e4`).
- Some functions, such as `line_score()`, `shown_delta()` and `their_delta()`, look at the moves before the position. Give them a board that has its moves, not one made from a FEN.
- Searches that take time are polled: the page asks again until the answer says it's done.
- Moves, "Show top moves" and "Ask Stockfish" clicks and verdicts in `history.jsonl` count in the stats, so add only what should.

## Running Python

- Always use `uv`. Plain `python3` doesn't have `chess` or the other dependencies installed.
- Scripts: `uv run fetch_evals.py`. Dependencies are declared in the `# /// script` block at the top of each script, so new scripts need their own block.
- One-off commands: `uv run --with chess python -c "..."` (add another `--with` for each extra package).
