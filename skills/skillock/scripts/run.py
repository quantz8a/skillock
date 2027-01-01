#!/usr/bin/env python3
"""Run the skillock CLI bundled with this skill.

Skill-only installs (npx skills add, DSH plugin markets) copy just the skill
directory, without the repository or a pip install. The Python package under
../vendor is the copy that runs there. Requires Python 3.9+.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "vendor")))

from skillock.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
