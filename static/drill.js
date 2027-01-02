// The game is `moves` (computer notation), of which the first `ply` are on the
// board. The rest have been taken back and can be redone. `moves` is replaced,
// never changed, when a different move is played, so an answer about an old
// game can be recognised and ignored.
let moves = [];
let sans = []; // same moves in standard notation
let ply = 0;
let line = ""; // identifies the game in the training history
let checks = []; // for each move: how good it is, or null if it's the opponent's
let told = new Set(); // plies of bad moves you've already been told about
let overAt = null; // ply at which the game ended, if it did
let position = null; // server's answer for the current position; null while loading
let options = []; // the opponent's possible moves, when you choose them
let best = null; // answer to "Show top moves" or "Ask Stockfish" for this position
let scoring = false; // whether Stockfish is finding this position's score
let theirs = null; // how bad and popular the opponent's last move was, on your turn
let problem = ""; // what went wrong, if something did
let refused = ""; // why the move you just tried isn't allowed, if it's about check
let replyFailed = false; // the computer couldn't move, so you can
let version = 0; // goes up on every change, so late answers can be ignored
let replyTimer = null;
let checkTimer = null;
let replyDelay = 0;
let n = 4;
let maxN = 13;

const POLL_MS = 150;

const colorInput = (color) => document.querySelector(`input[name=color][value=${color}]`);
const myColor = () => (colorInput("white").checked ? "white" : "black");
const isRandom = () => !$id("choose").checked;
const isMine = (at) => (at % 2 === 0) === (myColor() === "white");
const computerMovesAt = (at) => isRandom() && !isMine(at) && at !== overAt;
// From your move until the computer has replied, or turned out not to.
const waitingForComputer = () => computerMovesAt(ply) && !replyFailed;
const myMovesPlayed = () => moves.slice(0, ply).filter((_, i) => isMine(i)).length;

// Add to the training history, one at a time so that they stay in order.
let logged = Promise.resolve();
function log(type, details = {}) {
  const event = { type, line, color: myColor(), moves: moves.slice(0, ply), ...details };
  logged = logged.then(() => request("/api/log", event)).catch((error) => {
    problem = `Couldn't save your history. ${describeError(error)}`;
    draw();
  });
  return logged;
}

function saveSettings() {
  request("/api/settings", { color: myColor(), choose: $id("choose").checked, n })
    .catch((error) => { problem = describeError(error); draw(); });
}

// ---- Playing ----

// Load and draw the current position, and let the computer move if it's its turn.
async function refresh() {
  const mine = ++version;
  const here = moves.slice(0, ply);
  clearTimeout(replyTimer);
  position = null;
  options = [];
  best = null;
  scoring = false;
  theirs = null;
  problem = "";
  refused = "";
  replyFailed = false;
  draw();
  updateChecks();
  try {
    const answer = await request("/api/position", { moves: here });
    if (mine !== version) return;
    position = answer;
    sans.splice(0, ply, ...answer.sans);
    if (answer.over) overAt = ply;
    board.position(answer.fen);
    drawCaptures();
    draw();
    // Not if the computer is about to move, since this position will be gone.
    if (!answer.score && !computerMovesAt(ply)) findScore();
    if (isMine(ply) && ply > 0) {
      const found = await request("/api/last", { moves: here });
      if (mine !== version) return;
      theirs = { ...found, delta: null, done: false };
      await findTheirDelta();
      if (mine !== version) return;
    }
    if (answer.over || isMine(ply)) return;
    if (isRandom()) {
      const reply = await request("/api/reply", { moves: here });
      if (mine !== version) return;
      replyTimer = setTimeout(() => play(reply.uci, reply.by), replyDelay);
    } else {
      const found = await request("/api/options", { moves: here });
      if (mine !== version) return;
      options = found;
      draw();
    }
  } catch (error) {
    if (mine !== version) return;
    problem = describeError(error);
    replyFailed = true;
    draw();
  }
}

function play(uci, by = isMine(ply) ? "me" : "chosen") {
  if (moves[ply] !== uci) {
    // A different move replaces whatever was taken back.
    moves = [...moves.slice(0, ply), uci];
    sans = sans.slice(0, ply);
    checks = checks.slice(0, ply);
    told = new Set([...told].filter((at) => at < ply));
    if (overAt !== null && overAt > ply) overAt = null;
  }
  ply += 1;
  log("move", { by });
  refresh();
}

