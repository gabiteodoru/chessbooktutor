"""Tests for the page, in a browser."""

import json
import random

import chess
import pytest

from conftest import save_failure
from fakes import after, as_moves, play, stats
from stockfish import Check


def test_illegal_move_is_rejected(ui):
    ui.drag("e2", "e5")
    assert ui.moves() == []


@pytest.mark.parametrize("color, in_check, exposed", [
    ("black", "You're in check.", "That would leave your king in check."),
    ("white", "The opponent is in check.", "That would leave the opponent's king in check.")])
def test_refused_because_of_check(choosing, world, color, in_check, exposed):
    """Black is to move, as you or as the opponent whose moves you choose."""
    page = choosing.page

    def refuse(start, end, message):
        before = choosing.moves()
        choosing.drag(start, end)
        page.wait_for_function("t => refused === t", arg=message)
        assert page.locator("#turn .bad").all_inner_texts() == ([message] if message else [])
        page.wait_for_function("s => board.position()[s]", arg=start)
        assert choosing.moves() == before

    page.check(f"input[value={color}]")
    choosing.settle(0)
    choosing.play("e2e4", "e7e5", "g1f3", "g8f6", "f1c4", "f6e4", "d1e2", "d7d5", "f3e5",
                  "e4f6", "c4b5", "c7c6")
    assert page.locator("#overlay .check").count() == 0
    choosing.play("e5c6")  # discovered check from the queen
    assert page.locator("#overlay .check").count() == 1
    logged = len(world.events("move"))
    refuse("b7", "c6", in_check)
    # Picking up another piece clears it, and putting it back isn't a refused move.
    refuse("a7", "a7", "")
    refuse("b7", "c6", in_check)
    assert len(world.events("move")) == logged
    choosing.play("f8e7")
    assert page.locator("#turn .bad").count() == page.locator("#overlay .check").count() == 0
    choosing.play("a2a3")
    refuse("e7", "d6", exposed)  # pinned
    refuse("a8", "b6", "")  # rooks don't move like that


def test_only_the_side_to_move_can_be_dragged(choosing):
    drag = "([square, piece]) => onDragStart(square, piece)"
    assert choosing.page.evaluate(drag, ["a1", "wR"])  # though it has no legal moves
    assert not choosing.page.evaluate(drag, ["e7", "bP"])
    choosing.play("f2f3", "e7e5", "g2g4", "d8h4")
    assert not choosing.page.evaluate(drag, ["e1", "wK"])  # the game is over


def test_opponent_replies_and_it_is_logged(ui, world):
    ui.drag("e2", "e4")
    ui.settle(2)
    assert ui.moves() == ["e2e4", "e7e5"]
    ui.wait_text("#verdict", "1. e4: best move.")
    ui.wait_text("#score", "+0.2")
    ui.page.click("#prev")  # undoes the reply and your move
    ui.settle(0)
    ui.page.click("#next")
    ui.settle(2)
    assert [(e["move"], e["by"]) for e in world.events("move")] == [
        ("e2e4", "me"), ("e7e5", "popular")]
    assert world.events("takeback")[0]["moves"] == ""
    assert world.events("redo")[0]["moves"] == "e2e4 e7e5"


def test_opponent_plays_on_after_a_bad_move(ui, world):
    world.popularity.add("f2f3", {"e7e5": 200})
    ui.drag("f2", "f3")
    ui.settle(2)
    ui.wait_text("#verdict", "1. f3: 0.8 behind the best move.")
    assert ui.page.locator("#verdict.bad").count() == 1  # red


