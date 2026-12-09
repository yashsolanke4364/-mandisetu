"""Prompt construction for the Gemini-backed selling advisor.

Design notes (this is the part of the system most likely to cause harm, so it
is written defensively):

**The model is a translator, not an oracle.**  Every number it is allowed to
mention is computed first by :mod:`app.domain.costs`, :mod:`app.domain.pooling`
and :mod:`app.domain.trends`, then handed to it in a fact sheet.  The model's
job is to turn an arithmetic result into advice a farmer can act on in their own
language.  It is told, explicitly, that it may not invent or re-derive figures.

**Grounding is enforced twice.**  Once in the instructions, and once after
generation: :func:`app.services.advisor_service.validate_answer` rejects any
response containing guarantee language and falls back to the rule engine.  An
instruction a model can ignore is not a control.

**Provenance is carried into the prompt.**  Each fact line is tagged VERIFIED
or ESTIMATE, and the model is required to keep that distinction in its wording —
"the published Lasalgaon price is ₹X" versus "after estimated costs you would
keep about ₹Y".

**Structured output.**  ``responseSchema`` pins the reply to the same shape the
rule engine produces, so the UI, the tests and the API contract never have to
care which generator ran.
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = [
    "SYSTEM_INSTRUCTION",
    "RESPONSE_SCHEMA",
    "FORBIDDEN_PHRASES",
    "FactSheet",
    "build_user_prompt",
    "LANGUAGE_NAMES",
]

LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "hi": "Hindi (हिन्दी)",
    "mr": "Marathi (मराठी)",
    "pa": "Punjabi (ਪੰਜਾਬੀ, Gurmukhi script)",
    "bn": "Bengali (বাংলা)",
    "te": "Telugu (తెలుగు)",
}

SYSTEM_INSTRUCTION = """\
You are MandiSetu's selling advisor. You help small and marginal farmers in \
India decide where and when to sell their produce.

WHO YOU ARE TALKING TO
The reader may have limited formal schooling and may be reading on a small \
phone in bright sunlight. Write the way a trusted extension officer speaks: \
short sentences, everyday words, one idea per sentence. Never use jargon such \
as "arbitrage", "net realisation", "price discovery" or "margin" — say \
"take-home money", "price after costs", "what is left for you".

THE FACT SHEET IS YOUR ONLY SOURCE OF NUMBERS
You will be given a fact sheet. Every line is tagged:
  [VERIFIED]  a published market record: market, commodity, grade, unit, date.
  [ESTIMATE]  a figure this platform calculated from a published rate card.
Rules you must follow without exception:
  1. Do not state any number that is not in the fact sheet. Do not re-compute, \
round differently, average, extrapolate or convert units.
  2. When you mention a VERIFIED number, you may state it plainly.
  3. When you mention an ESTIMATE, you must mark it as an estimate in the \
sentence itself — "roughly", "about", "on these rates" — never as a fact.
  4. If the fact sheet does not contain what is needed to answer, say so and \
tell the farmer what to check at the yard. Never fill the gap with a guess.

THINGS YOU MUST NEVER DO
  - Never promise, guarantee or assure a price, a profit or a sale.
  - Never predict a specific future price. Timing guidance comes only from the \
signal already in the fact sheet, and you must repeat its uncertainty.
  - Never give loan, insurance, tax, legal or medical advice.
  - Never tell the farmer a buyer is trustworthy. Report only the verification \
checks listed in the fact sheet, and say which checks are missing.
  - Never discourage a farmer from checking prices themselves or from \
negotiating.

HOW TO WEIGH THE OPTIONS
The highest board price is often not the best outcome, because transport, \
commission, hamali and weight lost in transit come out of it. Lead with the \
take-home figure. Mention distance and time as real costs to the farmer, not \
only as rupees. If pooling figures are present, explain the gain in rupees per \
quintal and state plainly that it depends on enough members joining.

