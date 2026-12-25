# 台股投資研究室 TW Stock Lab

這是一套可在自己電腦上執行、也可部署成公開展示網站的台股研究工具。它會整理官方公開資料、具來源標示的 Yahoo／FinMind 備援資料、估值情境、財務風險訊號與新聞索引，也能讓使用者自行下載 PDF。

它不是交易系統，也不保證股票會上漲。成長、財務安全與股價是否便宜是三件不同的事，畫面不會把它們平均成一個看似精準的總分。

[六項風險的處理、測試與限制](docs/RISK_CONTROLS.md)

## 現在能做什麼

- 搜尋隨專案保存的 2,773 筆官方證券快照，涵蓋上市、上櫃、興櫃，以及股票、TDR、ETF、ETN、特別股與 REIT；權證與債券不納入。
- 季報與月營收優先讀取 TWSE、TPEx 與公開資訊觀測站。歷史月營收使用 MOPS 封存。FinMind 可補足缺漏的月營收、單季 EPS，或在 Yahoo 歷史行情無法使用時提供日線。請留意來源、日期、備援與舊快照標示。
- 把「已確認資料」和「模型推估」分開顯示。
- 顯示估值區間、財務健康度、Piotroski／Altman 適用性、股利、同業、行事曆與新聞索引。
- 提供離線、雙語的「投資小教室」：7 個主題軌、44 個概念、260 題（含 40 題實算練習），涵蓋投資基礎、K 線與價格圖、財報與估值、ETF、產業研究、新聞識讀與策略／風險；可依主題、難度、錯題與重點題目學習。
- 保留指標旁的快速白話教學；學習進度、錯題與星號重點題目只存於本機，使用者可清除答題紀錄而保留重點題目。
- 可切換繁體中文／英文 UI；英文模式的系統介面、互動題庫、CSV 欄位與 PDF 分析敘述均以英文呈現。公司名稱、新聞和其他原始來源文字維持來源原文。
- 分析完成後先顯示網頁結果；只有按下按鈕時才產生 PDF。
- Windows release 只監聽本機 `127.0.0.1`，同一時間只允許一個執行個體。

估值、品質指標與資料不足的處理方式見[指標檢查與驗算紀錄](docs/INDICATOR_REVIEW.md)。

## 兩種評級目前代表什麼

### 成長評級

目標是估計公司未來連續 12 個月營收成長，不是預測股價。模型會顯示「成長參考分級」、成長百分比、歷史殘差 P10 至 P90 區間與正成長情境占比。

`growth_revenue_v2` 以 24 個月官方營收、ridge＋收縮＋中位殘差校正估計；舊版回測為 1,696 家、6,619 筆，MAE 0.1703，較零成長基準改善約 4.8%。舊回測的選模與測試期間有重疊。已在候選訓練流程修正，尚未重訓全市場模型。正式 A～F 仍維持空白，模型尚未達預先指定的 5% MAE 改善門檻，且歷史封存尚未證明為逐公告的 point-in-time 資料。「成長參考分級」僅供研究與教學參考，不是正式評級、目標價或報酬預測。本版僅顯示已公布的 EPS。

### 財務安全評級

一般公司使用 `financial_structure_reference_v3`：以同季官方財報的資產、負債、保留盈餘、營業利益與營收計算透明的 Z-ref 財務結構參考，並只對年初至今損益欄位以 `4／已公告季度` 年化。輸出 A／C／E 參考分級與公式明細，不是破產機率、信用評等或投資建議。

台灣歷史財務危機標籤、可回溯公告日的財報與按時間樣本外驗證尚未完成，因此正式 A～F 同樣維持空白；畫面上的財務結構參考分級不能解讀為正式台灣財務安全評級。

- 銀行、金控、證券與保險採同季合併報表檢核，顯示權益比、累計損益與同業比較。銀行另顯示放款淨額與存款及匯款的比率。未判定法定資本適足性。
- ETF 結構篩檢採費用率、規模、成交量、追蹤指數揭露及同日收盤折溢價。無法核對淨值日期時排除折溢價。
- ETN、REIT、特別股：已納入官方搜尋主檔，但專用分析模型尚未完成；目前不套普通股公式，也不產生評級或 PDF。
- 成長與安全永遠分開，`combined_rating` 固定為空。

