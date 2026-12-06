import pytest
import torch

from src.model import ENERGY_WEIGHT, MultiTaskAST

bce = torch.nn.functional.binary_cross_entropy_with_logits


def test_masked_bce_uses_only_masked_rows():
    logits = torch.tensor([[2.0, -1.0], [0.5, 3.0], [-2.0, 1.0]])
    targets = torch.tensor([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    mask = torch.tensor([[1.0], [0.0], [1.0]])
    expected = bce(logits[[0, 2]], targets[[0, 2]])
    assert MultiTaskAST._masked_bce(logits, targets, mask).item() == pytest.approx(expected.item())


def test_masked_bce_all_masked_is_zero():
    logits = torch.tensor([[2.0, -1.0], [0.5, 3.0]])
    targets = torch.ones(2, 2)
    loss = MultiTaskAST._masked_bce(logits, targets, torch.zeros(2, 1))
    assert loss.item() == 0.0
    assert torch.isfinite(loss)


def test_masked_bce_all_rows_is_plain_mean():
    logits = torch.tensor([[2.0, -1.0], [0.5, 3.0]])
    targets = torch.tensor([[1.0, 0.0], [0.0, 1.0]])
    loss = MultiTaskAST._masked_bce(logits, targets, torch.ones(2, 1))
    assert loss.item() == pytest.approx(bce(logits, targets).item())


def loss_batch(energy_mask):
    outputs = {
        "music": torch.tensor([1.0, -1.0]),
        "genre": torch.zeros(2, 3),
        "mood": torch.zeros(2, 2),
        "energy": torch.tensor([0.2, 0.9]),
    }
    batch = {
        "music_labels": torch.tensor([1, 0]),
        "genre_labels": torch.zeros(2, 3),
        "genre_mask": torch.ones(2, 1),
        "mood_labels": torch.zeros(2, 2),
        "mood_mask": torch.ones(2, 1),
        "energy": torch.tensor([0.6, 0.1]),
        "energy_mask": torch.tensor(energy_mask),
    }
    return outputs, batch


def no_init_model() -> MultiTaskAST:
    # loss does not read the trunk, so skip __init__ and the Hugging Face config
    return MultiTaskAST.__new__(MultiTaskAST)


def test_energy_loss_uses_only_masked_rows():
    losses = no_init_model().loss(*loss_batch([1.0, 0.0]))
    assert set(losses) == {"music", "genre", "mood", "energy"}
    assert losses["energy"].item() == pytest.approx(ENERGY_WEIGHT * (0.2 - 0.6) ** 2)


def test_energy_loss_mean_over_masked_rows():
    losses = no_init_model().loss(*loss_batch([1.0, 1.0]))
    assert losses["energy"].item() == pytest.approx(ENERGY_WEIGHT * ((0.2 - 0.6) ** 2 + (0.9 - 0.1) ** 2) / 2)


def test_energy_loss_all_masked_is_zero():
    losses = no_init_model().loss(*loss_batch([0.0, 0.0]))
    assert losses["energy"].item() == 0.0
