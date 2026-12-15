# 台股投資研究室 TW Stock Lab｜iPhone 與 iPad 實作及安裝指南

2026-12-15，依《AOS HW3 Proposal.pdf》與組員可用的 Mac、iPhone 和 iPad 規劃。以下是建議方案，尚未建立 Xcode 工程、安裝開發工具、部署或簽署 App。

## 先決定兩件事

1. **課程接受 iOS 實機展示或 Xcode 專案嗎？** 提案三頁未指定作業系統、框架或安裝檔格式。若助教要求可自行安裝的版本，先確認他能用 Mac 編譯，還是需要 TestFlight。iOS 安裝檔無法滿足只收 APK 的規定。
2. **本機執行涵蓋哪些功能？** 第 1 頁提到本機執行與免帳號，第 2 頁明訂題庫離線、學習紀錄只留本機。若老師要求手機自己計算模型，就需把運算移到 Swift，或驗證可在 iOS 內執行的 Python 子集。若允許後端服務，建議先沿用 Flask。

可直接詢問助教「我們可以用 iPhone／iPad 實機展示並繳交 Xcode 原始碼嗎？搜尋、雙語題庫、答題紀錄及舊報告都能離線使用。新分析和 PDF 若由自己的 Python 服務處理，是否符合本機執行的規定？」

## 建議架構