// Where Take back (-1) or Redo (+1) lands, or null if there's nothing to do.
// It goes one move, or two if the computer would move at the first stop, since
// a new reply would replace the moves that were taken back.
function stepTarget(direction) {
  let target = ply + direction;
  // If there's no reply to redo, stop there and let the computer make one.
  if (computerMovesAt(target) && !(direction > 0 && target === moves.length)) target += direction;
  return target >= 0 && target <= moves.length ? target : null;
}

function goTo(target) {
  const type = target < ply ? "takeback" : "redo";
  ply = target;
  log(type);
  refresh();
}

function step(direction) {
  // Ignored rather than disabled, so the buttons don't flicker on every move.
  if (waitingForComputer()) return;
  const target = stepTarget(direction);
  if (target !== null) goTo(target);
}

function newGame() {
  moves = [];
  sans = [];
  ply = 0;
  checks = [];
  told = new Set();
  overAt = null;
  line = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  board.orientation(myColor());
  refresh();
}

function clickNew() {
  if (ply > 0) log("new");
  newGame();
}

// ---- Judging ----

// Ask how good your moves are, and keep asking while Stockfish is working.
async function updateChecks() {
  clearTimeout(checkTimer);
  const asked = moves;
  if (!asked.length) return;
  try {
    const found = await request("/api/checks", { color: myColor(), moves: asked });
    if (asked !== moves) return;
    checks = found;
  } catch (error) {
    if (asked !== moves) return;
    problem = describeError(error);
    draw();
    return;
  }
  draw();
  clearTimeout(checkTimer);
  if (checks.some((check) => check?.state === "checking")) {
    checkTimer = setTimeout(updateChecks, POLL_MS);
  }
}

// Have Stockfish score this position, and keep asking while it's working.
async function findScore() {
  const mine = version;
  scoring = true;
  draw();
  while (mine === version) {
    let answer;
    try {
      answer = await request("/api/score", { moves: moves.slice(0, ply) });
    } catch (error) {
      answer = { done: true, error: describeError(error) };
    }
    if (mine !== version) return;
    if (answer.score) Object.assign(position, { score: answer.score, depth: answer.depth });
    if (answer.error) problem = `Couldn't score this position. ${answer.error}`;
    scoring = !answer.done;
    draw();
    if (!scoring) return;
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
  }
}

// Ask how good the opponent's last move was, and keep asking while Stockfish is
// working. With `ask`, only our own Stockfish's answer will do, not Lichess's.
async function findTheirDelta(ask = false) {
  const mine = version;
  while (mine === version) {
    const answer = await request("/api/last_delta", { moves: moves.slice(0, ply), ask });
    if (mine !== version) return;
    Object.assign(theirs, answer);
    if (answer.error) problem = `Stockfish failed: ${answer.error}`;
    draw();
    if (answer.done) return;
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
  }
}

// The "Ask" button beside the opponent's last move.
async function askTheirDelta() {
  const mine = version;
  const before = { ...theirs };
  problem = "";
  Object.assign(theirs, { delta: null, done: false });
  draw();
  try {
    await findTheirDelta(true);
  } catch (error) {
    if (mine !== version) return;
    problem = describeError(error);
    theirs = before;
    draw();
  }
}

// List the best moves here, and keep asking while Stockfish is working. With `ask`,
// only our own Stockfish's answer will do. That also works when you choose the
// opponent's moves, and updates their arrows instead of adding others.
async function showTop(ask = false) {
  const mine = version;
  if (ask) problem = "";
  best = { moves: [], done: false };
  draw();
  if (isMine(ply)) await log("help");
  while (mine === version) {
    try {
      const here = moves.slice(0, ply);
      const answer = await request("/api/top", { moves: here, ask });
      if (mine !== version) return;
      if (!isMine(ply)) {
        const found = new Map(answer.moves.map((move) => [move.uci, move.delta]));
        options = options.map((option) => (
          { ...option, delta: found.get(option.uci) ?? option.delta }));
        if (answer.done) { // now there can be more good moves, in another order
          const updated = await request("/api/options", { moves: here });
          if (mine !== version) return;
          options = updated;
        }
      }
      best = answer;
      position.asked = answer.asked;
      problem = answer.error ? `Stockfish failed: ${answer.error}` : problem;
    } catch (error) {
      if (mine !== version) return;
      problem = describeError(error);
      best = { moves: [], done: true };
    }
    draw();
    if (best.done) return;
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
  }
}

// ---- Drawing ----