模型與限制位置：

- `models/growth_model.py`
- `models/safety_model.py`
- `research/model_cards/`
- `research/backtest/`

## 安裝與執行原始碼

需求：Python 3.12。專案目前以 Python 3.12 驗證。

```powershell
python -m pip install -r requirements.txt
python webui.py
```

預設網址是 `http://127.0.0.1:5000`。也可指定其他連接埠：

```powershell
python webui.py 5050
```

命令列模式：

```powershell
python main.py 2330
```

## 網頁使用流程

1. 搜尋股票代號或名稱並開始分析。
2. 五個分析階段完成後，網頁立即顯示結果。
3. 選擇 PDF 語言後按「產生 PDF」。同一筆分析可各產生一份中文與英文報表，圖表會依語言重繪。第一份完成後請在 10 分鐘內產生另一份，完成後下載保存。
4. 分析中可以取消。重新整理頁面後，尚未過期的任務狀態可以恢復。
5. 同一時間只執行一個分析或 PDF 工作，單次工作上限 180 秒。

## 離線使用

使用 HTTPS 或電腦本機的 localhost／127.0.0.1 開啟首頁，等到「離線小教室與證券清單已就緒」出現。斷線時以同一瀏覽器和網址重新開啟首頁，可查詢已儲存的證券代號及名稱、切換語言、練習和複習錯題。首次使用、網站資料被清除或瀏覽器回收快取後需要重新連線。手機透過一般 HTTP 區網網址開啟時無法保證可安裝離線功能。

離線快取只包含公開資源與證券清單。學習紀錄另存於該瀏覽器。即時分析和 PDF 需要後端服務，請自行保存已下載報表。七維度健康度僅呈現分項，權重只用於計算資料覆蓋率。股利、行事曆與同業欄位的備援來源及抓取時間可在資料來源面板查閱。

## GitHub + Render 公開網站部署

專案已包含 `render.yaml` 與安全的 `web` 執行模式，可部署成直接以網址使用的單一 Web Service；它不需要 GitHub Pages 或 AI API。公開模式使用 Render 的 `PORT`、不帶出桌面版關閉服務功能、將檔案放在暫存空間，並限制每個來源的分析／搜尋頻率。

第一次上傳 GitHub、建立免費 Render Blueprint、名稱設定、測試、額度與免費方案限制，請完整依照 [docs/DEPLOYMENT_RENDER.md](docs/DEPLOYMENT_RENDER.md)。

## 資料來源與限制

詳見[本次修復、驗證範圍與風險清單](docs/PROJECT_REVIEW_2026-12-15.md)。

| 資料 | 優先來源 | 備援或限制 |
|---|---|---|
| 證券清單 | TWSE OpenAPI、TPEx OpenAPI、TWSE ETN 官方商品清單 | 使用版本化官方快照；更新失敗不會覆蓋最後有效版本 |
| 月營收、財報 | TWSE／TPEx OpenAPI、公開資訊觀測站 | 官方累計 EPS 與單季 EPS 分開使用。單季序列可取自 Yahoo，FinMind 可補缺少的季度與月營收 |
| 行情、部分財務、ETF | Yahoo Finance／yfinance | 日線失效時嘗試 FinMind。這些都是第三方來源，商業化前請複核使用條款 |
| 新聞 | Google／Bing RSS 索引 | 只整理標題、摘要、來源與連結，不保存全文 |

更新證券快照：

```powershell
python scripts\update_stock_snapshot.py
```

主要來源程式位置：

- `stock/official_stock_snapshot.json`
- `stock/official_financials.py`
- `stock/mops_history.py`
- `services/market_snapshot.py`

## PDF、cache 與本機資料

release App 將可寫資料放在：

```text
%LOCALAPPDATA%\FatCatGameStudio\TWStockAnalysis\
├─ cache\
├─ logs\
└─ output\
```

