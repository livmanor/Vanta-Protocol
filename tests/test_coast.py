"""North Indian Ocean distance-to-land mask."""
from backend.ml.coast import distance_to_land_km


def test_hyderabad_is_inland():
    land = distance_to_land_km(17.385, 78.4867)
    assert land["covered"] is True
    assert land["on_land"] is True
    assert land["dist2land_km"] == 0.0


def test_bay_of_bengal_is_offshore():
    land = distance_to_land_km(15.0, 88.0)
    assert land["on_land"] is False
    assert 200 < land["dist2land_km"] < 900
    assert land["source"] == "natural_earth_50m"


def test_outside_the_mask_is_not_a_measurement():
    land = distance_to_land_km(0.0, 0.0)
    assert land["covered"] is False
    assert land["dist2land_km"] is None
