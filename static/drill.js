// The game is `moves` (computer notation), of which the first `ply` are on the
// board. The rest have been taken back and can be redone.
let moves = [];
let sans = []; // same moves in standard notation
let ply = 0;
// For each position in the game: does the book have a reply for the opponent to
// play by itself? undefined until the position has loaded.
let bookReplies = [];
let position = null; // server's answer for the current position; null while loading
let score = null;
let version = 0; // goes up on every change, so late answers can be ignored
let replyTimer = null;
let replyDelay = 500;
let board;

const $id = (id) => document.getElementById(id);
const colorInput = (color) => document.querySelector(`input[name=color][value=${color}]`);
const myColor = () => (colorInput("white").checked ? "white" : "black");
const isRandom = () => !$id("choose").checked;
const computerMovesAt = (n) => isRandom() && bookReplies[n] === true;
// From your move until the computer has replied, or turned out not to.
const waitingForComputer = () => isRandom() && bookReplies[ply] !== false;

async function post(path, count) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ color: myColor(), moves: moves.slice(0, count) }),
  });
  if (!response.ok && response.status !== 503) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

// Load and draw the current position, and let the computer move if it's its turn.
async function refresh() {
  const mine = ++version;
  clearTimeout(replyTimer);
  position = null;
  score = null;
  draw();
  try {
    const answer = await post("/api/position", ply);
    if (mine !== version) return;
    position = answer;
    sans.splice(0, ply, ...answer.sans);
    bookReplies[ply] = answer.options.length > 0 && answer.verdict?.result !== "wrong";
    board.position(answer.fen);
    draw();
    if (computerMovesAt(ply)) {
      const pick = answer.options[Math.floor(Math.random() * answer.options.length)];
      replyTimer = setTimeout(() => play(pick.uci), replyDelay);
    }
    const scored = await post("/api/score", ply);
    if (mine !== version) return;
    score = scored;
  } catch (error) {
    if (mine !== version) return;
    if (!position) bookReplies[ply] = false; // no reply is coming, so don't wait for one
    score = { error: "Can't reach drill.py. Is it still running?" };
  }
  draw();
}

function play(uci) {
  if (moves[ply] !== uci) {
    // A different move replaces whatever was taken back.
    moves = [...moves.slice(0, ply), uci];
    sans = sans.slice(0, ply);
    bookReplies = bookReplies.slice(0, ply + 1);
  }
  ply += 1;
  refresh();
}

// Where Take back (-1) or Redo (+1) lands, or null if there's nothing to do.
// It goes one move, or two if the computer would move at the first stop, since
// a new reply would replace the moves that were taken back.
function stepTarget(direction) {
  let target = ply + direction;
  // If there's no reply to redo, stop there and let the computer make one.
  if (computerMovesAt(target) && target !== moves.length) target += direction;
  return target >= 0 && target <= moves.length ? target : null;
}

function step(direction) {
  // Ignored rather than disabled, so the buttons don't flicker on every move.
  if (waitingForComputer()) return;
  const target = stepTarget(direction);
  if (target === null) return;
  ply = target;
  refresh();
}

function newGame() {
  moves = [];
  sans = [];
  ply = 0;
  bookReplies = [];
  board.orientation(myColor());
  refresh();
}

// ---- Drawing ----

function draw() {
  drawOverlay();
  drawStatus();
  drawMoves();
  $id("prev").disabled = stepTarget(-1) === null;
  $id("next").disabled = stepTarget(1) === null;
  $id("copy").disabled = !position || ply === 0;
}

// Copy the moves on the board as e.g. "1. e4 e5 2. Nf3". Taken-back moves are
// left out.
async function copyMoves() {
  const text = sans.slice(0, ply)
    .map((san, i) => (i % 2 === 0 ? `${i / 2 + 1}. ${san}` : san)).join(" ");
  const button = $id("copy");
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Couldn't copy";
  }
  setTimeout(() => { button.textContent = "Copy moves"; }, 1000);
}

function drawStatus() {
  $id("score").textContent = !score ? "…" : score.score ?? "No score";
  $id("depth").textContent = score?.depth ? `White's view, depth ${score.depth}`
    : score?.error ?? (score && !score.score ? "Lichess has no analysis" : "");

  const status = $id("status");
  status.className = "";
  if (!position) {
    status.textContent = "";
    return;
  }
  const { verdict, over, turn, correct, options } = position;
  const parts = [];
  if (verdict) {
    status.className = verdict.result === "wrong" ? "wrong" : "correct";
    const reveal = $id("show-correct").checked;
    const bookScore = score?.book_score ? ` (${score.book_score})` : "";
    if (verdict.result === "correct") {
      parts.push("Correct.");
    } else {
      parts.push(verdict.result === "also_good" ? "Also good, but not the book move."
        : "Not the book move.");
      const loss = score?.loss; // null or undefined if there's nothing to compare
      if (loss === 0) parts.push("It scores the same.");
      else if (loss) parts.push(`It's ${Math.abs(loss).toFixed(2)} ${loss > 0 ? "worse" : "better"}.`);
      if (reveal) parts.push(`The book move is ${verdict.book.san}${bookScore}.`);
    }
  }
  if (over) {
    parts.push(`Game over: ${over}.`);
  } else {
    if (!correct && !options.length) {
      parts.push(verdict?.result === "wrong" ? "Take it back, or play on for either side."
        : "End of book. You can play on for either side.");
    }
    parts.push(turn === myColor() ? "Your move." : "Opponent to move.");
  }
  status.textContent = parts.filter(Boolean).join(" ");
}

