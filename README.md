# Muse S Athena 資料擷取專題

目標：Muse S Athena → BLE → BrainFlow → Python → Raw Data。
目前只進行 Phase 2 擷取正確性驗證，不加入正式永久儲存或睡眠分析。
沿用既有 device／prototype 分工，新增 cli.py 專責中文顯示。

## 目前狀態

- Phase 0：環境驗證成功。
- Phase 1：真機在未配對狀態下已連續三次完成 prepare、Stream、取得 Samples、停止與釋放，通過。
- Phase 2：Synthetic 60 秒成功擷取，但 Timestamp 間隔超標仍為 WARNING。
- 已確認既有 Windows 配對／裝置關聯狀態會造成 Uncached GATT 無法探索；移除配對後可穩定連線。詳細證據見 `docs/athena-connection-root-cause.md`。
- Phase 2 真機 60 秒擷取已完成，但 Timestamp 驗證仍有重複、間隔異常與 Aux Timestamp 倒退；目前狀態為 PARTIAL，尚未進入 Storage。
- Phase 2 已確認 Athena Timestamp 為 host-side reception／interpolation 產物；正在以長時間 sample-index timeline 與 host monotonic clock 驗證實際 drift，見 [canonical timeline 驗證](docs/canonical-timeline-validation.md)。
- 全部結果與統計見 [本輪結果](docs/phase-results.md) 和 [Timestamp 稽核](docs/timestamp-audit.md)。

## 環境與安裝

已驗證 Windows 11 x64、Python 3.12.10、BrainFlow／原生函式庫 5.22.2、
NumPy 2.5.3。測試使用標準庫 unittest；目前不需要 pandas 或新套件。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/verify_environment.py
```

既有環境不需重建。若中文路徑遇到 BrainFlow 原生 DLL 載入錯誤，可使用下方既有
ASCII 暫存路徑工具；這不修改第三方原始碼，也不搬移專案。
長期可選擇在 ASCII 路徑安裝虛擬環境，但不是這次自動執行的系統修改。

## 操作

先開啟 Windows Bluetooth 與 Athena，關閉其他占用裝置的 Muse App。
真機使用 `BoardIds.MUSE_S_ATHENA_BOARD`，不是一般 Muse S 的 Board ID。
不自行設定 BLE protocol；保留 BrainFlow 官方預設模式。

```powershell
# 查看繁體中文使用說明
.\.venv\Scripts\python.exe scripts/acquire.py --help

# 不需要硬體的 60 秒測試
.\.venv\Scripts\python.exe scripts/acquire.py --synthetic --duration 60

# Athena 真機三個 Preset 擷取
.\.venv\Scripts\python.exe scripts/acquire.py --duration 60 --interval 1

# 既有 Phase 1：兩次連線生命週期
.\.venv\Scripts\python.exe scripts/test_connection.py

# 遇到中文路徑 DLL 問題時：從暫存 ASCII 套件執行相同真機 acquire.py
.\.venv\Scripts\python.exe scripts/diagnose_ascii_path.py --acquire-only

# Phase 2：10 分鐘 canonical timeline drift 診斷（不是正式 Storage）
.\.venv\Scripts\python.exe scripts/diagnose_ascii_path.py `
  --timeline --duration 600 --interval 1 `
  --output docs/diagnostics/athena-timeline/<session-id>
```

`--name` 可指定裝置廣播名稱，`--timeout` 設定搜尋逾時秒數。
一般摘要使用繁體中文；每 10 秒輸出進度，完成後列出各 Preset 的資料量、
Timestamp、所有已知 Channel 的有限值／非零／數值變化。
需供程式處理時加 `--json`；JSON 與官方 descriptor 的英文欄位是技術識別字，
人類可讀警告仍使用繁體中文。程式輸出統一 UTF-8。
BrainFlow 原生 Log、Exception 及 Python／unittest／pip 的第三方訊息保留原文。

## 如何理解結果

- PASS：本次基本診斷未發現問題，不等於已證明沒有任何掉樣。
- WARNING：存在需解讀的時間間隔或 Channel 狀態；CLI 結束碼 0，但摘要明確保留警告。
- FAIL：沒有資料、非有限 Timestamp、Timestamp 倒退、EEG 無效等；結束碼 1。
- Ctrl+C：嘗試清理後結束碼 130；參數解析失敗為 2。

取樣間隔為 `1 / sampling_rate`。異常 Gap 維持
`delta > 3 / sampling_rate`；重複、倒退、非有限值各自計數及輸出。
250 Hz 的門檻為 12 ms。Synthetic 的 Windows 產生器可出現約 15–16 ms
停頓後連續補發，所以 Gap 計數不是掉樣數；本輪仍保留 WARNING，沒有放寬門檻。
Sample 計數容差仍是預期數量的 10% 或 2 秒資料量之較大值，只是粗略檢查。

EEG 無有效值、全零、無變化或包含 NaN／Inf 為 FAIL。
Accelerometer／Gyroscope／Optical／PPG 的非有限值為 FAIL，整段不變為 WARNING：
靜止等情境也可能不變，需要結合實驗條件解讀。
Battery 顯示實際最小／最大及是否變化，**不假設 0–100%**，也不強求 60 秒內變化。
其他 descriptor 欄位保留，Optical 不重新命名為 HbO、HbR 或 PPG。

## Channel 與 Preset

下列是已確認的 Athena 官方 descriptor，程式仍於 runtime 取得，不以此表硬編碼：

| Preset | 名稱 | 取樣率 | 資料 |
|---|---|---:|---|
| 0 | MuseAthena | 256 Hz | EEG 名稱由 descriptor 提供，另有其他 Channels |
| 1 | MuseAthenaAux | 52 Hz | Accelerometer ×3、Gyroscope ×3 |
| 2 | MuseAthenaAnc | 64 Hz | Optical ×16、Battery |

三個 Preset 的 Sample index **不能一對一對齊**。未來對齊須依 Timestamp，
本輪沒有建立同步管線或推測 Optical 生理語意。
[BrainFlow 官方裝置說明](https://brainflow.readthedocs.io/en/stable/SupportedBoards.html#muses-athena)

## 清理與記憶體

`DeviceSession` 使用 `with`，僅擁有一次 Session；不共享底層 shim。
保留已驗證的 destructor 所有權保護：未取得所有權的第二個 wrapper 被回收時，
不會釋放第一個 wrapper 的 Session。停止失敗仍嘗試釋放，清理失敗保留原始 Exception。
原生錯誤、作業系統故障及強制結束程序仍不能保證清理成功。

每秒取出 Chunk，interval 大於 0 且不超過 5 秒；Buffer 固定為最快取樣率的 30 秒
Sample 容量，各 Preset 保留自己的統計，不累積 Raw Data。正常停止後讀取尾端。
超過容許時間沒資料會報錯，不自動重連或拼接 Session。

**Raw Data 永久儲存：否。** 這是預期行為；中斷時不承諾保存 Raw Data。
診斷 JSON 只有統計，不是原始錄製檔。尚無正式 storage、離線驗證或睡眠分析。

## 測試與診斷

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q src scripts tests
.\.venv\Scripts\python.exe -m pip check
# 獨立 60 秒 Timestamp 稽核，只保存有限的 Timestamp／counter 於 RAM 並輸出統計
.\.venv\Scripts\python.exe docs/diagnostics/audit_timestamps.py
```

診斷程式與正式模組分開，未加入長期 Raw Data Storage。
原階段規劃與未實作的格式比較見 [階段規劃](docs/phase-0-2-plan.md)。
