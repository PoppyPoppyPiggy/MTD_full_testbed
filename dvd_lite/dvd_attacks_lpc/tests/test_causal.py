"""The sequence models must be causal: the prediction at window t may not change when later windows change."""
import sys
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "cti")]
import flow39_models as fm  # noqa: E402


@pytest.mark.parametrize("kind", list(fm.ENCODERS))
def test_causal(kind):
    torch.manual_seed(0)
    m = fm.SeqModel(kind, 8, 40, 11).eval()
    x = torch.randn(2, 50, 8)
    y = x.clone()
    y[:, 30:] = torch.randn(2, 20, 8) * 5
    with torch.no_grad():
        a, b = m(x)[0], m(y)[0]
    assert torch.allclose(a[:, :30], b[:, :30], atol=1e-4)
    assert not torch.allclose(a[:, 30:], b[:, 30:], atol=1e-4)
