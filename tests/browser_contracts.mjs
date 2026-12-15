import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildSummaryCsv, csvCell } from "../static/js/export.js";
import { browserStorage, safeUrl } from "../static/js/dom.js";
import { COURSE_TRACKS, TOPIC_LIBRARY, QUESTIONS, CURRICULUM_SOURCES } from "../static/js/learning-curriculum.js";

assert.equal(COURSE_TRACKS.length, 7);
assert.equal(TOPIC_LIBRARY.length, 44);
assert.equal(QUESTIONS.length, 260);
assert.equal(new Set(QUESTIONS.map(q => q.id)).size, QUESTIONS.length);
assert.equal(QUESTIONS.filter(q => q.practice).length, 40);
for (const q of QUESTIONS) {
  if (q.practice) {
    assert.equal(new Set(q.options.map(x => x.zh)).size, 3);
    assert.equal(q.visual, null);
  }
  const topic = TOPIC_LIBRARY.find(t => t.id === q.topicId);
  assert.ok(topic && COURSE_TRACKS.some(t => t.id === topic.track));
  assert.ok(topic.sourceIds.every(id => CURRICULUM_SOURCES[id]));
  for (const lang of ["zh", "en"]) {
    assert.ok(q.prompt[lang] && q.options[q.answer][lang] && q.explanation[lang], q.id);
  }
}

assert.equal(csvCell(-3.4), '"-3.4"');
assert.equal(csvCell("=1+1"), '"\'=1+1"');
assert.equal(safeUrl(undefined), null);
const etf = { is_etf: true, stock: { asset_type: "etf" }, etf_data: { etf_yield: 0.04, expense_ratio: 0.004 } };
assert.match(buildSummaryCsv(etf, "en"), /"Yahoo indicative yield \(percentage points\)","4"/);
assert.doesNotMatch(buildSummaryCsv({ ...etf, dividend: { yield: 0 } }, "en"), /Yahoo indicative yield/);

// Exercise the renderer with only IDs actually provided by the template.
globalThis.window = { get localStorage() { throw new Error("Disabled"); } };
const store = browserStorage("localStorage");
assert.equal(store.setItem("a", "42"), false);
assert.equal(store.getItem("a"), "42");
store.removeItem("a");
assert.equal(store.getItem("a"), null);

class Element {
  dataset = {};
  children = [];
  textContent = "";
  querySelector() { return new Element(); }
  setAttribute() {}
  append(child) { this.children.push(child); }
  replaceChildren(...children) { this.children = children; }
}
const template = readFileSync(new URL("../templates/index.html", import.meta.url), "utf8");
const elements = new Map([...template.matchAll(/\bid="([^"]+)"/g)].map(m => [m[1], new Element()]));
globalThis.Node = Element;
globalThis.document = {
  documentElement: new Element(), body: new Element(),
  getElementById(id) { assert.ok(elements.has(id), id); return elements.get(id); },
  querySelectorAll: () => [],
  createElement: () => new Element(),
  createTextNode: text => Object.assign(new Element(), { textContent: text }),
};
const { renderResult } = await import("../static/js/render.js");
const { updateBeginnerGuide } = await import("../static/js/beginner.js");
renderResult(etf);
updateBeginnerGuide(etf);
assert.equal(elements.get("kpiYield").textContent, "4%");
assert.match(JSON.stringify(elements.get("beginnerGuide")), /0\.4%/);
renderResult({ stock: {}, data_quality: { official_financial_status: "unavailable" } });
assert.match(elements.get("qualityBanner").textContent, /無法核對官方季報/);
assert.equal(elements.get("kpiEps").textContent, "資料不足");
assert.equal(elements.get("qualityPanel").hidden, true);
const scenarios = {
  stock: { asset_type: "stock" },
  fair_price: { cheap: 68, fair: 102, expensive: 136, pe_p25: 10, pe_p50: 15, pe_p75: 20,
    ttm_eps: 6.8, sample_size: 190, two_year_eps: 5.005, two_year_price: 75.08 },
  quality_score: { cash_conversion: 1.2, piotroski_details: { available_count: 8,
    signals: [{ name: "no_new_shares", available: false, passed: null }] } },
  model_assessments: { safety: { confidence: "reference_only" }, growth: { secondary_eps_target: {} } },
  chart_price: "data:image/png;base64,AA", chart_revenue: "data:image/png;base64,BB", chart_eps: "data:image/png;base64,CC",
};
renderResult(scenarios);
assert.equal(elements.get("qualityPanel").hidden, false);
assert.match(JSON.stringify(elements.get("fairMetrics")), /6.8 × 15/);
assert.match(JSON.stringify(elements.get("fairMetrics")), /75\.08/);
assert.match(JSON.stringify(elements.get("dataSourceList")), /無發股現金流入/);
assert.doesNotMatch(JSON.stringify(elements.get("qualityMetrics")), /資料不足/);
assert.doesNotMatch(JSON.stringify(elements.get("safetyModelDetails")), /reference_only/);
assert.doesNotMatch(JSON.stringify(elements.get("growthModelDetails")), /次要目標/);
assert.equal(elements.get("chartGrid").children.length, 3);
assert.match(buildSummaryCsv(scenarios, "en"), /"Price scenario P50","102"/);
renderResult({ stock: {}, data_quality: { valuation_status: "nonpositive" } });
assert.equal(elements.get("qualityPanel").hidden, true);
assert.match(elements.get("valuationNote").textContent, /非正值/);
assert.equal(elements.get("fairMetrics").children.length, 0);
const bank = {
  stock: { asset_type: "stock" },
  model_assessments: { safety: {
    model_version: "financial_sector_v1", status: "financial_structure", report_type: "basi",
    components: { equity_assets: { value: 0.06 } }, flags: ["net_loss"], peer_count: 6, peer_median: 0.08,
  } },
};
renderResult(bank);
assert.match(JSON.stringify(elements.get("safetyModelDetails")), /合併權益/);
assert.match(JSON.stringify(elements.get("safetyModelDetails")), /本期淨損/);
assert.match(buildSummaryCsv(bank, "en"), /"Peer equity median","0.08"/);
const undated = { ...etf, etf_data: { nav_price: 100, nav_status: "undated" } };
renderResult(undated);
assert.equal(elements.get("kpiFair").textContent, "—");
assert.match(elements.get("valuationNote").textContent, /未提供淨值日期/);
assert.doesNotMatch(JSON.stringify(elements.get("safetyModelDetails")), /合併權益/);
assert.match(buildSummaryCsv(undated, "en"), /"NAV status","undated"/);
const concentrated = {
  ...scenarios,
  fair_price: { ...scenarios.fair_price, earnings_check: {
    flags: ["concentrated"], median_price: 61.5, median_eps: 4.1, years: 3,
  } },
  data_quality: { revised_closes: ["2026-01-05"] },
};
renderResult(concentrated);
assert.match(elements.get("qualityBanner").textContent, /上次快照/);
assert.match(buildSummaryCsv(concentrated, "en"), /"Revised closes","2026-01-05"/);
assert.match(elements.get("kpiFair").textContent, /61\.5/);
assert.match(elements.get("kpiFairLabel").textContent, /跨年/);
assert.match(buildSummaryCsv(concentrated, "en"), /"Median earnings scenario","61.5"/);
renderResult(scenarios);
assert.doesNotMatch(elements.get("kpiFairLabel").textContent, /跨年/);
console.log("Browser contracts passed");
