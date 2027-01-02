# Bug: drags that do nothing, and a piece that's visible twice

Written on 2 January 2027. Two problems on the drill app's board. They may share a cause: chessboard.js animations that overlap with something else. **Neither is fixed, and neither cause is proven.** Delete this file, and the link to it in `PLAN.md`, when both are settled.

1. **Ignored drags:** now and then, a drag in the browser tests has no effect, and the test times out.
2. **Double piece:** Gabi sometimes sees the opponent's piece appear on its destination just as its animation starts, so it's briefly on screen twice.

Each statement below is marked as observed, read in the code, or a guess. An earlier guess was written down as fact and turned out to be incomplete, so keep them apart.

## 1. Ignored drags

### Observed

- `test_refused_because_of_check` in `tests/test_page.py` failed in **4 of 50 runs** (each run has a Black and a White version). It also failed once in a full test run, before the "Ask Stockfish" work, so that didn't cause it.
- In all 5 failures, the page had loaded the position normally, reported no errors, and sent no request for the new move. Nothing was wrong on the server: it answered the position about 10 ms after the last move was logged.
- The 5 failures, by the time in their file names in `tests/failures/` (git-ignored, so they may be gone):
  - `014153`, Black, after 13 moves: the second b7-c6 (illegal), right after a7 was picked up and put back. **b7 highlighted.**
  - `021540`, White, after 13 moves: the same drag. **b7 highlighted.**
  - `021409`, Black, after 15 moves: e7-d6 (illegal), right after the ordinary move a2-a3. **e7 highlighted.**
  - `021611` and `021641`, both White, after 9 moves: the ordinary move e4-f6, right after f3-e5. **Nothing highlighted.**
