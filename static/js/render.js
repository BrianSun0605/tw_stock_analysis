import { byId, compactMoney, money, node, number, percentDecimal, percentPoint, present, replace, safeUrl } from "./dom.js";
import { isEnglish, t } from "./i18n.js";

const componentNames = {
  growth: "成長性", valuation: "估值", profitability: "獲利能力",
  quality: "品質力", momentum: "價格動能", stability: "穩定性", cashflow: "現金流",
};
const signalNames = { positive: "正向", negative: "負向", neutral: "中性" };
const assetTypeNames = {
  stock: "公司財務安全", tdr: "公司財務安全", etf: "ETF 結構安全",
  etn: "ETN 結構安全", reit: "REIT 結構安全", preferred_stock: "特別股財務安全",
};

function setText(id, value) { byId(id).textContent = t(String(value)); }
function L(zh, en) { return isEnglish() ? en : zh; }
function unit(value, zh, en) { return present(value) ? `${value} ${L(zh, en)}` : value; }
function metric(label, value, note) {
  const children = [node("dt", { text: t(String(label)) }), node("dd", { text: t(String(value)) })];
  if (note) children.push(node("small", { text: t(String(note)) }));
  return node("dl", { className: "metric" }, children);
}
function empty(text = "目前沒有可呈現的資料") { return node("p", { className: "empty-copy", text: t(text) }); }
function localizedRiskMessage(message) {
  if (!isEnglish()) return message;
  const value = String(message || "");
  let match = value.match(/^Altman Z-Score ([\d.]+)，財務結構(穩健|需警惕|處於灰色地帶)$/);
  if (match) {
    const meanings = { "穩健": "financial structure appears resilient", "需警惕": "financial structure needs caution", "處於灰色地帶": "financial structure is in the gray zone" };
    return `Altman Z-Score ${match[1]}; ${meanings[match[2]]}.`;
  }
  match = value.match(/^股價 ([\d.]+) 顯著高於 Graham Number ([\d.]+)，價值投資角度偏貴$/);
  if (match) return `Market price ${match[1]} is materially above the Graham Number ${match[2]}; it appears expensive under this value-investing reference.`;
  match = value.match(/^(溢價|折價) ([\d.]+)%，請核對市價與淨值的時間$/);
  if (match) return `${match[2]}% ${match[1] === "溢價" ? "premium" : "discount"}. Check price and NAV timestamps.`;
  return t(value);
}

const financeLabels = {
  equity_assets: ["合併權益／資產", "Equity / assets"],
  income_assets_ytd: ["累計淨利／期末資產", "YTD profit / closing assets"],
  comprehensive_assets_ytd: ["累計綜合損益／期末資產", "YTD comprehensive income / closing assets"],
  loans_deposits: ["放款淨額／存款及匯款", "Net loans / deposits and remittances"],
};
const financeFlags = {
  nonpositive_equity: ["權益非正", "Nonpositive equity"],
  below_median_equity: ["權益比低於同業中位數", "Equity ratio below peer median"],
  net_loss: ["本期淨損", "YTD net loss"],
  comprehensive_loss: ["本期綜合損失", "YTD comprehensive loss"],
};
function navNote(etf) {
  const text = {
    matched: ["同日收盤價與 NAV", "Same-date close and NAV"],
    mismatch: ["淨值日期與最新收盤日不同", "NAV date differs from the latest close"],
    currency_mismatch: ["行情幣別與台幣淨值不符", "Price currency differs from TWD NAV"],
    pending_close: ["尚未確認今日收盤價", "Awaiting the closing price"],
    stale: ["行情或淨值日期無法使用", "Stale or invalid market data"],
    undated: ["來源未提供淨值日期", "NAV date not provided"],
    missing: ["缺少有效淨值", "Missing NAV"],
  };
  const status = etf.nav_status || (etf.nav_price ? "undated" : "missing");
  return L(...(text[status] || text.missing));
}

function renderHeader(data) {
  const stock = data.stock || {};
  const growth = data.model_assessments?.growth || {};
  const safety = data.model_assessments?.safety || {};
  setText("stockName", stock.name || "名稱資料不足");
  setText("stockEnglish", stock.name_en || "");
  setText("stockMeta", [stock.stock_id, t(stock.market || ""), t(stock.industry || "")].filter(Boolean).join(" · ") || "資料不足");
  setText("stockPrice", money(stock.current_price));
  const change = stock.day_change_pct;
  setText("stockChange", present(change) ? L(`單日 ${Number(change) >= 0 ? "+" : ""}${percentPoint(change)}`, `Daily ${Number(change) >= 0 ? "+" : ""}${percentPoint(change)}`) : "漲跌資料不足");
  byId("stockChange").className = present(change) ? (Number(change) >= 0 ? "positive" : "negative") : "";
  setText("priceDate", stock.price_date ? L(`價格日期 ${stock.price_date}`, `Price date ${stock.price_date}`) : "價格日期未提供");
  const setGrade = (prefix, assessment, fallbackText) => {
    const candidate = assessment.rating || assessment.reference_rating || assessment.experimental_rating;
    const grade = ["A", "B", "C", "D", "E", "F"].includes(candidate) ? candidate : "N/A";
    const isReference = !assessment.rating && grade !== "N/A";
    setText(`${prefix}RatingBadge`, grade);
    byId(`${prefix}RatingBadge`).className = `rating ${grade === "N/A" ? "n-a" : grade.toLowerCase()}`;
    setText(`${prefix}RatingText`, grade === "N/A" || isReference ? fallbackText : `${number(assessment.score, 1)} / 100`);
  };
  const growthReference = growth.reference_rating || growth.experimental_rating;
  const safetyReference = safety.reference_rating;
  setGrade("growth", growth, growthReference ? L(`參考 ${growthReference}`, `Reference ${growthReference}`) : "暫不評級");
  setText("growthRatingMeta", growthReference ? L("營收模型仍待歷史驗證", "Revenue model pending validation") : t(growth.note || "暫不評級"));
  byId("safetyRatingBadge").hidden = safety.model_version === "financial_sector_v1";
  setGrade("safety", safety, safety.status === "financial_structure" ? L("金融業檢核", "Financial sector") : safetyReference ? L(`參考 ${safetyReference}`, `Reference ${safetyReference}`) : safety.reference_band ? L("公式參考", "Formula reference") : safety.experimental_rating ? L(`實驗 ${safety.experimental_rating}`, `Experimental ${safety.experimental_rating}`) : "暫不評級");
  setText("safetyRatingMeta", safety.statement_period || (safetyReference ? L("僅供結構篩檢", "Structural screen only") : t(safety.note || "暫不評級")));
}

