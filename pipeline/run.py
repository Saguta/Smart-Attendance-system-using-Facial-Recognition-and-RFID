"""Run the medallion pipeline locally:  python -m pipeline.run

Landing files are read with Python and tables are saved with delta-rs, so Windows
does not need Hadoop's winutils.exe. All transformation work is done by Spark.
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pyarrow as pa
from deltalake import write_deltalake
from pyspark.sql import SparkSession

from app import config
from pipeline import transforms


def spark_session() -> SparkSession:
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("SPARK_LOCAL_IP", "127.0.0.1")
    return (SparkSession.builder.master("local[2]").appName("smart-attendance")
            .config("spark.driver.memory", "1g")
            .config("spark.sql.shuffle.partitions", "4")
            .config("spark.sql.session.timeZone", "UTC")
            .config("spark.ui.enabled", "false")
            .getOrCreate())


def read_landing(landing: Path, name: str) -> pa.Table:
    """Every value is kept as text: bronze must not lose or 'fix' anything."""
    files = sorted((landing / name).glob("*.jsonl"))
    now = datetime.now().isoformat(timespec="seconds")
    cols = transforms.SCHEMAS[name] + ["_raw", "_source_file", "_ingested_at"]
    rows = {c: [] for c in cols}
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                if not isinstance(rec, dict):
                    rec = {}
            except json.JSONDecodeError:
                rec = {}  # kept in _raw, ends up in silver quarantine
            for c in transforms.SCHEMAS[name]:
                v = rec.get(c)
                rows[c].append(None if v is None else str(v))
            rows["_raw"].append(line)
            rows["_source_file"].append(f.name)
            rows["_ingested_at"].append(now)
    return pa.table({c: pa.array(v, pa.string()) for c, v in rows.items()})


def save(table: pa.Table, path: Path) -> None:
    write_deltalake(str(path), table, mode="overwrite", schema_mode="overwrite")


def run(data_dir: Path = None) -> dict:
    data_dir = Path(data_dir or config.DATA_DIR)
    landing, lake = data_dir / "landing", data_dir / "lakehouse"
    spark = spark_session()
    counts = {}
    bronze = {}
    for name in transforms.SCHEMAS:
        table = read_landing(landing, name)
        save(table, lake / "bronze" / name)
        counts[f"bronze.{name}"] = table.num_rows
        bronze[name] = spark.createDataFrame(table)

    silver = transforms.silver(bronze)
    for layer, tables in (("silver", silver), ("gold", transforms.gold(silver))):
        for name, df in tables.items():
            table = df.toArrow()
            save(table, lake / layer / name)
            counts[f"{layer}.{name}"] = table.num_rows
    return counts


if __name__ == "__main__":
    for table, n in run().items():
        print(f"{table:32} {n:5} rows")
