"""
Rules for when platform money may leave MoniGrot.

Network balances (bounty commissions, gig earnings) are only safe to pay out
once every credit is traceable to a verified deposit. Until that ledger work
is finished, withdrawals stay off unless NETWORK_PAYOUTS_ENABLED=1.
"""
import os

PAYOUTS_PAUSED_MESSAGE = (
    "Withdrawals aren't available yet. Your balance is safe and stays in your account."
)


def network_payouts_enabled() -> bool:
    return os.getenv("NETWORK_PAYOUTS_ENABLED") == "1"