function renderQualityBanner(data) {
  const coverage = data.health_score?.coverage;
  const mapping = data.data_quality?.stock_mapping_source || "unknown";
  const banner = byId("qualityBanner");
  const status = data.data_quality?.official_financial_status;
  const warnings = [];
  const q = data.data_quality || {};
  if (q.price_stale) warnings.push(L("行情為舊快取，已停用價格估算。", "Cached close. Price estimates paused."));
  if (q.revisions?.length || q.revised_closes?.length) warnings.push(L("數值與上次快照有差異，請展開資料來源。", "Changes since last snapshot. See data sources."));
  if (q.eps_conflicts?.length) warnings.push(L("單季 EPS 來源有差異，請核對原始財報。", "EPS sources differ. Check original filings."));
  if (status === "unavailable") warnings.push(L("無法核對官方季報，請查閱各欄位來源。", "Official statements unavailable. Check individual sources."));
  if (status === "stale" || data.data_provenance?.latest_revenue?.status === "stale") warnings.push(L("部分官方資料為舊快照。", "Some official data is stale."));
  if (!data.is_etf && !data.eps) warnings.push(L("單季 EPS 缺漏，部分估值停用。", "Quarterly EPS unavailable. Some valuations are disabled."));
  if (!data.is_etf && !data.revenue) warnings.push(L("月營收缺漏，成長估計停用。", "Monthly revenue missing. Growth estimate disabled."));
  if (data.model_assessments?.growth?.input_uses_fallback) warnings.push(L("成長估計含備援月份。", "Growth estimate includes fallback months."));
  if (data.is_etf || data.stock?.asset_type === "etf") {
    const etf = data.etf_data || {};
    banner.className = warnings.length ? "quality-banner warning" : "quality-banner";
    banner.textContent = [navNote(etf), ...warnings].join(" · ");
    return;
  }
  if (!present(coverage) || Number(coverage) < .7) {
    banner.className = "quality-banner warning";
    banner.textContent = L(`部分維度缺少資料，請查看各項說明。股票清單：${mapping}。`, `Some dimensions lack data. See individual notes. Security master: ${mapping}.`);
  } else {
    banner.className = "quality-banner";
    banner.textContent = L(`本次健康度資料覆蓋率 ${percentDecimal(coverage, 0)}；缺漏維度已標示為「資料不足」，未以零分代替。股票清單：${mapping}。`, `Health-data coverage is ${percentDecimal(coverage, 0)}; missing dimensions are marked as insufficient data, not treated as zero. Security master: ${mapping}.`);
  }
  if (warnings.length) {
    banner.className = "quality-banner warning";
    banner.textContent += " " + warnings.join(" ");
  }
}

function renderFactsSummary(data) {
  const provenance = data.data_provenance || {};
  const quality = data.data_quality || {};
  const price = provenance.current_price || {};
  const latestRevenue = provenance.latest_revenue || {};
  const sourceText = [price.source, latestRevenue.source].filter(Boolean).join("／") || "來源未標示";
  const statusText = price.status === "stale" ? t("資料為舊快照") : price.source?.startsWith("FinMind") ? L("行情使用 FinMind 備援", "FinMind daily prices") : price.status === "fallback" ? "行情使用 Yahoo 備援" : "官方／可信資料";
  replace("factsSummary", [
    metric("標的與價格日期", `${data.stock?.stock_id || "—"} · ${data.stock?.price_date || "日期不足"}`),
    metric("主要資料來源", sourceText),
    metric("備援狀態", statusText),
    data.is_etf || data.stock?.asset_type === "etf"
      ? metric(L("淨值配對", "NAV alignment"), navNote(data.etf_data || {}))
      : metric("缺漏狀態", present(quality.health_coverage) ? L(`健康資料覆蓋 ${percentDecimal(quality.health_coverage, 0)}`, `Health-data coverage ${percentDecimal(quality.health_coverage, 0)}`) : "核心資料不足"),
  ]);
}

function renderKpis(data) {
  const fair = data.fair_price || {};
  const health = data.health_score || {};
  const dividend = data.dividend || {};
  setText("kpiPe", present(fair.current_pe) ? unit(number(fair.current_pe), "倍", "x") : "資料不足");
  const check = fair.earnings_check;
  const normalized = check?.flags?.length && present(check.median_price);
  if (normalized) {
    setText("kpiFairLabel", L("跨年獲利情境", "Normalized earnings"));
    setText("kpiFairBasis", L(`${check.years} 年 EPS 中位數 × P50`, `${check.years}y median EPS × P50`));
  }
  setText("kpiFair", money(normalized ? check.median_price : fair.fair));
  setText("kpiHealth", percentDecimal(health.coverage, 0));
  setText("kpiHealthLevel", L("各項獨立呈現", "Independent dimensions"));
  setText("kpiYield", percentPoint(dividend.yield));
  setText("kpiYieldBasis", dividend.last_completed_year ? L(`${dividend.last_completed_year} 完整年度`, `${dividend.last_completed_year} full year`) : "最近完整年度");
  setText("kpiRevenue", percentPoint(data.revenue?.latest_yoy));
  setText("kpiRevenuePeriod", data.revenue ? `${data.revenue.year}/${String(data.revenue.month).padStart(2, "0")}` : "—");
  setText("kpiEps", present(data.eps?.eps) ? unit(number(data.eps.eps), "元", "TWD") : "資料不足");
  setText("kpiEpsPeriod", data.eps ? `${data.eps.year} Q${data.eps.quarter}` : "—");
}

function setKpi(id, label, value, note) {
  setText(`kpi${id}Label`, label);
  setText(`kpi${id}`, value);
  setText(`kpi${id}${id === "Health" ? "Level" : id === "Yield" ? "Basis" : id === "Revenue" || id === "Eps" ? "Period" : "Basis"}`, note);
}

function setLearningTerm(cardId, term) {
  byId(cardId).querySelector("[data-learning-term]").dataset.learningTerm = term;
}