def test_live_progress_then_late_verdict(ui, world):
    world.popularity.add("e2e4", {"c7c6": 200})
    world.popularity.add("e2e4 c7c6 a2a3", {"d7d5": 200})
    world.popularity.add("e2e4 c7c6 a2a3 d7d5 e4d5", {"c6d5": 200})
    best = chess.Move.from_uci("d2d4")
    ui.drag("e2", "e4")
    ui.settle(2)
    ui.drag("a2", "a3")
    ui.settle(4)
    ui.wait_text("#verdict", "Checking 2. a3")
    world.stockfish.progress(depth=9, best=best, best_score=30, score=5, delta=25, bad=False)
    ui.wait_text("#search", "Depth 9: +0.1, 0.3 behind the best move")
    world.scores.add("e2e4 c7c6 a2a3 d7d5", 40, {"e4d5": 0})
    world.scores.add("e2e4 c7c6 a2a3 d7d5 e4d5 c6d5", 40, {"d2d4": 0})
    ui.drag("e4", "d5")  # play on before it's finished
    ui.settle(6)
    ui.wait_text("#verdict", "3. exd5: best move.")
    world.stockfish.finish(depth=20, best=best, best_score=30, score=-90, delta=120, bad=True)
    ui.wait_text("#late", "2. a3: 1.2 behind the best move.")
    ui.page.click("#late button")
    ui.settle(2)
    assert ui.moves() == ["e2e4", "c7c6"]


def test_bad_move_is_flagged_early_and_not_repeated(choosing, world):
    choosing.play("e2e4", "c7c6", "a2a3")
    best = chess.Move.from_uci("d2d4")
    world.stockfish.progress(depth=12, best=best, best_score=30, score=-100, delta=130, bad=True)
    choosing.wait_text("#verdict", "2. a3: 1.3 behind the best move so far.")
    assert choosing.page.locator("#verdict.bad").count() == 1
    choosing.play("d7d5", "e4d5")
    choosing.wait_text("#verdict", "Checking 3. exd5")
    assert choosing.page.locator("#late button").count() == 0


def test_stockfish_failure_is_reported(choosing, world):
    choosing.play("e2e4", "a7a6", "d2d4")
    world.stockfish.finish(error="crashed")
    choosing.wait_text("#verdict", "Couldn't check 2. d4.")


@pytest.mark.parametrize("depth", [20, 15])  # 15 is what it reached when time ran out
def test_stockfish_picks_when_nothing_is_saved_and_its_scores_are_kept(ui, world, depth):
    world.config["opponent"]["popular_share"] = 0
    ui.drag("a2", "a3")
    world.stockfish.wait_for_listing()
    # One move is a tenth behind the best, and the other is bad.
    random.seed(1)
    world.stockfish.finish(depth=depth, scores=as_moves({"g8f6": 10, "e7e5": 20, "a7a6": 90}))
    ui.settle(2)
    reply = ui.moves()[1]
    ui.wait_text("#last-move", {"g8f6": "1... Nf6: 0, too few games",
                                "e7e5": "1... e5: -0.1, too few games"}[reply])
    assert world.events("move")[-1]["by"] == "stockfish"


def test_opponent_without_moves_reports_it_and_lets_you_move(ui, world):
    ui.drag("a2", "a3")
    world.stockfish.wait_for_listing()
    world.stockfish.finish(error="crashed")
    ui.wait_text("#turn", "Stockfish isn't working")
    ui.play("e7e5")
    assert ui.moves() == ["a2a3", "e7e5"]


def test_show_top_moves(ui, world):
    ui.page.click("#top")
    ui.page.wait_for_function("best?.done")
    texts = ui.page.locator("#overlay .label text").all_text_contents()
    assert texts == ["0", "0", "0", "-0.3", "-0.8"]
    assert len(world.events("help")) == 1
    line = ui.page.locator("#overlay .arrow line").first
    assert line.get_attribute("y1") == "6.5"
    # The overlay has to sit exactly on the squares.
    square = ui.page.locator("#board .square-a8").bounding_box()
    overlay = ui.page.locator("#overlay").bounding_box()
    assert abs(square["x"] - overlay["x"]) < 1 and abs(square["y"] - overlay["y"]) < 1
    assert abs(square["width"] * 8 - overlay["width"]) < 1
    ui.drag("e2", "e4")
    ui.settle(2)
    assert ui.page.locator("#overlay .label").count() == 0


