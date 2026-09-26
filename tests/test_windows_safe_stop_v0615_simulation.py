from __future__ import annotations

from workflow.simulation import MdrunInvocation, _mdrun_command


def test_mdrun_invocation_carries_safe_stop_metadata(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    item = MdrunInvocation(
        command=("gmx", "mdrun", "-deffnm", "md"), cwd=tmp_path,
        required_inputs=(), expected_outputs=(), stage="md", replica=2,
        run_id="run-123", checkpoint_paths=(checkpoint,),
    )

    assert (item.stage, item.replica, item.run_id) == ("md", 2, "run-123")
    assert item.checkpoint_paths == (checkpoint,)


def test_mdrun_invocation_defaults_and_continuation_flags_are_preserved(tmp_path):
    checkpoint = tmp_path / "npt.cpt"
    checkpoint.write_bytes(b"checkpoint")
    config = {"hardware": {"mpi_ranks": 1}, "runtime": {
        "gromacs_capabilities": {"mdrun_flags": {"cpi": True, "append": True}},
    }}

    item = MdrunInvocation(("gmx", "mdrun"), tmp_path, (), ())
    command = _mdrun_command("gmx", "npt", config, checkpoint)

    assert item.stage == "" and item.replica == 1 and item.run_id is None
    assert item.checkpoint_paths == ()
    assert command[command.index("-cpi") + 1] == checkpoint.name
    assert "-append" in command
