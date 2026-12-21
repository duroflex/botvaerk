# Unit tests of botvaerk_gate.qa_model (the shared deep-tier QA model rule).
import unittest

from botvaerk_gate import qa_model as qm


class FamilyTest(unittest.TestCase):
    def test_family_is_the_first_word(self):
        for name, fam in (("Opus 5.5", "opus"), ("claude-opus-5-5", "opus"), ("Claude Sonnet 5.5", "sonnet"),
                          ("OPUS", "opus"), ("haiku (not opus)", "haiku"), ("", ""), (None, "")):
            self.assertEqual(qm.family(name), fam, name)


class RuleTest(unittest.TestCase):
    def ok(self, qa, built):
        return qm.deep_qa_problem(qa, built) is None

    def test_matrix(self):
        self.assertFalse(self.ok("Opus 5.5", "Opus 4.7"))      # not independent
        self.assertTrue(self.ok("Sonnet 5.5", "Opus 4.7"))
        self.assertTrue(self.ok("Opus 5.5", "Sonnet 5.5"))
        self.assertFalse(self.ok("Haiku 4.5", "Sonnet 5.5"))
        self.assertFalse(self.ok("Haiku 4.5", "Opus 4.7"))
        self.assertFalse(self.ok("haiku (not opus)", "Sonnet 5.5"))
        self.assertFalse(self.ok("Sonnet 5.5", "Haiku 4.5"))
        self.assertTrue(self.ok("Opus 5.5", None))             # unknown builder counts as not Opus
        self.assertFalse(self.ok("Sonnet 5.5", None))


class MultiBuilderTest(unittest.TestCase):
    def problem(self, qa, built):
        return qm.deep_qa_problem(qa, built)

    def test_opus_and_sonnet_builders_take_haiku_or_fable(self):
        built = ["Opus 5.5", "Sonnet 5.5"]
        self.assertIsNone(self.problem("Haiku 4.5", built))
        self.assertIsNone(self.problem("Fable 1", built))
        self.assertIsNotNone(self.problem("Opus 5.5", built))
        self.assertIsNotNone(self.problem("Sonnet 5.5", built))

    def test_single_builder_cases_still_hold(self):
        self.assertIsNone(self.problem("Sonnet 5.5", ["Opus 5.5"]))
        self.assertIsNotNone(self.problem("Haiku 4.5", ["Opus 5.5"]))
        self.assertIsNotNone(self.problem("Opus 5.5", ["Opus 5.5"]))
        self.assertIsNone(self.problem("Opus 5.5", ["Sonnet 5.5"]))
        self.assertIsNone(self.problem("Opus 5.5", []))
        self.assertIsNone(self.problem("Fable 1", "Sonnet 5.5"))
        self.assertIsNotNone(self.problem("Haiku 4.5", ["Sonnet 5.5"]))

    def test_all_three_families_built_needs_a_fourth(self):
        built = ["Opus 5.5", "Sonnet 5.5", "Haiku 4.5"]
        self.assertIsNotNone(self.problem("Opus 5.5", built))
        self.assertIsNotNone(self.problem("Haiku 4.5", built))
        self.assertIsNone(self.problem("Fable 1", built))

    def test_note_names_the_trade_off(self):
        note = qm.deep_qa_note("Haiku 4.5", ["Opus 5.5", "Sonnet 5.5"])
        self.assertIn("weaker-than-ideal", note)
        self.assertIn("avoid mixed-model builds", note)
        self.assertIsNone(qm.deep_qa_note("Opus 5.5", ["Sonnet 5.5"]))
