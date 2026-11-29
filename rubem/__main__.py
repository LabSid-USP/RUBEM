import sys

from rubem.cli import _run_cli

if __name__ == "__main__":
    _run_cli(sys.argv[1:], sys.orig_argv)
