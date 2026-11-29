"""The flood CLI must refuse to fit a classifier on positive-only labels."""
from pathlib import Path

from scripts.train_model import main


def test_data_flag_refuses_and_writes_nothing(capsys, tmp_path):
    out = tmp_path / "flood"
    code = main(["--data", "data/labels/hyderabad_events.csv", "--out", str(out)])
    assert code == 2
    assert not out.exists()
    text = capsys.readouterr().out
    assert "0 verified negatives" in text
    assert "No flood classifier was fit" in text


def test_missing_label_path_names_the_real_file(capsys):
    code = main(["--data", "data/hyderabad_events.csv"])
    assert code == 2
    text = capsys.readouterr().out
    assert "not found" in text
    assert "data/labels/hyderabad_events.csv" in text


def test_loeo_refuses_single_class(capsys):
    code = main(["loeo"])
    assert code == 2
    text = capsys.readouterr().out
    assert "0 verified negatives" in text
    assert "event_day_eval" in text


def test_no_model_directory_was_created_in_the_repo():
    assert not Path("models/flood/model.joblib").exists()
