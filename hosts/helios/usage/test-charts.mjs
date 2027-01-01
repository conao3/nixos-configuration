import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

// Exercise the actual page script without starting its refresh loop.
const forbidden = new RegExp(["会社", "法人", ...(process.env.LLM_USAGE_FORBIDDEN_WORDS ?? "").split(",").filter(Boolean)].join("|"), "i");
const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
const elements = {};
const page = {
  document: {
    getElementById(id) {
      return (elements[id] ??= {});
    },
    addEventListener() {},
  },
  window: { addEventListener() {} },
  setInterval() {},
};
runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], page);

const hour = 3600000;
const end = Date.parse("2026-12-19T00:00:00Z");
const iso = (t) => new Date(t).toISOString();
const times = [end - 2 * hour, end - hour, end];
const sample = { period: 7 * 24 * hour, time: iso(end), reset: iso(end + hour), left: 0 };

test("both credit windows and weekly balances fall from full through half to empty", () => {
  const weekly = { ...sample, history: times.map((t, i) => [t, 100 - 50 * i]) };
  const meters = [weekly];
  for (const [limit, hours] of [
    [75, 24],
    [500, 168],
  ]) {
    const promo = page.promo({
      ...sample,
      limit,
      period: hours * hour,
      used: limit,
      usageHistory: times.map((t, i) => [t, (limit * i) / 2]),
    });
    assert.equal(promo.left, 0);
    assert.equal(promo.history[1][1], 50);
    meters.push(promo);
  }
  for (const data of meters) {
    const output = page.chart("Test", data);
    const coords = output
      .match(/<polyline points="([^"]+)"/)[1]
      .split(" ")
      .map(Number);
    const [full, half, empty] = coords.filter((_, i) => i % 2);
    assert(full < half && half < empty);
    assert.equal((full + empty) / 2, half);
    assert.equal(page.meter("test", "Test", "週間", data).value, "0%");
    assert.doesNotMatch(output, /NaN|undefined|Infinity/);
  }
});

const guide = (plot) => plot.match(/<path d="([^"]*)" fill="none" stroke="#b5bfcc"/)[1];

test("one measurement extends its guide back to 100% and fabricates no reading", () => {
  for (const data of [
    { ...sample, left: 25 },
    page.promo({ ...sample, period: 24 * hour, used: 10, limit: 75 }),
  ]) {
    const snapshot = JSON.stringify(data);
    const plot = page.chart("Test", data);
    // The window ends at the reading and starts one period earlier.
    assert(plot.includes(`${page.fmt(end - data.period)}〜${page.fmt(end)}`));
    assert.match(guide(plot), / 4\.00L317\.00 /);
    assert.deepEqual(
      Array.from(page.readings(data), (r) => Array.from(r)),
      [[end, data.left, end + hour]],
    );
    assert.equal(JSON.stringify(data), snapshot);
    assert.doesNotMatch(plot, /class="origin"/);
    assert.equal(guide(page.chart("Test", { ...data, reset: null })), "");
  }
});

test("round only displayed percentages, preserving readings and cents", () => {
  const promo = page.promo({ ...sample, limit: 75, used: 0.74 });
  const m = page.meter("duetDay", "Duet", "24時間", promo);
  assert.equal(m.value, "99%");
  assert.match(m.extra, /\$74\.26/);
  assert.equal(page.readings(promo)[0][1], (100 * (75 - 0.74)) / 75);
  assert.equal(page.percent(99.5), "100%");
});

test("Duet plan usage never creates an additional balance", () => {
  const now = Date.now();
  const claude = { ...sample, time: iso(now - 60000), reset: iso(now + hour), left: 15 };
  const duet = { time: claude.time, reset: claude.reset, used: 1 };
  const credit = { ...duet, used: 10, limit: 75, period: 24 * hour };
  assert.equal(page.promo(duet), null);
  const meters = page.buildMeters({
    claude,
    duet,
    duetDay: credit,
    duetWeek: { ...credit, limit: 500, period: sample.period },
  });
  assert.equal(meters.claude.value, "15%");
  assert.match(meters.claude.extra, /週間上限の 1%/);
  assert.equal(meters.duet, undefined);
  assert.equal(meters.duetDay.value, "87%");
  assert.equal(meters.duetWeek.value, "98%");
  assert.match(meters.duetDay.extra, /\$65\.00/);
  const missing = page.buildMeters({ claude, duet: { ...duet, error: true } });
  assert.equal(missing.claude.extra, "");
  assert.match(page.cell(missing.duetDay), /取得できません/);
});

test("collected values are shown as is and earlier plan expiry takes priority", () => {
  const data = { ...sample, left: 10, end: iso(end + hour / 2) };
  const row = (d) => page.meter("devin", "Devin", "週間", d);
  assert.match(row(data).next, /契約終了/);
  assert.doesNotMatch(row(data).next, /リセット/);
  assert.equal(row({ ...data, reset: iso(end - hour), end: iso(end - 1) }).value, "10%");
  assert.doesNotMatch(page.cell(row({ ...data, time: iso(end - 24 * hour) })), /古いデータ/);
  assert.match(page.cell(row({ ...data, error: true })), /古いデータ/);
});

test("Gemini app charts have their own five-hour and weekly windows", () => {
  const now = Date.now();
  const app = { ...sample, time: iso(now - 60000), reset: iso(now + hour) };
  const meters = page.buildMeters({
    geminiFiveHour: { ...app, period: 5 * hour, left: 99 },
    geminiWeek: { ...app, left: 100 },
    antigravity: { ...app, left: 0.27 },
  });
  assert.equal(meters.geminiFiveHour.value, "99%");
  assert.equal(meters.geminiWeek.value, "100%");
  assert.equal(meters.antigravity.value, "0%");
  for (const [m, hours] of [
    [meters.geminiFiveHour, 5],
    [meters.geminiWeek, 168],
  ]) {
    assert(page.cell(m).includes(`${page.fmt(now - 60000 - hours * hour)}〜`));
  }
  assert.doesNotMatch(
    page.cell(page.buildMeters({ antigravity: app }).geminiWeek),
    /class="chart"/,
  );
});

test("Notebook and Google AI credits use the standard reset pace and marker-free charts", () => {
  for (const [key, label, hours] of [
    ["notebookFiveHour", "Notebook", 5],
    ["notebookWeek", "Notebook", 168],
    ["googleAiCredits", "AI クレジット", 30 * 24],
  ]) {
    const period = hours * hour;
    const reset = end + period / 2;
    const data = {
      ...sample, period, reset: iso(reset), left: 50,
      history: [[end - hour, 60, reset], [end, 50, reset]],
      ...(key === "googleAiCredits" ? { remaining: 12500, limit: 25000 } : {}),
    };
    const meter = page.buildMeters({ [key]: data })[key];
    assert.match(page.cell(meter), new RegExp(label));
    assert.equal(meter.value, "50%");
    assert.equal(meter.next, page.fmt(reset, true, end) + " リセット");
    assert.equal(meter.tone, "var(--blue)");
    assert.equal(page.buildMeters({ [key]: { ...data, left: 49 } })[key].tone, "var(--red)");
    const chart = page.chart(label, data);
    assert(guide(chart));
    assert.match(chart, /<polyline/);
    assert.doesNotMatch(chart, /<circle/);
  }
  const full = page.buildMeters({
    googleAiCredits: { ...sample, left: 100, remaining: 25050, limit: 25000 },
  }).googleAiCredits;
  assert.equal(full.value, "100%");
  assert.equal(full.extra, "残り 25,050 / 25,000 クレジット");
});

test("provider columns keep their order and Dots uses capacity instead of a percentage", () => {
  const dots = { jobs: 2, capacity: 6, running: true, time: iso(end) };
  const meters = page.buildMeters({ dots });
  const groups = {};
  for (const [key, m] of Object.entries(meters)) (groups[m.company.name] ??= []).push(key);
  assert.deepEqual(Object.keys(groups), [
    "Host", "Anthropic", "OpenAI", "Google", "Boundless", "Meta",
    "Cognition", "AWS", "Cloudflare Main", "Cloudflare Sub",
    "Apple", "Expo", "Vercel", "Exa", "Modal", "ElevenLabs", "Fish Audio", "CloudFerro",
  ]);
  assert.deepEqual(groups, {
    Host: [
      "eosCpu", "eosMem", "heliosCpu", "heliosMem", "board", "t3Threads",
      "pickModelProvider", "pickModelClass",
    ],
    Anthropic: ["duetDay", "duetWeek", "claude"],
    OpenAI: ["codex", "dots"],
    Google: [
      "antigravity", "geminiFiveHour", "geminiWeek", "notebookFiveHour", "notebookWeek",
      "googleAiCredits", "gcp", "gcpCredit", "colab", "kaggleGpu",
    ],
    Boundless: ["boundlessRate", "boundlessBucket"],
    Meta: ["muse"],
    Cognition: ["devin"],
    AWS: ["awsPersonal", "awsCompany", "kiroMonthly", "kiroCredit"],
    "Cloudflare Main": ["cfWorkersMain", "cfAiMain"],
    "Cloudflare Sub": ["cfWorkersSub", "cfAiSub", "cfR2Sub"],
    Apple: ["xcodeCloud"],
    Expo: ["easBuildIos", "easBuildTotal"],
    Vercel: ["vercelGateway"],
    Exa: ["exa"],
    Modal: ["modal"],
    ElevenLabs: ["elevenLabs"],
    "Fish Audio": ["fishAudio"],
    CloudFerro: ["cloudferro"],
  });
  const out = page.cell(meters.dots);
  assert.equal(out.match(/class="busy"/g).length, 2);
  assert.equal(out.match(/<i[ >]/g).length, 6);
  assert.doesNotMatch(out, /class="chart"|%/);
  assert.equal(Object.values(groups).flat().length, 45);
  const { columns } = runInNewContext("({ columns: companyColumns })", page);
  assert.equal(columns.length, 5);
  assert.equal(columns.flat().length, 18);
  assert.deepEqual(Array.from(columns.flat()).sort(), Object.keys(groups).sort());
  assert.deepEqual(Array.from(columns[0]), ["Host", "Cognition"]);
  assert.deepEqual(Array.from(columns[1]), ["Anthropic", "OpenAI", "Meta", "Modal", "CloudFerro"]);
  assert.deepEqual(Array.from(columns[2]), ["Google"]);
  assert.deepEqual(Array.from(columns[3]), ["Boundless", "AWS", "Expo", "Exa", "Fish Audio"]);
  assert.deepEqual(Array.from(columns[4]), ["Cloudflare Main", "Cloudflare Sub", "Vercel", "Apple", "ElevenLabs"]);
  assert.deepEqual(
    Array.from(columns, (names) => names.reduce((n, name) => n + groups[name].length, 0)),
    [9, 8, 10, 10, 8],
  );
});

test("expanded history keeps its time labels", () => {
  const data = { ...sample, history: times.map((t, i) => [t, 100 - 50 * i]) };
  const m = page.meter("codex", "Codex", "週間", data);
  const expanded = page.plot(m, true);
  assert.match(expanded, /<polyline /);
  const start = page.fmt(end - data.period);
  assert.ok(expanded.includes(`<span>${start}</span><span>${page.fmt(end)}</span>`));
});

