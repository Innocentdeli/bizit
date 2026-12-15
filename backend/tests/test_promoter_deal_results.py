"""Promoter deal sales count toward the campaign running when they were paid."""
import json
from datetime import datetime
from types import SimpleNamespace

from organism.promoter_deal_results import attribute_sales, campaign_for_sale, stored_totals


def _p(pid, start, deadline):
    return SimpleNamespace(id=pid, created_at=datetime.fromisoformat(start), deadline=deadline)


OLD = _p("old", "2026-11-01T09:00:00", "2026-11-30")
NEW = _p("new", "2026-12-05T09:00:00", "2026-12-31")


def test_sale_goes_to_latest_started_campaign_still_running():
    assert campaign_for_sale(datetime(2026, 11, 10), [OLD, NEW]) == "old"
    assert campaign_for_sale(datetime(2026, 12, 10), [OLD, NEW]) == "new"
    assert campaign_for_sale(datetime(2026, 11, 30, 23, 0), [OLD]) == "old"  # deadline day counts
    assert campaign_for_sale(datetime(2026, 12, 2), [OLD, NEW]) is None      # between campaigns
    assert campaign_for_sale(datetime(2026, 10, 1), [OLD, NEW]) is None      # before any campaign


def test_overlapping_campaigns_count_a_sale_once():
    overlap = _p("overlap", "2026-11-20T09:00:00", "2026-12-20")
    assert campaign_for_sale(datetime(2026, 11, 25), [OLD, overlap]) == "overlap"


def test_attribute_sales_skips_refunds_and_other_currencies():
    sales = [
        {"paidAt": "2026-12-10T10:00:00Z", "amount": 8000, "currency": "NGN", "promoterCommission": 800},
        {"paidAt": "2026-12-11T10:00:00Z", "amount": 8000, "currency": "NGN", "promoterCommission": 0},
        {"paidAt": "2026-12-12T10:00:00Z", "amount": 8000, "currency": "NGN", "refundedAt": "2026-12-13"},
        {"paidAt": "2026-12-12T10:00:00Z", "amount": 10, "currency": "USD"},
        {"paidAt": "2026-11-12T10:00:00Z", "amount": 5000, "currency": "NGN", "promoterCommission": 500},
    ]
    totals = attribute_sales(sales, [OLD, NEW])
    assert totals["new"] == {"customers": 2, "revenue": 16000.0, "commission": 800.0}
    assert totals["old"] == {"customers": 1, "revenue": 5000.0, "commission": 500.0}


def test_stored_totals_tolerates_missing_or_bad_json():
    assert stored_totals(SimpleNamespace(promoter_sales_json=None)) == {"customers": 0, "revenue": 0.0, "commission": 0.0}
    assert stored_totals(SimpleNamespace(promoter_sales_json="nope"))["customers"] == 0
    good = json.dumps({"customers": 3, "revenue": 9000, "commission": 900, "fetched_at": "x"})
    assert stored_totals(SimpleNamespace(promoter_sales_json=good)) == {"customers": 3, "revenue": 9000, "commission": 900}
