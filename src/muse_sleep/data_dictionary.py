"""Muse S Athena runtime descriptor 的資料字典。

此模組只把 BrainFlow 已提供的欄位整理成可供人閱讀的說明；不改寫 Raw Data，
也不替 runtime descriptor 沒有定義的電極或 Optical 語意命名。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ChannelDefinition:
    """一個 Board row 的已知意義與限制。"""

    preset: int
    row: int
    brainflow_name: str
    chinese_name: str
    unit: str
    raw_or_derived: str
    confidence: str
    future_use: str

    def to_dict(self) -> dict[str, object]:
        """轉成可寫入 JSON 的資料，不改變欄位的原始數值。"""
        return asdict(self)


def _definition(
    preset: int, row: int, name: str, chinese_name: str, unit: str,
    raw_or_derived: str, confidence: str, future_use: str,
) -> ChannelDefinition:
    return ChannelDefinition(
        preset, row, name, chinese_name, unit, raw_or_derived, confidence, future_use
    )


def channel_definitions(preset: int, description: dict[str, object]) -> list[ChannelDefinition]:
    """依 runtime descriptor 產生完整 row 清單。

    row 編號始終由 descriptor 取得。對 descriptor 未提供語意的欄位，保留為未知，
    避免把臆測帶入後續分析。
    """
    rate = description.get("sampling_rate", "未知")
    rows: dict[int, ChannelDefinition] = {}
    package_row = description.get("package_num_channel")
    if isinstance(package_row, int):
        rows[package_row] = _definition(
            preset, package_row, "package_num_channel", "封包計數器", "協定計數值",
            "裝置封包中繼資料", "已確認", "檢查封包順序、遺失與 wrap-around。",
        )
    eeg_names = description.get("eeg_names", [])
    if isinstance(eeg_names, str):
        eeg_names = eeg_names.split(",")
    for row, name in zip(description.get("eeg_channels", []), eeg_names):
        rows[int(row)] = _definition(
            preset, int(row), "eeg_channels", f"EEG 電極 {name}", "µV",
            "感測訊號；BrainFlow 已套用比例換算", "已確認",
            "探索波形、頻譜與日後經驗證的 EEG 特徵。",
        )
    for row in description.get("other_channels", []):
        rows[int(row)] = _definition(
            preset, int(row), "other_channels", "額外 EEG 數值（電極語意未知）", "µV",
            "感測訊號；BrainFlow 已套用比例換算", "部分確認",
            "保留原始值；未確認電極位置前，不做位置特定 EEG 解讀。",
        )
    for axis, row in zip(("X", "Y", "Z"), description.get("accel_channels", [])):
        rows[int(row)] = _definition(
            preset, int(row), "accel_channels", f"Accelerometer {axis} 軸", "BrainFlow 比例換算值；物理單位尚未確認",
            "感測訊號；BrainFlow 已套用比例換算", "部分確認",
            "觀察頭部移動與動作偽影的可能來源。",
        )
    for axis, row in zip(("X", "Y", "Z"), description.get("gyro_channels", [])):
        rows[int(row)] = _definition(
            preset, int(row), "gyro_channels", f"Gyroscope {axis} 軸", "BrainFlow 比例換算值；物理單位尚未確認",
            "感測訊號；BrainFlow 已套用比例換算", "部分確認",
            "觀察旋轉動作與動作偽影的可能來源。",
        )
    for number, row in enumerate(description.get("optical_channels", []), start=1):
        rows[int(row)] = _definition(
            preset, int(row), "optical_channels", f"Optical Channel {number}", "原始光學數值（比例係數 1）",
            "原始光學感測數值", "部分確認",
            "檢視光學訊號品質；尚不能直接當作 HbO、HbR 或特定波長。",
        )
    battery_row = description.get("battery_channel")
    if isinstance(battery_row, int):
        rows[battery_row] = _definition(
            preset, battery_row, "battery_channel", "電池狀態", "%（BrainFlow Athena source 的比例係數為 1/512）",
            "裝置狀態；BrainFlow 已套用比例換算", "已確認比例，未驗證絕對準確度",
            "記錄錄製期間的裝置狀態，不用來判斷感測品質。",
        )
    timestamp_row = description.get("timestamp_channel")
    if isinstance(timestamp_row, int):
        rows[timestamp_row] = _definition(
            preset, timestamp_row, "timestamp_channel", "BrainFlow Timestamp", "Unix 秒",
            "主機端接收時間與插值產物", "已確認",
            "保留 provenance/debug；不可當作 Muse 精確採樣時鐘。",
        )
    marker_row = description.get("marker_channel")
    if isinstance(marker_row, int):
        rows[marker_row] = _definition(
            preset, marker_row, "marker_channel", "BrainFlow Marker", "應用程式 marker 值",
            "應用程式中繼資料", "已確認",
            "日後由 insert_marker 寫入事件；未寫入時通常為零。",
        )
    for row in range(int(description["num_rows"])):
        rows.setdefault(row, _definition(
            preset, row, "unknown", "未知／descriptor 未提供語意", "未知", "未知", "未知",
            "保留 Raw Data，等待可靠來源確認。",
        ))
    return [rows[row] for row in sorted(rows)]


def data_dictionary(descriptions: dict[int | str, dict[str, object]]) -> list[dict[str, object]]:
    """回傳所有 Preset 的平坦化資料字典，並保留各自 Sampling Rate。"""
    result: list[dict[str, object]] = []
    for preset_key, description in sorted(descriptions.items(), key=lambda item: int(item[0])):
        preset = int(preset_key)
        for definition in channel_definitions(preset, description):
            item = definition.to_dict()
            item["sampling_rate"] = description.get("sampling_rate")
            item["preset_name"] = description.get("name", "未知")
            result.append(item)
    return result
