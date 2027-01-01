// The board, what's drawn over it, and requests to the server. Shared by drill.js
// and explain.html, so nothing here knows about the game being played.
//
// Load it after chessboard.js, and call createBoard() first. The page needs a #board,
// and an svg#overlay with viewBox "0 0 8 8", both inside #board-wrap. Its CSS sets how
// things on the overlay look, apart from the colors passed to drawArrow().
let board;

const $id = (id) => document.getElementById(id);

// ---- Server requests ----

// Get JSON from the server, or post `body` if there is one.
async function request(path, body) {
  const response = await fetch(path, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error ?? `HTTP ${response.status}`);
  return answer;
}

function describeError(error, server = "drill.py") {
  // fetch() throws a TypeError when it can't connect.
  return error instanceof TypeError ? `Can't reach ${server}. Is it still running?` : error.message;
}

// ---- The board ----

// `options` are chessboard.js's, such as onDrop.
function createBoard(options) {
  board = Chessboard("board", {
    draggable: true,
    position: "start",
    pieceTheme: "/static/pieces/{piece}.png",
    ...options,
  });
  placeOverlay();
}

// The move in `list` that goes between these squares, if there is one.
function findMove(list, from, to) {
  // Pawns always promote to a queen.
  return list?.find((m) => m === from + to || m === `${from}${to}q`);
}

// ---- The overlay ----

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

let labels = []; // centres of the labels drawn so far

function clearOverlay() {
  $id("overlay").replaceChildren();
  labels = [];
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
  return board.orientation() === "white" ? [file + 0.5, 7.5 - rank] : [7.5 - file, rank + 0.5];
}

// Highlight a square. `name` is the CSS class that colors it.
function tint(square, name) {
  const [x, y] = centre(square);
  svg("rect", { class: name, x: x - 0.5, y: y - 0.5, width: 1, height: 1 }, $id("overlay"));
}

// Draw an arrow between two squares. Its color is the CSS variable --arrow, which is
// either set here or by the CSS class `name`. It can have a label, which can be clicked.
function drawArrow(from, to, { name = "arrow", color, label, onClick } = {}) {
  const style = color ? `--arrow: ${color}` : "";
  const [x1, y1] = centre(from);
  const [x2, y2] = centre(to);
  const length = Math.hypot(x2 - x1, y2 - y1);
  const [dx, dy] = [(x2 - x1) / length, (y2 - y1) / length];
  const group = svg("g", { class: name, style }, $id("overlay"));
  $id("overlay").insertBefore(group, $id("overlay").querySelector(".label")); // keep labels on top
  const [bx, by] = [x2 - dx * 0.35, y2 - dy * 0.35]; // base of the arrowhead
  svg("line", { x1, y1, x2: bx, y2: by }, group);
  const points = [[x2, y2], [bx - dy * 0.2, by + dx * 0.2], [bx + dy * 0.2, by - dx * 0.2]];
  svg("polygon", { points: points.map((p) => p.join(",")).join(" ") }, group);
  if (label === undefined) return;

  // Just behind the tip, or further back if another label is in the way.
  let back = 0.45;
  let [cx, cy] = [x2 - dx * back, y2 - dy * back];
  while (back < length && labels.some(([x, y]) => Math.abs(x - cx) < 0.74 && Math.abs(y - cy) < 0.38)) {
    back += 0.05;
    [cx, cy] = [x2 - dx * back, y2 - dy * back];
  }
  labels.push([cx, cy]);
  const badge = svg("g", { class: "label", style }, $id("overlay"));
  svg("rect", { x: cx - 0.36, y: cy - 0.18, width: 0.72, height: 0.36, rx: 0.18 }, badge);
  svg("text", { x: cx, y: cy }, badge).textContent = label;
  if (onClick) badge.addEventListener("click", onClick);
}
