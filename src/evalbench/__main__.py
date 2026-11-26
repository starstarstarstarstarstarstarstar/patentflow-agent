"""Lets `python -m evalbench ...` do what the installed `evalbench` command does.

When Python is asked to run a PACKAGE (`python -m evalbench`), it looks for a file with
exactly this name inside the package and runs it. Without the file it stops with
"No module named evalbench.__main__".

There is no logic here on purpose. The command `evalbench` is declared in `pyproject.toml` as
`evalbench.cli:main`, and this file calls the same function, so the two cannot drift apart.
"""

import sys

from evalbench.cli import main

# No `if __name__ == "__main__":` guard is needed in a file called `__main__.py`, but it is
# kept: it stops the command from running if some tool merely IMPORTS this file to look at it.
if __name__ == "__main__":
    # sys.exit hands main()'s return value to the shell as the exit code (0 = fine).
    sys.exit(main())
