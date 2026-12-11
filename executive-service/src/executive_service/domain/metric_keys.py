"""Pure literal types for measurable outcome metrics (no runtime dependencies)."""

from __future__ import annotations

from typing import Literal

MetricKey = Literal[
    "win_rate_pct",
    "new_leads_30d",
    "stale_open_leads",
    "open_pipeline_value",
    "paid_spend_30d",
    "blended_roas_30d",
    "blended_cpa_30d",
    "attributed_revenue_30d",
    "attributed_net_profit_30d",
    "attributed_orders_30d",
    "contribution_margin_pct_30d",
    "cod_failure_rate_pct",
    "delivery_success_pct",
    "email_open_rate_pct",
    "whatsapp_unanswered_threads_7d",
    "overdue_tasks",
    "custom",
]

Direction = Literal["increase", "decrease"]
