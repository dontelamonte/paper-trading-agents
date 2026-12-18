"""Risk caps enforced in code, outside any model."""
from dataclasses import dataclass
from datetime import date


@dataclass
class RiskLimits:
    account_size: float = 1000.0
    max_stake: float = 20.0           # max cost of a single bet/trade at entry
    max_open_pct: float = 0.15        # max total open cost as a share of the account
    max_open_per_group: float = 60.0  # e.g. per city-day or per data release
    daily_loss_stop_pct: float = 0.02 # stop opening new trades after this realized loss today


class RiskBook:
    def __init__(self, ledger, strategy, limits):
        self.ledger = ledger
        self.strategy = strategy
        self.limits = limits

    def open_cost(self, group=None):
        return sum(t.notional + t.entry_fee for t in self.ledger.open_trades(self.strategy)
                   if group is None or t.group == group)

    def halted_today(self, today=None):
        today = today or date.today().isoformat()
        return self.ledger.realized_pnl_on(today, self.strategy) <= -self.limits.daily_loss_stop_pct * self.limits.account_size

    def allowed_cost(self, group, today=None):
        """Largest new position cost allowed right now (0 means do not trade)."""
        if self.halted_today(today):
            return 0.0
        room_total = self.limits.max_open_pct * self.limits.account_size - self.open_cost()
        room_group = self.limits.max_open_per_group - self.open_cost(group)
        return max(0.0, min(self.limits.max_stake, room_total, room_group))
