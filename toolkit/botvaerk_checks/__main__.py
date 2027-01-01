import sys

from . import doctor, pr_info
from .runner import main

args = sys.argv[1:]
COMMANDS = {"doctor": doctor.main, "pr-info": pr_info.main}
sys.exit(COMMANDS[args[0]](args[1:]) if args[:1] and args[0] in COMMANDS else main(args))
