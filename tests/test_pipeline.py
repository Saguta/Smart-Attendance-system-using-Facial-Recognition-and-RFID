import json
from collections import Counter
from pathlib import Path

from deltalake import DeltaTable

from pipeline.run import run

EXPECTED = json.loads((Path(__file__).parent.parent / "sample_data" / "expected.json").read_text())


def read(data_dir, table):
    return DeltaTable(str(data_dir / "lakehouse" / table)).to_pyarrow_table().to_pylist()


def test_sample_data_gives_expected_results(sample_landing):
    counts = run(sample_landing)
    events = Counter(r["status"] for r in read(sample_landing, "silver/attendance_events"))
    attendance = Counter(r["status"] for r in read(sample_landing, "gold/attendance"))
    for status in ("present", "late", "duplicate", "departure", "refused"):
        assert events[status] == EXPECTED[status], status
    for status in ("present", "late", "absent"):
        assert attendance[status] == EXPECTED[status], status
    assert counts["silver.quarantine"] == EXPECTED["quarantine"]
    # bronze keeps everything, including the broken and re-sent lines
    lines = (sample_landing / "landing" / "scans" / "scans.jsonl").read_text().splitlines()
    assert counts["bronze.scans"] == len(lines)


def test_running_twice_does_not_duplicate(sample_landing):
    assert run(sample_landing) == run(sample_landing)
