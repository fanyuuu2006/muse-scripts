# Phase 2 Result — 2026-09-15

## 真機驗證環境

- Windows 11 64-bit
- Python 3.12.10
- BrainFlow Python/native 5.22.2
- NumPy 2.5.3
- Muse S Athena，Board ID 67
- Windows 配對狀態：`Paired=False`
- Raw Data 永久儲存：否

真機測試透過 ASCII 暫存套件路徑執行既有 `scripts/acquire.py`，以避開專案中文路徑造成的 BrainFlow 原生 DLL 載入問題。套件版本與 DLL 不變。

## Phase 1 Result

**PASS**。移除既有 Windows 配對後，Athena 已連續三次完成：

`prepare_session → start_stream → 取得實際 Samples → stop_stream → release_session`

每次 release 後皆可重新連線。完整 A/B、C/D 證據與限制見 [athena-connection-root-cause.md](athena-connection-root-cause.md)。

## Phase 2 真機 60 秒 acquisition

執行命令：

```powershell
.\.venv\Scripts\python.exe scripts/diagnose_ascii_path.py --acquire-only
```

實際執行時間：60.015 秒。

| Preset | 名稱 | 取樣率 | 收到 Samples | 預期 Samples | 資料量比例 | Timestamp 結果 | Channel 基本結果 | 狀態 |
|---|---|---:|---:|---:|---:|---|---|---|
| 0 | MuseAthena | 256 Hz | 15,584 | 約 15,364 | 101.433% | 非有限 0、重複 5,901、倒退 0、異常 Gap 1,151 | EEG 4 個 Channel 均 finite、非全零、有變化 | WARNING |
| 1 | MuseAthenaAux | 52 Hz | 3,225 | 約 3,121 | 103.340% | 非有限 0、重複 0、倒退 34、異常 Gap 14 | Accelerometer 3 個與 Gyroscope 3 個 Channel 均 finite、有變化 | FAIL |
| 2 | MuseAthenaAnc | 64 Hz | 3,893 | 約 3,841 | 101.355% | 非有限 0、重複 500、倒退 0、異常 Gap 28 | Optical 16 個 Channel 與 Battery Channel 均 finite、有變化 | WARNING |

Preset 2 的 16 個 Channel 僅依 runtime descriptor 稱為 Optical；未猜測其生理語意。Battery Channel 的單位也未判定。各 Preset 均依自身 Timestamp 與取樣率處理，沒有使用一對一 Sample index 對齊。

## 判定

**PARTIAL**。

真機連線、Stream、三個 Preset 的資料取得、runtime descriptor、基本 finite／非零／變化檢查皆已完成；但目前真機 Timestamp 驗證明確發現 Preset 1 有 34 次倒退，Preset 0、2 有重複與異常 Gap。這些是量測結果，尚未修改 Timestamp validation rule、門檻或 acquisition logic，因此不能將 Phase 2 標示為 COMPLETE。

完整主控台輸出保留於原本機工作區的 `docs/diagnostics/athena-60s-unpaired.txt`。

## 自動化驗證

```text
.\.venv\Scripts\python.exe -m pip check
PASS — No broken requirements found.

.\.venv\Scripts\python.exe -m unittest discover -s tests -v
PASS — 26 tests passed.

.\.venv\Scripts\python.exe -m compileall -q src scripts tests
PASS
```

測試包含未取得 Session ownership 的 wrapper 被回收時，不得釋放第一個 wrapper 所擁有原生 Session 的回歸檢查。

## 尚知限制

- 10 分鐘 canonical timeline 首輪顯示 Preset 1 相對 Preset 0 約 −19,652 ppm，Preset 2 約 −2,807 ppm；不能宣稱跨 Preset 長時間同步。詳見 [canonical-timeline-validation.md](canonical-timeline-validation.md)。
- Timestamp 的真機行為尚未完成統計與語意校正，不能用目前結果宣稱資料完整性已驗證。
- 目前不儲存 Raw Data；Storage 屬於後續 Phase。
- 專案中文路徑下，BrainFlow 原生 DLL 載入仍需透過 ASCII 暫存診斷啟動器處理。
- 未實作 MNE、YASA、EEG filtering、睡眠分期或任何睡眠分析。
