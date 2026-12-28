# Ops runner: cluster operations for agents, without a stored key

A template for a k3s cluster. An agent dispatches one workflow with a kubectl-like command and a reason. The job runs on a runner inside the cluster and signs in with its short-lived GitHub OIDC token, which the API server accepts only from that workflow file on the trunk branch. No kubeconfig or token is stored anywhere, and every operation is a run in the log.

The command is not run by kubectl. A small script (standard library only) parses it and calls the API; a verb or flag it does not list is refused. RBAC and admission policies are the second fence.

## What the identity can and cannot do

| Can | Cannot |
|---|---|
| Read workloads, Services, events, ConfigMaps and more, and pod logs | Read Secrets, or logs in the protected namespaces (the script refuses) |
| Restart and scale (0-5) Deployments and StatefulSets, delete pods and Jobs | Do any of that in the protected namespaces, or change anything else in a workload |
| Re-run a CronJob as a Job, only in an allowlisted namespace (none by default) | Create any other object that carries a pod; use Secrets, host access or privileges in a Job |
| Ask Argo CD to refresh an Application | Sync it or change it |
| | exec, attach, port-forward, node proxy, RBAC writes, namespace or volume deletes |

A change asked for more than 30 minutes ago is refused, so queued changes do not all fire when a sleeping cluster wakes. Runs go one at a time, and up to 100 wait in the queue.

## Limits

- Anyone who can start a workflow in the repository can use it.
- The strength of the claim rule is the strength of the trunk's protection: whoever can change the workflow or the script on the trunk can skip the script's allowlist. RBAC and the admission policies still hold.
- The guards bind this identity only, not other ways into the cluster (other runners, what your deploy tool applies, a shell on the machine).
- Output lands in the workflow log: pod logs and ConfigMaps are visible to everyone who can read the run. Keep personal data and secrets out of them.
- The tests check the text of the rules. Whether an API server accepts and applies them shows only on a real one: run the setup script's `--check` after deploying.

## Adopt

Needs: k3s 1.34 or newer (`AuthenticationConfiguration` `v1`), [Actions Runner Controller](https://github.com/actions/actions-runner-controller) (`gha-runner-scale-set`), and a runner image with `python3` and `gh`, pinned by digest.

1. Copy `params.example.json` into your repository and fill it in. The numeric ids are `id` and `owner.id` of `gh api repos/OWNER/NAME`.
2. Render into your checkout and commit: `python3 render.py params.json path/to/project`.
3. Make the GitHub App Secret the runner controller needs (named in `github_config_secret`).
4. On the cluster machine, from a checkout: `bash scripts/ops-runner-setup.sh --check`, then without the flag. It makes the API server trust the token (restarting k3s, and putting the old files back if the API does not return), creates the runner namespace and copies `secrets_to_copy`. `--remove` takes the trust away.
5. Deploy the admission policies first, then the RBAC, the NetworkPolicy and the runner pool (chart values), the way you deploy everything else. Run `--check` again.

## Parameters

Required: `repository`, `repository_id`, `owner_id`, `trunk`, `workflow_path`, `audience` (one per cluster), `pool`, `runner_namespace`, `runner_image`, `github_config_secret`, `controller_service_account` (`namespace/name`), `protected_namespaces` (must hold `kube-system` and the Argo CD namespace).

Optional: `job_namespaces` (empty), `username` (`github:ops`), `workflow_name` (`Env: Ops`), `argo_namespace` (`argocd`), `secrets_to_copy` (`namespace/name`), `probe_namespace` (`default`, where the setup script does its dry runs), `api_service_ip` (`10.43.0.1`), `priority_class`, `image_pull_secret`, `restart_only_service_accounts` (other accounts held to "restart only"), `paths` (where each file lives in your repository) and `skip` (files you keep your own way). The file names are in `render.py`.

## Keep in step

Change `params.json` or take a newer template, render, and review the diff. In CI, or before an update:

```bash
python3 render.py --check params.json path/to/project   # exit 1 and the names of the files that differ
```

The check is byte for byte. A file in `skip` is not watched, so keep that list short and protect the files and `params.json` from unreviewed changes. An action pin bumped in your copy shows up as drift: bump it here too, or skip that file.
