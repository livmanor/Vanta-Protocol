"""The committed rainfall bundle is the model that was evaluated."""
import joblib


def test_shipped_rainfall_model_was_not_refit_on_the_test_years():
    bundle = joblib.load("models/rainfall/model.joblib")
    metrics = bundle["metrics"]
    assert metrics["refit_on_all_data"] is False
    assert metrics["shipped_model"] == "pre_2024_evaluated_model"
    assert metrics["passes_gate"] is True
    assert "rain_0d" in bundle["features"]
    assert "precipitation_probability_max" not in bundle["features"]
    assert len(bundle["features"]) == 22
    assert metrics["model_mae_mm"] < metrics["persistence_mae_mm"]
    assert metrics["model_mae_mm"] < metrics["climatology_mae_mm"]
    assert metrics["model_pr_auc"] > metrics["climatology_pr_auc"]
