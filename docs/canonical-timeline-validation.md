# Phase 2 Canonical Analysis Timeline 驗證

## 目的

驗證各 Athena Preset 是否可採用獨立的 sample-index timeline：

```text
relative_seconds = sample_index / descriptor_sampling_rate
```

這是分析座標，並非宣稱 descriptor sampling rate 必然等於實體裝置的完美時鐘。
驗證以長時間實測的 host monotonic elapsed time 比較有效取樣率與跨 Preset 漂移。

## 四種時間資訊

| 名稱 | 用途 | 不可取代的原因 |
|---|---|---|
| sample-index timeline | 每個 Preset 內的單調相對分析座標 | 不受 BrainFlow Timestamp duplicate／backwards 影響；仍須量測 drift |
| BrainFlow raw timestamp | provenance、傳輸與 callback 行為診斷 | Athena backend 在 host 收到 notification 時產生並插值，不是 device sampling clock |
| host monotonic clock | 量測本次錄製實際經過時間與 rate drift | 不可映射到真實 UTC 時刻，但不受系統時間調整影響 |
| wall-clock recording start | 對應外部事件與錄製日誌 | 不能量測經過時間，因系統時鐘可調整 |

所有 Raw Board rows 都保留 package counter、BrainFlow Timestamp 與 channel data。診斷不會排序、去重、補值、刪除或重新取樣。

## 實驗設計

首輪使用 10 分鐘；若資料完整，再以相同設定進行 30 分鐘與至少三次獨立重複。
每秒取出所有 Preset 的 BrainFlow Buffer，記錄累積 Sample 數及 `time.monotonic()` read-end checkpoint。

對每個 Preset 使用以下線性回歸：

```text
host_monotonic_elapsed ≈ intercept + slope × (cumulative_samples / descriptor_sampling_rate)
drift_ppm = (slope - 1) × 1,000,000
effective_rate = descriptor_sampling_rate / slope
```

intercept 吸收開始串流、第一個 Chunk 與 Buffer 延遲的固定偏移；斜率量測長期 rate 差異。每個 checkpoint 的 read-end 只是 Buffer 中資料已可讀的時間上界，因此殘差不可直接視為 device jitter。

## 執行方式

Athena 保持未配對、Windows Bluetooth 開啟，Muse App 完全關閉。中文專案路徑需使用 ASCII 暫存啟動器。

```powershell
# 首輪 10 分鐘
.\.venv\Scripts\python.exe scripts/diagnose_ascii_path.py `
  --timeline --duration 600 --interval 1 `
  --output docs/diagnostics/athena-timeline/20260917T000000Z

# 只離線重算既有結果，不連線裝置
.\.venv\Scripts\python.exe scripts/diagnose_ascii_path.py `
  --timeline --analyze `
  --output docs/diagnostics/athena-timeline/20260917T000000Z
```

每次輸出目錄包含：

- `raw-board-data.npz`：未改動的 BrainFlow Board rows。
- `capture.json`：recording start/end、host monotonic checkpoint、runtime descriptor。
- `timeline-report.json`：drift、有效取樣率、跨 Preset 比較與判讀限制。

這些是有限範圍的診斷產物，不是 Phase 3 正式 immutable recording storage 格式。

## 尚未設定 PASS 門檻

尚未有硬體規格或多次實測可支持任意 ppm 門檻。Phase 2 只有在以下證據都成立後才可提出 PASS criteria：

1. 至少三次獨立的 10–30 分鐘實驗完成，且不發生 Buffer overflow 或連線中斷。
2. 每個 Preset 的 drift ppm 在重複實驗中穩定，沒有隨時間明顯擴大。
3. Preset 0、1、2 相對於 Preset 0 的斜率差在重複實驗中穩定且符合睡眠分析對齊所需精度。
4. 對結果定義可追溯的容忍值，並清楚記錄其量測方法、時間長度與硬體／OS／BrainFlow 版本。

若 drift 顯著累積或 Preset 間斜率不一致，下一步應保存 BLE notification 層級時間與封包資料做最小診斷；不可直接進入睡眠分析。

## 首輪真機結果：2026-09-17

執行 10 分鐘、1 秒 Chunk 的未配對 Athena 診斷。Stream 正常結束並安全釋放 Session。

| Preset | Raw Samples | 有效取樣率估計 | 全段 drift | 前半／後半 drift | 相對 Preset 0 |
|---|---:|---:|---:|---:|---:|
| 0 MuseAthena | 154,200 | 256.720 Hz | −2,806 ppm | −2,700／−2,822 ppm | 0 ppm |
| 1 MuseAthenaAux | 31,947 | 53.192 Hz | −22,403 ppm | −22,605／−22,148 ppm | −19,652 ppm |
| 2 MuseAthenaAnc | 38,643 | 64.361 Hz | −5,605 ppm | −5,474／−5,752 ppm | −2,807 ppm |

Preset 1 的 sample-index 相對時間比 Preset 0 多 12.07 秒；Preset 2 多 1.71 秒。這些偏差遠大於 1 秒 Chunk read-end 的一般量測不確定性，且前後半段斜率接近，故不能視為單一開始／停止 Buffer 偏移。

Preset 1 有 10,646 個唯一 package counter，其中 10,643 個連續產生 3 個 Sample，僅 3 個連續產生 6 個 Sample，且 counter 離開後再次出現為 0。這沒有發現可見的重複封包模式，但仍不足以證明 device sampling clock；BrainFlow API 未暴露原始 BLE notification 到達時間、tag 與 payload bytes。

因此本輪不進行 30 分鐘確認，也不提出 PASS criteria。下一個最小必要診斷是以不改動資料解析的方式保存 BLE notification 層級封包時間、packet index、tag、block index 與 payload 長度，才能區分裝置實際 rate、傳輸重複與 BrainFlow payload 展開。

首輪產物保留於原本機工作區的 `docs/diagnostics/athena-timeline/20260917T000001Z/`。
