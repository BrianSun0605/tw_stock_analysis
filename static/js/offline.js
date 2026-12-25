import { byId, node, replace } from "./dom.js";
import { initI18n, isEnglish, t } from "./i18n.js";
import { initLearning } from "./learning.js";

initI18n();
initLearning();

const field = byId("lookup");
const status = byId("snapshotDate");
const L = (zh, en) => isEnglish() ? en : zh;
let securities = [];

function showMatches() {
  const term = field.value.trim().toLowerCase();
  if (!term) return replace("matches", []);
  const rows = securities.filter(([code, name]) =>
    code.toLowerCase().includes(term) || name.toLowerCase().includes(term)
  ).slice(0, 20);
  replace("matches", rows.length ? rows.map(([code, name, market, type]) =>
    node("li", { text: [code, name, t(market), type.toUpperCase()].join(" · ") })
  ) : node("li", { text: L("清單內沒有相符項目", "No match in the saved list") }));
}

field.addEventListener("input", showMatches);
try {
  const response = await fetch("/offline/securities.json");
  const snapshot = await response.json();
  securities = snapshot.securities;
  const date = snapshot.updated_at || L("未提供日期", "Date unavailable");
  status.textContent = [L("清單日期", "List date"), date, snapshot.source, securities.length].join(" · ");
  showMatches();
} catch {
  field.disabled = true;
  status.textContent = L("清單暫時無法使用，仍可進入小教室。", "Search unavailable. Lessons are still available.");
}
