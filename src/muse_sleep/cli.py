"""共用的繁體中文 CLI 呈現；資料計算仍由擷取模組負責。"""

import argparse
import logging
import sys


def configure_output():
    """管線輸出統一 UTF-8，避免 Windows 預設編碼使繁體中文變成亂碼。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


class ChineseHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, prefix="用法：")


class ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        configure_output()
        super().__init__(*args, add_help=False, formatter_class=ChineseHelpFormatter, **kwargs)
        self._positionals.title = "位置參數"
        self._optionals.title = "選項"
        self.add_argument("-h", "--help", action="help", help="顯示使用說明並結束")

    def error(self, message):
        # argparse 的 API 識別字保留英文，只翻譯常見的參數解析說明。
        for original, translated in (
            ("unrecognized arguments:", "無法辨識的參數："),
            ("expected one argument", "需要提供一個值"),
            ("invalid float value:", "無效的數值："),
            ("invalid int value:", "無效的整數："),
            ("argument ", "參數 "),
            ("ignored explicit argument", "此選項不接受指定值"),
            ("ambiguous option:", "選項不明確："),
            ("could match", "可能符合"),
        ):
            message = message.replace(original, translated)
        self.print_usage(sys.stderr)
        self.exit(2, f"參數錯誤：{message}\n")


def configure_logging():
    """以繁體中文呈現 application 等級；不修改 BrainFlow 原生 Log。"""
    configure_output()
    for level, name in ((logging.INFO, "資訊"), (logging.WARNING, "警告"),
                        (logging.ERROR, "錯誤"), (logging.CRITICAL, "嚴重錯誤"),
                        (logging.DEBUG, "除錯")):
        logging.addLevelName(level, name)
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")


def format_summary(result):
    """把英文資料欄位轉成可閱讀的中文；不改動回傳資料或官方 descriptor。"""
    lines = ["=" * 40, "資料擷取結果", "=" * 40,
             f"狀態：{result['Status']}",
             f"實際執行時間：{result['Recording Duration']:.3f} 秒",
             "Raw Data 永久儲存：否（本輪僅進行擷取診斷）"]
    labels = {"eeg_channels": "EEG", "accel_channels": "Accelerometer",
              "gyro_channels": "Gyroscope", "optical_channels": "Optical",
              "ppg_channels": "PPG", "battery_channel": "Battery（單位未判定）",
              "other_channels": "其他 Channels"}
    for preset, report in sorted(result["Presets"].items(), key=lambda item: int(item[0])):
        description = report["BrainFlow Descriptor"]
        lines.extend(["", f"Preset {preset} — {description['name']}",
                      f"狀態：{report['Status']}",
                      f"取樣率：{report['Sampling Rate']} Hz",
                      f"收到 Samples：{report['Samples Received']:,}",
                      f"預期 Samples：約 {report['Expected Samples']:,.0f}",
                      f"資料量比例：{report['Sample Ratio'] * 100:.3f}%", "Timestamp："])
        ts = report["Timestamp"]
        for label, key in (("非有限值", "nonfinite"), ("重複", "duplicates"),
                           ("倒退", "backwards"), ("異常 Gap", "large_gaps")):
            lines.append(f"- {label}：{ts[key]:,}")
        lines.append(f"- Gap 門檻：{ts['gap_threshold'] * 1000:.3f} ms（嚴格大於）")
        if ts["delta_mean"] is not None:
            lines.append(f"- 間隔最小／平均／最大：{ts['delta_min'] * 1000:.6f} / "
                         f"{ts['delta_mean'] * 1000:.6f} / {ts['delta_max'] * 1000:.6f} ms")
        for group, channels in report["Channels"].items():
            if not channels:
                continue
            label = labels.get(group, group)
            lines.append(f"{label}：共 {len(channels)} 個 Channels")
            names = description.get("eeg_names", "").split(",") if group == "eeg_channels" else []
            for index, (row, values) in enumerate(channels.items()):
                name = f"（{names[index]}）" if len(names) == len(channels) else ""
                variation = ("無有效資料" if not values["finite"] else
                             "是" if values["min"] != values["max"] else "否")
                lines.append(f"- Channel {row}{name}：非有限值 {values['nonfinite']:,}；"
                             f"非零 {values['nonzero']:,}；數值變化：{variation}；"
                             f"最小／最大：{values['min']} / {values['max']}")
        lines.append("警告：")
        lines.extend(f"- {message}" for message in report["Warnings"] or ["無"])
        lines.append("錯誤：")
        lines.extend(f"- {message}" for message in report["Errors"] or ["無"])
    lines.append("=" * 40)
    return "\n".join(lines)
