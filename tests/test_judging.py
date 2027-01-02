"""Tests for verdicts, which saved scores to trust, and what to ask Stockfish."""

import json

import chess
import pytest
from chess.engine import Cp, Mate, PovScore

from fakes import after, as_moves, play, verdict
from scores import score_text, white_score
from stockfish import Check


@pytest.mark.parametrize("uci, level, delta", [
    ("e2e4", "good", 0), ("b1c3", "good", 0.3), ("f2f3", "bad", 0.8)])
def test_saved_scores_settle_it(world, uci, level, delta):
    found = verdict(world, "", uci)
    assert (found["state"], found["level"], found["delta"]) == ("done", level, delta)
    assert not world.stockfish.searches


def test_delta_is_from_the_movers_side(world):
    assert verdict(world, "e2e4", "a7a6")["delta"] == 0.6


@pytest.mark.parametrize("score, delta, level", [(-150, 170, "bad"), (10, 10, "good")])
def test_unlisted_move_is_not_called_bad_until_stockfish_says_so(world, score, delta, level):
    found = verdict(world, "", "h2h4")
    assert (found["state"], found["level"], found["delta"]) == ("checking", None, None)
    result = {"best": chess.Move.from_uci("e2e4"), "best_score": 20, "score": score, "delta": delta}
    world.stockfish.progress(depth=8, bad=False, **result)
    found = verdict(world, "", "h2h4")  # updates live
    assert (found["level"], found["depth"], found["delta"]) == (None, 8, delta / 100)
    world.stockfish.finish(depth=20, bad=level == "bad", **result)
    found = verdict(world, "", "h2h4")
    assert (found["state"], found["level"], found["delta"]) == ("done", level, delta / 100)
    # The arrows agree with the verdict.
    top = {move.uci(): delta for move, delta in world.judge.list_top(chess.Board())[0].items()}
    assert top.get("h2h4") == (delta if level == "good" else None)
    assert top["f2f3"] == 80  # bad, but listed


def test_old_guesses_are_checked_again(world):
    play(world, "a", "h2h4")
    world.history.add_verdict({"position": chess.Board().epd(), "move": "h2h4", "loss": 80,
                               "at_least": True, "depth": 20, "source": "Lichess"})
    world.build()  # as after a restart
    assert world.history.unjudged() == [(chess.Board().epd(), "h2h4")]
    assert verdict(world, "", "h2h4")["state"] == "checking"


@pytest.mark.parametrize("delta, level", [(34, "good"), (35, "bad")])
def test_stockfish_settles_the_rest_and_it_is_kept(world, delta, level):
    assert verdict(world, "a2a3", "a7a5")["state"] == "checking"
    assert verdict(world, "a2a3", "a7a5")["state"] == "checking"
    assert len(world.stockfish.searches) == 1
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=delta, delta=delta, bad=False)
    world.build()  # as after a restart
    found = verdict(world, "a2a3", "a7a5")
    assert (found["state"], found["level"]) == ("done", level)
    # A good move joins the opponent's pool.
    pool = [m.uci() for m in world.judge.saved.good_moves(after("a2a3"))]
    assert ("a7a5" in pool) == (level == "good")


@pytest.mark.parametrize("score, state", [(10, "done"), (35, "checking"), (60, "done")])
def test_close_call_between_two_analyses_goes_to_stockfish(world, score, state):
    world.scores.add("a2a3", 40, {"e7e5": 0})
    world.scores.add("a2a3 a7a5", 40, {"e2e4": score})
    assert verdict(world, "a2a3", "a7a5")["state"] == state


def test_shallow_scores_are_not_trusted(world):
    world.scores.add("a2a3", 12, {"e7e5": 0, "a7a5": 90})
    assert verdict(world, "a2a3", "a7a5")["level"] is None


def top_after_a3(world):
    moves, done, *_ = world.judge.list_top(after("a2a3"))
    return {move.uci(): delta for move, delta in moves.items()}, done


@pytest.mark.parametrize("depth", [20, 15])  # 15 is what it reached when time ran out
def test_top_moves_match_verdicts_once_the_search_is_done(world, depth):
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 10})  # too short to be complete
    assert top_after_a3(world) == ({"e7e5": 0, "d7d5": 10}, False)
    # Falling far behind at one depth doesn't remove a move.
    world.stockfish.progress(depth=9, scores=as_moves({"e7e5": 0, "d7d5": 50, "g8f6": 90}))
    assert top_after_a3(world) == ({"e7e5": 0, "d7d5": 50, "g8f6": 90}, False)
    # Stockfish scores everything higher, which isn't a disagreement.
    world.stockfish.finish(depth=depth, scores=as_moves({"d7d5": 40, "e7e5": 50, "g8f6": 60}))
    # Its deltas count, even though the saved ones claim to be deeper.
    assert top_after_a3(world) == ({"d7d5": 0, "e7e5": 10, "g8f6": 20}, True)
    assert not world.stockfish.searches
    assert verdict(world, "a2a3", "e7e5")["delta"] == 0.1


