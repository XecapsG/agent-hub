// What she does and says, for the page's helper.
// Her lines are fixed and say nothing about the work.
import {tr} from "./lang.js";
export const QUIET = 15 * 60000, PROUD = 2 * 60000, HELLO = 2600;
export const ALONE = 60000, PAUSE = 150000, PACE = 38;
const REST = ["grok", "claude", "gemini", "codex", "deepseek"];
export const NAMES = {claude: "Claude", codex: "Codex", gemini: "Gemini", grok: "Grok", deepseek: "DeepSeek"};
export const LINES = {
  pat: [tr`Hehe, one more pat is fine.`, tr`You are messing up my hair.`, tr`I am here. Take your time.`, tr`Click me to open the mini chat.`],
  late: [tr`It is late. Say what you need, then get some rest.`, tr`Still up? Remember to drink some water.`],
  back: [tr`You are back! Let me stretch first.`, tr`Welcome back. Move around a bit too.`],
  carried: [tr`Whee, I am flying!`, tr`Slow down, I am getting dizzy.`],
  dizzy: [tr`So dizzy… I see stars.`, tr`Ouch, throw me more gently.`],
  lost: [tr`Hub disconnected. Updates paused. Check the private network connection.`],
};
export const any = list => list[Math.floor(Math.random() * list.length)];
export const actor = (id, place, cast) => cast[id] ?? REST[place % REST.length];

export function mood({state, reachable, answered = 0, busy = 0, touched = 0, now}) {
  if (reachable === false || state === "offline") return "error";
  if (state === "active") return "working";
  if (now - answered < PROUD) return "done";
  return now - Math.max(touched, busy, answered) > QUIET ? "sleep" : "idle";
}
