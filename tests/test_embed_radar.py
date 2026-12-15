"""The radar's arithmetic: the blend, the cosines and the inclusive edge."""

import numpy as np
from embedfakes import vector
from numpy.typing import NDArray

from itgraph.embed.radar import blend, close, cosines, decode


def unit(*values: float) -> NDArray[np.float32]:
    vector = np.array(values, dtype=np.float32)
    return vector / np.linalg.norm(vector)


def test_the_blend_is_unit_and_weights_as_asked() -> None:
    summary = unit(1, 0, 0)
    title = unit(0, 1, 0)

    mixed = blend(summary, title, 0.7)

    assert np.isclose(np.linalg.norm(mixed), 1.0)
    assert np.isclose(mixed[0] / mixed[1], 0.7 / 0.3)


def test_cosines_agree_with_numpy() -> None:
    matrix = np.stack([unit(1, 0), unit(1, 1), unit(0, 1)])
    query = unit(1, 1)

    assert np.allclose(
        cosines(query, matrix),
        np.array([np.dot(query, row) for row in matrix]),
    )


def test_the_threshold_is_inclusive_at_the_edge() -> None:
    likeness = np.array([0.849, 0.85, 0.851], dtype=np.float32)

    assert close(likeness, 0.85).tolist() == [False, True, True]


def test_a_stored_vector_decodes_unit() -> None:
    decoded = decode(vector(3, 4))

    assert np.isclose(np.linalg.norm(decoded), 1.0)
    assert np.allclose(decoded[:2], unit(3, 4), atol=1e-3)
