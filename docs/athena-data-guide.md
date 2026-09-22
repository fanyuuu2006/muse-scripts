# Muse S Athena 資料導覽

這份文件說明目前 BrainFlow 5.22.2 直接交給本專案的是什麼。它不是睡眠報告，
也不把探索性數值當成醫療或心理狀態結論。

## 先認識三組資料流

**Preset（資料預設組）**可以先理解成「一組類型相近、更新速度相同的資料」。
Athena 將 EEG、動作和光學資料分開傳送，因此 BrainFlow 以三個 Preset 提供三個
獨立 Buffer。它們的 Sample index 不能一對一對齊。

| Preset | BrainFlow 名稱 | 白話說明 | Sampling Rate |
|---:|---|---|---:|
| 0 | MuseAthena | 腦部電位與額外未命名 EEG 數值 | 256 Hz |
| 1 | MuseAthenaAux | 頭部直線移動與旋轉資料 | 52 Hz |
| 2 | MuseAthenaAnc | 光學感測數值與電池狀態 | 64 Hz |

**Sampling Rate（取樣率）**是每秒取得多少個 Sample（樣本）。256 Hz 表示此資料流
名義上每秒 256 個樣本；它不是已驗證的硬體共同時鐘。

## Athena 實際資料字典

Row 是該 Preset 的 Raw Board Data 列號。程式會從 BrainFlow runtime descriptor
取得，這裡是 5.22.2 Athena descriptor 的實測內容摘要。

| 資料流 | Row | BrainFlow 名稱 | 中文名稱 | Sampling Rate | Unit | Raw / Derived | 已確認程度 | 未來用途 |
|---|---:|---|---|---:|---|---|---|---|
| MuseAthena | 0 | package_num_channel | 封包計數器 | 256 | 協定計數值 | 裝置封包中繼資料 | 已確認 | 檢查順序、遺失與 wrap-around |
| MuseAthena | 1–4 | eeg_channels | EEG：TP9、AF7、AF8、TP10 | 256 | µV | 感測訊號，BrainFlow 已比例換算 | 已確認 | 波形、PSD、日後經驗證的 EEG 特徵 |
| MuseAthena | 5–8 | other_channels | 額外 EEG 數值，電極語意未知 | 256 | µV | 感測訊號，BrainFlow 已比例換算 | 部分確認 | 保留；不可做位置特定解讀 |
| MuseAthena | 9 | timestamp_channel | BrainFlow Timestamp | 256 | Unix 秒 | 主機端接收時間與插值 | 已確認 | provenance/debug，不是裝置時鐘 |
| MuseAthena | 10 | marker_channel | BrainFlow Marker | 256 | marker 值 | 應用程式中繼資料 | 已確認 | 未來標示事件 |
| MuseAthenaAux | 0 | package_num_channel | 封包計數器 | 52 | 協定計數值 | 裝置封包中繼資料 | 已確認 | 封包完整性診斷 |
| MuseAthenaAux | 1–3 | accel_channels | Accelerometer X/Y/Z（加速度計） | 52 | BrainFlow 比例換算值；物理單位尚未確認 | 感測訊號 | 部分確認 | 動作與動作偽影觀察 |
| MuseAthenaAux | 4–6 | gyro_channels | Gyroscope X/Y/Z（陀螺儀） | 52 | BrainFlow 比例換算值；物理單位尚未確認 | 感測訊號 | 部分確認 | 旋轉動作觀察 |
| MuseAthenaAux | 7 | timestamp_channel | BrainFlow Timestamp | 52 | Unix 秒 | 主機端接收時間與插值 | 已確認 | provenance/debug |
| MuseAthenaAux | 8 | marker_channel | BrainFlow Marker | 52 | marker 值 | 應用程式中繼資料 | 已確認 | 事件標示 |
| MuseAthenaAnc | 0 | package_num_channel | 封包計數器 | 64 | 協定計數值 | 裝置封包中繼資料 | 已確認 | 封包完整性診斷 |
| MuseAthenaAnc | 1–16 | optical_channels | Optical Channel 1–16（原始光學數值） | 64 | 原始光學數值，比例係數 1 | 原始光學感測數值 | 部分確認 | 檢視品質與日後有根據的光學研究 |
| MuseAthenaAnc | 17 | battery_channel | 電池狀態 | 64 | %；source 比例係數為 1/512 | 裝置狀態 | 已確認比例，未驗證絕對準確度 | 記錄裝置狀態 |
| MuseAthenaAnc | 18 | timestamp_channel | BrainFlow Timestamp | 64 | Unix 秒 | 主機端接收時間與插值 | 已確認 | provenance/debug |
| MuseAthenaAnc | 19 | marker_channel | BrainFlow Marker | 64 | marker 值 | 應用程式中繼資料 | 已確認 | 事件標示 |

