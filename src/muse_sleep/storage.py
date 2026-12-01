"""Phase 5 Canonical Raw Session 格式、reload API 與 storage integrity validator。

格式選擇為 lossless NPY chunks 加 UTF-8 JSON metadata。每個 chunk 獨立原子寫入，讓已完成的
chunk 即使 session 尚未 finalize 仍可讀取與稽核。此模組不改寫 Raw rows、Timestamp 或 sample order。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Iterator

import numpy as np


RAW_SESSION_SCHEMA_VERSION = 1


class SessionFormatError(ValueError):
    """指出 session 結構、schema 或 chunk metadata 不符合 canonical 格式。"""


def _json_default(value: object) -> object:
    """讓 BrainFlow descriptor 的 NumPy scalar 保持原值寫入 JSON。"""
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"無法序列化的 session metadata 型別：{type(value).__name__}")


def _atomic_json(path: Path, content: dict[str, object]) -> None:
    """完成寫入與 flush 後才 rename，避免半份 JSON 成為正式 metadata。"""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     suffix=".tmp", delete=False) as temporary:
        json.dump(content, temporary, ensure_ascii=False, indent=2, default=_json_default)
        temporary.flush()
        os.fsync(temporary.fileno())
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def _atomic_npy(path: Path, data: np.ndarray) -> None:
    """先完成 NPY 寫入並 flush，再以同目錄 rename 發布完整 Raw chunk。"""
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, suffix=".tmp", delete=False) as temporary:
        np.save(temporary, data, allow_pickle=False)
        temporary.flush()
        os.fsync(temporary.fileno())
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def _sha256(path: Path) -> str:
    """計算檔案內容 hash；它只驗證磁碟位元組，不評估訊號或 BLE 品質。"""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class CanonicalSessionWriter:
    """將 Recorder chunks 寫成 canonical Raw Session。

    NPY 保留 NumPy dtype、shape、NaN payload 與 C-order Raw matrix；chunk sidecar 明確記錄
    chunk index 與 sample range。只有 sidecar 成功 atomic rename 後，chunk 才視為正式可載入。
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self._initial_metadata: dict[str, object] | None = None
        self._chunk_indices: dict[int, int] = {}

    def begin(self, metadata: dict[str, object]) -> None:
        """建立 `recording` session manifest；crash 前已寫 chunks 仍可被 recovery 讀取。"""
        if self.root.exists():
            raise FileExistsError(f"輸出資料夾已存在，拒絕覆寫既有 session：{self.root}")
        descriptors = metadata.get("descriptors")
        if not isinstance(descriptors, dict) or not descriptors:
            raise ValueError("Recorder metadata 缺少 runtime descriptors，無法建立 canonical session")
        self.root.mkdir(parents=True)
        self._initial_metadata = {
            **metadata,
            "raw_session_schema_version": RAW_SESSION_SCHEMA_VERSION,
            "session_state": "recording",
            "preset_list": sorted(str(key) for key in descriptors),
            "canonical_format": "NPY chunks + JSON metadata + SHA-256",
            "storage_limit": "NPY chunks 是 lossless Raw archive；未處理訊號、不修正 Timestamp，亦不解決 canonical timeline。",
        }
        _atomic_json(self.root / "session.json", self._initial_metadata)

    def write_chunk(self, preset: int, data: np.ndarray, metadata: dict[str, object]) -> None:
        """原子寫入一個完整 Raw chunk，完成 sidecar 前不把它當作正式 chunk。"""
        if self._initial_metadata is None:
            raise RuntimeError("Writer 尚未 begin，無法寫入 chunk")
        preset = int(preset)
        descriptors = self._initial_metadata["descriptors"]
        descriptor = descriptors.get(str(preset))
        if descriptor is None:
            raise ValueError(f"Preset {preset} 不在 session runtime descriptor 中")
        raw = np.asarray(data)
        if raw.ndim != 2 or raw.shape[0] != int(descriptor["num_rows"]):
            raise ValueError("Raw Chunk 維度與 session runtime descriptor 不符")
        index = self._chunk_indices.get(preset, 0)
        directory = self.root / "chunks" / f"preset_{preset}"
        directory.mkdir(parents=True, exist_ok=True)
        stem = directory / f"chunk_{index:06d}"
        data_path = stem.with_suffix(".npy")
        _atomic_npy(data_path, raw)
        sidecar = {
            **metadata,
            "raw_session_schema_version": RAW_SESSION_SCHEMA_VERSION,
            "preset": preset,
            "chunk_index": index,
            "data_file": data_path.name,
            "row_count": int(raw.shape[0]),
            "sample_count": int(raw.shape[1]),
            "dtype": raw.dtype.str,
            "sha256": _sha256(data_path),
        }
        _atomic_json(stem.with_suffix(".json"), sidecar)
        self._chunk_indices[preset] = index + 1

    def append_event(self, event: dict[str, object]) -> None:
        """Durably append one event. A crash may leave a partial final line."""
        if self._initial_metadata is None:
            raise RuntimeError("Writer 尚未 begin，無法記錄事件")
        line = json.dumps(event, ensure_ascii=False, allow_nan=False, default=_json_default)
        with (self.root / "events.jsonl").open("a", encoding="utf-8", newline="\n") as output:
            output.write(line + "\n")
            output.flush()
            os.fsync(output.fileno())

    def finalize(self, metadata: dict[str, object]) -> None:
        """以 atomic manifest 標記 session finalized，保留 begin 時所有 provenance。"""
        if self._initial_metadata is None:
            raise RuntimeError("Writer 尚未 begin，無法 finalize session")
        _atomic_json(self.root / "session.json", {
            **self._initial_metadata,
            **metadata,
            "raw_session_schema_version": RAW_SESSION_SCHEMA_VERSION,
            "session_state": "finalized",
            "finalized": True,
        })