test("only balances strictly below even pace are red, before rounding", () => {
  const data = { ...sample, period: 5 * hour };
  const row = (left, reset = data.reset) =>
    page.meter("test", "Test", "5時間", { ...data, left, reset });
  assert.equal(row(19.99).value, "20%");
  assert.equal(row(19.99).tone, "var(--red)");
  assert.equal(row(20).tone, "var(--blue)");
  assert.equal(row(21).tone, "var(--blue)");
  assert.equal(row(2, iso(end + 60000)).tone, "var(--blue)");
  assert.equal(row(0, null).tone, "var(--blue)");
  const promo = page.promo({ ...data, limit: 75, used: 60 });
  assert.equal(row(promo.left).tone, "var(--blue)");
  const ag = page.meter(
    "antigravity",
    "AG",
    "週間",
    { ...sample, left: 70, short: 19.99, shortReset: data.reset },
    end,
  );
  assert.equal(ag.tone, "var(--blue)");
  assert.match(ag.extra, /var\(--red\)">20%/);
});

test("history changes color at the intersection and at a new cycle", () => {
  const changes = page.historyColors(
    [
      [0, 100],
      [20, 60],
      [60, 60],
      [100, 60],
      [110, 60],
    ],
    [
      { from: 0, to: 100, reset: 100 },
      { from: 100, to: 110, reset: 200 },
    ],
    100,
  );
  assert.deepEqual(
    Array.from(changes, (c) => [c.t, c.color]),
    [
      [0, "var(--blue)"],
      [0, "var(--red)"],
      [40, "var(--blue)"],
      [100, "var(--red)"],
    ],
  );
  const data = {
    ...sample,
    period: 5 * hour,
    history: [
      [end - 2 * hour, 70, end + hour],
      [end - hour, 30, end + hour],
      [end, 30, end + hour],
    ],
    left: 30,
  };
  const m = page.meter("example", "Test", "5時間", data);
  for (const expanded of [false, true]) {
    const graph = page.plot(m, expanded);
    const id = "history-example" + (expanded ? "-focus" : "");
    assert.ok(graph.includes('id="' + id + '"'));
    assert.equal(graph.split("url(#" + id + ")").length, 3);
    assert.match(
      graph,
      /stop-color="var\(--blue\)".*stop-color="var\(--red\)".*stop-color="var\(--blue\)"/,
    );
  }
});

test("the pace guide follows the reset collected with each row", () => {
  const at = (h, m = 0) => (h * 60 + m) * 60000;
  const P = 5 * hour;
  const rows = (list) => list.map(([h, m, u, r]) => [at(h, m), u, r]);
  const segments = (list) =>
    Array.from(page.paceSegments(rows(list), at(1, 30), at(6, 30), P), (s) => [
      s.from,
      s.to,
      s.reset,
    ]);
  const cases = {
    // 1. The previous reset falls inside the window.
    basic: [
      [
        [1, 30, 30, at(3)],
        [2, 0, 20, at(3)],
        [2, 30, 10, at(3)],
        [3, 0, 100, at(8)],
        [6, 30, 58, at(8)],
      ],
      [
        [at(1, 30), at(3), at(3)],
        [at(3), at(6, 30), at(8)],
      ],
    ],
    // 2. Readings start mid-window: extend the first reset back to 100%.
    lateStart: [
      [
        [4, 0, 92, at(8)],
        [6, 30, 62, at(8)],
      ],
      [
        [at(1, 30), at(3), null],
        [at(3), at(6, 30), at(8)],
      ],
    ],
    // 3. No reset was ever collected.
    noReset: [
      [
        [1, 30, 30, null],
        [3, 0, 100, null],
        [6, 30, 58, null],
      ],
      [[at(1, 30), at(6, 30), null]],
    ],
    // 4. The reset stops being collected: draw up to the last known reset only.
    lostReset: [
      [
        [1, 30, 60, at(5)],
        [4, 30, 12, at(5)],
        [5, 0, 100, null],
        [6, 30, 100, null],
      ],
      [
        [at(1, 30), at(5), at(5)],
        [at(5), at(6, 30), null],
      ],
    ],
    // 5. Idle at 100% without a reset until first use.
    idle: [
      [
        [1, 30, 10, at(2)],
        [2, 0, 100, null],
        [2, 30, 100, null],
        [3, 0, 100, at(8)],
        [6, 30, 58, at(8)],
      ],
      [
        [at(1, 30), at(2), at(2)],
        [at(2), at(3), null],
        [at(3), at(6, 30), at(8)],
      ],
    ],
    // 6. An early reset: the old guide stops before 0% and never extends back.
    earlyReset: [
      [
        [1, 30, 30, at(3)],
        [2, 0, 18, at(3)],
        [2, 30, 100, at(7, 30)],
        [6, 30, 52, at(7, 30)],
      ],
      [
        [at(1, 30), at(2, 30), at(3)],
        [at(2, 30), at(6, 30), at(7, 30)],
      ],
    ],
    // 6b. Two early resets.
    twoEarlyResets: [
      [
        [1, 30, 30, at(3)],
        [2, 0, 18, at(3)],
        [2, 30, 100, at(7, 30)],
        [3, 30, 88, at(7, 30)],
        [4, 0, 100, at(9)],
        [6, 30, 70, at(9)],
      ],
      [
        [at(1, 30), at(2, 30), at(3)],
        [at(2, 30), at(4), at(7, 30)],
        [at(4), at(6, 30), at(9)],
      ],
    ],
    // 7. A gap between readings keeps the earlier reset until it passes.
    gap: [
      [
        [1, 30, 30, at(3)],
        [2, 30, 10, at(3)],
        [3, 30, 94, at(8)],
        [5, 30, 70, at(8)],
        [6, 30, 58, at(8)],
      ],
      [
        [at(1, 30), at(3), at(3)],
        [at(3), at(6, 30), at(8)],
      ],
    ],
    // A row before the window still provides the reset at the left edge.
    beforeWindow: [
      [
        [1, 0, 40, at(3)],
        [4, 0, 92, at(8)],
        [6, 30, 62, at(8)],
      ],
      [
        [at(1, 30), at(3), at(3)],
        [at(3), at(6, 30), at(8)],
      ],
    ],
  };
  for (const [name, [list, expected]] of Object.entries(cases))
    assert.deepEqual(segments(list), expected, name);
  // Rows written before resets were collected have only two columns.
  assert.deepEqual(
    segments([
      [1, 30, 30],
      [4, 0, 92, at(8)],
      [6, 30, 62, at(8)],
    ]),
    [
      [at(1, 30), at(3), null],
      [at(3), at(6, 30), at(8)],
    ],
  );
  // A reading exactly at the reset starts the new cycle at 100%.
  const [, next] = page.paceSegments(
    rows([
      [1, 30, 30, at(3)],
      [3, 0, 100, at(8)],
      [6, 30, 58, at(8)],
    ]),
    at(1, 30),
    at(6, 30),
    P,
  );
  assert.equal(page.paceAt(next, at(3), P), 100);
  assert.equal(page.paceAt(next, at(6, 30), P), 30);
});

test("the chart draws one dashed piece per reset and colors against it", () => {
  const P = 5 * hour;
  const t0 = end - P;
  const data = {
    period: P,
    time: iso(end),
    left: 52,
    reset: iso(t0 + 6 * hour),
    history: [
      [t0, 30, t0 + 1.5 * hour],
      [t0 + 0.5 * hour, 18, t0 + 1.5 * hour],
      [t0 + hour, 100, t0 + 6 * hour],
    ],
  };
  const plot = page.chart("Test", data);
  assert.equal(guide(plot).match(/M/g).length, 2);
  assert.doesNotMatch(plot, /NaN|undefined|Infinity/);
  // 18% is below the old guide (20%) and the new cycle starts above its guide.
  assert.match(plot, /stop-color="var\(--red\)".*stop-color="var\(--blue\)"/);
});

test("resets synthesize 100% (or full budget) at the reset timestamp without fabricating jitter", () => {
  const P = 5 * hour;
  const t0 = end - P;
  // Scheduled reset passed between 80% and 94%: hold 80% to reset, jump to 100%, then drop to 94%.
  const r0 = t0 + 2 * hour;
  const r1 = r0 + P;
  const filled = Array.from(
    page.fillResetPoints([[r0 - 60000, 80, r0], [r0 + 14 * 60000, 94, r1]], P, 100),
    (row) => Array.from(row),
  );
  assert.deepEqual(filled, [
    [r0 - 60000, 80, r0],
    [r0, 80, r0],
    [r0, 100, r1],
    [r0 + 14 * 60000, 94, r1],
  ]);
  const plot = page.chart("Gemini", {
    period: P, time: iso(end), left: 76, reset: iso(r1),
    history: [[t0, 85, r0], [r0 - 60000, 80, r0], [r0 + 14 * 60000, 94, r1]],
  });
  // 100% maps to y = 4.00 at the reset timestamp.
  assert(plot.includes(" 4.00 "));
  assert.doesNotMatch(plot, /NaN|undefined|Infinity/);

  // Idle gap between r0 and the start of the next cycle stays flat at 100%.
  const r2 = r0 + hour + P;
  const withIdle = Array.from(
    page.fillResetPoints([[r0 - 60000, 15, r0], [r0 + 90 * 60000, 90, r2]], P, 100),
    (row) => Array.from(row),
  );
  assert.deepEqual(withIdle, [
    [r0 - 60000, 15, r0],
    [r0, 15, r0],
    [r0, 100, null],
    [r0 + hour, 100, r2],
    [r0 + 90 * 60000, 90, r2],
  ]);

  // Small API reset-timestamp jitter (< 5m) does not fabricate a fake reset.
  const jitter = Array.from(
    page.fillResetPoints([[t0, 99, t0 + P], [t0 + 15 * 60000, 98, t0 + P + 3000]], P, 100),
    (row) => Array.from(row),
  );
  assert.equal(jitter.length, 2);

  // A reset just before the window left edge anchors the left edge from 100%, not the old cycle.
  const beforeReset = t0 - 10 * 60000;
  const leftEdge = page.chartWindow(
    page.fillResetPoints([[beforeReset - 10 * 60000, 10, beforeReset], [t0 + 10 * 60000, 80, beforeReset + P]], P, 100),
    P, end,
  );
  assert.deepEqual(Array.from(leftEdge.samples[0]), [t0, 90, beforeReset + P]);

  // Budget charts (AWS / GCP) refill to full budget at UTC 1st reset.
  const month = 30 * 24 * hour;
  const m0 = end - 10 * 24 * hour;
  const awsFilled = Array.from(
    page.fillResetPoints([[m0 - hour, 0.5, m0], [m0 + hour, 9.8, m0 + month]], month, 10),
    (row) => Array.from(row),
  );
  assert.deepEqual(awsFilled, [
    [m0 - hour, 0.5, m0],
    [m0, 0.5, m0],
    [m0, 10, m0 + month],
    [m0 + hour, 9.8, m0 + month],
  ]);
});

const boundless = { time: iso(end), reset: null, period: 5 * hour, refill: 3 };
const start5h = end - 5 * hour;
const labels5h = `<span>${page.fmt(start5h)}</span><span>${page.fmt(end)}</span>`;
const crossing = '<stop offset="0.5" stop-color="var(--blue)"/><stop offset="0.5" stop-color="var(--red)"/>';

test("Boundless net rate assumes constant refill in cents/min and warns below zero", () => {
  const meter = (rate, refill = 3) =>
    page.buildMeters({ boundlessRate: { ...boundless, rate, refill } }).boundlessRate;
  assert.equal(meter(0).value, "+5.0¢/分");
  assert.equal(meter(0).tone, "var(--blue)");
  assert.equal(meter(3).value, "0.0¢/分");
  assert.equal(meter(3).tone, "var(--blue)");
  assert.equal(meter(3.25).value, "-0.4¢/分");
  assert.equal(meter(3.25).tone, "var(--red)");
  assert.equal(meter(3.25).next, "回復 5¢/分 ($3/時)、15分平均");
  assert.equal(meter(3.25).extra, "消費 5.4¢/分");
  assert.equal(meter(0, 9).value, "+15.0¢/分");
  assert(meter(undefined).missing);
  assert(meter(3, 0).missing);
});

test("Boundless net rate crosses zero and rescales to deep bursts", () => {
  const d = { ...boundless, rate: 4, rateHistory: [[start5h - 1, 99, null], [start5h, 2, null]] };
  const plot = page.plot(page.buildMeters({ boundlessRate: d }).boundlessRate, true);
  assert(plot.includes(labels5h));
  assert.equal(guide(plot), "M3 32.00H317");
  assert(plot.includes('stroke-dasharray="3 3"'));
  assert(plot.includes(crossing));
  // net goes from +1/60 (above zero, blue) to -1/60 (below zero, red).
  assert(plot.includes('points="3.00 22.67 317.00 41.33"'));
  assert.equal(d.rateHistory.length, 2);
  const peak = page.rateChart("Rate", { ...d, rate: 12 });
  assert.equal(guide(peak), "M3 17.02H317");
  assert(peak.includes('317.00 56.09"'));
  assert.equal(page.rateReadings({ ...d, rateHistory: [[end, 4, null]] }).length, 1);
});

test("Boundless bucket shows the balance and crosses 20% without a cycle guide", () => {
  const meter = (used, limit = 6, fullAt) => page.buildMeters({
    boundlessBucket: {
      ...boundless, used, limit, refill: limit / 2, fullAt,
      usageHistory: [[start5h - 1, 0, null], [start5h, 4.2, null]],
    },
  }).boundlessBucket;
  const fullAt = iso(end + hour);
  const jar = meter(3, 6, fullAt);
  assert.equal(jar.value, "50%");
  assert.equal(jar.extra, "残り $3.00 / $6");
  assert.equal(jar.next, page.fmt(fullAt) + " 満タン、回復 5¢/分");
  assert.equal(meter(0).next, "満タン、回復 5¢/分");
  assert.equal(meter(3).next, "回復 5¢/分");
  assert.equal(meter(9, 18).next, "回復 15¢/分");
  for (const limit of [6, 18]) {
    assert.equal(meter(limit * 80 / 100, limit).tone, "var(--blue)");
    const low = meter(limit * 0.8001, limit);
    assert.equal(low.value, "20%");
    assert.equal(low.tone, "var(--red)");
  }
  const plot = page.plot(meter(5.4), true);
  assert.equal(guide(plot), "");
  assert(plot.includes(labels5h));
  assert(plot.includes(crossing));
  assert(plot.includes('points="3.00 43.20 317.00 54.40"'));
});

test("Colab shows units, current assignments, low threshold fallback, and monthly expiry pace", () => {
  const meter = (balance, props = {}) =>
    page.buildMeters({ colab: { time: iso(end), balance, ...props } }).colab;
  const idle = meter(2502.65);
  assert.equal(idle.value, "2,503 CU");
  assert.equal(idle.next, "月 2,000 CU 付与、稼働 0 件");
  assert.equal(idle.extra, "残高 2502.65 CU");
  assert.equal(meter(200, { assignments: 2, rate: 3.5 }).next, "稼働 2 件、3.50 CU/時");
  assert.equal(meter(200).tone, "var(--blue)");
  assert.equal(meter(199.99).tone, "var(--red)");
  assert(meter(-1).missing);
  const balanceHistory = [[end - 30 * 24 * hour, 300, null]];
  const plot = page.plot(meter(100, { balanceHistory }), true);
  assert.equal(guide(plot), "");
  assert(plot.includes(crossing));
  assert(plot.includes("の残高推移"));
  assert(page.plot(idle).includes('317.00 9.09"'));
  assert.equal(balanceHistory.length, 1);

  const period = 31 * 24 * hour;
  const reset = end + period * 0.5;
  const paced = (balance, props = {}) => meter(balance, {
    period, reset: iso(reset),
    balanceHistory: [[end - 2 * hour, 2000, reset]],
    ...props,
  });
  const half = paced(1000);
  assert.equal(half.next, `${page.fmt(reset, true, end)} 失効`);
  assert.equal(half.extra, "残高 1000.00 CU / 月 2,000 CU、均等目安 1,000 CU");
  assert.equal(half.tone, "var(--blue)");
  assert.equal(paced(999.99).tone, "var(--red)");
  assert.equal(
    paced(1000, { assignments: 2, rate: 3.5 }).next,
    `稼働 2 件、3.50 CU/時、${page.fmt(reset, true, end)} 失効`,
  );
  // Near expiry, pace drops below the 200 CU no-reset fallback and governs the color.
  assert.equal(paced(100, { reset: iso(end + period * 0.02) }).tone, "var(--blue)");
  const pacedPlot = page.plot(half, true);
  assert.match(guide(pacedPlot), /^M[\d.]+ [\d.]+L317\.00 [\d.]+$/);
  assert.doesNotMatch(pacedPlot, /NaN|undefined|Infinity|<circle/);
});

test("Board shows stacked Running and Open task counts as Run / Task", () => {
  const d = { time: iso(end), open: 4, running: 1, blocked: 2, boardHistory: [[end - hour, 2, 3]] };
  const m = page.buildMeters({ board: d }).board;
  assert(page.cell(m).includes("Run / Task"));
  assert.equal(m.value.replace(/<[^>]+>/g, ""), "1 / 5");
  assert.match(m.extra, /Running 1.*Open 4.*計 5.*Blocked 2/);
  assert.doesNotMatch(page.buildMeters({ board: { ...d, blocked: 0 } }).board.extra, /Blocked/);
  for (const markup of [page.cell(m), page.focusItem(m, false)]) {
    assert.equal(markup.match(/<svg/g).length, 1);
    assert.equal(markup.match(/<polygon/g).length, 2);
    assert.equal(markup.match(/<polyline/g).length, 2);
    assert(markup.includes('points="303.92 60 303.92 37.60 317.00 15.20 317.00 60" fill="var(--blue)"'));
    assert(markup.includes('points="303.92 4.00 317.00 4.00 317.00 15.20 303.92 37.60" fill="#7ee787"'));
    assert(markup.includes('<polyline points="303.92 4.00 317.00 4.00" fill="none" stroke="#7ee787"'));
    assert(markup.includes('<polyline points="303.92 37.60 317.00 15.20" fill="none" stroke="var(--blue)"'));
    assert.doesNotMatch(markup, /<polygon points="[^"]* 64"/);
    assert.doesNotMatch(markup, /<circle/);
  }
  assert.doesNotMatch(page.plot(page.buildMeters({ claude: { ...sample, left: 0, history: [[end, 0, null]] } }).claude), /<polygon points="[^"]* 64"/);
  assert.equal(d.boardHistory.length, 1);
  assert.equal(page.validReading("board", { ...d, running: -1 }), false);
});

test("T3 Code stacks Running on top of Waiting and Done as Run / Wait / Done", () => {
  const d = {
    time: iso(end), period: 86400000, running: 2, waiting: 1, done: 1,
    helios: [2, 1, 1], eos: [0, 0, 0],
    t3History: [[end - 2 * hour, 1, 0, 0], [end - hour, 3, 2, 2]],
  };
  const m = page.buildMeters({ t3Threads: d }).t3Threads;
  assert(page.cell(m).includes("Run / Wait / Done"));
  assert.equal(m.value.replace(/<[^>]+>/g, ""), "2 / 1 / 1");
  assert.equal(m.tone, "var(--blue)");
  assert.equal(m.next, "直近24時間");
  assert.match(m.extra, /Running 2.*Waiting 1.*Done 1.*計 4/);
  assert.match(m.extra, /Helios 2\/1\/1、Eos 0\/0\/0/);
  assert.equal(page.validReading("t3Threads", { ...d, running: -1 }), false);
  assert.equal(page.validReading("t3Threads", { ...d, done: -1 }), false);
  assert.equal(page.validReading("t3Threads", { ...d, waiting: -1 }), false);
  assert.equal(page.validReading("t3Threads", { ...d, waiting: null }), true);
  for (const markup of [page.cell(m), page.focusItem(m, false)]) {
    assert.equal(markup.match(/<svg/g).length, 1);
    assert.equal(markup.match(/<polygon/g).length, 3);
    assert.equal(markup.match(/<polyline/g).length, 3);
    assert.doesNotMatch(markup, /<circle/);
    assert.doesNotMatch(markup, /<polygon points="[^"]* 64"/);
    assert(markup.includes('points="290.83 60 290.83 60.00 303.92 44.00 317.00 52.00 317.00 60" fill="var(--blue)" opacity=".16"'));
    assert(markup.includes('points="290.83 60.00 303.92 28.00 317.00 44.00 317.00 52.00 303.92 44.00 290.83 60.00" fill="#f0a35e" opacity=".24"'));
    assert(markup.includes('points="290.83 52.00 303.92 4.00 317.00 28.00 317.00 44.00 303.92 28.00 290.83 60.00" fill="#7ee787" opacity=".24"'));
    assert(markup.includes('<polyline points="290.83 52.00 303.92 4.00 317.00 28.00" fill="none" stroke="#7ee787"'));
    assert(markup.includes('<polyline points="290.83 60.00 303.92 28.00 317.00 44.00" fill="none" stroke="#f0a35e"'));
    assert(markup.includes('<polyline points="290.83 60.00 303.92 44.00 317.00 52.00" fill="none" stroke="var(--blue)"'));
    assert(markup.indexOf("<polyline") > markup.lastIndexOf("<polygon"));
    // Polylines draw top-down so a zero-thickness upper band never leaves a phantom line.
    const strokes = [...markup.matchAll(/<polyline points="[^"]*" fill="none" stroke="([^"]+)"/g)]
      .map(([, stroke]) => stroke);
    assert.deepEqual(strokes, ["#7ee787", "#f0a35e", "var(--blue)"]);
  }
  const expanded = page.plot(m, true);
  assert(expanded.includes(`<span>${page.fmt(end - 24 * hour)}</span><span>${page.fmt(end)}</span>`));
  const flat = page.buildMeters({
    t3Threads: { time: iso(end), running: 0, done: 1, t3History: [] },
  }).t3Threads;
  const flatPlot = page.plot(flat);
  assert(flatPlot.includes('<polyline points="317.00 46.00" fill="none" stroke="var(--blue)"'));
  assert.equal(d.t3History.length, 2);
  const split = page.buildMeters({
    t3Threads: { time: iso(end), period: 86400000, running: 7, waiting: 0, done: 16,
                 helios: [7, 0, 14], eos: [0, 0, 2], t3History: [[end, 7, 0, 16]] },
  }).t3Threads;
  assert.equal(split.value.replace(/<[^>]+>/g, ""), "7 / 0 / 16");
  assert.equal(split.next, "直近24時間");
  assert.match(split.extra, /計 23/);
  assert.match(split.extra, /Helios 7\/0\/14、Eos 0\/0\/2/);
  assert.doesNotMatch(split.extra, /オフライン/);
  // Legacy 2-element per-host counts [running, done] read as waiting 0.
  const legacyHost = page.buildMeters({
    t3Threads: { time: iso(end), period: 86400000, running: 7, done: 16,
                 helios: [7, 14], eos: [0, 2], t3History: [[end, 7, 0, 16]] },
  }).t3Threads;
  assert.match(legacyHost.extra, /Helios 7\/0\/14、Eos 0\/0\/2/);
  const offline = page.buildMeters({
    t3Threads: { time: iso(end), period: 86400000, running: 7, waiting: 0, done: 16,
                 helios: [7, 0, 14], eos: [0, 0, 2], eosOffline: true, t3History: [[end, 7, 0, 16]] },
  }).t3Threads;
  assert.equal(offline.next, "直近24時間 (Eos オフライン)");
  assert.match(offline.extra, /Helios 7\/0\/14、Eos オフライン/);
  assert.doesNotMatch(offline.extra, /Eos 0\/0\/2/);
  // Readings without a per-host breakdown keep the plain total display.
  const legacy = page.buildMeters({ t3Threads: { time: iso(end), running: 1, done: 2, t3History: [] } }).t3Threads;
  assert.match(legacy.extra, /計 3/);
  assert.doesNotMatch(legacy.extra, /Helios/);
  // Legacy 3-element t3History rows [at, running, done] render with waiting 0.
  const old = page.buildMeters({
    t3Threads: { time: iso(end), period: 86400000, running: 2, done: 1,
                 t3History: [[end - 2 * hour, 1, 0], [end - hour, 3, 2]] },
  }).t3Threads;
  assert.equal(old.value.replace(/<[^>]+>/g, ""), "2 / 0 / 1");
  const oldPlot = page.plot(old);
  assert.equal(old.ceil, undefined);
  // Waiting stays zero, so the amber top edge coincides with the done edge.
  const edges = [...oldPlot.matchAll(/<polyline points="([^"]+)" fill="none" stroke="([^"]+)"/g)]
    .map(([, points]) => points);
  assert.equal(edges[1], edges[2]);
  assert(edges.includes("290.83 60.00 303.92 37.60 317.00 48.80"));
});

test("Pick Model shows stacked hourly provider and class bars", () => {
  const startHour = end - 23 * hour;
  const emptyProviderBins = () => Array.from({ length: 24 }, (_, i) => [startHour + i * hour, 0, 0, 0, 0, 0]);
  const emptyClassBins = () => Array.from({ length: 24 }, (_, i) => [startHour + i * hour, 0, 0, 0, 0, 0, 0]);
  const providerHistory = emptyProviderBins();
  providerHistory[22][2] = 1; // codex in the 23rd hour
  providerHistory[23][1] = 1; // claude in the last hour
  providerHistory[23][3] = 2; // boundless in the last hour
  const classHistory = emptyClassBins();
  classHistory[23][1] = 1; // fable
  classHistory[23][5] = 1; // write
  classHistory[23][6] = 1; // other
  const shared = {
    time: iso(end), period: 86400000, total: 3, recentTotal: 3, fallback: 1,
    topRoutes: [["sonnet-boundless", 2], ["opus-codex", 1]],
    recentRoutes: [["sonnet-boundless", 2], ["opus-codex", 1]],
  };
  const provider = {
    ...shared,
    keys: ["claude", "codex", "boundless", "gemini", "other"],
    totals: [1, 1, 2, 0, 0], recentTotals: [1, 1, 2, 0, 0],
    pickHistory: providerHistory,
  };
  const klass = {
    ...shared,
    keys: ["fable", "opus", "sonnet", "haiku", "write", "other"],
    totals: [1, 0, 0, 0, 1, 1], recentTotals: [1, 0, 0, 0, 1, 1],
    pickHistory: classHistory,
  };
  const meters = page.buildMeters({ pickModelProvider: provider, pickModelClass: klass });
  const m = meters.pickModelProvider;
  assert(page.cell(m).includes("Provider"));
  assert.equal(m.value, "3 件");
  assert.equal(m.tone, "#dce5ea");
  assert.equal(m.next, "直近1時間 3 件、FB 33%");
  assert.equal(m.extra,
    '<span style="color:#f0a35e">Claude 1 (33%)</span>　<span style="color:#72bbff">Codex 1 (33%)</span>' +
    '　<span style="color:#c59dff">Boundless 2 (67%)</span>　直近1h: sonnet-boundless 2、opus-codex 1');
  assert.equal(meters.pickModelClass.extra,
    '<span style="color:#f07a7a">Fable 1 (33%)</span>　<span style="color:#c59dff">Write 1 (33%)</span>' +
    '　<span style="color:#8f9fa7">Other 1 (33%)</span>　直近1h: sonnet-boundless 2、opus-codex 1');
  assert.equal(page.validReading("pickModelProvider", { ...provider, total: -1 }), false);
  assert.equal(page.validReading("pickModelProvider", { ...provider, keys: null }), false);
  assert.equal(page.validReading("pickModelProvider", { ...provider, totals: null }), false);
  assert.equal(page.validReading("pickModelClass", klass), true);
  // Zero-event breakdown omits the fallback percentage and keeps a plain count.
  const idle = page.buildMeters({
    pickModelProvider: { ...provider, total: 0, recentTotal: 0, fallback: 0,
                         totals: [0, 0, 0, 0, 0], recentRoutes: [] },
  }).pickModelProvider;
  assert.equal(idle.value, "0 件");
  assert.equal(idle.next, "直近1時間 0 件");
  assert.equal(idle.extra, "");

  const rectsOf = (markup) => [...markup.matchAll(
    /<rect x="([^"]+)" y="([^"]+)" width="([^"]+)" height="([^"]+)" fill="([^"]+)" opacity="\.9"\/>/g,
  )].map(([, x, y, w, h, fill]) => ({ x: +x, y: +y, w: +w, h: +h, fill }));
  const plot = page.plot(m);
  assert.match(plot, /<path d="M3 4H317 M3 32H317 M3 60H317" stroke="#344447" stroke-width="\.65"\/>/);
  assert.doesNotMatch(plot, /<circle|y="64/);
  const rects = rectsOf(plot);
  assert.equal(rects.length, 3);
  // One codex bar in the 23rd hour anchored to the baseline.
  assert.deepEqual(rects[0], { x: 291.82, y: 46, w: 9.36, h: 14, fill: "#72bbff" });
  assert.equal(rects[0].y + rects[0].h, 60);
  // Claude below Boundless in the last hour, stacked contiguously upward from 60.
  assert.deepEqual(rects[1], { x: 304.82, y: 46, w: 9.36, h: 14, fill: "#f0a35e" });
  assert.equal(rects[1].y + rects[1].h, 60);
  assert.deepEqual(rects[2], { x: 304.82, y: 18, w: 9.36, h: 28, fill: "#c59dff" });
  assert.equal(rects[2].y + rects[2].h, rects[1].y);
  const expanded = page.plot(m, true);
  assert(expanded.includes(`<span>${page.fmt(startHour)}</span><span>${page.fmt(startHour + 24 * hour)}</span>`));
  const classRects = rectsOf(page.plot(meters.pickModelClass));
  assert.deepEqual(classRects.map((r) => [r.y, r.h, r.fill]), [
    [46, 14, "#f07a7a"], [32, 14, "#c59dff"], [18, 14, "#8f9fa7"],
  ]);
  for (const markup of [page.cell(m), page.focusItem(m, false)]) {
    assert.equal(markup.match(/<svg/g).length, 1);
    assert.doesNotMatch(markup, /<circle|y="64/);
  }
  assert.equal(page.plot(page.buildMeters({ pickModelProvider: { ...provider, pickHistory: [] } }).pickModelProvider), "");
});

test("host usage plots utilization upward, warns above 80% and retains offline readings", () => {
  for (const key of ["eosMem", "eosCpu", "heliosMem", "heliosCpu"]) {
    const meter = (left, offline = false) => page.buildMeters({
      [key]: {
        ...sample, period: hour, reset: null, left, usedPercent: 100 - left, offline, error: offline,
        history: [[end - 60000, 35, null], [end, left, null]],
      },
    })[key];
    for (const [left, color] of [[20, "blue"], [19.9, "red"]]) {
      const m = meter(left);
      assert.equal(m.value, "80%");
      assert.equal(m.extra, "空き 20%");
      assert.equal(m.next, "直近1時間");
      assert.equal(m.tone, `var(--${color})`);
      const svg = page.plot(m);
      assert.equal(guide(svg), "");
      assert.match(svg, /の使用率推移/);
      const ys = svg.match(/<polyline points="([^"]+)"/)[1].split(" ").map(Number).filter((_, i) => i % 2);
      assert(ys[0] > ys[1], "higher usage (80% vs 65%) should plot higher (smaller SVG y)");
      assert.doesNotMatch(page.cell(m) + page.focusItem(m, false), /<circle/);
    }
    const old = meter(37, true);
    assert.equal(old.value, "63%");
    assert.equal(old.extra, "空き 37%");
    for (const markup of [page.cell(old), page.focusItem(old, false)]) {
      assert.match(markup, /オフライン/);
      assert.doesNotMatch(markup, /古いデータ/);
    }
  }
});

test("Fish Audio without a reset uses the raw 20% threshold and no guide", () => {
  const meter = (left) => page.buildMeters({
    fishAudio: { ...sample, period: 30 * 24 * hour, reset: null, left, balance: Math.round(left * 80), total: 8000 },
  }).fishAudio;
  const low = meter(19.99);
  assert.equal(low.value, "20%");
  assert.equal(low.next, "月間無料枠（リセット日時非公開）");
  assert.equal(low.tone, "var(--red)");
  assert.equal(meter(20).tone, "var(--blue)");
  assert.equal(guide(page.plot(low)), "");
  assert.match(page.plot(low), /stroke="var\(--red\)"/);
  assert.match(page.plot(meter(20)), /stroke="var\(--blue\)"/);
});

test("weekly and monthly quotas use their reset for pace", () => {
  for (const [key, days, fields, extra] of [
    ["xcodeCloud", 31, { left: 75, limitHours: 25, usedHours: 6.25, runs: 4 }, "残り 18.8h / 25h (当月 4 回)"],
    ["kaggleGpu", 7, { left: 75, limitHours: 60, usedHours: 15 }, "残り 45.0h / 60h"],
    ["elevenLabs", 31, { left: 75, remaining: 7500, limit: 10000 }, "残り 7,500 / 10,000 クレジット"],
    ["fishAudio", 30, { left: 75, balance: 6000, total: 8000 }, "残り 6,000 / 8,000 クレジット"],
    ["modal", 31, { used: 7.5, limit: 30 }, "残り $22.50 / $30"],
  ]) {
    const period = days * 24 * hour;
    const meter = (fraction) => page.buildMeters({
      [key]: { time: iso(end), period, reset: iso(end + period * fraction), ...fields },
    })[key];
    assert.equal(meter(0.75).next, page.fmt(end + period * 0.75, true, end) + " リセット");
    assert.equal(meter(0.75).extra, extra);
    assert.equal(meter(0.75).value, "75%");
    assert.equal(meter(0.75).tone, "var(--blue)");
    assert.equal(meter(0.76).tone, "var(--red)");
    assert(guide(page.plot(meter(0.75))));
  }
});

test("Expo EAS Build iOS and total quotas use their own monthly limits and reset pace", () => {
  const period = 31 * 24 * hour;
  const reset = end + period * 0.5;
  const ios = {
    time: iso(end), period, reset: iso(reset), left: (100 * (15 - 13)) / 15,
    usedIos: 13, limitIos: 15, usedTotal: 13, limitTotal: 30,
  };
  const total = {
    time: iso(end), period, reset: iso(reset), left: (100 * (30 - 13)) / 30,
    usedTotal: 13, limitTotal: 30, waived: 3,
  };
  const meters = page.buildMeters({ easBuildIos: ios, easBuildTotal: total });
  const mi = meters.easBuildIos, mt = meters.easBuildTotal;
  assert.equal(mi.company.name, "Expo");
  assert.equal(mt.company.name, "Expo");
  assert.equal(mi.title, "EAS Build iOS (月間)");
  assert.equal(mt.title, "EAS Build 合計 (月間)");
  assert.equal(mi.value, "13%");
  assert.equal(mt.value, "57%");
  assert.equal(mi.tone, "var(--red)");
  assert.equal(mt.tone, "var(--blue)");
  assert.equal(mi.next, page.fmt(reset, true, end) + " リセット");
  assert.equal(mt.next, page.fmt(reset, true, end) + " リセット");
  assert.equal(mi.extra, "残り 2 / 15 回 (使用 13 回)　合計 13 / 30 回");
  assert.equal(mt.extra, "残り 17 / 30 回 (使用 13 回)　失敗免除 3 回");
  assert.deepEqual(Array.from(page.selectService("easBuildIos")), ["easBuildIos"]);
  assert.deepEqual(Array.from(page.selectService("easBuildTotal", true)), ["easBuildIos", "easBuildTotal"]);
  assert.deepEqual(Array.from(page.removeSelected("easBuildIos")), ["easBuildTotal"]);
  for (const m of [mi, mt]) {
    const cell = page.cell(m);
    assert.match(cell, /EAS Build/);
    assert.doesNotMatch(cell, /<circle|NaN|undefined|Infinity/);
    for (const expanded of [false, true]) {
      const plot = page.plot(m, expanded);
      assert.match(plot, /<polyline/);
      assert(guide(plot));
      assert.doesNotMatch(plot, /<circle|NaN|undefined|Infinity/);
    }
    const focus = page.focusItem(m, true);
    assert.match(focus, new RegExp(`data-focus="${m.key}"`));
    assert.match(focus, new RegExp(`data-remove="${m.key}"`));
  }
  elements.detail = { style: { setProperty() {} }, querySelector: () => ({}), showModal() {} };
  page.showDetails(mi);
  assert.match(elements.detail.innerHTML, /EAS Build iOS/);
  assert.match(elements.detail.innerHTML, /15 回/);
  assert.doesNotMatch(elements.detail.innerHTML, forbidden);
  page.showDetails(mt);
  assert.match(elements.detail.innerHTML, /30 回/);
  assert.doesNotMatch(elements.detail.innerHTML, forbidden);
  const low = page.buildMeters({ easBuildIos: { ...ios, left: 49.99 } }).easBuildIos;
  const high = page.buildMeters({ easBuildIos: { ...ios, left: 50 } }).easBuildIos;
  assert.equal(low.tone, "var(--red)");
  assert.equal(high.tone, "var(--blue)");
});

test("multi-select supports Ctrl/Cmd additive clicks, mobile toggle mode, and per-card removal", () => {
  assert.deepEqual(Array.from(page.selectService("codex")), ["codex"]);
  // Additive click appends and toggles off without emptying selection.
  assert.deepEqual(Array.from(page.selectService("claude", true)), ["codex", "claude"]);
  assert.deepEqual(Array.from(page.selectService("codex", true)), ["claude"]);
  assert.deepEqual(Array.from(page.selectService("claude", true)), ["claude"]);
  // Toggle mode makes ordinary taps additive.
  page.selectService("boundlessRate", true);
  assert.deepEqual(Array.from(page.removeSelected("claude")), ["boundlessRate"]);
  assert.deepEqual(Array.from(page.removeSelected("boundlessRate")), ["boundlessRate"]);
  // Rendering two focus items produces removable cards with distinct gradient IDs.
  const built = page.buildMeters({
    claude: { ...sample, left: 60 },
    codex: { ...sample, left: 40 },
  });
  const first = page.focusItem(built.claude, true);
  const second = page.focusItem(built.codex, true);
  assert.match(first, /data-remove="claude"/);
  assert.match(second, /data-remove="codex"/);
  assert.doesNotMatch(page.focusItem(built.claude, false), /data-remove=/);
});

test("GCP refills $5 monthly and uses post-credit charges for pace", () => {
  const start = Date.parse("2026-12-01T00:00Z");
  const reset = Date.parse("2027-01-01T00:00Z");
  const gcp = (fields = {}) => page.buildMeters({ gcp: {
    time: iso(end), reset: iso(reset), period: reset - start, budget: 5,
    spent: 0, gross: 0, credit: 0, net: 0, spentHistory: [[start, 0, reset]], ...fields,
  } }).gcp;
  const full = gcp();
  assert.equal(full.periodName, "予算");
  assert.equal(full.value, "$5.00");
  assert.equal(full.tone, "var(--blue)");
  assert.equal(full.next, `${page.fmt(iso(reset), true, end)} 予算リセット`);
  assert.equal(gcp({ pending: true }).next, `初回集計待ち、${full.next}`);
  assert.equal(gcp({ spent: 2.9 }).tone, "var(--blue)");
  const covered = gcp({ spent: 0, gross: 3, credit: 3, net: 0 });
  assert.equal(covered.value, "$5.00");
  assert.equal(covered.tone, "var(--blue)");
  assert.equal(covered.extra, "当月実課金 $0.00 / 予算 $5、均等目安 $2.10、クレジット適用前 $3.00 / クレジット $3.00");
  const over = gcp({ spent: 6.2, gross: 6.2, net: 6.2 });
  assert.equal(over.value, "-$1.20");
  assert.equal(over.tone, "var(--red)");
  for (const expanded of [false, true]) {
    assert.match(page.plot(full, expanded), /<polyline points="[\d.]+ 4\.00 317\.00 4\.00"/);
    const plot = page.plot(over, expanded);
    assert.match(plot, /stop-color="var\(--blue\)".*stop-color="var\(--red\)"/);
    assert.match(guide(plot), / M3 48\.30H317$/);
    assert.doesNotMatch(plot, /<circle/);
  }
});

test("GCP Welcome Credit is a one-shot bucket without even-pace guide", () => {
  const start = Date.parse("2026-12-03T00:00:00Z");
  const reset = Date.parse("2027-01-28T23:59:59Z");
  const period = reset - start;
  const data = {
    time: iso(end), reset: iso(reset), period, left: 75,
    remaining: 35369.25, limit: 47159,
    history: [[start, 100, reset], [end, 75, reset]],
  };
  const meter = (fields = {}) => page.buildMeters({ gcpCredit: { ...data, ...fields } }).gcpCredit;
  const m = meter();
  assert.equal(m.periodName, "残高");
  assert.equal(m.value, "75%");
  assert.equal(m.extra, "残り 35,369.25 / 47,159 円　消化目安 863 円/日 (残り 41 日)");
  assert.equal(m.next, page.fmt(reset, true, end) + " 失効");
  assert.match(m.next, /^2027\//);
  assert.equal(m.tone, "var(--blue)");
  assert.equal(meter({ left: 20 }).tone, "var(--blue)");
  assert.equal(meter({ left: 19.99 }).tone, "var(--red)");
  const plot = page.plot(m, true);
  assert.equal(guide(plot), "");
  assert.match(plot, /<polyline/);
  assert.doesNotMatch(plot, /NaN|undefined|Infinity|<circle/);
  assert.equal(page.validReading("gcpCredit", data), true);
});

test("CloudFerro Free Trial is a one-shot bucket without even-pace guide", () => {
  const start = Date.parse("2026-12-28T10:04:07Z");
  const reset = Date.parse("2027-06-28T23:59:59Z");
  const period = reset - start;
  const at = start + 60 * 24 * hour;
  const data = {
    time: iso(at), reset: iso(reset), period, left: 75,
    remaining: 187.5, limit: 250,
    history: [[start, 100, reset], [at, 75, reset]],
  };
  const meter = (fields = {}) => page.buildMeters({ cloudferro: { ...data, ...fields } }).cloudferro;
  const m = meter();
  assert.equal(m.company.name, "CloudFerro");
  assert.equal(m.periodName, "残高");
  assert.equal(m.title, "CloudFerro (残高)");
  assert.equal(m.value, "75%");
  assert.equal(m.extra, "残り 187.5 / 250 €　消化目安 46.56 €/月 (残り約 4 か月)");
  assert.equal(m.next, page.fmt(reset, true, at) + " 失効");
  assert.equal(m.tone, "var(--blue)");
  assert.equal(meter({ left: 20 }).tone, "var(--blue)");
  assert.equal(meter({ left: 19.99 }).tone, "var(--red)");
  const plot = page.plot(m, true);
  assert.equal(guide(plot), "");
  assert.match(plot, /<polyline/);
  assert.doesNotMatch(plot, /NaN|undefined|Infinity|<circle/);
  assert.equal(page.validReading("cloudferro", data), true);
  assert.match(html, /href="https:\/\/portal\.cloudferro\.com\/en\/panel\/orders\/pay-per-use"/);
  elements.detail = { style: { setProperty() {} }, querySelector: () => ({}), showModal() {} };
  page.showDetails(m);
  assert.match(elements.detail.innerHTML, /CloudFerro/);
  assert.match(elements.detail.innerHTML, /€250/);
  assert.doesNotMatch(elements.detail.innerHTML, forbidden);
  assert.doesNotMatch(page.cell(m) + m.extra + m.next, forbidden);
});

test("Gateway keeps a $2 floor while Exa draws an even-pace guide for expiring credits", () => {
  const period = 30 * 24 * hour;
  const gatewayData = {
    ...sample, period, balance: 8, used: 7, expiring: 10,
    balanceHistory: [[end - period - 1, 99], [end - period, 1]],
  };
  const gateway = (balance) => page.buildMeters({ vercelGateway: { ...gatewayData, balance } }).vercelGateway;
  assert.equal(gateway(8).value, "$8.00");
  assert.equal(gateway(2).tone, "var(--blue)");
  assert.equal(gateway(1.99).tone, "var(--red)");
  assert.match(gateway(8).next, /有料\+無料/);
  const gwPlot = page.plot(gateway(8), true);
  assert.equal(guide(gwPlot), "");
  assert.match(gwPlot, /<polyline points="3.00 [\d.]+ 317.00 [\d.]+"/);
  assert(gwPlot.includes(page.fmt(end - period)));
  assert.match(gwPlot, /linearGradient/);

  const exaReset = end + period * 0.5;
  const exa = (fields = {}) => page.buildMeters({
    exa: {
      time: iso(end), period, reset: iso(exaReset), balance: 20, expiring: 10,
      balanceHistory: [[end - period - 1, 99, null], [end - period, 20, exaReset]],
      ...fields,
    },
  }).exa;
  // Halfway through the 30-day grant: $10 base + $10 expiring -> pace is $15.00.
  const full = exa();
  assert.equal(full.value, "$20.00");
  assert.equal(full.tone, "var(--blue)");
  assert.match(full.next, /うち \$10\.00 は .* 期限/);
  assert.match(full.extra, /均等目安 \$15\.00/);
  assert.equal(exa({ balance: 15, expiring: 5 }).tone, "var(--blue)");
  assert.equal(exa({ balance: 14.99, expiring: 4.99 }).tone, "var(--red)");
  // Even when pace is below $2 (no base credit and near expiry), the $2 floor still turns red.
  assert.equal(exa({ balance: 1.99, expiring: 1.99, reset: iso(end + period * 0.1) }).tone, "var(--red)");
  const exaPlot = page.plot(full, true);
  assert.match(guide(exaPlot), /^M[\d.]+ [\d.]+L317\.00 [\d.]+$/);
  assert.match(exaPlot, /<polyline points="3.00 [\d.]+ 317.00 [\d.]+"/);
  assert(exaPlot.includes(page.fmt(end - period)));
  assert.doesNotMatch(exaPlot, /NaN|undefined|Infinity|<circle/);

  // Without a reset or expiring credit, Exa falls back to no guide and the $2 threshold.
  const plain = (balance) => exa({ balance, reset: null, expiring: 0, balanceHistory: [[end - period, 1, null]] });
  assert.equal(plain(2).tone, "var(--blue)");
  assert.equal(plain(1.99).tone, "var(--red)");
  assert.doesNotMatch(plain(2).extra, /均等目安/);
  assert.equal(guide(page.plot(plain(2), true)), "");
});

test("AWS shows remaining monthly budget like a $10 subscription and goes negative when overspent", () => {
  const start = Date.parse("2026-12-01T00:00Z");
  const reset = Date.parse("2027-01-01T00:00Z");
  const period = reset - start;
  const data = { time: iso(end), reset: iso(reset), period, budget: 10 };
  const meter = (key, spent, spentHistory) =>
    page.buildMeters({ [key]: { ...data, spent, spentHistory } })[key];
  const personal = meter("awsPersonal", 9.51, [[start + 24 * hour, 0, reset]]);
  const company = meter("awsCompany", 0.06);
  const overspent = meter("awsCompany", 12.34, [[start, 0, reset]]);
  assert.equal(personal.value, "$0.49");
  assert.equal(personal.tone, "var(--red)");
  assert.equal(company.value, "$9.94");
  assert.equal(company.tone, "var(--blue)");
  assert.equal(overspent.value, "-$2.34");
  assert.equal(overspent.tone, "var(--red)");
  assert.match(company.next, /予算リセット$/);
  assert.match(company.extra, /当月課金 \$0\.06 \/ 予算 \$10、均等目安 \$4\.19/);
  // Right edge is latest measurement (same as every other subscription chart).
  assert.match(guide(page.plot(company)), / 4\.00L317\.00 36\.52$/);
  assert.doesNotMatch(page.plot(company), /<circle /);
  const plot = page.plot(personal, true);
  assert(plot.includes(page.fmt(end - period)) && plot.includes(page.fmt(end)));
  assert.match(plot, /stop-color="var\(--blue\)".*stop-color="var\(--red\)"/);
  const over = page.plot(overspent);
  assert.match(over, /<polyline points="[\d.]+ 4\.00 317\.00 58\.96"/);
  assert.match(guide(over), / M3 48\.54H317$/);
});

test("Kiro credit is a one-shot bucket without even-pace guide and shows year on expiry", () => {
  const at = Date.parse("2027-01-01T12:00:00Z");
  const reset = Date.parse("2027-12-31T12:00:00Z");
  const period = 396 * 24 * hour;
  const data = {
    time: iso(at), reset: iso(reset), period, left: 50,
    remaining: 480, limit: 960,
    history: [[at - hour, 100, reset], [at, 50, reset]],
  };
  const meter = (fields = {}) =>
    page.buildMeters({ kiroCredit: { ...data, ...fields } }).kiroCredit;
  const m = meter();
  assert.equal(m.company.name, "AWS");
  assert.equal(m.periodName, "残高");
  assert.equal(m.title, "Kiro クレジット (残高)");
  assert.equal(m.value, "50%");
  assert.equal(m.extra, "残り 480 / 960 USD　消化目安 40.14 USD/月 (残り約 12 か月)");
  assert.equal(m.next, page.fmt(reset, true, at) + " 失効");
  assert.match(m.next, /^2027\//);
  assert.equal(m.tone, "var(--blue)");
  assert.equal(meter({ left: 20 }).tone, "var(--blue)");
  assert.equal(meter({ left: 19.99 }).tone, "var(--red)");
  const plot = page.plot(m, true);
  assert.equal(guide(plot), "");
  assert.match(plot, /<span>2025\//);
  assert.match(plot, /<polyline/);
  assert.doesNotMatch(plot, /NaN|undefined|Infinity|<circle/);
  assert.equal(page.validReading("kiroCredit", data), true);
  assert.match(html, /href="https:\/\/us-east-1\.console\.aws\.amazon\.com\/billing\/home#\/credits"/);
  assert.match(html, /href="https:\/\/us-east-1\.console\.aws\.amazon\.com\/kiro\/home"/);
  assert.match(html, /Kiro クレジットは約 1 時間ごと/);
  elements.detail = { style: { setProperty() {} }, querySelector: () => ({}), showModal() {} };
  page.showDetails(m);
  assert.match(elements.detail.innerHTML, /Kiro クレジット/);
  assert.match(elements.detail.innerHTML, /960/);
  assert.doesNotMatch(elements.detail.innerHTML, forbidden);
  assert.doesNotMatch(page.cell(m) + m.extra + m.next, forbidden);
});

test("one-shot credits show burn-rate targets and omit them when exhausted or expired", () => {
  const at = Date.parse("2027-01-15T12:00:00Z");
  const reset = Date.parse("2027-12-31T12:00:00Z");
  const kiroBase = {
    time: iso(at), reset: iso(reset), period: reset - at, left: 100,
    remaining: 960, limit: 960, monthsLeft: 12,
    history: [[at, 100, reset]],
  };
  const kiro = (fields = {}) =>
    page.buildMeters({ kiroCredit: { ...kiroBase, ...fields } }).kiroCredit;
  assert.equal(
    kiro().extra,
    "残り 960 / 960 USD　消化目安 80 USD/月 (残り 12 か月)",
  );
  assert.doesNotMatch(kiro({ remaining: 0, left: 0 }).extra, /消化目安/);
  assert.doesNotMatch(kiro({ reset: iso(at - hour) }).extra, /消化目安/);

  const gcpReset = Date.parse("2027-01-28T23:59:59Z");
  const gcpAt = Date.parse("2026-12-19T00:00:00Z");
  const gcpBase = {
    time: iso(gcpAt), reset: iso(gcpReset), period: gcpReset - gcpAt,
    left: 75, remaining: 35369.25, limit: 47159,
    history: [[gcpAt, 75, gcpReset]],
  };
  const gcp = (fields = {}) =>
    page.buildMeters({ gcpCredit: { ...gcpBase, ...fields } }).gcpCredit;
  assert.match(gcp().extra, /消化目安 863 円\/日 \(残り 41 日\)/);
  assert.doesNotMatch(gcp({ reset: iso(gcpReset + hour), left: 0, remaining: 0 }).extra, /消化目安/);

  const cfStart = Date.parse("2026-12-28T10:04:07Z");
  const cfReset = Date.parse("2027-06-28T23:59:59Z");
  const cfAt = cfStart + 60 * 24 * hour;
  const cfBase = {
    time: iso(cfAt), reset: iso(cfReset), period: cfReset - cfStart,
    left: 75, remaining: 187.5, limit: 250,
    history: [[cfStart, 100, cfReset], [cfAt, 75, cfReset]],
  };
  const cf = (fields = {}) =>
    page.buildMeters({ cloudferro: { ...cfBase, ...fields } }).cloudferro;
  assert.match(cf().extra, /消化目安 46\.56 €\/月 \(残り約 4 か月\)/);
  assert.doesNotMatch(cf({ left: 0, remaining: 0 }).extra, /消化目安/);
  assert.doesNotMatch(cf({ reset: iso(cfAt - hour), left: 75 }).extra, /消化目安/);
});

test("Kiro monthly allocates remaining credits across months with even-pace guide", () => {
  const start = Date.parse("2027-01-01T00:00Z");
  const reset = Date.parse("2027-02-01T00:00Z");
  const period = reset - start;
  const at = Date.parse("2027-01-16T12:00Z");
  const data = {
    time: iso(at), reset: iso(reset), period,
    budget: 80, spent: 20, monthsLeft: 12,
    creditRemaining: 940, creditLimit: 960, creditRate: 0.04,
    spentHistory: [[start, 0, reset], [at, 20, reset]],
  };
  const meter = (fields = {}) =>
    page.buildMeters({ kiroMonthly: { ...data, ...fields } }).kiroMonthly;
  const m = meter();
  assert.equal(m.company.name, "AWS");
  assert.equal(m.periodName, "予算");
  assert.equal(m.title, "Kiro 月間 (予算)");
  assert.equal(m.value, "$60.00");
  assert.equal(m.tone, "var(--blue)");
  assert.equal(m.next, page.fmt(reset, true, at) + " 予算リセット");
  assert.equal(
    m.extra,
    "当月消化 $20.00 / 月割 $80.00 (残り 12 か月)、均等目安 $40.00、換算 1,500 / 2,000 クレジット",
  );
  assert.doesNotMatch(meter({ creditRate: undefined }).extra, /換算/);
  assert.equal(meter({ spent: 50 }).tone, "var(--red)");
  assert.equal(meter({ spent: 95 }).value, "-$15.00");
  assert.equal(meter({ spent: 95 }).tone, "var(--red)");
  const plot = page.plot(m, true);
  assert.match(guide(plot), /^M[\d.]+ [\d.]+L317\.00 [\d.]+$/);
  assert.match(plot, /<polyline/);
  assert.doesNotMatch(plot, /NaN|undefined|Infinity|<circle/);
  assert.equal(page.validReading("kiroMonthly", data), true);

  const zero = meter({
    budget: 0, spent: 0, spentHistory: [[start, 0, reset], [at, 0, reset]],
  });
  assert.equal(page.validReading("kiroMonthly", { ...data, budget: 0, spent: 0 }), true);
  assert.equal(zero.value, "$0.00");
  const zeroPlot = page.plot(zero, true);
  assert.match(zeroPlot, /<polyline/);
  assert.doesNotMatch(zeroPlot, /NaN|undefined|Infinity/);
});

test("fmt includes the year when crossing years or spanning 180+ days", () => {
  const jan = Date.parse("2027-01-15T12:00:00Z");
  const feb = Date.parse("2027-02-15T12:00:00Z");
  const dec = Date.parse("2027-12-15T12:00:00Z");
  const prevDec = Date.parse("2026-12-15T12:00:00Z");
  assert.doesNotMatch(page.fmt(feb, true, jan), /^\d{4}\//);
  assert.match(page.fmt(dec, true, jan), /^2027\//);
  assert.match(page.fmt(prevDec, true, jan), /^2026\//);
  assert.match(page.fmt(dec, false, jan), /^\d{2}:\d{2}$/);
});

test("Cloudflare Workers and AI meters pace daily UTC resets with request and Neuron credits", () => {
  const period = 24 * hour;
  for (const [key, label, unit, remaining, limit] of [
    ["cfWorkersMain", "Workers", "req", 75000, 100000],
    ["cfWorkersSub", "Workers", "req", 75000, 100000],
    ["cfAiMain", "AI", "Neurons", 7500, 10000],
    ["cfAiSub", "AI", "Neurons", 7500, 10000],
  ]) {
    const data = {
      ...sample, period, reset: iso(end + period * 0.75), left: 75, remaining, limit,
    };
    const meter = (left) => page.buildMeters({ [key]: { ...data, left } })[key];
    const m = meter(75);
    assert.match(page.cell(m), new RegExp(label));
    assert.equal(m.value, "75%");
    assert.equal(m.extra, `残り ${remaining.toLocaleString("en-US")} / ${limit.toLocaleString("en-US")} ${unit}`);
    assert.equal(m.next, page.fmt(end + period * 0.75) + " リセット");
    assert.equal(m.tone, "var(--blue)");
    assert.equal(meter(74.9).tone, "var(--red)");
    assert(guide(page.plot(m)));
    assert.doesNotMatch(page.plot(m), /<circle/);
  }
});

test("Cloudflare R2 GB-month uses monthly reset pace and reports current GB", () => {
  const period = 31 * 24 * hour;
  const reset = iso(end + period / 2);
  const meter = (left, props = {}) => page.buildMeters({
    cfR2Sub: { ...sample, period, reset, left, ...props },
  }).cfR2Sub;
  const m = meter(90.6, { usedGb: 0.94, limitGb: 10, currentGb: 0, objects: 0 });
  assert.equal(m.value, "91%");
  assert.equal(m.extra, "残り 9.06 / 10 GB-月 (現在 0.00 GB)");
  assert.equal(m.next, page.fmt(reset, true, end) + " リセット");
  const active = meter(70, { usedGb: 3, limitGb: 10, currentGb: 5, objects: 2371 });
  assert.equal(active.extra, "残り 7.00 / 10 GB-月 (現在 5.00 GB、2,371 件)");
  assert.equal(meter(50).tone, "var(--blue)");
  assert.equal(meter(49.9).tone, "var(--red)");
  assert(guide(page.plot(m)));
  assert.match(page.plot(meter(49.9)), /stroke="var\(--red\)"/);
  assert.match(page.plot(meter(50)), /stroke="var\(--blue\)"/);
  assert.doesNotMatch(page.cell(m), /<circle/);
});

test("horizontal scrolling is free of snap points", () => {
  assert.doesNotMatch(html.match(/<style>([\s\S]*?)<\/style>/)[1], /scroll-snap-(type|align)/);
});

function mockDeck() {
  const deck = elements.columns;
  const button = { dataset: {} };
  let focused = false;
  Object.assign(deck, {
    children: [],
    getBoundingClientRect: () => ({}),
    querySelector(selector) {
      assert.equal(selector, '[data-service="claude"]');
      return button;
    },
  });
  button.focus = ({ preventScroll }) => (focused = preventScroll);
  page.document.activeElement = button;
  page.document.querySelectorAll = () => [];
  elements.focus.classList = { toggle() {} };
  return { deck, button, focused: () => focused };
}

test("progressive loading prioritizes selection and patches only the arriving cell", async () => {
  page.selectService("claude");
  const items = {
    claude: sample,
    duet: { ...sample, used: 7 },
    dots: { time: sample.time, jobs: 0, capacity: 2 },
    codex: sample,
    geminiWeek: sample,
  };
  assert.deepEqual(Array.from(page.fetchOrder(items)), ["claude", "codex", "geminiWeek"]);
  const { deck, button, focused } = mockDeck();
  const history = times.map((t) => [t, 0, end + hour]);
  const full = page.buildMeters({ ...items, claude: { ...sample, history } }).claude;
  const compact = { ...sample, history: [history[0], history[2]] };
  const summary = { claude: sample, duet: items.duet };
  const pending = Promise.withResolvers();
  page.fetch = async (url) => {
    if (url === "summary.json") return { ok: true, json: () => ({ items: summary, at: sample.time }) };
    assert.equal(url, "meters/claude.json");
    return pending.promise;
  };
  const loading = page.refresh();
  await new Promise(setImmediate);
  const initial = deck.innerHTML;
  assert.ok(initial.includes(`--tone:${full.tone}`));
  assert.ok(initial.includes(`<strong>${full.value}</strong>`));
  assert.match(initial, /を読み込み中"><path d="M3 4H317 M3 32H317 M3 60H317"/);
  assert.doesNotMatch(initial, /<polyline|<circle/);
  assert.match(elements.focus.innerHTML, /を読み込み中/);
  pending.resolve({ ok: true, json: () => compact });
  await loading;
  assert.equal(deck.innerHTML, initial);
  assert.equal(focused(), true);
  assert.match(button.outerHTML, /<polyline/);
  assert.match(elements.focus.innerHTML, /Duet で週間上限の 7%/);
  const points = page.plot(full).match(/<polyline points="([^"]+)"/)[1].split(" ");
  const endpoints = [...points.slice(0, 2), ...points.slice(-2)];
  const withoutMiddle = page.cell(full).replaceAll(points.join(" "), endpoints.join(" "));
  assert.equal(button.outerHTML, withoutMiddle);
  assert.deepEqual(Array.from(page.fetchOrder(page.mergeSummary(items))), ["codex", "geminiWeek"]);
  assert.equal(page.mergeSummary(items, true).claude.history, undefined);
  for (const change of [{ error: true }, { time: iso(end + hour) }])
    assert.equal(page.mergeSummary({ claude: { ...sample, ...change } }).claude.history, undefined);
});

test("legacy data supersedes in-flight histories and failed meters keep their reading", async () => {
  page.selectService("claude");
  const { deck, button } = mockDeck();
  const pending = Promise.withResolvers();
  const response = (claude) => ({ ok: true, json: () => ({ items: { claude }, at: sample.time }) });
  page.fetch = async (url) => url === "summary.json" ? response(sample) : pending.promise;
  const stale = page.refresh(true);
  await new Promise(setImmediate);
  assert.match(deck.innerHTML, /を読み込み中/);
  page.fetch = async (url) => url === "data.json" ? response({ ...sample, left: 42 }) : { ok: false };
  await page.refresh();
  pending.resolve({ ok: true, json: () => ({ ...sample, history: [[end, 0]] }) });
  await stale;
  assert.equal(button.outerHTML, undefined);
  assert.match(elements.focus.innerHTML, /42%/);
  assert.doesNotMatch(deck.innerHTML, /を読み込み中/);
  page.fetch = async (url) => url === "summary.json" ? response(sample) : { ok: false };
  await page.refresh(true);
  assert.match(button.outerHTML, /<polyline/);
  assert.doesNotMatch(elements.focus.innerHTML, /を読み込み中/);
});

test("storage hydrates before any request and tolerates corrupt or unavailable data", () => {
  const { deck } = mockDeck();
  let stored;
  const localStorage = {
    setItem(key, value) {
      assert.equal(key, "llm-usage-cache-v1");
      stored = value;
    },
    getItem(key) {
      assert.equal(key, "llm-usage-cache-v1");
      return stored;
    },
  };
  const context = { document: page.document, window: page.window, setInterval() {}, localStorage };
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const items = { claude: { ...sample, left: 37, history: [[end, 37]] } };
  runInNewContext(script, context);
  context.writeCache(sample.time, items);
  assert.deepEqual(JSON.parse(JSON.stringify(context.readCache())), { at: sample.time, items });
  deck.nodeType = 1;
  const repeat = { document: page.document, window: page.window, setInterval() {}, localStorage };
  runInNewContext(script, repeat);
  delete deck.nodeType;
  assert.match(deck.innerHTML, /37%/);
  assert.match(elements.collected.textContent, / 集計$/);
  assert.equal(repeat.fetchOrder(repeat.mergeSummary({ claude: sample })).length, 0);
  for (stored of ["{", "null", '{"at":"invalid","items":{}}']) assert.equal(repeat.readCache(), null);
  Object.defineProperty(repeat, "localStorage", { get() { throw Error("denied"); } });
  assert.equal(repeat.readCache(), null);
  repeat.writeCache(sample.time, items);
});

test("a newer meter supplies both the current reading and its history", () => {
  const { button } = mockDeck();
  page.renderCharts({ claude: sample }, true);
  const newer = { ...sample, time: iso(end + hour), left: 61 };
  const history = [[end, 0], [end + hour, 61]];
  page.updateCell("claude", { ...newer, history });
  assert.match(button.outerHTML, /61%/);
  assert.match(button.outerHTML, /<polyline/);
  assert.deepEqual(page.mergeSummary({ claude: newer }).claude.history, history);
});

test("summary, fallback and meter requests always revalidate", async () => {
  mockDeck();
  const urls = [];
  page.fetch = async (url, options) => {
    assert.equal(options.cache, "no-cache");
    urls.push(url);
    return {
      ok: urls.length !== 1,
      json: () => url.startsWith("meters/")
        ? { ...sample, history: [[end, 0]] }
        : { items: { claude: sample }, at: sample.time },
    };
  };
  await page.refresh(true);
  await page.refresh(true);
  assert.deepEqual(urls, ["summary.json", "data.json", "summary.json", "meters/claude.json"]);
  assert.doesNotMatch(html, /no-store/);
});

test("mounted columns patch changed cells only and an unchanged poll skips focus", async () => {
  const { deck, button } = mockDeck();
  const items = { claude: { ...sample, history: [[end, 0]] } };
  page.renderCharts(items);
  const initial = deck.innerHTML;
  deck.children = [{ getBoundingClientRect: () => ({}) }];
  elements.companies.children = [{ classList: { toggle() {} } }];
  let patches = 0;
  Object.defineProperty(button, "outerHTML", { set() { patches++; } });
  page.renderCharts(items);
  assert.equal(patches, 0);
  page.renderCharts({ claude: { ...items.claude, left: 12 } });
  assert.equal(patches, 1);
  assert.equal(deck.innerHTML, initial);
  page.fetch = async () => ({ ok: true, json: () => ({ at: sample.time, items }) });
  await page.refresh(true);
  elements.focus.innerHTML = "unchanged";
  await page.refresh();
  assert.equal(elements.focus.innerHTML, "unchanged");
  assert.equal(patches, 2);
});

test("reloading or polling mounted charts keeps previous curves visible without flashing placeholders", async () => {
  page.selectService("claude");
  const { deck, button } = mockDeck();
  const initialHistory = [[end - hour, 80, end + hour], [end, 70, end + hour]];
  const initial = { ...sample, left: 70, history: initialHistory };
  page.fetch = async (url) => ({
    ok: true,
    json: () => url === "summary.json" ? { at: sample.time, items: { claude: { ...sample, left: 70 } } } : initial,
  });
  await page.refresh(true);
  deck.children = [{ getBoundingClientRect: () => ({}) }];
  elements.companies.children = [{ classList: { toggle() {} } }];
  assert.match(button.outerHTML, /<polyline/);

  // Manual reload (force = true) must never flash a loading placeholder while meters/*.json is in flight.
  const pendingForce = Promise.withResolvers();
  page.fetch = async (url) => url === "summary.json"
    ? { ok: true, json: () => ({ at: sample.time, items: { claude: { ...sample, left: 70 } } }) }
    : pendingForce.promise;
  const forceRun = page.refresh(true);
  await new Promise(setImmediate);
  assert.match(button.outerHTML, /<polyline/);
  assert.doesNotMatch(button.outerHTML, /を読み込み中/);
  assert.doesNotMatch(elements.focus.innerHTML, /を読み込み中/);
  pendingForce.resolve({ ok: true, json: () => initial });
  await forceRun;

  // Newer reading on a background poll keeps previous history curve while fetching the updated meter.
  const newerTime = iso(end + 180000);
  const newerHistory = [...initialHistory, [end + 180000, 68, end + hour]];
  const pendingPoll = Promise.withResolvers();
  page.fetch = async (url) => url === "summary.json"
    ? { ok: true, json: () => ({ at: newerTime, items: { claude: { ...sample, time: newerTime, left: 68 } } }) }
    : pendingPoll.promise;
  const pollRun = page.refresh();
  await new Promise(setImmediate);
  assert.match(button.outerHTML, /68%/);
  assert.match(button.outerHTML, /<polyline/);
  assert.doesNotMatch(button.outerHTML, /を読み込み中/);
  assert.doesNotMatch(elements.focus.innerHTML, /を読み込み中/);
  pendingPoll.resolve({ ok: true, json: () => ({ ...sample, time: newerTime, left: 68, history: newerHistory }) });
  await pollRun;
  assert.match(button.outerHTML, /<polyline/);
});

// A mounted page with its own state, a request log and a patch count per cell.
function deltaPage(storage = {}) {
  const nodes = {};
  const node = (id) => (nodes[id] ??= { classList: { toggle() {} }, setAttribute() {}, children: [] });
  const patches = [];
  const urls = [];
  const deck = node("columns");
  const buttons = {};
  Object.defineProperty(deck, "innerHTML", {
    get: () => deck.markup,
    set(value) {
      deck.markup = value;
      deck.children = [{ getBoundingClientRect: () => ({}) }];
    },
  });
  Object.assign(deck, {
    nodeType: 1,
    getBoundingClientRect: () => ({}),
    querySelector(selector) {
      const key = selector.match(/"(\w+)"/)[1];
      return (buttons[key] ??= Object.defineProperty({ focus() {} }, "outerHTML", {
        get: () => buttons[key].markup,
        set(value) {
          patches.push(key);
          buttons[key].markup = value;
        },
      }));
    },
  });
  let focusWrites = 0;
  Object.defineProperty(node("focus"), "innerHTML", {
    get: () => nodes.focus.markup,
    set(value) {
      focusWrites++;
      nodes.focus.markup = value;
    },
  });
  const context = {
    document: { getElementById: node, addEventListener() {}, querySelectorAll: () => [], hidden: false },
    window: { addEventListener() {} },
    localStorage: { getItem: (key) => storage[key] ?? null, setItem(key, value) { storage[key] = value; } },
    setInterval(tick, ms) { context.interval = { tick, ms }; },
    fetch: async (url, options) => {
      assert.equal(options.cache, "no-cache");
      urls.push(url);
      return context.respond(url, options);
    },
  };
  runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], context);
  return {
    context, nodes, patches, urls, buttons,
    refresh: (force) => context.refresh(force),
    focusWrites: () => focusWrites,
    stored: () => JSON.parse(storage["llm-usage-cache-v1"] ?? "null"),
    raw: () => JSON.parse(runInNewContext("JSON.stringify(rawItems)", context)),
    reset() { patches.length = urls.length = focusWrites = 0; },
  };
}

const ok = (data) => ({ ok: true, status: 200, json: async () => structuredClone(data) });
const status = (code) => ({ ok: false, status: code });
const version = "1797890000123456789";
const reading = (left, time = end) => ({
  ...sample, time: iso(time), left, history: [[end - hour, 90, end + hour], [time, left, end + hour]],
});
const deltaItems = { claude: reading(70), codex: reading(60), geminiWeek: reading(50) };
const storedPage = () => ({
  "llm-usage-cache-v1": JSON.stringify({ at: sample.time, ver: version, items: deltaItems }),
});

test("a cold start loads the summary and meters, then polls for changes only", async () => {
  const p = deltaPage();
  assert.equal(p.context.interval.ms, 10000);
  p.context.respond = (url) => {
    if (url !== "summary.json") return ok(deltaItems[url.match(/meters\/(\w+)\.json/)[1]]);
    const items = Object.fromEntries(Object.entries(deltaItems).map(([key, { history, ...d }]) => [key, d]));
    return ok({ ver: version, at: sample.time, items });
  };
  await p.refresh();
  assert.deepEqual(p.urls.toSorted(),
    ["meters/claude.json", "meters/codex.json", "meters/geminiWeek.json", "summary.json"]);
  assert.deepEqual(p.stored(), { at: sample.time, ver: version, items: deltaItems });

  p.reset();
  p.context.respond = () => status(304);
  await p.context.interval.tick();
  assert.deepEqual(p.urls, [`changes?since=${version}`]);
  p.context.document.hidden = true;
  await p.context.interval.tick();
  assert.equal(p.urls.length, 1);
});

test("a stored version resumes with a delta, and 304 changes nothing on the page", async () => {
  const p = deltaPage(storedPage());
  assert.match(p.nodes.columns.markup, /70%/);
  p.reset();
  p.context.respond = () => status(304);
  await p.refresh();
  assert.deepEqual(p.urls, [`changes?since=${version}`]);
  assert.deepEqual(p.patches, []);
  assert.equal(p.focusWrites(), 0);
  assert.deepEqual(p.raw(), deltaItems);

  // Older caches have no version and use the summary.
  const old = storedPage();
  old["llm-usage-cache-v1"] = JSON.stringify({ at: sample.time, items: deltaItems });
  const legacy = deltaPage(old);
  legacy.context.respond = () => ok({ ver: version, at: sample.time, items: {} });
  await legacy.refresh();
  assert.deepEqual(legacy.urls, ["summary.json"]);
});

test("a delta patches only its own cell and keeps the other histories", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  const next = "1797890000123456999";
  const codex = reading(40, end + 10000);
  p.context.respond = () => ok({ ver: next, at: codex.time, items: { codex } });
  await p.refresh();
  assert.deepEqual(p.patches, ["codex"]);
  assert.equal(p.focusWrites(), 0, "claude is selected and unchanged");
  assert.match(p.buttons.codex.markup, /40%/);
  assert.deepEqual(p.raw(), { ...deltaItems, codex });
  assert.deepEqual(p.stored(), { at: codex.time, ver: next, items: { ...deltaItems, codex } });
  assert.equal(p.context.mergeSummary({ codex: { ...codex, history: undefined } }).codex.time, codex.time);

  p.reset();
  const claude = reading(30, end + 20000);
  p.context.respond = () => ok({ ver: next + "0", at: claude.time, items: { claude } });
  await p.refresh();
  assert.deepEqual(p.urls, [`changes?since=${next}`]);
  assert.deepEqual(p.patches, ["claude"]);
  assert.equal(p.focusWrites(), 1);
  assert.match(p.nodes.focus.markup, /30%/);
});

test("manual reload revalidates everything without a placeholder", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  const pending = Promise.withResolvers();
  p.context.respond = () => pending.promise;
  const run = p.refresh(true);
  await new Promise(setImmediate);
  assert.equal(p.nodes.reload.disabled, true);
  assert.deepEqual(p.patches, []);
  assert.doesNotMatch(p.nodes.columns.markup + p.nodes.focus.markup, /を読み込み中/);
  pending.resolve(ok({ ver: version, at: sample.time, items: deltaItems }));
  await run;
  assert.deepEqual(p.urls, ["changes?since=0"]);
  assert.deepEqual(p.patches, []);
  assert.equal(p.focusWrites(), 0);
  assert.equal(p.nodes.reload.disabled, false);
});

test("a server without changes falls back to the summary", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  p.context.respond = (url) => url.startsWith("changes") ? status(404)
    : ok({ at: sample.time, items: { claude: { ...sample, left: 70 } } });
  await p.refresh();
  assert.deepEqual(p.urls, [`changes?since=${version}`, "summary.json"]);
  assert(!p.nodes.notice.textContent);
  await p.refresh();
  assert.equal(p.urls.at(-1), "summary.json");
  assert.equal(p.urls.length, 3);
});

test("errors keep the page and version, and a failed meter is retried after 304", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  p.context.respond = () => status(502);
  await p.refresh();
  assert.match(p.nodes.notice.textContent, /読み込めませんでした/);
  assert.deepEqual(p.urls, [`changes?since=${version}`]);
  assert.deepEqual(p.patches, []);
  p.context.respond = () => status(304);
  await p.refresh();
  assert.equal(p.nodes.notice.textContent, "");

  const cold = deltaPage();
  let fail = true;
  cold.context.respond = (url) => {
    if (url === "summary.json") return ok({ ver: version, at: sample.time, items: { claude: { ...sample, left: 70 } } });
    if (url.startsWith("changes")) return status(304);
    return fail ? status(500) : ok(deltaItems.claude);
  };
  await cold.refresh();
  assert.equal(cold.stored().items.claude.history, undefined);
  fail = false;
  await cold.refresh();
  assert.deepEqual(cold.urls.slice(-2), [`changes?since=${version}`, "meters/claude.json"]);
  assert.deepEqual(cold.stored().items.claude, deltaItems.claude);
});

test("a slow load is not restarted by the next poll", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  const pending = Promise.withResolvers();
  p.context.respond = () => pending.promise;
  const run = p.refresh();
  p.context.interval.tick();
  p.context.interval.tick();
  assert.equal(p.urls.length, 1);
  pending.resolve(status(304));
  await run;
  await p.context.interval.tick();
  assert.equal(p.urls.length, 2);
});

