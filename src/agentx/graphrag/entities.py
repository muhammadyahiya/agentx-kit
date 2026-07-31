"""Entity + relationship extraction from a chunk of text.

Reuses ``agentx.structured.structured_model()`` (LangChain's ``with_structured_output``) to get a
validated ``ExtractionResult`` in one call. Small/local models (the default here is Ollama —
see ``GraphRAGConfig.entity_extraction_provider``) are often unreliable at the tool-calling that
``with_structured_output`` relies on internally, so a second attempt asks for raw JSON and parses
it tolerantly (strips Markdown fences, locates the outer ``{...}``) before giving up — mirroring
the JSON-in-content problem ``agentx.tools.coerce`` solves for tool calls, but for this module's
entities/relationships shape rather than a single tool-call object.

Extraction failure on any one chunk degrades to an empty result (logged) rather than raising, so
one bad chunk never aborts a whole ingestion run.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, Field

from ..providers import get_chat_model
from ..structured import structured_model

logger = logging.getLogger(__name__)

_EXTRACTION_PROMPT = """Extract entities and relationships from the text below.

Entities are people, organisations, concepts, or other named things mentioned in the text.
Relationships describe how two entities relate (e.g. RELATED_TO, DEFINED_BY, DEPENDS_ON).

Respond with ONLY a JSON object of this exact shape, no other text, no markdown fences:
{{"entities": [{{"name": "...", "type": "Concept|Person|Organisation|...", "description": "..."}}], \
"relationships": [{{"source": "entity name", "relation": "RELATED_TO|DEFINED_BY|DEPENDS_ON|...", "target": "entity name"}}]}}

TEXT:
{text}
"""


class ExtractedEntity(BaseModel):
    name: str
    type: str = "Concept"
    description: str = ""


class ExtractedRelationship(BaseModel):
    source: str
    relation: str = "RELATED_TO"
    target: str


class ExtractionResult(BaseModel):
    entities: list[ExtractedEntity] = Field(default_factory=list)
    relationships: list[ExtractedRelationship] = Field(default_factory=list)


def extract_entities(
    text: str, *, provider: str = "ollama", model: str = "llama3.2"
) -> ExtractionResult:
    """Extract entities + relationships from ``text`` using ``provider``/``model``.

    Never raises for extraction-quality reasons (bad/unparseable model output) — returns an
    empty ``ExtractionResult`` and logs instead, so a single problematic chunk cannot abort a
    batch ingestion run. Genuine setup errors (missing package, bad credentials) still propagate
    from ``get_chat_model``/``structured_model``.
    """
    if not text or not text.strip():
        return ExtractionResult()

    prompt = _EXTRACTION_PROMPT.format(text=text)

    try:
        llm = structured_model(ExtractionResult, provider, model)
        result = llm.invoke(prompt)
        return result if isinstance(result, ExtractionResult) else ExtractionResult.model_validate(result)
    except Exception as exc:  # noqa: BLE001 — structured output is best-effort, see module docstring
        logger.debug(
            "Structured entity extraction failed (%s); falling back to loose JSON parsing.", exc
        )

    try:
        response = get_chat_model(provider, model).invoke(prompt)
        data = _parse_loose_json(getattr(response, "content", response))
        if data is not None:
            return ExtractionResult.model_validate(data)
    except Exception as exc:  # noqa: BLE001 — degrade to an empty result, see module docstring
        logger.warning("Entity extraction failed for this chunk; skipping it. Error: %s", exc)

    return ExtractionResult()


def _parse_loose_json(content: Any) -> dict | None:
    """Tolerantly parse a JSON object out of ``content`` (str) or return ``None``."""
    if not isinstance(content, str):
        return None
    s = content.strip()
    if s.startswith("```"):
        s = s[3:]
        if s[:4].lower() == "json":
            s = s[4:]
        s = s.strip().rstrip("`").strip()
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(s[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None
