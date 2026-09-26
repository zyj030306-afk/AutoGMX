from installer.offline import _ignore


def test_offline_bundle_excludes_generated_and_temporary_content() -> None:
    names = [".probe", "__pycache__", ".pytest_cache", "build", "dist", "pkgs", "runtime",
             "integration_project", "module.pyc", "draft.tmp", "#editor#", "workflow", "README.md"]
    ignored = _ignore("unused", names)
    assert set(names[:-2]) <= ignored
    assert "workflow" not in ignored and "README.md" not in ignored
