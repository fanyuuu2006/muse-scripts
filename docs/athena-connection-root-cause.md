# Athena control characteristic 根因調查

## 結論

**Phase 1 連線生命週期驗證：PASS。**

目前可重現的證據顯示，既有 Windows 配對／裝置關聯狀態參與了問題：在 `Paired=True` 時，Windows WinRT 的 Uncached GATT 探索回傳 `Unreachable`，BrainFlow 隨後無法找到 control characteristic，並回傳 `BOARD_NOT_READY_ERROR:7`。移除 `該 Athena 頭帶` 的 Windows 配對後，未重新配對、未重啟 Windows、Bluetooth 或 Athena，Uncached GATT 立即恢復 `Success`，BrainFlow 連續三次完成 `prepare_session → start_stream → 取得 Samples → stop_stream → release_session`。

這項介入同時影響配對、裝置關聯與系統 GATT cache 狀態，因此不能將最終根因過度宣稱為「GATT cache 損壞」。目前較精確的結論是：**既有 Windows 配對／裝置關聯狀態造成 Uncached GATT 探索不可達，進而使 BrainFlow characteristic discovery 失敗。**

Athena 維持 `Paired=False`；不需要重新配對才能由 BrainFlow 使用 BLE 連線。

## C/D 單一變因實驗

固定條件：Muse App 完全關閉、Athena 已開機且未接充電線、Windows Bluetooth 開啟、不手動連線、不重啟 Windows、不調整 timeout。

| 實驗 | 唯一介入 | 配對狀態 | Uncached GATT | BrainFlow 結果 |
|---|---|---|---|---|
| C | 保留既有 Windows 配對 | `True` | `Unreachable`，0 個 service | `prepare_session()` 失敗，`BOARD_NOT_READY_ERROR:7`，0 Samples |
| D | 在 Windows 移除 `該 Athena 頭帶` 配對 | `False` | `Success`，3 個 service | 三輪皆成功 start／Sample／stop／release |

D 的每輪取得實際 Samples：

| 輪次 | Preset 2 | Preset 1 | Preset 0 |
|---|---:|---:|---:|
| 1 | 27 | 33 | 170 |
| 2 | 27 | 33 | 170 |
| 3 | 27 | 30 | 168 |

每輪均已安全釋放 Session，後續輪次仍可重新連線；這也排除了目前 wrapper 的 cleanup／Session ownership 實作是此故障的必要條件。

## A/B 與 C/D 證據

- A/B 中唯一改變 Athena 關機再開機，Uncached GATT 與 BrainFlow 結果均未改變；單純 power cycle 不是有效修正。
- C 的 Cached GATT 可列出 3 個 service 與 Muse UUID，但 Uncached GATT 仍為 `Unreachable`。Cached 資訊不能證明當下可由裝置即時探索 characteristic。
- D 的 Uncached 與 Cached GATT 均可列出 Generic Attribute、Generic Access 與 Muse service；Muse service 下可列出 `273e0001`、`273e0013`、`273e0014`、`273e0015`。
- C 與 D 使用相同 Python 3.12.10、BrainFlow Python/native 5.22.2、NumPy 2.5.3、Board ID 67、timeout 15，以及相同 BrainFlow DLL 雜湊。
- 先前曾成功的兩輪連線之 Muse App 狀態與 Windows 配對狀態沒有可靠紀錄，均維持 **unknown**，不納入因果結論。

歷史診斷產物保留於原本機工作區。以下路徑供有權限的維護者對照。

- `docs/diagnostics/cd/C1-gatt.txt`、`C2-reconnect/`、`C3-gatt.txt`
- `docs/diagnostics/cd/D1-gatt.txt`、`D2-reconnect/`、`D3-gatt.txt`

## 為何會出現「Connected」但找不到 characteristic

BrainFlow 5.22.2 的 Athena backend 會先連線，再列出 service 與 characteristic，並尋找 control characteristic。Windows SimpleBLE backend 在建立 GATT 對應時使用 Uncached service／characteristic 探索；若該探索失敗，連線狀態仍可能顯示為 Connected，但 characteristic map 不完整，最後成為 `BOARD_NOT_READY_ERROR:7`。

這說明錯誤的傳播路徑，並不取代上面的系統狀態結論。

- [BrainFlow 5.22.2 Athena backend](https://github.com/brainflow-dev/brainflow/blob/5.22.2/src/board_controller/muse/muse_athena.cpp)
- [SimpleBLE Windows backend](https://github.com/brainflow-dev/brainflow/blob/5.22.2/third_party/SimpleBLE/simpleble/src/backends/windows/PeripheralWindows.cpp)
- [Microsoft：BluetoothCacheMode](https://learn.microsoft.com/en-us/uwp/api/windows.devices.bluetooth.bluetoothcachemode?view=winrt-28000)

## 處置與範圍

- 不修改 production connection logic。
- 不新增 retry、sleep、timeout 或硬編碼 characteristic 來掩蓋此問題。
- 目前維持 Athena 未配對；若未來再次出現相同現象，先執行 `scripts/diagnose_windows_gatt.ps1` 與 `scripts/diagnose_reconnect.py --ascii-package`，保留 Uncached/Cached 與原生 Log，再評估是否移除 Windows 配對。
- 下一步是 Phase 2 真機 60 秒 acquisition validation；不進入 Storage、MNE、YASA 或睡眠分析。