test("the default columns stay balanced and normalizeColumns repairs saved layouts", () => {
  const {
    DEFAULT_COMPANY_COLUMNS: fallback,
    normalizeColumns,
    moveCompany,
    columnHeight,
    names,
  } = runInNewContext(
    "({ DEFAULT_COMPANY_COLUMNS, normalizeColumns, moveCompany, columnHeight, names: companies.map((c) => c.name) })",
    page,
  );
  const flat = Array.from(fallback.flat()).sort();
  assert.equal(new Set(flat).size, flat.length);
  assert.deepEqual(flat, Array.from(names).sort());
  const heights = fallback.map(columnHeight);
  assert(Math.max(...heights) - Math.min(...heights) <= 2.6, JSON.stringify(heights));
  const fallbackCopy = JSON.parse(JSON.stringify(fallback));
  assert.deepEqual(JSON.parse(JSON.stringify(normalizeColumns(fallback))), fallbackCopy);
  // Unknown names and duplicates are dropped and empty columns pruned; the
  // remaining companies stay covered.
  const repaired = JSON.parse(
    JSON.stringify(normalizeColumns([["Unknown"], ["Host", "Host", "Cognition"], []])),
  );
  assert.ok(repaired.flat().includes("Cognition"));
  assert.equal(repaired.flat().filter((name) => name === "Host").length, 1);
  assert.ok(!repaired.flat().includes("Unknown"));
  assert.equal(repaired.flat().length, 18);
  // Invalid input falls back to the default.
  for (const bad of [null, undefined, "x", [], [["Unknown"]]])
    assert.deepEqual(JSON.parse(JSON.stringify(normalizeColumns(bad))), fallbackCopy);
  // A company missing from a saved layout joins the currently shortest column.
  const partial = normalizeColumns([["Google"], ["Vercel"]]);
  assert.deepEqual(Array.from(partial.flat()).sort(), Array.from(names).sort());
  const grown = partial.map(columnHeight);
  assert(Math.max(...grown) - Math.min(...grown) <= 3.53, JSON.stringify(grown));
});