function applyAssetLayout(data) {
  const isEtf = Boolean(data.is_etf || data.stock?.asset_type === "etf");
  const setHidden = (id, hidden) => { byId(id).hidden = hidden; };
  setHidden("growthModelCard", isEtf);
  setHidden("healthPanel", isEtf);
  setHidden("financialPanel", isEtf);
  setHidden("peerPanel", isEtf);
  setHidden("qualityPanel", isEtf);
  setText("modelTitle", isEtf ? "ETF 結構與交易風險" : "預估與風險篩檢");
  setText("valuationEyebrow", isEtf ? "ETF STRUCTURE" : "VALUATION");
  setText("valuationTitle", isEtf ? "ETF 結構與交易指標" : "估值檢視");
  setText("valuationMethod", isEtf ? "不套用公司估值" : "歷史資料法");
  if (!isEtf) {
    setText("kpiValuationEyebrow", "PRICE & VALUE");
    setText("kpiValuationTitle", "價格與估值");
    setText("kpiValuationNote", "市場價格是否已反映公司獲利");
    setText("kpiFundamentalEyebrow", "BUSINESS HEALTH");
    setText("kpiFundamentalTitle", "公司體質與成長");
    setText("kpiFundamentalNote", "公司是否穩健，且營運是否正在成長");
    setText("kpiIncomeEyebrow", "INCOME");
    setText("kpiIncomeTitle", "收益");
    setText("kpiIncomeNote", "過去配息，不保證未來金額");
    setText("kpiPeLabel", L("本益比試算", "Estimated P/E"));
    setText("kpiPeBasis", L("參考價 ÷ 近四季 EPS", "Price ÷ trailing EPS"));
    setText("kpiFairLabel", L("中位數情境", "Median scenario"));
    setText("kpiFairBasis", L("近四季 EPS × 歷史 P50", "Trailing EPS × P50 P/E"));
    setText("kpiHealthLabel", L("七維度資料覆蓋率", "Health data coverage"));
    setText("kpiYieldLabel", "股利殖利率");
    setText("kpiRevenueLabel", "近月營收 YoY");
    setText("kpiEpsLabel", "最新季 EPS");
    setLearningTerm("kpiPeCard", "pe");
    setLearningTerm("kpiFairCard", "fair_value");
    setLearningTerm("kpiHealthCard", "financial_health");
    setLearningTerm("kpiYieldCard", "yield");
    setLearningTerm("kpiRevenueCard", "revenue_yoy");
    setLearningTerm("kpiEpsCard", "eps");
    return false;
  }

  const etf = data.etf_data || {};
  setText("kpiValuationEyebrow", "MARKET & NAV");
  setText("kpiValuationTitle", "市價與淨值");
  setText("kpiValuationNote", "市價相對基金淨值的位置");
  setText("kpiFundamentalEyebrow", "FUND STRUCTURE");
  setText("kpiFundamentalTitle", "基金結構");
  setText("kpiFundamentalNote", "成本、規模與交易便利性");
  setText("kpiIncomeEyebrow", "INCOME");
  setText("kpiIncomeTitle", "交易與收益");
  setText("kpiIncomeNote", "配息紀錄與流動性，不保證未來報酬");
  setKpi("Pe", "NAV 淨值", money(etf.nav_price), etf.nav_date || navNote(etf));
  setKpi("Fair", "折溢價", present(etf.premium_pct) ? percentPoint(etf.premium_pct) : "—", navNote(etf));
  setKpi("Health", "費用率", percentDecimal(etf.expense_ratio, 3), "長期持有成本");
  if (present(data.dividend?.yield)) {
    setKpi("Yield", "完整年度殖利率", percentPoint(data.dividend.yield), data.dividend?.last_completed_year ? L(`${data.dividend.last_completed_year} 完整年度`, `${data.dividend.last_completed_year} full year`) : "資料不足不代表 0%");
  } else {
    setKpi("Yield", L("參考殖利率", "Indicative yield"), percentDecimal(etf.etf_yield), L("Yahoo 備援，期間未核對", "Yahoo fallback, period unverified"));
  }
  setKpi("Revenue", "管理資產 AUM", compactMoney(etf.total_assets), "基金規模，不是公司市值");
  setKpi("Eps", "日均成交量", present(etf.avg_volume) ? unit(number(etf.avg_volume, 0), "股", "shares") : "資料不足", "交易便利性，不代表報酬");
  setLearningTerm("kpiPeCard", "nav");
  setLearningTerm("kpiFairCard", "premium");
  setLearningTerm("kpiHealthCard", "expense");
  setLearningTerm("kpiYieldCard", "yield");
  setLearningTerm("kpiRevenueCard", "aum");
  setLearningTerm("kpiEpsCard", "volume");
  return true;
}