def test_show_top_moves_with_stockfish(ui, world):
    ui.page.check("#choose")
    ui.play("e2e4", "a7a6")
    ui.page.click("#top")
    ui.wait_text("#turn", "Looking for top moves")
    ui.page.wait_for_timeout(200)
    world.stockfish.finish(depth=20, scores=as_moves({"d2d4": 60, "g1f3": 50, "a2a3": 10}))
    ui.page.wait_for_function("best?.done")
    assert ui.page.locator("#overlay .label").count() == 3


def test_captured_pieces(choosing):
    page = choosing.page
    before = page.locator("#board").bounding_box()
    choosing.play("e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5g2", "f1g2", "c7c5", "g2b7")
    mine, theirs = page.locator("#my-captures"), page.locator("#their-captures")

    def shown(box):
        return box.locator("img").evaluate_all("all => all.map(i => i.alt)"), box.inner_text()

    assert shown(mine) == (["bQ", "bP"], "×2\n+9")
    assert shown(theirs) == (["wP"], "×2")
    assert page.locator("#board").bounding_box() == before
    # Yours end at the bottom of the board, even though the panel is taller.
    box = mine.bounding_box()
    assert abs(box["y"] + box["height"] - before["y"] - before["height"]) < 1
    page.click("#prev")
    choosing.settle(8)
    assert shown(mine) == (["bQ", "bP"], "+8")
    page.click("#new")
    choosing.settle(0)
    assert shown(mine) == shown(theirs) == ([], "")


def test_arrow_colors(ui):
    colors = ui.page.evaluate("[0, 0.1, 0.2, 0.3, 0.4, 0.7, 1, 3, null].map(deltaColor)")
    assert colors[:4] == ui.page.evaluate("GREENS")
    assert colors[4:] == ["hsl(20 100% 46%)", "hsl(10 100% 44%)", "hsl(0 100% 42%)",
                          "hsl(0 100% 42%)", "#6b7280"]


def test_drawing_on_the_board_from_either_side(ui):
    """The parts of board.js that don't depend on the game."""
    def draw(side):
        return ui.page.evaluate("""side => {
            board.orientation(side);
            clearOverlay();
            drawArrow("e2", "e4", { label: "a", color: "red" });
            drawArrow("d2", "e4", { label: "b" }); // would cover the first label
            drawArrow("g1", "f3", { name: "plain" });
            tint("a1", "last");
            const all = (selector) => [...$id("overlay").querySelectorAll(selector)];
            const at = (element, ...names) => names.map((name) => Number(element.getAttribute(name)));
            return {
                starts: all("line").map((line) => at(line, "x1", "y1")),
                corner: at(all(".last")[0], "x", "y"),
                order: all("g").map((group) => group.getAttribute("class")),
                labels: all("text").map((text) => at(text, "x", "y")),
            };
        }""", side)

    white, black = draw("white"), draw("black")
    assert white["starts"] == [[4.5, 6.5], [3.5, 6.5], [6.5, 7.5]]
    assert black["starts"] == [[3.5, 1.5], [4.5, 1.5], [1.5, 0.5]]
    assert (white["corner"], black["corner"]) == ([0, 7], [7, 0])
    for drawn in (white, black):
        # Labels stay on top of every arrow, and don't cover each other.
        assert drawn["order"] == ["arrow", "arrow", "plain", "label", "label"]
        (x1, y1), (x2, y2) = drawn["labels"]
        assert abs(x1 - x2) >= 0.74 or abs(y1 - y2) >= 0.38


def test_opponent_deltas_as_white(world):
    world.popularity.add("", {"e2e4": 100, "f2f3": 60, "h2h4": 50, "a2a4": 40})
    # Neither is in the list of White's moves. h4 is good by its own score.
    world.scores.add("h2h4", 40, {"e7e5": 10})
    found = world.app.test_client().post("/api/options", json={"moves": []}).get_json()
    deltas = {option["uci"]: option["delta"] for option in found}
    assert deltas == {"e2e4": 0, "d2d4": 0, "g1f3": 0, "h2h4": 0.1, "b1c3": 0.3,
                      "f2f3": 0.8, "a2a4": None}
    assert found[-1]["uci"] == "a2a4"


