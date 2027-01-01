"""Defaults for the trusted (base commit) view. The runner's TrustedView overrides them when a trusted root is given."""


class TrustDefaults:
    trusted_checks = None  # {id: check} the runner discovered from the trusted root; None = unknown
    checkout_roots = ()  # extra directories that count as the checkout
    can_verify_runs = False  # True when run_info asks GitHub
    has_trusted_root = False  # True when trusted_read reads a base checkout
    repo = None  # OWNER/NAME of the repository under check, when known

    def low_risk_problem(self, low, params, entries):
        """None when the change itself confirms a low-risk tier (see lib.qa_tier), else why not. Offline: never."""
        return "the change cannot be read from here"

    def trusted_read(self, path):
        return None

    def trusted_list(self, prefix):
        return []

    def run_info(self, owner, repo, run_id):
        return None

    def thread_texts(self, repo, number):
        """Body and comment texts of issue or PR `number` of `repo`, or None when it does not exist (offline: None)."""
        return None