test("moveCompany reorders within a column, moves across columns and prunes empties", () => {
  const { moveCompany } = runInNewContext("({ moveCompany })", page);
  const moved = (...args) => JSON.parse(JSON.stringify(moveCompany(...args)));
  assert.deepEqual(moved([["A", "B", "C"]], "A", 0, 2), [["B", "C", "A"]]);
  assert.deepEqual(moved([["A", "B"], ["C"]], "A", 1, 1), [["B"], ["C", "A"]]);
  assert.deepEqual(moved([["A", "B"], ["C"]], "B", 0, 1), [["A", "B"], ["C"]]);
  // Moving the only card of a column to a new column prunes the empty one.
  assert.deepEqual(moved([["A"], ["B"]], "A", 2, 0), [["B"], ["A"]]);
  assert.deepEqual(moved([["A", "B"]], "A", 1, 0), [["B"], ["A"]]);
  // Pruning a column before the target shifts the target index.
  assert.deepEqual(moved([["A"], ["B"], ["C"]], "C", 0, 0), [["C", "A"], ["B"]]);
  // An unknown company leaves the layout untouched.
  assert.deepEqual(moved([["A"]], "Z", 0, 0), [["A"]]);
});

test("a synced layout from the server rebuilds columns and nav without losing the selection", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  const swapped = [
    ["Google"],
    ["Host", "Cognition"],
    ["Anthropic", "OpenAI", "Meta", "Modal", "CloudFerro"],
    ["Boundless", "AWS", "Expo", "Exa", "Fish Audio"],
    ["Cloudflare Main", "Cloudflare Sub", "Vercel", "Apple", "ElevenLabs"],
  ];
  const next = "1797890000123456999";
  p.context.respond = (url) => url.startsWith("changes")
    ? ok({ ver: next, at: sample.time, items: {}, layout: swapped })
    : status(304);
  await p.refresh();
  const markup = p.nodes.columns.markup;
  assert.ok(markup.indexOf('data-company="Google"') < markup.indexOf('data-company="Host"'));
  assert.deepEqual(
    JSON.parse(runInNewContext("JSON.stringify(companyColumns)", p.context)),
    swapped,
  );
  assert.deepEqual(JSON.parse(p.context.localStorage.getItem("llm-usage-layout-v1")), swapped);
  assert.match(p.nodes.companies.innerHTML, /<button data-col="0">Google<\/button>/);
  assert.match(p.nodes.companies.innerHTML, /<button data-col="1">Host<\/button>/);
  assert.match(p.nodes.focus.markup, /70%/, "claude stays selected");
  assert.deepEqual(p.patches, []);
  assert.equal(p.focusWrites(), 0);
});

