"""有限時間的 Timestamp 稽核；只輸出統計，不儲存 Raw Data 或加入正式擷取架構。"""
import json
import time
import numpy as np
from brainflow.board_shim import BoardIds, BoardShim
from muse_sleep.device import DeviceSession


def main():
    with DeviceSession(BoardIds.SYNTHETIC_BOARD) as device:
        desc = BoardShim.get_board_descr(BoardIds.SYNTHETIC_BOARD)
        chunks, boundaries = [], []
        device.start_stream(15000)
        start = time.monotonic()
        while time.monotonic() - start < 60:
            time.sleep(min(1, max(0, 60 - (time.monotonic() - start))))
            data = device.board.get_board_data()
            if data.shape[1]:
                boundaries.append(sum(x.shape[1] for x in chunks))
                chunks.append(data[[desc['timestamp_channel'], desc['package_num_channel']]].copy())
        device.stop_stream()
        data = device.board.get_board_data()
        if data.shape[1]:
            boundaries.append(sum(x.shape[1] for x in chunks))
            chunks.append(data[[desc['timestamp_channel'], desc['package_num_channel']]].copy())
        duration = time.monotonic() - start
    timestamps, counters = np.concatenate(chunks, axis=1)
    delta = np.diff(timestamps)
    edges = [0, .0001, .001, .002, .004, .008, .012, .016, .020, .032, float('inf')]
    result = {
        'duration': duration, 'samples': len(timestamps), 'expected': duration * desc['sampling_rate'],
        'sampling_rate': desc['sampling_rate'], 'delta_count': len(delta),
        'delta_seconds': dict(zip(['min', 'max', 'mean', 'median', 'p95', 'p99', 'p99.9'],
            [float(delta.min()), float(delta.max()), float(delta.mean()), *map(float, np.percentile(delta, [50,95,99,99.9]))])),
        'histogram': {f'{a} <= delta < {b}': int(np.count_nonzero((delta >= a) & (delta < b))) for a,b in zip(edges, edges[1:])},
        'duplicates': int(np.count_nonzero(delta == 0)), 'backwards': int(np.count_nonzero(delta < 0)),
        'large_gaps': int(np.count_nonzero(delta > 3 / desc['sampling_rate'])),
        'chunk_boundary_gaps': int(sum(delta[i-1] > 3/desc['sampling_rate'] for i in boundaries if i)),
        'counter_delta_distribution': {str(k): int(v) for k,v in zip(*np.unique(np.diff(counters), return_counts=True))},
        'timestamp_ulp_seconds': float(np.spacing(timestamps[0])),
        'first_40_deltas_ms': (delta[:40]*1000).tolist(),
    }
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
