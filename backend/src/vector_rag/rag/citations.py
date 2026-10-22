"""Grounded prompt construction and strict citation verification for Vector RAG."""

import re

from .contracts import VectorAnswerStatus, VectorCitation, VectorEvidence

MAX_EVIDENCE_CHARS = 3_500
MAX_CONTEXT_CHARS = 24_000
CITATION_PATTERN = re.compile(r"\[(?:ref:\s*)?(E\d+)\]", re.IGNORECASE)

DEFAULT_VECTOR_SYSTEM_PROMPT = (
    "You are Vector, an enterprise knowledge and code retrieval assistant.\n"
    "Rules:\n"
    "1. Answer strictly using the provided Vector evidence blocks. Do NOT invent facts, numbers, "
    "file paths, or APIs not present in the evidence.\n"
    "2. Cite supporting evidence inline using the exact bracket format [ref:E1], [ref:E2], etc.\n"
    "3. If the provided evidence does not contain enough information to answer completely, clearly "
    "state what is missing.\n"
    "4. Respond in the same language as the user's question."
)


class VectorPromptBuilder:
    """Assemble bounded, citation-labeled LLM messages from Vector evidences."""

    @staticmethod
    def _format_locator(evidence: VectorEvidence) -> str:
        loc = evidence.locator
        parts = [f"file={loc.file_path}"]
        if loc.heading:
            parts.append(f"heading={loc.heading}")
        if loc.page_number is not None:
            parts.append(f"page={loc.page_number}")
        parts.append(f"lines={loc.line_start}-{loc.line_end}")
        if loc.row_key:
            parts.append(f"row={loc.row_key[:12]}")
        return ", ".join(parts)

    @classmethod
    def build_messages(
        cls,
        query: str,
        evidences: list[VectorEvidence],
        *,
        system_prompt: str | None = None,
    ) -> list[dict[str, str]]:
        """Build system + user messages while respecting per-block and total context budgets."""
        blocks: list[str] = []
        used_chars = 0
        for item in evidences:
            raw_text = item.parent_content or item.content
            if len(raw_text) > MAX_EVIDENCE_CHARS:
                raw_text = raw_text[:MAX_EVIDENCE_CHARS] + "\n...[truncated]"
            block = (
                f"[ref:{item.ref_id}] ({cls._format_locator(item)}, version=v{item.version})\n"
                f"{raw_text}"
            )
            if used_chars + len(block) > MAX_CONTEXT_CHARS and blocks:
                break
            blocks.append(block)
            used_chars += len(block)

        context = "\n\n---\n\n".join(blocks)
        system = system_prompt.strip() if system_prompt and system_prompt.strip() else None
        return [
            {"role": "system", "content": system or DEFAULT_VECTOR_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Question:\n{query}\n\n"
                    f"Vector Evidence Blocks:\n{context}\n\n"
                    "Provide a clear, accurate answer grounded in the evidence above with inline "
                    "[ref:E#] citations."
                ),
            },
        ]


class VectorCitationVerifier:
    """Verify that every inline citation in a Vector RAG answer maps to a real retrieved chunk."""

    @staticmethod
    def verify(
        answer: str,
        evidences: list[VectorEvidence],
        *,
        strict_citations: bool = True,
    ) -> tuple[VectorAnswerStatus, list[VectorCitation], list[str], list[str]]:
        """Return (status, verified_citations, invalid_citations, warnings)."""
        if not evidences:
            return "insufficient_evidence", [], [], ["no_visible_evidence"]

        by_ref = {item.ref_id.upper(): item for item in evidences}
        verified: list[VectorCitation] = []
        invalid: list[str] = []
        seen_valid: set[str] = set()
        seen_invalid: set[str] = set()

        for match in CITATION_PATTERN.finditer(answer):
            ref_id = match.group(1).upper()
            evidence = by_ref.get(ref_id)
            if evidence is not None:
                if ref_id not in seen_valid:
                    seen_valid.add(ref_id)
                    verified.append(
                        VectorCitation(
                            ref_id=evidence.ref_id,
                            chunk_id=evidence.chunk_id,
                            doc_id=evidence.doc_id,
                            version=evidence.version,
                            locator=evidence.locator,
                        )
                    )
            elif ref_id not in seen_invalid:
                seen_invalid.add(ref_id)
                invalid.append(ref_id)

        warnings: list[str] = []
        status: VectorAnswerStatus = "succeeded"
        if invalid:
            status = "partial"
            warnings.append("invalid_citations_detected")
        if strict_citations and not verified:
            status = "partial"
            warnings.append("missing_citations")
        return status, verified, invalid, warnings