test("the summary carries the layout so a first paint has no flash", async () => {
  const p = deltaPage();
  p.context.respond = (url) => url === "summary.json"
    ? ok({ ver: version, at: sample.time, items: { claude: reading(70) }, layout: [["Google"], ["Vercel", "Host"]] })
    : ok(reading(70));
  await p.refresh();
  const markup = p.nodes.columns.markup;
  assert.ok(markup.startsWith('<div class="col"><section data-company="Google">'));
  assert.ok(markup.indexOf('data-company="Vercel"') < markup.indexOf('data-company="Host"'));
});

test("a layout change is persisted with a relative PUT request", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  const calls = [];
  p.context.respond = (url, options) => {
    calls.push(JSON.parse(JSON.stringify([url, options.method, options.headers, JSON.parse(options.body)])));
    return ok({ ver: "3", columns: null });
  };
  await p.context.saveLayout();
  assert.deepEqual(calls, [[
    "layout",
    "PUT",
    { "Content-Type": "application/json" },
    { columns: JSON.parse(runInNewContext("JSON.stringify(companyColumns)", p.context)) },
  ]]);
});

test("the reset button deletes the saved layout and restores the default columns", async () => {
  const p = deltaPage(storedPage());
  p.reset();
  const calls = [];
  p.context.respond = (url, options) => {
    calls.push([url, options.method]);
    return ok({ ver: "2", columns: null });
  };
  runInNewContext("companyColumns = normalizeColumns([['Google'], ['Host']])", p.context);
  await p.nodes.reset.onclick();
  assert.deepEqual(calls, [["layout", "DELETE"]]);
  assert.equal(
    runInNewContext("JSON.stringify(companyColumns)", p.context),
    runInNewContext("JSON.stringify(DEFAULT_COMPANY_COLUMNS)", p.context),
  );
  assert.ok(
    p.nodes.columns.markup.indexOf('data-company="Host"') <
      p.nodes.columns.markup.indexOf('data-company="Google"'),
  );
});

