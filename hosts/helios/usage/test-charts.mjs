import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

// Exercise the actual page script without starting its refresh loop.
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
    const output = page.chart("Test", data, end);
    const coords = output
      .match(/<polyline points="([^"]+)"/)[1]
      .split(" ")
      .map(Number);
    const [full, half, empty] = coords.filter((_, i) => i % 2);
    assert(full < half && half < empty);
    assert.equal((full + empty) / 2, half);
    assert.equal(page.meter("test", "Test", "週間", data, end).value, "0%");
    assert.doesNotMatch(output, /NaN|undefined|Infinity/);
  }
});

test("one measurement gets a reset guide, never a fabricated observation", () => {
  for (const data of [
    { ...sample, left: 25 },
    page.promo({ ...sample, period: 24 * hour, used: 10, limit: 75 }),
  ]) {
    const snapshot = JSON.stringify(data);
    const start = Date.parse(data.reset) - data.period;
    const plot = page.chart("Test", data, end);
    assert(plot.includes(`${page.fmt(start)}〜`));
    assert.match(plot, /class="origin" d="M3.00 4.00/);
    assert.equal(page.readings(data).length, 1);
    assert.equal(JSON.stringify(data), snapshot);
    for (const reset of [null, iso(end - hour), iso(end + data.period + hour)]) {
      assert.doesNotMatch(page.chart("Test", { ...data, reset }, end), /class="origin"/);
    }
  }
});

test("round only displayed percentages, preserving readings and cents", () => {
  const promo = page.promo({ ...sample, limit: 75, used: 0.74 });
  const m = page.meter("duetDay", "Duet", "24時間", promo, end);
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
  const meters = page.buildMeters(
    {
      claude,
      duet,
      duetDay: credit,
      duetWeek: { ...credit, limit: 500, period: sample.period },
    },
    now,
  );
  assert.equal(meters.claude.value, "15%");
  assert.match(meters.claude.extra, /週間上限の 1%/);
  assert.equal(meters.duet, undefined);
  assert.equal(meters.duetDay.value, "87%");
  assert.equal(meters.duetWeek.value, "98%");
  assert.match(meters.duetDay.extra, /\$65\.00/);
  const missing = page.buildMeters({ claude, duet: { ...duet, error: true } }, now);
  assert.equal(missing.claude.extra, "");
  assert.match(page.cell(missing.duetDay), /取得できません/);
});

test("collected values are shown as is and earlier plan expiry takes priority", () => {
  const data = { ...sample, left: 10, end: iso(end + hour / 2) };
  const row = (d) => page.meter("devin", "Devin", "週間", d, end);
  assert.match(row(data).next, /契約終了/);
  assert.doesNotMatch(row(data).next, /リセット/);
  assert.equal(row({ ...data, reset: iso(end - hour), end: iso(end - 1) }).value, "10%");
  assert.doesNotMatch(page.cell(row({ ...data, time: iso(end - 24 * hour) })), /古いデータ/);
  assert.match(page.cell(row({ ...data, error: true })), /古いデータ/);
});

test("Gemini app charts have their own five-hour and weekly windows", () => {
  const now = Date.now();
  const app = { ...sample, time: iso(now - 60000), reset: iso(now + hour) };
  const meters = page.buildMeters(
    {
      geminiFiveHour: { ...app, period: 5 * hour, left: 99 },
      geminiWeek: { ...app, left: 100 },
      antigravity: { ...app, left: 0.27 },
    },
    now,
  );
  assert.equal(meters.geminiFiveHour.value, "99%");
  assert.equal(meters.geminiWeek.value, "100%");
  assert.equal(meters.antigravity.value, "0%");
  for (const [m, hours] of [
    [meters.geminiFiveHour, 5],
    [meters.geminiWeek, 168],
  ]) {
    assert(page.cell(m).includes(`${page.fmt(now + hour - hours * hour)}〜`));
  }
  assert.doesNotMatch(
    page.cell(page.buildMeters({ antigravity: app }, now).geminiWeek),
    /class="chart"/,
  );
});

test("provider columns keep their order and Dots uses capacity instead of a percentage", () => {
  const dots = { jobs: 2, capacity: 6, running: true, time: iso(end) };
  const meters = page.buildMeters({ dots }, end);
  const groups = {};
  for (const [key, m] of Object.entries(meters)) (groups[m.company.name] ??= []).push(key);
  assert.deepEqual(groups, {
    Anthropic: ["duetDay", "duetWeek", "claude"],
    Google: ["geminiFiveHour", "geminiWeek", "antigravity"],
    OpenAI: ["codex", "dots"],
    Cognition: ["devin"],
    Meta: ["muse"],
  });
  const out = page.cell(meters.dots);
  assert.equal(out.match(/class="busy"/g).length, 2);
  assert.equal(out.match(/<i[ >]/g).length, 6);
  assert.doesNotMatch(out, /class="chart"|%/);
});

test("expanded history keeps its time labels", () => {
  const data = { ...sample, history: times.map((t, i) => [t, 100 - 50 * i]) };
  const m = page.meter("codex", "Codex", "週間", data, end);
  const expanded = page.plot(m, true);
  assert.match(expanded, /<polyline /);
  const start = page.fmt(Date.parse(data.reset) - data.period);
  assert.ok(expanded.includes(`<span>${start}</span><span>${page.fmt(end)}</span>`));
});

test("only balances strictly below even pace are red, before rounding", () => {
  const data = { ...sample, period: 5 * hour };
  const row = (left, reset = data.reset) =>
    page.meter("test", "Test", "5時間", { ...data, left, reset }, end);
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
      { from: 0, to: 100 },
      { from: 100, to: 200 },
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
      [end - 2 * hour, 70],
      [end - hour, 30],
      [end, 30],
    ],
    left: 30,
  };
  const m = page.meter("example", "Test", "5時間", data, end);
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

test("the pace guide covers only cycles with a collected reset", () => {
  const guide = (d) =>
    page.chart("Test", d, end).match(/<path d="([^"]*)" fill="none" stroke="#b5bfcc"/)[1];
  const history = times.map((t, i) => [t, 100 - 10 * i]);
  const past = end - hour;
  const data = { ...sample, period: 2 * hour, history, reset: null, resets: [past] };
  // The cycle ending an hour ago has a guide. Nothing after it is known.
  assert.equal(guide(data).match(/M/g).length, 1);
  assert.match(guide(data), /L160\.00 60\.00$/);
  assert.equal(guide({ ...data, resets: [] }), "");
  // The latest collected reset adds the following cycle.
  assert.equal(guide({ ...data, reset: iso(end + hour) }).match(/M/g).length, 2);
});
