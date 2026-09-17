# Phase 0–2 範圍與後續分析

裝置已確認為 Muse S Athena，預設使用 `BoardIds.MUSE_S_ATHENA_BOARD`。
本文件保留原階段設計；本輪只改善 Phase 2，不開始正式儲存。

## 現有責任分工

1. Phase 0：src 套件結構、BrainFlow／NumPy、README、環境驗證。
2. Phase 1：device.py 管理 prepare／start／stop／release，保留錯誤與所有權保護。
   使用者已提供真機兩次成功紀錄；不再以裝置是否能被找到為既有阻礙。
3. Phase 2：prototype.py 依各 Preset 官方 descriptor 定期取出 Raw Chunk，
   保留累計統計；cli.py 負責繁體中文資訊。獨立診斷只用於有限 60 秒稽核。

依官方 API 取得每個 Preset 的 sampling rate 與 Channel index。
Athena 的 Optical 不改名為 PPG；電極名稱只採 descriptor，不猜測額外 EEG values。
不同取樣率資料不按 Sample index 對齊。

[BrainFlow 官方資料格式](https://brainflow.readthedocs.io/en/stable/DataFormatDesc.html#brainflow-presets)
[BrainFlow 官方 Athena 說明](https://brainflow.readthedocs.io/en/stable/SupportedBoards.html#muses-athena)

## 尚未實作的後續設計

正式 mapping、持久化 recorder、storage 與離線完整性驗證仍留待後續。
Raw Data 不應被分析流程覆寫；不加入 filtering、MNE、YASA 或睡眠分類。

| 格式 | 精度與資料量 | 讀寫特性 | 崩潰復原／可讀性 |
|---|---|---|---|
| CSV | 保留浮點精度需明確格式，資料量通常較大 | 文字解析成本較高 | 人可閱讀；尾端半行需處理 |
| NumPy NPZ | 保留數值 dtype，可選壓縮 | 適合陣列，壓縮需 CPU | ZIP 需完成封裝；應分成獨立 Chunk，不適合整夜單檔 |
| Parquet | 型別欄位與壓縮 | 欄位讀取方便，但需額外引擎 | Footer 與獨立檔案邊界影響復原；不是文字格式 |

原提案採每個 Preset 的獨立未壓縮 NPZ Chunk，先暫存、flush／fsync，
再原子完成，避免覆寫成功檔案；配合 metadata、雜湊與序號復原。
此處僅為設計比較，尚未測試效能或建立任何正式 storage。
未來轉換須正確處理單位、Channel、Timestamp，而不是只把陣列交給分析套件。

