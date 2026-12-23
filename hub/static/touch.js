// How she feels to the hand: squeezed, let go, thrown. Only numbers, no page and no window: the page's helper.
// Lengths are pixels of the page or the desktop, times are seconds, a box is {x, y, width, height}.
import {tr} from "./lang.js";
export const LEVELS = {
  off: {label: tr`Off`, squeeze: 0, sparks: 0, throws: false},
  light: {label: tr`Gentle`, squeeze: .05, sparks: 4, throws: false},
  lively: {label: tr`Lively`, squeeze: .1, sparks: 9, throws: true},
};
export const REACTIONS = ["hop", "wiggle", "twirl", "nod"];
// A hand slower than THROW only puts her down. A hit harder than DIZZY makes her head spin for a moment.
export const THROW = 700, FASTEST = 3400, DIZZY = 1100, GIDDY = 2200;
const DRAG = 2.2, BOUNCE = .55, REST = 45, STEP = .008, MEMORY = 90;

// Squeezed while the button is down, then a wobble like jelly. Most of the squeeze shows in the moment of the touch.
export function jelly() {
  let value = 0, speed = 0, goal = 0;
  return {
    press(depth) { goal = -depth; if (depth) value = Math.min(value, -depth * .6); },
    push(force) { speed -= force; },
    // The stretch now, or 0 when it has come to rest.
    step(gone) {
      for (let left = Math.min(gone, .064); left > 0; left -= STEP) {
        const dt = Math.min(left, STEP);
        speed += ((goal - value) * 430 - speed * 10) * dt;
        value += speed * dt;
      }
      if (!goal && Math.abs(value) + Math.abs(speed) / 20 < .004) value = speed = 0;
      return value;
    },
    get still() { return !goal && !value && !speed; },
  };
}

// The shape of a squeeze or a stretch: what she loses in height she gains in width.
export const shape = press => press ? `${((1 + press) ** -.9).toFixed(3)} ${(1 + press).toFixed(3)}` : "";

// The drawn movements that may answer a tap, the first one that exists counts. height: 0 at her head, 1 at her feet.
const ANSWERS = [[.46, ["wave", "shy", "done"]], [.68, ["giggle"]], [Infinity, ["pout", "shy"]]];
export function replies(height, turn) {
  const list = ANSWERS.find(([end]) => height < end)[1], first = turn % list.length;
  return [...list.slice(first), ...list.slice(0, first), "wave"];
}

// How fast the hand was at the end. A hand that rested before letting go does not throw.
export function trail() {
  let seen = [];
  return {
    add(x, y, now) { seen = seen.filter(s => now - s.now < MEMORY); seen.push({x, y, now}); },
    speed(now) {
      const last = seen.filter(s => now - s.now < MEMORY), [a, b] = [last[0], last.at(-1)];
      if (!a || b.now - a.now < 15) return {x: 0, y: 0};
      const x = (b.x - a.x) / (b.now - a.now) * 1000, y = (b.y - a.y) / (b.now - a.now) * 1000, fast = Math.max(1, Math.hypot(x, y) / FASTEST);
      return {x: x / fast, y: y / fast};
    },
  };
}

// How far a box sticks out of all screens together. On the seam between two of them it does not.
export function outside(box, areas) {
  const {x, y, width, height} = box, holds = (px, py) => areas.some(a => px >= a.x && py >= a.y && px <= a.x + a.width && py <= a.y + a.height);
  if ([x, x + width].every(px => [y, y + height / 2, y + height].every(py => holds(px, py)))) return 0;
  return Math.min(...areas.map(a => Math.max(0, a.x - x) + Math.max(0, x + width - a.x - a.width) + Math.max(0, a.y - y) + Math.max(0, y + height - a.y - a.height)));
}

// One moment of a flight. She slides over the desktop, slows down, and comes back softly from an edge.
// `fly` changes box and speed, and returns the hardest hit and whether she has come to rest.
export function fly(box, speed, gone, areas) {
  let hit = 0;
  for (let left = Math.min(gone, .064); left > 0; left -= STEP) {
    const dt = Math.min(left, STEP);
    for (const way of ["x", "y"]) {
      const next = {...box, [way]: box[way] + speed[way] * dt}, now = outside(box, areas), then = outside(next, areas);
      // Someone who was thrown from beyond the edge may always come closer.
      if (then > 0 && then >= now && speed[way]) { hit = Math.max(hit, Math.abs(speed[way])); speed[way] *= -BOUNCE; }
      else box[way] = next[way];
    }
    const slower = Math.exp(-DRAG * dt);
    speed.x *= slower; speed.y *= slower;
  }
  return {hit, rest: Math.hypot(speed.x, speed.y) < REST};
}