function renderValuation(data) {
  const fair = data.fair_price;
  if (data.is_etf || data.stock?.asset_type === "etf") {
    const etf = data.etf_data || {};
    setText("valuationNote", present(etf.premium_pct)
      ? L(`${etf.nav_date} 收盤價 ${money(etf.nav_close)} ÷ 同日淨值 − 1。盤中行情不參與試算。`, `${etf.nav_date} closing price ${money(etf.nav_close)} ÷ same-date NAV − 1.`)
      : L(`${navNote(etf)}，折溢價暫停試算且不計分。`, `${navNote(etf)}. Premium excluded from display and scoring.`));
    return replace("fairMetrics", [
      metric("市價", money(data.stock?.current_price)),
      metric("NAV 淨值", money(etf.nav_price), [etf.nav_date || navNote(etf), etf.nav_source].filter(Boolean).join(" · ")),
      ...(present(etf.premium_pct) ? [metric("折溢價", percentPoint(etf.premium_pct))] : []),
      metric("費用率", percentDecimal(etf.expense_ratio, 3)),
      metric("管理資產 AUM", compactMoney(etf.total_assets), "基金規模，不是公司市值"),
      metric("日均成交量", present(etf.avg_volume) ? unit(number(etf.avg_volume, 0), "股", "shares") : "資料不足"),
      metric("追蹤指數", data.stock?.tracking_index || "官方主檔未提供", "追蹤標的可辨識，不代表成分股安全"),
    ]);
  }
  const reasons = {
    source_stale: L("收盤價或 EPS 為過期快取，暫停估值。", "Price or EPS comes from a stale snapshot. Valuation paused."),
    source_conflict: L("單季 EPS 來源差異過大，暫停估值。", "Quarterly EPS sources disagree. Valuation paused."),
    nonpositive: L("近四季 EPS 非正值，無法用本益比估值。", "Nonpositive trailing EPS precludes P/E valuation."),
    stale: L("最新已到申報期限的季報尚未取得，暫停估值。", "Earnings are overdue for this price date. Valuation paused."),
    conflict: L("季度加總與備援 EPS 的正負號不一致，暫停估值。", "Earnings sources disagree on the sign of EPS. Valuation paused."),
    short_history: L("近一年有效本益比不足 60 個交易日，暫不推算價格區間。", "Fewer than 60 usable P/E observations over the past year. No range computed."),
    missing_price: L("缺少有效股價，估值暫停。", "No valid price. Valuation paused."),
    missing: L("無法取得連續四季 EPS 或可核對的近期 EPS。", "Four consecutive quarters or a trailing EPS value are required."),
  };
  const reason = reasons[data.data_quality?.valuation_status];
  setText("valuationNote", reason || (!fair ? reasons.missing :
    L("近一年以季報申報期限近似資訊可得日。各情境沿用歷史本益比分位，未加入成長溢價。單季大額損益仍會影響結果。", "One year of P/E data using filing deadlines as proxies. No growth premium. Unusual quarters can distort the scenarios.")));
  const items = [];
  if (fair) {
    for (const [label, price, multiple] of [
      [L("低分位 P25", "Lower P25"), fair.cheap, fair.pe_p25],
      [L("中位數 P50", "Median P50"), fair.fair, fair.pe_p50],
      [L("高分位 P75", "Upper P75"), fair.expensive, fair.pe_p75],
    ]) {
      if (present(price)) items.push(metric(label, money(price),
        present(multiple) && present(fair.ttm_eps) ? `EPS ${number(fair.ttm_eps, 4)} × ${number(multiple, 4)}` : null));
    }
    if (present(fair.ttm_eps)) items.push(metric(L("近四季 EPS", "Trailing EPS"), number(fair.ttm_eps, 4),
      fair.ttm_source === "quarterly_sum" ? L("連續四季加總", "Four consecutive quarters") : fair.ttm_source));
    if (present(fair.current_pe)) items.push(metric(L("本益比試算", "Estimated P/E"), unit(number(fair.current_pe), "倍", "x"), L("參考價 ÷ 近四季 EPS，與交易所公布值可能略有差異", "Price ÷ trailing EPS may differ from exchange figures")));
    if (present(fair.sample_size)) items.push(metric("歷史樣本數", unit(number(fair.sample_size, 0), "日", "days")));
    const check = fair.earnings_check;
    if (present(check?.median_price)) items.push(metric(
      L(`${check.years} 年獲利中位數情境`, `${check.years}-year median earnings scenario`),
      money(check.median_price), `EPS ${number(check.median_eps, 4)} × ${number(fair.pe_p50, 4)}`));
    if (check?.flags?.length) {
      const flags = {
        concentrated: ["單季占近四季 EPS 至少 40%", "One quarter accounts for at least 40% of earnings"],
        loss_year: ["曾有年度 EPS 非正", "A four-quarter period was unprofitable"],
        wide_range: ["年度 EPS 高低差達兩倍", "Annual earnings vary by at least 2×"],
        deviation: ["近四季 EPS 偏離跨年中位數至少 30%", "Trailing EPS differs from median by at least 30%"],
      };
      const explanations = check.flags.map(key => L(...flags[key])).join(" · ");
      setText("valuationNote", [reason, L(
        `${explanations}。請核對財報附註中的一次性損益。計分依據見七維度健康度。`,
        `${explanations}. Check disclosures for one-off items. See the health panel for the scoring basis.`
      )].filter(Boolean).join(" "));
    }
    if (present(fair.two_year_price)) items.push(metric(L("兩年平均獲利情境", "Two-year earnings scenario"), money(fair.two_year_price),
      L(`近八季 EPS ÷ 2 = ${number(fair.two_year_eps, 4)}，同樣乘以 P50`, `Eight quarters ÷ 2 = ${number(fair.two_year_eps, 4)}, also multiplied by P50`)));
    if (present(fair.largest_quarter_pct)) items.push(metric(L("最大單季占近四季 EPS", "Largest quarter / trailing EPS"), percentPoint(fair.largest_quarter_pct),
      L("若其他季虧損，單季占比可能超過 100%", "Losses in other quarters can push this above 100%")));
    if (present(fair.eps_growth_pct)) items.push(metric(L("近四季 EPS 年增率", "Trailing EPS YoY"), percentPoint(fair.eps_growth_pct)));
    if (present(data.peg?.peg)) items.push(metric(L("歷史 PEG", "Historical PEG"), number(data.peg.peg, 3), L("目前本益比 ÷ 過去 EPS 年增百分點", "Current P/E ÷ past EPS growth in percentage points")));
  }
  replace("fairMetrics", items);
}

function renderHealth(data) {
  const health = data.health_score || {};
  setText("healthCoverage", present(health.coverage) ? L(`覆蓋率 ${percentDecimal(health.coverage, 0)}`, `Coverage ${percentDecimal(health.coverage, 0)}`) : L("覆蓋率 —", "Coverage —"));
  const rows = Object.entries(health.components || {}).map(([key, item]) => {
    const available = item?.status === "available" && present(item.score);
    const detail = key === "valuation" ? L(item?.note, item?.note_en) : null;
    const label = t(componentNames[key] || key);
    const value = available ? number(item.score, 1) : detail ? L("未計分", "N/A") : t("資料不足");
    const track = available
      ? node("progress", { className: "score-track", max: "100", value: Math.max(0, Math.min(100, Number(item.score))), "aria-label": L(`${label}分數`, `${label} score`) })
      : node("span", { className: "score-track", "aria-hidden": "true" });
    return node("div", { className: `score-row${available ? "" : " unavailable"}` }, [
      node("div", { className: "score-label" }, [label, node("small", { text: L(`覆蓋權重 ${item?.weight || "—"}`, `Coverage weight ${item?.weight || "—"}`) })]),
      track,
      node("div", { className: "score-value", text: value }),
      detail ? node("small", { className: "score-detail", text: detail }) : null,
    ]);
  });
  replace("healthComponents", rows.length ? rows : empty());
}

function renderFinancials(data) {
  const f = data.financials || {};
  const definitions = [
    ["毛利率", percentDecimal(f.grossMargins)], ["營業利益率", percentDecimal(f.operatingMargins)],
    ["淨利率", percentDecimal(f.profitMargins)], ["ROE", percentDecimal(f.returnOnEquity)],
    ["ROA", percentDecimal(f.returnOnAssets)], ["負債權益比", present(f.debtToEquity) ? `${number(f.debtToEquity)}%` : "資料不足"],
    ["營收成長", percentDecimal(f.revenueGrowth)], ["盈餘成長", percentDecimal(f.earningsGrowth)],
    ["自由現金流", compactMoney(f.freeCashflow)], ["總現金", compactMoney(f.totalCash)],
    ["總負債", compactMoney(f.totalDebt)], ["每股淨值", money(f.bookValue)],
    ["Beta", number(f.beta)],
    ["52 週高點", money(f.fiftyTwoWeekHigh)], ["52 週低點", money(f.fiftyTwoWeekLow)],
  ];
  const available = definitions.filter(([, value]) => value !== number(null) && value !== "資料不足");
  byId("financialPanel").hidden = !available.length;
  replace("financialMetrics", available.map(([label, value]) => metric(label, value)));
}

const growthFeatureLabels = {
  growth_3m_yoy: ["近 3 個月年增率", "3-month year-over-year growth"],
  growth_6m_yoy: ["近 6 個月年增率", "6-month year-over-year growth"],
  growth_12m_yoy: ["近 12 個月年增率", "12-month year-over-year growth"],
  growth_acceleration: ["近期相對年度的成長加速度", "Recent growth acceleration versus annual growth"],
  recent_momentum: ["近 3 個月相對前 3 個月動能", "Recent 3-month momentum versus the prior 3 months"],
  monthly_yoy_volatility: ["月年增率波動度", "Volatility of monthly year-over-year growth"],
  log_revenue_trend_annualized: ["近 12 個月營收趨勢年化", "Annualized trend across the latest 12 months"],
  seasonality_variation: ["近 12 個月季節性變異", "Seasonality variation across the latest 12 months"],
  log_trailing_revenue: ["近 12 個月營收規模（log10）", "Trailing-12-month revenue scale (log10)"],
};

