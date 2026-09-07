"""Audited, process-local output sink for explicitly requested console jobs."""
from __future__ import annotations

import json
import logging
import sys
import threading
import uuid
from datetime import datetime, timezone

from .project_lock import confined


class ConsoleSession(logging.Handler):
    def __init__(self, root, config_path, operation):
        super().__init__()
        self.root = root
        directory = confined(root, root / 'logs/console_sessions')
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex + '.json')
        self.log_path = self.path.with_suffix('.log')
        self.log_handle = self.log_path.open('x', encoding='utf-8')
        self.output_lock = threading.Lock()
        self.data = {'operation': operation, 'config': str(config_path), 'project_root': str(root),
                     'started_utc': datetime.now(timezone.utc).isoformat(), 'exit_code': None,
                     'log_path': str(self.log_path)}
        self._save()

    def _save(self):
        temp = self.path.with_suffix('.tmp')
        temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(self.path)

    def emit(self, record):
        with self.output_lock:
            self.log_handle.write(record.getMessage() + '\n')
            self.log_handle.flush()

    def output(self, stream, text):
        with self.output_lock:
            prefix = f'[{datetime.now().strftime("%H:%M:%S")} {stream}] '
            message = prefix + text
            self.log_handle.write(message)
            self.log_handle.flush()
            sys.stdout.write(message)
            sys.stdout.flush()

    def start(self):
        from . import runner
        self.previous = runner.CONSOLE_OUTPUT
        runner.CONSOLE_OUTPUT = self.output
        logging.getLogger().addHandler(self)
        print(f'控制台会话：{self.log_path}', flush=True)

    def finish(self, code):
        from . import runner
        runner.CONSOLE_OUTPUT = self.previous
        logging.getLogger().removeHandler(self)
        self.data.update(exit_code=code, finished_utc=datetime.now(timezone.utc).isoformat())
        try:
            self._save()
        finally:
            self.log_handle.close()
            super().close()
