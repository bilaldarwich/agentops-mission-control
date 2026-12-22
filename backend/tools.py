"""Approved, input-only tools. None execute arbitrary commands or access networks."""
from __future__ import annotations
import json
import re

TOOLS = {
    "extract_highlights": {"description": "Extract up to six bounded release-note highlights.", "permission": "read"},
    "inspect_evidence": {"description": "Count and classify health observations supplied by the operator.", "permission": "read"},
    "summarize_input": {"description": "Normalize and excerpt operator-provided text.", "permission": "read"},
    "publish_note": {"description": "Save the generated result to the internal notes archive.", "permission": "approval"},
}

WORKFLOWS = {
    "release_review": {
        "label": "Release review", "description": "Extract noteworthy release changes and prepare a concise review.",
        "tool": "extract_highlights", "example": "- Improve gateway startup\n- Add request timeout\n- Fix retry behavior\n- Update dependency checks",
    },
    "health_review": {
        "label": "Service health review", "description": "Classify provided observations; no host or network access.",
        "tool": "inspect_evidence", "example": "API: healthy\nWorker: warning - queue lag\nDatabase: healthy\nBackup: failed - checksum mismatch",
    },
    "research_digest": {
        "label": "Research digest", "description": "Organize a set of user-provided observations into a brief.",
        "tool": "summarize_input", "example": "The team reduced manual data entry by automating reports. The next milestone is to add approval checks and integration tests.",
    },
}


def extract_highlights(text: str) -> dict:
    bullets = [re.sub(r"^[-*]\s+", "", x.strip())[:240] for x in text.splitlines() if re.match(r"^[-*]\s+", x.strip())]
    if not bullets:
        bullets = [" ".join(text.split())[:700]] if text.strip() else []
    return {"highlights": bullets[:6], "included": min(len(bullets), 6)}


def inspect_evidence(text: str) -> dict:
    rows = []
    for line in text.splitlines()[:30]:
        if not line.strip():
            continue
        value = line.strip()[:240]
        lower = value.lower()
        if re.search(r"\b(failed|error|unhealthy|down)\b", lower):
            status = "issue"
        elif re.search(r"\b(warning|degraded|lag|slow)\b", lower):
            status = "warning"
        elif re.search(r"\b(healthy|ok|online|passed|running)\b", lower):
            status = "healthy"
        else:
            status = "unknown"
        rows.append({"observation": value, "status": status})
    return {"observations": rows, "counts": {s: sum(x["status"] == s for x in rows) for s in ("healthy", "warning", "issue", "unknown")}}


def summarize_input(text: str) -> dict:
    normalized = " ".join(text.split())
    return {"excerpt": normalized[:1000], "words": len(normalized.split()), "truncated": len(normalized) > 1000}


READ_FUNCTIONS = {"extract_highlights": extract_highlights, "inspect_evidence": inspect_evidence, "summarize_input": summarize_input}


def execute_read_tool(name: str, text: str) -> dict:
    if name not in READ_FUNCTIONS:
        raise ValueError("Tool not available for read-only execution")
    return READ_FUNCTIONS[name](text[:12000])


def demo_result(workflow: str, evidence: dict) -> str:
    """Deterministic offline result, never represented as LLM-generated."""
    if workflow == "release_review":
        bullets = "\n".join("- " + x for x in evidence["highlights"])
        return "Release review (offline demo)\n" + (bullets or "- No highlights provided.") + "\n\nRecommended next step: review changes and run a staged acceptance test before deployment."
    if workflow == "health_review":
        counts = evidence["counts"]
        alerts = [x["observation"] for x in evidence["observations"] if x["status"] in ("issue", "warning")]
        return f"Health review (operator-supplied evidence)\nHealthy: {counts['healthy']} | Warning: {counts['warning']} | Issues: {counts['issue']} | Unclassified: {counts['unknown']}\n\n" + ("Review: " + "; ".join(alerts) if alerts else "No issue or warning keywords identified.") + "\nThis is not a live infrastructure probe."
    return "Research digest (offline demo)\n" + evidence["excerpt"] + f"\n\nSource word count: {evidence['words']}. Review the original observations before relying on this extract."
