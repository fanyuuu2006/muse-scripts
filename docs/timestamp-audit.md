# Timestamp 稽核 — 2026-09-15

## 原始演算法

每個 Preset 獨立處理相鄰有限 Timestamp，包含跨 Chunk 邊界。
`sampling_interval = 1 / sampling_rate`，
`large_gaps += (current - previous > 3 / sampling_rate)`。
250 Hz 的理想間隔為 4 ms，超標條件嚴格大於 12 ms。
遇到非有限值會中斷相鄰比較，不跨越 NaN／Inf 補算 Gap。

原訊息把 duplicate 和 gap 合併，不代表實際有重複 Timestamp。
演算法確實計到時間間隔超標；不應解讀為遺失 Sample 數量。

## 實際資料

獨立診斷使用現有 DeviceSession 與 BrainFlow 5.22.2，60 秒逐 Chunk
讀取官方 Timestamp 與 package counter。僅此診斷在 RAM 保留有限 60 秒欄位，
不寫 Raw Data、不加入正式擷取架構。

本次 60.016 秒、14,994 Samples；預期約 15,004。
14,993 個相鄰間隔的統計如下，單位全部為 ms：

| 統計 | 數值 |
|---|---:|
| min | 0.007153 |
| max | 32.924652 |
| mean | 4.001035 |
| median | 0.043392 |
| p95 | 15.887499 |
| p99 | 16.230135 |
| p99.9 | 17.368193 |

| 間隔範圍（ms，左含右不含） | 數量 |
|---|---:|
| 0–0.1 | 10,388 |
| 0.1–1 | 745 |
| 1–2 | 2 |
| 2–4 | 0 |
| 4–8 | 3 |
| 8–12 | 5 |
| 12–16 | 3,425 |
| 16–20 | 417 |
| 20–32 | 7 |
| ≥32 | 1 |

超過 12 ms：3,850 次；其中僅 57 次在 Chunk 邊界。
重複及倒退都是 0。Counter delta 只有 +1（14,935 次）與 -255（58 次），
符合 unsigned char 的 255→0 回繞，沒有觀察到內部序號跳號。
完整數值與前 40 個 delta 見 [統計 JSON](diagnostics/synthetic-audit.json)。

## 原因與證據邊界

已核對 [BrainFlow 5.22.2 官方 Synthetic 原始碼](https://github.com/brainflow-dev/brainflow/blob/5.22.2/src/board_controller/synthetic_board.cpp)：
產生器以 get_timestamp() 記錄當下時間、每輪遞增 unsigned char counter，
在 Windows 以 Sleep 等待，並用 accumulated_time_delta 補償超過理想間隔的時間。
因此等待若超時，後續數輪可能不 Sleep 而快速產生資料。

實測前 40 筆多次出現約 15–16 ms，緊接數個 0.02–0.1 ms。
這與 Windows 排程／Sleep 後補發的機制一致，足以解釋約
60 / 0.0156 ≈ 3,846 次超標量級。這是本機此版本的可重現行為，
不代表所有作業系統或所有 Synthetic 執行都固定具有這個分布。
未測量核心排程，因此不宣稱精確的系統 timer resolution。

- 不是浮點精度主因：本次 epoch Timestamp 的 float64 間距約 0.000238 ms，
  比 12 ms 門檻小約五萬倍。
- 不是每秒 drain 才生成 Timestamp：原生產生器先記時間再放入 Buffer，
  而且絕大部分大間隔都不在 Chunk 邊界。
- 有真實的 Timestamp 時距不均；Counter 連續及總數接近預期，
  不支持「3,850 次就等於大量掉樣」的推論。
- 不能因此保證完全無損：沒有流開始前／停止後的序號基準，
  Counter 回繞也限制了可偵測性。原先 3,843 次的原始資料未保留，
  不能逐筆證明那一次，只能以相同環境的新實測重現相同量級及機制。

## 最終規則

保留原始 Gap 門檻及 WARNING，不移除檢查、不對 Synthetic 特判。
重複 Timestamp 單獨 WARNING；倒退與非有限 Timestamp 單獨 FAIL。
Gap 訊息明確說明「時間間隔異常，不能單憑此判定掉樣」。
計數容差不變；正式封包完整性判斷與跨 Preset 同步留待後續。
增加 burst jitter、單一問題、精確門檻、非有限值中斷與跨 Chunk 的回歸測試。

