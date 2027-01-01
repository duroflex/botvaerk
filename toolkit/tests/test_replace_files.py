"""All files or none (#541)."""
import os
import tempfile
import unittest
from unittest import mock

from botvaerk_checks.lib import replace_files


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


class Writing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.changes = {}
        for name in "abc":
            with open(os.path.join(self.root, name), "w") as f:
                f.write("old")
            self.changes[name] = ("old", "new")

    def state(self):
        return {name: read(self.root, name) for name in os.listdir(self.root)}

    def test_a_target_that_cannot_be_written_stops_everything(self):
        os.chmod(os.path.join(self.root, "c"), 0o444)
        with self.assertRaisesRegex(replace_files.WriteError, "nothing was written.*c"):
            replace_files.write(self.root, self.changes)
        self.assertEqual(self.state(), dict.fromkeys("abc", "old"))

    def test_a_failure_half_way_puts_the_written_files_back(self):
        real, calls = os.replace, []

        def fail_second(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise OSError("disk full")
            real(source, target)

        with mock.patch("os.replace", fail_second), self.assertRaisesRegex(replace_files.WriteError, "writing b failed.*put back.*a"):
            replace_files.write(self.root, self.changes)
        self.assertEqual(self.state(), dict.fromkeys("abc", "old"))


if __name__ == "__main__":
    unittest.main()