def test_listing_that_disagrees_is_settled_by_a_deeper_search(world):
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 10})
    assert verdict(world, "a2a3", "d7d5")["delta"] == 0.1
    top_after_a3(world)
    world.stockfish.finish(depth=20, scores=as_moves({"e7e5": 0, "g8f6": 10, "d7d5": 50}))
    assert world.stockfish.searches[-1][0].deeper
    world.stockfish.progress(depth=2, scores=as_moves({"g8f6": 0, "h7h6": 10, "a7a6": 20}))
    # Still the first search's moves.
    assert top_after_a3(world) == ({"e7e5": 0, "g8f6": 10, "d7d5": 50}, False)
    # Only the best move and the disputed one are searched again.
    assert set(world.stockfish.searches[-1][0].only) == set(as_moves({"e7e5": 0, "d7d5": 0}))
    world.stockfish.finish(depth=25, scores=as_moves({"e7e5": 0, "d7d5": 60}))
    assert not world.stockfish.searches
    assert top_after_a3(world) == ({"e7e5": 0, "g8f6": 10, "d7d5": 60}, True)
    world.build()  # as after a restart
    found = verdict(world, "a2a3", "d7d5")  # replaces the earlier verdict
    assert (found["level"], found["delta"]) == ("bad", 0.6)


@pytest.mark.parametrize("error, delta", [(None, 0.2), ("crashed", 0.5)])
def test_check_that_disagrees_is_settled_by_a_deeper_search(world, error, delta):
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 30})
    verdict(world, "a2a3", "g8f6")
    best = chess.Move.from_uci("d7d5")  # 0.3 behind in the saved list
    world.stockfish.finish(depth=20, best=best, best_score=0, score=50, delta=50, bad=True)
    assert verdict(world, "a2a3", "g8f6")["state"] == "checking"
    if error:
        world.stockfish.finish(error=error)
    else:
        world.stockfish.finish(depth=25, best=best, best_score=0, score=20, delta=20, bad=False)
    found = verdict(world, "a2a3", "g8f6")
    assert (found["state"], found["delta"]) == ("done", delta)


def add_evidence(world, direct, pair, pair_depth=33):
    """After 1. a3, e5 is best. d6 isn't in the deepest list, only in a shallower one."""
    world.scores.add("a2a3", 42, {"e7e5": 0, "d7d5": 10})
    world.scores.add("a2a3", 24, {"e7e5": 0, "d7d6": direct})
    world.scores.add("a2a3 d7d6", pair_depth, {"e2e4": pair})


@pytest.mark.parametrize("direct, pair, pair_depth, delta", [
    (20, 10, 33, 0.1),  # the pair is deeper
    (20, 10, 24, 0.2),  # equally deep, so the direct one counts
    (60, 50, 33, 0.5)])
def test_deeper_evidence_counts(world, direct, pair, pair_depth, delta):
    add_evidence(world, direct, pair, pair_depth)
    found = verdict(world, "a2a3", "d7d6")
    assert (found["state"], found["delta"]) == ("done", delta)


@pytest.mark.parametrize("direct, pair", [(50, 20), (40, 30), (90, 60)])
def test_conflicting_evidence_is_settled_by_stockfish(world, direct, pair):
    add_evidence(world, direct, pair)
    board, d6 = after("a2a3"), chess.Move.from_uci("d7d6")
    assert world.judge.saved.shown_delta(board, d6) == pair  # meanwhile, the deeper one
    assert verdict(world, "a2a3", "d7d6")["state"] == "checking"
    # It agrees with the shallower one, which is enough.
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=direct, delta=direct, bad=False)
    assert not world.stockfish.searches
    world.build()  # as after a restart
    assert verdict(world, "a2a3", "d7d6")["delta"] == direct / 100
    assert world.judge.saved.shown_delta(board, d6) == direct
    # The best move goes by our Stockfish too now.
    assert world.judge.saved.weigh(board, chess.Move.from_uci("e7e5"))[0].depth == 20