def _read_json(path: Path) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SessionFormatError(f"無法讀取 JSON metadata：{path.name}：{error}") from error
    if not isinstance(value, dict):
        raise SessionFormatError(f"JSON metadata 必須是物件：{path.name}")
    return value


def _check_schema(metadata: dict[str, object]) -> None:
    version = metadata.get("raw_session_schema_version")
    if version != RAW_SESSION_SCHEMA_VERSION:
        raise SessionFormatError(
            f"不支援的 raw_session_schema_version：{version!r}；目前只支援 {RAW_SESSION_SCHEMA_VERSION}"
        )


class RawSession:
    """Canonical session 的小資料 reload 與長時間逐 chunk reload API。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.metadata = _read_json(self.root / "session.json")
        _check_schema(self.metadata)
        if not isinstance(self.metadata.get("descriptors"), dict):
            raise SessionFormatError("session metadata 缺少 descriptors")

    def _records(self, preset: int) -> list[tuple[dict[str, object], Path]]:
        directory = self.root / "chunks" / f"preset_{preset}"
        records = []
        if not directory.is_dir():
            return records
        for sidecar_path in directory.glob("chunk_*.json"):
            sidecar = _read_json(sidecar_path)
            _check_schema(sidecar)
            if int(sidecar.get("preset", -1)) != int(preset):
                raise SessionFormatError(f"chunk metadata Preset 與所在資料夾不一致：{sidecar_path.name}")
            records.append((sidecar, sidecar_path))
        try:
            records = sorted(records, key=lambda item: int(item[0]["chunk_index"]))
        except (KeyError, TypeError, ValueError) as error:
            raise SessionFormatError(f"chunk metadata 缺少或包含無效 chunk_index：{error}") from error
        expected_index = 0
        expected_start = 0
        for sidecar, sidecar_path in records:
            try:
                index = int(sidecar["chunk_index"])
                start = int(sidecar["start_sample_index"])
                count = int(sidecar["sample_count"])
            except (KeyError, TypeError, ValueError) as error:
                raise SessionFormatError(f"chunk metadata 缺少或無效 sequence 欄位：{sidecar_path.name}：{error}") from error
            if index != expected_index or start != expected_start or count < 0:
                raise SessionFormatError(
                    f"Preset {preset} chunk sequence 不連續、重複、遺失或重疊：{sidecar_path.name}"
                )
            expected_index += 1
            expected_start += count
        return records

    def segment_indices(self, preset: int) -> list[int]:
        """Return the segment indices present in a preset, with 0 for legacy chunks."""
        return sorted({int(meta.get("segment_index", 0)) for meta, _ in self._records(preset)})

    def iterate_chunks(self, preset: int, *, segment: int | None = None,
                       allow_discontinuous: bool = False) -> Iterator[np.ndarray]:
        """Read one segment, or explicitly opt into reading across discontinuities."""
        descriptor = self.metadata["descriptors"].get(str(preset))
        if not isinstance(descriptor, dict):
            raise SessionFormatError(f"session 不包含 Preset {preset} descriptor")
        records = self._records(preset)
        segments = {int(meta.get("segment_index", 0)) for meta, _ in records}
        if segment is not None and segment not in segments:
            raise SessionFormatError(f"Preset {preset} 沒有錄製區段 {segment}")
        if segment is None and len(segments) > 1 and not allow_discontinuous:
            raise SessionFormatError(
                f"Preset {preset} 有多個錄製區段 {sorted(segments)}，請指定 segment 以保留時間缺口"
            )
        for sidecar, sidecar_path in records:
            if segment is not None and int(sidecar.get("segment_index", 0)) != segment:
                continue
            data_file = sidecar.get("data_file")
            if not isinstance(data_file, str) or Path(data_file).name != data_file:
                raise SessionFormatError(f"chunk data_file 無效：{sidecar_path.name}")
            path = sidecar_path.parent / data_file
            if not path.is_file():
                raise SessionFormatError(f"chunk data file 不存在：{path.name}")
            if _sha256(path) != sidecar.get("sha256"):
                raise SessionFormatError(f"chunk SHA-256 不符：{path.name}")
            try:
                data = np.load(path, allow_pickle=False)
            except (OSError, ValueError) as error:
                raise SessionFormatError(f"無法讀取 chunk NPY：{path.name}：{error}") from error
            if (data.ndim != 2 or data.shape[0] != int(descriptor["num_rows"])
                    or data.shape[1] != int(sidecar.get("sample_count", -1))):
                raise SessionFormatError(f"chunk NPY 維度與 metadata 不符：{path.name}")
            if data.dtype.str != sidecar.get("dtype"):
                raise SessionFormatError(f"chunk NPY dtype 與 metadata 不符：{path.name}")
            yield data

    def load_preset(self, preset: int, *, segment: int | None = None) -> np.ndarray:
        """載入單一 Preset 的完整 matrix；只適用記憶體可容納的資料量。"""
        chunks = list(self.iterate_chunks(preset, segment=segment))
        descriptor = self.metadata["descriptors"].get(str(preset))
        if descriptor is None:
            raise SessionFormatError(f"session 不包含 Preset {preset} descriptor")
        if not chunks:
            return np.empty((int(descriptor["num_rows"]), 0), dtype=np.float64)
        return np.concatenate(chunks, axis=1)


def _add_error(result: dict[str, object], message: str) -> None:
    result["errors"].append(message)


def _add_warning(result: dict[str, object], message: str) -> None:
    result["warnings"].append(message)


def _validate_preset(root: Path, preset: str, descriptor: dict[str, object], finalized: bool,
                     result: dict[str, object], *, allow_empty: bool = False) -> dict[str, object]:
    """驗證單一 Preset 的 storage sequence；此處的 gap 僅指 chunk/sample sequence。"""
    directory = root / "chunks" / f"preset_{preset}"
    report = {"chunk_count": 0, "actual_sample_count": 0, "recoverable_until_sample_exclusive": 0}
    if not directory.is_dir():
        if finalized and not allow_empty:
            _add_error(result, f"Preset {preset} 缺少 chunk 資料夾")
        return report
    temporary = list(directory.glob("*.tmp"))
    if temporary:
        _add_warning(result, f"Preset {preset} 發現 {len(temporary)} 個 atomic 暫存檔，未當作正式 chunk 載入")
    records = []
    for sidecar_path in directory.glob("chunk_*.json"):
        try:
            sidecar = _read_json(sidecar_path)
            _check_schema(sidecar)
            records.append((sidecar, sidecar_path))
        except SessionFormatError as error:
            _add_error(result, str(error))
    if not records:
        if finalized and not allow_empty:
            _add_error(result, f"Preset {preset} 沒有任何正式 chunk")
        return report
    try:
        records.sort(key=lambda item: int(item[0]["chunk_index"]))
    except (KeyError, TypeError, ValueError) as error:
        _add_error(result, f"Preset {preset} chunk index 無效：{error}")
        return report
    expected_index = 0
    expected_start = 0
    for sidecar, sidecar_path in records:
        try:
            index = int(sidecar["chunk_index"])
            start = int(sidecar["start_sample_index"])
            count = int(sidecar["sample_count"])
        except (KeyError, TypeError, ValueError) as error:
            _add_error(result, f"Preset {preset} chunk metadata 缺少 index/start/count：{sidecar_path.name}：{error}")
            continue
        if index != expected_index:
            _add_error(result, f"Preset {preset} chunk index 不連續、重複或缺漏：預期 {expected_index}，實際 {index}")
            expected_index = index
        if start != expected_start:
            _add_error(result, f"Preset {preset} storage sample range 不連續或重疊：預期起點 {expected_start}，實際 {start}")
        data_file = sidecar.get("data_file")
        path = sidecar_path.parent / str(data_file)
        if not isinstance(data_file, str) or Path(data_file).name != data_file or not path.is_file():
            _add_error(result, f"Preset {preset} chunk data file 不存在或無效：{data_file}")
            expected_index += 1
            expected_start = start + max(count, 0)
            continue
        try:
            if _sha256(path) != sidecar.get("sha256"):
                _add_error(result, f"Preset {preset} chunk SHA-256 不符：{path.name}")
            data = np.load(path, allow_pickle=False)
        except (OSError, ValueError) as error:
            _add_error(result, f"Preset {preset} 無法讀取 chunk：{path.name}：{error}")
            expected_index += 1
            expected_start = start + max(count, 0)
            continue
        if data.ndim != 2 or data.shape[0] != int(descriptor["num_rows"]):
            _add_error(result, f"Preset {preset} row count 與 descriptor 不符：{path.name}")
        if data.ndim == 2 and data.shape[1] != count:
            _add_error(result, f"Preset {preset} sample_count 與 NPY 維度不符：{path.name}")
        if data.dtype.str != sidecar.get("dtype"):
            _add_error(result, f"Preset {preset} dtype 與 chunk metadata 不符：{path.name}")
        if data.ndim == 2:
            report["chunk_count"] += 1
            report["actual_sample_count"] += int(data.shape[1])
            report["recoverable_until_sample_exclusive"] = max(
                report["recoverable_until_sample_exclusive"], start + int(data.shape[1])
            )
        expected_index += 1
        expected_start = start + count
    return report


def validate_session(root: Path) -> dict[str, object]:
    """只驗證磁碟 session schema 與檔案完整性；不進行 EEG 或 Timestamp 生理判讀。"""
    root = Path(root)
    result: dict[str, object] = {"status": "FAIL", "session_path": str(root), "session_state": None,
                                 "presets": {}, "recoverable_until_sample_exclusive": {},
                                 "warnings": [], "errors": []}
    try:
        metadata = _read_json(root / "session.json")
        _check_schema(metadata)
    except SessionFormatError as error:
        _add_error(result, str(error))
        return result
    descriptors = metadata.get("descriptors")
    preset_list = metadata.get("preset_list")
    if not isinstance(descriptors, dict) or not isinstance(preset_list, list):
        _add_error(result, "session metadata 缺少 descriptors 或 preset_list")
        return result
    state = metadata.get("session_state")
    result["session_state"] = state
    if state not in ("recording", "finalized"):
        _add_error(result, f"未知 session_state：{state!r}")
    finalized = state == "finalized"
    if not finalized:
        _add_warning(result, "Session 尚未 finalized；已完整寫入的 chunks 可恢復，但整段錄製可能不完整")
    for preset in preset_list:
        descriptor = descriptors.get(str(preset))
        if not isinstance(descriptor, dict) or "num_rows" not in descriptor:
            _add_error(result, f"Preset {preset} descriptor 缺少或無效")
            continue
        expected = metadata.get("preset_statistics", {}).get(str(preset), {}).get("sample_count")
        allow_empty = str(preset) in metadata.get("presets_without_data", []) and expected == 0
        report = _validate_preset(root, str(preset), descriptor, finalized, result, allow_empty=allow_empty)
        if allow_empty and not report["actual_sample_count"]:
            _add_warning(result, f"Preset {preset} 未收到可保存的資料")
        result["presets"][str(preset)] = report
        result["recoverable_until_sample_exclusive"][str(preset)] = report["recoverable_until_sample_exclusive"]
        if finalized and expected is not None and int(expected) != report["actual_sample_count"]:
            _add_error(result, f"Preset {preset} metadata sample_count={expected} 與實際 {report['actual_sample_count']} 不符")
    result["status"] = "FAIL" if result["errors"] else "WARNING" if result["warnings"] else "PASS"
    return result


def estimate_athena_raw_payload(dtype: np.dtype = np.dtype("float64")) -> dict[str, int]:
    """以 Athena runtime row/rate 與實際 matrix dtype 估算未壓縮 Raw NPY payload。"""
    values_per_second = 256 * 11 + 52 * 9 + 64 * 20
    bytes_per_second = values_per_second * np.dtype(dtype).itemsize
    return {"values_per_second": values_per_second, "bytes_per_minute": bytes_per_second * 60,
            "bytes_per_hour": bytes_per_second * 3600, "bytes_per_8_hours": bytes_per_second * 8 * 3600}