function drawMoves() {
  const list = $id("moves");
  list.replaceChildren();
  moves.forEach((uci, i) => {
    if (i % 2 === 0) list.append(document.createElement("li"));
    const span = document.createElement("span");
    span.textContent = sans[i] ?? uci;
    span.className = i >= ply ? "undone" : i === ply - 1 ? "current" : "";
    list.lastChild.append(span);
  });

  const options = $id("options");
  options.replaceChildren();
  if (isRandom()) return;
  for (const option of position?.options ?? []) {
    const button = document.createElement("button");
    button.textContent = `${option.san} ${option.score ?? "?"}`;
    button.onclick = () => play(option.uci);
    options.append(button);
  }
}

function svg(name, attributes, parent) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  parent.append(element);
  return element;
}

// Centre of a square in overlay units, where each square is 1 x 1.
function centre(square) {
  const file = square.charCodeAt(0) - 97;
  const rank = Number(square[1]) - 1;
  return myColor() === "white" ? [file + 0.5, 7.5 - rank] : [7.5 - file, rank + 0.5];
}

let labels = []; // centres of the labels drawn so far

function drawArrow(uci, kind, label) {
  const [x1, y1] = centre(uci.slice(0, 2));
  const [x2, y2] = centre(uci.slice(2, 4));
  const length = Math.hypot(x2 - x1, y2 - y1);
  const [dx, dy] = [(x2 - x1) / length, (y2 - y1) / length];
  const group = svg("g", { class: `arrow ${kind}` }, $id("overlay"));
  $id("overlay").insertBefore(group, $id("overlay").querySelector(".label")); // keep labels on top
  const [bx, by] = [x2 - dx * 0.35, y2 - dy * 0.35]; // base of the arrowhead
  svg("line", { x1, y1, x2: bx, y2: by }, group);
  const points = [[x2, y2], [bx - dy * 0.2, by + dx * 0.2], [bx + dy * 0.2, by - dx * 0.2]];
  svg("polygon", { points: points.map((p) => p.join(",")).join(" ") }, group);
  if (!label) return;
  // Just behind the tip, or further back if another label is in the way.
  let back = 0.45;
  let [cx, cy] = [x2 - dx * back, y2 - dy * back];
  while (back < length && labels.some(([x, y]) => Math.abs(x - cx) < 0.74 && Math.abs(y - cy) < 0.38)) {
    back += 0.05;
    [cx, cy] = [x2 - dx * back, y2 - dy * back];
  }
  labels.push([cx, cy]);
  const badge = svg("g", { class: `label ${kind}` }, $id("overlay"));
  svg("rect", { x: cx - 0.36, y: cy - 0.18, width: 0.72, height: 0.36, rx: 0.18 }, badge);
  svg("text", { x: cx, y: cy }, badge).textContent = label;
  badge.addEventListener("click", () => play(uci));
}

function drawOverlay() {
  $id("overlay").replaceChildren();
  labels = [];
  if (ply > 0) {
    for (const square of [moves[ply - 1].slice(0, 2), moves[ply - 1].slice(2, 4)]) {
      const [x, y] = centre(square);
      svg("rect", { class: "last", x: x - 0.5, y: y - 0.5, width: 1, height: 1 }, $id("overlay"));
    }
  }
  if (!position) return;
  if (position.correct && $id("show-correct").checked) drawArrow(position.correct.uci, "correct");
  if (!isRandom()) {
    for (const option of position.options) drawArrow(option.uci, "option", option.score ?? "?");
  }
}

// Line the overlay up with the squares, inside chessboard.js's border.
function placeOverlay() {
  const wrap = $id("board-wrap").getBoundingClientRect();
  const element = document.querySelector("#board .board-b72b1");
  const box = element.getBoundingClientRect();
  Object.assign($id("overlay").style, {
    left: `${box.left - wrap.left + element.clientLeft}px`,
    top: `${box.top - wrap.top + element.clientTop}px`,
    width: `${element.clientWidth}px`,
    height: `${element.clientHeight}px`,
  });
}

// ---- Board input ----

function legalMove(from, to) {
  // Pawns always promote to a queen.
  return position?.legal.find((m) => m === from + to || m === `${from}${to}q`);
}

function onDrop(from, to) {
  const uci = legalMove(from, to);
  if (!uci) return "snapback";
  play(uci);
}

async function start() {
  const config = await (await fetch("/api/config")).json();
  colorInput(config.color).checked = true;
  $id("choose").checked = config.opponent === "choose";
  $id("show-correct").checked = config.show_correct_move;
  replyDelay = config.reply_delay_ms;

  board = Chessboard("board", {
    draggable: true,
    position: "start",
    pieceTheme: "/static/pieces/{piece}.png",
    onDragStart: (from) => !waitingForComputer()
      && Boolean(position?.legal.some((m) => m.startsWith(from))),
    onDrop,
    // Castling, en passant and promotion change more than the dragged piece.
    onSnapEnd: () => position && board.position(position.fen),
  });
  placeOverlay();

  $id("prev").onclick = () => step(-1);
  $id("next").onclick = () => step(1);
  $id("new").onclick = newGame;
  $id("copy").onclick = copyMoves;
  colorInput("white").onchange = newGame;
  colorInput("black").onchange = newGame;
  $id("show-correct").onchange = draw;
  // Switching to random on the opponent's turn should get a reply.
  $id("choose").onchange = refresh;
  document.addEventListener("keydown", (event) => {
    const direction = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!direction) return;
    event.preventDefault(); // or it would also switch a focused White/Black button
    step(direction);
  });
  newGame();
}

start();
