"""Every check name the merge bot and release report require is still reported by a workflow of this repository (#393)."""
import json
import os
import unittest

from botvaerk_checks.lib import rules

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WF_DIR = ".github/workflows"
KEYS = ("pr_checks", "tested_checks", "protected_required_checks")


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def repo_workflows():
    return {n: read(f"{WF_DIR}/{n}") for n in sorted(os.listdir(os.path.join(ROOT, WF_DIR)))}


def contexts(workflows, name):
    """Check names the jobs of one workflow report: `name:` or the job id, `<caller> / <job>` for a local reusable workflow."""
    out = set()
    for job_id, job in rules.load_workflow(workflows[name])["jobs"].items():
        label = str(job.get("name", job_id)).strip("\"'")
        uses = str(job.get("uses", ""))
        if uses.startswith(f"./{WF_DIR}/"):
            out |= {f"{label} / {x}" for x in contexts(workflows, uses.rsplit("/", 1)[1])}
        else:
            out.add(label)
    return out


def required(workflows, config):
    """(where, check name) for every required check name: merge-bot.yml's lists and config.json release_report.checks."""
    out = {("config.json release_report", name) for name in config["release_report"]["checks"].values()}
    for job in rules.load_workflow(workflows["merge-bot.yml"])["jobs"].values():
        out |= {(key, line.strip()) for key in KEYS for line in job["with"].get(key, "").splitlines() if line.strip()}
    return out


def missing(workflows, config):
    # a reusable-*.yml reports nothing by itself, only through a caller
    reported = set().union(*(contexts(workflows, n) for n in workflows if not n.startswith("reusable-")))
    return sorted((where, name) for where, name in required(workflows, config) if name not in reported)


class RequiredCheckNames(unittest.TestCase):
    def setUp(self):
        self.workflows = repo_workflows()
        self.config = json.loads(read(".botvaerk/config.json"))

    def test_every_required_check_name_exists(self):
        self.assertEqual({where for where, _ in required(self.workflows, self.config)}, {*KEYS, "config.json release_report"})
        self.assertEqual(missing(self.workflows, self.config), [])

    def test_renaming_a_required_job_is_caught(self):
        renames = {  # file, the line that names the job -> a required check name that is then gone
            ("pr-checks.yml", "\n    name: repo checks\n"): "repo checks",
            ("pr-checks.yml", "\n    name: merge-bot-env-only\n"): "merge-bot-env-only",
            ("pr-changelog-fragments.yml", "\n    name: changelog fragments\n"): "changelog fragments",
            ("pr-own-checks.yml", "\n    name: own checks\n"): "own checks / toolkit pr",
            ("reusable-toolkit-pr.yml", "\n    name: toolkit pr\n"): "own checks / toolkit pr",
            ("security-secret-scan.yml", "\n    name: gitleaks\n"): "gitleaks",
            ("pr-branch-policy.yml", "\n    name: branch policy\n"): "branch policy",
            ("merge-gate.yml", "\n  gate:\n"): "gate / merge-gate",
            ("reusable-merge-gate.yml", "\n    name: merge-gate\n"): "gate / merge-gate",
        }
        self.assertEqual(set(renames.values()), {name for _, name in required(self.workflows, self.config)})
        for (file_name, line), check in renames.items():
            with self.subTest(file=file_name, check=check):
                self.assertIn(line, self.workflows[file_name])
                renamed = line.rstrip(":\n") + "-renamed" + line[len(line.rstrip(":\n")):]
                changed = {**self.workflows, file_name: self.workflows[file_name].replace(line, renamed)}
                self.assertIn(check, {name for _, name in missing(changed, self.config)})


if __name__ == "__main__":
    unittest.main()
