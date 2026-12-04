/* Landing hero illustration: pastel coins drop one by one into three stacks that grow like a
   chart (short, taller, tallest), hold, then fade and start again.
   Every coin is stamped with the Pathfolio route mark (filled start, open destination). */
const Landing = (() => {
  const CYCLE = 11000;              // ms for one fill -> hold -> fade loop
  const STACKS = [                  // x position (% of scene), coins, colour theme
    { x: 21, n: 4, theme: "lilac" },
    { x: 50, n: 7, theme: "mint" },
    { x: 79, n: 10, theme: "peach" },
  ];
  const MARK = `<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M9 23c0-8 14-5 14-13" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/><circle cx="9" cy="23" r="3.2" fill="currentColor"/><circle cx="23" cy="9" r="3" fill="none" stroke="currentColor" stroke-width="2.6"/></svg>`;
  let built = false;

  const slice = (theme, i) =>
    `<div class="slice c-${theme}" style="--i:${i}"><i class="bot"></i><i class="edge"></i><b class="face">${MARK}</b></div>`;

  function build() {
    const scene = document.getElementById("coinScene");
    if (!scene || built) return;
    built = true;
    const html = [];
    STACKS.forEach((st, s) => {
      html.push(`<div class="stack" style="--x:${st.x}%;z-index:${10 + s}">${Array.from({ length: st.n }, (_, i) => slice(st.theme, i)).join("")}</div>`);
    });
    scene.insertAdjacentHTML("beforeend", html.join(""));
    animate(scene);
  }

  /* Coins drop round-robin over the stacks that still need one, so the stacks rise together and the
     tallest finishes last. One shared cycle keeps every coin in step. */
  function animate(scene) {
    const stacks = [...scene.querySelectorAll(".stack")].map((el) => [...el.querySelectorAll(".slice")]);
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;      // static, fully grown stacks
    const order = [];
    const max = Math.max(...stacks.map((s) => s.length));
    for (let i = 0; i < max; i++) stacks.forEach((s) => s[i] && order.push(s[i]));
    const fillEnd = 0.52, fall = 0.04;          // fill ~5.7s, full stacks on show ~4s, then fade
    order.forEach((el, k) => {
      const start = (k / order.length) * fillEnd;
      el.animate([
        { transform: "translateY(-420%)", opacity: 0, offset: 0 },
        { transform: "translateY(-420%)", opacity: 0, offset: start, easing: "cubic-bezier(.35,1.45,.55,1)" },
        { transform: "translateY(0)", opacity: 1, offset: start + fall },
        { transform: "translateY(0)", opacity: 1, offset: 0.91 },
        { transform: "translateY(18%)", opacity: 0, offset: 0.97 },
        { transform: "translateY(-420%)", opacity: 0, offset: 1 },
      ], { duration: CYCLE, iterations: Infinity });
    });
  }

  /* Sections below the hero rise in as they scroll into view (once each). Without
     IntersectionObserver, or with reduced motion, everything just stays visible. */
  function reveal() {
    if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const items = document.querySelectorAll("#view-landing .scroll-in");
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        e.target.classList.add("in");
        io.unobserve(e.target);
      });
    }, { threshold: 0.15, rootMargin: "0px 0px -8% 0px" });
    document.documentElement.classList.add("reveal-on");
    items.forEach((el) => io.observe(el));
  }

  function init() { build(); reveal(); }
  function draw() { build(); }
  return { init, draw };
})();
