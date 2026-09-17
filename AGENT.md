# AGENT.md

你是一位資深 Python Engineer、Biomedical Signal Processing Engineer 與 EEG Data Acquisition Engineer。
我要建立一個以 Muse S 為感測裝置的開源／免費 Python 專題。
此階段的目標不是睡眠分析，而是先建立一套穩定、可維護、可驗證的：
Muse S → BrainFlow → Python → Raw Sensor Data → Persistent Storage
資料擷取 pipeline。
請先仔細分析需求，再依照 Phase 逐步實作。
不要一次跳到 MNE、YASA、Sleep Staging、Wake/N1/N2/N3/REM 或任何睡眠演算法。
建立一個 Python 專案，可以：

1. 在 Windows 上透過 Bluetooth 與 Muse S 建立連線。
2. 使用 BrainFlow 接收 Muse S 的 sensor data。
3. 正確辨識 BrainFlow 提供的各種 channel。
4. 持續進行長時間資料擷取。
5. 將 raw data 可靠儲存至本機。
6. 保存足夠的 metadata，使資料未來可以重新分析。
7. 驗證錄製資料是否完整、是否有掉資料或異常。
8. 為未來 MNE / YASA 睡眠分析保留良好的架構。
   目前優先考慮免費、開源方案。
   主要環境：

- OS: Windows
- Language: Python
- Device: Muse S
- Device communication: Bluetooth Low Energy
- Data acquisition library: BrainFlow
  目前核心 dependencies 預計：

```text
brainflow
numpy
pandas
```

如確實需要其他套件，請先說明用途，不要無必要增加依賴。
目前 不要加入 MNE / YASA 的實作。
整體資料流應維持：

```text
Muse S
    ↓
Bluetooth LE
    ↓
BrainFlow
    ↓
Raw Board Data
    ↓
Channel Mapping
    ↓
Recorder
    ↓
Raw Session Storage
    ↓
Integrity Validation
```

請保持 acquisition、storage、validation 職責分離。
不要把全部功能塞進一支巨大 Python script。
程式碼需兼顧：

- 清楚
- 簡潔
- 可讀性
- 可維護性
- 可測試性
- 可擴充性
- 原子性
- 明確錯誤處理
  避免 premature abstraction，也不要為了「架構」建立大量無意義 wrapper。
  建立最小但合理的 Python project。
  建議結構可參考：

```text
muse-sleep/
├── src/
│   └── muse_sleep/
│       ├── __init__.py
│       ├── device.py
│       ├── channels.py
│       ├── recorder.py
│       ├── storage.py
│       └── validation.py
│
├── scripts/
│   ├── test_connection.py
│   ├── record.py
│   └── validate_recording.py
│
├── data/
│   └── raw/
│
├── tests/
├── requirements.txt
├── .gitignore
└── README.md
```

如果你認為有更簡潔合理的結構，可以調整，但需說明原因。
完成：

- Python environment assumptions
- dependencies
- .gitignore
- README 最基本啟動方式
- BrainFlow import verification
  Acceptance Criteria：
- 專案可正常執行。
- BrainFlow 可成功 import。
- 不包含 sleep staging 相關功能。
  建立 Muse S device connection layer。
  需求：
- 使用 BrainFlow 官方 API。
- 使用正確的 Muse S Board ID。
- 不要自己重新實作 Bluetooth protocol。
- 支援：
  - prepare session
  - start stream
  - stop stream
  - release session
- 無論程式正常結束或 exception，都必須正確 release device。
- Ctrl+C 必須能安全結束。
- 提供清楚錯誤訊息，例如：
  - 找不到裝置
  - Bluetooth 不可用
  - device busy
  - connection failed
    不要 silent failure。
    Acceptance Criteria：
- Muse S 開機後，程式可以成功建立 session。
- 可以開始與停止 stream。
- 程式結束後裝置不會持續被占用。
- 再次執行可以重新連線。
  建立最小資料擷取 prototype。
  需求：
- 從 BrainFlow 取得 board data。
- 不要假設 array row index。
- 透過 BrainFlow metadata API 取得：
  - sampling rate
  - timestamp channel
  - EEG channels
  - accelerometer channels
  - gyroscope channels
  - PPG channels
  - 其他實際支援 channels
- Muse S 若某些 channel 不存在，不應造成 crash。
  執行約 60 秒測試錄製。
  顯示：

```text
Board ID
Sampling Rate
Available EEG Channels
Available PPG Channels
Available Accelerometer Channels
Available Gyroscope Channels
Samples Received
Recording Duration
```

Acceptance Criteria：

- 可以連續取得至少 60 秒資料。
- sample 數量與 sampling rate 合理。
- EEG data 不是全部為：
  - zero
  - NaN
  - constant flatline
- timestamp 可被正確取得。
  建立統一 Channel Mapping。
  禁止：

```python
tp9 = data[1]
af7 = data[2]
```

這種 magic index 寫法。
所有 channel index 必須透過 BrainFlow API 或單一 mapping layer 取得。
建立類似：

```text
BoardMetadata
├── board_id
├── sampling_rate
├── timestamp_channel
├── eeg_channels
├── ppg_channels
├── accelerometer_channels
├── gyroscope_channels
└── other_channels
```

如果 BrainFlow 無法可靠提供 Muse electrode semantic name，例如 TP9 / AF7 / AF8 / TP10，請：

1. 明確說明。
2. 不要猜。
3. 使用 BrainFlow channel index 作為 canonical source。
4. 若需要額外 mapping，集中放在單一位置並附來源說明。
   Acceptance Criteria：

- acquisition code 不存在 magic channel index。-所有 downstream code 使用相同 metadata。
  建立正式 recorder。
  需求：

