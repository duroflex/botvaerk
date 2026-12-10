import sys

from . import doctor
from .runner import main

args = sys.argv[1:]
sys.exit(doctor.main(args[1:]) if args[:1] == ["doctor"] else main(args))
