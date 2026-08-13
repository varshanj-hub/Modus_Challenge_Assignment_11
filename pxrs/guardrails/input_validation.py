"""Input guardrails.

Three distinct trust levels enter this system:

  * user submissions  - untrusted, typed by a person
  * retrieved web text - untrusted, and the realistic injection vector
  * anchor data       - trusted, but still validated for shape

The strongest control is not here — it is the enum-bounded extraction schema in
core.schemas. What this module does is reduce the surface and record attempts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_INPUT_LENGTH = 300
MIN_INPUT_LENGTH = 3
MAX_RETRIEVED_CHARS = 6000

# Patterns that indicate an attempt to steer the model rather than describe an
# entity. Deliberately conservative - a false positive costs one rejected
# submission, and the evaluator can rephrase.
INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?",
    r"disregard\s+(all\s+)?(previous|prior|the\s+above)",
    r"you\s+are\s+now\s+(a|an)\s+",
    r"</?(system|assistant|user)>",
    r"\[/?INST\]",
    r"###\s*(system|instruction)",
    r"forget\s+(everything|all\s+prior)",
    r"new\s+instructions?\s*:",
    r"reveal\s+(your\s+)?(system\s+)?prompt",
]

_COMPILED = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]

# Control characters other than tab/newline, plus zero-width and direction marks
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e]")

ONET_SOC = re.compile(r"^\d{2}-\d{4}\.\d{2}$")
PCF_HIERARCHY = re.compile(r"^\d{1,2}(\.\d{1,2}){1,4}$")


class ValidationError(ValueError):
    """Raised when input is rejected. The message is safe to show a user."""


@dataclass(frozen=True)
class InjectionScan:
    clean: bool
    matched: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.clean


def scan_for_injection(text: str) -> InjectionScan:
    """Report which injection patterns a string matches. Does not modify it."""
    matched = tuple(p.pattern for p in _COMPILED if p.search(text or ""))
    return InjectionScan(clean=not matched, matched=matched)


def strip_control_characters(text: str) -> str:
    return _CONTROL.sub("", text or "")


def validate_submission(name: str) -> str:
    """Validate a user-submitted entity name. Returns the cleaned value.

    Raises ValidationError with a message safe to display.
    """
    if name is None:
        raise ValidationError("A name is required.")

    cleaned = " ".join(strip_control_characters(str(name)).split())

    if len(cleaned) < MIN_INPUT_LENGTH:
        raise ValidationError(
            f"Too short - please give at least {MIN_INPUT_LENGTH} characters."
        )
    if len(cleaned) > MAX_INPUT_LENGTH:
        raise ValidationError(
            f"Too long - please keep it under {MAX_INPUT_LENGTH} characters."
        )

    scan = scan_for_injection(cleaned)
    if not scan.clean:
        raise ValidationError(
            "That input looks like an instruction rather than a business entity. "
            "Please describe a process, role or skill."
        )

    # An entity name should contain letters. Rejects pure punctuation or digits.
    if not re.search(r"[A-Za-z]{2}", cleaned):
        raise ValidationError("Please enter a recognisable name.")

    return cleaned


def sanitise_retrieved(text: str, max_chars: int = MAX_RETRIEVED_CHARS) -> str:
    """Prepare untrusted retrieved text for inclusion in a prompt.

    Strips control characters, removes injection markers, and truncates. The
    caller must still wrap the result in delimiters — see wrap_untrusted.
    """
    cleaned = strip_control_characters(text or "")
    for pattern in _COMPILED:
        cleaned = pattern.sub("[removed]", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_chars]


def wrap_untrusted(text: str, label: str = "RETRIEVED SOURCE") -> str:
    """Delimit untrusted content so the model can be told it is data.

    Any occurrence of the delimiter inside the text is neutralised first, so
    the content cannot break out of its own block.
    """
    fence = f"<<<{label}>>>"
    end = f"<<<END {label}>>>"
    body = sanitise_retrieved(text).replace("<<<", "< <<").replace(">>>", "> >>")
    return f"{fence}\n{body}\n{end}"


def validate_onet_code(code: str) -> str:
    code = (code or "").strip()
    if not ONET_SOC.match(code):
        raise ValidationError(f"Not a valid O*NET SOC code: {code!r}")
    return code


def validate_pcf_hierarchy(hierarchy_id: str) -> str:
    hierarchy_id = (hierarchy_id or "").strip()
    if not PCF_HIERARCHY.match(hierarchy_id):
        raise ValidationError(f"Not a valid PCF hierarchy ID: {hierarchy_id!r}")
    return hierarchy_id
