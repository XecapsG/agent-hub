// Sparks from the point of a touch, in a shape and colours of her own. The page's helper and the Windows program use them.
const calm = matchMedia("(prefers-reduced-motion:reduce)");
const STAR = "polygon(50% 0,61% 39%,100% 50%,61% 61%,50% 100%,39% 61%,0 50%,39% 39%)", GEM = "polygon(50% 0,92% 38%,50% 100%,8% 38%)";
const looks = {
  claude: [{borderRadius: "75% 8% 75% 8%"}, "#ff9a4d", "#ffd9a8"], codex: [{clipPath: GEM}, "#cdb0ff", "#f4eaff"],
  gemini: [{clipPath: STAR}, "#9db8ff", "#ffb3ea"], grok: [{clipPath: STAR}, "#ffd98a", "#ff7d8e"],
  deepseek: [{borderRadius: "50%"}, "#6fb1ff", "#d5ecff"],
};
looks.whale = looks.deepseek;

// x and y are the point on the screen, size is how large she is.
export function burst(who, x, y, count, size) {
  if (calm.matches) return;
  const [form, ...colours] = looks[who] ?? looks.claude;
  for (let n = 0; n < count; n++) {
    const spark = document.createElement("s"), way = (n + Math.random() * .7) / count * 2 * Math.PI, far = size * (.24 + Math.random() * .26), wide = size * (.055 + Math.random() * .06);
    Object.assign(spark.style, {position: "fixed", zIndex: 10, pointerEvents: "none", left: x - wide / 2 + "px", top: y - wide / 2 + "px", width: wide + "px", height: wide + "px", background: colours[n % 2], ...form});
    document.body.append(spark);
    const dx = Math.cos(way) * far, dy = Math.sin(way) * far - size * .08, turn = Math.random() * 300 - 150;
    // Out fast, then falling a little and fading.
    spark.animate([{transform: "scale(.3)", opacity: 1}, {transform: `translate(${dx}px,${dy}px) rotate(${turn}deg)`, opacity: 1, offset: .55},
      {transform: `translate(${dx * 1.15}px,${dy + size * .17}px) rotate(${turn * 1.4}deg) scale(.4)`, opacity: 0}],
    {duration: 520 + Math.random() * 260, easing: "cubic-bezier(.15,.7,.35,1)"}).finished.catch(() => {}).then(() => spark.remove());
  }
}