## 各感測器到底在量什麼

**EEG（腦電圖）**量的是頭皮上非常微小的電位變化。Athena 有它是為了觀察腦部電活動；
未來可用於品質檢查與經驗證的睡眠特徵。TP9、AF7、AF8、TP10 是 BrainFlow descriptor
給出的電極名稱，代表頭帶上的量測位置標籤，並不是四個不同的「腦區分數」。

**Accelerometer（加速度計）**量裝置的直線運動與重力方向變化；**Gyroscope（陀螺儀）**
量旋轉變化。Muse 有這兩者是為了記錄頭部動作。未來可協助辨識動作造成的干擾，不能
單靠它判定睡眠階段。BrainFlow Athena source 顯示它們已乘上比例係數，但沒有在該 API
文件中明確聲明物理單位，所以本專案不擅自標為 g 或 °/s。

**Optical（光學）**是 Athena 的光學感測資料。官方產品資料說 Athena 的硬體有五個
optode（發光與收光元件組）並支援 **fNIRS（功能性近紅外光譜）**；白話說，是以近紅外光
觀察前額皮質附近光吸收的變化。BrainFlow 卻只提供 16 個沒有來源、偵測器或波長標籤的
`optical_channels`，source 也只做 20-bit 數值讀取及比例係數 1 的轉換。因此這些是原始
光學數值，不是 HbO/HbR。

**HbO（氧合血紅素）**與 **HbR（去氧血紅素）**是從有校正的多波長光學量測推導出的量，
不是一個額外 Sensor。要可靠推導仍缺少每一 row 的 source/detector/wavelength 對應、
幾何距離、校正和參考光強度、光路長度／差分路徑因子、消光係數，以及經驗證的
modified Beer–Lambert 轉換。現在不能產生 HbO/HbR。

`other_channels` 5–8 不是任意未知訊號：BrainFlow Athena source 將 8-channel EEG
封包的後四個縮放為和 EEG 相同的 µV，放入這四列。不過 descriptor 與 source 都沒有給
它們對應的電極名稱，因此只能稱為「額外 EEG 數值」，不可猜 TP9/AF7/AF8/TP10 以外的
位置。

## 時間與 Raw Data 的限制

**BrainFlow Timestamp** 是 Unix 秒數。對 Athena，source 的資料路徑以主機接收時刻建立
再插值；已完成的 Phase 2 診斷也發現重複、倒退與 Preset 間 drift。因此它保留作為
provenance/debug，不能直接當 Muse 裝置採樣時鐘。

圖表使用 **sample-relative time（樣本相對時間）**：`sample_index / sampling_rate`。
它有利於看單一 Preset 波形，卻不代表精確裝置時間，也不可讓三個 Preset 精確同步。
Viewer 不排序、不去重、不補值、不刪除 Raw Timestamp 或 Samples。

## 從 Raw EEG 到頻率分析

**Hz（赫茲）**是每秒週期數。EEG 的頻率成分描述波形快慢；**Power（功率）**描述某段
頻率內訊號變動的大小。**PSD（功率頻譜密度）**是「每個頻率附近有多少功率」的圖，
不是 Muse 多出的 Sensor。

教學工具使用下列探索性頻帶：Delta 0.5–4 Hz、Theta 4–8 Hz、Alpha 8–12 Hz、
Beta 12–30 Hz、Gamma 30–45 Hz。文獻的邊界並不完全一致；45 Hz 上限是此工具為避開
較高頻雜訊所選的報告範圍，不是通用定義。工具的 absolute power 是 PSD 在頻帶內的積分；
relative power 的分母明確定義為同一 channel 的 0.5–45 Hz PSD 總積分。

