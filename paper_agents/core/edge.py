"""Entry rule shared by the prediction market agents."""


def has_edge(model_prob, ask, min_ratio=2.0, min_points=0.10, max_price=0.60, min_price=0.01):
    """Buy Yes when the model's probability is at least `min_ratio` x the ask (cheap brackets)
    or at least `min_points` above it. Prices above `max_price` are skipped: they are not asymmetric."""
    if ask is None or ask < min_price or ask > max_price:
        return False
    return model_prob >= min_ratio * ask or model_prob - ask >= min_points


def stake_contracts(allowed_cost, ask, fee_fn):
    """Whole contracts that fit in allowed_cost including the taker fee."""
    n = int(allowed_cost // ask)
    while n > 0 and n * ask + fee_fn(ask, n) > allowed_cost:
        n -= 1
    return n
