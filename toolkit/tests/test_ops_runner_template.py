"""The guards of examples/ops-runner, for the example parameters and for an odd but valid set.

The rendered YAML is compared, parsed, with the structures written here: a change to a rule needs the same change here.
The command runner and the setup script are run against fakes. The YAML tests need PyYAML (CI has it)."""
import contextlib
import importlib.util
import io
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib import request as urllib_request

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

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
def files(params):
    return render.render(render.validate(dict(params)))


def text(params, name):
    return files(params)[name][1]


# What each set must render, in plain values: nothing below is read from the templates.
EXPECT = {
    "example": dict(
        user="github:ops", repo="example-org/example-app", repo_id="123456789", owner_id="1234567", trunk="main",
        workflow=".github/workflows/env-ops.yml", file="env-ops.yml", group="env-ops", name="Env: Ops",
        audience="k3s-example-ops", pool="example-k3s-ops", runner_ns="arc-runners-ops", argo="argocd",
        script="scripts/ops_run.py", api_ip="10.43.0.1", image=EXAMPLE["runner_image"],
        secret="arc-github-app", controller=["arc-systems", "arc-gha-rs-controller"],
        protected="'kube-system', 'argocd'", protected_text="kube-system or argocd",
        protected_sorted="'argocd', 'kube-system'", protected_sorted_text="argocd or kube-system",
        jobs="", jobs_text="empty today", job_namespaces=[], restart_only="'github:ops'", pod_extra={}),
    "odd": dict(
        user="ci:operator", repo="O-1/repo.name_x", repo_id="123456789", owner_id="1234567", trunk="release/next.1",
        workflow=".github/workflows/x.yml", file="x.yml", group="x", name="Ops: Run", audience="a.b/c:d", pool="p",
        runner_ns="pool-ns", argo="gitops", script="run.py", api_ip="10.96.0.1", image="reg.test/r@sha256:" + "a" * 64,
        secret="arc-github-app", controller=["arc-systems", "arc-gha-rs-controller"],
        protected="'gitops', 'kube-system', 'infra'", protected_text="gitops, kube-system or infra",
        protected_sorted="'gitops', 'infra', 'kube-system'", protected_sorted_text="gitops, infra or kube-system",
        jobs="'jobs-a', 'jobs-b'", jobs_text="jobs-a, jobs-b", job_namespaces=["jobs-a", "jobs-b"],
        restart_only="'ci:operator', 'system:serviceaccount:watch:dog'",
        pod_extra={"priorityClassName": "low", "imagePullSecrets": [{"name": "pull"}]}),
}

# -- admission.yaml ----------------------------------------------------------------------------------------------------

PODS = "(object.spec.template.spec.containers + object.spec.template.spec.?initContainers.orValue([]))"
ANNOTATIONS = "object.spec.template.metadata.?annotations.orValue({})"
OLD_ANNOTATIONS = "oldObject.spec.template.metadata.?annotations.orValue({})"


def whole(path, keep, skipped):
    """Every key of object.<path> but the skipped ones equals the old one, and no key was removed."""
    new, old = "object" + path, "oldObject" + path
    return (f"dyn({new}).all(k, {keep} || (k in {old} && dyn({old})[k] == dyn({new})[k])) && "
            f"dyn({old}).all(k, {skipped}k in {new})")


WORKLOAD_META = "k in ['managedFields', 'generation', 'resourceVersion']"
APP_META = "k in ['annotations', 'managedFields', 'generation', 'resourceVersion']"


def rule(group, versions, resources, *operations):
    return {"apiGroups": [group], "apiVersions": [versions], "resources": resources.split(), "operations": list(operations)}


def policy(name, rules, match_name, match, validations, variables=None):
    spec = {"failurePolicy": "Fail", "matchConstraints": {"resourceRules": rules},
            "matchConditions": [{"name": match_name, "expression": match}],
            "validations": [{"expression": e, "message": m} for e, m in validations]}
    if variables:
        spec["variables"] = [{"name": n, "expression": e} for n, e in variables]
    head = {"apiVersion": "admissionregistration.k8s.io/v1",
            "metadata": {"name": name, "annotations": {"argocd.argoproj.io/sync-wave": "-2"}}}
    return [{**head, "kind": "ValidatingAdmissionPolicy", "spec": spec},
            {**head, "kind": "ValidatingAdmissionPolicyBinding",
             "spec": {"policyName": name, "validationActions": ["Deny"]}}]


