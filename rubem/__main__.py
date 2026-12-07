import sys

from rubem.cli import _run_cli

if __name__ == "__main__":
    arguments = sys.argv[1:]
    module_command = ["-m", "rubem", *arguments]
    # runpy can execute this module inside a host with its own interpreter arguments.
    invocation = (
        sys.orig_argv if sys.orig_argv[-len(module_command) :] == module_command else sys.argv
    )
    _run_cli(arguments, invocation)
