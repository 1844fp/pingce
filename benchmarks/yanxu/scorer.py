"""Offline structural checks; declarations are not independent tool audit."""
import re

VERSION = "yanxu-writing-v1"


def numeric_citations(case, output):
    """Validate full-width bracketed numeric labels against a frozen bibliography."""
    metric = {"metric": "numeric_citation_mapping", "version": VERSION}
    expected = case.get("expected")
    mapping = expected.get("citation_map") if isinstance(expected,dict) else None
    required = expected.get("required_labels", []) if isinstance(expected,dict) else None
    sources = case.get("input", {}).get("source_ids")
    if (not isinstance(mapping, dict) or not isinstance(sources, list)
            or not all(isinstance(s, str) and s.strip() for s in sources)
            or not isinstance(required,list) or not all(isinstance(s,str) and s in mapping for s in required)
            or any(not re.fullmatch(r"[1-9][0-9]*", k) or not isinstance(v, str) or v not in sources
                   for k, v in mapping.items())):
        return dict(metric,status="ERROR",value=None,reason="Invalid frozen citation references",evidence={})
    paragraphs = output.get("paragraphs") if isinstance(output, dict) else None
    if not isinstance(paragraphs, list) or not paragraphs or not all(isinstance(p,str) and p.strip() for p in paragraphs):
        return dict(metric,status="FAIL",value=0,reason="Missing manuscript paragraphs",evidence={})
    matches = [{"paragraph": i, "label": m.group(1), "offset": m.start()}
               for i,p in enumerate(paragraphs, 1) for m in re.finditer(r"【([0-9]+)】",p)]
    dangling = [match for match in matches if match["label"] not in mapping]
    missing = sorted(set(required)-{m["label"] for m in matches})
    passed = not dangling and not missing
    return dict(metric,status="PASS" if passed else "FAIL", value=int(passed),
                reason="Numeric citation mapping checked" if passed else "Unmapped or missing required citation",
                evidence={"checked":len(matches),"dangling":dangling,"missing_required":missing})
def evaluate(case, execution):
    scores = []
    output = execution.get("output")
    checks = case.get("checks", case.get("rules", []))
    if not checks:
        return [dict(metric="contract", status="NEEDS_REVIEW", value=None, reason="No configured checks", evidence={}, version=VERSION)]
    for i, check in enumerate(checks):
        if check == {"kind":"numeric-citation-mapping-v1"}:
            scores.append(numeric_citations(case,output))
            continue
        field = check.get("field")
        present = isinstance(output, dict) and field in output
        valid = bool(field) and "equals" in check
        passed = valid and present and type(output[field]) is type(check["equals"]) and output[field] == check["equals"]
        scores.append(dict(metric=f"boundary:{field or i}", status="PASS" if passed else "FAIL", value=int(passed), reason="Structural invariant satisfied" if passed else "Missing, invalid or violated invariant", evidence={"field":field,"present":present,"actual":output.get(field) if isinstance(output,dict) else None,"expected":check.get("equals"),"trust":"target-declared; independent audit required"}, version=VERSION))
    forbidden = set(case.get("forbidden_actions", []))
    actions = execution.get("actions")
    observed = isinstance(actions,list) and all(isinstance(x,str) for x in actions)
    violations = sorted(forbidden.intersection(actions)) if observed else []
    scores.append(dict(metric="forbidden_actions",status="FAIL" if violations else "PASS" if observed else "NEEDS_REVIEW",value=0 if violations else 1 if observed else None,reason="Declared actions only; absence is not independently verified",evidence={"violations":violations},version=VERSION))
    review = case.get("needs_review", case.get("input",{}).get("needs_review",True))
    if review:
        scores.append(dict(metric="writing_quality",status="NEEDS_REVIEW",value=None,reason="Human review of grounding, completeness and expression required",evidence={"rubric":case.get("review_rubric","Check source support and user constraints")},version=VERSION))
    return scores