- PDF：保留 3 天；output 超過 250 MiB 時先刪最舊檔。
- 一次性工作圖表：保留 24 小時。
- cache：超過 200 MiB 時清到 160 MiB；官方最後有效資料可以離線使用，但會標示 stale。
- log：保留 14 天且總量上限 20 MiB。
- 清理每 6 小時最多執行一次。

這比固定「每幾天全部清空」更合適：常用資料可以保留，不常用與過期檔案會依時間和容量逐筆清除。規則位置是 `config.py` 與 `storage/cleanup.py`。

### 開發工作區的手動清理

關閉 App、確認沒有分析或 PDF 工作進行後，可清理 `cache/`、`build/`、`logs/`、`__pycache__/`、`.pytest_cache/` 與 `.ruff_cache/`。這些都是可重建的快取、工作圖表、建置中間物、測試／lint 快取或日誌，不影響下次執行。請保留 `.venv/`、`dist/`、`release/` 與 `output/`；其中 `output/` 可能包含使用者要保留的 PDF。

## 開發檢查與 Windows 打包

開發與打包需 Python 3.12、Node.js 20 以上；產生 Setup EXE 另需 Inno Setup。

```powershell
python -m pip install -r requirements-dev.txt
python -m pip check
python -m pip_audit -r requirements.txt --progress-spinner off
python -m ruff check .
python -m ruff format --check .
python -m pytest -q -p no:cacheprovider
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1 -Installer
```

打包結果：

- 可攜版：`release/TWStockAnalysis-portable-<版本>.zip`
- 安裝版：`release/TWStockAnalysis-Setup-<版本>.exe`
- 校驗碼：`release/SHA256SUMS.txt`
- installer 設定：`packaging/installer.iss`；使用 `-Installer` 時會從 PATH 或常見安裝位置尋找 Inno Setup。
- 目前開發版 EXE 尚未做 Windows 數位簽章，公開下載時可能出現 SmartScreen 警告。

## 重要檔案位置

```text
webui.py                    本機 Web 服務與工作生命週期
services/analysis.py        CLI／Web 共用分析流程
models/                     成長與安全模型
stock/                      官方資料、行情、股利、同業、行事曆
valuation/analyzer.py       估值與既有研究型指標
templates/index.html        頁面結構
static/css/app.css          UI 視覺規範實作
static/js/                  API、呈現、取消與 CSV 匯出
static/js/learning*.js      雙語投資小教室、題庫與本機學習紀錄
static/js/i18n.js           UI／報表輸出的語言字串
report/                     PDF 產生器
storage/                    SQLite 與自動清理
tests/                      自動測試
docs/UI_DESIGN_SYSTEM.md    字型、色彩、間距、狀態與元件規範
docs/PRIVACY.md             本機資料與外部連線說明
THIRD_PARTY_NOTICES.md      套件、字型、圖示與資料來源
LICENSE                     MIT 開源授權與著作權人
PROJECT_AUDIT_REPORT.md     問題證據、修正狀態與剩餘 checklist
```

## 安全與公開散布狀態

- 桌面版服務只綁 `127.0.0.1`；只有明確設定 `TWSTOCK_APP_MODE=web` 的公開部署才會綁定平台指定的公開連接埠。
- 關閉端點需要隨機 token、loopback、Host 與同源檢查。
- 公開 `web` 模式不註冊關閉端點、不顯示關閉按鈕，並對搜尋與啟動分析啟用來源頻率限制；免費主機的工作、快取與 PDF 為暫存資料。
- CSP 禁止 inline script／style；動態 API 不進入 Service Worker 快取。
- 外部文字使用安全 DOM API；CSV 會中和試算表公式前綴。
- Noto Sans TC 的 OFL 授權副本位於 `assets/licenses/`；第三方資訊見 `THIRD_PARTY_NOTICES.md`。
- 專案採 MIT License，著作權人為「胖貓貓工作室」；完整條款見 `LICENSE`。

完整驗證結果與未完成原因請見 [PROJECT_AUDIT_REPORT.md](PROJECT_AUDIT_REPORT.md)。
