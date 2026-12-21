"""The deep-tier QA model rule, shared by validate.qa-tier and the merge bot's protected landing. Standard library only.

Family = the first word of the model name, lowercased, after a leading 'claude' is dropped ('Opus 5.5', 'claude-opus-5-5'
and 'OPUS' are opus; 'haiku (not opus)' is haiku). Never a substring match.
"""
import re

RANK = {"haiku": 1, "sonnet": 2, "opus": 3, "fable": 4}   # fable is accepted anywhere but never required
REQUIRED = ("opus", "sonnet", "haiku")                      # strongest first; the floor is the first one no builder used


def family(model):
    words = re.findall(r"[a-z0-9]+", (model or "").lower())
    if words and words[0] == "claude":
        words = words[1:]
    return words[0] if words else ""


def _models(built_models):
    if built_models is None:
        return []
    if isinstance(built_models, str):
        return [built_models]
    return [m for m in built_models if m]


def _floor(built_models):
    """The weakest family a deep QA may use: the strongest of opus, sonnet, haiku that no builder used (None when all three built)."""
    fams = {family(m) for m in _models(built_models)}
    for f in REQUIRED:
        if f not in fams:
            return f
    return None


def deep_qa_problem(qa_model, built_models):
    """None when `qa_model` may do the QA of a deep diff built by `built_models` (a model, None or a list), else the reason.

    The QA family must not be a builder family and must rank at least as high as the strongest of opus, sonnet, haiku that is not a
    builder family (fable > opus > sonnet > haiku; fable is accepted but never required). No or unknown builders: Opus (or Fable).
    So: builders {Opus}: Sonnet QA; {Sonnet} or none: Opus QA; {Opus, Sonnet}: Haiku (or Fable) QA."""
    qa = family(qa_model)
    models = _models(built_models)
    fams = {family(m) for m in models}
    names = ", ".join(f"'{m}'" for m in models)
    if qa and qa in fams:
        floor = _floor(models)
        hint = f"have a {floor.capitalize()} thread do the QA" if floor else "have a model outside all builder families (e.g. Fable) do the QA"
        return f"deep diff built on {names}: QA on {qa.capitalize()} is not independent; {hint}"
    floor = _floor(models)
    if floor is None:
        if RANK.get(qa, 0) > RANK["opus"]:
            return None
        return (f"deep diff built on Opus, Sonnet and Haiku ({names}): QA model '{qa_model}' must be outside all builder families "
                "(e.g. Fable); avoid mixed-model builds")
    if RANK.get(qa, 0) >= RANK[floor]:
        return None
    if "opus" in fams:
        return f"deep diff: QA model '{qa_model}' is too weak; the builder was Opus, so have a {floor.capitalize()} thread do the QA"
    return f"deep diff: QA model '{qa_model}' is not Opus-family; have an Opus thread redo the QA"


def deep_qa_note(qa_model, built_models):
    """A finding for a PASS on a deep diff that is weaker than the unmixed rule would give, else None (call after deep_qa_problem is None)."""
    models = _models(built_models)
    fams = {family(m) for m in models}
    qa = family(qa_model)
    if "opus" in fams and len(fams) == 1 and qa == "sonnet":
        return "builder was Opus, so an independent Sonnet QA is accepted"
    if len(fams) > 1 and "opus" in fams:
        return (f"built by several model families ({', '.join(sorted(fams))}): QA on {qa} is accepted as the strongest family not among the "
                "builders, a weaker-than-ideal QA because the stronger families built it; avoid mixed-model builds")
    return None