頻帶功率不能直接說「放鬆、專心、深睡或 REM」。這些結論需要品質控制、時間脈絡、
經驗證模型與更多資料。

## EEG 品質診斷的 boundary values

BrainFlow 5.22.2 Athena parser 對每個 EEG 值讀取 14-bit unsigned raw integer，並以
`raw × 0.40293040293040294` 轉換成 µV。因此 raw 0 對應 0 µV，raw 16383 對應
6601.208791208792 µV。這兩個值稱為 **14-bit parser boundary values**。

source code 沒有把它們標成 sentinel、invalid 或某種故障。本專案的品質診斷只量測它們的
比例、位置與和其他 channel 同時出現的情況；不把它們直接解釋為接觸不良、clipping、
硬體故障或腦部狀態。flatline 與大幅跳變的門檻也只是「本專案暫定 diagnostic heuristic」，
會逐項輸出實際值、threshold 與來源性質。

## 直接量到、後續計算與尚未確認

| 類別 | 項目 |
|---|---|
| Muse／BrainFlow 直接取得 | EEG、額外 EEG 數值、Accelerometer、Gyroscope、Optical 原始數值、Battery、封包計數器、Timestamp、Marker |
| 本專案探索性計算 | 每列 min/max/平均/標準差、PSD、頻帶 absolute/relative power |
| 尚不能可靠產生 | HbO/HbR、精確跨 Preset 時間對齊、睡眠階段、睡眠分數、REM/N1/N2/N3 判定 |

## 如何使用 Viewer 與頻帶 Demo

```powershell
# 使用已保存的 10 分鐘真機診斷資料；不連接裝置
.\.venv\Scripts\python.exe scripts/inspect_athena_data.py `
  --input docs/diagnostics/athena-timeline/20260917T000001Z/raw-board-data.npz `
  --output docs/diagnostics/athena-viewer/example

# 以同一份 Preset 0 EEG 產生 PSD 與頻帶功率
.\.venv\Scripts\python.exe scripts/analyze_eeg_bands.py `
  --input docs/diagnostics/athena-timeline/20260917T000001Z/raw-board-data.npz `
  --output docs/diagnostics/eeg-bands/example

# 真機短時 Viewer；中文路徑 BrainFlow DLL 問題時走既有 ASCII 暫存工具
.\.venv\Scripts\python.exe scripts/diagnose_ascii_path.py `
  --viewer --duration 20 --interval 1 --output docs/diagnostics/athena-viewer/live
```

`eeg-raw.png` 的 X 軸是單一 EEG Preset 的 sample-relative 秒數，Y 軸是 µV 波形；可看出
接觸、雜訊和變化，不能診斷腦部狀態。`motion-raw.png` 的兩列圖分別是三軸加速度與旋轉的
比例換算值；可比較靜止、轉頭、點頭的變化，不能精確對齊 EEG。`optical-raw.png` 的每格是
一個未命名 Optical row；可看是否有變化或飽和，不能解釋血氧或 HbO/HbR。`eeg-psd.png` 的
X 軸是頻率、Y 軸是 µV²/Hz，色塊是積分區間；它只描述該段 Raw EEG 的頻率分布。

## 來源

- [BrainFlow Athena 支援與 Preset 說明](https://brainflow.readthedocs.io/en/stable/SupportedBoards.html)
- [BrainFlow Data Format：單位、Timestamp 與 Preset](https://brainflow.readthedocs.io/en/stable/DataFormatDesc.html)
- [BrainFlow 5.22.2 Athena parser source](https://github.com/brainflow-dev/brainflow/blob/5.22.2/src/board_controller/muse/muse_athena.cpp)
- [BrainFlow 5.22.2 Athena scale constants](https://github.com/brainflow-dev/brainflow/blob/5.22.2/src/board_controller/muse/inc/muse_athena_constants.h)
- [Muse Athena 官方硬體介紹](https://choosemuse.com/blogs/news/athena-vs-muse-s-g2-the-biggest-brain-tech-upgrade-yet)
- [EEG 頻帶邊界會因研究而異的實例](https://pmc.ncbi.nlm.nih.gov/articles/PMC12436436/)