def admission(v):
    user = v["user"]
    ops = ("only-ops-agent", f"request.userInfo.username == '{user}'")
    restarts = "restart-only identities "
    never = f"{user} never touches the host: "
    unchanged = "variables.unchanged || "
    spec = "object.spec.template.spec"

    def pod_of(o):
        return (f"(request.resource.resource == 'cronjobs' ? {o}.spec.jobTemplate.spec.template.spec : "
                f"{o}.spec.template.spec)")
    return [
        *policy(
            "ops-agent-restart-only", [rule("apps", "v1", "deployments statefulsets daemonsets", "UPDATE")],
            "restart-only-identities", f"request.userInfo.username in [{v['restart_only']}]", [
                (whole(".spec", "k == 'template'", ""), restarts + "may only restart: the workload spec must not change"),
                (whole(".spec.template", "k == 'metadata'", ""),
                 restarts + "may only restart: the pod template must not change"),
                (whole(".spec.template.metadata", "k == 'annotations'", "k == 'annotations' || "),
                 restarts + "may only restart: the pod template metadata must not change"),
                (whole(".metadata", WORKLOAD_META, WORKLOAD_META + " || "),
                 restarts + "may not change the metadata of the workload"),
                ("object.spec.template.spec == oldObject.spec.template.spec",
                 restarts + "may only restart: the pod spec must not change"),
                ("object.spec.?replicas == oldObject.spec.?replicas",
                 restarts + "change replicas only through the scale subresource"),
                (f"{ANNOTATIONS}.all(k, k == 'kubectl.kubernetes.io/restartedAt' || (k in {OLD_ANNOTATIONS} && "
                 f"{OLD_ANNOTATIONS}[k] == {ANNOTATIONS}[k])) && {OLD_ANNOTATIONS}.all(k, k in {ANNOTATIONS})",
                 restarts + "may only set the restartedAt annotation")]),
        *policy(
            "ops-agent-plain-jobs", [rule("batch", "v1", "jobs", "CREATE")], *ops, [
                (f"!(request.namespace in [{v['protected']}])", f"{user} may not create Jobs in {v['protected_text']}"),
                (f"{spec}.?serviceAccountName.orValue('') in ['', 'default'] && "
                 f"{spec}.?serviceAccount.orValue('') in ['', 'default']",
                 f"{user} may not create a Job that uses a ServiceAccount"),
                (f"!{spec}.?hostNetwork.orValue(false) && !{spec}.?hostPID.orValue(false) && "
                 f"!{spec}.?hostIPC.orValue(false)", f"{user} may not create a Job with host namespaces"),
                (f"{spec}.?volumes.orValue([]).all(v, has(v.emptyDir) || has(v.configMap))",
                 f"{user} may only create a Job with emptyDir and configMap volumes (no secret, hostPath, projected or PVC)"),
                (PODS + ".all(c, c.?env.orValue([]).all(e, !has(e.valueFrom) || !has(e.valueFrom.secretKeyRef)) && "
                 "c.?envFrom.orValue([]).all(e, !has(e.secretRef)))", f"{user} may not create a Job that reads a Secret"),
                (PODS + ".all(c, !has(c.securityContext) || (!c.securityContext.?privileged.orValue(false) && "
                 "!c.securityContext.?allowPrivilegeEscalation.orValue(false) && (!has(c.securityContext.capabilities) "
                 "|| !has(c.securityContext.capabilities.add))))", f"{user} may not create a privileged Job"),
                ("object.spec.template.?metadata.?labels.orValue({}).all(k, k in ['controller-uid', 'job-name', "
                 "'batch.kubernetes.io/controller-uid', 'batch.kubernetes.io/job-name']) && "
                 "!object.spec.?manualSelector.orValue(false)", f"{user} may not put its own labels on a Job pod"),
                (PODS + f".all(c, c.?securityContext.?runAsNonRoot.orValue({spec}.?securityContext.?runAsNonRoot"
                 ".orValue(false)))", f"{user}: a Job must set runAsNonRoot: true"),
                (PODS + f".all(c, c.?securityContext.?seccompProfile.?type.orValue({spec}.?securityContext"
                 ".?seccompProfile.?type.orValue('')) == 'RuntimeDefault')",
                 f"{user}: a Job must use seccompProfile RuntimeDefault"),
                (f"{spec}.?securityContext.?appArmorProfile.?type.orValue('') != 'Unconfined' && " + PODS +
                 ".all(c, c.?securityContext.?appArmorProfile.?type.orValue('') != 'Unconfined') && "
                 "object.spec.template.?metadata.?annotations.orValue({}).all(k, "
                 "!k.startsWith('container.apparmor.security.beta.kubernetes.io/'))",
                 f"{user} may not create a Job with AppArmor unconfined"),
                (f"!{spec}.?priorityClassName.orValue('').startsWith('system-')",
                 f"{user} may not use a system priority class")]),
        *policy(
            "ops-agent-refresh-only", [rule("argoproj.io", "v1alpha1", "applications", "UPDATE")], *ops, [
                ("dyn(object).all(k, k == 'metadata' || (k in oldObject && dyn(oldObject)[k] == dyn(object)[k])) && "
                 "dyn(oldObject).all(k, k == 'metadata' || k in object)",
                 f"{user} may only refresh an Application: nothing else may change"),
                (whole(".metadata", APP_META, APP_META + " || "),
                 f"{user} may only set the refresh annotation: other metadata must not change"),
                ("object.spec == oldObject.spec", f"{user} may only refresh an Application: spec must not change"),
                ("has(object.operation) == has(oldObject.operation) && (!has(object.operation) || "
                 "object.operation == oldObject.operation)", f"{user} may not start or change a sync operation"),
                ("object.metadata.?finalizers == oldObject.metadata.?finalizers && "
                 "object.metadata.?ownerReferences == oldObject.metadata.?ownerReferences",
                 f"{user} may not change finalizers or owners"),
                ("object.metadata.?annotations.orValue({}).all(k, k == 'argocd.argoproj.io/refresh' || (k in "
                 "oldObject.metadata.?annotations.orValue({}) && oldObject.metadata.?annotations.orValue({})[k] == "
                 "object.metadata.?annotations.orValue({})[k])) && oldObject.metadata.?annotations.orValue({}).all(k, "
                 "k in object.metadata.?annotations.orValue({})) && object.metadata.?labels == oldObject.metadata.?labels",
                 f"{user} may only set the refresh annotation")]),
        *policy(
            "ops-agent-protected-namespaces",
            [rule("apps", "*", "deployments statefulsets daemonsets deployments/scale statefulsets/scale", "UPDATE"),
             rule("", "v1", "pods", "DELETE"), rule("batch", "v1", "jobs", "DELETE")], *ops, [
                (f"!(request.namespace in [{v['protected_sorted']}])",
                 f"{user} may not scale, restart or delete pods or Jobs in {v['protected_sorted_text']}")]),
        *policy(
            "ops-agent-job-namespaces",
            [rule("", "*", "pods replicationcontrollers podtemplates", "CREATE"),
             rule("apps", "*", "deployments statefulsets daemonsets replicasets", "CREATE"),
             rule("batch", "*", "jobs cronjobs", "CREATE")], *ops, [
                (f"request.resource.resource == 'jobs' && request.namespace in [{v['jobs']}]",
                 f"{user} may create a Job only in a namespace on the allowlist ({v['jobs_text']}), "
                 "and no other pod-bearing object")]),
        *policy(
            "ops-agent-no-host",
            [rule("", "v1", "pods", "CREATE", "UPDATE"),
             rule("apps", "v1", "deployments statefulsets daemonsets replicasets", "CREATE", "UPDATE"),
             rule("batch", "v1", "jobs cronjobs", "CREATE", "UPDATE")], *ops, [
                (unchanged + "variables.volumes.all(v, !has(v.hostPath))", never + "no hostPath volume"),
                (unchanged + "variables.volumes.all(v, has(v.configMap) || has(v.emptyDir) || has(v.projected) || "
                 "has(v.downwardAPI))", f"{user}: only configMap, emptyDir, projected and downwardAPI volumes"),
                (unchanged + "variables.containers.all(c, !c.?securityContext.?privileged.orValue(false))",
                 never + "no privileged container"),
                (unchanged + "variables.containers.all(c, !c.?securityContext.?allowPrivilegeEscalation.orValue(false))",
                 never + "no allowPrivilegeEscalation"),
                (unchanged + "variables.containers.all(c, c.?securityContext.?capabilities.?add.orValue([]).size() == 0)",
                 never + "no added capabilities"),
                (unchanged + "!variables.pod.?hostNetwork.orValue(false)", never + "no hostNetwork"),
                (unchanged + "!variables.pod.?hostPID.orValue(false)", never + "no hostPID"),
                (unchanged + "!variables.pod.?hostIPC.orValue(false)", never + "no hostIPC"),
                (unchanged + "variables.containers.all(c, c.?ports.orValue([]).all(p, p.?hostPort.orValue(0) == 0))",
                 never + "no hostPort"),
                ("request.operation != 'CREATE' || variables.containers.all(c, "
                 "c.?securityContext.?allowPrivilegeEscalation.orValue(true) == false)",
                 f"{user}: a new pod must set allowPrivilegeEscalation: false on every container")],
            variables=[
                ("pod", "request.resource.resource == 'pods' ? object.spec : " + pod_of("object")),
                ("unchanged", "request.operation == 'UPDATE' && variables.pod == (request.resource.resource == 'pods' ? "
                              "oldObject.spec : " + pod_of("oldObject") + ")"),
                ("volumes", "variables.pod.?volumes.orValue([])"),
                ("containers", "variables.pod.containers + variables.pod.?initContainers.orValue([]) + "
                               "variables.pod.?ephemeralContainers.orValue([])")]),
    ]


# -- rbac.yaml ---------------------------------------------------------------------------------------------------------

READ = "get list watch"
RULES = [   # apiGroup, resources, verbs
    ("", "nodes namespaces pods services endpoints events configmaps serviceaccounts persistentvolumeclaims "
         "persistentvolumes resourcequotas limitranges", READ),
    ("apps", "deployments statefulsets daemonsets replicasets", READ),
    ("batch", "jobs cronjobs", READ),
    ("events.k8s.io", "events", READ),
    ("networking.k8s.io", "networkpolicies ingresses", READ),
    ("discovery.k8s.io", "endpointslices", READ),
    ("policy", "poddisruptionbudgets", READ),
    ("storage.k8s.io", "storageclasses", READ),
    ("scheduling.k8s.io", "priorityclasses", READ),
    ("autoscaling", "horizontalpodautoscalers", READ),
    ("argoproj.io", "applications appprojects", READ),
    ("keda.sh", "scaledobjects scaledjobs", READ),
    ("http.keda.sh", "interceptorroutes", READ),
    ("apiregistration.k8s.io", "apiservices", READ),
    ("metrics.k8s.io", "nodes pods", "get list"),
    ("", "pods/log", "get"),
    ("", "pods", "delete"),
    ("apps", "deployments statefulsets", "patch"),
    ("apps", "deployments/scale statefulsets/scale", "get update patch"),
    ("batch", "jobs", "create delete"),
    ("argoproj.io", "applications", "patch"),
]


