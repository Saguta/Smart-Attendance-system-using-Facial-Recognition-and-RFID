# Smart attendance system (facial recognition + RFID)

A student is marked present only when the card and the face belong to the same enrolled person.

> **Status:** first version. The Python code has not been run or tested yet, the Arduino
> sketch has not been compiled, and the Fabric notebook has not been run in Fabric.

## How it fits together

```
RC522 + Arduino Mega --serial--> bridge --HTTP--> web app (Flask, SQLite, webcam face check)
                                                     | raw scan events (JSON lines)
                                                     v
                                   landing -> bronze -> silver -> gold -> reports   (PySpark, Delta)
```

| Layer | Contents |
|---|---|
| bronze | Every record exactly as received, including broken ones |
| silver | Cleaned and de-duplicated; each scan marked present, late, duplicate or refused; bad rows quarantined |
| gold | `attendance`, `student_summary`, `class_daily`, `refused_scans` |

## Run it (Windows)

```powershell
.\setup.bat        # once: downloads Python, Java, packages and face models
.\run.bat demo     # sample data at http://127.0.0.1:5000
.\run.bat          # your own, empty database
.\run.bat test     # automated tests
```

Data is stored in `%LOCALAPPDATA%\SmartAttendance`, outside this folder, so it is not uploaded to GitHub or OneDrive.

**Demo sign-in** (password `demo1234`): teacher `rudo@example.com`, student `tariro@example.com`.

**Real sign-up:** teachers need the code `TEACH-2026` (change it by setting `SA_TEACHER_CODE`).
Students take face photos with the webcam and can leave the card number empty to get a virtual card.

## Without the Arduino board

On the check-in page, pick a student's card from the list or type its number. In demo mode you can
also pretend the face matches or not. To imitate the reader, run `.\run.bat bridge --simulate`.

## With the board (later)

1. Wire the RC522 as described at the top of `arduino/attendance_reader/attendance_reader.ino`.
2. In the Arduino IDE, install the **MFRC522** library, choose **Arduino Mega 2560** and upload.
3. Close the Serial Monitor, then run `.\run.bat bridge --port COM3` (use your port).

## Sample data

`python sample_data/generate.py` creates two classes, 12 students and five days of scans, including
unknown cards, borrowed cards, double taps, re-sent events and broken records.
`sample_data/expected.json` holds the results the pipeline should produce.

## Microsoft Fabric

See `fabric/medallion_notebook.py`. It uses the same `pipeline/transforms.py` as the local run.

## Limits

- **A printed photo or a phone screen can fool the face check.** There is no liveness detection,
  so a teacher should be able to see the check-in station.
- Face templates are biometric personal data. Get consent, and follow your country's data
  protection law and your school's rules before using real students.
- The app listens on this computer only. Add HTTPS and stronger sign-in controls before putting
  it on a network.
