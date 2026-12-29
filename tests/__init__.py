"""
Unit tests. Run them all from the repository root with "python -m unittest".

The modules in source/ import each other by bare name, so source/ has to be on the path.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'source'))