test("every service has a spec and renders a reading, plot, cell and dialog", () => {
  const { companies, specs } = runInNewContext("({ companies, specs: METER_META })", page);
  const kinds = new Set(["quota", "promo", "rate", "balance", "aws", "queue", "board", "t3", "pick"]);
  const rows = companies.flatMap((company) => company.rows);
  assert.equal(companies.length, 18);
  assert.equal(rows.length, 45);
  assert.deepEqual(Object.keys(specs).sort(), Array.from(rows, ([key]) => key).sort());
  const items = Object.fromEntries(rows.map(([key]) => [key, {
    ...sample, left: 80, used: 2, limit: 10, remaining: 8, total: 10, balance: 8,
    rate: 1, refill: 3, budget: 10, spent: 2, gross: 2, credit: 2, net: 0,
    jobs: 1, capacity: 2, open: 4, running: key === "board" || key === "t3Threads" ? 1 : true,
    done: 2,
    ...(key.startsWith("eas") ? { usedIos: 2, limitIos: 15, usedTotal: 2, limitTotal: 30, waived: 1 } : {}),
    ...(specs[key].kind === "pick" ? {
      total: 6, recentTotal: 1, fallback: 1,
      keys: ["boundless"], totals: [6], recentTotals: [1], topRoutes: [["sonnet-boundless", 6]],
      recentRoutes: [["sonnet-boundless", 1]], pickHistory: [[end, 6]],
    } : {}),
  }]));
  const built = page.buildMeters(items);
  let opened = 0;
  elements.detail = {
    style: { setProperty() {} },
    querySelector: () => ({}),
    showModal() { opened++; },
  };
  for (const [key, name, period] of rows) {
    assert(kinds.has(specs[key].kind), key);
    const m = built[key];
    assert(!m.missing, key);
    assert.equal(page.meter(key, name, period, m.d).value, m.value);
    page.showDetails(m);
    assert(elements.detail.innerHTML.includes(m.title));
    const plot = page.plot(m);
    assert.match(plot, specs[key].kind === "queue" ? /class="queue"/ : /<svg/);
    assert.doesNotMatch(page.cell(m) + page.plot(m, true) + elements.detail.innerHTML,
      /NaN|undefined|Infinity|<circle/);
  }
  assert.equal(opened, rows.length);
});