- In the screenshots, the piece is back on its starting square each time. They're taken about 2 seconds later, when the test gives up.
- A separate script made **316 drags without a failure**: b7-c6 and a7-a7 in turn, in one page, from the same position (see [The script](#the-script)).
- `test_copy_moves` and `test_live_progress_then_late_verdict` have each timed out once too. Whether that was the same problem is unknown.

### How chessboard.js handles a drag (read in the code)

From `static/chessboard-1.0.0.min.js`. The one-letter names are the minified ones.

- **Press** (`D`, then `I`): bound to the squares of the board. It calls `onDragStart`, sets "dragging" (`l`) to true, highlights the starting square, hides the piece there, and shows the **floating piece** (`a`) under the mouse.
- **There is only one floating piece,** a single image on top of the page, used for every drag and for sliding back or settling.
- **Move** (`M`): the floating piece follows the mouse, but at most once every 20 ms, so it can lag behind.
- **Release** (`L`, then `N`): bound to the window. It does nothing unless "dragging" is true. Otherwise it calls `onDrop`, removes the highlights, sets "dragging" to false, and animates the floating piece: 60 ms to slide back (snapback), or 30 ms to settle on the new square (snap).
- **When that animation ends,** it redraws every piece on the board (`T`) and hides the floating piece, even if a new drag has started by then.

### What that suggests (guesses)

There seem to be two kinds of failure:

- **Highlighted (3 of 5): the press registered, but the release didn't.** The highlight is added on a press and removed on a release, so the release handler never ran.
  - The piece is visible on its starting square, though a press hides it. So something redrew the board after the press. The end of the previous animation would do that.
  - **Not explained:** why the release was then ignored. Redrawing doesn't change "dragging". One idea to check: the redraw removes the image that was pressed, and the browser then starts its own image drag or loses the release.
- **Not highlighted (2 of 5): the press probably never reached the square.**
  - Likely reason: the floating piece was in the way. It's on top of the page and not inside the board, so a press on it doesn't reach the square below.
  - The geometry fits. On the way from f3 to e5, two thirds along, the floating piece covers the center of e4, which is where the next drag starts. If it lagged there and was still settling, it would take the press. Both failures were at exactly this point.

**Why the script may have missed it:** it started each drag almost at once, and always between the same squares. The test does several checks between drags, so its next press may come just as the animation ends (30 or 60 ms). The timing between drags probably matters, and the script didn't vary it.

### Next steps

1. **Vary the delay in the script,** from 0 to 100 ms between drags. If failures cluster around 30 or 60 ms, overlapping animations are the cause. Also try f3-e5 followed by e4-f6.
2. **Record mouse events in the failure files.** In `tests/conftest.py`, log them from the page's start (`page.add_init_script`), and have `save_failure()` write the last 30 or so. For each event: time, type (`mousedown`, `mousemove`, `mouseup`, `dragstart`, `dragend`), what it hit, and whether it was prevented. Also log calls to `onDragStart` and `onDrop`. Then, in the next failure:
   - No `mousedown`, or one that hit the floating piece: the "in the way" guess is right.
   - `dragstart`, and no `mouseup`: the browser took over the drag.
   - `mouseup` but no `onDrop`: the library ignored it.
   - `onDragStart` was called and returned false: the cause is in `drill.js`, not in the library.
3. **Fix it,** once the cause is known. Ideas:
   - **Ignore the mouse on the floating piece** (`pointer-events: none`), for the "in the way" kind. Small, and it helps real players too. Check that releasing still works, which it should, since that's bound to the window.
   - **End the previous animation when a new drag starts:** jQuery's `.finish()` on the floating piece in `onDragStart`. Its end handler then runs at once, before the press hides the piece. Check what that redraw does to the image being pressed.
   - **Make the animations instant** (`snapSpeed` and `snapbackSpeed`). Simple, but check that the library accepts 0, and how it looks.
   - **Wait in the tests only:** before each drag in `Page.drag()`, wait until `$(":animated").length === 0`. This hides the problem, and a fast player could still run into it, so use it only if the app can't be fixed.
4. **Confirm the fix** with the same 50 runs. At 4 failures in 50, no failures in 50 runs would happen by luck only about 1-2% of the time.

### Commands

The flaky test 50 times. Close the drill app first. It takes several minutes, and prints only a count of passes and failures at the end:

```bash
cd /home/gabi/chessbook && for i in $(seq 50); do uv run tests/run_tests.py -k test_refused_because_of_check 2>&1 | tail -1; done | sort | cut -d' ' -f1-4 | uniq -c
```

Before the fix, this gave 46 passes and 4 failures. Read the files in `tests/failures/` before running it again.

### The script

It ran as below, except that it had no `DELAYS`: that part is new and untested. Save it outside the project and run it with:

```bash
uv run --with chess --with flask --with numpy --with requests --with python-dotenv --with pytest --with playwright python stress.py
```

```python
import sys, tempfile, threading, time
from pathlib import Path
R = Path("/home/gabi/chessbook"); sys.path[:0] = [str(R), str(R / "tests")]
import logging; logging.getLogger("werkzeug").setLevel(logging.ERROR)
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from fakes import World
from conftest import Page

DELAYS = range(0, 101, 5)  # ms to wait before each drag
LOG = """() => { window.ev = [];
 for (const t of ['mousedown','mouseup','mousemove','dragstart','drag','dragend','pointercancel'])
  window.addEventListener(t, e => ev.push([Math.round(performance.now()), t,
    e.target.className?.baseVal ?? e.target.className ?? '',
    e.target.parentNode?.dataset?.square ?? '', e.buttons, e.defaultPrevented]), true);
}"""
MOVES = "e2e4 e7e5 g1f3 g8f6 f1c4 f6e4 d1e2 d7d5 f3e5 e4f6 c4b5 c7c6 e5c6"

with tempfile.TemporaryDirectory() as d, sync_playwright() as p:
    world = World(Path(d))
    server = make_server("127.0.0.1", 0, world.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = p.chromium.launch().new_page()
    page.set_default_timeout(1000)
    page.goto(f"http://127.0.0.1:{server.server_port}")
    ui = Page(page)
    ui.settle(0)
    page.check("#choose")
    ui.settle(0)
    page.evaluate("m => { moves = m.split(' '); ply = 13; refresh(); }", MOVES)
    ui.settle(13)
    page.evaluate(LOG)
    drags = fails = 0
    end = time.time() + 25
    while time.time() < end and fails < 4:
        delay = DELAYS[drags // 2 % len(DELAYS)]
        for a, b, want in (("b7", "c6", "The opponent is in check."), ("a7", "a7", "")):
            page.evaluate("ev.length = 0")
            time.sleep(delay / 1000)
            ui.drag(a, b)
            drags += 1
            try:
                page.wait_for_function("t => refused === t", arg=want)
            except Exception:
                fails += 1
                print("FAILED", a, b, "after", drags, "drags, delay", delay, "ms", flush=True)
                for event in page.evaluate("ev"):
                    print("  ", event, flush=True)
                page.mouse.up()
                page.evaluate("refused = ''")
                time.sleep(0.3)
    print(drags, "drags,", fails, "failed")
    server.shutdown()
```

## 2. The double piece

### Observed

- Gabi has sometimes seen it in the real app. It hasn't been reproduced in a test.

### Likely cause

Read in the code:

- `board.position()` updates the library's own position at once, then slides a copy of the piece across for 200 ms.
- **The end of any animation redraws every piece in the latest position.** That includes your own piece settling after a drop (30 ms).
- With `reply_delay_ms = 0`, the computer's move is played as soon as the server answers.

A guess, though it fits well:

1. You drop a piece, and it starts settling.
2. The reply arrives within 30 ms, and the opponent's piece starts sliding.
3. Your piece finishes settling, so the board is redrawn with the opponent's piece already on its destination.
4. The sliding copy is still moving, so you see both until it arrives.

It would happen only sometimes because the reply has to arrive in those 30 ms.

### Next steps

1. **Reproduce it in a test.** Play a move by dragging, with an instant reply, and count the visible images of the opponent's piece in every frame. Make the settling slower (`snapSpeed: 300`) so it happens every time.
2. **Fix it.** Ideas:
   - **Wait until your piece has settled** before drawing the opponent's move, using `onSnapEnd`. It costs at most about 30 ms. Moves played by clicking an arrow or a button have no settling, so those mustn't wait.
   - **Make settling instant,** as in the ideas above. That might fix both problems at once.
3. **Check other overlaps:** pressing Take back or Redo quickly starts a new 200 ms animation during the last one, which could show the same thing.

## Where things are

- `static/board.js`: `createBoard()`, which passes options to chessboard.js. `explain.html` uses it too.
- `static/drill.js`: `onDragStart()`, `onDrop()`, `refresh()` (which calls `board.position()`), and `onSnapEnd` in `start()`
- `tests/conftest.py`: `Page.drag()` (press, move in 3 steps, release), `Page.settle()` and `save_failure()`
- `static/chessboard-1.0.0.min.js`: the library, which is minified. Prefer fixing this from our side to editing it.
