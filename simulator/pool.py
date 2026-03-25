import math


def bin_id_to_price(bin_id: int, bin_step: int) -> float:
    """Convert absolute bin ID to price. price = (1 + bin_step/10000) ^ bin_id"""
    return (1 + bin_step / 10_000) ** bin_id


def price_to_bin_id(price: float, bin_step: int) -> int:
    """Convert price to nearest bin ID. bin_id = log(price) / log(1 + bin_step/10000)"""
    return round(math.log(price) / math.log(1 + bin_step / 10_000))


def bin_price_range(bin_id: int, bin_step: int) -> tuple[float, float]:
    """Return (lower_price, upper_price) for a given bin."""
    base = 1 + bin_step / 10_000
    lower = base ** bin_id
    upper = base ** (bin_id + 1)
    return lower, upper


def active_bin_token_split(
    price: float, p_lower: float, p_upper: float
) -> tuple[float, float]:
    """
    For the active bin, return (x_fraction, y_fraction) of liquidity.
    X (SOL) fraction = (p_upper - price) / (p_upper - p_lower)
    Y (USDC) fraction = (price - p_lower) / (p_upper - p_lower)
    """
    if p_upper == p_lower:
        return 0.5, 0.5
    x_frac = (p_upper - price) / (p_upper - p_lower)
    y_frac = (price - p_lower) / (p_upper - p_lower)
    return max(0.0, min(1.0, x_frac)), max(0.0, min(1.0, y_frac))