function formulaList(rows) {
  return node("dl", { className: "formula-list" }, rows.flatMap(([label, value]) => [
    node("dt", { text: label }), node("dd", { text: value }),
  ]));
}

function growthFormulaContent(formula) {
  if (!formula?.type) return empty(L("完整公式需要可用的模型 artifact。", "A usable model artifact is required to show the full formula."));
  const featureRows = (formula.features || []).map(item => {
    const names = growthFeatureLabels[item.name] || [item.name, item.name];
    const label = L(names[0], names[1]);
    const value = `x=${number(item.value, 4)} · β=${number(item.coefficient, 4)} · μ=${number(item.mean, 4)} · σ=${number(item.std, 4)}`;
    return [label, value];
  });
  const gradeRows = Object.entries(formula.grade_rule || {}).map(([grade, rule]) => [grade, rule]);
  return node("div", {}, [
    node("p", { text: L(`使用最近 ${formula.history_months || 24} 個月營收，來源見上方。先標準化各特徵，再代入下列公開參數。選模期間與回測限制請見模型說明。`, `Uses the most recent ${formula.history_months || 24} months of revenue from the sources shown above. Features are standardized before applying the public parameters. See the model notes for selection and validation limits.`) }),
    node("p", { className: "formula-equation", text: `${formula.raw_equation || ""}\n${formula.prediction_equation || ""}` }),
    node("p", { text: L("特徵與本次代入值：", "Features and this analysis' inputs:") }),
    formulaList(featureRows),
    node("p", { text: L("若未來完整部署門檻通過，字母級距的規則如下；目前只顯示實驗參考，不發出正式評級：", "If all deployment gates pass in a future release, grades use the following rules. This release shows a reference estimate only and issues no formal rating:") }),
    formulaList(gradeRows),
  ]);
}

function safetyBandText(value) {
  const labels = {
    safe_reference: ["高於原始安全參考線", "Above the original safe reference"],
    gray_zone_reference: ["原始灰色區間", "Original gray zone"],
    distress_reference: ["低於原始壓力參考線", "Below the original distress reference"],
  };
  const label = labels[value] || ["資料不足", "Insufficient data"];
  return L(label[0], label[1]);
}

function safetyFormulaContent(formula) {
  if (!formula?.type) return empty(L("完整公式需要期間一致的年度財報。", "Period-aligned annual statements are required to show the full formula."));
  const officialQuarterlyReference = formula.profitability_input === "annualized_operating_income";
  const formulaIntro = officialQuarterlyReference
    ? L("這是使用最新官方季度財報的財務結構參考：年初至今營業利益與營收會依已公布季度以 4／季度年化；它不是原始 Altman Z、台灣破產機率、信用評等或投資建議。", "This is a financial-structure reference built from the latest official quarterly statement. Year-to-date operating income and revenue are annualized by 4 / reported quarter; it is not the original Altman Z, a Taiwan bankruptcy probability, a credit rating, or investment advice.")
    : L("這使用公開公司 Altman Z 公式作為財務結構參考；不是台灣未來 12 個月破產機率。", "This uses the public-company Altman Z formula as a financial-structure reference; it is not a Taiwan 12-month bankruptcy probability.");
  const safetyInputLabels = {
    working_capital_to_assets: ["營運資金／總資產", "Working capital / total assets"],
    retained_earnings_to_assets: ["保留盈餘／總資產", "Retained earnings / total assets"],
    ebit_to_assets: ["EBIT／總資產", "EBIT / total assets"],
    market_value_equity_to_total_liabilities: ["市值／總負債", "Market value of equity / total liabilities"],
    sales_to_assets: ["年度營收／總資產", "Annual sales / total assets"],
  };
  if (officialQuarterlyReference) {
    safetyInputLabels.ebit_to_assets = ["年化營業利益／總資產", "Annualized operating income / total assets"];
    safetyInputLabels.sales_to_assets = ["年化年初至今營收／總資產", "Annualized year-to-date revenue / total assets"];
  }
  const rows = Object.entries(formula.inputs || {}).map(([name, item]) => [
    L(...(safetyInputLabels[name] || [name.replaceAll("_", " "), name.replaceAll("_", " ")])),
    item.value === null || item.value === undefined
      ? L("資料不足", "Insufficient data")
      : `${L("比率", "ratio")}=${number(item.value, 4)} · ${L("係數", "coefficient")}=${number(item.coefficient, 2)} · ${L("貢獻", "contribution")}=${number(item.contribution, 4)}`,
  ]);
  const bands = Object.entries(formula.band_rule || {}).map(([name, rule]) => [safetyBandText(name), rule]);
  const referenceTiers = Object.entries(formula.reference_rating_rule || {}).map(([tier, rule]) => [L(`參考 ${tier}`, `Reference ${tier}`), rule]);
  return node("div", {}, [
    node("p", { text: formulaIntro }),
    node("p", { className: "formula-equation", text: formula.equation || "" }),
    node("p", { text: L("本次代入比率：", "Ratios used in this analysis:") }),
    formulaList(rows),
    node("p", { text: L("原始參考區間：", "Original reference bands:") }),
    formulaList(bands),
    node("p", { text: L("本次顯示的參考分級規則：", "Reference-tier rules displayed by this app:") }),
    formulaList(referenceTiers),
    node("p", { text: L("正式台灣評級仍需要：可回溯的當時財報、客觀定義的財務危機結果，以及按時間順序的樣本外驗證。", "A formal Taiwan rating still requires point-in-time statements, objectively defined financial-distress outcomes, and chronological out-of-sample validation.") }),
  ]);
}

