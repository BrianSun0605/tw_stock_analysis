function spreadsheetSafe(value) {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  const text = value === null || value === undefined ? "" : String(value);
  return /^\s*[=+\-@]/.test(text) ? `'${text}` : text;
}

export function csvCell(value) {
  const text = spreadsheetSafe(value).replaceAll('"', '""');
  return `"${text}"`;
}

export function buildSummaryCsv(data, language = "zh-TW") {
  const stock = data.stock || {};
  const growth = data.model_assessments?.growth || {};
  const safety = data.model_assessments?.safety || {};
  const health = data.health_score || {};
  const fair = data.fair_price || {};
  const en = language === "en";
  const L = (zh, english) => en ? english : zh;
  const unavailable = (value, reason = null) => value === null || value === undefined || value === "" ? L(reason || "資料不足", reason ? "Not applicable" : "Insufficient data") : value;
  const isEtf = Boolean(data.is_etf || stock.asset_type === "etf");
  const etf = data.etf_data || {};
  const rows = [
    [L("欄位", "Field"), L("數值", "Value")],
    [L("股票代號", "Ticker"), stock.stock_id], [L("股票名稱", "Security name"), stock.name],
    [L("市場", "Market"), stock.market], [L("產業／類型", "Industry / type"), stock.industry || stock.asset_type],
    [L("資產類別", "Asset type"), stock.asset_type], [L("參考價", "Reference price"), unavailable(stock.current_price)],
    [L("價格日期", "Price date"), unavailable(stock.price_date)],
    [L("行情來源", "Price source"), unavailable(data.data_provenance?.current_price?.source)],
  ];
  const add = (zh, english, value) => {
    if (value != null && value !== "") rows.push([L(zh, english), value]);
  };
  add("財務結構參考分級", "Financial-structure reference tier", safety.reference_rating ?? safety.experimental_rating);
  add("財務安全分數", "Financial-safety score", safety.score);
  add("財報期間", "Statement period", safety.statement_period);
  add("財務安全模型狀態", "Financial-safety model status", safety.status);
  const quality = data.data_quality || {};
  add("舊行情快取", "Stale price", quality.price_stale);
  add("收盤價變動日", "Revised closes", quality.revised_closes?.join(", "));
  for (const item of quality.revisions || []) {
    const field = item.series === "eps" ? "EPS" : L("營收（千元）", "Revenue (TWD thousands)");
    add(`${field} ${item.period} 快照變動`, `${field} ${item.period} revision`, `${item.previous} → ${item.current}`);
  }
  for (const item of quality.eps_conflicts || []) {
    add(`${item.period} EPS 來源差異`, `${item.period} EPS disagreement`, `${item.selected} / FinMind ${item.alternative}`);
  }
  if (safety.model_version === "financial_sector_v1") {
    for (const [id, label] of Object.entries({
      equity_assets: "合併權益／資產", income_assets_ytd: "累計淨利／資產",
      comprehensive_assets_ytd: "累計綜合損益／資產", loans_deposits: "放款淨額／存款及匯款",
    })) add(label, id.replaceAll("_", " "), safety.components?.[id]?.value);
    add("同業權益比中位數", "Peer equity median", safety.peer_median);
    add("同業家數", "Peers", safety.peer_count);
    add("金融業檢核", "Sector flags", safety.flags?.join(", "));
  }
  if (isEtf) {
    add("淨值日期", "NAV date", etf.nav_date);
    add("淨值來源", "NAV source", etf.nav_source);
    add("淨值配對狀態", "NAV status", etf.nav_status);
    add("淨值同日收盤價", "Matched close", etf.nav_close);
    rows.push(
      [L("NAV 淨值", "NAV"), unavailable(etf.nav_price)], [L("折溢價百分點", "Premium / discount (percentage points)"), unavailable(etf.premium_pct)],
      [L("費用率", "Expense ratio"), unavailable(etf.expense_ratio)], [L("管理資產 AUM", "Assets under management (AUM)"), unavailable(etf.total_assets)],
      [L("日均成交量", "Average daily volume"), unavailable(etf.avg_volume)], [L("追蹤指數", "Tracking index"), unavailable(etf.tracking_index ?? stock.tracking_index)],
      [L("完整年度殖利率百分點", "Full-year dividend yield (percentage points)"), unavailable(data.dividend?.yield)],
    );
    if (data.dividend?.yield == null && etf.etf_yield != null) {
      rows.push([L("Yahoo 參考殖利率百分點", "Yahoo indicative yield (percentage points)"), etf.etf_yield * 100]);
    }
  } else {
    add("成長參考分級", "Growth reference tier", growth.reference_rating ?? growth.experimental_rating);
    add("12 個月營收成長估計百分點", "12-month revenue-growth estimate (percentage points)", growth.prediction_pct);
    add("成長模型狀態", "Growth model status", growth.status);
    add("健康度資料覆蓋率", "Health-data coverage", health.coverage);
    add("估值狀態", "Valuation status", data.data_quality?.valuation_status);
    for (const [key, name] of Object.entries({
      growth: "成長", profitability: "獲利", quality: "品質", momentum: "動能",
      stability: "穩定性", cashflow: "現金流",
    })) {
      const item = health.components?.[key];
      if (item) add("健康度" + name + "分數", key + " score", item.score ?? L("未計分", "Not scored"));
    }
    const valuation = health.components?.valuation;
    if (valuation) {
      add("健康度估值分數", "Valuation score", valuation.score ?? L("未計分", "Not scored"));
      add("估值計分依據", "Valuation scoring basis", L(valuation.note, valuation.note_en));
      add("計分採用 EPS", "EPS used for scoring", valuation.eps_used);
      add("計分採用本益比", "P/E used for scoring", valuation.pe_used);
    }
    add("近四季 EPS", "Trailing EPS", fair.ttm_eps);
    add("近四季 EPS 來源", "Trailing EPS source", fair.ttm_source);
    add("樣本日數", "Sample size (days)", fair.sample_size);
    for (const [key, pct] of [["cheap", 25], ["fair", 50], ["expensive", 75]]) {
      add(`歷史本益比 P${pct}`, `P/E P${pct}`, fair[`pe_p${pct}`]);
      add(`價格情境 P${pct}`, `Price scenario P${pct}`, fair[key]);
    }
    add("最大單季占近四季 EPS 百分點", "Largest quarter share (%)", fair.largest_quarter_pct);
    add("兩年平均 EPS", "Two-year annual average EPS", fair.two_year_eps);
    add("兩年平均獲利情境", "Two-year earnings scenario", fair.two_year_price);
    add("獲利波動註記", "Earnings flags", fair.earnings_check?.flags?.join(", "));
    add("跨年獲利中位數", "Median annual EPS", fair.earnings_check?.median_eps);
    add("跨年獲利情境", "Median earnings scenario", fair.earnings_check?.median_price);
    add("營收模型未通過項目", "Unmet revenue validation checks", growth.validation_failures?.join(", "));
    add("歷史 PEG", "Historical PEG", data.peg?.peg);
    add("營業現金流 ÷ 淨利", "Operating cash flow / net income", data.quality_score?.cash_conversion);
    add("Piotroski 九項檢核", "Piotroski-style screen", data.quality_score?.piotroski_f_score);
    rows.push(
      [L("官方季報狀態", "Official statement status"), unavailable(data.data_quality?.official_financial_status)],
      [L("月營收來源", "Monthly revenue source"), unavailable(data.data_quality?.revenue_source)],
      [L("最新季 EPS 來源", "Quarterly EPS source"), unavailable(data.data_quality?.eps_source)],
      [L("成長估計資料來源", "Growth input sources"), unavailable(growth.input_source)],
      [L("本益比試算", "Estimated P/E"), unavailable(fair.current_pe)],
      [L("近月營收 YoY 百分點", "Latest revenue YoY (percentage points)"), unavailable(data.revenue?.latest_yoy)],
      [L("最新季 EPS", "Latest quarterly EPS"), unavailable(data.eps?.eps)], [L("股利殖利率百分點", "Dividend yield (percentage points)"), unavailable(data.dividend?.yield)],
    );
  }
  const sourceLabels = {
    dividend: L("股利紀錄", "Dividend history"),
    calendar: L("行事曆事件", "Calendar events"),
    peer: L("同業欄位", "Peer info"),
  };
  for (const item of data.data_provenance?.supplemental || []) {
    const label = [sourceLabels[item.kind], item.ticker].filter(Boolean).join(" ");
    rows.push([label + L(" 備援來源", " fallback source"), item.source || L("未提供", "Unavailable")]);
    rows.push([label + L(" 抓取時間", " retrieved"), item.fetched_at || L("未提供", "Unavailable")]);
    if (item.observed_at) rows.push([label + L(" 資料日期", " data date"), item.observed_at]);
  }
  rows.push([L("新聞分類方法", "News classification method"), unavailable(data.sentiment_method)]);
  return `\uFEFF${rows.map(row => row.map(csvCell).join(",")).join("\r\n")}\r\n`;
}

export function downloadSummaryCsv(data, language = "zh-TW") {
  const csv = buildSummaryCsv(data, language);
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  const id = String(data.stock?.stock_id || "stock").replace(/[^0-9A-Za-z_-]/g, "_");
  anchor.href = url;
  anchor.download = `${id}_analysis_summary.csv`;
  anchor.click();
  URL.revokeObjectURL(url);
}
