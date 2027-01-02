"""The old entry point of the merge bot: the workflow file of before the rename, and a run of it that is still under way,
start `python3 -m botvaerk_next`. Remove in 2.0."""
import sys

from botvaerk_merge.__main__ import main

sys.exit(main())
