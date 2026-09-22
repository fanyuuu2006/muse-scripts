"""Athena EEG Raw Data 的唯讀品質診斷。

本模組量測 parser boundary value、flatline 與跳變；不推定生理或硬體原因，
也不改寫、排序、去重、補值或移除任何 Raw Sample。
"""

from __future__ import annotations

import math

import numpy as np


EEG_SCALE_FACTOR_UV = 0.40293040293040294
EEG_RAW_MAX = (1 << 14) - 1
EEG_BOUNDARY_MAX_UV = EEG_RAW_MAX * EEG_SCALE_FACTOR_UV

PARSER_FACTS = {
    "eeg_raw_encoding": "BrainFlow 5.22.2 Athena parser 以 14-bit unsigned raw integer 讀取 EEG。",
    "scaling_formula": "輸出 µV = raw integer × 0.40293040293040294。",
    "raw_range": "14-bit raw integer 的可表示範圍是 0 到 16383。",
    "boundary_values": "0 µV 與 6601.208791208792 µV 分別對應 raw 0 與 raw 16383 的 parser boundary values。",
    "handling_limit": "已檢視 parser：未發現把這兩個值另作 sentinel、invalid 或品質原因標記的程式碼。",
}

DEFAULT_HEURISTIC = {
    "名稱": "本專案暫定 diagnostic heuristic，不是 Muse 或 BrainFlow 官方品質規格。",
    "boundary_tolerance_uV": EEG_SCALE_FACTOR_UV / 2,
    "boundary_ratio_warning": 0.01,
    "boundary_ratio_fail": 0.10,
    "flatline_min_seconds": 1.0,
    "flatline_ratio_warning": 0.05,
    "flatline_ratio_fail": 0.20,
    "extreme_jump_uV": 500.0,
    "extreme_jump_ratio_warning": 0.01,
    "extreme_jump_ratio_fail": 0.10,
}


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """以 [start, end) 合併連續 true index，供報告異常區段位置。"""
    indices = np.flatnonzero(mask)
    if not indices.size:
        return []
    result, start, previous = [], int(indices[0]), int(indices[0])
    for value in indices[1:]:
        value = int(value)
        if value != previous + 1:
            result.append((start, previous + 1))
            start = value
        previous = value
    result.append((start, previous + 1))
    return result


def _serialize_runs(mask: np.ndarray, rate: float, limit: int = 100) -> list[dict[str, object]]:
    """將 index 區段轉成 sample-relative 位置；保留完整資料，只限制報告篇幅。"""
    return [
        {"start_sample_index": start, "end_sample_index_exclusive": end,
         "sample_count": end - start, "duration_seconds": (end - start) / rate}
        for start, end in _runs(mask)[:limit]
    ]


def _flatline_mask(values: np.ndarray, minimum_samples: int) -> np.ndarray:
    """找出相同連續值達門檻的所有 Sample，不將它們從輸入移除。"""
    mask = np.zeros(values.size, dtype=bool)
    if not values.size:
        return mask
    start = 0
    for index in range(1, values.size + 1):
        if index == values.size or values[index] != values[start]:
            if index - start >= minimum_samples:
                mask[start:index] = True
            start = index
    return mask


def _rule(name: str, value: float, warning: float | None, fail: float | None, source: str, *, fail_if_any: bool = False) -> dict[str, object]:
    """將一項量測與其診斷門檻保留在同一筆可稽核資料。"""
    status = "PASS"
    if fail_if_any:
        status = "FAIL" if value > 0 else "PASS"
    elif fail is not None and value >= fail:
        status = "FAIL"
    elif warning is not None and value >= warning:
        status = "WARNING"
    return {"name": name, "value": value, "warning_threshold": warning,
            "fail_threshold": fail, "threshold_source": source, "status": status}


