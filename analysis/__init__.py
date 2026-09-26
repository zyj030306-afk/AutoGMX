"""Trajectory analysis package."""

__all__ = [
    "ResidueInteractionRequest",
    "ResidueInteractionResult",
    "ResiduePair",
    "analyze_selected_residue_interactions",
    "build_selected_pairs",
]


def __getattr__(name):
    # Keep lightweight result contracts usable without numerical dependencies.
    if name in __all__:
        from analysis import residue_interactions

        value = getattr(residue_interactions, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
