"""The guards of examples/ops-runner: what it renders, for the example parameters and for an odd but valid set."""
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

from botvaerk_checks.lib import rules as workflow_rules

ROOT = Path(__file__).resolve().parents[2] / "examples" / "ops-runner"
spec = importlib.util.spec_from_file_location("ops_render", ROOT / "render.py")
render = importlib.util.module_from_spec(spec)
spec.loader.exec_module(render)

EXAMPLE = json.loads((ROOT / "params.example.json").read_text())
ODD = dict(
    EXAMPLE, repository="O-1/repo.name_x", trunk="release/next.1", workflow_path=".github/workflows/x.yml",
    audience="a.b/c:d", pool="p", runner_namespace="pool-ns", username="ci:operator", argo_namespace="gitops",
    protected_namespaces=["gitops", "kube-system", "infra"], job_namespaces=["jobs-a", "jobs-b"],
    restart_only_service_accounts=["watch/dog"], secrets_to_copy=["a/one", "b/two"], probe_namespace="apps",
    priority_class="low", image_pull_secret="pull", runner_image="reg.test/r@sha256:" + "a" * 64, workflow_name="Ops: Run", api_service_ip="10.96.0.1",
    paths={"ops-runner-setup.sh": "a/b/setup.sh", "ops_run.py": "run.py"})
SETS = {"example": EXAMPLE, "odd": ODD}
POLICIES = ["ops-agent-" + n for n in ("restart-only", "plain-jobs", "refresh-only", "protected-namespaces",
                                       "job-namespaces", "no-host")]


def files(params):
    return render.render(render.validate(dict(params)))


def text(params, name):
    return files(params)[name][1]


def code(s):
    return "\n".join(line for line in s.splitlines() if not line.lstrip().startswith("#"))


def rbac_rules(s):
    words = lambda v: {w.strip().strip('"') for w in v.split(",") if w.strip()}
    return [(words(g), words(r), words(v)) for g, r, v in re.findall(
        r"- apiGroups: \[(.*?)\]\s*\n\s*resources: \[(.*?)\]\s*\n\s*verbs: \[(.*?)\]", code(s), re.S)]


