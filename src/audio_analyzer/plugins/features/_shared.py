"""感知特征共享的数值辅助函数。

响度、节奏、调性、音质与立体声维度都需要分帧能量、dB 转换或原始多声道
样本视图。这些函数保持无状态、只读输入，输出统一为 ``float64``。
"""

from __future__ import annotations

import math

import numpy as np

from ...contracts import AnalysisContext, AudioSegment

# 特征值禁止 NaN / Inf；所有 dB 结果下限统一为 -120 dB。
MIN_DB = -120.0
_EPS = 1e-12


def amplitude_to_db(ratio: float, *, floor_db: float = MIN_DB) -> float:
    """把线性幅度比转换为 dB，非正或非有限值返回下限。"""

    if not math.isfinite(ratio) or ratio <= 0.0:
        return floor_db
    return max(floor_db, 20.0 * math.log10(ratio))


def power_to_db(ratio: float, *, floor_db: float = MIN_DB) -> float:
    """把线性功率比转换为 dB，非正或非有限值返回下限。"""

    if not math.isfinite(ratio) or ratio <= 0.0:
        return floor_db
    return max(floor_db, 10.0 * math.log10(ratio))


def frame_sums(values: np.ndarray, frame_size: int, hop_size: int | None = None) -> np.ndarray:
    """用前缀和计算无重叠或定步长帧的和，避免复制全部帧。"""

    data = np.asarray(values, dtype=np.float64).reshape(-1)
    size = max(1, int(frame_size))
    hop = size if hop_size is None else max(1, int(hop_size))
    if data.size == 0:
        return np.zeros(0, dtype=np.float64)
    if data.size <= size:
        return np.asarray([float(data.sum())], dtype=np.float64)
    cumulative = np.concatenate(([0.0], np.cumsum(data)))
    starts = np.arange(0, data.size - size + 1, hop, dtype=np.int64)
    return np.asarray(cumulative[starts + size] - cumulative[starts], dtype=np.float64)


def frame_power(samples: np.ndarray, frame_size: int, hop_size: int | None = None) -> np.ndarray:
    """按帧计算平均功率。"""

    data = np.asarray(samples, dtype=np.float64).reshape(-1)
    size = max(1, int(frame_size))
    return frame_sums(np.square(data), size, hop_size) / size


def frame_rms(samples: np.ndarray, frame_size: int, hop_size: int | None = None) -> np.ndarray:
    """按帧计算 RMS。"""

    return np.asarray(np.sqrt(np.maximum(frame_power(samples, frame_size, hop_size), 0.0)), dtype=np.float64)


def original_matrix(segment: AudioSegment) -> np.ndarray:
    """把原始交错样本还原为 ``(frames, channels)`` 只读视图。"""

    values = np.asarray(segment.samples, dtype=np.float64).reshape(-1)
    if values.size % segment.channels != 0:
        raise ValueError("audio samples length must be divisible by channels")
    matrix = values.reshape(-1, segment.channels)
    matrix.setflags(write=False)
    return matrix


def processed_samples(ctx: AnalysisContext) -> np.ndarray:
    """取得预处理后的单声道样本序列。"""

    return np.asarray(ctx.preprocessed, dtype=np.float64).reshape(-1)


def finite_or_none(value: float) -> float | None:
    """把非有限值转换为 ``None``，保证结果可 JSON 序列化。"""

    return float(value) if math.isfinite(value) else None


__all__ = [
    "MIN_DB",
    "amplitude_to_db",
    "finite_or_none",
    "frame_power",
    "frame_rms",
    "frame_sums",
    "original_matrix",
    "power_to_db",
    "processed_samples",
]
