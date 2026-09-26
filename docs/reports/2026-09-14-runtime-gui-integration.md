# Runtime GUI integration

The project-triggered WSL ligand installer now uses _runtime_process, separate
from the project QProcess and OwnedWorkflowProcess tracking. Runtime completion
does not enter the project-descendant wait gate. FailedToStart and nonzero exits
leave relevant capabilities failed; zero exit also requires the existing valid
installer PASS record.

can_edit_project is called by project saving. Installing runtime does not mark
has_active_workflow true. Dependent project starts wait during installation or
after a known failed/stale runtime; unrelated projects retain their previous
admission path. Repeated preflight on the same page joins the ongoing installer.
After installation, continuation reloads the latest saved config and does not
auto-start an old project after the active project changes.

The window cannot close while its installer is running, to avoid destroying a
live QProcess. Users can still edit/save project configuration.

Tests: dedicated offscreen GUI and existing preflight/foundation suite passed
30 cases before the final dependency/recovery adjustments. Updated tests stub
QProcess.start rather than the obsolete project-launch helper. The first legacy
run no longer intercepted the new installer path; that test harness was corrected
before rerunning. No successful real installer/WSL verification is claimed.

Remaining: this is the project-page installer path, not full cross-window/global
single-flight, persisted runtime reconciliation, or Linux PID/PGID/token tracking.
Other GUI workers and CLI admission still need the capability registry integration.
UNKNOWN capabilities outside this installation path retain existing workflow
preflight behavior; do not claim universal fail-closed capability admission.
Release archives predate these source changes.