class Rendered(unittest.TestCase):
    def test_nothing_left_to_fill_and_no_value_is_built_in(self):
        for label, params in SETS.items():
            for name, (_, s) in files(params).items():
                self.assertNotIn("@@", s, f"{label} {name}")
                self.assertNotRegex(s, r"ADR \d|\(#\d+\)", f"{label} {name}")
        for name, (_, s) in files(ODD).items():   # nothing of the example set is written into a template
            for value in ("example-", "env-ops", "arc-runners-ops", "Env: Ops", "github:ops"):
                self.assertNotIn(value, s, f"{name} {value}")

    @unittest.skipIf(yaml is None, "PyYAML not installed")
    def test_yaml_parses(self):
        for label, params in SETS.items():
            for name, (_, s) in files(params).items():
                if name.endswith((".yml", ".yaml")):
                    with self.subTest(params=label, name=name):
                        self.assertTrue(all(isinstance(d, dict) for d in yaml.safe_load_all(s)))

    def test_no_forbidden_right(self):
        for params in SETS.values():
            s = text(params, "rbac.yaml")
            rules = rbac_rules(s.split("kind: ClusterRoleBinding")[0])
            self.assertEqual(len(rules), code(s).count("apiGroups: [\"") + len(re.findall(r"apiGroups: \[[a-z]", code(s))))
            for groups, resources, verbs in rules:
                self.assertNotIn("*", groups | resources | verbs)
                self.assertFalse(groups & {"rbac.authorization.k8s.io", "apiextensions.k8s.io"})
                self.assertFalse(resources & {"secrets", "pods/exec", "pods/attach", "pods/portforward", "pods/proxy",
                                              "pods/ephemeralcontainers", "nodes/proxy", "services/proxy",
                                              "serviceaccounts/token", "users", "groups", "applications/status"})
                self.assertFalse(verbs & {"impersonate", "bind", "escalate", "deletecollection"})
            writes = {(r, v) for _, resources, verbs in rules for r in resources for v in verbs - {"get", "list", "watch"}}
            self.assertEqual(writes, {
                ("pods", "delete"), ("deployments", "patch"), ("statefulsets", "patch"), ("jobs", "create"),
                ("jobs", "delete"), ("applications", "patch"), ("deployments/scale", "update"),
                ("deployments/scale", "patch"), ("statefulsets/scale", "update"), ("statefulsets/scale", "patch")})

    def test_every_admission_rule_is_present(self):
        for params in SETS.values():
            s = code(text(params, "admission.yaml"))
            for policy in POLICIES:
                self.assertEqual(s.count(f"name: {policy}\n"), 2, policy)   # policy and binding
            self.assertEqual(s.count("failurePolicy: Fail"), 6)
            self.assertEqual(s.count("validationActions: [Deny]"), 6)
            self.assertEqual(s.count("- expression:"), 36)
            for must in ("object.spec.template.spec == oldObject.spec.template.spec", "secretKeyRef", "secretRef",
                         "has(v.emptyDir) || has(v.configMap)", "object.spec == oldObject.spec", "!has(v.hostPath)",
                         "privileged.orValue(false)", "hostNetwork.orValue(false)", "hostPID.orValue(false)",
                         "hostIPC.orValue(false)", "hostPort.orValue(0) == 0", "restartedAt", "runAsNonRoot",
                         "object.operation == oldObject.operation"):
                self.assertIn(must, s)
        example, odd = text(EXAMPLE, "admission.yaml"), text(ODD, "admission.yaml")
        self.assertIn("request.resource.resource == 'jobs' && request.namespace in []\n", example)
        self.assertIn("request.namespace in ['jobs-a', 'jobs-b']\n", odd)
        self.assertIn("!(request.namespace in ['gitops', 'infra', 'kube-system'])", odd)
        self.assertIn("in ['ci:operator', 'system:serviceaccount:watch:dog']", odd)
        self.assertEqual(odd.count("request.userInfo.username == 'ci:operator'"), 5)
        self.assertNotIn("github:ops", "".join(t for _, t in files(ODD).values()))

    def test_claims_are_pinned(self):
        s = code(text(ODD, "github-oidc-auth.yaml"))
        ref = "O-1/repo.name_x/.github/workflows/x.yml@refs/heads/release/next.1"
        self.assertEqual(re.findall(r'expression: "(.*)"', s), [
            "claims.repository == 'O-1/repo.name_x'",
            "claims.repository_id == '123456789' && claims.repository_owner_id == '1234567'",
            f"claims.job_workflow_ref == '{ref}'", f"claims.workflow_ref == '{ref}'",
            "claims.ref == 'refs/heads/release/next.1' && claims.event_name == 'workflow_dispatch'", "'ci:operator'"])
        self.assertIn("\nanonymous:\n  enabled: false\n", s)
        self.assertIn("        - a.b/c:d\n", s)

    def test_workflow(self):
        for params in SETS.values():
            wf = text(params, "workflow.yml")
            self.assertIn("\npermissions: {}\n", wf)
            self.assertIn(f"if: github.ref == 'refs/heads/{params['trunk']}'\n", wf)
            self.assertIn(f"runs-on: {params['pool']} ", wf)
            self.assertIn("  cancel-in-progress: false\n  queue: max\n", wf)
            self.assertNotRegex(wf, r"run:.*\$\{\{")
            doc = workflow_rules.load_workflow(wf)
            self.assertEqual(workflow_rules._triggers(doc["on"]), {"workflow_dispatch"})
            for ref in re.findall(r"uses: (\S+)", wf):
                self.assertRegex(ref, r"@[0-9a-f]{40}$")

    def test_runner_pool(self):
        for params in SETS.values():
            values = code(text(params, "runner-values.yaml"))
            self.assertIn("automountServiceAccountToken: false", values)
            self.assertIn("maxRunners: 1 ", values)
            for never in ("hostPath", "hostNetwork", "hostPID", "privileged: true", "allowPrivilegeEscalation: true"):
                self.assertNotIn(never, values)
            net = text(params, "networkpolicy.yaml")
            self.assertIn("policyTypes: [Ingress, Egress]", net)
            self.assertIn(f"namespace: {params['runner_namespace']}\n", net)
        self.assertNotIn("imagePullSecrets", text(EXAMPLE, "runner-values.yaml"))
        self.assertNotIn("priorityClassName", text(EXAMPLE, "runner-values.yaml"))
        self.assertIn("    priorityClassName: low\n    imagePullSecrets: [{ name: pull }]\n", text(ODD, "runner-values.yaml"))
        self.assertNotIn("job-networkpolicy.yaml", files(EXAMPLE))
        jobs = text(ODD, "job-networkpolicy.yaml")
        self.assertEqual(re.findall(r"namespace: (jobs-\w)", jobs), ["jobs-a", "jobs-b"])


