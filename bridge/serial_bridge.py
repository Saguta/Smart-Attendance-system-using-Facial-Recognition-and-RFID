"""Passes card numbers to the web app.

  With the Mega plugged in:   .\\run.bat bridge --port COM3
  Without a board:            .\\run.bat bridge --simulate      (type card numbers)
Keep the check-in page open in the browser; it picks the card up and checks the face.
"""
import argparse
import json
import urllib.error
import urllib.request

from app import config


def parse_line(line: str):
    """'UID:A1B2C3D4' -> 'A1B2C3D4'; anything else -> None."""
    line = line.strip()
    return line[4:] if line.startswith("UID:") and len(line) > 4 else None


def send(uid: str, url: str) -> None:
    req = urllib.request.Request(f"{url}/api/tap", data=json.dumps({"card_uid": uid}).encode(),
                                 headers={"Content-Type": "application/json", "X-Device-Token": config.DEVICE_TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=5):
            print(f"sent {uid}")
    except urllib.error.HTTPError as e:
        print(f"app refused {uid!r}: HTTP {e.code}")
    except OSError:
        print("could not reach the app. Is it running?")


def main() -> None:
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--port", help="serial port of the Mega, e.g. COM3")
    mode.add_argument("--simulate", action="store_true", help="type card numbers instead")
    p.add_argument("--url", default="http://127.0.0.1:5000")
    args = p.parse_args()

    if args.simulate:
        while True:
            uid = input("card number (blank to quit): ").strip()
            if not uid:
                return
            send(uid, args.url)

    import serial
    with serial.Serial(args.port, 9600, timeout=1) as port:
        print(f"listening on {args.port}. Ctrl+C to stop.")
        while True:
            uid = parse_line(port.readline().decode("ascii", errors="ignore"))
            if uid:
                send(uid, args.url)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        pass
