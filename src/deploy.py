"""Run the bundled Lite3 deployment script."""
import os
from pathlib import Path
import sys


def main():
    script = Path(__file__).resolve().parent / 'remote' / 'deploy.sh'
    os.execvp('bash', ['bash', str(script), *sys.argv[1:]])


if __name__ == '__main__':
    main()