def test_a_move_is_disputed_only_once(world):
    board, d5 = after("a2a3"), chess.Move.from_uci("d7d5")
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 50})
    for uci in ("a7a6", "h7h6"):  # Stockfish calls d5 best in both checks
        verdict(world, "a2a3", uci)
        world.stockfish.finish(depth=20, best=d5, best_score=0, score=90, delta=90, bad=True)
        if uci == "a7a6":  # only the first one leads to a longer search
            world.stockfish.finish(depth=25, best=d5, best_score=0, score=90, delta=90, bad=True)
        assert not world.stockfish.searches
    assert world.judge.saved.shown_delta(board, d5) == 0


EIGHT = ("e7e5", "d7d5", "g8f6", "c7c5", "e7e6", "c7c6", "b8c6", "g7g6")


def ask_top(world):
    found, done, *_ = world.judge.list_top(after("a2a3"), ask=True)
    return {move.uci(): delta for move, delta in found.items()}, done


def test_asking_for_top_moves_searches_even_if_lichess_has_a_complete_list(world):
    world.scores.add("a2a3", 48, {"e7e5": 0, "h7h6": 10, "a7a6": 90})
    assert top_after_a3(world)[1]
    assert ask_top(world) == ({"e7e5": 0, "h7h6": 10, "a7a6": 90}, False)
    world.stockfish.finish(
        depth=18, scores=as_moves({uci: 10 * i for i, uci in enumerate(EIGHT)}))
    # h6 is only in Lichess's list, so it's gone.
    expected = {uci: 10 * i for i, uci in enumerate(EIGHT)}, True
    assert ask_top(world) == top_after_a3(world) == expected
    world.build()  # as after a restart
    assert ask_top(world) == expected
    assert not world.stockfish.searches  # it never searches twice


def test_asking_for_top_moves_can_be_tried_again_if_it_fails(world):
    ask_top(world)
    world.stockfish.finish(error="crashed")
    assert world.judge.list_top(after("a2a3"), ask=True) == ({}, True, None, "crashed")
    assert not ask_top(world)[1]
    assert len(world.stockfish.searches) == 1


def test_asking_about_the_opponents_move(world):
    board, move = after("e2e4"), chess.Move.from_uci("c7c5")
    assert world.judge.their_delta(board, move) == (10, True)  # from Lichess
    assert world.judge.ask_their_delta(board, move) == (None, False, None)
    world.stockfish.finish(error="crashed")
    assert world.judge.ask_their_delta(board, move) == (10, True, "crashed")
    world.judge.ask_their_delta(board, move)
    # It disagrees with Lichess, but there's no longer search for the opponent's moves.
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=60, delta=60, bad=True)
    assert world.judge.ask_their_delta(board, move) == (60, True, None)
    assert world.judge.their_delta(board, move) == (60, True)
    assert not world.stockfish.searches and not world.events("verdict")


def test_listing_settles_conflicts_where_it_agrees_with_one_side(world):
    add_evidence(world, 30, 0)  # no list reaches past 0.3, so there's a search
    world.judge.list_top(after("a2a3"))
    world.stockfish.finish(depth=20, scores=as_moves({"e7e5": 0, "d7d5": 10, "d7d6": 20}))
    assert not world.stockfish.searches
    assert verdict(world, "a2a3", "d7d6")["delta"] == 0.2


def test_old_verdict_from_conflicting_scores_is_checked_again(world):
    add_evidence(world, 50, 20)
    key = {"position": after("a2a3").epd(), "move": "d7d6", "loss": 50, "depth": 24}
    world.history.add_verdict({**key, "source": "Stockfish"})
    assert verdict(world, "a2a3", "d7d6")["state"] == "done"
    world.history.add_verdict({**key, "source": "Lichess"})
    assert verdict(world, "a2a3", "d7d6")["state"] == "checking"


def test_older_cache_entries_settle_every_move_they_have(world):
    add_evidence(world, 50, 20)
    world.live.path.write_text(json.dumps({
        "kind": "scores", "position": after("a2a3").epd(), "depth": 25, "ranked": True,
        "decides": True, "scores": {"e7e5": 0, "d7d6": 40}}) + "\n")
    world.build()
    assert verdict(world, "a2a3", "d7d6")["delta"] == 0.4


def check_with_lines(world):
    """Finish a check of 1. a3 a5 and return the lines it found."""
    lines = {line[0]: line for line in (
        [chess.Move.from_uci(uci) for uci in text.split()]
        for text in ("e7e5 e2e4 g8f6", "a7a5 d2d4"))}
    verdict(world, "a2a3", "a7a5")
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=20, delta=20, bad=False, lines=lines)
    return lines


