"""Fake GitHub REST API for offline unit tests of botvaerk_gate. Routes: (METHOD, path-prefix) -> value | callable | ApiError."""
from botvaerk_forge.client import ApiError  # noqa: F401  (re-exported for the tests)


class FakeApi:
    repo = "o/r"

    def __init__(self, routes=None):
        self.routes = list(routes or [])
        self.calls = []

    def on(self, method, prefix, value):
        """Earlier routes win; the longest prefix is not computed, so register specific ones first."""
        self.routes.append((method, prefix, value))
        return self

    def first(self, method, prefix, value):
        """Register a route that wins over all earlier ones."""
        self.routes.insert(0, (method, prefix, value))
        return self

    def request(self, method, path, body=None):
        path = path.replace("{repo}", self.repo)
        assert not path.startswith(("//", "@", ".", "http")), f"not a path of the API: {path}"
        self.calls.append((method, path, body))
        for m, prefix, value in self.routes:
            if m == method and path.lstrip("/").startswith(prefix.replace("{repo}", self.repo).lstrip("/")):
                if isinstance(value, Exception):
                    raise value
                return value(path, body) if callable(value) else value
        raise ApiError(404, f"no fake route for {method} {path}")

    def get(self, path):
        return self.request("GET", path)

    def paged(self, path, key=None):
        data = self.request("GET", path)
        return data.get(key, []) if key else data

    def made(self, method, prefix):
        prefix = prefix.replace("{repo}", self.repo).lstrip("/")
        return [c for c in self.calls if c[0] == method and c[1].lstrip("/").startswith(prefix)]

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]
