"""The deep-tier QA model rule, shared by validate.qa-tier and the merge bot's protected landing. Standard library only.

Family = the first word of the model name, lowercased, after a leading 'claude' is dropped ('Opus 5.5', 'claude-opus-5-5'
and 'OPUS' are opus; 'haiku (not opus)' is haiku). Never a substring match.
"""
import re


def family(model):
    words = re.findall(r"[a-z0-9]+", (model or "").lower())
    if words and words[0] == "claude":
        words = words[1:]
    return words[0] if words else ""


def deep_qa_problem(qa_model, built_model):
    """None when `qa_model` may do the QA of a deep diff built by `built_model`, else the reason.

    Opus-family QA, except that a build on Opus takes a Sonnet-family QA (independence wins); Haiku always fails.
    An unknown or missing builder counts as not Opus."""
    qa, built = family(qa_model), family(built_model)
    if built == "opus":
        if qa == "opus":
            return f"deep diff built on Opus ('{built_model}'): QA on Opus is not independent; have a Sonnet thread do the QA"
        if qa != "sonnet":
            return f"deep diff: QA model '{qa_model}' is too weak; the builder was Opus, so have a Sonnet thread do the QA"
        return None
    if qa != "opus":
        return f"deep diff: QA model '{qa_model}' is not Opus-family; have an Opus thread redo the QA"
    return None
