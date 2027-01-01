"""A GitHubForge over a fake that takes repository-relative paths (get, paginate, post, patch, delete, graphql), so such a
fake also checks the method, path and body the adapter sends."""
import urllib.error

from botvaerk_forge.github import GitHubForge, api_error


class _Paths:
    def __init__(self, fake):
        self.fake, self.repo = fake, getattr(fake, "repo", "o/r")
        self.dry_run = getattr(fake, "dry_run", False)

    def _send(self, name, path, *args):
        root = f"repos/{self.repo}"
        short = path.lstrip("/")
        short = f"{self.fake.base}/{root}" if short == root else short.removeprefix(root + "/")
        try:
            return getattr(self.fake, name)(short, *args)
        except urllib.error.HTTPError as e:
            raise api_error(e) from None

    def get(self, path):
        return self._send("get", path)

    def paged(self, path, key=None):
        return self._send("paginate", path, *([key] if key else []))

    def request(self, method, path, body=None):
        if path == "/graphql":
            return self.fake.graphql(body["query"], body["variables"])
        return self._send(method.lower(), path, *([] if body is None else [body]))


def over(fake):
    return GitHubForge(api=_Paths(fake))
