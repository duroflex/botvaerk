"""Defaults for the trusted (base commit) view. The runner's TrustedView overrides them when a trusted root is given."""


class TrustDefaults:
    trusted_checks = None  # {id: check} the runner discovered from the trusted root; None = unknown
    checkout_roots = ()  # extra directories that count as the checkout
    can_verify_runs = False  # True when run_info asks GitHub

    def trusted_read(self, path):
        return None

    def trusted_list(self, prefix):
        return []

    def run_info(self, owner, repo, run_id):
        return None
