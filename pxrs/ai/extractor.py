"""Extraction and classification.

Each function does one thing, takes its prompt from a file, and returns a
schema-validated object. The LLM is injected rather than imported at module
level so every one of these is testable with a fake adapter.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from pxrs.core.schemas import (
    AutomationJudgement,
    ExtractedEntity,
    OpportunitySet,
    TransitionSet,
)
from pxrs.guardrails.input_validation import wrap_untrusted
from pxrs.guardrails.output_validation import check_grounding

log = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


@lru_cache(maxsize=16)
def load_prompt(name: str) -> str:
    """Prompts are versioned files, not inline strings — so they diff in git."""
    return PROMPT_DIR.joinpath(f"{name}.txt").read_text().strip()


class Extractor:
    def __init__(self, llm=None, calls=None):
        self._llm = llm
        self._calls = calls

    def _client(self):
        if self._llm is None:
            from pxrs.ai.llm import get_llm

            self._llm = get_llm()
        return self._llm

    def extract_entity(self, name: str, entity_type: str,
                       sources: list[str]) -> ExtractedEntity:
        """Structured extraction from retrieved sources.

        Retrieved text is wrapped in delimiters and marked as data. That is a
        mitigation, not a guarantee — the real bound is that the return schema
        is enum- and length-constrained, so a successful injection can produce
        a wrong value but not an arbitrary one.
        """
        blocks = "\n\n".join(wrap_untrusted(s) for s in sources if s)
        user = (
            f"Entity type: {entity_type}\n"
            f"Entity name: {name}\n\n"
            f"{blocks or '(no sources retrieved)'}"
        )
        return self._client().extract(
            ExtractedEntity, load_prompt("extract_entity"), user
        )

    def classify_automation(self, activity_name: str,
                            description: str = "") -> AutomationJudgement:
        """The language half of automation potential.

        The model never sees the structural prior, so the two signals stay
        independent and the blend is meaningful.
        """
        user = f"Activity: {activity_name}\nDescription: {description or 'n/a'}"
        return self._client().extract(
            AutomationJudgement, load_prompt("classify_automation"), user
        )

    def generate_opportunities(self, activity_name: str, description: str = "",
                               sources: list[str] | None = None
                               ) -> OpportunitySet:
        blocks = "\n\n".join(wrap_untrusted(s) for s in (sources or []) if s)
        user = (
            f"Activity: {activity_name}\n"
            f"Description: {description or 'n/a'}\n\n{blocks}"
        ).strip()
        result = self._client().extract(
            OpportunitySet, load_prompt("generate_opportunities"), user
        )

        # Grounding: when sources were supplied, an opportunity whose terms
        # appear nowhere in them is dropped rather than stored unverified.
        if sources:
            corpus = " ".join(sources)
            kept = []
            for opportunity in result.opportunities:
                claim = f"{opportunity.title} {opportunity.capability}"
                grounding = check_grounding(claim, corpus, threshold=0.15)
                if grounding.grounded:
                    kept.append(opportunity)
                else:
                    log.info("dropped ungrounded opportunity: %s (overlap %.2f)",
                             opportunity.title, grounding.overlap)
            result = OpportunitySet(opportunities=kept)

        return result

    def classify_transitions(self, role_name: str, skills: list[str],
                             automation_profile: str) -> TransitionSet:
        user = (
            f"Role: {role_name}\n"
            f"Automation profile of this role's activities: {automation_profile}\n"
            f"Current skills:\n" + "\n".join(f"- {s}" for s in skills)
        )
        return self._client().extract(
            TransitionSet, load_prompt("classify_transitions"), user
        )