def test_choose_opponent_move(choosing, world):
    world.popularity.add("e2e4", {"e7e5": 150, "b8c6": 50})
    choosing.play("e2e4")
    choosing.page.wait_for_function("options.length > 0")
    texts = choosing.page.locator("#options button").all_text_contents()
    assert texts == ["e5 0 · 75%", "c5 -0.1 · 0%", "Nc6 ? · 25%"]
    labels = choosing.page.locator("#overlay .label text").all_text_contents()
    assert labels == ["0", "-0.1", "?"]
    choosing.page.locator("#overlay .label").first.click()
    choosing.settle(2)
    assert choosing.moves() == ["e2e4", "e7e5"]
    assert world.events("move")[-1]["by"] == "chosen"


def test_stockfish_scores_a_position_without_a_score(choosing, world):
    choosing.play("a2a3")
    choosing.wait_text("#depth", "Waiting for Stockfish")
    choosing.page.wait_for_timeout(200)
    # Only the check of a3, which finds the score too.
    assert [type(search).__name__ for search, _ in world.stockfish.searches] == ["Check"]
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e2e4"), best_score=20, score=10,
                           delta=10, bad=False)
    choosing.wait_text("#score", "+0.1")
    choosing.play("h7h6")
    choosing.page.wait_for_function("scoring")
    choosing.page.wait_for_timeout(200)
    world.stockfish.progress(depth=9, scores=as_moves({"e2e4": 60}))
    choosing.wait_text("#depth", "depth 9")
    assert choosing.page.text_content("#score") == "+0.6"
    world.stockfish.finish(depth=20, scores=as_moves({"e2e4": 50}))
    choosing.page.wait_for_function("!scoring")
    assert choosing.page.text_content("#score") == "+0.5"
    assert not world.stockfish.searches
    world.build()  # as after a restart
    assert world.judge.saved.position_score(after("a2a3", "h7h6")) == (50, 20)


def test_opponents_last_move_is_described(choosing, world):
    world.popularity.add("e2e4", {"e7e5": 150, "c7c5": 50})
    choosing.play("e2e4")
    assert choosing.page.text_content("#last-move") == ""
    choosing.play("c7c5")
    choosing.wait_text("#last-move", "1... c5: -0.1 Ask, played 25% of the time")
    choosing.play("a2a3", "a7a6")  # nothing is known about this one
    choosing.wait_text("#last-move", "2... a6: checking…, too few games")
    # The score after your move, from checking it, and the one after theirs are enough.
    world.stockfish.started = [search for search, _ in world.stockfish.searches]
    while world.stockfish.searches:
        search, _ = world.stockfish.searches[-1]
        if isinstance(search, Check):
            world.stockfish.finish(depth=20, best=chess.Move.from_uci("g1f3"), best_score=30,
                                   score=10, delta=20, bad=False)
        else:
            world.stockfish.finish(depth=20, scores=as_moves({"g1f3": 50}))
        choosing.page.wait_for_timeout(300)
    choosing.wait_text("#last-move", "2... a6: -0.4 Ask, too few games")
    assert [e["move"] for e in world.events("verdict")] == ["e2e4", "a2a3"]  # only yours


def test_asking_about_the_opponents_last_move(choosing, world):
    choosing.play("e2e4", "c7c5")
    choosing.wait_text("#last-move", "1... c5: -0.1 Ask")
    button = choosing.page.locator("#last-move button")
    button.click()
    choosing.wait_text("#last-move", "checking…")
    assert button.count() == 0
    world.stockfish.finish(error="crashed")
    choosing.wait_text("#turn", "Stockfish failed: crashed")
    choosing.wait_text("#last-move", "-0.1 Ask")
    button.click()
    choosing.wait_text("#last-move", "checking…")
    best = {"best": chess.Move.from_uci("e7e5"), "best_score": 20, "bad": False}
    world.stockfish.progress(depth=9, score=60, delta=40, **best)
    choosing.wait_text("#last-move", "-0.4 so far")
    world.stockfish.finish(depth=20, score=50, delta=30, **best)
    choosing.wait_text("#last-move", "1... c5: -0.3, ")
    assert button.count() == 0
    assert [e["move"] for e in world.events("verdict")] == ["e2e4"]