function renderModels(data) {
  const models = data.model_assessments || {};
  const growth = models.growth || {};
  const safety = models.safety || {};
  const statusNames = {
    stale_inputs: L("營收日期或時效未通過檢查", "Stale revenue"),
    financial_structure: L("金融業結構檢核", "Financial sector diagnostics"),
    financial_inputs_missing: L("缺少同期合併報表", "Missing aligned consolidated filings"),
    zero_base: L("比較基期為零", "Zero comparison base"),
    model_missing: L("模型檔案缺失", "Missing model file"),
    validated: "已通過驗證",
    reference_estimate: "參考成長分級（未完成正式驗證）",
    reference_rating: "參考財務結構分級（未完成正式驗證）",
    experimental_not_deployable: "實驗估計／未通過驗證",
    experimental_not_validated: "實驗性篩檢／尚未歷史驗證",
    reference_formula_not_locally_validated: "公式參考／尚未本地歷史驗證",
    annual_statement_unavailable: "年度財報無法核對",
    specialized_model_pending: "專用模型待建立",
    specialized_product_model_pending: "特殊商品專用模型待建立",
    insufficient_data: "資料不足",
    official_history_unavailable: "官方歷史資料暫不可用",
    model_incompatible: "模型設定不相容",
    not_applicable: "不適用",
  };
  setText("modelSeparationNote", models.separation_note || "成長性與財務安全不合併成單一分數。");
  setText("modelDisclaimer", L("模型與公式只供研究與教學參考，不構成投資建議、報酬保證、信用評等或破產機率。請先查看資料期間、適用範圍與未通過的驗證條件。", "Models and formulas are for research and education only—not investment advice, a return guarantee, a credit rating, or a bankruptcy probability. Review the data period, applicability, and any validation gates that remain unmet."));
  setText("growthModelStatus", statusNames[growth.status] || growth.status || "資料不足");
  const interval = growth.prediction_interval_80 || {};
  const tier = growth.rating || growth.reference_rating || growth.experimental_rating;
  const details = [];
  if (tier) details.push(metric(L("成長參考分級", "Growth reference tier"), tier));
  if (present(growth.prediction_pct)) details.push(metric(L("未來 12 個月營收年增估計", "Next 12 months’ revenue growth"), percentPoint(growth.prediction_pct)));
  if (present(interval.low_pct) && present(interval.high_pct)) details.push(metric(L("歷史殘差區間 P10–P90", "Residual interval P10–P90"), `${percentPoint(interval.low_pct)} ～ ${percentPoint(interval.high_pct)}`));
  if (present(growth.positive_growth_probability)) details.push(metric(L("正成長情境占比", "Positive scenarios"), percentDecimal(growth.positive_growth_probability), L("依歷史殘差分位試算，未校準為機率", "Residual grid, not a calibrated probability")));
  if (growth.observed_through) details.push(metric(L("資料觀測至", "Data observed through"), growth.observed_through, growth.input_source));
  if (present(growth.trailing_growth_pct)) details.push(metric(L("對照基準", "Comparison baseline"), percentPoint(growth.trailing_growth_pct), L("近 12 個月營收年增率", "Trailing revenue growth")));
  if (present(growth.test_metrics?.mae) && present(growth.baseline_mae)) {
    details.push(metric(L("舊回測平均絕對誤差", "Legacy test MAE"),
      L(`${number(100 * growth.test_metrics.mae, 2)} 個百分點`, `${number(100 * growth.test_metrics.mae, 2)} pp`),
      L(`原門檻 ≤ ${number(95 * growth.baseline_mae, 2)} 個百分點`, `Threshold ≤ ${number(95 * growth.baseline_mae, 2)} pp`)));
  }
  replace("growthModelDetails", details);
  setText("growthModelNote", growth.within_training_range === false
    ? L("至少一項輸入偏離訓練平均超過四個標準差，估計可能失真。", "At least one input exceeds four standard deviations from its training mean. Estimates may be unreliable.")
    : details.length ? L("營收成長估計尚未通過完整歷史驗證，無法據此推論股價報酬。", "Revenue estimates still require historical validation and do not predict stock returns.")
    : growth.note || L("需連續 24 個月營收。", "Requires 24 consecutive months of revenue."));
  if (growth.validation_failures?.includes("non_overlapping_labels")) {
    byId("growthModelNote").textContent += L(" 原回測部分期間重疊，且未取得逐次公告快照。", " The legacy validation and test windows overlap and lack point-in-time snapshots.");
  }
  byId("growthDisclosure").hidden = !growth.formula?.type;
  replace("growthFormulaDetails", growthFormulaContent(growth.formula));

  setText("safetyModelTitle", assetTypeNames[data.stock?.asset_type] || (data.is_etf ? "ETF 結構安全" : "公司財務安全"));
  setText("safetyModelStatus", statusNames[safety.status] || safety.status || "資料不足");
  const safetyDetails = [];
  if (safety.model_version === "financial_sector_v1") {
    const kind = { basi: ["銀行", "Bank"], fh: ["金控", "Financial holding company"], ins: ["保險", "Insurer"], bd: ["證券", "Securities firm"] };
    setText("safetyModelTitle", L(...(kind[safety.report_type] || ["金融業", "Financial sector"])) + L("財務檢核", " diagnostics"));
    for (const [key, item] of Object.entries(safety.components || {})) {
      if (financeLabels[key] && present(item.value)) safetyDetails.push(metric(L(...financeLabels[key]), percentDecimal(item.value, 3)));
    }
    if (present(safety.peer_median)) safetyDetails.push(metric(L("同業權益比中位數", "Peer median equity ratio"), percentDecimal(safety.peer_median, 3), L(`同季同市場 ${safety.peer_count} 家`, `${safety.peer_count} peers, same market and quarter`)));
    if (safety.flags?.length) safetyDetails.push(metric(L("待查項目", "Review"), safety.flags.map(flag => L(...financeFlags[flag])).join(" · ")));
  }
  const grade = safety.rating || safety.reference_rating || safety.experimental_rating;
  if (grade) safetyDetails.push(metric(L("財務結構參考分級", "Financial-structure reference tier"), grade, safety.reference_band && safetyBandText(safety.reference_band)));
  if (present(safety.score)) safetyDetails.push(metric(safety.score_label || L("篩檢分數", "Screening score"), number(safety.score, 3)));
  if (safety.statement_period) safetyDetails.push(metric(L("財報期間", "Statement period"), safety.statement_period));
  if ((safety.formula || safety.components) && present(safety.coverage)) safetyDetails.push(metric(L("資料覆蓋率", "Data coverage"), percentDecimal(safety.coverage, 0)));
  replace("safetyModelDetails", safetyDetails);
  byId("safetyDisclosure").hidden = !safety.formula?.type;
  setText("safetyModelNote", ["reference_formula_not_locally_validated", "reference_rating"].includes(safety.status)
    ? L("這是透明的財務結構參考分級，不是台灣破產機率、信用評等或投資建議。", "This is a transparent financial-structure reference tier. It is not a Taiwan bankruptcy probability, credit rating, or investment recommendation.")
    : t(safety.note || L("安全評級不代表股價不會下跌。", "A safety screen does not mean the share price cannot fall.")));
  if (isEnglish() && safety.model_version === "financial_sector_v1") {
    setText("safetyModelNote", safety.status === "financial_structure"
      ? "Unannualized income divided by closing assets. These checks do not establish regulatory capital adequacy."
      : "Requires same-period consolidated assets, liabilities and equity that reconcile.");
  }
  replace("safetyFormulaDetails", safetyFormulaContent(safety.formula));
}

