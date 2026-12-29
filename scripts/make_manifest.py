#!/usr/bin/env python
"""生成 MANIFEST.sha256：对 git 索引中除 MANIFEST.sha256 外的所有文件计算 SHA-256。"""
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "MANIFEST.sha256"


def tracked_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=str(ROOT), capture_output=True).stdout
    files = [p.decode("utf-8") for p in out.split(b"\0") if p]
    return sorted(f for f in files if f != "MANIFEST.sha256")


def main():
    lines = []
    for rel in tracked_files():
        # 取 git 索引里的 blob（已按 .gitattributes 规范为 LF），而不是工作树字节：
        # 这样 Windows 上工作树偶发 CRLF 不会造成 fresh clone 的 MANIFEST 误报。
        data = subprocess.run(
            ["git", "show", f":{rel}"], cwd=str(ROOT), capture_output=True, check=True
        ).stdout
        digest = hashlib.sha256(data).hexdigest()
        lines.append(digest + "  " + rel)
    TARGET.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    print("manifest entries:", len(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
