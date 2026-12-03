"""Docs screenshots with made-up demo data (run under Xvfb on the build box):
    xvfb-run -s "-screen 0 1600x940x24" python tools/screenshots.py
"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["QL_DATA_DIR"] = tempfile.mkdtemp(prefix="ql-shots-")

from PIL import ImageGrab  # noqa: E402

from qlaunch import gui  # noqa: E402
from qlaunch.agreement import AGREEMENT_VERSION  # noqa: E402
from qlaunch.db import DB  # noqa: E402

db = DB()
cats = {c["name"]: c["id"] for c in db.categories()}
fav, progs, folders, snips = (cats["Favorites sites"], cats["Programs"], cats["Folders and files"], cats["Snippets"])
for t, u, f in (("Weather", "weather.gov", 1), ("Wikipedia", "wikipedia.org", 0), ("Google Calendar", "calendar.google.com", 1),
                ("Google Drive", "drive.google.com", 0), ("Maps", "maps.google.com", 0)):
    db.add_item("link", t, u, fav, favorite=f)
db.add_item("program", "Notepad", r"C:\Windows\notepad.exe", progs, favorite=1)
db.add_item("program", "Calculator", r"C:\Windows\System32\calc.exe", progs)
db.add_item("folder", "Downloads", r"C:\Users\Me\Downloads", folders, favorite=1)
db.add_item("file", "Budget sheet", r"C:\Users\Me\Documents\Budget.xlsx", folders)
db.add_item("snippet", "My mailing address", "123 Example Street\nSpringfield", snips, favorite=1)
db.add_item("snippet", "Thanks reply", "Thanks so much! I'll get back to you soon.", snips)
n = db.save_note("Grocery list", "Milk\nEggs\nBread\nCoffee\nApples")
db.save_note("Ideas for the weekend", "Fix the porch light\nCall about the car\nTry the new pizza place")
db.add_item("note", "Grocery list", n, None, favorite=1)
now = datetime.now().replace(second=0, microsecond=0)
db.save_reminder("Call mom", (now + timedelta(days=1)).replace(hour=15, minute=0), "none")
db.save_reminder("Take out the trash", (now + timedelta(days=2)).replace(hour=19, minute=0), "weekly")
db.save_reminder("Pay the electric bill", (now + timedelta(days=10)).replace(hour=9, minute=0), "monthly")
db.save_todo("Renew library card", due_date=(now + timedelta(days=5)).strftime("%Y-%m-%d"))
db.save_todo("Back up phone photos")
db.save_med("Vitamin D", "1 tablet", "8am", start_date=(now + timedelta(days=1)).strftime("%Y-%m-%d"))
db.set("agreement.version", AGREEMENT_VERSION)
db.set("agreement.at", time.strftime("%Y-%m-%d %H:%M:%S"))
db.close()

out = os.path.join(HERE, "docs")
os.makedirs(out, exist_ok=True)
app = gui.App()
app.geometry("1600x900+0+0")


def grab(name):
    app.update()
    time.sleep(0.6)
    app.update()
    x, y = app.winfo_rootx(), app.winfo_rooty()
    im = ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height()), xdisplay=os.environ.get("DISPLAY"))
    p = os.path.join(out, f"screenshot_{name}.png")
    im.save(p, optimize=True)
    print(p, im.size)


steps = [("menu", lambda: app.show("menu")),
         ("reminders", lambda: app.show("reminders")),
         ("notes", lambda: (app.show("notes"), app._open_note(n))),
         ("meds", lambda: app.show("meds")),
         ("settings", lambda: app.show("settings"))]


def run(i=0):
    if i >= len(steps):
        from qlaunch.agreement import AGREEMENT_VERSION as V  # noqa
        app.db.set("agreement.version", "")
        app.show("agreement", gated=True)
        grab("agreement")
        app._quit()
        return
    name, fn = steps[i]
    fn()
    if name == "reminders":
        app.quick_var.set("remind me Friday 3pm to call mom")
    grab(name)
    app.after(100, lambda: run(i + 1))


app.after(800, run)
app.mainloop()