EIGHT = ("e7e5", "c7c5", "e7e6", "c7c6", "d7d5", "g8f6", "d7d6", "g7g6")


def test_asking_for_your_top_moves(ui, world):
    first = ("e2e4", "d2d4", "g1f3", "b1c3", "c2c4", "g2g3", "b2b3", "a2a3")
    ui.page.click("#top")  # Lichess's list is enough for this
    ui.page.wait_for_function("best?.done")
    assert not world.stockfish.searches
    ui.page.click("#ask")
    ui.wait_text("#turn", "Looking for top moves")
    assert ui.page.is_disabled("#ask")
    world.stockfish.wait_for_listing()
    world.stockfish.progress(depth=9, scores=as_moves({uci: 0 for uci in first}))
    ui.wait_text("#turn", "depth 9")
    assert ui.page.locator("#overlay .label text").all_text_contents() == ["0"] * 8
    world.stockfish.finish(
        depth=20, scores=as_moves({uci: 20 - 10 * i for i, uci in enumerate(first)}))
    ui.page.wait_for_function("best.done")
    assert ui.page.locator("#overlay .label text").all_text_contents() == [
        "0", "-0.1", "-0.2", "-0.3", "-0.4", "-0.5", "-0.6", "-0.7"]
    assert ui.page.is_disabled("#ask")  # nothing left to ask
    assert len(world.events("help")) == 2


def test_asking_when_you_choose_the_opponents_move(choosing, world):
    world.popularity.add("e2e4", {"e7e5": 150, "b8c6": 50, "a7a6": 20})
    choosing.play("e2e4")
    choosing.page.wait_for_function("options.length > 0")
    page, buttons = choosing.page, choosing.page.locator("#options button")
    page.click("#ask")
    world.stockfish.wait_for_listing()
    world.stockfish.progress(depth=9, scores=as_moves({"e7e5": 0, "c7c5": 20}))
    choosing.wait_text("#turn", "Asking Stockfish, depth 9")
    choosing.wait_text("#options", "c5 -0.2")
    world.stockfish.finish(
        depth=20, scores=as_moves({uci: 20 + 10 * i for i, uci in enumerate(EIGHT)}))
    page.wait_for_function("best.done")
    texts = buttons.all_text_contents()
    assert "c5 -0.1 · 0%" in texts and "e6 -0.2 · 0%" in texts  # e6 is new
    assert "Nc6 ? · 23%" in texts  # not among the best 8, so it stays as it was
    assert page.is_disabled("#ask")
    assert not world.stockfish.searches and not world.events("help")


def test_new_game_turns_green_at_n_and_settings_are_kept(ui, world):
    ready = ui.page.locator("#new.ready")
    for _ in range(3):
        ui.page.click("#n-down")
    assert ui.page.is_disabled("#n-down")
    assert ready.count() == 0
    ui.drag("e2", "e4")
    ui.settle(2)
    assert ready.count() == 1
    ui.page.click("#new")
    ui.settle(0)
    assert ready.count() == 0
    ui.page.check("input[value=black]")
    ui.page.check("#choose")
    ui.page.wait_for_load_state("networkidle")
    assert json.loads((world.folder / "settings.json").read_text()) == {
        "color": "black", "choose": True, "n": 1}
    ui.page.reload()
    ui.settle(0)
    assert ui.page.text_content("#n") == "1"
    assert ui.page.is_checked("#choose") and ui.page.is_checked("input[value=black]")