class Parameters(unittest.TestCase):
    def refused(self, **change):
        with self.assertRaises(render.Invalid, msg=change):
            render.validate({**EXAMPLE, **change})

    def test_injections_are_refused(self):
        payloads = ["a'b", 'a"b', "a\nb", "a\n", "a b c'", "$(id)", "a;b", "x}}", "@@TRUNK@@", "", 1, None, ["a"]]
        strings = [*render.STRINGS, "username", "argo_namespace", "probe_namespace", "api_service_ip", "workflow_name"]
        for key in strings:
            for bad in payloads:
                self.refused(**{key: bad})
        for key in render.LISTS:
            for bad in ("a'] || true || ['", "a\nb", "a b", 1):
                self.refused(**{key: [bad]})
            self.refused(**{key: "kube-system"})
        for bad in ("../x", "/etc/x", "a/../b", "a b", "a'b", "x\n", ".git/hooks/x", "-x", ".github/workflows/a.yml"):
            self.refused(paths={"ops_run.py": bad})

    def test_rules_between_parameters(self):
        self.refused(username="system:admin")
        self.refused(protected_namespaces=["kube-system"])
        self.refused(protected_namespaces=["argocd"])
        self.refused(job_namespaces=["argocd"])
        self.refused(job_namespaces=["arc-runners-ops"])
        self.refused(job_namespaces=["default"])          # the probe namespace
        self.refused(trunk="a..b")
        self.refused(runner_image="ghcr.io/o/r:latest")
        self.refused(pool="null-" + "x" * 80)
        self.refused(extra="x")
        self.refused(paths={"workflow.yml": "a.yml"})
        self.refused(paths={"rbac.yaml": "a", "admission.yaml": "a"})
        self.refused(skip=["nope"])
        with self.assertRaises(render.Invalid):
            render.validate({k: v for k, v in EXAMPLE.items() if k != "owner_id"})
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "p.json")
            p.write_text('{"trunk": "a", "trunk": "b"}')
            with self.assertRaisesRegex(render.Invalid, "given twice"):
                render.load(p)


class Check(unittest.TestCase):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return render.main(list(argv)), out.getvalue()

    def test_finds_drift_and_respects_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            params, project = Path(tmp, "p.json"), Path(tmp, "project")
            params.write_text(json.dumps(EXAMPLE))
            self.assertEqual(self.run_main(str(params), str(project))[0], 0)
            self.assertEqual(self.run_main("--check", str(params), str(project))[0], 0)
            (project / "ops/rbac.yaml").write_text("changed\n")
            (project / "ops/admission.yaml").unlink()
            rc, out = self.run_main("--check", str(params), str(project))
            self.assertEqual(rc, 1)
            self.assertIn("differs: rbac.yaml (ops/rbac.yaml)", out)
            self.assertIn("missing: admission.yaml (ops/admission.yaml)", out)
            params.write_text(json.dumps({**EXAMPLE, "skip": ["rbac.yaml", "admission.yaml"]}))
            rc, out = self.run_main("--check", str(params), str(project))
            self.assertEqual(rc, 0)
            self.assertIn("skipped: rbac.yaml, admission.yaml", out)
            params.write_text("{}")
            self.assertEqual(self.run_main("--check", str(params), str(project))[0], 2)
            self.assertEqual(self.run_main(str(params))[0], 2)


def load_runner(params):
    ns = {"__name__": "ops_run_rendered"}
    exec(compile(text(params, "ops_run.py"), "ops_run.py", "exec"), ns)  # noqa: S102 - our own template
    return ns


class Api:
    def __init__(self):
        self.calls = []

    def __call__(self, method, path, body=None, content_type=None, accept="application/json"):
        self.calls.append((method, path, body))
        if "/cronjobs/" in path:
            return json.dumps({"metadata": {"uid": "u"}, "spec": {"jobTemplate": {"spec": {
                "template": {"metadata": {"labels": {"app": "db"}}, "spec": {}}}}}})
        return '{"items": []}'


