# Muse Sleep

使用 Python 直接連接 Muse S Athena，即時查看 EEG／Motion／Optical 資料，並保存不可修改的 Raw Data，供後續睡眠分析使用。

## Quick Start

### 1. 啟動 Athena

- 開啟 Windows Bluetooth。
- 開啟 Muse S Athena，且不要接充電線。
- 完全關閉 Muse App 與其他可能占用裝置的程式。
- 維持 Windows 的 Athena `Paired=False`；目前這是已驗證可連線的狀態，不需要重新配對。

### 2. 即時查看並錄製

```powershell
.\.venv\Scripts\python.exe scripts/live_athena.py
```

這會開啟 Live Monitor，顯示最近 10 秒 Raw EEG、Motion 與 Optical 接收狀態。這是 Live-only 模式，不建立 Raw Data Session，關閉視窗或 Ctrl+C 都會停止 acquisition 並釋放 Athena。

### 3. 錄製 30 秒 Demo

```powershell
.\.venv\Scripts\python.exe scripts/live_athena.py --record --duration 30
```

30 秒後會完成最後 Buffer drain、finalize Session、釋放 Athena，並自動顯示 `Storage Integrity：PASS` 或實際錯誤。

### 想邊看邊錄

```powershell
.\.venv\Scripts\python.exe scripts/live_athena.py --record
```

只有 `--record` 會建立 Canonical Raw Session。只想錄資料、不開 Live Monitor 時，使用 `record_athena.py`。

### 4. 查看已錄製資料

錄製結束後，console 會印出 Session 路徑。驗證它：

```powershell
.\.venv\Scripts\python.exe scripts/validate_session.py data/sessions/<session-id>
```

### 5. 查看 MNE EEG 資訊

```powershell
.\.venv\Scripts\python.exe scripts/inspect_mne_session.py data/sessions/<session-id>
```

此命令只建立 MNE `RawArray` 摘要；不進行 filtering、重採樣、artifact removal 或睡眠分期。

## Advanced Usage

`live_athena.py` 的預設值已適合正常使用與教授 Demo。通常不需要調整下列參數。

| 參數 | 預設值 | 白話用途 | 一般使用者是否需要修改 |
|---|---:|---|---|
| `--duration` | 持續至 Ctrl+C | 指定錄製秒數，例如 `30` | Demo 時可用 |
| `--record` | 關閉 | 同時建立 Canonical Raw Session | 想保存資料時使用 |
| `--live-window` | 10 秒 | Live Monitor 顯示最近多久的資料 | 通常不需要 |
| `--drain-interval` | 1 秒 | Recorder 從 BrainFlow Buffer 取資料的週期 | 不需要；進階調校才用 |
| `--progress-interval` | 30 秒 | console 顯示錄製進度的週期 | 通常不需要 |
| `--output` | 自動 Session ID | 指定輸出資料夾 | 想指定資料夾名稱時使用 |
| `--debug` | 關閉 | 顯示 application 與 BrainFlow 原生日誌 | 只有故障排除時使用 |

一般入口會自動重用 Windows 中文專案路徑所需的 ASCII BrainFlow workaround；使用者不需要直接執行診斷腳本，也不需要知道 Buffer、Preset 或 storage implementation 細節。

## 我應該使用哪個腳本？

| 腳本 | 使用時機 |
|---|---|
| `live_athena.py` | 平常即時查看；加 `--record` 才同時保存 Athena Raw Data。 |
| `validate_session.py` | 檢查 Canonical Raw Session 的檔案、chunk、checksum 與 metadata。 |
| `inspect_mne_session.py` | 查看 Canonical Session 轉成 MNE EEG 後的通道、取樣率與單位。 |
| `diagnose_eeg_quality.py` | 受控 EEG 品質實驗；不是日常錄製入口。 |
| `diagnose_ascii_path.py` | 底層 Windows／BrainFlow 診斷工具；一般使用者不要直接執行。 |
| 其他 `diagnose_*` | 開發、時間軸或連線故障排除用途。 |

## 目前做到哪裡

| 項目 | 狀態 |
|---|---|
| Connection | PASS |
| Live Raw Data | PASS |
| Raw Recording | PASS |
| Storage Validation | PASS |
| EEG Quality Validation | PASS |
| MNE Integration | PASS |
| MNE Preprocessing | NEXT |
| YASA Sleep Staging | TODO |
| Sleep Statistics | TODO |
| Visualization / Report | TODO |

**Canonical Timeline：PARTIAL。** 這不代表 acquisition 失敗。三個 Preset 的 Raw Data 均已保存，但 BrainFlow Raw Timestamp 不是已驗證的 device sample clock，因此目前不能主張 Preset 0 EEG、Preset 1 Motion 與 Preset 2 Optical 已 sample-level 精確同步。

## 安裝與環境

已驗證環境：Windows 11 x64、Python 3.12.10、BrainFlow 5.22.2、NumPy、matplotlib、MNE。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

## 詳細文件

- [Canonical Raw Session Format](docs/raw-session-format.md)：lossless NPY chunks、checksum、recovery 與 reload。
- [MNE Integration](docs/mne-integration.md)：Preset 0 EEG 的 µV→V 轉換、montage 與時間軸限制。
- [Athena Data Guide](docs/athena-data-guide.md)：三個 Preset、資料欄位與已知限制。
- `docs/diagnostics/`：BrainFlow／Athena 連線、Timestamp、timeline 與 EEG 品質診斷證據。

Canonical Raw Session 是 immutable source of truth。Live Monitor 與 MNE `RawArray` 都是衍生表示，不能改寫 Raw Data。

## 開發驗證

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q src scripts tests
.\.venv\Scripts\python.exe -m pip check
```

本專案目前不包含 MNE preprocessing、YASA、Sleep Staging、Wake/N1/N2/N3/REM 判定、睡眠分數或 Optical 生理意義推論。
