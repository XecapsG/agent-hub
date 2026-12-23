// The colour of a project in charts, from the table in hub/targets.py. It belongs to the project, never to its place in a
// list. Text keeps the normal ink.
import {targets} from "./targets.js";
export const OTHER="#8b90a6";
export const fillOf=id=>targets.find(t=>t.id===id)?.fill||OTHER;
