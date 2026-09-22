# Canonical Raw Session 到 MNE RawArray

本文件說明 Phase 8 的最小 MNE 整合。它只建立可供後續處理使用的 EEG 資料表示；不做 filtering、notch filter、re-reference、resampling、ICA、artifact removal 或 sleep staging。

```text
Canonical Raw Session（不可修改的來源）
        ↓ RawSession
Preset 0 的已知 EEG rows
        ↓ 複製並轉換單位
MNE RawArray（衍生表示）
```

## 資料選擇

轉換器使用 Session 中 Preset 0 的 runtime descriptor，而不是固定 row index。只有 descriptor 同時提供的 `eeg_channels` 與 `eeg_names` 會進入 MNE。現有 Muse S Athena Session 的已知通道為 TP9、AF7、AF8、TP10，通道 type 均為 `eeg`。

`other_channels` 不會轉入 MNE。雖然這些 Raw rows 仍完整保存在 Canonical Raw Session，但目前沒有足以確認其電極語意的資料，不能命名成已知電極。

## 單位與不變性

BrainFlow Athena EEG 的 Canonical Raw 值單位為 µV。MNE EEG 資料使用 V，因此建立衍生資料時採用：

```text
MNE EEG（V）= BrainFlow EEG（µV）× 1e-6
```

轉換器先建立新的 NumPy matrix，絕不寫回 Canonical Raw Session。因此 package counter、BrainFlow Raw Timestamp、marker、未知 rows、EEG values、dtype 與 Sample order 仍保留在原始 Session 中。

## 取樣率、montage 與時間軸

`sfreq` 每次都由該 Session 的 runtime descriptor `sampling_rate` 讀取。對 Athena Preset 0 的目前 descriptor，此值為 256 Hz，但轉換器不將 256 寫死在程式中。

當 TP9、AF7、AF8、TP10 都可在 MNE 的 `colin27_1020` 標準 montage 找到時，轉換器會設定它。這些是 MNE 的標準參考座標，並非 Muse 實測的感測器座標。

MNE 的 `t = 0` 是載入之 Preset 0 第一個 Sample；其時間軸定義為 `sample_index / sampling_rate`，僅用於此 MNE representation 的 sample-relative time。Canonical Timeline 目前仍為 PARTIAL：BrainFlow Raw Timestamp 不會成為 MNE sample clock，且本工具不主張與 Preset 1 或 Preset 2 有 sample-level 精確同步。

## 使用方式

```powershell
.\.venv\Scripts\python.exe scripts/inspect_mne_session.py data/sessions/athena-live-smoke
```

此命令只輸出轉換摘要，不會開圖、不會改寫資料，也不會進行 EEG 品質或生理意義判讀。
