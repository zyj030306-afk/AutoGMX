"""Regression coverage for comparison backend identity normalization."""

from analysis.scientific_identity import canonical_hbond_backend_family


def test_unprobed_hbond_backend_is_not_evidence_of_modern_semantics() -> None:
    assert canonical_hbond_backend_family("unprobed") is None


def test_known_modern_hbond_backends_share_semantic_family() -> None:
    assert canonical_hbond_backend_family("modern-selection") == "modern-selection"
    assert canonical_hbond_backend_family("modern-gmx-hbond") == "modern-selection"


def test_legacy_hbond_backend_remains_distinct() -> None:
    assert canonical_hbond_backend_family("legacy-gmx-hbond") == "legacy-hbond"
