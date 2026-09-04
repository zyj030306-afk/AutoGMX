"""Machine-readable Python environment probe, executed inside the private env."""

from __future__ import annotations

import json

from .verification import check_python_environment


def main() -> int:
    checks = check_python_environment()
    print(json.dumps([item.to_dict() for item in checks], ensure_ascii=False))
    return 0 if all(item.ok for item in checks if item.required) else 2


if __name__ == "__main__":
    raise SystemExit(main())
