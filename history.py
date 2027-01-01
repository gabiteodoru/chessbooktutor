"""Training history and the statistics computed from it, for drill.py. Not a script.

history.jsonl can't be rebuilt, so events are only ever added to it. Statistics
are worked out from the events each time, so their rules can change later.

Every event has `t` (UTC time) and `type`:
  move      a move played on the board, by you or the opponent. `by` says how it
            was chosen: "me", "popular", "good", "stockfish" or "chosen" (picked
            by you for the opponent). `position` is the one it was played in.
  takeback  `moves` is what's left on the board, as for redo
  redo
  help      "Show top moves" was clicked
  new       "New game" was clicked
  n         N was changed, to `n`
  verdict   how good a move is. `loss` (its delta) is in centipawns. If a position and move
            has several, the last counts. Old ones with `at_least` true were only
            guesses, so they're ignored and those moves are checked again.
All but verdicts have `line`, which identifies the game, `color` (yours) and
`moves`, in computer notation. For a move, `moves` includes it.
"""

import json
import threading
from collections import defaultdict
from datetime import datetime, timezone

import chess

from saved_scores import round_score

PLAYED = ("move", "takeback", "redo", "help", "new", "n")


class History:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.events = []
        self.verdicts = {}  # position -> {move: verdict}
        if path.exists():
            for line in path.read_text().splitlines():
                self._remember(json.loads(line))

    def _remember(self, event):
        self.events.append(event)
        if event["type"] == "verdict" and not event.get("at_least"):
            self.verdicts.setdefault(event["position"], {})[event["move"]] = event

    def add(self, type, **details):
        event = {"t": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "type": type, **details}
        with self.lock:
            with self.path.open("a") as f:
                f.write(json.dumps(event) + "\n")
            self._remember(event)

    def add_verdict(self, verdict):
        self.add("verdict", **verdict)

    def verdicts_at(self, position):
        return self.verdicts.get(position, {})

    def snapshot(self):
        with self.lock:
            return list(self.events)

    def unjudged(self):
        """(position, move) for your moves that never got a verdict, oldest first."""
        return list(dict.fromkeys(
            (e["position"], e["move"]) for e in self.snapshot()
            if e["type"] == "move" and e["by"] == "me"
            and e["move"] not in self.verdicts_at(e["position"])))


def first_tries(events, color=None):
    """Your first move in each position of each line, oldest first.

    Each is {position, moves, move, number, helped, opponent, steered, seen}:
      number    which of your moves it was, from 1
      helped    you looked at the top moves first
      opponent  how the opponent's last move was chosen, or None
      steered   you had chosen an opponent move earlier in the line
      seen      you had moved in this position in an earlier line
    """
    tries = []
    path = defaultdict(list)  # line -> [(move, by)] on the board or taken back
    helped, tried = set(), set()  # (line, position)
    lines_seen = {}  # position -> the first line you moved in it
    for event in events:
        if event["type"] not in ("move", "help") or color not in (None, event["color"]):
            continue
        line = event["line"]
        at = line, event["position"]
        if event["type"] == "help":
            helped.add(at)
            continue
        moves = event["moves"].split()
        ply = len(moves) - 1
        steps = path[line]
        if event["by"] == "me" and at not in tried:
            tried.add(at)
            first_line = lines_seen.setdefault(event["position"], line)
            tries.append({
                "position": event["position"], "moves": moves[:-1], "move": event["move"],
                "number": ply // 2 + 1, "helped": at in helped,
                "opponent": steps[ply - 1][1] if ply else None,
                "steered": any(by == "chosen" for _, by in steps[:ply]),
                "seen": first_line != line})
        # Playing the same move again keeps what was taken back after it.
        if len(steps) <= ply or steps[ply][0] != event["move"]:
            steps[ply:] = [(event["move"], event["by"])]
    return tries


def summarize(items, good, rules):
    """Average delta in pawns and counts, for tries that have a result."""
    costs = [item["cost"] for item in items]
    deltas = [item["delta"] for item in items if not item["helped"]]
    return {"tries": len(items),
            "delta": sum(costs) / len(costs) if costs else None,
            "bad": sum(delta > good for delta in deltas),
            "big": sum(delta > rules["big"] for delta in deltas),
            "helped": len(items) - len(deltas)}


def to_san(moves):
    board, words = chess.Board(), []
    for i, uci in enumerate(moves):
        number = f"{i // 2 + 1}. " if i % 2 == 0 else ""
        words.append(number + board.san_and_push(chess.Move.from_uci(uci)))
    return " ".join(words)


def running_totals(averages):
    """Add up average deltas. Past a move without one, the total isn't known."""
    totals, total = [], 0
    for average in averages:
        total = None if total is None or average is None else total + average
        totals.append(total)
    return totals


def statistics(history, good, rules, typical, color=None):
    """Everything in the stats window, with deltas in pawns.

    `good` is the largest delta that's still good, and `rules` is the [stats]
    section of the settings. `typical` has the average delta at each move number
    for a typical player, from typical_player.py.
    """
    events = history.snapshot()
    judged, waiting = [], 0
    for item in first_tries(events, color):
        verdict = history.verdicts_at(item["position"]).get(item["move"])
        if item["helped"]:
            item["cost"] = rules["helped"]
        elif verdict:
            item["delta"] = round_score(verdict["loss"]) / 100
            item["cost"] = min(item["delta"], rules["cap"])
        else:
            waiting += 1
            continue
        judged.append(item)
    own = [item for item in judged if not item["steered"]]

    by_number = defaultdict(list)
    for item in own:
        by_number[item["number"]].append(item)
    rows = [{"number": number, **summarize(by_number[number][-rules["window"]:], good, rules)}
            for number in range(1, max(by_number, default=0) + 1)]
    typical_totals = running_totals(typical.get(color or "both", []))
    for i, total in enumerate(running_totals(row["delta"] for row in rows)):
        rows[i]["total"] = total
        rows[i]["typical"] = typical_totals[i] if i < len(typical_totals) else None

    def group(name, keep, items=own):
        return {"name": name, **summarize([i for i in items if keep(i)], good, rules)}

    positions = defaultdict(list)
    for item in judged:
        positions[item["position"]].append(item)
    costly = []
    for items in positions.values():
        row = summarize(items, good, rules)
        if row["bad"] or row["helped"]:
            costly.append({"moves": to_san(items[-1]["moves"]) or "Starting position", **row})
    costly.sort(key=lambda row: -row["delta"] * row["tries"])

    return {
        "lines": len({e["line"] for e in events if e["type"] == "move" and e["by"] == "me"
                      and color in (None, e["color"])}),
        "waiting": waiting,
        "numbers": rows,
        "groups": [
            group("After popular moves", lambda i: i["opponent"] == "popular"),
            group("After good moves", lambda i: i["opponent"] in ("good", "stockfish")),
            group("Positions new to you", lambda i: not i["seen"]),
            group("Positions seen before", lambda i: i["seen"]),
            group("After moves you chose", lambda i: i["steered"], judged),
        ],
        "costly": costly[:10],
    }
