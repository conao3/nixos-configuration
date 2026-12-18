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
    querySelectorAll() {
      return [];
    },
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
    assert.equal(promo.history[1][2], limit / 2);
    meters.push(promo);
  }
  for (const data of meters) {
    const output = page.row("test", "Test", data, end);
    const coords = output
      .match(/<polyline points="([^"]+)"/)[1]
      .split(" ")
      .map(Number);
    const [full, half, empty] = coords.filter((_, i) => i % 2);
    assert(full < half && half < empty);
    assert.equal((full + empty) / 2, half);
    assert.match(output, /width:0%/);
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
    assert(plot.includes(`data-origin="${start}"`));
    assert.match(plot, /class="origin" d="M3.00 4.00/);
    assert.equal(page.readings(data).length, 1);
    assert.equal(JSON.stringify(data), snapshot);
    for (const reset of [null, iso(end - hour), iso(end + data.period + hour)]) {
      assert.doesNotMatch(page.chart("Test", { ...data, reset }, end), /class="origin"/);
    }
  }
});

test("Duet plan usage never creates an additional balance", () => {
  const now = Date.now();
  const claude = { ...sample, time: iso(now - 60000), reset: iso(now + hour), left: 15 };
  const duet = { time: claude.time, reset: claude.reset, used: 1 };
  const credit = { ...duet, used: 10, limit: 75, period: 24 * hour };
  assert.equal(page.promo(duet), null);
  page.renderCharts({
    claude,
    duet,
    duetDay: credit,
    duetWeek: { ...credit, limit: 500, period: sample.period },
  });
  assert.match(elements.list.innerHTML, />15%<\/b>/);
  assert.match(elements.list.innerHTML, /週間上限の 1%/);
  assert.doesNotMatch(elements.list.innerHTML, /99%|data-service="duet"/);
  const before = elements.promo.innerHTML;
  assert.equal(before.match(/class="chart"/g).length, 2);
  assert(before.indexOf('data-service="duetDay"') < before.indexOf('data-service="duetWeek"'));
  page.renderCharts({ claude, duet: { ...duet, error: true } });
  assert.doesNotMatch(elements.list.innerHTML, /週間上限の/);
  assert.match(elements.promo.innerHTML, /取得できません/);
});

test("an expired allowance is not advertised and earlier plan expiry takes priority", () => {
  const data = { ...sample, left: 10, end: iso(end + hour / 2) };
  const row = (d) => page.row("devin", "Devin", d, end);
  assert.match(row(data), /契約終了/);
  assert.doesNotMatch(row(data), /リセット/);
  assert.doesNotMatch(row({ ...data, end: iso(end - 1) }), /class="track"|>10%<\/b>/);
  assert.match(row({ ...data, error: true }), /古いデータ/);
});

test("Gemini app charts have their own five-hour and weekly windows", () => {
  const now = Date.now();
  const app = { ...sample, time: iso(now - 60000), reset: iso(now + hour) };
  page.renderCharts({
    geminiFiveHour: { ...app, period: 5 * hour, left: 99 },
    geminiWeek: { ...app, left: 100 },
    antigravity: { ...app, left: 0.27 },
  });
  const charts = elements.gemini.innerHTML;
  assert.equal(charts.match(/class="chart"/g).length, 2);
  assert.match(charts, /5時間<\/strong><b>99%/);
  assert.match(charts, /週間<\/strong><b>100%/);
  for (const hours of [5, 168]) {
    assert(charts.includes('data-origin="' + (now + hour - hours * hour) + '"'));
  }
  assert.match(elements.list.innerHTML, />0.27%<\/b>/);
  page.renderCharts({ antigravity: app });
  assert.doesNotMatch(elements.gemini.innerHTML, /class="chart"/);
});
