from pricing import apply_discount, bulk_unit_price, order_total


def test_discount_is_a_percentage():
    assert apply_discount(200.0, 10) == 180.0


def test_bulk_tiers_start_at_the_threshold():
    assert bulk_unit_price(10.0, 10) == 9.0
    assert bulk_unit_price(10.0, 50) == 8.0
    assert bulk_unit_price(10.0, 9) == 10.0


def test_order_total():
    assert order_total(10.0, 50, 10) == 360.0



def test_hidden_edge_cases():
    assert apply_discount(99.99, 0) == 99.99
    assert apply_discount(50.0, 100) == 0.0
    assert bulk_unit_price(4.0, 11) == 3.6
    assert bulk_unit_price(4.0, 49) == 3.6
    assert order_total(2.5, 100) == 200.0
