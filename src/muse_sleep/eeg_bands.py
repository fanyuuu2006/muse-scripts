"""不依賴 MNE/SciPy 的探索性 EEG PSD 與頻帶功率計算。"""

from __future__ import annotations

import numpy as np


BANDS = {
    "Delta": (0.5, 4.0), "Theta": (4.0, 8.0), "Alpha": (8.0, 12.0),
    "Beta": (12.0, 30.0), "Gamma": (30.0, 45.0),
}


def _integrate(values: np.ndarray, frequencies: np.ndarray) -> float:
    """同時支援專案宣告的 NumPy 1.26 與目前使用的 NumPy 2.x。"""
    function = getattr(np, "trapezoid", None)
    if function is None:
        function = np.trapz
    return float(function(values, frequencies))


def welch_psd(values: np.ndarray, sampling_rate: float, segment_seconds: float = 4.0) -> tuple[np.ndarray, np.ndarray]:
    """以 Welch 平均估計 PSD；只在分析副本移除每段平均值，不變更 Raw Data。"""
    values = np.asarray(values, dtype=float)
    finite = values[np.isfinite(values)]
    segment = min(len(finite), max(8, int(round(segment_seconds * sampling_rate))))
    if segment < 8:
        raise ValueError("EEG 有效 Samples 不足，至少需要 8 個")
    step = max(1, segment // 2)
    window = np.hanning(segment)
    scale = sampling_rate * np.sum(window ** 2)
    spectra = []
    for start in range(0, len(finite) - segment + 1, step):
        block = finite[start:start + segment].copy()
        block -= np.mean(block)
        spectra.append(np.abs(np.fft.rfft(block * window)) ** 2 / scale)
    if not spectra:
        raise ValueError("EEG 資料不足以切出 PSD 分段")
    return np.fft.rfftfreq(segment, 1.0 / sampling_rate), np.mean(spectra, axis=0)


def integrate_bands(frequencies: np.ndarray, psd: np.ndarray, bands: dict[str, tuple[float, float]] = BANDS) -> dict[str, float]:
    """以 PSD 在各頻帶的梯形積分計算 absolute power。"""
    result: dict[str, float] = {}
    for name, (low, high) in bands.items():
        mask = (frequencies >= low) & (frequencies < high)
        result[name] = _integrate(psd[mask], frequencies[mask]) if np.count_nonzero(mask) > 1 else 0.0
    return result


def analyze_eeg(data: np.ndarray, description: dict[str, object]) -> dict[str, object]:
    """分析單一 Preset 0 的 EEG rows，並清楚定義 relative power 分母。"""
    rate = float(description["sampling_rate"])
    output: dict[str, object] = {"sampling_rate": rate, "bands_hz": BANDS, "channels": {}}
    names = description.get("eeg_names", [])
    if isinstance(names, str):
        names = names.split(",")
    for row, name in zip(description.get("eeg_channels", []), names):
        frequencies, psd = welch_psd(data[int(row)], rate)
        absolute = integrate_bands(frequencies, psd)
        denominator_mask = (frequencies >= 0.5) & (frequencies < 45.0)
        denominator = _integrate(psd[denominator_mask], frequencies[denominator_mask])
        output["channels"][str(name)] = {
            "row": int(row), "absolute_power_uV2": absolute,
            "relative_power": {key: value / denominator if denominator else None for key, value in absolute.items()},
            "relative_denominator": "同一 channel 的 0.5–45 Hz PSD 積分", "frequencies": frequencies, "psd": psd,
        }
    return output