function renderRisks(data) {
  const risks = data.risk_warnings || [];
  if (!risks.length) return replace("riskList", node("li", {}, empty("目前無可用風險訊號；不代表沒有風險。")));
  replace("riskList", risks.map(item => node("li", { className: `risk-item ${["red", "yellow", "green"].includes(item.level) ? item.level : ""}` }, [
    node("strong", { text: `${t(item.type || "風險訊號")} · ${t(item.horizon === "short" ? "短期" : item.horizon === "long" ? "長期" : "中期")}` }),
    node("p", { text: localizedRiskMessage(item.msg || "說明資料不足") }),
  ])));
}

function renderQuality(data) {
  const quality = data.quality_score || {};
  const pi = quality.piotroski_details || {};
  const score = pi.score ?? quality.piotroski_f_score;
  const items = [];
  if (present(score)) items.push(metric(L("Piotroski 九項檢核", "Piotroski-style screen"), `${number(score, 0)} / 9`, pi.period));
  if (present(quality.altman_z_score)) items.push(metric("Altman Z-Score", number(quality.altman_z_score, 3),
    L("上市製造業公式，僅供篩檢", "Listed-manufacturer screen only")));
  if (present(quality.cash_conversion)) items.push(metric(L("營業現金流 ÷ 淨利", "Operating cash flow ÷ net income"), number(quality.cash_conversion, 3), quality.cash_period || "Yahoo Finance"));
  if (present(quality.graham_number)) items.push(metric("Graham Number", money(quality.graham_number), L("經典假設下的試算，未作為目標價", "Historical rule of thumb only")));
  byId("qualityPanel").hidden = !items.length;
  replace("qualityMetrics", items);
}

function renderIncome(data) {
  const d = data.dividend;
  replace("dividendMetrics", d ? [
    metric("完整年度殖利率", percentPoint(d.yield), d.last_completed_year ? L(`${d.last_completed_year} 年`, `${d.last_completed_year}`) : "基準年度不足"),
    metric("本年度迄今殖利率", percentPoint(d.ytd_yield), "未完成年度，不與完整年度混用"),
    metric("連續配息", present(d.consecutive_years) ? L(`${number(d.consecutive_years, 0)} 年`, `${number(d.consecutive_years, 0)} years`) : "資料不足", "以可取得歷史覆蓋期間計"),
  ] : empty("無可用配息資料。"));
  const calendar = data.calendar || {};
  const events = [];
  if (calendar.ex_dividend) events.push(node("li", {}, [node("span", { text: "除息參考日" }), node("strong", { text: calendar.ex_dividend })]));
  for (const event of calendar.earnings || []) events.push(node("li", {}, [node("span", { text: t(event.label || "財報事件") }), node("strong", { text: event.date || "日期不足" })]));
  if (calendar.dividend_months?.length) {
    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const months = calendar.dividend_months.map(month => {
      if (!isEnglish()) return month;
      const match = String(month).match(/(\d{1,2})/);
      return match && Number(match[1]) >= 1 && Number(match[1]) <= 12 ? monthNames[Number(match[1]) - 1] : String(month).replace("月", "");
    });
    events.push(node("li", {}, [node("span", { text: t("歷史配息月份") }), node("strong", { text: months.join(isEnglish() ? ", " : "、") })]));
  }
  replace("calendarList", events.length ? events : node("li", { text: "近期行事曆資料不足" }));
}

function renderPeers(data) {
  const peers = data.peers || [];
  if (!peers.length) return replace("peerTable", node("tr", {}, node("td", { colspan: "6", className: "empty-copy", text: "同產業資料不足" })));
  replace("peerTable", peers.map(peer => node("tr", {}, [
    node("td", { text: peer.stock_id || "—" }), node("td", { text: peer.name || "—" }),
    node("td", { text: money(peer.price, false) }), node("td", { text: present(peer.pe) ? `${number(peer.pe)}x` : "—" }),
    node("td", { text: percentPoint(peer.dividend_yield) }), node("td", { text: compactMoney(peer.market_cap) }),
  ])));
}

