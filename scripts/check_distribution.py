"""Check a standalone SDK installation and rebuild the source distribution."""
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.check.distribution import check_distribution


if __name__ == '__main__':
    with TemporaryDirectory(prefix='lite3 installed SDK ') as workspace:
        check_distribution(Path(workspace))