test("all charts extend their newest reading horizontally to the latest collection time", async () => {
  mockDeck();
  const later = end + 2 * hour;
  const reset = Date.parse("2027-01-01T00:00Z");
  const monthStart = Date.parse("2026-12-01T00:00Z");
  const items = {
    board: { time: iso(end), open: 4, running: 1, boardHistory: [[end, 4, 1]] },
    t3Threads: {
      time: iso(end), period: 86400000, running: 1, done: 1,
      t3History: [[end, 1, 1]],
    },
    claude: { ...sample, left: 80, history: [[end, 80, end + hour]] },
    gcp: {
      time: iso(end), reset: iso(reset), period: reset - monthStart,
      budget: 5, spent: 0, credit: 0, net: 0, spentHistory: [[end, 0, reset]],
    },
    boundlessRate: {
      time: iso(end), reset: null, period: 5 * hour, refill: 3, rate: 0,
      rateHistory: [[end, 0, null]],
    },
    colab: {
      time: iso(end), reset: null, period: 30 * 24 * hour, balance: 2500, grant: 2000,
      balanceHistory: [[end, 2500, null]],
    },
  };
  page.fetch = async () => ({ ok: true, json: () => ({ at: iso(later), items }) });
  await page.refresh(true);
  for (const key of ["claude", "gcp", "boundlessRate", "colab"]) {
    const plot = page.plot(page.buildMeters(items)[key], true);
    const coords = plot.match(/<polyline points="([^"]+)"/)[1].split(" ").map(Number);
    assert.equal(coords.length, 4, key);
    assert(coords[0] < 317 && coords[2] === 317, key);
    assert.equal(coords[1], coords[3], key);
    assert(plot.includes(`<span>${page.fmt(later)}</span>`), key);
  }
  const board = page.plot(page.buildMeters(items).board, true);
  const lines = [...board.matchAll(/<polyline points="([^"]+)"/g)];
  assert.deepEqual(lines.map(([, points]) => points.split(" ").map(Number)), [
    [290.83, 4, 317, 4], [290.83, 15.2, 317, 15.2],
  ]);
  const t3 = page.plot(page.buildMeters(items).t3Threads, true);
  const t3Lines = [...t3.matchAll(/<polyline points="([^"]+)"/g)];
  assert.deepEqual(t3Lines.map(([, points]) => points.split(" ").map(Number)), [
    [290.83, 32, 317, 32], [290.83, 46, 317, 46], [290.83, 46, 317, 46],
  ]);
  assert(t3.includes(`<span>${page.fmt(later)}</span>`));
  // A reading older than one full period still draws horizontally across the window.
  const stale = page.chartWindow([[end - 10 * hour, 50, null]], 5 * hour, end);
  assert.equal(stale.samples.length, 2);
  assert.equal(stale.samples[0][0], end - 5 * hour);
  assert.equal(stale.samples[1][0], end);
  // A compacted flat run (or sloped segment) spanning the left edge anchors at start instead of leaving a gap.
  const anchored = page.chartWindow(
    [[end - 6 * hour, 100, null], [end - 3 * hour, 100, null], [end, 40, end + 2 * hour]],
    5 * hour, end,
  );
  assert.deepEqual(
    Array.from(anchored.samples, (row) => Array.from(row)),
    [[end - 5 * hour, 100, null], [end - 3 * hour, 100, null], [end, 40, end + 2 * hour]],
  );
  const sloped = page.chartWindow(
    [[end - 6 * hour, 80, end + hour], [end - 4 * hour, 60, end + hour], [end, 50, end + hour]],
    5 * hour, end,
  );
  assert.deepEqual(
    Array.from(sloped.samples, (row) => Array.from(row)),
    [[end - 5 * hour, 70, end + hour], [end - 4 * hour, 60, end + hour], [end, 50, end + hour]],
  );
  // Stacked count charts interpolate all count columns across the left edge without losing width.
  const stackedEdge = page.chartWindow(
    [[end - 6 * hour, 10, 2, 4], [end - 4 * hour, 14, 4, 8], [end, 14, 4, 8]],
    5 * hour, end,
  );
  assert.deepEqual(Array.from(stackedEdge.samples[0]), [end - 5 * hour, 12, 3, 6]);
  // Restore renderedAt for subsequent tests.
  page.fetch = async () => ({ ok: true, json: () => ({ at: sample.time, items }) });
  await page.refresh(true);
});

