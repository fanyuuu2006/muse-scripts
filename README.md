# Muse Data Recorder

Muse Data Recorder 可在 **Windows** 上查看與錄製 **Muse S Athena** 的原始感測器資料。

- 即時查看四路 EEG、加速度與陀螺儀波形，以及光學資料的接收狀態與可取得的電量。
- 開始、暫停、繼續及結束錄製，可加入自訂事件標記。
- 錄製時持續保存原始資料，支援找回尚未正式保存或中斷的錄製。

![Muse Data Recorder 在 Windows 開啟時的畫面，尚未連線](docs/recorder-windows.png)

## 第一次使用

1. **安裝 Python。** 下載 **Python 3.12.10 的 Windows installer (64-bit)**。保留安裝選項中的 **tcl/tk and IDLE** 和 **Python Launcher**（提供 `py` 指令）。[Python 官方下載](https://www.python.org/downloads/release/python-31210/)
2. **取得程式。** 用有權限的 GitHub 帳號開啟本專案，選擇 `main` 分支。
   - **下載原始碼。** 點 **Code → Download ZIP**，下載後在可寫入的位置完整解壓縮。
   - **使用 Git。** 先安裝 Git for Windows，再在希望放置專案的位置開啟 PowerShell 並執行下列指令。[Git 官方下載](https://git-scm.com/install/windows)

     ~~~powershell
     git clone --branch main https://github.com/fanyuuu2006/muse-scripts.git
     cd muse-scripts
     ~~~

3. **啟動工具。** 在檔案總管開啟專案資料夾，雙擊 **Start Muse Data Recorder.cmd**。首次啟動需要網路，命令視窗會安裝錄製所需套件，完成後自動開啟主視窗。
4. **確認已開啟。** 看到 **Muse Data Recorder** 主視窗，右上角顯示「未連線」，就可以進行下一步。日後用同一個檔案啟動即可，錄製時可離線使用。

## 連線 Muse

1. 充電後拔下充電線，按一下頭帶主機充電孔旁的電源鍵，將頭帶靠近電腦。在 Windows「設定」搜尋「藍牙」並打開藍牙開關。[Muse S Athena 開機說明](https://choosemuse.com/blogs/news/muse-s-athena-starter-guide)
2. 完全關閉手機上的 Muse App，讓頭帶可供電腦連線。**Windows 無須先配對**，直接在錄製器按「連線」。曾在 Windows 配對且連線失敗時，可移除該頭帶的配對後從工具重試，這是本專案曾在實機上確認有效的處理方式。[既有實機連線紀錄](docs/athena-connection-root-cause.md)
3. 附近有多台頭帶時，可按「指定裝置…」，輸入要連線的藍牙廣播名稱。留空時會自動搜尋附近的 Athena。
4. 右上角顯示「已連線，接收中」且即時區的 EEG 顯示「接收中」時，即可開始錄製。可一併查看動作和光學的接收狀態。

## 錄製與保存

1. 雙擊啟動工具，按「連線」，等即時區出現訊號。
2. 按「開始錄製」，確認左側顯示「錄製中」。如需填名稱、代號、標籤或備註，可在開始前開啟「錄製資訊（選填）…」。錄製資訊與事件標記都可略過。
3. 如需暫停，按「暫停」。畫面仍會更新，暫停期間的訊號不會納入錄製。準備好時按「繼續」，接續資料會另開區段。若要記下當下發生的事，可展開「顯示事件標記（選用）」，填名稱後按「加入標記」。
4. 按「結束」，確認狀態為「待保存」。可按「摘要…」查看錄製時間和各類資料的筆數。
5. 如要存到別處，先按「選擇資料夾」。按「保存資料」，確認這筆錄製的資料夾名稱，再按「開啟位置」查看結果。

### 錄製資料放在哪裡

- 預設保存到專案資料夾下的 `data/sessions/`。錄製中會持續寫入同位置下的 `.muse-pending/`。「選擇資料夾」設定的是最後保存的位置。
- 上次忘了保存或程式中斷時，用原本的程式資料夾重開工具，按「找回暫存」，選擇要保留的錄製，再按「保存這筆」。異常中斷時，最後一小段尚未完成寫入的資料可能缺失。
- 要把錄製交給其他人，請傳送該筆錄製的**整個資料夾**。其中包含原始資料、事件紀錄與讀回時使用的分塊資訊。單獨移走、改名或刪除其中檔案，可能使資料無法完整讀回或核對。請將錄製與受試者資訊保存在有存取限制的位置。
- 長時間錄製前先為頭帶充電，電腦接電並保持開蓋。程式錄製時會請 Windows 避免閒置睡眠，手動睡眠、合蓋、系統更新或關機仍可能中斷。估計八小時原始資料約 1.1 GB，建議開始前在暫存磁碟與最終保存磁碟各確認至少 2 GB 可用空間。

## 更新與問題排除

更新前先結束錄製並保存，關閉工具後再換版。

- **用 Git 取得程式。** 在原本的專案資料夾執行 `git pull --ff-only`。`data/` 是本機資料夾，更新時會保留。如果舊 clone 有要保留的 `docs/diagnostics/` 診斷檔，先備份到受控位置，這些舊追蹤檔會從新版移除。
- **用 Download ZIP 取得程式。** 重新下載 `main` 並解壓到新資料夾。保留舊版資料夾與其中的 `data/`。若想由新版查看原位置的錄製或找回暫存，可把舊的整個 `data/` 複製進尚未開始錄製的新資料夾。另選位置保存的錄製可繼續保留於原位。

| 遇到的情況 | 可以先做什麼 |
| --- | --- |
| 雙擊後還沒開啟主視窗 | 首次安裝時等命令視窗完成。若顯示 Python 或 Tcl/Tk 錯誤，確認已安裝 64 位元 Python 3.12、Tcl/Tk 和 Python Launcher。 |
| 命令視窗提示需要 ASCII 路徑 | 程式資料夾可以用中文，套件環境需要純 ASCII 路徑。預設位於 `%LOCALAPPDATA%\muse-data-recorder\py312-bf523`。可在 Windows「編輯帳戶的環境變數」新增使用者變數 `MUSE_RECORDER_VENV`，指向一個可寫入、只含英數等 ASCII 字元的路徑，再重新開啟啟動器。 |
| 找不到頭帶或連線失敗 | 確認頭帶已開機且靠近電腦、Windows 藍牙已開啟、手機 Muse App 已完全關閉，再重試。若曾在 Windows 配對，依上方連線步驟處理。 |
| 已連線，但「開始錄製」無法按 | 等候 EEG 顯示「接收中」。若持續等不到資料，可按「中斷連線」再按「連線」。 |
| 保存失敗 | 檢查目標資料夾權限、可用空間與是否已存在同名資料夾。可改選其他位置或名稱，從工具重新保存暫存。 |

## 實機驗收

交付前已完成無裝置啟動、約 15 分鐘正常速度回放、8 小時**等效資料量**的寫入與讀回比對，以及模擬停流、寫入失敗和暫存找回。實際頭帶的連線、訊號與長時間錄製仍需在使用的電腦上驗收。

1. 先錄 5～10 分鐘，確認 EEG、動作和光學接收，試做事件標記、暫停、繼續、保存與開啟位置。
2. 另開一筆短錄製，關閉頭帶，確認中斷提示、當時已保存的資料，以及頭帶重新開機後可連線。
3. 正式長程錄製前，做一次接近實驗時長的試錄，確認電量、電腦電源狀態、資料缺口和保存結果。

<details>
<summary>開發用回放、模擬、CLI 與資料格式</summary>

先用 Windows 啟動器完成安裝，再在專案根目錄開啟 PowerShell。回放接受已結束的短段 Athena 錄製，原始矩陣上限為 128 MiB。視窗會標示「回放測試」，輸出獨立存於 `data/replay-sessions/`，並同時記錄來源量測時間與本次回放時間。

~~~powershell
$recorderEnv = if ($env:MUSE_RECORDER_VENV) { $env:MUSE_RECORDER_VENV } else { Join-Path $env:LOCALAPPDATA 'muse-data-recorder\py312-bf523' }
$recorderPython = Join-Path $recorderEnv 'Scripts\python.exe'
& $recorderPython -B .\main.py --replay '<Athena Session 資料夾>'
~~~

可用下列指令驗證保存的資料、測試回放，或以 BrainFlow Synthetic Board 產生短段模擬資料。Synthetic Board 使用自己的通道描述。

~~~powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
& $recorderPython -B .\scripts\validate_session.py '<Session 資料夾>'
& $recorderPython -B -m unittest discover -s tests -p 'test_session_replay.py'
$syntheticSession = "data/replay-sessions/synthetic-$([guid]::NewGuid())"
& $recorderPython -B .\scripts\record_athena.py --synthetic --duration 5 --output $syntheticSession
~~~

GUI 入口在 `main.py`，錄製核心在 `src/muse_sleep/`，歷史 CLI 與測試在 `scripts/`、`tests/`。技術格式、區段讀回與完整性驗證細節見 [Canonical Raw Session](docs/raw-session-format.md)。

</details>
