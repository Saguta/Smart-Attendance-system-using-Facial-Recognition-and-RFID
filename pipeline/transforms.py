"""Medallion transforms. Pure PySpark, so the same code runs locally and in Microsoft Fabric.

bronze: the raw records exactly as they arrived (all text), plus where and when they came from
silver: typed, cleaned, de-duplicated, with an attendance decision on every scan
gold:   tables ready for dashboards and reports
"""
from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

try:
    from pipeline.threshold import MATCH_THRESHOLD
except ImportError:  # Fabric: the files sit side by side
    from threshold import MATCH_THRESHOLD

SCHEMAS = {
    "scans": ["event_id", "scanned_at", "card_uid", "session_id", "device_id", "face_score", "student_id", "liveness"],
    "students": ["student_id", "full_name", "student_number", "card_uid"],
    "classes": ["class_id", "code", "name", "late_after_min"],
    "enrollments": ["class_id", "student_id"],
    "sessions": ["session_id", "class_id", "started_at", "mode"],
}


MIN_STAY_MIN = 10  # a later scan this long after arriving counts as leaving


def silver(bronze: dict) -> dict:
    ts = lambda c: F.try_to_timestamp(F.col(c))
    num = lambda c, t: F.col(c).try_cast(t)
    uid = F.upper(F.regexp_replace(F.coalesce("card_uid", F.lit("")), "[^0-9A-Fa-f]", ""))

    students = bronze["students"].select(
        num("student_id", "long").alias("student_id"), "full_name", "student_number",
        uid.alias("card_uid")).dropDuplicates(["student_id"])
    classes = bronze["classes"].select(
        num("class_id", "long").alias("class_id"), "code", "name",
        num("late_after_min", "int").alias("late_after_min")).dropDuplicates(["class_id"])
    enrollments = bronze["enrollments"].select(
        num("class_id", "long").alias("class_id"),
        num("student_id", "long").alias("student_id")).dropDuplicates()
    sessions = bronze["sessions"].select(
        num("session_id", "long").alias("session_id"), num("class_id", "long").alias("class_id"),
        ts("started_at").alias("started_at"),
        F.coalesce("mode", F.lit("both")).alias("mode")).dropDuplicates(["session_id"])

    scans = bronze["scans"].select(
        "event_id", ts("scanned_at").alias("scanned_at"), uid.alias("card_uid"),
        num("session_id", "long").alias("session_id"), "device_id",
        num("face_score", "double").alias("face_score"),
        num("student_id", "long").alias("known_id"), "liveness")
    # Known session ids are needed to separate usable rows from broken ones.
    scans = scans.join(sessions.select("session_id", "class_id", "started_at", "mode"), "session_id", "left")

    problem = (F.when(F.col("event_id").isNull(), "missing event id")
               .when(F.col("scanned_at").isNull(), "bad timestamp")
               .when(F.col("card_uid") == "", "missing card")
               .when(F.col("started_at").isNull(), "unknown session"))
    scans = scans.withColumn("problem", problem)
    quarantine = scans.filter(F.col("problem").isNotNull()).select(
        "event_id", "card_uid", "session_id", "device_id", "problem")
    good = scans.filter(F.col("problem").isNull()).drop("problem").dropDuplicates(["event_id"])

    # The app records who the card belonged to at the time, so changing a card keeps history.
    # Records without it (such as the sample data) are matched on the card number.
    by_card = students.filter(F.col("card_uid") != "").select("card_uid", F.col("student_id").alias("card_owner"))
    good = (good.join(by_card, "card_uid", "left")
            .withColumn("student_id", F.coalesce("known_id", "card_owner"))
            .join(students.select("student_id", "full_name"), "student_id", "left")
            .join(enrollments.withColumn("enrolled", F.lit(True)), ["class_id", "student_id"], "left"))
    refusal = (F.when(F.col("student_id").isNull(), "unknown card")
               .when(F.col("enrolled").isNull(), "not in this class")
               .when((F.col("mode") != "rfid")
                     & (F.col("face_score").isNull() | (F.col("face_score") < MATCH_THRESHOLD)), "face mismatch")
               .when(F.col("liveness") == "failed", "liveness failed"))
    good = good.withColumn("refusal", refusal)

    # The first accepted scan is the arrival. Later ones are a departure or an accidental duplicate.
    order = Window.partitionBy("session_id", "student_id", "refusal").orderBy("scanned_at", "event_id")
    minutes = (F.unix_timestamp("scanned_at") - F.unix_timestamp("started_at")) / 60
    good = (good.join(classes.select("class_id", "late_after_min"), "class_id", "left")
            .withColumn("nth", F.row_number().over(order))
            .withColumn("arrived", F.min("scanned_at").over(Window.partitionBy("session_id", "student_id", "refusal")))
            .withColumn("status", F.when(F.col("refusal").isNotNull(), "refused")
                        .when((F.col("nth") > 1) & (F.unix_timestamp("scanned_at") - F.unix_timestamp("arrived")
                                                    >= MIN_STAY_MIN * 60), "departure")
                        .when(F.col("nth") > 1, "duplicate")
                        .when(minutes > F.coalesce("late_after_min", F.lit(10)), "late")
                        .otherwise("present")))
    events = good.select("event_id", "scanned_at", "session_id", "class_id", "student_id",
                         "full_name", "card_uid", "face_score", "device_id", "status", "refusal")

    return {"students": students, "classes": classes, "enrollments": enrollments,
            "sessions": sessions, "attendance_events": events, "quarantine": quarantine}


def gold(s: dict) -> dict:
    events = s["attendance_events"]
    accepted = events.filter(F.col("status").isin("present", "late")).select(
        "session_id", "student_id", "status", F.col("scanned_at").alias("checked_in_at"))
    left = (events.filter(F.col("status") == "departure")
            .groupBy("session_id", "student_id").agg(F.max("scanned_at").alias("checked_out_at")))

    attendance = (s["sessions"]
                  .join(s["classes"].select("class_id", "code", "name"), "class_id")
                  .join(s["enrollments"], "class_id")
                  .join(s["students"].select("student_id", "full_name", "student_number"), "student_id")
                  .join(accepted, ["session_id", "student_id"], "left")
                  .join(left, ["session_id", "student_id"], "left")
                  .withColumn("status", F.coalesce("status", F.lit("absent")))
                  .withColumn("session_date", F.to_date("started_at")))

    count = lambda v: F.sum((F.col("status") == v).cast("int")).alias(v)
    rate = F.round(100 * (F.col("present") + F.col("late")) / F.col("expected"), 1)

    def summary(df: DataFrame, keys) -> DataFrame:
        return (df.groupBy(*keys)
                .agg(F.count("*").alias("expected"), count("present"), count("late"), count("absent"))
                .withColumn("attendance_pct", rate))

    refusals = (events.filter(F.col("status") == "refused")
                .join(s["classes"].select("class_id", "code"), "class_id")
                .select("scanned_at", "code", "card_uid", "full_name", "refusal", "face_score"))

    return {
        "attendance": attendance,
        "student_summary": summary(attendance, ["student_id", "full_name", "student_number", "code"]),
        "class_daily": summary(attendance, ["class_id", "code", "name", "session_id", "session_date"]),
        "refused_scans": refusals,
    }
