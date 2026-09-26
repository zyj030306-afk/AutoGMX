from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from server.portable_bundle import (
    BundleBlocked,
    BundleError,
    _REQUIRED_BUNDLE_TEMPLATES,
    _confined_path,
    _profile_for_export,
    _render_bootstrap,
    _resolve_bundle_templates,
    default_server_profile,
    validate_server_profile,
)
from server.resources import locate_resource


def _template() -> str:
    return (Path(__file__).parents[1] / "server/bundle_templates/server_bootstrap.sh").read_text(encoding="utf-8")


def _bound_script(profile: dict, *, prefix: str = "") -> str:
    digest = hashlib.sha256(
        json.dumps(profile["bootstrap"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    profile_digest = "a" * 64
    binding = (
        "autogmx_sha256_file() { printf '%s\\n' '" + profile_digest + "'; }\n"
        "export AUTOGMX_BUNDLE_ROOT=/tmp AUTOGMX_PROFILE_PATH=/tmp/server_profile.yaml\n"
        "export AUTOGMX_EXPECTED_PROFILE_SHA256=" + profile_digest + "\n"
        "export AUTOGMX_BOOTSTRAP_DIGEST=" + digest + "\n"
    )
    return prefix + binding + _render_bootstrap(
        profile, _template(), profile_file_digest=profile_digest, bootstrap_digest=digest,
    )


def _usable_bash() -> str:
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("real POSIX bash unavailable")
    if os.name == "nt" and Path(bash).parent.name.lower() == "system32":
        pytest.skip("Windows WSL launcher is not a standalone POSIX bash")
    try:
        probe = subprocess.run(
            [bash, "-c", "printf AUTOGMX_BASH_OK"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("bash launcher is present but no usable POSIX environment is available")
    if probe.returncode != 0 or probe.stdout != b"AUTOGMX_BASH_OK":
        pytest.skip("bash launcher is present but no usable POSIX environment is available")
    return bash


def test_v2_profile_has_one_ordered_bootstrap_authority() -> None:
    profile = default_server_profile()
    assert profile["schema_version"] == 2
    assert profile["bootstrap"] == {"steps": []}
    assert not ({"modules", "bootstrap_commands", "environment_scripts"} & set(profile))


def test_v1_migration_preserves_mapping_and_item_order() -> None:
    legacy = {
        "schema_version": 1,
        "bootstrap_commands": ["export PATH=/site/bin:$PATH"],
        "modules": ["gcc/13", "gromacs/2025"],
        "environment_scripts": ["/site/amber.sh"],
    }
    migrated = _profile_for_export(legacy)
    assert migrated["bootstrap"]["steps"] == [
        {"type": "command", "value": "export PATH=/site/bin:$PATH"},
        {"type": "module", "value": "gcc/13"},
        {"type": "module", "value": "gromacs/2025"},
        {"type": "environment_script", "value": "/site/amber.sh"},
    ]
    assert not ({"modules", "bootstrap_commands", "environment_scripts"} & set(migrated))


@pytest.mark.parametrize(
    "profile, code",
    [
        (
            {"schema_version": 1, "bootstrap": {"steps": []}, "modules": ["gromacs"]},
            "BOOTSTRAP_CONFLICT",
        ),
        (
            {"schema_version": 2, "modules": ["gromacs"]},
            "BOOTSTRAP_LEGACY_V2",
        ),
        (
            {
                "schema_version": 2,
                "bootstrap": {"steps": [
                    {"type": "module", "value": "gromacs"},
                    {"type": "module", "value": "gromacs"},
                ]},
            },
            "BOOTSTRAP_DUPLICATE",
        ),
    ],
)
def test_conflicts_and_duplicates_fail_closed(profile: dict, code: str) -> None:
    assert code in {item.code for item in validate_server_profile(profile)}
    with pytest.raises(BundleBlocked, match=code):
        _profile_for_export(profile)


def test_render_preserves_global_step_order_and_quotes_structured_values() -> None:
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [
        {"type": "command", "value": "export PATH=/first:$PATH"},
        {"type": "module", "value": "gromacs; printf INJECTED"},
        {"type": "environment_script", "value": "/site/env script.sh"},
        {"type": "activation", "value": "conda activate autogmx"},
    ]
    script = _render_bootstrap(profile, _template())
    needles = [
        "export PATH=/first:$PATH",
        "module load 'gromacs; printf INJECTED'",
        "source '/site/env script.sh'",
        "conda activate autogmx",
    ]
    offsets = [script.index(item) for item in needles]
    assert offsets == sorted(offsets)
    assert "eval" not in script
    assert "LD_LIBRARY_PATH" not in script
    assert "pip install" not in script
    assert "conda install" not in script


def test_module_function_semantics_and_context_are_step_specific() -> None:
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [{"type": "module", "value": "gromacs/2025"}]
    script = _render_bootstrap(profile, _template())
    assert 'type -t module' in script
    assert '== "function"' in script
    require = script.index("autogmx_require_module_function 'step 1 (module-function initialization)'")
    restored = script.index("AUTOGMX_BOOTSTRAP_CONTEXT='step 1 (module load)'", require)
    load = script.index("module load gromacs/2025", restored)
    assert require < restored < load


def test_explicit_module_init_requires_a_shell_function() -> None:
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [
        {"type": "module_init", "value": "/site/modules/init/bash"},
    ]
    script = _render_bootstrap(profile, _template())
    source = script.index("source /site/modules/init/bash")
    function_check = script.index(
        '[[ "$(type -t module 2>/dev/null || true)" != "function" ]]', source
    )
    failure = script.index("module function unavailable", function_check)
    assert source < function_check < failure


def test_launchers_bind_confined_profile_and_bootstrap_before_source() -> None:
    root = Path(__file__).parents[1] / "server/bundle_templates"
    for name in ("run.sh", "status.sh", "resume.sh", "cancel.sh"):
        script = (root / name).read_text(encoding="utf-8")
        assert script.index('autogmx_confined_file "config/server_profile.yaml"') < script.index(
            'source "$AUTOGMX_BOOTSTRAP_PATH"'
        )
        assert script.index('autogmx_confined_file "server_bootstrap.sh"') < script.index(
            'source "$AUTOGMX_BOOTSTRAP_PATH"'
        )
        assert "server_profile.yaml changed; re-export is required" in script
        assert "__AUTOGMX_PROFILE_SHA256__" in script
        assert "__AUTOGMX_BOOTSTRAP_SHA256__" in script
        assert 'autogmx_confined_file "launcher/bundle_verify.py"' in script
        assert "__AUTOGMX_VERIFIER_SHA256__" in script
        assert "__AUTOGMX_MANIFEST_SHA256__" in script
        assert "AUTOGMX_EXPECTED_BOOTSTRAP_SHA256" in script


def test_shell_reports_step_kind_without_echoing_failed_command() -> None:
    bash = _usable_bash()
    profile = default_server_profile()
    profile["python"]["executable"] = shutil.which("python3") or shutil.which("python") or "/usr/bin/python3"
    profile["bootstrap"]["steps"] = [
        {"type": "activation", "value": "conda activate missing-secret-token-value"},
    ]
    completed = subprocess.run(
        [bash, "-c", _bound_script(profile, prefix="conda() { return 9; }\n")],
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode != 0
    assert "step 1 (activation command)" in completed.stderr
    assert "missing-secret-token-value" not in completed.stderr


def test_shell_uses_existing_module_function_without_discovery_failure() -> None:
    bash = _usable_bash()
    profile = default_server_profile()
    profile["python"]["executable"] = shutil.which("python3") or shutil.which("python") or "/usr/bin/python3"
    profile["bootstrap"]["steps"] = [
        {"type": "module", "value": "gromacs/2025"},
    ]
    completed = subprocess.run(
        [bash, "-c", _bound_script(profile, prefix="module() { return 0; }\n")],
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize(
    "kind, value, code",
    [
        ("command", "pip install unsafe", "BOOTSTRAP_INSTALL_FORBIDDEN"),
        ("command", "export LD_LIBRARY_PATH=/site/lib", "BOOTSTRAP_LD_LIBRARY_PATH_FORBIDDEN"),
        ("activation", "eval \"$(conda shell.bash hook)\"", "BOOTSTRAP_INDIRECTION_FORBIDDEN"),
        ("module", "gromacs\t2025", "BOOTSTRAP_CONTROL_CHARACTER"),
        ("command", "/usr/bin/pip install unsafe", "BOOTSTRAP_INSTALL_FORBIDDEN"),
        ("command", "env pip install unsafe", "BOOTSTRAP_INSTALL_FORBIDDEN"),
        ("command", "command eval payload", "BOOTSTRAP_INDIRECTION_FORBIDDEN"),
        ("command", "export PATH=/safe:$PATH; pip install unsafe", "BOOTSTRAP_SHELL_CONTROL_FORBIDDEN"),
        ("command", "export PATH=$(pip install unsafe)", "BOOTSTRAP_SHELL_CONTROL_FORBIDDEN"),
        ("command", "source /tmp/indirect.sh", "BOOTSTRAP_INDIRECTION_FORBIDDEN"),
        ("activation", "conda activate safe && pip install unsafe", "BOOTSTRAP_SHELL_CONTROL_FORBIDDEN"),
    ],
)
def test_unsafe_bootstrap_text_fails_closed(kind: str, value: str, code: str) -> None:
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [{"type": kind, "value": value}]
    assert code in {item.code for item in validate_server_profile(profile)}
    with pytest.raises(BundleBlocked):
        _render_bootstrap(profile, _template())


def test_v1_duplicate_step_fails_closed() -> None:
    legacy = {"schema_version": 1, "modules": ["gromacs", "gromacs"]}
    assert "BOOTSTRAP_DUPLICATE" in {item.code for item in validate_server_profile(legacy)}


def test_frozen_lookup_resolves_every_required_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    template_root = tmp_path / "bundle_templates"
    template_root.mkdir()
    for name in _REQUIRED_BUNDLE_TEMPLATES:
        (template_root / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    resolved = _resolve_bundle_templates()
    assert set(resolved) == set(_REQUIRED_BUNDLE_TEMPLATES)
    assert all(path.parent == template_root for path in resolved.values())


def test_frozen_lookup_does_not_fall_back_to_source_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "bundle_templates").mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    with pytest.raises(BundleError, match="missing or unsafe"):
        _resolve_bundle_templates()


def test_explicit_resource_root_and_expected_type(tmp_path: Path) -> None:
    root = tmp_path / "approved"
    (root / "data").mkdir(parents=True)
    (root / "data/item.txt").write_text("ok", encoding="utf-8")
    assert locate_resource("data/item.txt", extra=[root]) == root / "data/item.txt"
    assert locate_resource("data", extra=[root], expected="directory") == root / "data"
    with pytest.raises(FileNotFoundError):
        locate_resource("data", extra=[root], expected="file")
    with pytest.raises(FileNotFoundError):
        locate_resource("data/item.txt", extra=[root], expected="directory")


def test_higher_priority_type_confusion_does_not_fall_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit = tmp_path / "explicit"
    frozen = tmp_path / "frozen"
    (explicit / "data/item.txt").mkdir(parents=True)
    (frozen / "data").mkdir(parents=True)
    (frozen / "data/item.txt").write_text("must not be selected", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(frozen), raising=False)
    with pytest.raises(FileNotFoundError, match="not an approved file"):
        locate_resource("data/item.txt", extra=[explicit])


def test_explicit_resource_root_file_is_rejected(tmp_path: Path) -> None:
    root_file = tmp_path / "not-a-root"
    root_file.write_text("file", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        locate_resource("data/item.txt", extra=[root_file])


def test_non_directory_ancestor_does_not_fall_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit = tmp_path / "explicit"
    frozen = tmp_path / "frozen"
    explicit.mkdir()
    (explicit / "data").write_text("not a directory", encoding="utf-8")
    (frozen / "data").mkdir(parents=True)
    (frozen / "data/item.txt").write_text("must not be selected", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(frozen), raising=False)
    with pytest.raises(FileNotFoundError, match="ancestor is not"):
        locate_resource("data/item.txt", extra=[explicit])


def test_dangling_symlink_ancestor_does_not_fall_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit = tmp_path / "explicit"
    frozen = tmp_path / "frozen"
    explicit.mkdir()
    try:
        (explicit / "data").symlink_to(tmp_path / "missing", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    (frozen / "data").mkdir(parents=True)
    (frozen / "data/item.txt").write_text("must not be selected", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(frozen), raising=False)
    with pytest.raises(ValueError, match="ancestor is unsafe"):
        locate_resource("data/item.txt", extra=[explicit])


@pytest.mark.parametrize(
    "unsafe",
    [
        "", ".", "data/./item", "data//item", "../outside", "data/../../outside",
        r"..\outside", r"C:\outside", "C:outside", "/outside",
    ],
)
def test_resource_lookup_rejects_lexical_escape(unsafe: str) -> None:
    with pytest.raises(ValueError):
        locate_resource(unsafe)


@pytest.mark.parametrize("unsafe", [r"..\outside", r"C:\outside", "C:outside", "/outside"])
def test_bundle_path_rejects_cross_platform_absolute_and_traversal(
    tmp_path: Path, unsafe: str,
) -> None:
    with pytest.raises(BundleError, match="safe relative"):
        _confined_path(tmp_path, unsafe)


def test_resource_and_bundle_paths_reject_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir(); outside.mkdir()
    (outside / "value.txt").write_text("outside", encoding="utf-8")
    link = root / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError, match="escapes approved root"):
        locate_resource("link/value.txt", extra=[root])
    with pytest.raises(BundleError, match="escapes"):
        _confined_path(root, "link/value.txt")
