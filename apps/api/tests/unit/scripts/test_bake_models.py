"""The image's models keep their weights in a file of their own, mapped on load instead of copied into memory."""

from pathlib import Path
import shutil

import numpy as np
from onnxruntime import InferenceSession
import pytest
from scripts.bake_models import split_weights

SMALL_MODEL = Path(__file__).parents[5] / "libs/wake-word/models/hey_gaia.onnx"


def _run(model: Path) -> np.ndarray:
    session = InferenceSession(str(model), providers=["CPUExecutionProvider"])
    (model_input,) = session.get_inputs()
    shape = [size if isinstance(size, int) else 1 for size in model_input.shape]
    sample = np.random.default_rng(7).random(shape, dtype=np.float32)
    return np.asarray(session.run(None, {model_input.name: sample})[0])


@pytest.mark.unit
def test_split_weights_leave_the_graph_file_and_change_no_result(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    shutil.copy(SMALL_MODEL, model)
    before = _run(model)

    split_weights(model)

    assert sorted(file.name for file in tmp_path.iterdir()) == ["model.onnx", "model.onnx_data"]
    assert (tmp_path / "model.onnx_data").stat().st_size > model.stat().st_size
    np.testing.assert_array_equal(_run(model), before)