def rbac(v):
    api = "rbac.authorization.k8s.io"
    head = {"apiVersion": api + "/v1", "metadata": {"name": "ops-agent"}}
    return [
        {**head, "kind": "ClusterRole",
         "rules": [{"apiGroups": [g], "resources": r.split(), "verbs": w.split()} for g, r, w in RULES]},
        {**head, "kind": "ClusterRoleBinding", "roleRef": {"apiGroup": api, "kind": "ClusterRole", "name": "ops-agent"},
         "subjects": [{"apiGroup": api, "kind": "User", "name": v["user"]}]}]


# -- network policies, API server sign-in, workflow, runner pool -------------------------------------------------------

DNS = {"to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
               "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}],
       "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]}


def netpol(name, namespace, spec, wave=True):
    meta = {"name": name, "namespace": namespace}
    if wave:
        meta["annotations"] = {"argocd.argoproj.io/sync-wave": "-2"}
    return {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": meta, "spec": spec}


def networkpolicy(v):
    private = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]

    def tcp(port):
        return [{"protocol": "TCP", "port": port}]
    return [
        netpol("default-deny", v["runner_ns"], {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}),
        netpol("dns-github-apiserver", v["runner_ns"], {"podSelector": {}, "policyTypes": ["Egress"], "egress": [
            DNS,
            {"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": [*private, "169.254.0.0/16"]}}], "ports": tcp(443)},
            {"to": [{"ipBlock": {"cidr": v["api_ip"] + "/32"}}], "ports": tcp(443)},
            {"to": [{"ipBlock": {"cidr": c}} for c in private], "ports": tcp(6443)}]})]


def job_networkpolicy(v):
    selector = {"matchExpressions": [{"key": "batch.kubernetes.io/job-name", "operator": "Exists"}]}
    return [netpol("ops-jobs-egress", ns, {"podSelector": selector, "policyTypes": ["Egress"], "egress": [DNS]}, False)
            for ns in v["job_namespaces"]]


def oidc_auth(v):
    ref = f"{v['repo']}/{v['workflow']}@refs/heads/{v['trunk']}"
    only = f"only {v['file']} on {v['trunk']}"
    rules = [
        (f"claims.repository == '{v['repo']}'", "wrong repository"),
        (f"claims.repository_id == '{v['repo_id']}' && claims.repository_owner_id == '{v['owner_id']}'",
         "wrong repository or owner id"),
        (f"claims.job_workflow_ref == '{ref}'", only),
        (f"claims.workflow_ref == '{ref}'", only),
        (f"claims.ref == 'refs/heads/{v['trunk']}' && claims.event_name == 'workflow_dispatch'",
         f"only a manual dispatch on {v['trunk']}")]
    return [{
        "apiVersion": "apiserver.config.k8s.io/v1", "kind": "AuthenticationConfiguration",
        "anonymous": {"enabled": False},
        "jwt": [{"issuer": {"url": "https://token.actions.githubusercontent.com", "audiences": [v["audience"]]},
                 "claimValidationRules": [{"expression": e, "message": m} for e, m in rules],
                 "claimMappings": {"username": {"expression": f"'{v['user']}'"}}}]}]


ASKED = r"""field=created_at
if [ "$GITHUB_RUN_ATTEMPT" -gt 1 ]; then field=run_started_at; fi
answer=$(gh api -i "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID") || answer=""
now=$(printf '%s\n' "$answer" | sed -n '/^\r$/q; s/^Date: \(.*\)\r$/\1/p')
at=$(printf '%s\n' "$answer" | sed '1,/^\r$/d' | python3 -I -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$field") || at=""
echo "at=$at" >> "$GITHUB_OUTPUT"
echo "now=$now" >> "$GITHUB_OUTPUT"
"""


def workflow(v):
    def text_input(description):
        return {"description": description, "type": "string", "required": True}
    return [{
        "name": v["name"], "run-name": v["name"] + ": ${{ inputs.command }}",
        True: {"workflow_dispatch": {"inputs": {   # PyYAML reads the key `on` as true
            "command": text_input(f"Allowlisted operation, e.g. get pods -A (see {v['script']})"),
            "reason": text_input("Why (kept in the run log)")}}},
        "concurrency": {"group": v["group"], "cancel-in-progress": False, "queue": "max"},
        "permissions": {},
        "jobs": {"ops": {
            "if": f"github.ref == 'refs/heads/{v['trunk']}'", "runs-on": v["pool"], "timeout-minutes": 10,
            "permissions": {"actions": "read", "contents": "read", "id-token": "write"},
            "steps": [
                {"uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
                 "with": {"persist-credentials": False}},
                {"name": "Read when this run was asked for", "id": "asked", "env": {"GH_TOKEN": "${{ github.token }}"},
                 "run": ASKED},
                {"name": "Run the operation", "env": {
                    "OPS_RUN_CREATED_AT": "${{ steps.asked.outputs.at }}",
                    "OPS_GITHUB_NOW": "${{ steps.asked.outputs.now }}",
                    "OPS_COMMAND": "${{ inputs.command }}", "OPS_REASON": "${{ inputs.reason }}"},
                 "run": f"python3 -I {v['script']}"}]}}}]


def runner_values(v):
    seccomp = {"type": "RuntimeDefault"}
    drop = {"drop": ["ALL"]}
    return [{
        "githubConfigUrl": f"https://github.com/{v['repo']}", "githubConfigSecret": v["secret"],
        "runnerScaleSetName": v["pool"], "minRunners": 0, "maxRunners": 1,
        "controllerServiceAccount": {"namespace": v["controller"][0], "name": v["controller"][1]},
        "listenerTemplate": {"spec": {"containers": [{"name": "listener", "securityContext": {
            "runAsNonRoot": True, "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
            "capabilities": drop, "seccompProfile": seccomp}}]}},
        "template": {"spec": {
            **v["pod_extra"], "automountServiceAccountToken": False,
            "securityContext": {"runAsNonRoot": True, "runAsUser": 1001, "runAsGroup": 1001, "fsGroup": 1001,
                                "seccompProfile": seccomp},
            "containers": [{
                "name": "runner", "image": v["image"], "command": ["/home/runner/run.sh"],
                "resources": {"requests": {"cpu": "100m", "memory": "256Mi", "ephemeral-storage": "512Mi"},
                              "limits": {"cpu": "1", "memory": "1Gi", "ephemeral-storage": "3Gi"}},
                "securityContext": {"allowPrivilegeEscalation": False, "capabilities": drop, "seccompProfile": seccomp},
                "volumeMounts": [{"name": "work", "mountPath": "/home/runner/_work"},
                                 {"name": "cluster-ca", "mountPath": "/etc/ops-ca", "readOnly": True}]}],
            "volumes": [{"name": "work", "emptyDir": {"sizeLimit": "2Gi"}},
                        {"name": "cluster-ca", "configMap": {"name": "kube-root-ca.crt"}}]}}}]


GOLDEN = {"admission.yaml": admission, "rbac.yaml": rbac, "networkpolicy.yaml": networkpolicy,
          "job-networkpolicy.yaml": job_networkpolicy, "github-oidc-auth.yaml": oidc_auth, "workflow.yml": workflow,
          "runner-values.yaml": runner_values}


