import json
import unittest

from botvaerk_checks import manifest as mf

STAGES = {s: {"used": True} for s in mf.STAGES}


def doc(**over):
    d = {"schema": "botvaerk-manifest/1", "owner": "dad", "stages": STAGES, "parts": []}
    d.update(over)
    return json.dumps(d)


class ManifestTest(unittest.TestCase):
    def test_valid(self):
        m = mf.loads(doc(not_used={"skill:x": "not needed"}))
        self.assertEqual(m["owner"], "dad")

    def test_unknown_key_fails(self):
        with self.assertRaisesRegex(mf.ManifestError, "unknown key 'extra'"):
            mf.loads(doc(extra=1))

    def test_unknown_stage_fails(self):
        with self.assertRaisesRegex(mf.ManifestError, "unknown key 'dream'"):
            mf.loads(doc(stages={"dream": {"used": True}}))

    def test_newer_minor_hint_on_unknown_key_stage_and_not_used_kind(self):
        hint = "if this manifest was written for a newer toolkit, update the toolkit ref"
        for bad in (doc(extra=1), doc(stages={"dream": {"used": True}}), doc(not_used={"skil:x": "why"})):
            with self.assertRaisesRegex(mf.ManifestError, hint):
                mf.loads(bad)

    def test_newer_major_needs_newer_toolkit(self):
        with self.assertRaisesRegex(mf.NeedsNewerToolkit, "needs a newer toolkit"):
            mf.loads(doc(schema="botvaerk-manifest/2", surprise=True))

    def test_missing_or_bad_schema_field(self):
        for bad in ({"owner": "x"}, {"schema": "other/1"}, []):
            with self.assertRaises(mf.ManifestError):
                mf.validate(bad)

    def test_unused_stage_needs_reason(self):
        with self.assertRaisesRegex(mf.ManifestError, "reason"):
            mf.loads(doc(stages={"operate": {"used": False}}))
        mf.loads(doc(stages={"operate": {"used": False, "reason": "no prod yet"}}))

    def test_types_and_not_used_key(self):
        with self.assertRaisesRegex(mf.ManifestError, "must be boolean"):
            mf.loads(doc(stages={"new": {"used": "yes"}}))
        with self.assertRaisesRegex(mf.ManifestError, "<kind>:<name>"):
            mf.loads(doc(not_used={"nokind": "why"}))
        with self.assertRaisesRegex(mf.ManifestError, "not valid JSON"):
            mf.loads("{")

    def test_duplicate_keys_rejected(self):
        with self.assertRaisesRegex(mf.ManifestError, "duplicate key 'owner'"):
            mf.loads(doc().replace('"owner": "dad"', '"owner": "dad", "owner": "mum"'))

    def test_not_used_kind_and_declared_overlap(self):
        with self.assertRaisesRegex(mf.ManifestError, "unknown kind 'skil'"):
            mf.loads(doc(not_used={"skil:x": "why"}))
        mf.loads(doc(not_used={"inventory:coverage": "why"}))
        with self.assertRaisesRegex(mf.ManifestError, "also declared in parts"):
            mf.loads(doc(parts=[{"kind": "skill", "name": "x", "path": "p"}], not_used={"skill:x": "why"}))

    def test_schema_leading_zero_rejected(self):
        for bad in ("botvaerk-manifest/01", "botvaerk-manifest/0"):
            with self.assertRaises(mf.ManifestError):
                mf.loads(doc(schema=bad))

    def test_part_needs_kind(self):
        with self.assertRaisesRegex(mf.ManifestError, "kind"):
            mf.loads(doc(parts=[{"path": "x"}]))


if __name__ == "__main__":
    unittest.main()
