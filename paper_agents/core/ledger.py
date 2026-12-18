"""Paper trade ledger stored as CSV.

The first 14 columns match the "Log" tab of the Paper trading strategy tracker, so
`python -m paper_agents export` output can be pasted straight into the sheet.
"""
import csv
import os
import uuid
from dataclasses import dataclass, field, asdict, fields
from datetime import date
from typing import Optional

LOG_COLUMNS = [
    "entry_date", "strategy", "asset", "side", "entry_price", "exit_price", "quantity",
    "fee_rate", "funding_other", "gross_pnl", "fees", "net_pnl", "exit_date", "notes",
]


@dataclass
class Trade:
    strategy: str
    asset: str
    side: str  # "Long" or "Short" (for prediction markets, Long = buy Yes)
    entry_price: float
    quantity: float
    entry_date: str = field(default_factory=lambda: date.today().isoformat())
    exit_price: Optional[float] = None
    fee_rate: float = 0.0  # per side, as a fraction of notional (0 when fees are absolute)
    funding_other: float = 0.0  # funding received (+) or paid (-), or other cash flows
    entry_fee: float = 0.0  # absolute fee paid on entry (e.g. Kalshi)
    exit_fee: float = 0.0
    exit_date: str = ""
    notes: str = ""
    trade_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "open"  # open | closed
    model_prob: Optional[float] = None
    market_ticker: str = ""
    group: str = ""  # risk group, e.g. a city-day or a release

    @property
    def notional(self):
        return self.entry_price * self.quantity

    def gross_pnl(self):
        if self.exit_price is None:
            return 0.0
        move = self.exit_price - self.entry_price
        if self.side == "Short":
            move = -move
        return move * self.quantity

    def fees(self):
        pct = 0.0
        if self.fee_rate:
            exit_px = self.exit_price if self.exit_price is not None else 0.0
            pct = (self.entry_price + exit_px) * self.quantity * self.fee_rate
        return pct + self.entry_fee + self.exit_fee

    def net_pnl(self):
        return self.gross_pnl() - self.fees() + self.funding_other

    def close(self, exit_price, exit_date=None, exit_fee=0.0, note=""):
        self.exit_price = float(exit_price)
        self.exit_date = exit_date or date.today().isoformat()
        self.exit_fee = exit_fee
        self.status = "closed"
        if note:
            self.notes = f"{self.notes}; {note}" if self.notes else note


class Ledger:
    def __init__(self, path):
        self.path = path
        self.trades = []
        if os.path.exists(path):
            self._load()

    def _load(self):
        names = {f.name: f for f in fields(Trade)}
        with open(self.path, newline="") as fh:
            for row in csv.DictReader(fh):
                kwargs = {}
                for key, value in row.items():
                    if key not in names:
                        continue
                    if value == "":
                        if key in ("exit_price", "model_prob"):
                            kwargs[key] = None
                            continue
                        if key in ("exit_date", "notes", "market_ticker", "group"):
                            kwargs[key] = ""
                            continue
                    if key in ("entry_price", "quantity", "fee_rate", "funding_other", "entry_fee",
                               "exit_fee", "exit_price", "model_prob"):
                        kwargs[key] = float(value) if value != "" else 0.0
                    else:
                        kwargs[key] = value
                self.trades.append(Trade(**kwargs))

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        cols = [f.name for f in fields(Trade)]
        tmp = self.path + ".tmp"
        with open(tmp, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=cols)
            writer.writeheader()
            for t in self.trades:
                row = asdict(t)
                writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
        os.replace(tmp, self.path)

    def add(self, trade):
        self.trades.append(trade)
        return trade

    def open_trades(self, strategy=None):
        return [t for t in self.trades if t.status == "open" and (strategy is None or t.strategy == strategy)]

    def closed_trades(self, strategy=None):
        return [t for t in self.trades if t.status == "closed" and (strategy is None or t.strategy == strategy)]

    def realized_pnl_on(self, day, strategy=None):
        return sum(t.net_pnl() for t in self.closed_trades(strategy) if t.exit_date == day)

    def export_log_rows(self):
        """Rows in the tracker Log tab's column order. Fees are folded into one dollar figure;
        the fee % column is left blank for trades with absolute fees."""
        rows = []
        for t in self.trades:
            rows.append({
                "entry_date": t.entry_date, "strategy": t.strategy, "asset": t.asset, "side": t.side,
                "entry_price": t.entry_price, "exit_price": "" if t.exit_price is None else t.exit_price,
                "quantity": t.quantity, "fee_rate": t.fee_rate or "", "funding_other": t.funding_other,
                "gross_pnl": round(t.gross_pnl(), 4), "fees": round(t.fees(), 4),
                "net_pnl": round(t.net_pnl(), 4), "exit_date": t.exit_date, "notes": t.notes,
            })
        return rows