function draw() {
  drawStatus();
  drawOverlay();
  drawMoves();
  $id("prev").disabled = stepTarget(-1) === null;
  $id("next").disabled = stepTarget(1) === null;
  $id("copy").disabled = !position || ply === 0;
  $id("top").disabled = !position || !isMine(ply) || Boolean(position.over) || Boolean(best);
  drawAsk();
  $id("new").classList.toggle("ready", myMovesPlayed() >= n);
  $id("n").textContent = n;
  $id("n-down").disabled = n <= 1;
  $id("n-up").disabled = n >= maxN;
}

// "Ask Stockfish" works once per position, since the answer is saved.
function drawAsk() {
  $id("ask").disabled = !position || position.asked || Boolean(position.over)
    || (!isMine(ply) && isRandom()) || Boolean(best && !best.done);
  $id("ask").title = position?.asked ? "Stockfish has already listed the best moves here"
    : "List the best moves with our own Stockfish, not Lichess's scores";
}

// What each player has taken, at their end of the board, and who's ahead.
function drawCaptures() {
  const mine = myColor() === "white" ? "w" : "b";
  for (const [id, taker] of [["my-captures", mine], ["their-captures", mine === "w" ? "b" : "w"]]) {
    const box = $id(id);
    box.replaceChildren();
    for (const kind of "QRBNP") {
      const piece = (taker === "w" ? "b" : "w") + kind;
      const count = position.captured.filter((taken) => taken === piece).length;
      if (!count) continue;
      const row = document.createElement("div");
      row.className = "taken";
      const image = document.createElement("img");
      image.src = `/static/pieces/${piece}.png`;
      image.alt = piece;
      row.append(image, count > 1 ? `×${count}` : "");
      box.append(row);
    }
    const lead = taker === "w" ? position.lead : -position.lead;
    if (lead > 0) {
      const text = document.createElement("div");
      text.className = "lead";
      text.title = "Ahead in piece values: pawn 1, knight and bishop 3, rook 5, queen 9";
      text.textContent = `+${lead}`;
      box.append(text);
    }
  }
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

const moveName = (at) =>
  `${Math.floor(at / 2) + 1}${at % 2 === 0 ? "." : "..."} ${sans[at] ?? moves[at]}`;

function describeDelta(check) {
  if (check.delta === null) return "";
  if (check.delta < 0.05) return "best move";
  return `${check.delta.toFixed(1)} behind the best move`;
}

// The verdict on one of your moves, as text.
function describeCheck(at) {
  const check = checks[at];
  const name = moveName(at);
  if (check.state === "error" && !check.level) return `Couldn't check ${name}.`;
  if (check.state === "checking" && !check.level) return `Checking ${name}…`;
  return `${name}: ${describeDelta(check)}${check.state === "checking" ? " so far" : ""}.`;
}

// The opponent's last move, e.g. "1... c5: -0.1, played 16% of the time", with the
// number colored like the arrows. After a number that isn't from our own Stockfish,
// there's a button to ask it.
function describeTheirs() {
  const { delta, share, done, asked } = theirs;
  const number = text("span", delta !== null ? deltaLabel(delta) : done ? "no score" : "checking…");
  number.style.color = deltaColor(delta);
  const ask = text("button", "Ask");
  ask.title = "Have our own Stockfish check this move";
  ask.onclick = askTheirDelta;
  return [`${moveName(ply - 1)}: `, number, delta !== null && !done ? " so far" : "",
    ...(done && !asked ? [" ", ask] : []),
    share === null ? ", too few games to tell how popular" : `, played ${formatShare(share)} of the time`];
}

function drawStatus() {
  // Your last move on the board, and how it's going if Stockfish is on it.
  let last = ply - 1;
  while (last >= 0 && !isMine(last)) last -= 1;
  const check = checks[last];

  // Right after your move, Stockfish's latest score is for this position.
  const live = last === ply - 1 ? check?.score : null;
  const score = position?.score ?? live ?? best?.score;
  $id("score").textContent = !position ? "…" : score ?? (scoring ? "…" : "No score");
  $id("depth").textContent = !position ? "" : !score ? (scoring ? "Waiting for Stockfish" : "")
    : `White's view${position.depth ? `, depth ${position.depth}` : ""}`;

  $id("verdict").textContent = check ? describeCheck(last) : "";
  $id("verdict").className = check?.level ?? "";
  $id("search").textContent = check?.state !== "checking" ? ""
    : check.depth ? `Depth ${check.depth}: ${check.score}, ${describeDelta(check)}`
      : "Waiting for Stockfish";
  if (check?.level && check.level !== "good") told.add(last);

  const parts = [problem];
  if (position?.over) parts.push(`Game over: ${position.over}.`);
  else if (position) parts.push(isMine(ply) ? "Your move." : "Opponent to move.");
  if (best) {
    const doing = isMine(ply) ? "Looking for top moves" : "Asking Stockfish";
    if (!best.done) parts.push(`${doing}${best.depth ? `, depth ${best.depth}` : ""}…`);
    else if (isMine(ply) && !best.moves.length) parts.push("No top moves found.");
  }
  $id("turn").textContent = parts.filter(Boolean).join(" ");
  if (refused) $id("turn").append(" ", text("span", refused, "bad"));
  // Only redraw when something changed, so that a click isn't lost.
  const theirKey = theirs ? JSON.stringify([ply, moveName(ply - 1), theirs]) : "";
  if ($id("last-move").dataset.key !== theirKey) {
    $id("last-move").dataset.key = theirKey;
    $id("last-move").replaceChildren(...(theirs ? describeTheirs() : []));
  }

  // Earlier moves that turned out to be bad after you'd played on.
  const late = [];
  for (let at = 0; at < last; at += 1) {
    if (!checks[at]?.level || checks[at].level === "good" || told.has(at)) continue;
    const row = document.createElement("div");
    row.className = checks[at].level;
    const button = document.createElement("button");
    button.textContent = "Go back";
    button.onclick = () => { if (!waitingForComputer()) goTo(at); };
    row.append(`${describeCheck(at)} `, button);
    late.push([at, row]);
  }
  // Only redraw when something changed, so that a click isn't lost.
  const key = late.map(([at, row]) => `${at} ${row.textContent}`).join("|");
  if ($id("late").dataset.key !== key) {
    $id("late").dataset.key = key;
    $id("late").replaceChildren(...late.map(([, row]) => row));
  }
}

function drawMoves() {
  const list = $id("moves");
  list.replaceChildren();
  moves.forEach((uci, i) => {
    if (i % 2 === 0) list.append(document.createElement("li"));
    const span = document.createElement("span");
    span.textContent = sans[i] ?? uci;
    span.className = i >= ply ? "undone"
      : `${i === ply - 1 ? "current" : ""} ${checks[i]?.level ?? ""}`;
    list.lastChild.append(span);
  });

  // Only redraw when something changed, so that a click isn't lost.
  const key = JSON.stringify(options);
  if ($id("options").dataset.key === key) return;
  $id("options").dataset.key = key;
  $id("options").replaceChildren(...options.map((option) => {
    const button = document.createElement("button");
    const share = option.share === null ? "" : ` · ${formatShare(option.share)}`;
    button.textContent = `${option.san} ${deltaLabel(option.delta)}${share}`;
    button.onclick = () => play(option.uci);
    return button;
  }));
}

function formatShare(share) {
  return share > 0 && share < 0.01 ? "<1%" : `${Math.round(share * 100)}%`;
}

// Deltas are for the player to move, whichever color that is. They're shown as
// the difference from the best move, so the best is 0 and the rest are negative.
function deltaLabel(delta) {
  if (delta === null) return "?";
  return delta < 0.05 ? "0" : `-${delta.toFixed(1)}`;
}

const GREENS = ["#00a63e", "#0b8035", "#0c602a", "#0b431f"]; // 0, -0.1, -0.2, -0.3

// Good moves get darker green as they get worse. Bad ones go from reddish orange
// at -0.4 to full red at -1.0 and beyond.
function deltaColor(delta) {
  if (delta === null) return "#6b7280";
  const tenths = Math.round(delta * 10);
  if (tenths < GREENS.length) return GREENS[tenths];
  const badness = Math.min(1, (tenths - 4) / 6);
  return `hsl(${20 * (1 - badness)} 100% ${46 - 4 * badness}%)`;
}

let drawnOverlay = "";

function drawOverlay() {
  const arrows = isMine(ply) ? best?.moves ?? [] : options;
  const last = ply > 0 ? moves[ply - 1] : "";
  // Only redraw when something changed, so that a click isn't lost.
  const check = position?.check;
  const key = JSON.stringify([last, check, board.orientation(), arrows]);
  if (key === drawnOverlay) return;
  drawnOverlay = key;
  clearOverlay();
  if (last) [last.slice(0, 2), last.slice(2, 4)].forEach((square) => tint(square, "last"));
  if (check) tint(check, "check");
  for (const { uci, delta } of arrows) {
    drawArrow(uci.slice(0, 2), uci.slice(2, 4),
      { color: deltaColor(delta), label: deltaLabel(delta), onClick: () => play(uci) });
  }
}

// ---- Stats and N ----

function setN(value) {
  n = value;
  log("n", { n });
  saveSettings();
  draw();
}

function table(headings, rows) {
  const element = document.createElement("table");
  const addRow = (cells, tag) => {
    const row = element.insertRow();
    for (const cell of cells) {
      const item = document.createElement(tag);
      item.textContent = cell;
      row.append(item);
    }
  };
  addRow(headings, "th");
  rows.forEach((cells) => addRow(cells, "td"));
  return element;
}

function text(tag, content, className = "") {
  const element = document.createElement(tag);
  element.textContent = content;
  element.className = className;
  return element;
}

async function loadStats() {
  const body = $id("stats-body");
  let stats;
  try {
    await logged;
    stats = await request(`/api/stats?color=${$id("stats-color").value}`);
  } catch (error) {
    body.replaceChildren(text("p", describeError(error), "bad"));
    return;
  }
  const pawns = (value) => (value === null ? "–" : value.toFixed(2));
  const counts = (row) => [pawns(row.delta), row.tries, row.bad, row.big, row.helped];
  const headings = ["Average delta", "Tries", "Red", "Over 1.00", "Looked first"];
  const waiting = stats.waiting ? ` ${stats.waiting} moves haven't been checked yet.` : "";
  body.replaceChildren(
    text("p", `${stats.lines} lines played.${waiting}`),
    text("p", "Deltas are in pawns behind the best move, so lower is better. Only your first try "
      + "in each position counts, once per line.", "note"),
    text("h3", "By move number"),
    table(["Your move", "Total so far", "Typical player", ...headings],
      stats.numbers.map((row) => [row.number, pawns(row.total), pawns(row.typical), ...counts(row)])),
    text("p", "From your latest tries at each move number. \"Total so far\" adds up the average "
      + "deltas up to that move. The typical player is rated 1400-1799.", "note"),
    text("h3", "By situation"),
    table(["", ...headings], stats.groups.map((row) => [row.name, ...counts(row)])),
    text("h3", "Positions that cost you most"),
    stats.costly.length
      ? table(["Position", ...headings], stats.costly.map((row) => [row.moves, ...counts(row)]))
      : text("p", "None yet."),
  );
}

// ---- Board input ----

// These work the same for your moves and for the opponent's when you choose them.

// Any piece of the side to move can be dragged, even if it has no legal moves, so
// that trying one can explain why.
function onDragStart(from, piece) {
  if (refused) {
    refused = "";
    draw();
  }
  return !waitingForComputer() && Boolean(position) && !position.over
    && piece[0] === position.fen.split(" ")[1];
}

function onDrop(from, to) {
  const uci = findMove(position?.legal, from, to);
  if (uci) {
    play(uci);
    return undefined;
  }
  if (position && to !== from && to !== "offboard") {
    refused = whyRefused(from, to);
    draw();
  }
  return "snapback";
}

// Why an illegal move isn't allowed, or "" if it has nothing to do with check.
function whyRefused(from, to) {
  if (position.check) return isMine(ply) ? "You're in check." : "The opponent is in check.";
  if (!findMove(position.exposing, from, to)) return "";
  return `That would leave ${isMine(ply) ? "your" : "the opponent's"} king in check.`;
}

async function start() {
  const settings = await request("/api/settings");
  colorInput(settings.color).checked = true;
  $id("choose").checked = settings.choose;
  n = settings.n;
  maxN = settings.max_n;
  replyDelay = settings.reply_delay_ms;

  createBoard({
    onDragStart,
    onDrop,
    // Castling, en passant and promotion change more than the dragged piece.
    onSnapEnd: () => position && board.position(position.fen),
  });

  $id("prev").onclick = () => step(-1);
  $id("next").onclick = () => step(1);
  $id("new").onclick = clickNew;
  $id("copy").onclick = copyMoves;
  $id("top").onclick = () => showTop();
  $id("ask").onclick = () => showTop(true);
  $id("n-down").onclick = () => setN(n - 1);
  $id("n-up").onclick = () => setN(n + 1);
  for (const color of ["white", "black"]) {
    colorInput(color).onchange = () => { saveSettings(); newGame(); };
  }
  // Switching this off on the opponent's turn should get a reply.
  $id("choose").onchange = () => { saveSettings(); refresh(); };
  $id("stats").onclick = () => { $id("stats-window").showModal(); loadStats(); };
  $id("stats-color").onchange = loadStats;
  $id("stats-close").onclick = () => $id("stats-window").close();
  document.addEventListener("keydown", (event) => {
    const direction = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!direction || document.querySelector("dialog[open]")) return;
    event.preventDefault(); // or it would also switch a focused White/Black button
    step(direction);
  });
  newGame();
}

start();