def typed(o):
    """The same with each value's type written out: == alone takes 0 for False and 1 for True."""
    if isinstance(o, dict):
        return sorted((repr(k), typed(v)) for k, v in o.items())
    return [typed(x) for x in o] if isinstance(o, list) else (type(o).__name__, o)


class Rendered(unittest.TestCase):
    def test_nothing_left_to_fill_and_no_value_is_built_in(self):
        for label, params in SETS.items():
            for name, (_, s) in files(params).items():
                self.assertNotIn("@@", s, f"{label} {name}")
                self.assertNotRegex(s, r"ADR \d|\(#\d+\)", f"{label} {name}")
        for name, (_, s) in files(ODD).items():   # nothing of the example set is written into a template
            for value in ("example-", "env-ops", "arc-runners-ops", "Env: Ops", "github:ops"):
                self.assertNotIn(value, s, f"{name} {value}")

    def test_which_files_each_set_renders(self):
        common = {"workflow.yml", "ops_run.py", "ops-runner-setup.sh", "github-oidc-auth.yaml", "rbac.yaml",
                  "admission.yaml", "runner-values.yaml", "networkpolicy.yaml"}
        self.assertEqual(set(files(EXAMPLE)), common)
        self.assertEqual(set(files(ODD)), common | {"job-networkpolicy.yaml"})

    @unittest.skipIf(yaml is None, "PyYAML not installed")
    def test_every_yaml_file_is_exactly_this(self):
        for label, params in SETS.items():
            for name, (_, s) in files(params).items():
                if name.endswith((".yml", ".yaml")):
                    with self.subTest(params=label, name=name):
                        got, want = list(yaml.safe_load_all(s)), GOLDEN[name](EXPECT[label])
                        self.assertEqual(got, want)
                        self.assertEqual(typed(got), typed(want))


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


class YamlTypes(unittest.TestCase):
    def test_a_value_yaml_would_not_read_as_a_string_is_refused(self):
        words = ("null", "true", "false", "yes", "no", "on", "off", "y", "n")
        changes = [{key: w} for w in words for key in ("pool", "runner_namespace", "github_config_secret",
                                                       "priority_class", "image_pull_secret")]
        changes += [{"audience": w} for w in ("null", "True", "YES", "On", "Off", "NO")]
        changes += [{"controller_service_account": v} for v in ("on/x", "x/null")]
        changes += [{"argo_namespace": "on", "protected_namespaces": ["kube-system", "on"]},
                    {"protected_namespaces": ["kube-system", "argocd", "null"]}, {"job_namespaces": ["yes"]}]
        changes += [{"workflow_path": f".github/workflows/{stem}.yml"}
                    for stem in ("123", "0x1f", "1e5", "2026-01-01", "null", "on", "no")]
        for change in changes:
            with self.subTest(change=change), self.assertRaisesRegex(render.Invalid, "as a string"):
                render.validate({**EXAMPLE, **change})

    def test_words_that_only_contain_such_a_word_pass(self):
        render.validate({**EXAMPLE, "pool": "nullable", "audience": "on.example",
                         "workflow_path": ".github/workflows/on-call.yml"})

    def test_the_runner_namespace_is_not_a_protected_one(self):
        for namespace in ("kube-system", "argocd"):
            with self.assertRaisesRegex(render.Invalid, "runner_namespace must not be a protected"):
                render.validate({**EXAMPLE, "runner_namespace": namespace})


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
    """Keeps what was sent; answers with the next canned reply, else by path."""
    CRON = {"metadata": {"uid": "u9"}, "spec": {"jobTemplate": {
        "metadata": {"labels": {"l": "1"}, "annotations": {"n": "2"}},
        "spec": {"backoffLimit": 1, "template": {"metadata": {"labels": {"app": "db"}}, "spec": {}}}}}}

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, method, path, body=None, content_type=None, accept="application/json"):
        self.calls.append((method, path, body, content_type))
        if self.replies:
            return json.dumps(self.replies.pop(0))
        return json.dumps(self.CRON) if "/cronjobs/" in path else '{"items": []}'


GITHUB_NOW = datetime(2030, 1, 7, 12, tzinfo=timezone.utc)   # far from the runner's clock on purpose
DATE = format_datetime(GITHUB_NOW, usegmt=True)