```bash
python scripts/record.py
```

開始錄製。
支援：

- start session
- continuous data acquisition
- Ctrl+C stop
- graceful shutdown
- unexpected exception cleanup
- connection interruption handling
- recording start timestamp
- recording end timestamp
- duration
- sample count
  非常重要：
  不要：

```text
錄 8 小時
→ 全部存在 RAM
→ 最後才寫檔
```

請使用合理的 chunk / buffered persistence strategy。
例如：

```text
Muse
↓
BrainFlow Buffer
↓
每 N 秒取得一個 chunk
↓
持續寫入 storage
```

N 秒應有合理預設值並可設定。
Acceptance Criteria：

- 可以長時間運作。
- 記憶體使用不應隨錄製時間無限制成長。
- Ctrl+C 後資料仍完整保存。
- Exception 發生時仍盡可能保存已錄製資料。
  Raw Data 是本專案最重要的資料。
  原則：
  Raw data must be immutable.
  一旦成功保存，就不應由 analysis pipeline 修改。
  建立每次 recording session：

```text
data/
└── raw/
    └── YYYY-MM-DD_HHMMSS/
        ├── signals.*
        └── metadata.json
```

請評估適合 raw recording 的資料格式。
不要因為「CSV 最簡單」就直接決定所有資料只存 CSV。
請比較：

- CSV
- NumPy NPZ
- Parquet
  考量：
- 長時間 EEG 資料量
- 精度
- 寫入速度
- 讀取速度
- crash recovery
- human readability
- 未來 MNE conversion
  選擇一個 canonical raw format。
  可以額外提供：

```text
preview.csv
```

供人工查看少量資料。
metadata.json 至少包含：

```text
session_id
device
board_id
recording_start
recording_end
duration_seconds
sampling_rate
sample_count

timestamp_channel

EEG channel indices
PPG channel indices
accelerometer channel indices
gyroscope channel indices

BrainFlow version
Python version
OS information

recording configuration
```

如果能合理取得 device identifier，也可加入，但避免儲存不必要的敏感資訊。
Acceptance Criteria：

- Python 重啟後可完整讀回 session。
- 每個 channel 與 metadata 可重新對應。
- 不依賴 recorder runtime state 才能理解資料。
  建立：

```bash
python scripts/validate_recording.py <session>
```

檢查至少：

- metadata exists
- data file exists
- readable
- sample count
- duration
- expected sampling rate
- NaN
- duplicated timestamp
- backwards timestamp
- large gaps
- expected sampling interval
  每個 EEG channel 檢查：
- NaN
- Inf
- all zero
- constant / flatline
- obvious missing region
  比較：

```text
expected_samples
≈
duration × sampling_rate
```

允許合理 tolerance。
產生結果：

```text
Recording Validation

Status: PASS / WARNING / FAIL

Duration:
Samples:
Sampling Rate:

Timestamp:
EEG:
PPG:
Accelerometer:

Warnings:
- ...

Errors:
- ...
```

不要因為一個 warning 就直接 throw exception。
區分：

- PASS
- WARNING
- FAIL
  Acceptance Criteria：
- 一個合法 session 可以驗證。
- 人為破壞資料後 validation 可以偵測異常。
  請使用 Python logging，不要到處散落：

```python
print(...)
```

CLI 最終摘要可以使用 print，但 runtime diagnostics 使用 logging。
Log 至少區分：

```text
INFO
WARNING
ERROR
```

請處理：

- BrainFlow exceptions
- connection failure
- stream failure
- file write failure
- malformed metadata
- invalid session
- Ctrl+C
  不要：

```python
except Exception:
    pass
```

也不要吞掉 exception。
至少為不需要真實 Muse S 的邏輯建立 automated tests：

- channel metadata mapping
- storage write/read
- metadata serialization
- validation
- corrupted session detection
  硬體 integration test 可另外標記，不要求一般 tests 必須有 Muse S 才能通過。
  目前 Phase 0–6：
  不要實作：
- MNE processing
- filtering
- EEG preprocessing
- YASA
- sleep staging
- sleep score
- REM detection
- N1 / N2 / N3 classification
- hypnogram
- AI/ML training
- dashboard
- web frontend
  這些全部屬於後續 Phase。
  目前唯一目的：
  Reliable Muse S raw data acquisition and storage.
  請不要直接一次完成所有 Phase。
  先：

1. Audit technical feasibility。
2. 確認 BrainFlow Muse S API。
3. 列出預計修改／新增檔案。
4. 完成 Phase 0。
5. 驗證。
6. 完成 Phase 1。
7. 驗證。
8. 依序往下進行。
   每個 Phase 完成後提供：

```text
Phase X Result

Implemented:
- ...

Files:
- ...

Verification:
- ...

Known limitations:
- ...

Next Phase:
- ...
```

不得用「應該可以」、「理論上完成」取代 verification。
Phase 0–6 最終只有在以下條件成立時才能標記 COMPLETE：

```text
Muse S
→ BrainFlow connection
→ continuous sensor acquisition
→ correct metadata/channel mapping
→ bounded-memory recording
→ persistent raw session
→ reloadable data
→ integrity validation
```

並且：

- 沒有 sleep analysis code。
- 沒有 magic channel indices。
- raw data 不會被 preprocessing 修改。
- device connection 一定能正確 cleanup。
- recording 不會因時間增加而無限制吃 RAM。
- 已保存的 session 可以獨立重新載入。
- validation 可以辨識基本 corruption。
- README 有實際操作方式。
  如果任何一項未完成，請標記 PARTIAL，而不是宣稱 COMPLETE。
  本輪只實作並驗證 Phase 0～Phase 2，Phase 3 之後只分析、不修改。