def test_stats_window(ui, world):
    play(world, "a", "e2e4 e7e5 b1c3")
    play(world, "b", "f2f3")
    stats(world)  # judges them
    ui.page.click("#stats")
    ui.wait_text("#stats-body", "2 lines played")
    rows = ui.page.locator("#stats-body table").first.locator("tr")
    assert rows.nth(1).locator("td").all_text_contents() == [
        "1", "0.40", "0.10", "0.40", "2", "1", "0", "0"]
    assert rows.nth(2).locator("td").all_text_contents() == [
        "2", "0.50", "0.40", "0.10", "1", "0", "0", "0"]
    ui.page.click("#stats-close")
    ui.page.click("#stats")  # opens again
    ui.page.select_option("#stats-color", "black")
    ui.wait_text("#stats-body", "0 lines played")


def test_takeback_goes_one_move_when_choosing(choosing):
    choosing.play("h2h4", "e7e5")
    for button, ply in [("#prev", 1), ("#prev", 0), ("#next", 1), ("#next", 2)]:
        choosing.page.click(button)
        choosing.settle(ply)
    assert choosing.moves() == ["h2h4", "e7e5"]


def test_input_is_ignored_until_the_computer_replies(ui):
    ui.page.evaluate("replyDelay = 300")
    ui.drag("e2", "e4")
    ui.page.wait_for_function("ply === 1 && position !== null")
    assert ui.page.is_enabled("#prev")
    ui.page.keyboard.press("ArrowLeft")
    ui.drag("h7", "h5")
    assert ui.moves() == ["e2e4"]
    ui.settle(2)


def test_redo_without_a_reply_lets_the_computer_move(choosing):
    choosing.play("e2e4")
    choosing.page.click("#prev")
    choosing.settle(0)
    choosing.page.uncheck("#choose")
    choosing.settle(0)
    choosing.page.click("#next")
    choosing.settle(2)


def test_opponent_opens_when_you_play_black(ui, world):
    world.popularity.add("", {"e2e4": 200})
    ui.page.check("input[value=black]")
    ui.settle(1)
    assert ui.page.is_disabled("#prev")


def test_arrow_keys_step_even_after_clicking_a_color(choosing):
    choosing.play("e2e4")
    choosing.page.click("input[value=white]")  # already selected, but now has focus
    choosing.page.keyboard.press("ArrowLeft")
    choosing.settle(0)
    assert choosing.page.is_checked("input[value=white]")
    choosing.page.keyboard.press("ArrowRight")
    choosing.settle(1)


def test_copy_moves(choosing):
    ui = choosing
    assert ui.page.is_disabled("#copy")
    ui.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    ui.play("e2e4", "e7e5", "g1f3", "g8f6", "f3e5")
    ui.page.click("#copy")
    ui.page.wait_for_function("document.getElementById('copy').textContent === 'Copied'")
    read = "navigator.clipboard.readText()"
    assert ui.page.evaluate(read) == "1. e4 e5 2. Nf3 Nf6 3. Nxe5"
    ui.page.click("#prev")  # taken-back moves aren't copied
    ui.settle(4)
    ui.page.evaluate("copyMoves()")  # like a click, but waits until it's done
    assert ui.page.evaluate(read) == "1. e4 e5 2. Nf3 Nf6"


def test_castling_moves_the_rook(choosing):
    choosing.play("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5", "e1g1")
    choosing.page.wait_for_function(
        "board.position().f1 === 'wR' && board.position().g1 === 'wK'")


def test_game_over(choosing):
    choosing.play("f2f3", "e7e5", "g2g4", "d8h4")
    choosing.wait_text("#turn", "Game over: checkmate.")
    assert choosing.page.text_content("#score") == "0-1"


def test_what_a_failure_saves(choosing, tmp_path, request):
    choosing.play("e2e4")
    choosing.drag("e7", "e3")  # a missed drag
    path = save_failure(tmp_path, request.node, choosing.page, choosing.log, ["an error"])
    saved = path.read_text()
    for part in ('moves: ["e2e4"]\nply: 1\nposition: {', "\nan error\n", "1. e4: best move.",
                 'sent /api/position {"moves":["e2e4"]}', "answered /api/position"):
        assert part in saved
    assert path.with_suffix(".png").stat().st_size > 0
