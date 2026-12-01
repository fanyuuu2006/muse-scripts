# Canonical Raw Session Format

本文件定義 Phase 5 的正式 Raw Session 格式。它保存 BrainFlow 回傳的完整 Raw Board
matrix，讓後續程式可重新載入與驗證；它不進行 EEG cleaning、artifact removal、Timestamp
修正、跨 Preset 同步、MNE conversion 或睡眠分析。

## 格式決策

| 候選 | 長時間 chunk 寫入與 crash recovery | Raw matrix exact round-trip | 依賴與限制 | 結論 |
|---|---|---|---|---|
| NPY chunks + JSON | 每個 chunk 獨立原子寫入；已發布 sidecar 的 chunks 可恢復 | NumPy dtype、shape、NaN 位元與 Sample order 直接保留 | 僅 NumPy；metadata 需自行定義 | **選定** |
| 單一 NPZ | 適合診斷資料一次寫完 | 可 lossless | 不適合 append；正常 finalize 前不利於 recovery；整包讀寫 | 保留給既有診斷 artifact，不作 canonical session |
| Parquet | 可分檔或 partition | 需將 matrix 轉為 table schema | 需增加 Arrow/Parquet dependency；不同 Preset row 數與 Raw matrix 不自然；schema 與 dtype handling 較複雜 | 不選定 |

這個選擇不是因為 NPY 具備生理語意，而是 Athena 的資料本來就是每個 Preset 一個不同 row
數的 NumPy matrix。NPY 保留這個結構，能讓 Recorder 逐 chunk 寫入，且 future MNE conversion
仍能取得 EEG rows、取樣率、channel names 與 sample order。

## 目錄配置

```text
data/sessions/<session-id>/
├── session.json
└── chunks/
    ├── preset_0/
    │   ├── chunk_000000.npy
    │   ├── chunk_000000.json
    │   └── ...
    ├── preset_1/
    │   └── ...
    └── preset_2/
        └── ...
```

每個 `.npy` 是一個原始二維 matrix，shape 為 `(num_rows, sample_count)`。每個 `.json`
sidecar 明確保存 `preset`、`chunk_index`、`start_sample_index`、`sample_count`、`row_count`、
`dtype`、`data_file`、SHA-256，以及 Recorder 的 host monotonic read metadata。Reload 以
sidecar 內 `chunk_index` 排序，**不依賴**檔案系統列舉順序、檔名排序巧合或建立時間。

## Schema 與時間證據

`session.json` 的 `raw_session_schema_version` 目前為 `1`。未知版本會被 loader 明確拒絕。
它包含 Board ID、runtime descriptors、Preset list、BrainFlow/Python/OS 版本、錄製開始與結束、
停止原因、每個 Preset totals、Recorder configuration 與 warnings/errors。

Raw Timestamp、package counter、Marker 與所有未知 rows 都保留在每個 NPY matrix 的原始 row。
Host monotonic chunk read time 只作 provenance。這些資料不表示 BrainFlow Timestamp 已成為裝置
精確時間，也不表示三個 Preset 已 sample-level 同步；Canonical Timeline 仍為 PARTIAL。

## Atomic Write 與未完成 session

Writer 先將 NPY 寫入同資料夾的暫存檔、flush、`fsync`、atomic rename；接著才以同樣方式發布
JSON sidecar。因此缺少 sidecar 的 NPY 或 `.tmp` 檔不會被當成正式 chunk。

`session_state=recording` 表示 session 尚未 finalize，可能是 crash、電源中斷或程序被強制停止。
Validator 會以 WARNING 回報 incomplete，但仍驗證已發布 chunks，並列出每個 Preset 可以恢復至
哪個 sample index。它不猜測或補齊遺失 samples。`session_state=finalized` 才代表 Recorder 已
寫入結束 metadata；若 finalized session 有缺 chunk、sequence 問題或 totals mismatch，validator
回報 FAIL。

SHA-256 用來偵測發布後的檔案內容變更或 corruption。它不驗證 EEG 品質、BLE 掉樣或 Timestamp
正確性。

## 桌面錄製器的附加欄位

桌面錄製器沿用原本的 NPY 與 JSON sidecar。正式資料預設在 `data/sessions/`，未保存資料在 `data/sessions/.muse-pending/`，開發回放在 `data/replay-sessions/`。這些資料夾由 Git 忽略。

桌面 Session 使用 `events.jsonl` 保存系統事件和手動標記。事件保留 UTC、主機 monotonic 時間、來源、錄製狀態及區段。回放錄製另外標記 `data_source=canonical_replay` 和來源量測時間。

暫停或資料恢復後可產生新區段。使用 `RawSession.segment_indices(preset)` 檢查區段，再以 `iterate_chunks(preset, segment=區段編號)` 逐塊讀取。多區段資料需選擇區段或明確指定 `allow_discontinuous=True` 來讀取個別 chunks。既有單一連續區段可沿用原讀取方式。

## Reload API

```python
from muse_sleep.storage import RawSession

session = RawSession("data/sessions/example")
for raw_chunk in session.iterate_chunks(0):
    # 長時間資料逐 chunk 處理，不需載入整晚
    pass

small_matrix = session.load_preset(0)  # 僅限記憶體可容納時
```

`load_preset()` 以 metadata sequence 重建單一 Preset matrix。Raw values、dtype、shape 與 order
均保持原樣；NaN 使用 NPY 原始位元表示保存。

## 儲存量估計

以下是早期每秒分塊的估算。Windows GUI 約每 5 秒分塊，分塊檔數較少，原始訊號資料量相同。

Athena rows 與 nominal rates 為 `256×11 + 52×9 + 64×20 = 4,564 values/s`。目前 BrainFlow
matrix 的 dtype 為 `float64` 時，未壓縮 Raw payload 為 36,512 bytes/s。

使用三個 Preset、每秒一個 chunk 的實際暫存 benchmark 得到：NPY 檔案 36,896 bytes/s（含 NPY
headers）、chunk sidecars 849 bytes/s、session JSON 約 975 bytes。此 benchmark 的 sidecar 比
正式 Recorder 少部分 host provenance 欄位，因此以下是合理的下限估計；metadata 大小相對 Raw
payload 很小。

| 時間 | Raw payload | 約含 NPY header 與最小 sidecar overhead |
|---|---:|---:|
| 1 分鐘 | 2.19 MB | 約 2.26 MB |
| 1 小時 | 131.44 MB | 約 135.88 MB |
| 8 小時 | 1.05 GB | 約 1.09 GB |

這是 lossless、未壓縮估計。沒有使用 lossy compression；不同 chunk interval、實際 dtype、附加
metadata 與檔案系統配置會改變總量。

## 驗證範圍

`validate_session.py` 檢查 schema、metadata、Preset descriptor、chunk index、sample range、row
count、dtype、檔案可讀性、SHA-256 與 metadata totals。它以 PASS／WARNING／FAIL 區分完整
finalized session、可恢復但 incomplete session，及 storage corruption／sequence failure。

它不檢查 EEG 品質、Timestamp 生理意義、BLE 傳輸是否掉樣或睡眠狀態。
