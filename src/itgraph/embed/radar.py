"""The likeness of a video to Russian Telegram, as arithmetic.

A pure module: no database, no model, no clock. Vectors arrive as the model
stored them, fp16 little-endian bytes, and are decoded and made unit again
as ``embed.search`` decodes them: the stored vector was unit before float16
rounded it, and a dot product wants it unit after.

Every text here is a passage — the video's title and description, its
summary, the posts' text — so no query prompt is applied to either side.
The model's prompt belongs to a question, and the radar asks none.
"""

import numpy as np
from numpy.typing import NDArray

__all__ = ["blend", "close", "cosines", "decode"]


def decode(blob: bytes) -> NDArray[np.float32]:
    """fp16 little-endian bytes back to a unit float32 vector."""
    vector = np.frombuffer(blob, dtype="<f2").astype(np.float32)
    return vector / np.linalg.norm(vector)


def blend(
    summary: NDArray[np.float32],
    title: NDArray[np.float32],
    weight: float,
) -> NDArray[np.float32]:
    """``weight`` of the summary and the rest of the title, made unit.

    Both are unit, so the weighted sum is shorter than one; normalizing it
    is what keeps a threshold meaning the cosine it was measured as.
    """
    mixed = weight * summary + (1.0 - weight) * title
    return (mixed / np.linalg.norm(mixed)).astype(np.float32)


def cosines(
    query: NDArray[np.float32], matrix: NDArray[np.float32]
) -> NDArray[np.float32]:
    """Each row's dot product with ``query``: every row and the query unit."""
    return matrix @ query


def close(
    likeness: NDArray[np.float32], threshold: float
) -> NDArray[np.bool_]:
    """Which rows are close: at least the threshold, the edge included."""
    return likeness >= threshold
