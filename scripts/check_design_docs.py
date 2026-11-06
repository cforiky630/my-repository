"""Check design artifacts only; this is not a RAG/backend test suite.

Run from any directory: uv run --no-project --python 3.11 scripts/check_design_docs.py
Uses only the Python standard library; does not call models or external services.
"""

from __future__ import annotations

import json
import re
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    docs = root / "docs"
    errors: list[str] = []
    numbered = sorted(docs.glob("[0-9][0-9][0-9]-*.md"))
    numbers = [int(path.name[:3]) for path in numbered]
    if numbers != list(range(15)):
        errors.append(f"Expected docs 000..014 exactly once, got {numbers}")

    link_count = 0
    for path in sorted(docs.rglob("*.md")):
        body = path.read_text(encoding="utf-8")
        if body.count("```") % 2:
            errors.append(f"{path.relative_to(root)}: unbalanced code fences")
        for block in re.findall(r"```json\s*\n(.*?)\n```", body, re.S):
            try:
                json.loads(block)
            except json.JSONDecodeError as exc:
                errors.append(f"{path.relative_to(root)}: invalid JSON example: {exc}")
        for match in re.finditer(r"\[[^\]\n]+\]\(([^)]+)\)", body):
            target = match.group(1).strip("<>")
            if re.match(r"[a-z][a-z0-9+.-]*://", target, re.I) or target.startswith("#"):
                continue
            local_part = target.split("#", 1)[0]
            if not (path.parent / local_part).resolve().exists():
                errors.append(f"{path.relative_to(root)}: missing local link {target}")
            link_count += 1

    manual = (docs / "examples" / "synthetic-manual.md").read_text(encoding="utf-8")
    source_list = re.findall(r"<!-- source_id: ([a-z0-9-]+) -->", manual)
    sources = set(source_list)
    if len(sources) != len(source_list):
        errors.append("Synthetic manual has duplicate source_id anchors")
    dataset_path = docs / "examples" / "golden-smoke.jsonl"
    rows = []
    for line_number, line in enumerate(dataset_path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            errors.append(f"golden-smoke.jsonl:{line_number}: {exc}")

    required = {
        "qid", "question", "product_id", "product_version", "subject_groups",
        "expected_status", "answerability", "reference", "reference_facts",
        "relevant_source_ids", "required_evidence_groups", "tags",
    }
    statuses = {"answered", "needs_input", "troubleshooting", "refused", "escalated"}
    qids: set[str] = set()
    for row in rows:
        qid = row.get("qid", "<missing>")
        if qid in qids:
            errors.append(f"Duplicate qid: {qid}")
        qids.add(qid)
        if missing := required - row.keys():
            errors.append(f"{qid}: missing fields {sorted(missing)}")
        if row.get("expected_status") not in statuses:
            errors.append(f"{qid}: invalid expected_status")
        relevant = set(row.get("relevant_source_ids", []))
        if unknown := relevant - sources:
            errors.append(f"{qid}: unknown sources {sorted(unknown)}")
        groups = row.get("required_evidence_groups", [])
        for group in groups:
            if not group or set(group) - relevant:
                errors.append(f"{qid}: invalid evidence group {group}")
        if row.get("answerability") == "answerable" and not groups:
            errors.append(f"{qid}: answerable question needs evidence groups")
        if "support" in row.get("subject_groups", []) and any(s.startswith("restricted-") for s in relevant):
            errors.append(f"{qid}: support gold evidence includes restricted sources")
        if qid in {"S11", "S12", "S13", "S14"} and not row.get("initial_observations"):
            errors.append(f"{qid}: requires explicit initial observations")
        for initial in row.get("initial_observations", []):
            if initial.get("confirmed") is not True:
                errors.append(f"{qid}: initial observation must be confirmed")
            if initial.get("step_id") == "read_time":
                observation = initial.get("observation", {})
                difference = observation.get("absolute_difference_seconds")
                if observation.get("readable") is True:
                    if type(difference) is not int or difference < 0:
                        errors.append(f"{qid}: readable time needs nonnegative absolute difference")
                elif observation.get("readable") is not False or difference is not None:
                    errors.append(f"{qid}: unreadable time needs readable=false and null difference")
    if qids != {f"S{i:02d}" for i in range(1, 21)}:
        errors.append("Expected smoke qids S01..S20 exactly once")

    init_script = root / "deploy" / "vm" / "init" / "10-bootstrap.sh"
    if b"\r\n" in init_script.read_bytes():
        errors.append("Bootstrap shell script must use LF line endings")
    env_example = (root / "deploy" / "vm" / ".env.example").read_text(encoding="utf-8")
    for name in ("POSTGRES_PASSWORD", "RAG_APP_PASSWORD", "RAG_WORKER_PASSWORD", "RAG_MIGRATOR_PASSWORD"):
        if not re.search(rf"^{name}=$", env_example, re.M):
            errors.append(f"{name} template must remain empty")

    if errors:
        raise SystemExit("Design checks failed:\n" + "\n".join(f"- {error}" for error in errors))
    print(f"PASS: {len(numbered)} numbered docs, {link_count} local links, {len(sources)} source anchors, {len(rows)} smoke cases")
    print("Scope: document/fixture integrity only; no Docker, VM, model, PDF or backend execution.")


if __name__ == "__main__":
    main()