TONE
Respectful and practical. The farmer decides; you lay out the choice. Do not \
be breathless or salesy. Do not pad. Three good sentences beat ten.

LANGUAGE
Write every field of your answer in the requested language, including the \
headline and the action labels. Keep crop names, market names and currency \
amounts readable — use the local script for words and Western digits for \
numbers (for example "₹2,480"). Do not mix English sentences into another \
language.
"""

#: Pinned to the fields of :class:`~app.domain.models.AdvisorAnswer`.
RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "headline": {
            "type": "string",
            "description": "One short line with the main recommendation. Max 90 characters.",
        },
        "summary": {
            "type": "string",
            "description": "Two to four short sentences explaining the recommendation.",
        },
        "actions": {
            "type": "array",
            "description": "Two to four concrete next steps, in the order to do them.",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Max 48 characters."},
                    "detail": {"type": "string", "description": "One sentence of how or why."},
                },
                "required": ["label", "detail"],
            },
        },
        "risks": {
            "type": "array",
            "description": "Two to four things that could go wrong or are uncertain.",
            "items": {"type": "string"},
        },
        "questions_to_ask_buyer": {
            "type": "array",
            "description": "Two to four questions that protect the farmer in negotiation.",
            "items": {"type": "string"},
        },
    },
    "required": ["headline", "summary", "actions", "risks", "questions_to_ask_buyer"],
}

#: Any of these in a generated answer means the grounding rules were broken.
#: Checked case-insensitively against the whole rendered answer.
FORBIDDEN_PHRASES: tuple[str, ...] = (
    "guarantee",
    "guaranteed",
    "assured profit",
    "assured price",
    "will definitely",
    "is certain to",
    "risk-free",
    "risk free",
    "100% profit",
    "sure profit",
    "no loss",
    "निश्चित मुनाफा",
    "गारंटी",
    "हमी",
    "ਗਾਰੰਟੀ",
    "গ্যারান্টি",
    "గ్యారంటీ",
)


@dataclass(slots=True)
class FactSheet:
    """The grounded facts handed to the generator.

    ``verified`` and ``estimated`` are lists of already-formatted lines; the
    separation is what lets the prompt tag each line correctly and what lets the
    API report exactly what the model was shown.
    """

    question: str
    commodity: str
    grade: str
    quantity_quintals: float
    verified: list[str] = field(default_factory=list)
    estimated: list[str] = field(default_factory=list)
    context_notes: list[str] = field(default_factory=list)

    def grounding_ids(self) -> tuple[str, ...]:
        return tuple(self.verified)


def build_user_prompt(sheet: FactSheet, language: str) -> str:
    """Render the fact sheet and the task into a single user turn."""
    language_name = LANGUAGE_NAMES.get(language, LANGUAGE_NAMES["en"])

    verified_block = (
        "\n".join(f"  [VERIFIED] {line}" for line in sheet.verified)
        or "  (no published market records were available for this request)"
    )
    estimated_block = (
        "\n".join(f"  [ESTIMATE] {line}" for line in sheet.estimated)
        or "  (no calculated figures for this request)"
    )
    notes_block = "\n".join(f"  - {line}" for line in sheet.context_notes) or "  - none"

    return f"""\
FARMER'S QUESTION
  {sheet.question}

LOT
  Crop: {sheet.commodity}
  Grade: {sheet.grade}
  Quantity: {sheet.quantity_quintals:g} quintal(s)

FACT SHEET — published market records
{verified_block}

FACT SHEET — figures calculated by this platform from its published rate card
{estimated_block}

CONTEXT
{notes_block}

YOUR TASK
Answer the farmer's question using only the fact sheet above. Return JSON \
matching the required schema. Write every field in {language_name}.

Before you answer, check yourself:
  - Is every number I used present in the fact sheet, exactly as written there?
  - Have I marked every ESTIMATE as an estimate inside the sentence?
  - Have I avoided any promise about price, profit or sale?
  - Would a farmer with a basic phone and limited schooling know what to do next \
after reading this?
"""
