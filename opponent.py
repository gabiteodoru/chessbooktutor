"""Choose the opponent's moves, for drill.py. Not a script."""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError

from judging import get_losses
from lichess_api import GAMES_URL, Lichess, cache_key, error_text

PAUSE = 60  # seconds without explorer requests after being rate limited


class Explorer:
    """Popularity from Lichess's opening explorer. Every answer is saved."""

    def __init__(self, config, live):
        rules = config["opponent"]
        self.params = {"ratings": rules["ratings"], "speeds": rules["speeds"],
                       "moves": 30, "topGames": 0, "recentGames": 0}
        self.filters = f"{rules['ratings']} {rules['speeds']}"
        self.wait = rules["explorer_seconds"]
        self.live = live
        lichess = Lichess()
        self.session, self.builder_cache = lichess.session, lichess.cache
        self.pool = ThreadPoolExecutor(2)
        self.lock = threading.Lock()
        self.running = {}  # position -> Future
        self.paused_until = 0

    def moves(self, board):
        """{move: times played}, or None if there's no answer in time."""
        position = board.epd()
        found = self.live.games.get((position, self.filters))
        if found is None:
            if data := self.builder_cache.get(cache_key("games", self.params, position)):
                found = self._counts(data)
        if found is None:
            with self.lock:
                if time.monotonic() < self.paused_until:
                    return None
                future = self.running.get(position)
                if not future:
                    future = self.running[position] = self.pool.submit(self._fetch, position)
            try:
                found = future.result(timeout=self.wait)
            except TimeoutError:
                return None  # still saved when it arrives
        if found is None:
            return None
        return {board.parse_uci(uci): count for uci, count in found.items()}

    @staticmethod
    def _counts(data):
        return {m["uci"]: m["white"] + m["draws"] + m["black"] for m in data["moves"]}

    def _fetch(self, position):
        try:
            response = self.session.get(
                GAMES_URL, params={"fen": f"{position} 0 1", **self.params}, timeout=30)
            if response.status_code == 429:
                self.paused_until = time.monotonic() + PAUSE
            if response.status_code >= 400:
                raise RuntimeError(f"HTTP {response.status_code}: {error_text(response)!r}")
            found = self._counts(response.json())
            self.live.add_games(position, self.filters, found)
            return found
        except Exception as error:
            print(f"Opening explorer failed: {error}")
            return None
        finally:
            with self.lock:
                self.running.pop(position, None)


class Opponent:
    def __init__(self, config, judge, popularity, explorer, stockfish):
        self.rules = config["opponent"]
        self.judge, self.popularity = judge, popularity
        self.explorer, self.stockfish = explorer, stockfish

    def popular(self, board):
        """{move: times played} at your level, or {} if there are too few games."""
        local = self.popularity.moves(board, self.rules["bands"])
        if sum(local.values()) >= self.rules["enough_games"]:
            return local
        online = self.explorer.moves(board) or {}
        best = max(local, online, key=lambda found: sum(found.values()))
        return best if sum(best.values()) >= self.rules["min_games"] else {}

    def pick(self, board):
        """Return (move, how it was chosen)."""
        kinds = ["popular", "good"]
        if random.random() >= self.rules["popular_share"]:
            kinds.reverse()
        for kind in kinds:
            if kind == "popular":
                if found := self.popular(board):
                    return random.choices(list(found), found.values())[0], kind
            elif good := self.judge.good_moves(board):
                return random.choice(list(good)), kind
        try:
            found = self.stockfish.pick(board, lines=4)
            return random.choice([move for move, loss in get_losses(board, found).items()
                                  if loss <= self.judge.good]), "stockfish"
        except Exception as error:
            print(f"Stockfish couldn't pick a move: {error!r}")
            raise RuntimeError("No saved moves here, and Stockfish isn't working") from error

    def options(self, board):
        """Every move the opponent could play, as [(move, times played, total)]."""
        popular = self.popular(board)
        total = sum(popular.values())
        moves = [*popular, *(m for m in self.judge.good_moves(board) if m not in popular)]
        return [(move, popular.get(move, 0), total) for move in moves]
