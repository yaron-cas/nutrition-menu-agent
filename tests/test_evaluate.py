"""The success metric (proposal, section 10) on the 12 evaluation cases, with the mock model."""
from src.evaluate import CASES, evaluate


def test_success_metric_on_12_cases():
    res = evaluate()
    assert len(CASES) == 12 and res["total"] == 12
    assert res["unapproved_saves"] == 0                      # never saved without approval
    assert res["passed"] >= 10 and res["metric_met"]
    weekly = res["rows"][0]
    assert not weekly["passed"] and "one day only" in weekly["seen"]   # a known gap: 7 days are not built yet
