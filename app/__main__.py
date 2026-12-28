from waitress import serve

from app import config
from app.web import create_app

print("Smart Attendance is running at http://127.0.0.1:5000  (Ctrl+C to stop)", flush=True)
if config.DEMO_MODE:
    print("DEMO: teacher rudo@example.com, student tariro@example.com, password demo1234", flush=True)
serve(create_app(), host="127.0.0.1", port=5000, threads=4)
