"""Third-party model or artifact downloads are pinned and documented in the PR body.

If a changed file references a download (param artifact_patterns, default huggingface.co,
hf_hub_download, from_pretrained) the PR body needs 'Revision:' (40 hex), 'SHA-256:' (64 hex),
a 'Mirror:' line and a link to the owner's yes (a comment link containing #issuecomment-).
"""
import re

from ..api import Result, Status
from .build_actions_pinned import present_files

PATTERNS = ["huggingface.co", "hf_hub_download", "from_pretrained"]
REV = re.compile(r"^\W*Revision:\s*`?[0-9a-f]{40}`?\s*$", re.M | re.I)
SHA = re.compile(r"^\W*SHA-256:\s*`?[0-9a-f]{64}`?\s*$", re.M | re.I)
MIRROR = re.compile(r"^\W*Mirror:\s*\S+", re.M | re.I)
LINK = r"https?://\S*#issuecomment-\d+\S*"
OWNER_YES = re.compile(rf"owner[- ]yes\b.*{LINK}|{LINK}.*owner[- ]yes\b", re.I)


class SupplyChainPin:
    id = "build.supply-chain-pin"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files", "pr"})

    def run(self, ctx):
        pats = ctx.config.params(self.id).get("artifact_patterns") or PATTERNS
        hits = []
        for f in present_files(ctx):
            text = ctx.read(f) or ""
            if any(p in text for p in pats):
                hits.append(f)
        if not hits:
            return Result(self.id, Status.SKIP, ("no changed file downloads a third-party model or artifact",))
        body = (ctx.pr or {}).get("body") or ""
        errs = []
        if not REV.search(body):
            errs.append("PR body needs a 'Revision:' line with the 40-hex commit of the download")
        if not SHA.search(body):
            errs.append("PR body needs a 'SHA-256:' line with the 64-hex digest of the download")
        if not MIRROR.search(body):
            errs.append("PR body needs a 'Mirror:' line naming where the artifact is mirrored")
        if not OWNER_YES.search(body):
            errs.append("PR body needs an 'owner-yes' comment link (…#issuecomment-<id>) to the owner's approval of this download")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"downloads in {hits}")


CHECKS = [SupplyChainPin()]
