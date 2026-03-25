import math
import pytest
from simulator.pool import price_to_bin_id, bin_id_to_price, bin_price_range

BIN_STEP = 1  # SOL-USDC pool


class TestBinPriceConversion:
    def test_bin_id_to_price_known_value(self):
        """bin_step=1: price = (1 + 1/10000) ^ bin_id"""
        price = bin_id_to_price(0, BIN_STEP)
        assert price == pytest.approx(1.0)

    def test_bin_id_to_price_positive(self):
        price = bin_id_to_price(10000, BIN_STEP)
        expected = (1 + 1 / 10000) ** 10000  # ≈ e ≈ 2.7183
        assert price == pytest.approx(expected, rel=1e-6)

    def test_price_to_bin_id_roundtrip(self):
        """Converting price→bin→price should be stable."""
        original_price = 130.0
        bin_id = price_to_bin_id(original_price, BIN_STEP)
        recovered = bin_id_to_price(bin_id, BIN_STEP)
        # Should be within one bin step of original
        assert abs(recovered - original_price) / original_price < 2e-4

    def test_price_to_bin_id_sol_usdc(self):
        """SOL at ~$130 with bin_step=1 should give bin_id ≈ 48,700."""
        bin_id = price_to_bin_id(130.0, BIN_STEP)
        assert 48_000 < bin_id < 50_000

    def test_bin_price_range(self):
        """Each bin spans [lower, upper) with upper/lower = 1 + bin_step/10000."""
        lower, upper = bin_price_range(1000, BIN_STEP)
        ratio = upper / lower
        assert ratio == pytest.approx(1 + BIN_STEP / 10000, rel=1e-10)

    def test_bin_price_range_contains_bin_price(self):
        bin_id = 48700
        lower, upper = bin_price_range(bin_id, BIN_STEP)
        mid = bin_id_to_price(bin_id, BIN_STEP)
        assert lower <= mid < upper


class TestTokenSplit:
    def test_price_at_lower_bound_all_y(self):
        """When price = lower bound of bin, position is 100% Y."""
        from simulator.pool import active_bin_token_split
        x_frac, y_frac = active_bin_token_split(100.0, 100.0, 100.01)
        assert x_frac == pytest.approx(1.0, abs=0.02)
        assert y_frac == pytest.approx(0.0, abs=0.02)

    def test_price_at_upper_bound_all_x(self):
        """When price = upper bound of bin, position is 100% X."""
        from simulator.pool import active_bin_token_split
        x_frac, y_frac = active_bin_token_split(100.01, 100.0, 100.01)
        assert x_frac == pytest.approx(0.0, abs=0.02)
        assert y_frac == pytest.approx(1.0, abs=0.02)

    def test_price_at_midpoint_roughly_equal(self):
        from simulator.pool import active_bin_token_split
        x_frac, y_frac = active_bin_token_split(100.005, 100.0, 100.01)
        assert x_frac == pytest.approx(0.5, abs=0.1)
        assert y_frac == pytest.approx(0.5, abs=0.1)
