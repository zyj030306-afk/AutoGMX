"""Windows GUI for exporting a thin Linux/HPC execution handoff."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .safe_inputs import WheelSafeComboBox, WheelSafeSpinBox

from server.portable_bundle import (
    BundleError,
    canonical_server_profile,
    default_server_profile,
    export_execution_bundle,
    validate_server_profile,
)
from workflow.config import load_yaml


class LinuxExportDialog(QDialog):
    """Show scientific/execution summaries and export one new-run archive."""

    def __init__(self, config_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Linux / HPC 任务导出")
        self.resize(760, 720)
        self.config_path = Path(config_path).expanduser().resolve()
        self.result_payload: dict[str, Any] | None = None
        self.config = load_yaml(self.config_path)
        project = self.config.get("project", {}) if isinstance(self.config, Mapping) else {}
        project_name = str(project.get("name") or self.config_path.parent.name)
        self.default_archive = self.config_path.parent.parent / f"{project_name}-linux-job.tar.gz"

        self.output_edit = QLineEdit(str(self.default_archive))
        output_browse = QPushButton("选择…")
        output_browse.clicked.connect(self._choose_output)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(output_browse)

        self.profile_path_edit = QLineEdit()
        profile_browse = QPushButton("读取 Profile…")
        profile_browse.clicked.connect(self._choose_profile)
        profile_row = QHBoxLayout()
        profile_row.addWidget(self.profile_path_edit, 1)
        profile_row.addWidget(profile_browse)

        self.scheduler = WheelSafeComboBox()
        self.scheduler.addItem("Auto Detect", "auto")
        self.scheduler.addItem("Slurm", "slurm")
        self.scheduler.addItem("Local Linux", "local")
        self.scheduler.currentIndexChanged.connect(self._refresh_summary)
        self.python_edit = QLineEdit("auto")
        self.autogmx_edit = QLineEdit("auto")
        self.gromacs_edit = QLineEdit("auto")
        self.partition_edit = QLineEdit()
        self.queue_edit = QLineEdit()
        self.account_edit = QLineEdit()
        self.qos_edit = QLineEdit()
        self.constraint_edit = QLineEdit()
        self.reservation_edit = QLineEdit()
        self.memory_edit = QLineEdit()
        self.memory_edit.setPlaceholderText("例如 16G 或 16384M")
        self.walltime_edit = QLineEdit()
        self.walltime_edit.setPlaceholderText("例如 24:00:00")
        self.gpu_style = WheelSafeComboBox()
        for label, value in (
            ("GRES（默认）", "gres"), ("--gpus", "gpus"),
            ("--gpus-per-node", "gpus-per-node"), ("Custom", "custom"),
        ):
            self.gpu_style.addItem(label, value)
        self.nodes = WheelSafeSpinBox()
        self.nodes.setRange(1, 1024)
        self.nodes.setValue(1)
        self.mpi_ranks = WheelSafeSpinBox()
        self.mpi_ranks.setRange(1, 4096)
        self.mpi_ranks.setValue(1)
        self.openmp_threads = WheelSafeSpinBox()
        self.openmp_threads.setRange(1, 4096)
        self.openmp_threads.setValue(1)
        self.gpu_count = WheelSafeSpinBox()
        self.gpu_count.setRange(0, 256)
        self.bootstrap_edit = QPlainTextEdit()
        self.bootstrap_edit.setPlaceholderText(
            "每行一个已确认的命令，例如：\nmodule load cuda/12\nsource /opt/autogmx/env.sh"
        )
        self.bootstrap_edit.setMaximumHeight(110)
        self.environment_edit = QPlainTextEdit()
        self.environment_edit.setPlaceholderText("每行一个要 source 的环境脚本路径")
        self.environment_edit.setMaximumHeight(80)

        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.summary.setMinimumHeight(250)

        form = QFormLayout()
        form.addRow("输出 tar.gz", output_row)
        form.addRow("读取 Server Profile（可选）", profile_row)
        form.addRow("Scheduler", self.scheduler)
        form.addRow("Python executable", self.python_edit)
        form.addRow("AutoGMX root", self.autogmx_edit)
        form.addRow("GROMACS executable", self.gromacs_edit)
        form.addRow("Partition / Queue", self._pair(self.partition_edit, self.queue_edit))
        form.addRow("Account / QoS", self._pair(self.account_edit, self.qos_edit))
        form.addRow("Constraint / Reservation", self._pair(self.constraint_edit, self.reservation_edit))
        form.addRow("Nodes / MPI ranks", self._pair(self.nodes, self.mpi_ranks))
        form.addRow("OpenMP / GPU count", self._pair(self.openmp_threads, self.gpu_count))
        form.addRow("Memory / Walltime", self._pair(self.memory_edit, self.walltime_edit))
        form.addRow("GPU resource style", self.gpu_style)
        form.addRow("已确认的 bootstrap commands", self.bootstrap_edit)
        form.addRow("环境脚本（逐行）", self.environment_edit)

        self.save_profile_button = QPushButton("另存为 Server Profile…")
        self.save_profile_button.clicked.connect(self._save_profile)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.addButton("导出", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.rejected.connect(self.reject)
        self.export_button.clicked.connect(self._export)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("导出前摘要（科学配置与目标执行配置分离；不会运行参数化、QM、grompp、MD 或提交作业）"))
        layout.addWidget(self.summary)
        layout.addLayout(form)
        layout.addWidget(self.save_profile_button)
        layout.addWidget(self.buttons)
        self._refresh_summary()

    @staticmethod
    def _pair(left, right) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(left)
        row.addWidget(right)
        return row

    def _choose_output(self) -> None:
        selected, _ = QFileDialog.getSaveFileName(
            self, "导出 Linux/HPC 任务", self.output_edit.text(), "GZip tar archive (*.tar.gz)",
        )
        if selected:
            self.output_edit.setText(selected)

    def _choose_profile(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self, "读取 Server Profile", str(self.config_path.parent), "YAML (*.yaml *.yml)",
        )
        if not selected:
            return
        try:
            profile = canonical_server_profile(load_yaml(Path(selected)))
            diagnostics = validate_server_profile(profile)
            blockers = [item.message for item in diagnostics if item.severity == "BLOCK"]
            if blockers:
                raise BundleError("；".join(blockers))
            self.profile_path_edit.setText(selected)
            self._load_profile_values(profile)
        except Exception as exc:  # noqa: BLE001 - GUI boundary
            QMessageBox.critical(self, "Server Profile 无效", str(exc))

    def _load_profile_values(self, profile: Mapping[str, Any]) -> None:
        # Profile migration and bootstrap ordering belong to the portable
        # exporter.  The GUI only renders the canonical schema-v2 result.
        profile = canonical_server_profile(profile)
        self.scheduler.setCurrentIndex(max(0, self.scheduler.findData(str(profile.get("scheduler") or "auto"))))
        python = profile.get("python", {}) if isinstance(profile.get("python"), Mapping) else {}
        autogmx = profile.get("autogmx", {}) if isinstance(profile.get("autogmx"), Mapping) else {}
        gromacs = profile.get("gromacs", {}) if isinstance(profile.get("gromacs"), Mapping) else {}
        resources = profile.get("resources", {}) if isinstance(profile.get("resources"), Mapping) else {}
        self.python_edit.setText(str(python.get("executable") or "auto"))
        self.autogmx_edit.setText(str(autogmx.get("root") or "auto"))
        self.gromacs_edit.setText(str(gromacs.get("executable") or "auto"))
        self.partition_edit.setText(str(resources.get("partition") or ""))
        self.queue_edit.setText(str(resources.get("queue") or ""))
        self.account_edit.setText(str(resources.get("account") or ""))
        self.qos_edit.setText(str(resources.get("qos") or ""))
        self.constraint_edit.setText(str(resources.get("constraint") or ""))
        self.reservation_edit.setText(str(resources.get("reservation") or ""))
        self.memory_edit.setText(str(resources.get("memory") or resources.get("memory_mb") or ""))
        self.walltime_edit.setText(str(resources.get("walltime") or resources.get("walltime_seconds") or ""))
        self.gpu_style.setCurrentIndex(max(0, self.gpu_style.findData(str(resources.get("gpu_resource_style") or "gres"))))
        for widget, key, minimum in (
            (self.nodes, "nodes", 1), (self.mpi_ranks, "mpi_ranks", 1),
            (self.openmp_threads, "openmp_threads", 1), (self.gpu_count, "gpu_count", 0),
        ):
            try:
                widget.setValue(max(minimum, int(resources.get(key, widget.value()))))
            except (TypeError, ValueError):
                pass
        bootstrap = profile.get("bootstrap", {}) if isinstance(profile.get("bootstrap"), Mapping) else {}
        rendered_steps: list[str] = []
        if isinstance(bootstrap.get("steps"), list):
            for step in bootstrap["steps"]:
                if not isinstance(step, Mapping):
                    continue
                kind, value = str(step.get("type") or ""), str(step.get("value") or "")
                if not value.strip():
                    continue
                prefix = {
                    "module": "module load ",
                    "module_init": "module-init-source ",
                    "environment_script": "source ",
                }.get(kind, "")
                rendered_steps.append(prefix + value)
        self.bootstrap_edit.setPlainText("\n".join(rendered_steps))
        self.environment_edit.clear()
        self._refresh_summary()

    def _build_profile(self) -> dict[str, Any]:
        profile = default_server_profile()
        profile["scheduler"] = str(self.scheduler.currentData() or "auto")
        profile["python"]["executable"] = self.python_edit.text().strip() or "auto"
        profile["autogmx"]["root"] = self.autogmx_edit.text().strip() or "auto"
        profile["gromacs"]["executable"] = self.gromacs_edit.text().strip() or "auto"
        profile["resources"].update({
            "partition": self.partition_edit.text().strip(),
            "queue": self.queue_edit.text().strip(),
            "account": self.account_edit.text().strip(),
            "qos": self.qos_edit.text().strip(),
            "constraint": self.constraint_edit.text().strip(),
            "reservation": self.reservation_edit.text().strip(),
            "nodes": self.nodes.value(),
            "mpi_ranks": self.mpi_ranks.value(),
            "openmp_threads": self.openmp_threads.value(),
            "gpu_count": self.gpu_count.value(),
            "memory": self.memory_edit.text().strip(),
            "walltime": self.walltime_edit.text().strip(),
            "gpu_resource_style": str(self.gpu_style.currentData() or "gres"),
        })
        lines = [line.strip() for line in self.bootstrap_edit.toPlainText().splitlines() if line.strip()]
        steps: list[dict[str, str]] = []
        for line in lines:
            if line.startswith("module load "):
                steps.append({"type": "module", "value": line[len("module load "):].strip()})
            elif line.startswith("module-init-source "):
                steps.append({"type": "module_init", "value": line[len("module-init-source "):].strip()})
            elif line.startswith("source "):
                steps.append({"type": "environment_script", "value": line[len("source "):].strip()})
            elif line.startswith(("conda activate ", "mamba activate ", "micromamba activate ")):
                steps.append({"type": "activation", "value": line})
            else:
                steps.append({"type": "command", "value": line})
        steps.extend(
            {"type": "environment_script", "value": line.strip()}
            for line in self.environment_edit.toPlainText().splitlines() if line.strip()
        )
        profile["bootstrap"] = {"steps": steps}
        return profile

    def _save_profile(self) -> None:
        selected, _ = QFileDialog.getSaveFileName(
            self, "保存 Server Profile", str(self.config_path.parent / "server_profile.yaml"), "YAML (*.yaml)",
        )
        if not selected:
            return
        try:
            import yaml
            profile = self._build_profile()
            diagnostics = validate_server_profile(profile)
            blockers = [item.message for item in diagnostics if item.severity == "BLOCK"]
            if blockers:
                raise BundleError("；".join(blockers))
            Path(selected).write_text(yaml.safe_dump(profile, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
            self.profile_path_edit.setText(selected)
            QMessageBox.information(self, "已保存", f"Server Profile 已保存：\n{selected}")
        except Exception as exc:  # noqa: BLE001 - GUI boundary
            QMessageBox.critical(self, "保存失败", str(exc))

    def _scientific_summary(self) -> str:
        project = self.config.get("project", {}) if isinstance(self.config, Mapping) else {}
        forcefield = self.config.get("forcefield", {}) if isinstance(self.config, Mapping) else {}
        environment = self.config.get("environment", {}) if isinstance(self.config, Mapping) else {}
        simulation = self.config.get("simulation", {}) if isinstance(self.config, Mapping) else {}
        heme = self.config.get("heme", {}) if isinstance(self.config, Mapping) else {}
        centers = heme.get("centers", {}) if isinstance(heme, Mapping) else {}
        lines = [
            "Scientific configuration",
            f"Project: {project.get('name', self.config_path.parent.name)}",
            f"Protein force field: {forcefield.get('protein', 'unknown')}",
            f"pH: {environment.get('ph', 'unknown')}",
            f"Salt: {json.dumps(environment.get('salt', {}), ensure_ascii=False)}",
            f"Box: {json.dumps(self.config.get('box', {}), ensure_ascii=False)}",
            f"Production: {simulation.get('production_time_ns', 'unknown')} ns; replicas={simulation.get('replicas', 'unknown')}",
            f"P450/heme centers: {len(centers) if isinstance(centers, Mapping) else 0}",
        ]
        if isinstance(centers, Mapping):
            for center_id, center in centers.items():
                if isinstance(center, Mapping):
                    lines.append(
                        f"  {center_id}: type={center.get('heme_type')} oxidation={center.get('oxidation_state')} "
                        f"spin={center.get('spin_state')} route={center.get('route')} axial={center.get('axial_ligands')}"
                    )
        return "\n".join(lines)

    def _refresh_summary(self) -> None:
        profile = self._build_profile()
        execution = [
            "",
            "Execution target",
            f"Scheduler: {profile['scheduler']}",
            f"Partition/queue: {profile['resources']['partition']} / {profile['resources']['queue']}",
            f"Account/QoS: {profile['resources']['account']} / {profile['resources']['qos']}",
            f"Nodes/MPI/OpenMP/GPU: {profile['resources']['nodes']} / {profile['resources']['mpi_ranks']} / {profile['resources']['openmp_threads']} / {profile['resources']['gpu_count']}",
            f"Memory/Walltime: {profile['resources']['memory']} / {profile['resources']['walltime']}",
            f"Python: {profile['python']['executable']}",
            f"AutoGMX: {profile['autogmx']['root']}",
            f"GROMACS: {profile['gromacs']['executable']}",
            "Bootstrap commands:",
            *(
                f"  [{step['type']}] {step['value']}"
                for step in profile["bootstrap"].get("steps", [])
            ),
            "",
            "Target environment: NOT YET VERIFIED (run bash run.sh --check on Linux/HPC)",
        ]
        self.summary.setPlainText(self._scientific_summary() + "\n" + "\n".join(execution))

    def _export(self) -> None:
        try:
            profile = self._build_profile()
            diagnostics = validate_server_profile(profile)
            blockers = [item.message for item in diagnostics if item.severity == "BLOCK"]
            if blockers:
                raise BundleError("；".join(blockers))
            output = Path(self.output_edit.text().strip()).expanduser()
            if not output.name.endswith(".tar.gz"):
                output = output.with_name(output.name + ".tar.gz")
            result = export_execution_bundle(self.config_path, output, profile, mode="new-run")
            self.result_payload = result.to_dict()
            QMessageBox.information(
                self,
                "Linux/HPC 任务已生成",
                f"Bundle: {result.archive_path}\n\n科学配置：PASS\n输入收集：PASS\n路径可移植性：PASS\n"
                "Manifest：PASS\nSHA256：PASS\n目标 Linux 环境：NOT YET VERIFIED\n\n"
                "请上传后运行：bash run.sh --check",
            )
            self.accept()
        except (BundleError, OSError, ValueError) as exc:
            QMessageBox.critical(self, "BLOCK EXPORT", str(exc))


__all__ = ["LinuxExportDialog"]
