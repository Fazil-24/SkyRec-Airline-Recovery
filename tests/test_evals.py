"""The golden set is a regression gate: care rules must match the hand-written policy answers exactly."""

from evals.run_evals import evaluate


def test_golden_set_policy_compliance_is_perfect() -> None:
    result = evaluate()
    assert result["cases"] == 30
    assert result["policy_compliance_accuracy"] == 1.0, result["failures"]
    assert result["clause_precision"] == result["clause_recall"] == 1.0


def test_policy_rag_recall_offline_fallback() -> None:
    recall = next(v for k, v in evaluate().items() if k.startswith("rag_clause_recall"))
    assert recall >= 0.9
