"""Portable offline checks. Run with Python 3.8+; no Make or Bash is required."""
import argparse
import ast
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--syntax-only", action="store_true", help="skip the unit tests")
    parser.add_argument("--shell", action="store_true", help="also check remote Bash syntax (requires Bash)")
    parser.add_argument("--device-syntax", action="store_true", help="check robot Python 3.8 syntax and standalone arm worker Python 3.6 syntax (use Python 3.8-3.12)")
    args = parser.parse_args()
    if not (ROOT / "lite3/__init__.py").is_file():
        parser.error("Cannot find the lite3 package")
    if args.device_syntax:
        if sys.version_info >= (3, 13):
            parser.error("Use Python 3.8-3.12 to check Python 3.6 syntax")
        sources = sorted((ROOT / "lite3").rglob("*.py"))
        grammar = (3, 8)
        worker = ROOT / "lite3/server/arm/worker.py"
        ast.parse(worker.read_text(encoding="utf-8"), filename=str(worker), feature_version=(3, 6))
        print("PASS: standalone arm worker Python 3.6 syntax", flush=True)
    else:
        sources = [path for folder in ("lite3", "scripts", "tests") for path in sorted((ROOT / folder).rglob("*.py"))]
        grammar = (3, 8)
    for path in sources:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=grammar)
    print("PASS: Python {}.{} syntax ({} files)".format(*grammar, len(sources)), flush=True)
    if args.shell:
        bash = shutil.which("bash")
        if not bash:
            parser.error("--shell requires Bash; omit it for native Windows checks")
        for folder in ("lite3/deployment/remote_helpers", "tests/fixtures"):
            for path in sorted((ROOT / folder).glob("*.sh")):
                subprocess.run([bash, "-n", str(path)], check=True)
        print("PASS: remote Bash syntax", flush=True)
    if not args.device_syntax and not args.syntax_only:
        return subprocess.call([sys.executable, "-B", str(ROOT / "scripts/test_core.py")], cwd=str(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