test("all visible UI font sizes are at least 12px", () => {
  const style = html.match(/<style>([\s\S]*?)<\/style>/)[1];
  const sizes = [...style.matchAll(/font-size:\s*([\d.]+)px/g)].map(([, value]) => Number(value));
  assert(sizes.length > 0);
  for (const size of sizes) assert(size >= 12, `font-size ${size}px is below 12px`);
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  assert.doesNotMatch(script, /font-size:\s*(?:[0-9]|1[01])(?:\.[0-9]+)?px/);
});

test("UI HTML contains no middle dots or em dashes", () => {
  assert.doesNotMatch(html, /[\u00b7\u30fb\u2014]/);
});

test("visible UI text contains no company identifiers", () => {
  const visibleHtml = html
    .replace(/<style>[\s\S]*?<\/style>/g, "")
    .replace(/<script>[\s\S]*?<\/script>/g, "")
    .replace(/<[^>]+>/g, " ");
  const { companies, specs } = runInNewContext("({ companies, specs: METER_META })", page);
  const texts = [
    visibleHtml,
    ...companies.flatMap((c) => [c.name, ...c.rows.flatMap(([, label, period]) => [label, period])]),
    ...Object.values(specs).map((s) => typeof s.about === "function" ? s.about({}) : s.about || ""),
  ].join("\n");
  assert.doesNotMatch(texts, forbidden);
});

test("configured links open safely and follow the general links", async () => {
  const added = [];
  const context = {
    ...page,
    document: {
      ...page.document,
      createElement: () => ({}),
      getElementById: (id) => (id === "links" ? { append: (link) => added.push(link) } : {}),
    },
    fetch: async (url) => ({
      ok: url === "links.json",
      json: async () => [{ label: "Example", url: "https://example.com/" }, { label: "Bad", url: "javascript:alert(1)" }],
    }),
  };
  runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], context);
  await context.showLinks();
  assert.deepEqual(added.map(({ href, textContent, rel }) => [href, textContent, rel]), [["https://example.com/", "Example ↗", "noopener"]]);
});