def _channel_quality(values: np.ndarray, rate: float, heuristic: dict[str, object]) -> dict[str, object]:
    """計算單一 EEG row 的品質量測與 gate，輸入陣列只讀取。"""
    values = np.asarray(values, dtype=float)
    finite_mask = np.isfinite(values)
    finite = values[finite_mask]
    tolerance = float(heuristic["boundary_tolerance_uV"])
    near_zero = finite_mask & (np.abs(values) <= tolerance)
    near_upper = finite_mask & (np.abs(values - EEG_BOUNDARY_MAX_UV) <= tolerance)
    minimum = max(2, int(math.ceil(float(heuristic["flatline_min_seconds"]) * rate)))
    flatline = _flatline_mask(values, minimum)
    jumps = np.zeros(values.size, dtype=bool)
    if values.size > 1:
        jumps[1:] = finite_mask[1:] & finite_mask[:-1] & (np.abs(np.diff(values)) >= float(heuristic["extreme_jump_uV"]))
    count = values.size
    boundary_ratio = float(np.count_nonzero(near_zero | near_upper) / count) if count else 0.0
    flatline_ratio = float(np.count_nonzero(flatline) / count) if count else 0.0
    jump_ratio = float(np.count_nonzero(jumps) / max(count - 1, 1))
    rules = [
        _rule("nonfinite_samples", float(count - finite.size), None, 0.0, "來源事實：非有限值無法作為數值 EEG 分析。", fail_if_any=True),
        _rule("boundary_value_ratio", boundary_ratio, float(heuristic["boundary_ratio_warning"]), float(heuristic["boundary_ratio_fail"]), heuristic["名稱"]),
        _rule("long_flatline_ratio", flatline_ratio, float(heuristic["flatline_ratio_warning"]), float(heuristic["flatline_ratio_fail"]), heuristic["名稱"]),
        _rule("extreme_jump_ratio", jump_ratio, float(heuristic["extreme_jump_ratio_warning"]), float(heuristic["extreme_jump_ratio_fail"]), heuristic["名稱"]),
    ]
    status = "FAIL" if any(item["status"] == "FAIL" for item in rules) else "WARNING" if any(item["status"] == "WARNING" for item in rules) else "PASS"
    quantiles = {
        f"p{item}": float(np.percentile(finite, item)) if finite.size else None
        for item in (0.1, 1, 5, 25, 50, 75, 95, 99, 99.9)
    }
    return {
        "status": status, "sample_count": int(count), "finite_sample_count": int(finite.size),
        "nonfinite_sample_count": int(count - finite.size),
        "statistics_uV": {"min": float(np.min(finite)) if finite.size else None,
                          "max": float(np.max(finite)) if finite.size else None,
                          "mean": float(np.mean(finite)) if finite.size else None,
                          "median": float(np.median(finite)) if finite.size else None,
                          "standard_deviation": float(np.std(finite)) if finite.size else None,
                          "range": float(np.ptp(finite)) if finite.size else None, "percentiles": quantiles},
        "boundary_values": {"tolerance_uV": tolerance,
                            "near_zero": {"count": int(np.count_nonzero(near_zero)), "ratio": float(np.mean(near_zero)) if count else 0.0, "runs": _serialize_runs(near_zero, rate)},
                            "near_upper": {"count": int(np.count_nonzero(near_upper)), "ratio": float(np.mean(near_upper)) if count else 0.0, "runs": _serialize_runs(near_upper, rate)},
                            "combined_ratio": boundary_ratio},
        "identical_consecutive_value_count": int(np.count_nonzero(np.diff(values) == 0)) if count > 1 else 0,
        "flatline": {"minimum_samples": minimum, "minimum_seconds": minimum / rate,
                      "sample_count": int(np.count_nonzero(flatline)), "ratio": flatline_ratio,
                      "long_run_count": len(_runs(flatline)), "runs": _serialize_runs(flatline, rate)},
        "extreme_jumps": {"threshold_uV": float(heuristic["extreme_jump_uV"]),
                          "count": int(np.count_nonzero(jumps)), "ratio": jump_ratio,
                          "maximum_adjacent_difference_uV": (
                              float(np.max(np.abs(np.diff(values)[finite_mask[1:] & finite_mask[:-1]])))
                              if count > 1 and np.any(finite_mask[1:] & finite_mask[:-1]) else None
                          ),
                          "runs": _serialize_runs(jumps, rate)},
        "rules": rules,
    }


def analyze_eeg_quality(data: np.ndarray, descriptor: dict[str, object], heuristic: dict[str, object] | None = None) -> dict[str, object]:
    """分析已保存的 Preset 0 Raw Board Data；不改寫呼叫者的陣列。"""
    heuristic = dict(DEFAULT_HEURISTIC if heuristic is None else heuristic)
    data = np.asarray(data)
    rate = float(descriptor["sampling_rate"])
    channels: dict[str, object] = {}
    boundary_masks = []
    jump_masks = []
    names = descriptor["eeg_names"]
    if isinstance(names, str):
        names = names.split(",")
    for row, name in zip(descriptor["eeg_channels"], names):
        values = data[int(row)]
        channels[str(name)] = _channel_quality(values, rate, heuristic)
        tolerance = float(heuristic["boundary_tolerance_uV"])
        boundary_masks.append((np.abs(values) <= tolerance) | (np.abs(values - EEG_BOUNDARY_MAX_UV) <= tolerance))
        jumps = np.zeros(values.size, dtype=bool)
        if values.size > 1:
            jumps[1:] = np.isfinite(values[1:]) & np.isfinite(values[:-1]) & (
                np.abs(np.diff(values)) >= float(heuristic["extreme_jump_uV"])
            )
        jump_masks.append(jumps)
    simultaneous = np.sum(np.vstack(boundary_masks), axis=0) >= 2 if boundary_masks else np.array([], dtype=bool)
    simultaneous_jumps = np.sum(np.vstack(jump_masks), axis=0) >= 2 if jump_masks else np.array([], dtype=bool)
    simultaneous_boundary_runs = _runs(simultaneous)
    simultaneous_jump_runs = _runs(simultaneous_jumps)
    return {"source_facts": PARSER_FACTS, "diagnostic_heuristic": heuristic,
            "unconfirmed_interpretation": "boundary values、flatline 或跳變只描述觀測到的資料模式；本報告不推定生理、電極、接觸或硬體原因。",
            "sampling_rate": rate, "channels": channels,
            "cross_channel": {"simultaneous_boundary_runs": _serialize_runs(simultaneous, rate),
                              "simultaneous_boundary_run_count": len(simultaneous_boundary_runs),
                              "simultaneous_boundary_sample_count": int(np.count_nonzero(simultaneous)),
                              "simultaneous_extreme_jump_runs": _serialize_runs(simultaneous_jumps, rate),
                              "simultaneous_extreme_jump_run_count": len(simultaneous_jump_runs),
                              "simultaneous_extreme_jump_sample_count": int(np.count_nonzero(simultaneous_jumps))}}


def quality_for_window(data: np.ndarray, descriptor: dict[str, object], heuristic: dict[str, object] | None = None) -> dict[str, object]:
    """評估一段 EEG 是否可作為探索性 PSD 比較輸入，不產生生理結論。"""
    report = analyze_eeg_quality(data, descriptor, heuristic)
    statuses = {name: item["status"] for name, item in report["channels"].items()}
    status = "FAIL" if "FAIL" in statuses.values() else "WARNING" if "WARNING" in statuses.values() else "PASS"
    return {"status": status, "channel_statuses": statuses, "psd_comparison_eligible": status == "PASS", "quality": report}
