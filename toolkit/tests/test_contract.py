import os
import socket
import unittest
from unittest import mock

from botvaerk_checks import roles, runner
from botvaerk_checks.api import Result, Status
from botvaerk_checks.context.fixture import FixtureContext


def no_network(*a, **k):
    raise AssertionError("network access attempted")


def _instance_attrs(cls):
    import inspect
    import re
    src = inspect.getsource(cls.__init__) if "__init__" in vars(cls) else ""
    return set(re.findall(r"self\.(\w+)\s*=", src))

def owner_problem(check):
    owner = getattr(check, "owner", None)
    if not owner:
        return f"{check.id} has no owner"
    if owner not in roles.ROLE_IDS:
        return f"{check.id} has unknown owner '{owner}'"
    return None


class ContractTest(unittest.TestCase):
    def test_every_check_honours_contract(self):
        checks = runner.discover(project_dir=None)
        self.assertTrue(checks)
        proj = os.environ.get("BOTVAERK_PROJECT_CHECKS")
        if proj is None and os.path.isdir(".botvaerk/checks"):
            proj = ".botvaerk/checks"
        if proj:
            checks = runner.discover(project_dir=proj)
        with mock.patch.object(socket, "socket", no_network), \
                mock.patch.object(socket, "create_connection", no_network):
            for c in checks:
                with self.subTest(check=c.id):
                    self.assertRegex(c.id, r"^[a-z]+\.[a-z0-9-]+$")
                    self.assertEqual(owner_problem(c), None)
                    r = c.run(FixtureContext())
                    self.assertIsInstance(r, Result)
                    self.assertEqual(r.check_id, c.id)
                    self.assertIn(r.status, (Status.PASS, Status.FAIL, Status.SKIP))
                    if r.status is Status.SKIP:
                        self.assertTrue(any(f.strip() for f in r.findings))

    def test_contexts_share_attribute_names(self):
        from typing import get_type_hints

        from botvaerk_checks.api import Context
        from botvaerk_checks.context.github import GitHubContext
        from botvaerk_checks.context.local import LocalContext
        facets = set(get_type_hints(Context)) | {"read"}
        for cls in (FixtureContext, LocalContext, GitHubContext):
            with self.subTest(context=cls.__name__):
                for name in facets:
                    self.assertTrue(hasattr(cls, name) or name in _instance_attrs(cls), f"{cls.__name__} lacks {name}")

    def test_every_builtin_check_has_a_test_file(self):
        here = os.path.dirname(os.path.abspath(__file__))
        cdir = os.path.join(here, "..", "botvaerk_checks", "checks")
        for f in sorted(os.listdir(cdir)):
            if f.endswith(".py") and not f.startswith("_"):
                with self.subTest(check=f):
                    self.assertTrue(os.path.isfile(os.path.join(here, f"test_{f[:-3]}.py")),
                                    f"missing toolkit/tests/test_{f[:-3]}.py")

    def test_every_builtin_check_has_a_valid_owner(self):
        checks = runner.discover(project_dir=None)
        self.assertTrue(checks)
        for c in checks:
            with self.subTest(check=c.id):
                self.assertIn(getattr(c, "owner", None), roles.ROLE_IDS)

    def test_roles_are_the_eight_with_descriptions(self):
        self.assertEqual([n for n, _ in roles.ROLES],
                         ["product-owner", "ux", "developer", "sre", "architect", "compliance", "qa", "flow"])
        self.assertTrue(all(d.strip() for _, d in roles.ROLES))

    def test_every_role_has_one_unique_tag_and_no_extras(self):
        self.assertEqual(set(roles.ROLE_TAGS), roles.ROLE_IDS)
        tags = list(roles.ROLE_TAGS.values()) + [roles.SPANS_ROLES_TAG]
        self.assertTrue(all(t.strip() for t in tags))
        self.assertEqual(len(set(tags)), len(tags))

    def test_ownerless_or_unknown_owner_check_fails_contract(self):
        class Ownerless:
            id = "project.fake"

        class Stranger(Ownerless):
            owner = "wizard"

        class Good(Ownerless):
            owner = "flow"

        self.assertIn("no owner", owner_problem(Ownerless()))
        self.assertIn("unknown owner", owner_problem(Stranger()))
        self.assertIsNone(owner_problem(Good()))