以一個 Xcode 專案建立支援 iPhone 和 iPad 的 iOS App，採用 Swift、SwiftUI。手機使用分頁與單欄結果，平板則左側列出股票、右側顯示圖表和財報。視窗變小時可透過 [NavigationSplitView](https://developer.apple.com/documentation/swiftui/navigationsplitview) 收合成單欄。原有電腦版與網頁版繼續使用。

| 提案項目 | iPhone／iPad 負責 | 已有程式可沿用 |
|---|---|---|
| 1．搜尋 | 首次啟動即可離線查代號和名稱，保留 0050 的開頭零 | stock/official_stock_snapshot.json，附上主檔日期 |
| 2、3．分析及透明標示 | URLSession 送出工作，顯示進度、取消、資料時間和備援提示 | webui.py、services/analysis.py、stock/official_financials.py |
| 4、5、6．模型與估值 | 分開呈現成長區間、財務結構、估值與適用限制 | models/、valuation/。若須裝置內計算，改用下方移植方案 |
| 7、8．新聞和雙語 | 新聞原文由系統瀏覽器開啟，介面用 String Catalog，送出分析時指定語言 | news/ 及既有中英文資料 |
| 9．投資小教室 | 建置時匯出雙語題庫為 JSON，隨 App 安裝。進度、錯題及星號存在各裝置 | static/js/learning-curriculum.js，保留 260 個題目 ID 與來源 |
| 10．輸出 | PDFKit 預覽，儲存至「檔案」或分享。手機端產生 CSV | report/generator.py、static/js/export.js 的欄位與單位規則 |

建議先以 iOS／iPadOS 17 以上和 SwiftData 規劃，待確認兩台裝置的系統版本才固定最低版本。預設不開 iCloud 同步，iPhone 與 iPad 的錯題各自保存。若承諾學習紀錄完全留在裝置，另需檢查備份排除及資料移轉設定。Xcode 的 Apple 帳號只用來開發與簽署，App 使用者無需註冊。

## 在自己的 iPhone 和 iPad 安裝

目前這台 Mac 是 Apple Silicon，macOS 26.7.3。檢查時開發路徑指向 /Library/Developer/CommandLineTools，找不到 iPhoneOS SDK。請依 [Apple 的 Xcode 相容表](https://developer.apple.com/xcode/system-requirements)選擇可支援電腦及兩台裝置系統的版本。

1. 從 [Mac App Store 安裝完整 Xcode](https://apps.apple.com/app/xcode/id497799835)，第一次開啟時完成必要元件安裝。需要模擬器時下載對應 iOS runtime。
2. 在專案下建立 ios/ 目錄，於 Xcode 建立 iOS App，產品名可用 TWStockLab，介面選 SwiftUI，語言選 Swift。於目標的 Supported Destinations 確認包含 iPhone 和 iPad。只打包程式需要的資源，排除 Python 虛擬環境、快取、日誌與使用者報表。
3. 先選 iPhone、iPad 模擬器測試。真機安裝時，到 Xcode → Settings → Apple Accounts 登入個人 Apple 帳號。於 Signing & Capabilities 開啟 Automatically manage signing，Team 選自己的 Personal Team，設定唯一 Bundle Identifier。
4. 用連接線配對裝置並依提示信任 Mac。依 [Apple 開發者模式指引](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device)，在裝置「設定 → 隱私權與安全性 → 開發者模式」開啟，按提示重啟並確認。首次配對前選項可能尚未出現。
5. 在 Xcode 選擇 iPhone 作為執行裝置，按 ⌘R 編譯、簽署並安裝，再選 iPad 重複一次。參考 [Xcode 實機操作](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices)。這條路徑無需上架或另交 IPA。
6. [免費 Personal Team](https://developer.apple.com/help/account/basics/about-your-developer-account) 的佈建描述檔自發行起 7 天到期，屆時要重新建置安裝。建議展示前一兩天重新安裝並驗收，展示當天也要確認能在拔掉連接線後從主畫面啟動。

### 讓組員或助教安裝

| 交付方式 | 適用情境 | 需要準備 |
|---|---|---|
| 自己的裝置現場演示 | 課堂展示首選 | 免費帳號、Xcode、實機。附原始碼、測試報告及展示影片 |
| 對方自己編譯 | 對方有 Mac 和 Xcode | 交可重建工程與測試設定，對方選自己的 Team 和可用 Bundle ID。勿交帳號或私鑰 |
| TestFlight | 對方只有 iPhone／iPad，需要遠端試用 | 使用組員或學校已加入 Apple Developer Program 的團隊。在 Xcode 執行 Product → Archive，經 Organizer 上傳 App Store Connect，再發 TestFlight 邀請 |
| 指定裝置的 IPA | 對方明確要求安裝檔 | 按 [Apple 指定裝置分發流程](https://developer.apple.com/documentation/xcode/distributing-apps-to-your-development-devices)註冊裝置並簽署。直接傳 IPA 給任意手機不足以安裝 |

[Apple Developer Program](https://developer.apple.com/programs/whats-included/) 一般為每年 US$99 或當地定價。先確認學校有沒有團隊可供使用。採 [TestFlight](https://developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview/) 時，每個建置版本最多測試 90 天，首次提供外部測試的建置要預留審查時間。只用自己的手機和平板展示時，建議先省下這筆費用。

## 分析在哪裡執行

### 允許使用既有 Python 服務

- **只在課堂展示**　可以讓 Mac 暫時執行現有服務，iPhone／iPad 在可信任的同一區域網路連線。手機上的 127.0.0.1 指向手機自身。現有桌面模式只接受本機連線，測試時需切換 web 模式並限制服務可被存取的範圍。預先檢查防火牆與校園 Wi-Fi 裝置隔離，另備離線示例。
- **不想一直開著 Mac**　使用固定 HTTPS 後端，沿用 render.yaml 的部署設定。現有服務一次只跑一項重工作，預設每來源每小時六次分析。主機必須能被評分者連到，並讓使用者知道股票查詢會送出。學習紀錄留在本機。
- **開發環境連線**　若 App 直接存取 Mac，需說明[區域網路使用目的](https://developer.apple.com/documentation/technotes/tn3179-understanding-local-network-privacy)，確認 [App Transport Security 的本機網路規則](https://developer.apple.com/documentation/bundleresources/information-property-list/nsapptransportsecurity/nsallowslocalnetworking)。優先使用 HTTPS，避免全面關閉傳輸限制。
- **斷線復原**　App 退到背景前保留工作 ID、事件游標。回前景後先向 /task/{id} 確認狀態，再接續 SSE，避免重複送出分析。匯出前檢查 can_generate_report。工作過期時保留已下載的內容並提示需重新分析。

### 可以沿用的後端介面

| 操作 | 現有路由 | 手機端需處理 |
|---|---|---|
| 查詢 | GET /search?q=2330 | 可先查內建主檔，連線後再更新 |
| 分析 | POST /analyze | JSON 傳 query 和 language，取得 task_id。保留 0050 字串 |
| 進度 | GET /stream/{id}?after={cursor} | SSE 的 log、result、done、error、cancelled 等事件 |
| 狀態 | GET /task/{id} | 讀取 preview、工作狀態、last_event_id |
| 取消 | POST /task/{id}/cancel | 取消分析或報表工作 |
| PDF | POST /task/{id}/report | 在原工作上產生報表，從上次游標接收報表進度及最終檔名 |
| 儲存 | GET /download/{filename} | 僅取用服務回傳的檔名。CSV 另由前端組成 |

### 要求 iPhone／iPad 自己運算

先在飛航模式用有日期的固定範例做驗證。移植 models/safety_model.py 的財務結構計算，再用 models/artifacts/growth_revenue_v2.json 的參數與 24 個月營收重算成長區間。估值另需股價與單季 EPS。逐欄對照已修正的 Python 輸出，確認一致後才接手機端資料抓取、繪圖、PDF 輸出與更新機制。取得最新行情與新聞仍然需要網路。

[Python 官方 iOS 文件](https://docs.python.org/3/using/ios.html)說明如何嵌入 Python 直譯器及處理原生擴充。現有 NumPy、pandas、Matplotlib 及行情套件需要分別檢查 iOS 實機與模擬器版本、封裝及簽署。無法將 Mac 的 .venv 原封不動放進 App。若期限有限，建議先用 Swift 移植可驗算的核心公式。

## 建議驗收

- 首次啟動就開飛航模式，查 0050、切英文、答題加星號，強制關閉後重開驗證紀錄。離線結果清楚標示資料日期。
- 連線後用 1409 驗證不同產業財報，2330 核對單季及累計 EPS，0050 檢查 ETF 分流。再測金融股、上櫃及興櫃的限制提示。
- iPhone 發起分析後切到背景再返回，測試取消、重連和同一任務的 PDF。iPad 測試橫直向、分割畫面和字級放大。兩台都要驗證儲存、分享及離線重開已下載 PDF。
- 確認提案要求的分項呈現與舊版綜合評級說法一致，區分團隊既有成果與本次新增的 iOS 實作。交件時附上測試資料、啟動方式、分工和展示影片，排除簽署私鑰與個人資料。

<details>
<summary>備查：若課程硬性要求 APK，展開先前的 Android 方案</summary>

### 優先確認「本機」的意思

第 1 頁寫了本機優先、免帳號、在本機執行。第 2 頁第 9 項明確要求離線題庫與只儲存在本機的學習紀錄。第 2 頁其餘功能涵蓋搜尋、進度、取消、來源、模型、新聞、雙語與匯出。第 3 頁另提到隱私與測試。三頁未指定作業系統、語言、WebView 限制、提交格式或後端規則。自評難度 A 不能代表老師的評分細則。

**最值得先問助教的一句話**　「我們打算用 Android 原生介面，在手機離線搜尋、答題、保存進度與閱讀舊報告。更新股價和財報時，是否允許由自己的 Python 服務計算估值、產生 PDF？還是所有分析和報表都必須在手機執行？」

| 選擇 | 手機內執行 | 依賴 | 適用情境 |
|---|---|---|---|
| A．Kotlin 原生介面搭配 Python 服務 | 搜尋、學習、歷史結果、匯出操作與離線閱讀 | 新分析與新 PDF 經 HTTPS 連 Flask，查詢代號會送到主機 | 允許遠端分析時首選，能沿用已驗證的財報與模型程式 |
| B．裝置內分析 | 手機直接下載行情及財報，快取後在手機計算、繪圖和匯出 | 更新行情、新聞仍需網路。可用舊快照重算 | 嚴格要求在手機執行時選擇。工作量最高 |
| C．WebView 載入完整網站 | 網頁顯示、少量本機紀錄 | Flask 主機、連線以及手機下載適配 | 可快速驗證介面。單用此法無法保證首次離線開啟題庫，也無法達成裝置內分析 |

若要求 iPhone 或雙平台，先確定提交與實機安裝方式，重新選擇手機工程。Android APK 只能供 Android 安裝。

### 為什麼不能把目前目錄直接轉成 APK

- 現有主程式 webui.py 啟動 Flask／Waitress，首頁 templates/index.html 經 Jinja 渲染。static/js/api.js 用相對路徑呼叫同一台主機的搜尋、分析、SSE 和報表 API。只裝 HTML、JS 和 CSS 後，手機沒有提供這些路由的服務。手機上的 127.0.0.1 指向手機自身。
- 既有 Windows 封裝、Python 虛擬環境與 render.yaml 各有不同用途。專案尚無 Android Gradle 工程，現在無法在 Python 根目錄直接執行 assembleDebug。
- [Chaquopy 支援在 Android 內使用 Python](https://chaquo.com/chaquopy/doc/current/android.html)，含原生元件的套件要有相符的 Python、Android 與 CPU 版本。檢查時，專案指定的 [pandas 3.0.3](https://chaquo.com/pypi-13.1/pandas/)、[NumPy 2.4.6](https://chaquo.com/pypi-13.1/numpy/) 與 [Matplotlib 3.10.9](https://chaquo.com/pypi-13.1/matplotlib/) 未出現在所查的預編譯清單。直接照抄 requirements.txt 有相容性風險。這未排除自行編譯或改用其他版本的可能。
- 此 Mac 的標準位置未找到 Android Studio、Android SDK 或完整 Xcode。adb、gradle 未在命令搜尋路徑上，系統也沒有找到可用 Java 執行環境。若採 Android，先安裝 [Android Studio](https://developer.android.com/studio) 及 SDK，用工程內的 Gradle Wrapper。可先使用 Android Studio 隨附的 [JDK](https://developer.android.com/build/jdks)。

### 選 A 的實作順序

1. **建立獨立工程**　在專案新增 android/，用 Android Studio 的 Empty Activity、Kotlin、Jetpack Compose 建立「台股投資研究室」。保留原有電腦版。建立研究、投資小教室、已保存報告三個入口。若課程指定 Java 或 XML，按指定工具實作。
2. **先完成斷網可用的功能**　建置時把 stock/official_stock_snapshot.json、雙語題目與來源整理成 App 內資源，保留代號字串與題目 ID。學習進度、錯題、星號及報告索引用 Room 或檔案儲存。下載資料附上觀測日、擷取日及來源，過期仍能查看並標示日期。依[離線優先架構](https://developer.android.com/topic/architecture/data-layer/offline-first)及[備份排除規則](https://developer.android.com/identity/data/autobackup)，針對學習紀錄檢查雲端備份和裝置移轉。
3. **依課程規則決定教室介面**　若可使用 WebView，將 static/js/learning-curriculum.js 及相關教學程式抽成獨立本機入口，使用 [WebViewAssetLoader](https://developer.android.com/develop/ui/views/layout/webapps/load-local-content) 隨 APK 載入。只允許自有內容，新聞原文交由系統瀏覽器開啟。若禁止 WebView，將題庫在建置時轉為 JSON，原生畫面直接讀取。兩種方式都應選定單一進度儲存位置。
4. **串接現有服務**　使用 web 模式及固定 HTTPS 主機，宣告 Android 的 INTERNET 權限。可依 render.yaml 建立測試站，或連到已獲授權的既有主機。先用 /healthz 確認版本。此處沒有推送或部署。主機只接收本次查詢和語言，避免上傳學習紀錄。預設全站同時一個重工作，每個來源每小時六次分析，教室共用網路要先演練。[Render 免費服務](https://render.com/docs/free)閒置 15 分鐘後會休眠，展示前先喚醒並備妥離線範例。
5. **處理長任務**　保存任務 ID 和最後事件 ID，透過 ViewModel 管理狀態。切換方向、暫離、重連後先查任務。只在工作尚未完成時接續事件，避免再次送出分析。處理忙碌、限流、伺服器重啟和任務過期。取消後等待狀態確認。
6. **手機儲存與分享**　PDF 從服務下載，CSV 以相同欄位及百分點規則在手機輸出。static/js/export.js 目前使用瀏覽器 Blob 下載，手機另接[系統檔案選擇器 ACTION_CREATE_DOCUMENT](https://developer.android.com/training/data-storage/shared/documents-files)。核對中文、0050 前導零、負數及空值。已下載的報告留在本機供離線使用。
7. **建置和安裝**　下方命令適用於已建立 Android 工程、模組名為 app 且使用預設 debug 變體的情況。先跑本機測試和 lint，再用模擬器及實機安裝。

```sh
cd android
./gradlew testDebugUnitTest lintDebug assembleDebug
./gradlew installDebug
```

預期交付檔為 android/app/build/outputs/apk/debug/app-debug.apk。依 [Android 官方建置文件](https://developer.android.com/build/building-cmdline)，debug APK 已用除錯金鑰簽署，可供測試。老師若指定 release，另以組內保存的簽署金鑰產生 release APK，勿將私鑰或密碼提交到 GitHub。AAB 適用於商店發佈，直接試裝請提供 APK。

### 可以沿用的後端介面

| 操作 | 現有路由 | 手機端需處理 |
|---|---|---|
| 查詢 | GET /search?q=2330 | 可先查內建主檔，連線後再更新 |
| 分析 | POST /analyze | JSON 傳 query 和 language，取得 task_id。保留 0050 字串 |
| 進度 | GET /stream/{id}?after={cursor} | SSE 的 log、result、done、error、cancelled 等事件 |
| 狀態 | GET /task/{id} | 讀取 preview、工作狀態、last_event_id |
| 取消 | POST /task/{id}/cancel | 取消分析或報表工作 |
| PDF | POST /task/{id}/report | 在原工作上產生報表，從上次游標接收報表進度及最終檔名 |
| 儲存 | GET /download/{filename} | 僅取用服務回傳的檔名。CSV 另由前端組成 |

### 選 B 的可行性驗證

先在手機做一個最小流程，提供固定 24 個月營收和同季季報，切斷網路後重算成長區間、財務結構及估值，以 Python 輸出逐欄驗算。估值還要附足夠的歷史股價和單季 EPS。

- models/safety_model.py 的核心使用 Python 標準函式庫，適合先移植至 Kotlin 或單獨用 Chaquopy 測試。成長模型可沿用 models/artifacts/growth_revenue_v2.json 的參數，逐步核對標準化、截斷、校正和區間。
- 接著用手機網路層取代原本的 Yahoo／requests 整條依賴鏈，測 TWSE、TPEx、MOPS 和備援的實際連線及缺值。若無法在裝置取得可用行情，需另定已獲許可的資料路徑。
- 圖表與 PDF 建議改用手機端元件，繁中和英文分別驗證。若保留 Python 套件，先確認實機與模擬器均能載入依賴並產生含中文字型的報告。全程無自架服務才可宣稱整套分析在手機執行。

### 建議驗收與交件

- **第一次開啟就斷網**　開啟小教室，切換語言、做錯題、加星號，強制關閉後重開。確認紀錄留存且未上傳。
- **連網分析**　以 2330 驗證營收、估計區間、進度和 PDF，以 1409 驗證特殊收入欄位，以 0050 檢查 ETF 分流，另挑金融股及上櫃、興櫃各一檔驗證限制與警示。
- **故障演示**　切到背景、旋轉螢幕、斷網再連線及取消。確認不重複啟動。舊結果可讀且有時間標示，沒有行情時不產生虛構新結果。
- **提案對照**　成長、安全與估值分開。釐清舊綜合評級的處理方式，清楚標示金融業模型進度與正式回測限制。附上既有成果、作業新增內容與三位組員分工，確認課程允許沿用舊專案。
- **交付物**　依課程規定準備 APK、可重建的 Android 工程、後端啟動方式、測試結果與短展示影片。若評分者不能連外或啟動主機，預先確認能否以明確標示日期的範例示範，避免把範例當成即時結果。

</details>