class Runner(unittest.TestCase):
    def setUp(self):
        self.ops = load_runner(ODD)

    def call(self, command):
        api = Api()
        self.ops["run"](command, api)
        return api.calls

    def refused(self, command, ops=None):
        api = Api()
        ops = ops or self.ops
        with self.assertRaises(ops["Refused"], msg=command):
            ops["run"](command, api)
        self.assertEqual(api.calls, [], command)

    def test_refused_without_any_api_call(self):
        for command in [
                "", "apply -f x", "exec p -- sh", "delete ns a", "edit x", "patch x", "get secrets -A", "describe secret x -n a",
                "get pods,secrets -A", "get pods --token=x", "get pods --server=https://x", "get pods -s x", "get pods --as=admin",
                "get pods --kubeconfig /x", "get pods --raw /x", "get pods -w", "get pods", "get pods -n ../x",
                "get pods a/b -n a", "get pods -A\nget secrets", "scale deploy x --replicas=6 -n a", "logs p",
                "create-job-from-cronjob c j -n other",
                *(f"{c} -n {ns}" for ns in ("gitops", "kube-system", "infra") for c in (
                    "logs p", "delete-pod p", "delete-job j", "rollout-restart deploy x", "scale sts x --replicas=1"))]:
            self.refused(command)

    def test_no_job_anywhere_by_default(self):
        self.refused("create-job-from-cronjob c j -n jobs-a", load_runner(EXAMPLE))

    def test_basic_commands(self):
        for command, method, path in [
                ("kubectl get pods -A", "GET", "/api/v1/pods"),
                ("logs p -n a --tail=1", "GET", "/api/v1/namespaces/a/pods/p/log?tailLines=1&timestamps=true"),
                ("delete-pod p -n a", "DELETE", "/api/v1/namespaces/a/pods/p"),
                ("scale deploy x --replicas=0 -n a", "PATCH", "/apis/apps/v1/namespaces/a/deployments/x/scale"),
                ("rollout-restart sts x -n a", "PATCH", "/apis/apps/v1/namespaces/a/statefulsets/x"),
                ("argo-refresh app", "PATCH", "/apis/argoproj.io/v1alpha1/namespaces/gitops/applications/app")]:
            self.assertEqual(self.call(command)[0][:2], (method, path), command)
        job = self.call("create-job-from-cronjob c j -n jobs-a")[1]
        self.assertEqual(job[:2], ("POST", "/apis/batch/v1/namespaces/jobs-a/jobs"))
        self.assertNotIn("labels", job[2]["spec"]["template"]["metadata"])

    def test_stale_or_undated_changes_are_refused_before_any_token(self):
        now = datetime(2030, 1, 7, 12, tzinfo=timezone.utc)
        stamp = lambda minutes: (now - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for command, created, rc in [("delete-pod p -n a", stamp(31), 2), ("delete-pod p -n a", "", 2),
                                     ("delete-pod p -n a", stamp(29), 0), ("get pods -A", stamp(31), 0)]:
            env = {"OPS_COMMAND": command, "OPS_RUN_CREATED_AT": created, "OPS_GITHUB_NOW": format_datetime(now, usegmt=True)}
            token = mock.Mock(return_value="t")
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), \
                    mock.patch.dict(self.ops, {"oidc_token": token, "real_api": lambda t: Api()}):
                self.assertEqual(self.ops["main"](), rc, out.getvalue())
            self.assertEqual(token.called, rc == 0)
            self.assertIn("::stop-commands::", out.getvalue())


FAKES = {
    "sudo": 'exec "$@"', "id": "echo 1000", "curl": "printf 401",
    "systemctl": 'echo "$*" >> "$T/restarts"',
    "kubectl": '''case " $* " in
  *" config view "*) echo Y2E= ;;
  *" /readyz "*) [ -f "$T/broken" ] && [ -f "$OPS_K3S_ETC/config.yaml.d/50-github-oidc.yaml" ] && exit 1; exit 0 ;;
  *" get clusterrolebinding "*) exit 1 ;;
  *" get namespace "*) exit 1 ;;
  *" apply "*) cat >/dev/null ;;
  *" -o json "*) echo '{"metadata":{"name":"s"},"type":"Opaque","data":{}}' ;;
esac''',
}


@unittest.skipIf(sys.platform == "win32", "bash script")
class Setup(unittest.TestCase):
    """The rendered setup script against fake sudo, systemctl and kubectl; a temp directory for /etc/rancher/k3s."""

    def test_check_apply_rollback_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for name, body in FAKES.items():
                (tmp / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
                (tmp / name).chmod(0o755)
            (tmp / "etc").mkdir()
            for path, s in files(ODD).values():
                (tmp / "p" / path).parent.mkdir(parents=True, exist_ok=True)
                (tmp / "p" / path).write_text(s)
            env = {"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "T": str(tmp), "HOME": str(tmp),
                   "OPS_K3S_ETC": str(tmp / "etc"), "OPS_WAIT_SECONDS": "0"}
            auth = tmp / "etc/github-oidc-auth.yaml"

            def run(*args):
                return subprocess.run(["bash", str(tmp / "p/a/b/setup.sh"), *args], env=env, capture_output=True,
                                      text=True, timeout=60)
            done = run("--check")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertFalse(auth.exists() or (tmp / "restarts").exists())
            (tmp / "broken").touch()
            done = run()
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn("rolled back", done.stdout)
            self.assertFalse(auth.exists())
            (tmp / "broken").unlink()
            done = run()
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(auth.read_text(), text(ODD, "github-oidc-auth.yaml"))
            done = run("--remove")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertFalse(auth.exists())


if __name__ == "__main__":
    unittest.main()
