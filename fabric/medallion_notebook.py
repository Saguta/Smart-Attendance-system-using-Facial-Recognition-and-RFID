# Microsoft Fabric notebook (PySpark). Paste each "CELL" into its own cell.
#
# Before running:
#   1. Create a Lakehouse and attach it to the notebook.
#   2. Upload pipeline/transforms.py and pipeline/threshold.py to Files/code/
#   3. Upload landing data to Files/landing/<name>/*.jsonl, for name in
#      scans, students, classes, enrollments, sessions.
#      (For the sample data, put sample_data/<name>.jsonl in Files/landing/<name>/.)
# `spark` already exists in Fabric notebooks.

# CELL 1
import sys
sys.path.append("/lakehouse/default/Files/code")
from pyspark.sql import functions as F
from transforms import SCHEMAS, silver, gold

spark.conf.set("spark.sql.session.timeZone", "UTC")

# CELL 2 - bronze: raw text, one row per landed line
bronze = {}
for name, columns in SCHEMAS.items():
    raw = spark.read.text(f"Files/landing/{name}/*.jsonl").filter(F.trim("value") != "")
    parsed = F.from_json("value", ", ".join(f"{c} STRING" for c in columns))
    df = raw.select(parsed.alias("r"), F.col("value").alias("_raw"),
                    F.input_file_name().alias("_source_file"),
                    F.current_timestamp().alias("_ingested_at")) \
            .select("r.*", "_raw", "_source_file", "_ingested_at")
    df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"bronze_{name}")
    bronze[name] = spark.table(f"bronze_{name}")

# CELL 3 - silver and gold
s = silver(bronze)
for layer, tables in (("silver", s), ("gold", gold(s))):
    for name, df in tables.items():
        df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{layer}_{name}")

# CELL 4 - quick check
display(spark.table("gold_class_daily").orderBy("session_date", "code"))
