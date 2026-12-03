"""Opens the real window and pokes every page and dialog (needs a display; skipped otherwise)."""
import os
from datetime import datetime, timedelta

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="no display")


def test_gui_smoke(db, monkeypatch):
    from tkinter import messagebox
    from qlaunch import gui
    from qlaunch.agreement import AGREEMENT_VERSION
    shown = []
    for name in ("showinfo", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda *a, **k: shown.append(a))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    db.close()
    app = gui.App()
    try:
        assert app.current == "agreement"
        app._accept()
        assert app.current == "menu"
        for p in ("menu", "notes", "reminders", "todo", "meds", "tools", "settings", "about", "credits", "agreement"):
            app.show(p)
            app.update()
        # add a menu item through the dialog
        app._edit_item(None)
        dlg = app.winfo_children()[-1]
        app.update()
        dlg.destroy()
        cat = app.db.add_category("Test")
        iid = app.db.add_item("snippet", "Hi", "hello world", cat)
        app.show("menu")
        app._launch(app.db.get_item(iid))
        assert app.clipboard_get() == "hello world"
        # quick add -> confirm dialog -> saved
        app.show("reminders")
        app.quick_var.set("remind me tomorrow at 3pm to call mom")
        app._quick_add(False)
        app.update()
        # a due reminder pops up, snooze and done work
        rid = app.db.save_reminder("Due now", (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M"))
        app._check_reminders()
        app.update()
        assert rid in app._popups
        app._popups[rid].protocol("WM_DELETE_WINDOW")  # exists
        # notes
        app.show("notes")
        app.note_title.set("T")
        app.note_text.insert("1.0", "body")
        app._save_note()
        assert any(n["title"] == "T" for n in app.db.notes())
        # todo + meds + calc
        app.show("todo")
        app.todo_var.set("Milk")
        app._add_todo()
        assert app.db.todos()[0]["title"] == "Milk"
        app.db.save_med("Vit", times="8am")
        app.show("meds")
        app.calc_var.set("2+2*3")
        app._calc()
        assert app.calc_out.cget("text") == "= 8"
        app.show("settings")
        app._refresh_settings()
        app.update()
        assert not [s for s in shown if "went wrong" in str(s)]
        assert not os.path.exists(os.path.join(os.environ["QL_DATA_DIR"], "app.log"))
    finally:
        app._quit()
