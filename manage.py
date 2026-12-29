#!/usr/bin/env python
"""billrecon 管理入口（与 Django 工程标准 manage.py 同构）。"""
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "billrecon.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "Django 未安装：先按 TASK §6 用 vendor/wheels 离线建 venv。"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