def list_with_lines(world):
    """Finish "Show top moves" after 1. a3 and return the lines it found."""
    board = after("a2a3")
    world.judge.list_top(board)
    lines = {move: [move, chess.Move.from_uci("d2d4")]
             for move in list(board.legal_moves)[:8]}
    world.stockfish.finish(depth=20, scores={move: 10 * i for i, move in enumerate(lines)},
                           lines=lines)
    return lines


def score_with_lines(world):
    """Finish scoring the position after 1. a3 and return the line it found."""
    world.judge.find_score(after("a2a3"))
    move = chess.Move.from_uci("e7e5")
    lines = {move: [move, chess.Move.from_uci("e2e4")]}
    world.stockfish.finish(depth=20, scores={move: 0}, lines=lines)
    return lines


@pytest.mark.parametrize("search", [check_with_lines, list_with_lines, score_with_lines])
def test_lines_are_saved(world, search):
    lines = search(world)
    world.build()  # as after a restart
    assert [a.lines for a in world.live.analyses(after("a2a3"))] == [lines]


def test_older_cache_entries_have_no_lines(world):
    world.live.path.write_text(json.dumps({
        "kind": "scores", "position": after("a2a3").epd(), "depth": 25, "ranked": True,
        "decides": [], "scores": {"e7e5": 0}}) + "\n")
    world.build()
    assert [a.lines for a in world.live.analyses(after("a2a3"))] == [{}]


def test_mates():
    assert [score_text(s) for s in (31997, -31998, 25, None)] == ["#3", "#-2", "+0.3", None]


@pytest.mark.parametrize("score, ours", [
    (Cp(30), -30), (Mate(3), -31997), (Mate(-2), 31998), (Mate(0), 32000)])
def test_stockfish_scores_become_whites_view(score, ours):
    assert white_score(PovScore(score, chess.BLACK)) == ours


def test_scoring_reports_errors_and_can_be_tried_again(world):
    board = after("a2a3", "h7h6")
    assert world.judge.find_score(board) == (None, None, False, None)
    world.stockfish.finish(error="crashed")
    assert world.judge.find_score(board) == (None, None, True, "crashed")
    assert world.judge.find_score(board) == (None, None, False, None)
    assert len(world.stockfish.searches) == 1


def test_opponents_move_is_checked_if_no_scores_can_be_combined(world):
    board, move = after("a2a3"), chess.Move.from_uci("a7a6")
    board.clear_stack()  # so the move before it isn't known
    world.scores.add("a2a3 a7a6", 30, {"e2e4": 50})
    assert world.judge.their_delta(board, move) == (None, False)
    best = {"best": chess.Move.from_uci("e7e5"), "best_score": 0, "score": 50, "delta": 50}
    world.stockfish.progress(depth=9, bad=False, **best)
    assert world.judge.their_delta(board, move) == (50, False)
    world.stockfish.finish(depth=20, bad=True, **best)
    assert world.judge.their_delta(board, move) == (50, True)
    assert not world.events("verdict") and not world.stockfish.searches


def test_check_of_opponents_move_is_dropped_when_you_leave(world):
    board, move = after("a2a3"), chess.Move.from_uci("a7a6")
    world.scores.add("a2a3 a7a6", 30, {"e2e4": 50})
    world.judge.look_at(after("a2a3", "a7a6"))
    world.judge.their_delta(board, move)
    assert len(world.stockfish.searches) == 1
    world.judge.look_at(after("a2a3", "a7a6", "e2e4"))
    assert not world.stockfish.searches


def test_no_delta_for_the_opponents_move_if_stockfish_fails(world):
    board, move = after("a2a3"), chess.Move.from_uci("a7a6")
    world.judge.their_delta(board, move)
    world.stockfish.finish(error="crashed")
    assert world.judge.their_delta(board, move) == (None, True)


def test_leaving_a_position_drops_what_was_only_for_showing_it(world):
    here, there = after("a2a3"), after("h2h3")
    world.judge.look_at(here)
    world.judge.list_top(here)
    verdict(world, "a2a3", "a7a5")
    world.judge.look_at(there)
    assert [type(search) for search, _ in world.stockfish.searches] == [Check]
    with pytest.raises(RuntimeError):
        world.judge.wait_for_top(here)
    # One that has started is kept, and its scores are saved.
    world.judge.list_top(there)
    world.stockfish.started.append(world.stockfish.searches[-1][0])
    world.judge.look_at(here)
    world.stockfish.finish(depth=20, scores=as_moves({"e7e5": 0, "a7a6": 90}))
    assert world.judge.saved.position_score(there) == (0, 20)
