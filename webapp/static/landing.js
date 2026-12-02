/* Landing hero: a finished plan, drawn with the same chart as the real plan page.
   Numbers are engine output for profiles/demo_sample.json (option "Core + Quality Stocks", goal $350k). */
const Landing = (() => {
  const ROWS = { 1: [46000, 51900, 56800, 48400], 3: [62200, 75900, 89000, 63900], 5: [79400, 101100, 124100, 77800],
    7: [97300, 127500, 162000, 90200], 10: [124000, 169700, 226400, 106200], 12: [143300, 200500, 274900, 115400],
    15: [172000, 249700, 357800, 127000], 17: [191100, 285800, 419300, 133500], 20: [222600, 344300, 525700, 141600],
    22: [244800, 385800, 606600, 145900], 25: [277000, 454900, 746700, 151000] };
  const BY_YEAR = Object.fromEntries(Object.entries(ROWS).map(([y, [bad, typical, good, contributed]]) => [y, { bad, typical, good, contributed }]));
  const HOLDINGS = [   // ticker, name, weight, logo file
    ["VEA", "Developed markets", "13.6%", "VANGUARD"], ["VTI", "Total US market", "10.8%", "VANGUARD"],
    ["SCHD", "US dividend equity", "9.8%", "SCHW"], ["LLY", "Eli Lilly", "2.0%", "LLY"],
  ];
  let timer = null;

  function draw() {
    const el = document.getElementById("sampleFan");
    if (el && el.clientWidth) Charts.fan(el, BY_YEAR, { initial: 40000, goal: 350000, height: 264 });
  }
  function init() {
    document.getElementById("sampleFoot").innerHTML = HOLDINGS.map(([tk, name, w, logo]) =>
      `<div class="sh"><span class="sh-logo"><img src="logos/${logo}.png" alt=""></span>
        <span class="sh-name"><b>${tk}</b><small>${name}</small></span><span class="sh-w">${w}</span></div>`).join("");
    addEventListener("resize", () => { clearTimeout(timer); timer = setTimeout(draw, 150); });
  }
  return { init, draw };
})();