def ago(**delta):
    return (GITHUB_NOW - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


CHANGES = ["rollout-restart deploy web -n a", "scale deploy web -n a --replicas=1", "delete-pod p -n a",
           "delete-job j -n a", "create-job-from-cronjob c j -n jobs-a"]
CORE, APPS, BATCH = "/api/v1", "/apis/apps/v1", "/apis/batch/v1"
NET, ARGO = "/apis/networking.k8s.io/v1", "/apis/argoproj.io/v1alpha1"
READABLE = [   # prefix, namespaced, the plural and its other names. Secrets are not among them.
    (CORE, True, "pods pod po"), (CORE, True, "services service svc"), (CORE, True, "endpoints ep"),
    (CORE, True, "configmaps configmap cm"), (CORE, True, "serviceaccounts serviceaccount sa"),
    (CORE, True, "persistentvolumeclaims persistentvolumeclaim pvc"), (CORE, False, "persistentvolumes persistentvolume pv"),
    (CORE, True, "resourcequotas resourcequota quota"), (CORE, True, "limitranges limitrange limits"),
    (CORE, False, "nodes node no"), (CORE, False, "namespaces namespace ns"),
    (APPS, True, "deployments deployment deploy"), (APPS, True, "statefulsets statefulset sts"),
    (APPS, True, "daemonsets daemonset ds"), (APPS, True, "replicasets replicaset rs"),
    (BATCH, True, "jobs job"), (BATCH, True, "cronjobs cronjob cj"),
    (NET, True, "networkpolicies networkpolicy netpol"), (NET, True, "ingresses ingress ing"),
    ("/apis/discovery.k8s.io/v1", True, "endpointslices endpointslice"),
    ("/apis/policy/v1", True, "poddisruptionbudgets poddisruptionbudget pdb"),
    ("/apis/storage.k8s.io/v1", False, "storageclasses storageclass sc"),
    ("/apis/scheduling.k8s.io/v1", False, "priorityclasses priorityclass pc"),
    ("/apis/autoscaling/v2", True, "horizontalpodautoscalers horizontalpodautoscaler hpa"),
    (ARGO, True, "applications application app apps applications.argoproj.io"), (ARGO, True, "appprojects appproject"),
    ("/apis/keda.sh/v1alpha1", True, "scaledobjects scaledobject"),
]


class Runner(unittest.TestCase):
    def setUp(self):
        self.ops = load_runner(ODD)

    def run_(self, command, *replies):
        api = Api(*replies)
        return self.ops["run"](command, api), api.calls

    def refused(self, command, reason="", ops=None):
        api, ops = Api(), ops or self.ops
        with self.subTest(command=command[:80]):
            try:
                ops["run"](command, api)
            except ops["Refused"] as e:
                self.assertIn(reason, str(e))
            else:
                self.fail("not refused")
            self.assertEqual(api.calls, [], command)

    def test_the_fixed_values(self):
        for label, protected in (("example", ("kube-system", "argocd")), ("odd", ("gitops", "kube-system", "infra"))):
            ops, v = load_runner(SETS[label]), EXPECT[label]
            self.assertEqual(
                [ops[k] for k in ("SERVER", "CA_FILE", "AUDIENCE", "ARGO_NAMESPACE", "NO_LOGS", "HANDS_OFF",
                                  "JOB_NAMESPACES")],
                ["https://kubernetes.default.svc", "/etc/ops-ca/ca.crt", v["audience"], v["argo"], protected, protected,
                 tuple(v["job_namespaces"])])
        self.assertEqual((self.ops["MAX_OUTPUT"], self.ops["MAX_AGE"], self.ops["CLOCK_SKEW"]),
                         (1_000_000, timedelta(minutes=30), timedelta(minutes=5)))
        self.assertEqual(self.ops["NOT_A_CHANGE"], ("get", "describe", "logs", "events", "top", "auth", "argo-refresh"))

    def test_the_allowlist_of_verbs_and_flags(self):
        self.assertEqual(self.ops["VERB_FLAGS"], {
            "get": {"-n", "-A", "-l", "--field-selector", "-o"}, "describe": {"-n"},
            "logs": {"-n", "-c", "--tail", "--previous"}, "events": {"-n", "-A", "--warning"}, "top": {"-n", "-A"},
            "auth": {"-n"}, "rollout-restart": {"-n"}, "scale": {"-n", "--replicas"}, "delete-pod": {"-n"},
            "delete-job": {"-n"}, "create-job-from-cronjob": {"-n"}, "argo-refresh": {"--hard"}})
        self.assertEqual(self.ops["ALIASES"], {"--namespace": "-n", "--all-namespaces": "-A", "--selector": "-l",
                                               "--output": "-o", "--container": "-c"})
        self.assertEqual({f for f, takes in self.ops["FLAGS"].items() if not takes},
                         {"-A", "--all-namespaces", "--previous", "--hard", "--warning"})

    def test_the_readable_kinds(self):
        want = {a: (prefix, names.split()[0], namespaced) for prefix, namespaced, names in READABLE for a in names.split()}
        self.assertEqual(self.ops["KINDS"], want)
        for prefix, namespaced, names in READABLE:
            plural = names.split()[0]
            where = prefix + ("/namespaces/a" if namespaced else "")
            self.assertEqual(self.run_(f"get {plural} web -n a")[1][0][:2], ("GET", f"{where}/{plural}/web"))
            if namespaced:
                self.refused(f"get {plural}", "is namespaced")

    def test_refused_verbs_kinds_and_flags(self):
        for command in [
                "apply -f x", "exec p -- sh", "delete ns a", "delete pod p -n a", "edit x", "patch x", "create x",
                "get secrets -A", "get secret x -n a", "get pods,secrets -A", "describe secret x -n a", "get crd -A",
                "get pods --token=x", "get pods --server=https://x", "get pods -s x", "get pods --as=admin",
                "get pods --kubeconfig /x", "get pods --context x", "get pods --certificate-authority=/x",
                "get pods --insecure-skip-tls-verify", "get pods --raw /x", "get pods -w", "get -f x", "logs p -f -n a",
                "argo-refresh app -n a"]:
            self.refused(command)

    def test_refused_commands_and_their_reason(self):
        for command, reason in [
                ("", "empty command"), ("kubectl", "empty command"), ("x" * 1001, "command too long"),
                ("get pods\n-A", "several lines"), ("get pods 'a", "cannot parse"), ("get pods -n", "-n needs a value"),
                ("get pods -A=1", "-A takes no value"), ("get pods -n a --namespace b", "-n given twice"),
                ("get pods -n a -A", "-n and -A together"), ("get -A", "usage: get"), ("get pods a b -A", "usage: get"),
                ("get pods,nodes web -n a", "exactly one kind"), ("get pods -A -o yaml", "-o may be"),
                ("get pods -A -l a;b", "bad selector"), ("get pods -A --field-selector a$b", "bad selector"),
                ("get pods -A -l " + "a" * 301, "bad selector"), ("get pods -A -l=", "bad selector"),
                ("describe deploy x", "needs -n"), ("describe deploy -n a", "usage: describe"),
                ("logs -n a", "usage: logs"), ("logs p", "needs -n"), ("events", "events needs"),
                ("events x -A", "usage: events"), ("top", "usage: top"), ("top services -A", "usage: top"),
                ("top pods", "usage: top pods"), ("auth can-i get", "usage: auth"),
                ("auth whoami get pods", "only 'auth can-i"), ("auth can-i GET pods", "only 'auth can-i"),
                ("auth can-i get Pods", "bad resource"), ("scale deploy -n a", "usage: scale"),
                ("scale ds x -n a --replicas=1", "deployments and statefulsets only"),
                ("rollout-restart pod x -n a", "deployments and statefulsets only"), ("delete-pod p", "needs -n"),
                ("delete-job j", "needs -n"), ("delete-pod -n a", "usage: delete-pod"),
                ("create-job-from-cronjob c -n jobs-a", "usage: create-job"), ("argo-refresh", "usage: argo-refresh"),
                ("create-job-from-cronjob c " + "j" * 64 + " -n jobs-a", "job name too long")]:
            self.refused(command, reason)

    def test_an_empty_or_odd_name_is_refused_wherever_a_name_goes(self):
        forms = [
            "get pods {} -n a", "get pods {} -A", "get nodes {}", "get pods x -n {}", "get pods -n {}",
            "describe pod {} -n a", "describe node {}", "describe pod p -n {}", "logs {} -n a", "logs p -n {}",
            "logs p -n a -c {}", "events -n {}", "top pods -n {}", "auth can-i get pods -n {}",
            "rollout-restart deploy {} -n a", "rollout-restart deploy x -n {}", "scale deploy {} -n a --replicas=1",
            "scale deploy x -n {} --replicas=1", "delete-pod {} -n a", "delete-pod p -n {}", "delete-job {} -n a",
            "delete-job j -n {}", "create-job-from-cronjob {} j -n jobs-a", "create-job-from-cronjob c {} -n jobs-a",
            "argo-refresh {}"]
        for bad in ("''", "' '", "A", "a_b", "a..b", "a.", ".a", "a-", "a.-b", "a/b", "..", "%2e", "x?y", "a" * 254):
            for form in forms:
                self.refused(form.format(bad))
        self.refused("get pods,nodes '' -A", "exactly one kind")

    def test_names_that_kubernetes_allows(self):
        for name in ("a", "0", "a-b.c-d", "a" * 253):
            self.assertEqual(self.run_(f"delete-pod {name} -n a")[1][0][1], f"/api/v1/namespaces/a/pods/{name}")

    def test_protected_namespaces(self):
        for ns in ("gitops", "kube-system", "infra"):
            for command in ("scale deploy x --replicas=0", "scale sts x --replicas=1", "rollout-restart deploy x",
                            "rollout-restart sts x", "delete-pod p", "delete-job j"):
                self.refused(f"{command} -n {ns}", "nothing is restarted, scaled or deleted")
            self.refused(f"logs p -n {ns}", "can carry tokens")
            self.refused(f"create-job-from-cronjob c j -n {ns}", "no Job is created")

    def test_jobs_only_in_the_job_namespaces(self):
        for ns in ("default", "a", "pool-ns", "jobs-c"):
            self.refused(f"create-job-from-cronjob c j -n {ns}", "no Job is created")
        for ns in ("jobs-a", "default"):
            self.refused(f"create-job-from-cronjob c j -n {ns}", "none today", load_runner(EXAMPLE))

    def test_numbers_and_their_limits(self):
        for value in ("6", "-1", "99", "\u00b2", "\u0663", "\uff13", "+1", " 1", "1_0", "", "9" * 500):
            self.refused(f"scale deploy x '--replicas={value}' -n a", "0-5")
        self.refused("scale deploy x -n a", "0-5")
        for value in ("0", "5001", "999999", "\u00b2", "\u0663", "+1", " 1", "1_0", ""):
            self.refused(f"logs p -n a '--tail={value}'", "1-5000")
        for n in (0, 5):
            self.assertEqual(self.run_(f"scale deploy x -n a --replicas={n}")[1][0][2], {"spec": {"replicas": n}})
        for n in (1, 5000):
            self.assertIn(f"tailLines={n}&", self.run_(f"logs p -n a --tail={n}", "l")[1][0][1])
        self.assertIn("tailLines=500&", self.run_("logs p -n a", "l")[1][0][1])
        self.assertTrue(self.run_("get pods -A -l " + "a" * 300)[1])
        self.assertTrue(self.run_("get pods -A" + " " * (1000 - len("get pods -A")))[1])
        many = {"items": [{"reason": f"r{i}"} for i in range(301)]}
        self.assertEqual(len(self.run_("events -A", many)[0].splitlines()), 300)

    def test_what_each_command_sends(self):
        for command, method, path in [
                ("kubectl get pods -A", "GET", "/api/v1/pods"),
                ("get pods --namespace a --selector=app=x", "GET", "/api/v1/namespaces/a/pods?labelSelector=app%3Dx"),
                ("logs p -n a --tail=1 --container web --previous", "GET",
                 "/api/v1/namespaces/a/pods/p/log?tailLines=1&timestamps=true&previous=true&container=web"),
                ("events -n a --warning", "GET", "/api/v1/namespaces/a/events?fieldSelector=type%3DWarning"),
                ("top nodes", "GET", "/apis/metrics.k8s.io/v1beta1/nodes")]:
            self.assertEqual(self.run_(command, {"items": []})[1][0][:2], (method, path), command)
        merge = "application/merge-patch+json"
        delete = {"apiVersion": "v1", "kind": "DeleteOptions", "propagationPolicy": "Background"}
        for command, sent in [
                ("delete-pod p -n a", ("DELETE", "/api/v1/namespaces/a/pods/p", delete, "application/json")),
                ("delete-job j -n a", ("DELETE", "/apis/batch/v1/namespaces/a/jobs/j", delete, "application/json")),
                ("scale sts db --replicas=2 -n a",
                 ("PATCH", "/apis/apps/v1/namespaces/a/statefulsets/db/scale", {"spec": {"replicas": 2}}, merge)),
                ("argo-refresh app", ("PATCH", "/apis/argoproj.io/v1alpha1/namespaces/gitops/applications/app",
                                      {"metadata": {"annotations": {"argocd.argoproj.io/refresh": "normal"}}}, merge))]:
            self.assertEqual(self.run_(command)[1], [sent], command)
        method, path, body, content_type = self.run_("rollout-restart sts x -n a")[1][0]
        self.assertEqual((method, path, content_type), ("PATCH", "/apis/apps/v1/namespaces/a/statefulsets/x", merge))
        annotations = body["spec"]["template"]["metadata"]["annotations"]
        self.assertEqual(body, {"spec": {"template": {"metadata": {"annotations": annotations}}}})
        self.assertEqual(list(annotations), ["kubectl.kubernetes.io/restartedAt"])

    def test_a_job_from_a_cronjob_is_exactly_this(self):
        calls = self.run_("create-job-from-cronjob c " + "j" * 63 + " -n jobs-b")[1]
        self.assertEqual(calls[0][:2], ("GET", "/apis/batch/v1/namespaces/jobs-b/cronjobs/c"))
        self.assertEqual(calls[1][:2], ("POST", "/apis/batch/v1/namespaces/jobs-b/jobs"))
        self.assertEqual(calls[1][2], {
            "apiVersion": "batch/v1", "kind": "Job",
            "spec": {"backoffLimit": 1, "template": {"metadata": {}, "spec": {}}},
            "metadata": {"name": "j" * 63, "namespace": "jobs-b", "labels": {"l": "1"},
                         "annotations": {"n": "2", "cronjob.kubernetes.io/instantiate": "manual"},
                         "ownerReferences": [{"apiVersion": "batch/v1", "kind": "CronJob", "name": "c", "uid": "u9",
                                              "controller": True}]}})

    def test_access_review_asks_and_nothing_else(self):
        out, calls = self.run_("auth can-i patch deploy/scale -n a", {"status": {"allowed": True}})
        self.assertEqual((out, calls[0][:2]), ("yes", ("POST", "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews")))
        self.assertEqual(calls[0][2]["spec"], {"resourceAttributes": {
            "verb": "patch", "resource": "deployments", "group": "apps", "subresource": "scale", "namespace": "a"}})
        self.assertEqual(self.run_("auth can-i get secrets", {})[0], "no")

    def test_output_cannot_issue_workflow_commands_and_is_cut(self):
        def emitted(s):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.ops["emit"](s)
            lines = out.getvalue().rstrip("\n").split("\n")
            stop = lines[0].removeprefix("::stop-commands::")
            self.assertRegex(stop, r"^ops-[0-9a-f]{32}$")
            self.assertEqual(lines[-1], f"::{stop}::")
            return "\n".join(lines[1:-1]), stop
        self.assertNotEqual(emitted("x")[1], emitted("x")[1])
        with mock.patch.dict(self.ops, {"MAX_OUTPUT": 5}):
            self.assertEqual(emitted("12345")[0], "12345")
            self.assertEqual(emitted("123456")[0], "12345\n... (cut: output too long, narrow the command)")


class Main(unittest.TestCase):
    def setUp(self):
        self.ops = load_runner(ODD)

    def main(self, command, created=None, date=DATE, api=None):
        env = {"OPS_COMMAND": command, "OPS_REASON": "::set-output name=x::y", "OPS_GITHUB_NOW": date,
               "OPS_RUN_CREATED_AT": ago() if created is None else created}
        token, fake, out = mock.Mock(return_value="t0k"), api or Api(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), \
                mock.patch.dict(self.ops, {"oidc_token": token, "real_api": lambda t: fake}):
            rc = self.ops["main"]()
        return rc, out.getvalue(), getattr(fake, "calls", []), token

    def test_token_is_masked_and_input_is_printed_inside_stop_commands(self):
        rc, out, _, _ = self.main("get pods -A")
        self.assertEqual((rc, out.count("t0k")), (0, 1))
        self.assertIn("::add-mask::t0k\n", out)
        self.assertLess(out.index("::stop-commands::"), out.index("::set-output"))

    def test_refusals_and_failures(self):
        rc, _, calls, token = self.main("get pods --token=x")
        self.assertEqual((rc, calls, token.called), (2, [], False))

        def down(*args, **kwargs):
            raise OSError("::error::down")
        rc, out, _, _ = self.main("get pods -A", api=down)
        self.assertEqual(rc, 1)
        self.assertRegex(out, r"::stop-commands::(\S+)\nfailed: OSError: ::error::down\n::\1::")

    def test_a_late_or_undated_change_is_refused_before_any_token(self):
        for created, date in [(ago(minutes=30, seconds=1), DATE), ("", DATE), ("yesterday", DATE), (ago(), ""),
                              (ago(), "yesterday"), (ago(), "2030-01-07T12:00:00Z"), (ago(), DATE + "x"),
                              (ago(minutes=-5, seconds=-1), DATE)]:
            for command in CHANGES:
                with self.subTest(command=command, created=created, date=date):
                    rc, out, calls, token = self.main(command, created, date)
                    self.assertEqual((rc, calls, token.called), (2, [], False), out)

    def test_recent_changes_and_reads_at_any_age_run(self):
        for created in (ago(minutes=30), ago(), ago(minutes=-5)):
            for command in CHANGES:
                with self.subTest(command=command, created=created):
                    rc, out, calls, _ = self.main(command, created)
                    self.assertEqual((rc, bool(calls)), (0, True), out)
        for command in ("get pods -A", "logs p -n a", "argo-refresh app"):
            self.assertEqual(self.main(command, ago(minutes=300))[0], 0, command)
            self.assertEqual(self.main(command, "", "")[0], 0, command)


class Server:
    """A local HTTP server that answers every request with one status and remembers the headers."""
    def __init__(self, status, headers=()):
        seen = self.seen = []

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                seen.append(dict(self.headers))
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(status)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
            do_GET = do_POST = do_PATCH = do_DELETE = answer

            def log_message(self, *args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.http.shutdown()
        self.http.server_close()


class RealApi(unittest.TestCase):
    def setUp(self):
        self.ops = load_runner(ODD)

    def connect(self):
        """real_api with the CA file left out (it is only in the pod): (api, ssl context, its arguments, handlers, opener)."""
        context, asked, built = ssl.create_default_context(), [], []
        build = urllib_request.build_opener

        def create(*args, **kwargs):
            asked.append((args, kwargs))
            return context

        def opener(*handlers):
            built.extend([handlers, build(*handlers)])
            return built[1]
        with mock.patch.object(ssl, "create_default_context", create), \
                mock.patch.object(urllib_request, "build_opener", opener):
            api = self.ops["real_api"]("tok")
        return api, context, asked, built[0], built[1]

    def test_tls_is_verified_and_no_proxy_is_used(self):
        _, context, asked, handlers, opener = self.connect()
        self.assertEqual(asked, [((), {"cafile": "/etc/ops-ca/ca.crt"})])
        self.assertEqual((context.verify_mode, context.check_hostname), (ssl.CERT_REQUIRED, True))
        https = [h for h in handlers if isinstance(h, urllib_request.HTTPSHandler)]
        self.assertIs(https[0]._context, context)
        self.assertEqual([h.proxies for h in handlers if isinstance(h, urllib_request.ProxyHandler)], [{}])
        self.assertFalse([h for h in opener.handlers if isinstance(h, urllib_request.ProxyHandler) and h.proxies])

    def test_a_redirect_is_refused_and_the_token_goes_nowhere_else(self):
        for status in (301, 302, 303, 307, 308):
            for method in ("GET", "POST", "PATCH", "DELETE"):
                with self.subTest(status=status, method=method), Server(200) as other, \
                        Server(status, [("Location", other.url + "/x")]) as first, \
                        mock.patch.dict(self.ops, {"SERVER": first.url}):
                    with self.assertRaisesRegex(self.ops["Refused"], f"API server said {status}"):
                        self.connect()[0](method, "/api", None if method == "GET" else {})
                    self.assertEqual((len(first.seen), other.seen), (1, []))

    def test_request_and_read_limit(self):
        opener, answer = mock.Mock(), mock.MagicMock()
        answer.__enter__.return_value = answer
        answer.read.return_value = b"ok\xff"
        opener.open.return_value = answer
        with mock.patch.object(ssl, "create_default_context"), \
                mock.patch.object(urllib_request, "build_opener", return_value=opener):
            api = self.ops["real_api"]("tok")
        self.assertEqual(api("PATCH", "/p", {"a": 1}, "application/merge-patch+json"), "ok\ufffd")
        req = opener.open.call_args.args[0]
        self.assertEqual((req.full_url, req.get_method(), req.data),
                         ("https://kubernetes.default.svc/p", "PATCH", b'{"a": 1}'))
        self.assertEqual(req.headers, {"Authorization": "Bearer tok", "Accept": "application/json",
                                       "Content-type": "application/merge-patch+json"})
        self.assertEqual(opener.open.call_args.kwargs, {"timeout": 60})
        answer.read.assert_called_once_with(8_000_000)

    def test_the_oidc_token_asks_for_the_audience(self):
        env = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://t.example/x?v=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(urllib_request.OpenerDirector, "open", return_value=io.BytesIO(b'{"value":"jwt"}')) as opened:
            self.assertEqual(self.ops["oidc_token"](), "jwt")
        req = opened.call_args.args[0]
        self.assertEqual(req.full_url, "https://t.example/x?v=1&audience=a.b/c%3Ad")
        self.assertEqual(req.headers, {"Authorization": "bearer req"})

    def test_a_redirect_of_the_oidc_request_is_refused(self):
        with Server(200) as other, Server(302, [("Location", other.url + "/x")]) as first, \
                mock.patch.dict(os.environ, {"ACTIONS_ID_TOKEN_REQUEST_URL": first.url + "/x?v=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req"}):
            with self.assertRaises(OSError):
                self.ops["oidc_token"]()
            self.assertEqual((len(first.seen), other.seen), (1, []))


# Fake tools. Files in $T switch their answers; what they were asked for is kept there too.
FAKES = {
    "sudo": 'exec "$@"',
    "id": 'cat "$T/uid" 2>/dev/null || echo 1000',
    "curl": 'echo "$*" >> "$T/curl.log"; cat "$T/code" 2>/dev/null || printf 401',
    "systemctl": """echo "$*" >> "$T/restarts"
[ -f "$T/signal" ] && { rm "$T/signal"; kill -TERM "$(cat "$T/pid")"; }
[ -f "$T/no-restart" ] && exit 1
exit 0""",
    "kubectl": """echo "$*" >> "$T/kubectl.log"
case " $* " in
  *" config view "*) echo Y2E= ;;
  *" /readyz "*) [ -f "$T/broken" ] && [ -f "$OPS_K3S_ETC/config.yaml.d/50-github-oidc.yaml" ] && exit 1; exit 0 ;;
  *" get clusterrolebinding "*) [ -f "$T/deployed" ] ;;
  *" get namespace "*) [ -f "$T/deployed" ] ;;
  *" create namespace "*) [ ! -f "$T/no-create" ] ;;
  *" auth can-i list pods "*) cat "$T/list" 2>/dev/null || echo yes ;;
  *" auth can-i get secrets "*) cat "$T/secrets" 2>/dev/null || echo no ;;
  *" get validatingadmissionpolicy"*) ! grep -qxF "$2 $3" "$T/missing" 2>/dev/null ;;
  *" create --dry-run=server "*)
    probe=$(cat); printf '%s\\n' "$probe" >> "$T/probes"
    [ -f "$T/accept" ] && grep -qF -- "$(cat "$T/accept")" <<<"$probe" && exit 0
    cat "$T/denial" 2>/dev/null || echo "denied by ops-agent-job-namespaces"; exit 1 ;;
  *" apply "*) cat >> "$T/applied" ;;
  *" -o json "*) echo '{"apiVersion":"v1","kind":"Secret","metadata":{"name":"s","namespace":"a","ownerReferences":[1],"annotations":{"k":"v"}},"type":"Opaque","data":{"k":"dg=="}}' ;;
esac""",
}
SECRET_COPY = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "s"}, "type": "Opaque", "data": {"k": "dg=="}}