function renderNews(data) {
  const counts = data.news_sentiment || {};
  const providers = data.provider_status || {};
  const providerText = Object.entries(providers).map(([name, status]) => `${name}: ${status.status === "ok" ? L(`${status.count || 0} 則`, `${status.count || 0} items`) : t("失敗")}`).join(" · ");
  setText("newsStatus", L(`${providerText || "來源狀態不足"}。依標題事件與否定語氣分類，排除產業備援及未提及標的的標題。`, `${providerText || "No provider status"}. Headline context rules exclude industry and unattributed news from counts.`));
  const reasonLabels = {
    uncertain: ["傳聞或未確認", "Unconfirmed"], negated: ["否定語意", "Negated"],
    mixed: ["訊息分歧", "Mixed"], industry: ["產業背景", "Industry context"],
    unattributed: ["標題未指明標的", "Unattributed"], no_event: ["無明確方向", "No clear direction"],
    event: ["事件", "Event"],
  };
  const items = data.news || [];
  const renderItems = (target, selected, emptyText) => replace(target, selected.length ? selected.map(item => {
    const url = safeUrl(item.url);
    const title = url ? node("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: item.title || "未命名新聞" }) : node("strong", { text: item.title || "未命名新聞" });
    return node("li", {}, [
      title,
      node("p", { text: item.summary || "無摘要" }),
      node("small", {}, [item.source || "來源未標示", item.date ? ` · ${item.date}` : "", node("span", { className: "sentiment", text: [t(signalNames[item.sentiment] || "未分類"), reasonLabels[item.sentiment_reason] && L(...reasonLabels[item.sentiment_reason]), item.sentiment_evidence].filter(Boolean).join(" · ") })]),
    ]);
  }) : node("li", {}, empty(emptyText)));
  renderItems("companyNewsList", items.filter(item => !item.is_fallback), "未取得可驗證的公司相關新聞。");
  renderItems("industryNewsList", items.filter(item => item.is_fallback), "未使用產業新聞備援。");
  byId("newsStatus").title = L(`正向 ${counts.positive || 0}／負向 ${counts.negative || 0}／中性 ${counts.neutral || 0}`, `Positive ${counts.positive || 0} / Negative ${counts.negative || 0} / Neutral ${counts.neutral || 0}`);
}

function renderCharts(data) {
  const charts = [
    ["股價趨勢", data.chart_price], ["月營收趨勢", data.chart_revenue], ["季度 EPS 趨勢", data.chart_eps],
  ].filter(([, url]) => typeof url === "string" && url.startsWith("data:image/"));
  replace("chartGrid", charts.length ? charts.map(([label, src]) => node("figure", { className: "chart-card" }, [
    node("button", { className: "chart-open", type: "button", "aria-haspopup": "dialog",
      "aria-label": L(`放大${label}`, `Enlarge ${t(label)}`) }, [
      node("img", { src, alt: `${data.stock?.name || ""} ${t(label)}`, loading: "lazy" }),
    ]),
    node("figcaption", {}, [node("span", { text: t(label) }), node("span", { text: L("點圖放大 ↗", "Enlarge ↗") })]),
  ])) : empty("圖表資料不足。"));
}

function renderSources(data) {
  const quality = data.data_quality || {};
  const provenance = data.data_provenance || {};
  const statusName = { official: "官方", stale: "官方舊資料", fallback: "備援", derived: "推算", unavailable: L("未取得", "Unavailable") };
  const sourceDetail = (item) => {
    if (!item) return node("span", { text: "未取得" });
    const details = [
      item.observed_at ? L(`資料期間：${item.observed_at}`, `Period: ${item.observed_at}`) : "資料期間：未提供",
      item.kind ? "" : item.unit ? L(`單位：${item.unit}`, `Unit: ${item.unit}`) : "單位：未提供",
      item.fetched_at ? L(`抓取時間：${item.fetched_at}`, `Retrieved: ${item.fetched_at}`) : "抓取時間：未提供",
      item.note || "",
    ].filter(Boolean).join("｜");
    return node("details", { className: "source-detail" }, [
    node("summary", { text: `${item.source || t("來源未標示")} · ${t(statusName[item.status] || item.status || "狀態未標示")}` }),
      node("small", { text: details }),
    ]);
  };
  const entries = [
    ["股票清單", `${quality.stock_mapping_source || "unknown"} · ${quality.stock_mapping_status || "unknown"}`],
    ["主檔更新", quality.stock_mapping_updated_at || "未提供"],
    ["新聞分類", data.sentiment_method === "headline_context_v2" ? L("標題語境規則", "Headline context rules") : t("未執行")],
    ["參考價", sourceDetail(provenance.current_price)],
  ];
  const names = {
    dividend: L("股利紀錄", "Dividend history"),
    calendar: L("行事曆事件", "Calendar events"),
    peer: L("同業欄位", "Peer info"),
  };
  for (const item of provenance.supplemental || []) {
    const label = [names[item.kind], item.ticker].filter(Boolean).join(" ");
    const target = item.kind === "peer" && item.ticker === data.stock?.stock_id;
    const note = target
      ? L("本檔股價請見參考價來源。", "For this security’s price see Reference price.")
      : item.kind === "calendar"
        ? L("事件日見行事曆，歷史配息月份取自股利紀錄。", "Event dates are in the calendar. Distribution months come from dividend history.")
        : "";
    entries.push([label, sourceDetail({ ...item, note })]);
  }
  if (!data.is_etf && data.stock?.asset_type !== "etf") {
    entries.push(
      ["健康度覆蓋", percentDecimal(quality.health_coverage, 0)],
      ["月營收", sourceDetail(provenance.latest_revenue)],
      ["季度 EPS", sourceDetail(provenance.latest_eps)],
      ["官方累計 EPS", sourceDetail(provenance.official_cumulative_eps)],
    );
  }
  for (const item of quality.revisions || []) {
    entries.push([L("快照變動", "Changed snapshot"), `${item.series} ${item.period} · ${item.previous} → ${item.current}`]);
  }
  for (const item of quality.eps_conflicts || []) {
    entries.push([L("EPS 差異", "EPS disagreement"), `${item.period} · ${item.selected} / FinMind ${item.alternative}`]);
  }
  if (quality.revised_closes?.length) entries.push([L("收盤價變動日", "Revised closes"), quality.revised_closes.join(", ")]);
  const pi = data.quality_score?.piotroski_details;
  if (pi?.signals?.length && pi.status !== "not_applicable") {
    const labels = {
      positive_roa: "ROA > 0", positive_operating_cashflow: L("營業現金流為正", "Positive operating cash flow"),
      improving_roa: L("ROA 上升", "Higher ROA"), cashflow_exceeds_net_income: L("營業現金流高於淨利", "Cash flow above income"),
      lower_leverage: L("長債比下降", "Lower leverage"), improving_current_ratio: L("流動比率上升", "Higher current ratio"),
      no_new_shares: L("無發股現金流入", "No share issuance proceeds"), improving_gross_margin: L("毛利率上升", "Higher gross margin"),
      improving_asset_turnover: L("資產周轉率上升", "Higher asset turnover"),
    };
    entries.push(["Piotroski", [`${pi.available_count}/9`, pi.period, pi.source || L("未取得可對齊的年報", "No matching annual statements")].filter(Boolean).join(" · ")]);
    for (const [test, title] of [[null, L("無法核對", "Missing inputs")], [true, L("符合", "Passed")], [false, L("未符合", "Failed")]]) {
      const signals = pi.signals.filter(item => item.passed === test).map(item => labels[item.name] || item.name);
      if (signals.length) entries.push([title, signals.join(" · ")]);
    }
  }
  if (quality.official_financial_status) {
    entries.push([L("官方季報", "Official statements"), [quality.official_financial_status, quality.official_financial_note].filter(Boolean).join(" · ")]);
  }
  for (const [field, item] of Object.entries(provenance.financial_fields || {})) {
    entries.push([`財務欄位：${field}`, sourceDetail(item)]);
  }
  replace("dataSourceList", entries.flatMap(([label, value]) => [
    node("dt", { text: t(label) }),
    value instanceof Node ? node("dd", {}, value) : node("dd", { text: t(value) }),
  ]));
}

function renderCompany(data) {
  const stock = data.stock || {};
  const website = safeUrl(stock.website);
  const details = node("dl", {}, [
    node("dt", { text: t("產業／領域") }), node("dd", { text: [stock.industry, stock.sector].filter(Boolean).map(value => t(value)).join(isEnglish() ? " / " : "／") || t("資料不足") }),
    node("dt", { text: "國家" }), node("dd", { text: stock.country || "資料不足" }),
    node("dt", { text: "員工數" }), node("dd", { text: present(stock.employees) ? number(stock.employees, 0) : "資料不足" }),
    node("dt", { text: "官方網站" }), website ? node("dd", {}, node("a", { href: website, target: "_blank", rel: "noopener noreferrer", text: website })) : node("dd", { text: "資料不足" }),
  ]);
  const children = [details];
  if (stock.description) children.push(node("p", { text: stock.description }));
  replace("companyBody", children);
}

export function renderResult(data) {
  const isEtf = applyAssetLayout(data);
  renderHeader(data); renderFactsSummary(data); renderQualityBanner(data); renderModels(data); if (!isEtf) renderKpis(data); renderValuation(data); if (!isEtf) renderHealth(data);
  if (!isEtf) { renderFinancials(data); renderQuality(data); renderPeers(data); } renderRisks(data); renderIncome(data);
  renderNews(data); renderCharts(data); renderSources(data); renderCompany(data);
}