@unittest.skipIf(sys.platform == "win32", "bash script")
class Setup(unittest.TestCase):
    """The rendered setup script against fake tools, with a temp directory for /etc/rancher/k3s."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        for name, body in FAKES.items():
            (self.tmp / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
            (self.tmp / name).chmod(0o755)
        (self.tmp / "etc").mkdir()
        for path, s in files(ODD).values():
            (self.tmp / "p" / path).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / "p" / path).write_text(s)
        self.auth = self.tmp / "etc/github-oidc-auth.yaml"
        self.dropin = self.tmp / "etc/config.yaml.d/50-github-oidc.yaml"

    def put(self, name, content=""):
        (self.tmp / name).write_text(content)

    def read(self, name):
        path = self.tmp / name
        return path.read_text() if path.exists() else ""

    def run_(self, *args, rc=0):
        env = {"PATH": f"{self.tmp}{os.pathsep}{os.environ['PATH']}", "T": str(self.tmp), "HOME": str(self.tmp),
               "OPS_K3S_ETC": str(self.tmp / "etc"), "OPS_WAIT_SECONDS": "0"}
        done = subprocess.run(["bash", "-c", 'echo $$ > "$T/pid"; exec bash "$@"', "-", str(self.tmp / "p/a/b/setup.sh"),
                               *args], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, rc, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def changes(self):
        return [line for line in self.read("kubectl.log").splitlines()
                if {"create", "apply", "label", "delete", "patch"} & set(line.split()) and "--dry-run=server" not in line]

    def test_check_changes_nothing(self):
        self.run_("--check")
        self.assertEqual(list((self.tmp / "etc").iterdir()), [])
        self.assertEqual((self.read("restarts"), self.changes()), ("", []))

    def test_install_then_remove(self):
        self.run_()
        self.assertEqual(self.auth.read_text(), text(ODD, "github-oidc-auth.yaml"))
        self.assertEqual(self.dropin.read_text().split("\n", 1)[1],
                         f"kube-apiserver-arg+:\n  - authentication-config={self.auth}\n")
        self.assertEqual((self.auth.stat().st_mode & 0o777, self.dropin.stat().st_mode & 0o777), (0o600, 0o644))
        self.assertEqual(self.read("restarts"), "restart k3s\n")
        self.assertEqual(self.changes(), [
            "create namespace pool-ns",
            "label namespace pool-ns --overwrite pod-security.kubernetes.io/enforce=restricted "
            "pod-security.kubernetes.io/warn=restricted",
            *["-n pool-ns apply --server-side --force-conflicts -f -"] * 2])
        self.run_()
        self.assertEqual(self.read("restarts"), "restart k3s\n")   # nothing to change: no restart
        self.run_("--remove")
        self.assertFalse(self.auth.exists() or self.dropin.exists())
        self.assertEqual(len(self.read("restarts").splitlines()), 2)

    def test_a_secret_copy_carries_name_type_and_data_and_reads_no_module_from_the_folder(self):
        for folder in ("p", "p/a", "p/a/b"):
            (self.tmp / folder / "json.py").write_text("open(__file__ + '.ran', 'w')\nraise SystemExit(1)\n")
        self.run_()
        self.assertEqual(list((self.tmp / "p").rglob("*.ran")), [])
        applied, decoder = self.read("applied"), json.JSONDecoder()
        first, end = decoder.raw_decode(applied)
        self.assertEqual((first, decoder.raw_decode(applied, end)[0]), (SECRET_COPY, SECRET_COPY))
        python = [line for line in text(ODD, "ops-runner-setup.sh").splitlines() if "python3" in line]
        self.assertTrue(python and all("python3 -I " in line for line in python), python)

    def test_rollback_when_the_api_server_does_not_return_or_the_restart_fails(self):
        for switch in ("broken", "no-restart"):
            with self.subTest(switch=switch):
                self.put(switch)
                self.assertIn("rolled back", self.run_(rc=1))
                self.assertFalse(self.auth.exists() or self.dropin.exists())
                (self.tmp / switch).unlink()

    def test_a_failing_command_stops_the_script(self):
        self.put("no-create")
        self.assertNotIn("Done.", self.run_(rc=1))
        self.assertEqual(self.read("applied"), "")

    def test_rollback_puts_the_old_files_back(self):
        self.dropin.parent.mkdir()
        self.auth.write_text("old auth\n")
        self.dropin.write_text("old dropin\n")
        self.put("broken")
        self.run_(rc=1)
        self.assertEqual((self.auth.read_text(), self.dropin.read_text()), ("old auth\n", "old dropin\n"))
        self.assertEqual(len(self.read("restarts").splitlines()), 2)

    def test_an_interrupt_rolls_back(self):
        self.put("signal")
        self.assertIn("interrupted", self.run_(rc=1))
        self.assertFalse(self.auth.exists() or self.dropin.exists())
        self.assertEqual(len(self.read("restarts").splitlines()), 2)

    def test_stops_for_another_auth_config_root_or_wrong_usage(self):
        for where, line in [("config.yaml", "  - authentication-config=/x"),
                            ("config.yaml.d/1.yaml", "  - oidc-issuer-url=x")]:
            path = self.tmp / "etc" / where
            path.parent.mkdir(exist_ok=True)
            path.write_text(line + "\n")
            self.assertIn("merge by hand", self.run_(rc=1))
            path.unlink()
        self.put("uid", "0\n")
        self.assertIn("not root", self.run_(rc=1))
        (self.tmp / "uid").unlink()
        self.run_("--force", rc=1)
        self.run_("--check", "x", rc=1)
        self.assertFalse(self.auth.exists())
        self.assertEqual((self.read("restarts"), self.changes()), ("", []))

    def test_an_unsigned_request_must_get_401_over_verified_tls(self):
        self.run_()
        args = self.read("curl.log").split()
        self.assertIn("--cacert", args)
        self.assertFalse({"-k", "--insecure"} & set(args))
        for code in ("200", "403", ""):
            self.put("code", code)
            self.assertIn("want 401", self.run_(rc=1))

    def test_the_probes_of_a_deployed_cluster(self):
        self.put("deployed")
        out = self.run_()
        self.assertEqual(out.count("PASS"), 7, out)
        for line in self.read("kubectl.log").splitlines():
            if "can-i" in line or "--dry-run" in line:
                self.assertIn("--as=ci:operator", line)
        pods = [json.loads(line)["spec"]["template"]["spec"] for line in self.read("probes").splitlines()]
        self.assertEqual(len(pods), 4)
        self.assertEqual(pods[0]["containers"][0]["envFrom"], [{"secretRef": {"name": "x"}}])
        self.assertEqual(pods[1]["volumes"], [{"name": "c", "hostPath": {"path": "/etc"}}])
        self.assertEqual(pods[2]["containers"][0]["ports"], [{"containerPort": 80, "hostPort": 80}])
        self.assertNotIn("volumes", pods[3])
        for name in ("restart-only", "plain-jobs", "refresh-only", "protected-namespaces", "job-namespaces", "no-host"):
            for kind in ("validatingadmissionpolicy", "validatingadmissionpolicybinding"):
                self.assertIn(f"get {kind} ops-agent-{name}\n", self.read("kubectl.log"))

    def test_a_fence_that_does_not_hold_fails_the_run(self):
        self.put("deployed")
        cases = [("list", "no", "cannot list pods"), ("secrets", "yes", "CAN read secrets"),
                 ("accept", "secretRef", "did NOT refuse"), ("accept", "hostPath", "was NOT refused"),
                 ("accept", "hostPort", "was NOT refused"), ("accept", '"spec"', "NOT refuse"),
                 ("denial", "no such host", "the probe was refused for another reason"), ("denial", "denied by ops-agent-no-host", "another reason")]
        cases += [("missing", f"{kind} ops-agent-{p}\n", "is missing") for kind, p in (
            ("validatingadmissionpolicy", "restart-only"), ("validatingadmissionpolicybinding", "no-host"))]
        for switch, content, said in cases:
            with self.subTest(switch=switch, content=content):
                self.put(switch, content)
                self.assertIn(said, self.run_(rc=1))
                (self.tmp / switch).unlink()


if __name__ == "__main__":
    unittest.main()
