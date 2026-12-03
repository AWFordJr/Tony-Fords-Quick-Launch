"""The window. Tkinter, DPI-aware, 1600x900 by default, dark theme with a teal accent."""
import os
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from datetime import datetime
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import APP_NAME, APP_TITLE, CREDIT, VERSION, calc, gapi, gemini, google_auth, guide, quickparse
from . import reminders as R
from . import secretstore, sync, system
from .agreement import AGREEMENT_IS_DRAFT, AGREEMENT_TEXT, AGREEMENT_TITLE, AGREEMENT_VERSION
from .db import DB, ITEM_KINDS, now_iso
from .paths import backups_dir, data_dir, file_in_data, resource_path

BG = "#120f26"
PANEL = "#1c1838"
PANEL2 = "#28234d"
LINE = "#3a3470"
FG = "#eeeefe"
MUTED = "#aaa6d6"
ACCENT = "#2dd4bf"          # teal (the downloader uses gold)
ACCENT_LIGHT = "#99f6e4"
ACCENT_DARK = "#0f3b38"
GOOD = "#34d399"
BAD = "#fb7185"
WARN = "#fbbf24"

DEFAULT_W, DEFAULT_H = 1600, 900
KIND_LABEL = {"link": "Web link", "program": "Program", "folder": "Folder", "file": "File",
              "snippet": "Text snippet", "note": "Note", "reminder": "Reminder"}
KIND_TAG = {"link": "WEB", "program": "APP", "folder": "FOLDER", "file": "FILE", "snippet": "COPY",
            "note": "NOTE", "reminder": "REMIND"}
SNOOZES = [("5 minutes", 5), ("10 minutes", 10), ("30 minutes", 30), ("1 hour", 60), ("3 hours", 180),
           ("Tomorrow", 24 * 60)]
MEDS_NOTICE = ("Quick Launch is a personal reminder tool only. It is NOT medical advice and NOT a medical device. "
               "It doesn't check doses or mixes, and a reminder can be late or missed if your PC is off, asleep, or "
               "the app is closed. Always follow your doctor or pharmacist. Everything on this screen stays on your "
               "own PC: it is never sent to Google, to the AI helper, or to me, and it's left out of Drive backups.")


def make_dpi_aware():
    if sys.platform != "win32":
        return
    import ctypes
    for fn in (lambda: ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)),
               lambda: ctypes.windll.shcore.SetProcessDpiAwareness(2),
               lambda: ctypes.windll.user32.SetProcessDPIAware()):
        try:
            if fn() is not False:
                return
        except Exception:
            pass


def log_error(text: str):
    """Errors go to a log file on this PC only. Nothing is ever sent anywhere (no crash stats)."""
    try:
        with open(file_in_data("app.log"), "a", encoding="utf-8") as f:
            f.write(f"[{now_iso()}] {text}\n")
    except OSError:
        pass


class App(tk.Tk):
    def __init__(self, start_minimized=False):
        super().__init__()
        self.withdraw()
        self.title(APP_TITLE)
        self.configure(bg=BG)
        self.report_callback_exception = self._on_tk_error
        self.db = DB()
        self.gauth = google_auth.GoogleAuth(self.db)
        self.ai = gemini.Gemini(self.db)
        self.q = queue.Queue()
        self._images = {}
        self._popups = {}
        self._sync_busy = False
        self.tray = None
        fam = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
        self.F = lambda size, bold=False: (fam, size, "bold" if bold else "normal")
        self.MONO = ("Consolas" if sys.platform == "win32" else "DejaVu Sans Mono", 12)
        self._setup_window()
        self._style()
        try:
            self.iconbitmap(resource_path(os.path.join("assets", "app.ico")))
        except Exception:
            try:
                self.iconphoto(True, self._img("app_icon.png", 64))
            except Exception:
                pass

        self.header = tk.Frame(self, bg=PANEL)
        self.header.pack(fill="x")
        tk.Frame(self, bg=ACCENT, height=max(2, self.S(3))).pack(fill="x")
        self.statusbar = tk.Label(self, text="", anchor="w", font=self.F(10), fg=MUTED, bg=PANEL, padx=16, pady=4)
        self.statusbar.pack(side="bottom", fill="x")
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True)
        self.pages = {}
        self._build_header()
        for b in (self._build_agreement_page, self._build_menu_page, self._build_notes_page,
                  self._build_reminders_page, self._build_todo_page, self._build_meds_page,
                  self._build_tools_page, self._build_settings_page, self._build_about_page,
                  self._build_credits_page):
            b()
        if self.agreed():
            self.show("menu")
        else:
            self.show("agreement", gated=True)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_tray()
        if start_minimized and self.tray and self.tray.ok and self.agreed():
            pass                                # stay hidden in the tray
        else:
            self.deiconify()
        self.after(150, self._pump)
        self.after(2000, self._check_reminders)
        self.after(8000, self._auto_sync)

    # ================================================================ basics
    def S(self, px):
        return int(px * self.scale)

    def _on_tk_error(self, *args):
        log_error("".join(traceback.format_exception(*args)))
        try:
            messagebox.showerror(APP_NAME, f"Something went wrong:\n{args[1]}\n\nDetails were saved to app.log "
                                           "in the app's folder (on this PC only).")
        except Exception:
            pass

    def agreed(self):
        return self.db.get("agreement.version") == AGREEMENT_VERSION

    def status(self, text, color=MUTED):
        self.statusbar.config(text=text, fg=color)

    def _setup_window(self):
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.scale = max(float(self.tk.call("tk", "scaling")) / (96 / 72), 0.8)
        w, h = int(DEFAULT_W * self.scale), int(DEFAULT_H * self.scale)
        if w > sw * 0.98 or h > sh * 0.92:          # small screens: shrink to fit, keep 16:9
            f = min(sw * 0.98 / w, sh * 0.90 / h)
            w, h = int(w * f), int(h * f)
        x, y = max((sw - w) // 2, 0), max((sh - h) // 3, 0)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(min(self.S(1100), w), min(self.S(640), h))

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL2, font=self.F(11),
                     bordercolor=LINE, lightcolor=PANEL2, darkcolor=PANEL2)
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=FG)
        for w in ("TCheckbutton", "TRadiobutton"):
            st.configure(w, background=PANEL, foreground=FG, font=self.F(11), indicatorcolor=PANEL2)
            st.map(w, background=[("active", PANEL)], indicatorcolor=[("selected", ACCENT)])
        st.configure("TEntry", fieldbackground=PANEL2, foreground=FG, insertcolor=FG, padding=self.S(7))
        st.configure("TCombobox", fieldbackground=PANEL2, foreground=FG, padding=self.S(5), arrowcolor=ACCENT)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", FG)])
        self.option_add("*TCombobox*Listbox.background", PANEL2)
        self.option_add("*TCombobox*Listbox.foreground", FG)
        self.option_add("*TCombobox*Listbox.font", self.F(11))
        st.configure("Accent.TButton", background=ACCENT, foreground="#06201d", font=self.F(12, True),
                     padding=(self.S(16), self.S(8)), borderwidth=0)
        st.map("Accent.TButton", background=[("active", ACCENT_LIGHT), ("disabled", "#3d4b55")],
               foreground=[("disabled", "#1c2a30")])
        st.configure("Soft.TButton", background=PANEL2, foreground=FG, font=self.F(11), width=-4,
                     padding=(self.S(12), self.S(7)), borderwidth=0)
        st.map("Soft.TButton", background=[("active", "#3a3370"), ("disabled", PANEL)],
               foreground=[("disabled", "#666395")])
        st.configure("Danger.TButton", background="#4a1f33", foreground="#ffd0da", font=self.F(11), width=-4,
                     padding=(self.S(12), self.S(7)), borderwidth=0)
        st.map("Danger.TButton", background=[("active", "#6b2843")])
        st.configure("Nav.TButton", background=PANEL, foreground=MUTED, font=self.F(12, True),
                     padding=(self.S(16), self.S(10)), borderwidth=0, width=-4)
        st.map("Nav.TButton", background=[("active", PANEL2)], foreground=[("active", FG)])
        st.configure("NavOn.TButton", background=PANEL2, foreground=ACCENT_LIGHT, font=self.F(12, True), width=-4,
                     padding=(self.S(16), self.S(10)), borderwidth=0)
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                     rowheight=self.S(34), borderwidth=0, font=self.F(11))
        st.configure("Treeview.Heading", background=PANEL2, foreground=ACCENT_LIGHT, font=self.F(11, True),
                     padding=self.S(7))
        st.map("Treeview", background=[("selected", "#2f5d63")])
        st.configure("Vertical.TScrollbar", background=PANEL2, troughcolor=PANEL, arrowcolor=MUTED, borderwidth=0)

    def _img(self, name, size=None, height=None):
        from PIL import Image, ImageTk
        key = (name, size, height)
        if key not in self._images:
            im = Image.open(resource_path(os.path.join("assets", name))).convert("RGBA")
            if size:
                im = im.resize((self.S(size), self.S(size)), Image.LANCZOS)
            elif height:
                r = self.S(height) / im.height
                im = im.resize((max(1, int(im.width * r)), self.S(height)), Image.LANCZOS)
            self._images[key] = ImageTk.PhotoImage(im)
        return self._images[key]

    def _card(self, parent, **kw):
        return tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=LINE, **kw)

    def _title(self, parent, text, bg=PANEL, size=16):
        return tk.Label(parent, text=text, font=self.F(size, True), fg=ACCENT_LIGHT, bg=bg)

    def _text(self, parent, height=10, **kw):
        box = tk.Frame(parent, bg=PANEL)
        sb = ttk.Scrollbar(box)
        sb.pack(side="right", fill="y")
        t = tk.Text(box, wrap="word", font=self.F(12), bg=PANEL2, fg=FG, relief="flat", padx=self.S(14),
                    pady=self.S(10), insertbackground=ACCENT, yscrollcommand=sb.set, height=height,
                    selectbackground="#2f5d63", undo=True, **kw)
        t.pack(side="left", fill="both", expand=True)
        sb.config(command=t.yview)
        return box, t

    def _tree(self, parent, cols, height=5):
        box = tk.Frame(parent, bg=PANEL)
        sb = ttk.Scrollbar(box)
        sb.pack(side="right", fill="y")
        tv = ttk.Treeview(box, columns=[c[0] for c in cols], show="headings", height=height, yscrollcommand=sb.set)
        for key, name, w in cols:
            tv.heading(key, text=name)
            tv.column(key, width=self.S(w), anchor="w", stretch=True)
        tv.pack(side="left", fill="both", expand=True)
        sb.config(command=tv.yview)
        return box, tv

    def _scrollable(self, parent):
        outer = tk.Frame(parent, bg=BG)
        cv = tk.Canvas(outer, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        def wheel(e):
            if cv.winfo_ismapped():
                cv.yview_scroll(int(-e.delta / 120) if e.delta else (1 if e.num == 5 else -1), "units")
        for w in (cv, inner):
            w.bind("<Enter>", lambda e: (cv.bind_all("<MouseWheel>", wheel), cv.bind_all("<Button-4>", wheel),
                                         cv.bind_all("<Button-5>", wheel)))
            w.bind("<Leave>", lambda e: (cv.unbind_all("<MouseWheel>"), cv.unbind_all("<Button-4>"),
                                         cv.unbind_all("<Button-5>")))
        return outer, inner, cv

    # ================================================================ header / nav
    def _build_header(self):
        try:
            tk.Label(self.header, image=self._img("header_banner.png", height=150), bg=PANEL, bd=0).pack(
                side="left", padx=(self.S(14), self.S(8)), pady=self.S(8))
        except Exception:
            tk.Label(self.header, text=APP_TITLE, font=self.F(20, True), fg=FG, bg=PANEL).pack(side="left", padx=18)
        if AGREEMENT_IS_DRAFT:
            tk.Label(self.header, text="DRAFT", font=self.F(10, True), fg="#1a1530", bg=WARN, padx=8).pack(
                side="right", padx=(0, self.S(14)))
        self.nav = tk.Frame(self.header, bg=PANEL)
        self.nav.pack(side="right", padx=self.S(8))
        self.nav_buttons = {}
        for key, label in (("menu", "Menu"), ("notes", "Notes"), ("reminders", "Reminders"), ("todo", "To-Do"),
                           ("meds", "Meds"), ("tools", "Tools"), ("settings", "Settings"), ("about", "About")):
            b = ttk.Button(self.nav, text=label, style="Nav.TButton", command=lambda k=key: self.show(k))
            b.pack(side="left", padx=1)
            self.nav_buttons[key] = b

    def show(self, key, gated=False):
        if not gated and not self.agreed():
            key, gated = "agreement", True
        for f in self.pages.values():
            f.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        self.current = key
        for k, b in self.nav_buttons.items():
            b.configure(style="NavOn.TButton" if k == key else "Nav.TButton",
                        state=("disabled" if gated else "normal"))
        refresh = getattr(self, "_refresh_" + key, None)
        if refresh:
            refresh()

    # ================================================================ agreement
    def _build_agreement_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["agreement"] = f
        wrap = self._card(f)
        wrap.pack(fill="both", expand=True, padx=self.S(60), pady=self.S(22))
        tk.Label(wrap, text=AGREEMENT_TITLE, font=self.F(20, True), fg=ACCENT_LIGHT, bg=PANEL).pack(
            anchor="w", padx=self.S(28), pady=(self.S(20), 4))
        if AGREEMENT_IS_DRAFT:
            tk.Label(wrap, text="DRAFT wording. Not final until I approve it.", font=self.F(12, True), fg="#1a1530",
                     bg=WARN, padx=12, pady=4).pack(anchor="w", padx=self.S(28), pady=(0, 8))
        btns = tk.Frame(wrap, bg=PANEL)
        btns.pack(side="bottom", fill="x", padx=self.S(28), pady=(8, self.S(18)))
        self.agree_accept = ttk.Button(btns, text="I Agree", style="Accent.TButton", command=self._accept)
        self.agree_accept.pack(side="right")
        self.agree_decline = ttk.Button(btns, text="Decline (close the app)", style="Soft.TButton", command=self._quit)
        self.agree_decline.pack(side="right", padx=12)
        self.agree_note = tk.Label(btns, text="", font=self.F(11), fg=GOOD, bg=PANEL)
        self.agree_note.pack(side="left")
        box, t = self._text(wrap, spacing1=2, spacing3=4)
        box.pack(fill="both", expand=True, padx=self.S(28), pady=6)
        t.insert("1.0", AGREEMENT_TEXT)
        t.config(state="disabled")

    def _refresh_agreement(self):
        if self.agreed():
            self.agree_accept.pack_forget()
            self.agree_decline.pack_forget()
            self.agree_note.config(text="You agreed to this on " + str(self.db.get("agreement.at", "")) + ".")

    def _accept(self):
        self.db.set("agreement.version", AGREEMENT_VERSION)
        self.db.set("agreement.at", now_iso())
        self.show("menu")

    # ================================================================ menu (launcher)
    def _build_menu_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["menu"] = f
        side = self._card(f, width=self.S(330))
        side.pack(side="left", fill="y", padx=(self.S(22), self.S(10)), pady=self.S(16))
        side.pack_propagate(False)
        self._title(side, "Find").pack(anchor="w", padx=self.S(16), pady=(self.S(14), 4))
        self.search_var = tk.StringVar()
        e = ttk.Entry(side, textvariable=self.search_var, font=self.F(12))
        e.pack(fill="x", padx=self.S(16))
        self.search_var.trace_add("write", lambda *a: self._refresh_menu())
        self._title(side, "Groups").pack(anchor="w", padx=self.S(16), pady=(self.S(16), 4))
        self.cat_list = tk.Listbox(side, font=self.F(13), bg=PANEL2, fg=FG, selectbackground="#2f5d63",
                                   selectforeground=ACCENT_LIGHT, relief="flat", highlightthickness=0,
                                   activestyle="none", exportselection=False)
        self.cat_list.pack(fill="both", expand=True, padx=self.S(16))
        self.cat_list.bind("<<ListboxSelect>>", lambda e: self._refresh_menu(keep_cat=True))
        self.cat_list.bind("<Double-1>", lambda e: self._rename_cat())
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", padx=self.S(16), pady=(8, 4))
        ttk.Button(row, text="+ Group", style="Soft.TButton", command=self._add_cat).pack(side="left")
        ttk.Button(row, text="Rename", style="Soft.TButton", command=self._rename_cat).pack(side="left", padx=4)
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", padx=self.S(16), pady=(0, self.S(14)))
        ttk.Button(row, text="Delete", style="Soft.TButton", command=self._del_cat).pack(side="right")
        ttk.Button(row, text="▲ Up", style="Soft.TButton", command=lambda: self._move_cat(-1)).pack(side="left")
        ttk.Button(row, text="▼ Down", style="Soft.TButton", command=lambda: self._move_cat(1)).pack(side="left", padx=4)

        main = tk.Frame(f, bg=BG)
        main.pack(side="left", fill="both", expand=True, padx=(0, self.S(22)), pady=self.S(16))
        top = tk.Frame(main, bg=BG)
        top.pack(fill="x", pady=(0, 8))
        self.menu_heading = tk.Label(top, text="", font=self.F(18, True), fg=FG, bg=BG)
        self.menu_heading.pack(side="left")
        ttk.Button(top, text="+ Add to menu", style="Accent.TButton", command=lambda: self._edit_item(None)).pack(side="right")
        tk.Label(main, text="Click a tile to open it. Right-click for edit, favorite, move and delete.",
                 font=self.F(10), fg=MUTED, bg=BG).pack(anchor="w")
        outer, self.tiles, self.tiles_canvas = self._scrollable(main)
        outer.pack(fill="both", expand=True, pady=(6, 0))
        self._cat_ids = []

    def _cat_selection(self):
        sel = self.cat_list.curselection()
        if not sel:
            return "fav"
        return self._cat_ids[sel[0]]

    def _refresh_menu(self, keep_cat=True):
        cur = self._cat_selection() if self._cat_ids else "fav"
        cats = self.db.categories()
        self._cat_ids = ["fav", "all"] + [c["id"] for c in cats] + [None]
        self.cat_list.delete(0, "end")
        for label in ["★  Favorites", "All items"] + [c["name"] for c in cats] + ["(No group)"]:
            self.cat_list.insert("end", "  " + label)
        idx = self._cat_ids.index(cur) if cur in self._cat_ids else 0
        self.cat_list.selection_set(idx)
        q = self.search_var.get().strip()
        if q:
            items, head = self.db.items(search=q), f"Search: {q}"
        elif cur == "fav":
            items, head = self.db.items(favorites_only=True), "★ Favorites"
            if not items:
                items, head = self.db.items(), "All items  (star a tile to pin it to Favorites)"
        elif cur == "all":
            items, head = self.db.items(), "All items"
        else:
            items = self.db.items(category_id=cur)
            head = next((c["name"] for c in cats if c["id"] == cur), "(No group)")
        self.menu_heading.config(text=head)
        for w in self.tiles.winfo_children():
            w.destroy()
        if not items:
            tk.Label(self.tiles, text="Nothing here yet. Click  + Add to menu  to save a link, program, folder, "
                                      "file, note, reminder or text snippet.",
                     font=self.F(12), fg=MUTED, bg=BG, wraplength=self.S(800), justify="left").grid(
                row=0, column=0, sticky="w", padx=8, pady=20)
            return
        cols = 4
        for c in range(cols):
            self.tiles.columnconfigure(c, weight=1, uniform="tile")
        for i, it in enumerate(items):
            self._tile(it).grid(row=i // cols, column=i % cols, sticky="nsew", padx=self.S(6), pady=self.S(6))

    def _tile(self, it):
        t = tk.Frame(self.tiles, bg=PANEL, highlightthickness=1, highlightbackground=LINE, cursor="hand2")
        top = tk.Frame(t, bg=PANEL)
        top.pack(fill="x", padx=self.S(14), pady=(self.S(12), 0))
        tag = tk.Label(top, text=KIND_TAG.get(it["kind"], "?"), font=self.F(9, True), fg="#06201d", bg=ACCENT, padx=6)
        tag.pack(side="left")
        star = tk.Label(top, text="★" if it["favorite"] else "☆", font=self.F(14), fg=WARN if it["favorite"] else MUTED,
                        bg=PANEL, cursor="hand2")
        star.pack(side="right")
        star.bind("<Button-1>", lambda e, i=it["id"]: (self.db.toggle_favorite(i), self._refresh_menu()))
        title = tk.Label(t, text=it["title"], font=self.F(14, True), fg=FG, bg=PANEL, anchor="w", justify="left",
                         wraplength=self.S(280))
        title.pack(fill="x", padx=self.S(14), pady=(self.S(6), 0))
        sub = it["target"] if it["kind"] not in ("snippet", "note", "reminder") else KIND_LABEL[it["kind"]]
        if it["kind"] == "note":
            n = self.db.get_note(it["target"])
            sub = "Note: " + (n["title"] if n else "(deleted)")
        if it["kind"] == "reminder":
            r = self.db.get_reminder(it["target"])
            sub = R.describe(r) if r else "(deleted)"
        s = tk.Label(t, text=(sub or "")[:70], font=self.F(10), fg=MUTED, bg=PANEL, anchor="w")
        s.pack(fill="x", padx=self.S(14), pady=(2, self.S(12)))
        for w in (t, top, title, s, tag):
            w.bind("<Button-1>", lambda e, x=it: self._launch(x))
            w.bind("<Button-3>", lambda e, x=it: self._tile_menu(e, x))
            w.bind("<Enter>", lambda e, fr=t: fr.config(highlightbackground=ACCENT))
            w.bind("<Leave>", lambda e, fr=t: fr.config(highlightbackground=LINE))
        return t

    def _tile_menu(self, e, it):
        m = tk.Menu(self, tearoff=0, bg=PANEL2, fg=FG, activebackground="#2f5d63", font=self.F(11))
        m.add_command(label="Open", command=lambda: self._launch(it))
        m.add_command(label="Edit…", command=lambda: self._edit_item(it))
        m.add_command(label="Unfavorite" if it["favorite"] else "Add to Favorites",
                      command=lambda: (self.db.toggle_favorite(it["id"]), self._refresh_menu()))
        m.add_separator()
        m.add_command(label="Move earlier", command=lambda: (self.db.move_item(it["id"], -1), self._refresh_menu()))
        m.add_command(label="Move later", command=lambda: (self.db.move_item(it["id"], 1), self._refresh_menu()))
        m.add_separator()
        m.add_command(label="Delete", command=lambda: self._delete_item(it))
        m.tk_popup(e.x_root, e.y_root)

    def _delete_item(self, it):
        if messagebox.askyesno(APP_NAME, f"Remove “{it['title']}” from the menu?\n(The file, folder, program, note "
                                         "or reminder itself is not deleted.)"):
            self.db.delete_item(it["id"])
            self._refresh_menu()

    def _launch(self, it):
        try:
            k = it["kind"]
            if k == "snippet":
                self.clipboard_clear()
                self.clipboard_append(it["target"])
                self.status(f"Copied “{it['title']}” to the clipboard. Paste it anywhere with Ctrl+V.", GOOD)
            elif k == "note":
                self.show("notes")
                self._open_note(it["target"])
            elif k == "reminder":
                self.show("reminders")
                self._edit_reminder(self.db.get_reminder(it["target"]))
            else:
                system.open_item(k, it["target"], it["args"])
                self.status(f"Opened {it['title']}.", GOOD)
            self.db.count_launch(it["id"])
        except Exception as ex:
            messagebox.showerror(APP_NAME, str(ex))

    def _add_cat(self):
        name = simpledialog.askstring(APP_NAME, "Name for the new group:", parent=self)
        if name and name.strip():
            cid = self.db.add_category(name)
            self._refresh_menu()
            self.cat_list.selection_clear(0, "end")
            self.cat_list.selection_set(self._cat_ids.index(cid))
            self._refresh_menu()

    def _real_cat(self):
        c = self._cat_selection()
        if c in ("fav", "all", None):
            messagebox.showinfo(APP_NAME, "Pick one of your own groups first.")
            return None
        return c

    def _rename_cat(self):
        c = self._real_cat()
        if c is None:
            return
        old = next(x["name"] for x in self.db.categories() if x["id"] == c)
        name = simpledialog.askstring(APP_NAME, "New name:", initialvalue=old, parent=self)
        if name and name.strip():
            self.db.rename_category(c, name)
            self._refresh_menu()

    def _del_cat(self):
        c = self._real_cat()
        if c is not None and messagebox.askyesno(APP_NAME, "Delete this group? Its tiles move to (No group); "
                                                           "nothing else is deleted."):
            self.db.delete_category(c)
            self.cat_list.selection_clear(0, "end")
            self._refresh_menu()

    def _move_cat(self, d):
        c = self._real_cat()
        if c is not None:
            self.db.move_category(c, d)
            self._refresh_menu()

    def _edit_item(self, it, preset_kind=None, after=None):
        w = self._dialog("Edit menu item" if it else "Add to the menu", 760, 560)
        frm = tk.Frame(w, bg=PANEL)
        frm.pack(fill="both", expand=True, padx=self.S(22), pady=self.S(16))
        frm.columnconfigure(1, weight=1)
        kinds = list(ITEM_KINDS)
        kind_var = tk.StringVar(value=KIND_LABEL[it["kind"] if it else (preset_kind or "link")])
        title_var = tk.StringVar(value=it["title"] if it else "")
        target_var = tk.StringVar(value=it["target"] if it else "")
        args_var = tk.StringVar(value=it["args"] if it else "")
        fav_var = tk.BooleanVar(value=bool(it["favorite"]) if it else False)
        cats = self.db.categories()
        cat_names = ["(No group)"] + [c["name"] for c in cats]
        cur_cat = it["category_id"] if it else (self._cat_selection() if isinstance(self._cat_selection(), int) else None)
        cat_var = tk.StringVar(value=next((c["name"] for c in cats if c["id"] == cur_cat), "(No group)"))

        def lab(r, text):
            tk.Label(frm, text=text, font=self.F(12), fg=MUTED, bg=PANEL).grid(row=r, column=0, sticky="nw", pady=8, padx=(0, 12))

        lab(0, "Type")
        kind_cb = ttk.Combobox(frm, textvariable=kind_var, values=[KIND_LABEL[k] for k in kinds], state="readonly",
                               font=self.F(12))
        kind_cb.grid(row=0, column=1, sticky="ew", pady=8)
        lab(1, "Name")
        ttk.Entry(frm, textvariable=title_var, font=self.F(12)).grid(row=1, column=1, sticky="ew", pady=8)
        tlabel = tk.Label(frm, text="", font=self.F(12), fg=MUTED, bg=PANEL)
        tlabel.grid(row=2, column=0, sticky="nw", pady=8, padx=(0, 12))
        tgt = tk.Frame(frm, bg=PANEL)
        tgt.grid(row=2, column=1, sticky="ew", pady=8)
        target_entry = ttk.Entry(tgt, textvariable=target_var, font=self.F(12))
        snippet_box, snippet_text = self._text(tgt, height=5)
        pick_cb = ttk.Combobox(tgt, state="readonly", font=self.F(12))
        browse = ttk.Button(tgt, text="Browse…", style="Soft.TButton")
        args_lbl = tk.Label(frm, text="Options", font=self.F(12), fg=MUTED, bg=PANEL)
        args_entry = ttk.Entry(frm, textvariable=args_var, font=self.F(12))
        lab(4, "Group")
        ttk.Combobox(frm, textvariable=cat_var, values=cat_names, state="readonly", font=self.F(12)).grid(
            row=4, column=1, sticky="ew", pady=8)
        ttk.Checkbutton(frm, text="Show in Favorites", variable=fav_var).grid(row=5, column=1, sticky="w", pady=8)
        hint = tk.Label(frm, text="", font=self.F(10), fg=MUTED, bg=PANEL, wraplength=self.S(560), justify="left")
        hint.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))
        pick_ids = []

        def kind():
            return kinds[[KIND_LABEL[k] for k in kinds].index(kind_var.get())]

        def do_browse():
            k = kind()
            if k == "folder":
                p = filedialog.askdirectory(parent=w)
            elif k == "program":
                p = filedialog.askopenfilename(parent=w, filetypes=[("Programs", "*.exe *.bat *.cmd *.lnk"), ("All files", "*.*")])
            else:
                p = filedialog.askopenfilename(parent=w)
            if p:
                target_var.set(os.path.normpath(p))
                if not title_var.get().strip():
                    title_var.set(os.path.splitext(os.path.basename(p))[0] or p)
        browse.config(command=do_browse)

        def relayout(*_):
            k = kind()
            for x in (target_entry, snippet_box, pick_cb, browse):
                x.pack_forget()
            args_lbl.grid_remove()
            args_entry.grid_remove()
            texts = {"link": ("Web address", "Example: forum.example.com or https://…"),
                     "program": ("Program", "Pick the .exe (or a shortcut). Options are extra words passed to it; most people leave this empty."),
                     "folder": ("Folder", "Opens in File Explorer."),
                     "file": ("File", "Opens with its normal program."),
                     "snippet": ("Text", "Clicking the tile copies this text, ready to paste: an address, a reply you send a lot, a code…"),
                     "note": ("Note", "Pick one of your notes. Clicking the tile opens it."),
                     "reminder": ("Reminder", "Pick one of your reminders. Clicking the tile opens it.")}
            tlabel.config(text=texts[k][0])
            hint.config(text=texts[k][1])
            if k == "snippet":
                snippet_box.pack(fill="both", expand=True)
            elif k in ("note", "reminder"):
                rows = ([(n["id"], n["title"] or "Untitled") for n in self.db.notes()] if k == "note" else
                        [(r["id"], f"{r['title']}  ({r['due']})") for r in self.db.reminders(include_meds=False)])
                pick_ids[:] = [r[0] for r in rows]
                pick_cb.config(values=[r[1] for r in rows])
                if target_var.get() in pick_ids:
                    pick_cb.current(pick_ids.index(target_var.get()))
                pick_cb.pack(fill="x")
            else:
                target_entry.pack(side="left", fill="x", expand=True)
                if k != "link":
                    browse.pack(side="left", padx=(8, 0))
            if k == "program":
                args_lbl.grid(row=3, column=0, sticky="nw", pady=8, padx=(0, 12))
                args_entry.grid(row=3, column=1, sticky="ew", pady=8)
        kind_cb.bind("<<ComboboxSelected>>", relayout)
        if it and it["kind"] == "snippet":
            snippet_text.insert("1.0", it["target"])
        relayout()

        def save():
            k = kind()
            target = target_var.get().strip()
            if k == "snippet":
                target = snippet_text.get("1.0", "end-1c")
            elif k in ("note", "reminder"):
                i = pick_cb.current()
                if i < 0:
                    messagebox.showinfo(APP_NAME, f"Pick a {k} first.", parent=w)
                    return
                target = pick_ids[i]
                if not title_var.get().strip():
                    title_var.set(pick_cb.get().split("  (")[0])
            if k in ("link", "program", "folder", "file") and not target:
                messagebox.showinfo(APP_NAME, "Please fill in where it should go.", parent=w)
                return
            cat = None if cat_var.get() == "(No group)" else next(c["id"] for c in cats if c["name"] == cat_var.get())
            try:
                if it:
                    self.db.update_item(it["id"], kind=k, title=title_var.get(), target=target, args=args_var.get(),
                                        category_id=cat, favorite=fav_var.get())
                else:
                    self.db.add_item(k, title_var.get(), target, cat, args_var.get(), fav_var.get())
            except ValueError as ex:
                messagebox.showinfo(APP_NAME, str(ex), parent=w)
                return
            w.destroy()
            self._refresh_menu()
            if after:
                after()
        self._dialog_buttons(w, save)

    def _dialog(self, title, wpx, hpx):
        w = tk.Toplevel(self)
        w.title(title)
        w.configure(bg=PANEL)
        w.transient(self)
        w.geometry(f"{self.S(wpx)}x{self.S(hpx)}+{self.winfo_rootx() + self.S(200)}+{self.winfo_rooty() + self.S(90)}")
        try:
            w.iconbitmap(resource_path(os.path.join("assets", "app.ico")))
        except Exception:
            pass
        w.after(50, w.grab_set)
        return w

    def _dialog_buttons(self, w, on_save, save_text="Save"):
        row = tk.Frame(w, bg=PANEL)
        row.pack(side="bottom", fill="x", padx=self.S(22), pady=self.S(14), before=w.winfo_children()[0])
        ttk.Button(row, text=save_text, style="Accent.TButton", command=on_save).pack(side="right")
        ttk.Button(row, text="Cancel", style="Soft.TButton", command=w.destroy).pack(side="right", padx=10)
        w.bind("<Escape>", lambda e: w.destroy())
        return row

    # ================================================================ notes
    def _build_notes_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["notes"] = f
        self.note_id = None
        self.notes_trash = False
        side = self._card(f, width=self.S(420))
        side.pack(side="left", fill="y", padx=(self.S(22), self.S(10)), pady=self.S(16))
        side.pack_propagate(False)
        top = tk.Frame(side, bg=PANEL)
        top.pack(fill="x", padx=self.S(14), pady=(self.S(12), 6))
        self.notes_label = self._title(top, "My notes")
        self.notes_label.pack(side="left")
        ttk.Button(top, text="+ New", style="Accent.TButton", command=self._new_note).pack(side="right")
        self.note_search = tk.StringVar()
        ttk.Entry(side, textvariable=self.note_search, font=self.F(12)).pack(fill="x", padx=self.S(14))
        self.note_search.trace_add("write", lambda *a: self._refresh_notes())
        box, self.note_tree = self._tree(side, [("title", "Title", 220), ("when", "Changed", 130)])
        box.pack(fill="both", expand=True, padx=self.S(14), pady=8)
        self.note_tree.bind("<<TreeviewSelect>>", self._note_selected)
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", padx=self.S(14), pady=(0, self.S(12)))
        self.trash_btn = ttk.Button(row, text="Show trash", style="Soft.TButton", command=self._toggle_note_trash)
        self.trash_btn.pack(side="left")
        self.note_sync_btn = ttk.Button(row, text="Sync notes now", style="Soft.TButton",
                                        command=lambda: self.sync_now(["notes"]))
        self.note_sync_btn.pack(side="right")

        ed = self._card(f)
        ed.pack(side="left", fill="both", expand=True, padx=(0, self.S(22)), pady=self.S(16))
        self.note_title = tk.StringVar()
        ttk.Entry(ed, textvariable=self.note_title, font=self.F(16, True)).pack(fill="x", padx=self.S(18), pady=(self.S(16), 8))
        self.note_flag = tk.Label(ed, text="", font=self.F(11, True), fg="#1a1530", bg=WARN, padx=8)
        box, self.note_text = self._text(ed, height=12)
        box.pack(fill="both", expand=True, padx=self.S(18))
        row = tk.Frame(ed, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=self.S(12))
        ttk.Button(row, text="Save", style="Accent.TButton", command=self._save_note).pack(side="left")
        self.note_del_btn = ttk.Button(row, text="Delete", style="Danger.TButton", command=self._delete_note)
        self.note_del_btn.pack(side="left", padx=8)
        self.keep_btn = ttk.Button(row, text="Keep this copy as its own note", style="Soft.TButton",
                                   command=self._keep_conflict)
        self.ai_note_btns = []
        for label, fn in (("AI: Help me write", "draft"), ("AI: Tidy up", "tidy"), ("AI: Summarize", "summarize")):
            b = ttk.Button(row, text=label, style="Soft.TButton", command=lambda x=fn: self._ai_note(x))
            b.pack(side="right", padx=3)
            self.ai_note_btns.append(b)
        self.note_info = tk.Label(ed, text="", font=self.F(10), fg=MUTED, bg=PANEL, anchor="w")
        self.note_info.pack(fill="x", padx=self.S(18), pady=(0, self.S(10)))
        self.bind_all("<Control-s>", lambda e: self._save_note() if self.current == "notes" else None)

    def _refresh_notes(self):
        self.note_tree.delete(*self.note_tree.get_children())
        q = self.note_search.get().strip()
        for n in self.db.notes(include_deleted=self.notes_trash, search=q):
            if self.notes_trash and not n["deleted"]:
                continue
            t = ("⚠ " if n["conflict"] else "") + (n["title"] or "Untitled")
            self.note_tree.insert("", "end", iid=n["id"], values=(t, time.strftime("%Y-%m-%d %H:%M", time.localtime(n["updated"]))))
        ai = self.ai.enabled()
        for b in self.ai_note_btns:
            b.state(["!disabled"] if ai else ["disabled"])
        on = bool(self.db.get("google.feature.notes")) and self.gauth.signed_in()
        self.note_sync_btn.state(["!disabled"] if on else ["disabled"])
        self.note_info.config(text=self._notes_info())
        if self.note_id and self.note_tree.exists(self.note_id):
            self.note_tree.selection_set(self.note_id)

    def _notes_info(self):
        base = "Saved in the app's database on this PC."
        if self.db.get("google.feature.notes") and self.gauth.signed_in():
            last = self.db.get("sync.notes.last", "never")
            base += f" Also synced to your Google Drive (last sync: {last})."
        if self.ai.enabled():
            base += " AI buttons send only this note's text to Google, and only when you press one."
        return base

    def _toggle_note_trash(self):
        self.notes_trash = not self.notes_trash
        self.trash_btn.config(text="Back to notes" if self.notes_trash else "Show trash")
        self.notes_label.config(text="Trash" if self.notes_trash else "My notes")
        self.note_del_btn.config(text="Restore" if self.notes_trash else "Delete")
        self._new_note(save_first=False)
        self._refresh_notes()

    def _note_selected(self, _e=None):
        sel = self.note_tree.selection()
        if sel and sel[0] != self.note_id:
            self._save_note(quiet=True)
            self._open_note(sel[0])

    def _open_note(self, nid):
        n = self.db.get_note(nid)
        if not n:
            return
        self.note_id = nid
        self.note_title.set(n["title"])
        self.note_text.delete("1.0", "end")
        self.note_text.insert("1.0", n["body"])
        self.note_text.edit_reset()
        self._loaded_note = (n["title"], n["body"])
        if n["conflict"]:
            self.keep_btn.pack(side="left", padx=8)
            self.note_info.config(text="This is a conflict copy: the same note was changed in two places. The newer "
                                       "version was kept; this is the other one, so nothing is lost.")
        else:
            self.keep_btn.pack_forget()
            self.note_info.config(text=self._notes_info())
        if self.note_tree.exists(nid):
            self.note_tree.selection_set(nid)
            self.note_tree.see(nid)

    def _new_note(self, save_first=True):
        if save_first:
            self._save_note(quiet=True)
        self.note_id = None
        self._loaded_note = ("", "")
        self.note_title.set("")
        self.note_text.delete("1.0", "end")
        self.keep_btn.pack_forget()
        self.note_tree.selection_remove(self.note_tree.selection())

    def _save_note(self, quiet=False):
        title, body = self.note_title.get().strip(), self.note_text.get("1.0", "end-1c")
        if (title, body) == getattr(self, "_loaded_note", ("", "")):
            return
        if not title and not body.strip():
            return
        if not title:
            title = body.strip().splitlines()[0][:60]
            self.note_title.set(title)
        self.note_id = self.db.save_note(title, body, nid=self.note_id)
        self._loaded_note = (title, body)
        self._refresh_notes()
        if not quiet:
            self.status("Note saved.", GOOD)

    def _delete_note(self):
        if not self.note_id:
            return
        if self.notes_trash:
            self.db.restore_note(self.note_id)
            self.status("Note restored.", GOOD)
        else:
            self.db.delete_note(self.note_id)
            self.status("Moved to trash. You can restore it from Show trash.", GOOD)
        self._new_note(save_first=False)
        self._refresh_notes()

    def _keep_conflict(self):
        if self.note_id:
            with self.db.lock, self.db.con:
                self.db.con.execute("UPDATE notes SET conflict=0, updated=? WHERE id=?", (time.time(), self.note_id))
            self._open_note(self.note_id)
            self._refresh_notes()

    def _ai_note(self, fn):
        text = self.note_text.get("sel.first", "sel.last") if self.note_text.tag_ranges("sel") else \
            self.note_text.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showinfo(APP_NAME, "Type something first (or select the part you want help with).")
            return
        if not self._ai_confirm(len(text)):
            return
        self.status("Asking the AI helper…")
        self._bg(lambda: getattr(self.ai, fn)(text), lambda out: self._ai_result(out), "AI helper")

    def _ai_confirm(self, n):
        if self.db.get("ai.confirmed_once"):
            return True
        ok = messagebox.askyesno(APP_NAME, f"This will send {n:,} characters of text you picked to Google's Gemini "
                                           "service, using your own key.\n\n" + gemini.WHAT_IS_SENT +
                                 "\n\nSend it? (I won't ask again.)")
        if ok:
            self.db.set("ai.confirmed_once", True)
        return ok

    def _ai_result(self, out):
        self.status("The AI helper answered. Check it before you use it.", GOOD)
        w = self._dialog("AI helper's suggestion", 900, 620)
        tk.Label(w, text="Here's the suggestion. Nothing changes unless you pick an option below. AI can be wrong.",
                 font=self.F(11), fg=MUTED, bg=PANEL).pack(anchor="w", padx=self.S(22), pady=(self.S(14), 6))
        box, t = self._text(w)
        box.pack(fill="both", expand=True, padx=self.S(22))
        t.insert("1.0", out)
        row = tk.Frame(w, bg=PANEL)
        row.pack(fill="x", padx=self.S(22), pady=self.S(14))

        def replace():
            new = t.get("1.0", "end-1c")
            if self.note_text.tag_ranges("sel"):
                self.note_text.delete("sel.first", "sel.last")
                self.note_text.insert("insert", new)
            else:
                self.note_text.delete("1.0", "end")
                self.note_text.insert("1.0", new)
            w.destroy()

        def add():
            self.note_text.insert("end", "\n\n" + t.get("1.0", "end-1c"))
            w.destroy()

        def copy():
            self.clipboard_clear()
            self.clipboard_append(t.get("1.0", "end-1c"))
            self.status("Copied.", GOOD)
        ttk.Button(row, text="Replace in my note", style="Accent.TButton", command=replace).pack(side="right")
        ttk.Button(row, text="Add below my note", style="Soft.TButton", command=add).pack(side="right", padx=8)
        ttk.Button(row, text="Copy", style="Soft.TButton", command=copy).pack(side="right")
        ttk.Button(row, text="Close", style="Soft.TButton", command=w.destroy).pack(side="left")

    # ================================================================ reminders
    def _build_reminders_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["reminders"] = f
        quick = self._card(f)
        quick.pack(fill="x", padx=self.S(22), pady=(self.S(16), 8))
        self._title(quick, "Quick add").pack(anchor="w", padx=self.S(18), pady=(self.S(12), 4))
        row = tk.Frame(quick, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=(0, 4))
        self.quick_var = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.quick_var, font=self.F(13))
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda ev: self._quick_add(False))
        ttk.Button(row, text="Add", style="Accent.TButton", command=lambda: self._quick_add(False)).pack(side="left", padx=8)
        self.ai_quick_btn = ttk.Button(row, text="Ask AI", style="Soft.TButton", command=lambda: self._quick_add(True))
        self.ai_quick_btn.pack(side="left")
        tk.Label(quick, text="Type it like you'd say it: “remind me Friday 3pm to call mom”, “every day at 8am walk "
                             "the dog”, “in 20 minutes check the oven”. You'll see it to confirm before it's saved.",
                 font=self.F(10), fg=MUTED, bg=PANEL, wraplength=self.S(1400), justify="left").pack(
            anchor="w", padx=self.S(18), pady=(0, self.S(12)))

        lst = self._card(f)
        lst.pack(fill="both", expand=True, padx=self.S(22), pady=(0, self.S(16)))
        top = tk.Frame(lst, bg=PANEL)
        top.pack(fill="x", padx=self.S(18), pady=(self.S(12), 6))
        self._title(top, "My reminders").pack(side="left")
        for text, cmd, st in (("+ New reminder", lambda: self._edit_reminder(None), "Accent.TButton"),
                              ("Edit", self._edit_sel_reminder, "Soft.TButton"),
                              ("Turn on/off", self._toggle_reminder, "Soft.TButton"),
                              ("Delete", self._delete_reminder, "Danger.TButton")):
            ttk.Button(top, text=text, style=st, command=cmd).pack(side="right", padx=3)
        self.rem_sync_btn = ttk.Button(top, text="Sync with Google Calendar", style="Soft.TButton",
                                       command=lambda: self.sync_now(["calendar"]))
        self.rem_sync_btn.pack(side="right", padx=12)
        box, self.rem_tree = self._tree(lst, [("title", "Reminder", 520), ("when", "Next time", 200),
                                              ("repeat", "Repeats", 200), ("state", "On?", 90), ("type", "Type", 120)])
        box.pack(fill="both", expand=True, padx=self.S(18), pady=(0, self.S(14)))
        self.rem_tree.bind("<Double-1>", lambda e: self._edit_sel_reminder())

    def _refresh_reminders(self):
        self.rem_tree.delete(*self.rem_tree.get_children())
        for r in self.db.reminders():
            when = r["snoozed_until"] + " (snoozed)" if r["snoozed_until"] else r["due"]
            self.rem_tree.insert("", "end", iid=r["id"], values=(
                r["title"], when, R.REPEAT_LABELS.get(r["repeat"], r["repeat"]), "On" if r["enabled"] else "Off",
                "Meds" if r["med_id"] else "Reminder"))
        self.ai_quick_btn.state(["!disabled"] if self.ai.enabled() else ["disabled"])
        on = bool(self.db.get("google.feature.calendar")) and self.gauth.signed_in()
        self.rem_sync_btn.state(["!disabled"] if on else ["disabled"])

    def _quick_add(self, use_ai):
        text = self.quick_var.get().strip()
        if not text:
            return
        if use_ai:
            if not self._ai_confirm(len(text)):
                return
            self.status("Asking the AI helper…")
            self._bg(lambda: self.ai.parse_reminder(text), lambda r: self._confirm_parsed(r, text), "AI helper")
            return
        r = quickparse.parse(text)
        if not r:
            msg = "I couldn't find a day or time in that. Try adding one, like “tomorrow 9am”."
            if self.ai.enabled():
                msg += " Or press Ask AI."
            messagebox.showinfo(APP_NAME, msg)
            return
        self._confirm_parsed(r, text)

    def _confirm_parsed(self, r, text):
        self._edit_reminder({"id": None, "title": r["title"], "due": r["due"], "repeat": r["repeat"], "notes": "",
                             "enabled": 1, "med_id": ""}, heading=f"Check this reminder before I save it\n(from: “{text}”)",
                            on_saved=lambda: self.quick_var.set(""))

    def _edit_sel_reminder(self):
        sel = self.rem_tree.selection()
        if sel:
            self._edit_reminder(self.db.get_reminder(sel[0]))

    def _edit_reminder(self, r, heading=None, on_saved=None):
        if r and r.get("med_id"):
            messagebox.showinfo(APP_NAME, "This is a meds reminder. Change it on the Meds page.")
            self.show("meds")
            return
        w = self._dialog("Reminder", 760, 560)
        frm = tk.Frame(w, bg=PANEL)
        frm.pack(fill="both", expand=True, padx=self.S(22), pady=self.S(14))
        frm.columnconfigure(1, weight=1)
        if heading:
            tk.Label(frm, text=heading, font=self.F(12, True), fg=ACCENT_LIGHT, bg=PANEL, justify="left").grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        due = R.parse_dt(r["due"]) if r and r.get("due") else datetime.now().replace(second=0, microsecond=0)
        title_v = tk.StringVar(value=r["title"] if r else "")
        date_v = tk.StringVar(value=due.strftime("%Y-%m-%d"))
        time_v = tk.StringVar(value=due.strftime("%H:%M") if r else "09:00")
        rep_v = tk.StringVar(value=R.REPEAT_LABELS[(r or {}).get("repeat", "none")])
        on_v = tk.BooleanVar(value=bool((r or {}).get("enabled", 1)))
        rows = (("What", ttk.Entry(frm, textvariable=title_v, font=self.F(12))),
                ("Date (YYYY-MM-DD)", ttk.Entry(frm, textvariable=date_v, font=self.F(12))),
                ("Time (24h, like 15:00)", ttk.Entry(frm, textvariable=time_v, font=self.F(12))),
                ("Repeat", ttk.Combobox(frm, textvariable=rep_v, values=list(R.REPEAT_LABELS.values()),
                                        state="readonly", font=self.F(12))))
        for i, (lab, wid) in enumerate(rows, start=1):
            tk.Label(frm, text=lab, font=self.F(12), fg=MUTED, bg=PANEL).grid(row=i, column=0, sticky="w", pady=7, padx=(0, 12))
            wid.grid(row=i, column=1, sticky="ew", pady=7)
        tk.Label(frm, text="Notes", font=self.F(12), fg=MUTED, bg=PANEL).grid(row=5, column=0, sticky="nw", pady=7)
        nbox, nt = self._text(frm, height=4)
        nbox.grid(row=5, column=1, sticky="nsew", pady=7)
        frm.rowconfigure(5, weight=1)
        nt.insert("1.0", (r or {}).get("notes", ""))
        ttk.Checkbutton(frm, text="Turned on", variable=on_v).grid(row=6, column=1, sticky="w")

        def save():
            try:
                hm = R.normalize_times(time_v.get())
                if len(hm) != 1:
                    raise ValueError("Please enter one time, like 15:00 or 3pm.")
                rep = [k for k, v in R.REPEAT_LABELS.items() if v == rep_v.get()][0]
                when = f"{date_v.get().strip()} {hm[0]}"
                if rep == "none" and on_v.get() and R.parse_dt(when) <= datetime.now() and \
                        not messagebox.askyesno(APP_NAME, "That time has already passed, so it will pop up right "
                                                          "away. Save anyway?", parent=w):
                    return
                self.db.save_reminder(title_v.get(), when, rep, nt.get("1.0", "end-1c"),
                                      rid=(r or {}).get("id"), enabled=on_v.get())
            except ValueError as ex:
                messagebox.showinfo(APP_NAME, str(ex), parent=w)
                return
            w.destroy()
            if on_saved:
                on_saved()
            self.status("Reminder saved.", GOOD)
            self._refresh_reminders()
        self._dialog_buttons(w, save)

    def _toggle_reminder(self):
        sel = self.rem_tree.selection()
        if sel:
            r = self.db.get_reminder(sel[0])
            on = not r["enabled"]
            if on and r["repeat"] != "none" and R.parse_dt(r["due"]) <= datetime.now():
                nxt = R.next_occurrence(r["due"], r["repeat"], datetime.now(), r["anchor_day"])
                self.db.update_reminder_state(r["id"], due=R.fmt(nxt))
            self.db.update_reminder_state(r["id"], enabled=int(on), snoozed_until="")
            self._refresh_reminders()

    def _delete_reminder(self):
        sel = self.rem_tree.selection()
        if not sel:
            return
        r = self.db.get_reminder(sel[0])
        if r["med_id"]:
            messagebox.showinfo(APP_NAME, "This is a meds reminder. Change it on the Meds page.")
            return
        if messagebox.askyesno(APP_NAME, f"Delete the reminder “{r['title']}”?"):
            self.db.delete_reminder(r["id"])
            self._refresh_reminders()

    # ---------- reminder popups ----------
    def _check_reminders(self):
        try:
            if self.agreed():
                now = datetime.now()
                for r in R.due_now(self.db.reminders(), now):
                    if r["id"] not in self._popups:
                        self._popup(r)
        except Exception:
            log_error(traceback.format_exc())
        self.after(15000, self._check_reminders)

    def _popup(self, r):
        w = tk.Toplevel(self)
        self._popups[r["id"]] = w
        w.title("Reminder")
        w.configure(bg=PANEL, highlightthickness=3, highlightbackground=ACCENT)
        w.attributes("-topmost", True)
        try:
            w.iconbitmap(resource_path(os.path.join("assets", "app.ico")))
        except Exception:
            pass
        ww, hh = self.S(620), self.S(330 if r["med_id"] else 290)
        sx, sy = self.winfo_screenwidth(), self.winfo_screenheight()
        n = len(self._popups) - 1
        w.geometry(f"{ww}x{hh}+{sx - ww - self.S(30)}+{max(0, sy - hh - self.S(80) - n * self.S(40))}")
        tk.Label(w, text="Meds reminder" if r["med_id"] else "Reminder", font=self.F(11, True), fg=ACCENT, bg=PANEL).pack(
            anchor="w", padx=self.S(20), pady=(self.S(14), 0))
        tk.Label(w, text=r["title"], font=self.F(18, True), fg=FG, bg=PANEL, wraplength=ww - self.S(40),
                 justify="left").pack(anchor="w", padx=self.S(20))
        sub = R.describe(r) + (("\n" + r["notes"][:160]) if r["notes"] else "")
        tk.Label(w, text=sub, font=self.F(11), fg=MUTED, bg=PANEL, justify="left", wraplength=ww - self.S(40)).pack(
            anchor="w", padx=self.S(20), pady=(4, 0))
        if r["med_id"]:
            tk.Label(w, text="A reminder only, not medical advice. Follow your doctor or pharmacist.",
                     font=self.F(9), fg=MUTED, bg=PANEL).pack(anchor="w", padx=self.S(20), pady=(4, 0))
        row = tk.Frame(w, bg=PANEL)
        row.pack(side="bottom", fill="x", padx=self.S(20), pady=self.S(14))
        snooze_v = tk.StringVar(value=SNOOZES[1][0])

        def close():
            self._popups.pop(r["id"], None)
            w.destroy()

        def done(action=None):
            cur = self.db.get_reminder(r["id"]) or r
            self.db.update_reminder_state(r["id"], **R.after_fired(cur, datetime.now()))
            if action and r["med_id"]:
                self.db.log_med(r["med_id"], action)
            close()
            self._refresh_current()

        def snooze():
            mins = dict(SNOOZES)[snooze_v.get()]
            self.db.update_reminder_state(r["id"], **R.snooze(r, mins, datetime.now()))
            close()
            self._refresh_current()
        if r["med_id"]:
            ttk.Button(row, text="Taken", style="Accent.TButton", command=lambda: done("taken")).pack(side="right")
            ttk.Button(row, text="Skip", style="Soft.TButton", command=lambda: done("skipped")).pack(side="right", padx=6)
        else:
            ttk.Button(row, text="Done", style="Accent.TButton", command=done).pack(side="right")
        ttk.Button(row, text="Snooze", style="Soft.TButton", command=snooze).pack(side="left")
        ttk.Combobox(row, textvariable=snooze_v, values=[s[0] for s in SNOOZES], state="readonly", width=11,
                     font=self.F(11)).pack(side="left", padx=6)
        w.protocol("WM_DELETE_WINDOW", snooze)      # closing it = snooze, so nothing is missed
        try:
            self.bell()
        except Exception:
            pass
        if self.db.get("notify.windows", True) and self.tray:
            self.tray.notify(r["title"], "Meds reminder" if r["med_id"] else "Reminder")

    def _refresh_current(self):
        refresh = getattr(self, "_refresh_" + getattr(self, "current", ""), None)
        if refresh:
            refresh()

    # ================================================================ to-do
    def _build_todo_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["todo"] = f
        c = self._card(f)
        c.pack(fill="both", expand=True, padx=self.S(22), pady=self.S(16))
        top = tk.Frame(c, bg=PANEL)
        top.pack(fill="x", padx=self.S(18), pady=(self.S(14), 6))
        self._title(top, "To-do list").pack(side="left")
        self.todo_sync_btn = ttk.Button(top, text="Sync with Google Tasks", style="Soft.TButton",
                                        command=lambda: self.sync_now(["tasks"]))
        self.todo_sync_btn.pack(side="right")
        row = tk.Frame(c, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=6)
        self.todo_var = tk.StringVar()
        self.todo_due = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.todo_var, font=self.F(13))
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda ev: self._add_todo())
        tk.Label(row, text="Due (optional, YYYY-MM-DD)", font=self.F(10), fg=MUTED, bg=PANEL).pack(side="left", padx=(12, 4))
        ttk.Entry(row, textvariable=self.todo_due, font=self.F(12), width=12).pack(side="left")
        ttk.Button(row, text="Add", style="Accent.TButton", command=self._add_todo).pack(side="left", padx=8)
        box, self.todo_tree = self._tree(c, [("done", "Done", 80), ("title", "To-do", 760), ("due", "Due", 160),
                                             ("notes", "Notes", 360)])
        box.pack(fill="both", expand=True, padx=self.S(18), pady=6)
        self.todo_tree.bind("<Double-1>", lambda e: self._toggle_todo())
        row = tk.Frame(c, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=(0, self.S(14)))
        ttk.Button(row, text="Mark done / not done", style="Soft.TButton", command=self._toggle_todo).pack(side="left")
        ttk.Button(row, text="Edit", style="Soft.TButton", command=self._edit_todo).pack(side="left", padx=6)
        ttk.Button(row, text="Delete", style="Danger.TButton", command=self._delete_todo).pack(side="left")
        ttk.Button(row, text="Clear done ones", style="Soft.TButton", command=self._clear_done).pack(side="right")

    def _refresh_todo(self):
        self.todo_tree.delete(*self.todo_tree.get_children())
        for t in self.db.todos():
            self.todo_tree.insert("", "end", iid=t["id"], values=("✔" if t["done"] else "○", t["title"], t["due_date"],
                                                                 t["notes"].replace("\n", " ")[:80]))
        on = bool(self.db.get("google.feature.tasks")) and self.gauth.signed_in()
        self.todo_sync_btn.state(["!disabled"] if on else ["disabled"])

    def _add_todo(self):
        t = self.todo_var.get().strip()
        if not t:
            return
        due = self.todo_due.get().strip()
        if due:
            try:
                datetime.strptime(due, "%Y-%m-%d")
            except ValueError:
                messagebox.showinfo(APP_NAME, "Please write the due date like 2026-12-31, or leave it empty.")
                return
        self.db.save_todo(t, due_date=due)
        self.todo_var.set("")
        self.todo_due.set("")
        self._refresh_todo()

    def _toggle_todo(self):
        for tid in self.todo_tree.selection():
            t = self.db.get_todo(tid)
            self.db.set_todo_done(tid, not t["done"])
        self._refresh_todo()

    def _edit_todo(self):
        sel = self.todo_tree.selection()
        if not sel:
            return
        t = self.db.get_todo(sel[0])
        w = self._dialog("To-do", 700, 420)
        frm = tk.Frame(w, bg=PANEL)
        frm.pack(fill="both", expand=True, padx=self.S(22), pady=self.S(14))
        frm.columnconfigure(1, weight=1)
        tv, dv = tk.StringVar(value=t["title"]), tk.StringVar(value=t["due_date"])
        for i, (lab, var) in enumerate((("To-do", tv), ("Due (YYYY-MM-DD)", dv))):
            tk.Label(frm, text=lab, font=self.F(12), fg=MUTED, bg=PANEL).grid(row=i, column=0, sticky="w", pady=7, padx=(0, 12))
            ttk.Entry(frm, textvariable=var, font=self.F(12)).grid(row=i, column=1, sticky="ew", pady=7)
        tk.Label(frm, text="Notes", font=self.F(12), fg=MUTED, bg=PANEL).grid(row=2, column=0, sticky="nw", pady=7)
        nbox, nt = self._text(frm, height=4)
        nbox.grid(row=2, column=1, sticky="nsew")
        frm.rowconfigure(2, weight=1)
        nt.insert("1.0", t["notes"])

        def save():
            if dv.get().strip():
                try:
                    datetime.strptime(dv.get().strip(), "%Y-%m-%d")
                except ValueError:
                    messagebox.showinfo(APP_NAME, "Please write the date like 2026-12-31.", parent=w)
                    return
            try:
                self.db.save_todo(tv.get(), nt.get("1.0", "end-1c"), dv.get().strip(), t["done"], tid=t["id"])
            except ValueError as ex:
                messagebox.showinfo(APP_NAME, str(ex), parent=w)
                return
            w.destroy()
            self._refresh_todo()
        self._dialog_buttons(w, save)

    def _delete_todo(self):
        sel = self.todo_tree.selection()
        if sel and messagebox.askyesno(APP_NAME, f"Delete {len(sel)} to-do(s)?"):
            for tid in sel:
                self.db.delete_todo(tid)
            self._refresh_todo()

    def _clear_done(self):
        done = [t for t in self.db.todos() if t["done"]]
        if done and messagebox.askyesno(APP_NAME, f"Remove {len(done)} finished to-do(s)?"):
            for t in done:
                self.db.delete_todo(t["id"])
            self._refresh_todo()

    # ================================================================ meds (local only)
    def _build_meds_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["meds"] = f
        note = tk.Frame(f, bg=ACCENT_DARK, highlightthickness=1, highlightbackground=ACCENT)
        note.pack(fill="x", padx=self.S(22), pady=(self.S(16), 8))
        tk.Label(note, text="Please read: a personal reminder tool only", font=self.F(12, True), fg=ACCENT_LIGHT,
                 bg=ACCENT_DARK).pack(anchor="w", padx=self.S(16), pady=(self.S(10), 0))
        tk.Label(note, text=MEDS_NOTICE, font=self.F(11), fg=FG, bg=ACCENT_DARK, wraplength=self.S(1480),
                 justify="left").pack(anchor="w", padx=self.S(16), pady=(2, self.S(10)))
        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True, padx=self.S(22), pady=(0, self.S(16)))
        left = self._card(body)
        left.pack(side="left", fill="both", expand=True, padx=(0, self.S(10)))
        top = tk.Frame(left, bg=PANEL)
        top.pack(fill="x", padx=self.S(18), pady=(self.S(12), 6))
        self._title(top, "My meds").pack(side="left")
        ttk.Button(top, text="Delete", style="Danger.TButton", command=self._delete_med).pack(side="right")
        ttk.Button(top, text="Edit", style="Soft.TButton", command=lambda: self._edit_med(True)).pack(side="right", padx=6)
        ttk.Button(top, text="+ Add", style="Accent.TButton", command=lambda: self._edit_med(False)).pack(side="right")
        box, self.med_tree = self._tree(left, [("name", "Name", 260), ("dose", "Amount", 160), ("times", "Times", 200),
                                               ("on", "Reminders", 110)])
        box.pack(fill="both", expand=True, padx=self.S(18), pady=6)
        self.med_tree.bind("<Double-1>", lambda e: self._edit_med(True))
        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=(0, self.S(12)))
        ttk.Button(row, text="I took it now", style="Soft.TButton", command=lambda: self._log_med("taken")).pack(side="left")
        ttk.Button(row, text="Skipped", style="Soft.TButton", command=lambda: self._log_med("skipped")).pack(side="left", padx=6)
        right = self._card(body, width=self.S(520))
        right.pack(side="left", fill="both")
        right.pack_propagate(False)
        self._title(right, "History (this PC only)").pack(anchor="w", padx=self.S(18), pady=(self.S(12), 6))
        box, self.medlog_tree = self._tree(right, [("at", "When", 190), ("name", "Med", 180), ("action", "", 100)])
        box.pack(fill="both", expand=True, padx=self.S(18), pady=(0, self.S(14)))

    def _refresh_meds(self):
        self.med_tree.delete(*self.med_tree.get_children())
        for m in self.db.meds():
            self.med_tree.insert("", "end", iid=m["id"], values=(m["name"], m["dose"], m["times"].replace(",", ", "),
                                                                "On" if m["active"] else "Off"))
        self.medlog_tree.delete(*self.medlog_tree.get_children())
        for l in self.db.med_log():
            self.medlog_tree.insert("", "end", values=(l["at"], l["name"], l["action"].capitalize()))

    def _edit_med(self, existing):
        m = None
        if existing:
            sel = self.med_tree.selection()
            if not sel:
                return
            m = self.db.get_med(sel[0])
        w = self._dialog("Med reminder", 760, 560)
        frm = tk.Frame(w, bg=PANEL)
        frm.pack(fill="both", expand=True, padx=self.S(22), pady=self.S(14))
        frm.columnconfigure(1, weight=1)
        tk.Label(frm, text="A reminder only. Not medical advice. Follow your doctor or pharmacist. Stays on this PC.",
                 font=self.F(10), fg=ACCENT_LIGHT, bg=PANEL).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        nv = tk.StringVar(value=(m or {}).get("name", ""))
        dv = tk.StringVar(value=(m or {}).get("dose", ""))
        tv = tk.StringVar(value=(m or {}).get("times", "").replace(",", ", "))
        av = tk.BooleanVar(value=bool((m or {}).get("active", 1)))
        for i, (lab, var) in enumerate((("Name", nv), ("Amount (as your label says)", dv),
                                        ("Times (like 8am, 8pm)", tv)), start=1):
            tk.Label(frm, text=lab, font=self.F(12), fg=MUTED, bg=PANEL).grid(row=i, column=0, sticky="w", pady=7, padx=(0, 12))
            ttk.Entry(frm, textvariable=var, font=self.F(12)).grid(row=i, column=1, sticky="ew", pady=7)
        tk.Label(frm, text="Notes", font=self.F(12), fg=MUTED, bg=PANEL).grid(row=4, column=0, sticky="nw", pady=7)
        nbox, nt = self._text(frm, height=3)
        nbox.grid(row=4, column=1, sticky="nsew")
        frm.rowconfigure(4, weight=1)
        nt.insert("1.0", (m or {}).get("notes", ""))
        ttk.Checkbutton(frm, text="Remind me every day at these times", variable=av).grid(row=5, column=1, sticky="w", pady=6)

        def save():
            try:
                start = datetime.now().strftime("%Y-%m-%d")
                mid = self.db.save_med(nv.get(), dv.get(), tv.get(), nt.get("1.0", "end-1c"), av.get(),
                                       mid=(m or {}).get("id"), start_date=start)
                for r in self.db.reminders():                    # don't pop up for times already past today
                    if r["med_id"] == mid and R.parse_dt(r["due"]) <= datetime.now():
                        self.db.update_reminder_state(r["id"], due=R.fmt(R.next_occurrence(r["due"], "daily", datetime.now())))
            except ValueError as ex:
                messagebox.showinfo(APP_NAME, str(ex), parent=w)
                return
            w.destroy()
            self._refresh_meds()
        self._dialog_buttons(w, save)

    def _delete_med(self):
        sel = self.med_tree.selection()
        if sel and messagebox.askyesno(APP_NAME, "Delete this med and its reminders? (Its history stays.)"):
            self.db.delete_med(sel[0])
            self._refresh_meds()

    def _log_med(self, action):
        sel = self.med_tree.selection()
        if sel:
            self.db.log_med(sel[0], action)
            self._refresh_meds()

    # ================================================================ tools
    def _build_tools_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["tools"] = f
        left = self._card(f)
        left.pack(side="left", fill="both", expand=True, padx=(self.S(22), self.S(10)), pady=self.S(16))
        self._title(left, "Quick calculator").pack(anchor="w", padx=self.S(18), pady=(self.S(14), 4))
        tk.Label(left, text="Type a sum and press Enter. Works with + − × ÷, ^ for powers, brackets, %, sqrt(…).",
                 font=self.F(10), fg=MUTED, bg=PANEL).pack(anchor="w", padx=self.S(18))
        self.calc_var = tk.StringVar()
        e = ttk.Entry(left, textvariable=self.calc_var, font=(self.MONO[0], 18))
        e.pack(fill="x", padx=self.S(18), pady=8)
        e.bind("<Return>", lambda ev: self._calc())
        self.calc_out = tk.Label(left, text="", font=(self.MONO[0], 26, "bold"), fg=ACCENT_LIGHT, bg=PANEL, anchor="w")
        self.calc_out.pack(fill="x", padx=self.S(18))
        row = tk.Frame(left, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=6)
        ttk.Button(row, text="=", style="Accent.TButton", command=self._calc).pack(side="left")
        ttk.Button(row, text="Copy answer", style="Soft.TButton", command=self._copy_calc).pack(side="left", padx=8)
        self.calc_hist = tk.Listbox(left, font=(self.MONO[0], 13), bg=PANEL2, fg=FG, relief="flat",
                                    highlightthickness=0, selectbackground="#2f5d63")
        self.calc_hist.pack(fill="both", expand=True, padx=self.S(18), pady=(6, self.S(14)))
        self.calc_hist.bind("<Double-1>", lambda e: self.calc_var.set(
            self.calc_hist.get(self.calc_hist.curselection()[0]).split(" = ")[-1]) if self.calc_hist.curselection() else None)

        right = self._card(f)
        right.pack(side="left", fill="both", expand=True, padx=(0, self.S(22)), pady=self.S(16))
        top = tk.Frame(right, bg=PANEL)
        top.pack(fill="x", padx=self.S(18), pady=(self.S(14), 4))
        self._title(top, "Clipboard snippets").pack(side="left")
        ttk.Button(top, text="+ New snippet", style="Accent.TButton",
                   command=self._new_snippet).pack(side="right")
        tk.Label(right, text="Text you paste a lot: your address, a reply, a code. Double-click to copy, then Ctrl+V anywhere.",
                 font=self.F(10), fg=MUTED, bg=PANEL, wraplength=self.S(640), justify="left").pack(anchor="w", padx=self.S(18))
        box, self.snip_tree = self._tree(right, [("title", "Name", 220), ("text", "Text", 420)])
        box.pack(fill="both", expand=True, padx=self.S(18), pady=(8, self.S(14)))
        self.snip_tree.bind("<Double-1>", lambda e: self._copy_snippet())

    def _refresh_tools(self):
        self.snip_tree.delete(*self.snip_tree.get_children())
        for it in self.db.items():
            if it["kind"] == "snippet":
                self.snip_tree.insert("", "end", iid=str(it["id"]), values=(it["title"], it["target"].replace("\n", " ⏎ ")[:120]))

    def _new_snippet(self):
        self._edit_item(None, preset_kind="snippet", after=self._refresh_tools)

    def _copy_snippet(self):
        sel = self.snip_tree.selection()
        if sel:
            self._launch(self.db.get_item(int(sel[0])))

    def _calc(self):
        expr = self.calc_var.get()
        try:
            v = calc.evaluate(expr)
            self.calc_out.config(text=f"= {v:,}" if isinstance(v, int) else f"= {v}", fg=ACCENT_LIGHT)
            self.calc_hist.insert(0, f"{expr} = {v}")
            self._calc_last = str(v)
        except ValueError as ex:
            self.calc_out.config(text=str(ex), fg=BAD)

    def _copy_calc(self):
        if getattr(self, "_calc_last", None):
            self.clipboard_clear()
            self.clipboard_append(self._calc_last)
            self.status("Copied the answer.", GOOD)

    # ================================================================ settings
    def _build_settings_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["settings"] = f
        outer, inner, _ = self._scrollable(f)
        outer.pack(fill="both", expand=True, padx=self.S(22), pady=self.S(12))
        inner.columnconfigure(0, weight=1, uniform="s")
        inner.columnconfigure(1, weight=1, uniform="s")

        def section(r, c, title, rowspan=1):
            card = self._card(inner)
            card.grid(row=r, column=c, rowspan=rowspan, sticky="nsew", padx=self.S(6), pady=self.S(6))
            self._title(card, title).pack(anchor="w", padx=self.S(18), pady=(self.S(12), 4))
            return card

        def note(parent, text, color=MUTED):
            l = tk.Label(parent, text=text, font=self.F(10), fg=color, bg=PANEL, wraplength=self.S(680), justify="left")
            l.pack(anchor="w", padx=self.S(18), pady=(0, 6))
            return l

        def btnrow(parent):
            r = tk.Frame(parent, bg=PANEL)
            r.pack(fill="x", padx=self.S(18), pady=(2, self.S(10)))
            return r

        # ----- general
        g = section(0, 0, "General")
        self.v_tray = tk.BooleanVar(value=self.db.get("tray.close_to_tray", True))
        self.v_notify = tk.BooleanVar(value=self.db.get("notify.windows", True))
        self.v_startup = tk.BooleanVar(value=system.startup_enabled())
        for text, var, cmd in (("When I close the window, keep running in the tray so reminders still pop up",
                                self.v_tray, lambda: self.db.set("tray.close_to_tray", self.v_tray.get())),
                               ("Also show a Windows notification for reminders", self.v_notify,
                                lambda: self.db.set("notify.windows", self.v_notify.get())),
                               ("Start Quick Launch when I sign in to Windows (off unless you turn it on)",
                                self.v_startup, self._toggle_startup)):
            ttk.Checkbutton(g, text=text, variable=var, command=cmd).pack(anchor="w", padx=self.S(18), pady=3)
        note(g, "Reminders pop up while Quick Launch is running (open or in the tray). If your PC is off, you'll see "
                "missed ones when it starts again.")

        # ----- backups
        b = section(1, 0, "Backups and moving to a new PC")
        note(b, "Everything is saved in one database on this PC. I make a backup automatically before updates, imports, "
                "restores and big syncs, and old backups are never overwritten.")
        r = btnrow(b)
        ttk.Button(r, text="Back up now", style="Accent.TButton", command=self._backup_now).pack(side="left")
        ttk.Button(r, text="Open backups folder", style="Soft.TButton",
                   command=lambda: self._open(backups_dir())).pack(side="left", padx=6)
        ttk.Button(r, text="Restore a backup…", style="Soft.TButton", command=self._restore_local).pack(side="left")
        r = btnrow(b)
        ttk.Button(r, text="Export to a file (JSON)…", style="Soft.TButton", command=self._export).pack(side="left")
        ttk.Button(r, text="Import from a file…", style="Soft.TButton", command=self._import).pack(side="left", padx=6)
        ttk.Button(r, text="Open data folder", style="Soft.TButton", command=lambda: self._open(data_dir())).pack(side="left")

        # ----- privacy
        p = section(2, 0, "Privacy")
        note(p, "No stats, no tracking, no crash reports. Nothing is sent to me, ever. Errors are written to app.log "
                "in the data folder on this PC only. The only internet use is the Google features and AI helper below, "
                "and only if you turn them on. Meds never leave this PC.")

        # ----- google
        gg = section(0, 1, "Google (optional, off by default)", rowspan=2)
        note(gg, "Keep a copy in your own Google account: reminders in a separate Google Calendar, to-dos in Google "
                 "Tasks, and notes as text files in Google Drive. Free, no billing. You set it up once with your own "
                 "free Google project, so nothing goes through me.")
        r = btnrow(gg)
        ttk.Button(r, text="Open the setup guide", style="Soft.TButton",
                   command=lambda: self._show_text("Google setup guide", guide.GOOGLE_GUIDE)).pack(side="left")
        frm = tk.Frame(gg, bg=PANEL)
        frm.pack(fill="x", padx=self.S(18))
        frm.columnconfigure(1, weight=1)
        cid, csec = self.gauth.client()
        self.v_cid = tk.StringVar(value=cid)
        self.v_csec = tk.StringVar(value=csec)
        tk.Label(frm, text="Client ID", font=self.F(11), fg=MUTED, bg=PANEL).grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(frm, textvariable=self.v_cid, font=self.F(11)).grid(row=0, column=1, sticky="ew", pady=3)
        tk.Label(frm, text="Client secret", font=self.F(11), fg=MUTED, bg=PANEL).grid(row=1, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(frm, textvariable=self.v_csec, font=self.F(11), show="•").grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Button(frm, text="Save", style="Soft.TButton", command=self._save_client).grid(row=0, column=2, rowspan=2, padx=(8, 0))
        tk.Label(gg, text="What to sync (each one asks Google only for what it needs):", font=self.F(11, True),
                 fg=FG, bg=PANEL).pack(anchor="w", padx=self.S(18), pady=(self.S(10), 2))
        self.v_feat = {}
        for key, text in (("calendar", "Reminders ↔ a separate “Quick Launch Reminders” Google Calendar"),
                          ("tasks", "To-dos ↔ a “Quick Launch” list in Google Tasks"),
                          ("notes", "Notes → Google Drive (only the app's own “Quick Launch Notes” folder)"),
                          ("backup", "Database backups → Google Drive (meds are left out)")):
            v = tk.BooleanVar(value=bool(self.db.get("google.feature." + key)))
            self.v_feat[key] = v
            ttk.Checkbutton(gg, text=text, variable=v, command=lambda k=key: self._feature_toggled(k)).pack(
                anchor="w", padx=self.S(18), pady=2)
        self.g_status = note(gg, "")
        r = btnrow(gg)
        self.signin_btn = ttk.Button(r, text="Sign in with Google", style="Accent.TButton", command=self._sign_in)
        self.signin_btn.pack(side="left")
        ttk.Button(r, text="Sync now", style="Soft.TButton", command=lambda: self.sync_now()).pack(side="left", padx=6)
        ttk.Button(r, text="Sign out", style="Soft.TButton", command=self._sign_out).pack(side="left")
        ttk.Button(r, text="Sync log", style="Soft.TButton", command=self._show_sync_log).pack(side="left", padx=6)
        r = btnrow(gg)
        ttk.Button(r, text="Back up to Drive now", style="Soft.TButton", command=self._drive_backup).pack(side="left")
        ttk.Button(r, text="Restore from Drive…", style="Soft.TButton", command=self._drive_restore).pack(side="left", padx=6)

        # ----- AI
        a = section(2, 1, "AI helper (optional, off by default)")
        note(a, "Uses Google's Gemini free tier with your own free key: summarize or tidy a note, help you write, and "
                "turn “remind me Friday 3pm to call mom” into a reminder you confirm.")
        self.v_ai = tk.BooleanVar(value=bool(self.db.get("ai.enabled", False)))
        ttk.Checkbutton(a, text="Turn on the AI helper", variable=self.v_ai, command=self._ai_toggled).pack(
            anchor="w", padx=self.S(18), pady=2)
        frm = tk.Frame(a, bg=PANEL)
        frm.pack(fill="x", padx=self.S(18), pady=4)
        frm.columnconfigure(1, weight=1)
        tk.Label(frm, text="Your key", font=self.F(11), fg=MUTED, bg=PANEL).grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.v_aikey = tk.StringVar()
        ttk.Entry(frm, textvariable=self.v_aikey, font=self.F(11), show="•").grid(row=0, column=1, sticky="ew")
        ttk.Button(frm, text="Save", style="Soft.TButton", command=self._save_ai_key).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(frm, text="Remove key", style="Soft.TButton", command=self._remove_ai_key).grid(row=0, column=3, padx=(6, 0))
        tk.Label(frm, text="Model (free tier)", font=self.F(11), fg=MUTED, bg=PANEL).grid(row=1, column=0, sticky="w", pady=4)
        self.v_aimodel = tk.StringVar(value=self.ai.model())
        cb = ttk.Combobox(frm, textvariable=self.v_aimodel, values=gemini.FREE_MODELS, state="readonly", font=self.F(11))
        cb.grid(row=1, column=1, sticky="w", pady=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.db.set("ai.model", self.v_aimodel.get()))
        self.ai_status = note(a, "")
        r = btnrow(a)
        ttk.Button(r, text="How to get a free key", style="Soft.TButton",
                   command=lambda: self._show_text("AI helper setup", guide.AI_GUIDE)).pack(side="left")
        ttk.Button(r, text="What gets sent to Google?", style="Soft.TButton",
                   command=lambda: self._show_text("What the AI helper sends", gemini.WHAT_IS_SENT)).pack(side="left", padx=6)

    def _refresh_settings(self):
        signed = self.gauth.signed_in()
        cid, _ = self.gauth.client()
        if not cid:
            st = "Not set up. Open the setup guide, then paste your Client ID and secret here."
        elif not signed:
            st = "Ready. Tick what you want, then click Sign in with Google."
        else:
            parts = []
            for k in ("calendar", "tasks", "notes"):
                if self.db.get("google.feature." + k):
                    ok = self.gauth.has_feature(k)
                    parts.append(f"{k}: last sync {self.db.get(f'sync.{k}.last', 'never')}" if ok else
                                 f"{k}: needs sign-in again to allow it")
            if self.db.get("google.feature.backup"):
                parts.append(f"backup: last {self.db.get('sync.backup.last', 'never')}")
            waiting = self._pending_counts()
            st = "Signed in. " + ("; ".join(parts) if parts else "Nothing ticked yet.")
            if waiting:
                st += f"\nWaiting to sync: {waiting}."
        self.g_status.config(text=st)
        self.signin_btn.config(text="Sign in again (to add permissions)" if signed else "Sign in with Google")
        k = self.ai.key()
        self.ai_status.config(text=(f"Key saved ({secretstore.mask(k)}), " +
                                    ("protected by Windows." if secretstore.is_protected(self.db.get(gemini.KEY_SETTING))
                                     else "stored on this PC.")) if k else "No key saved.")

    def _pending_counts(self):
        out = []
        for k, ad in self._adapters(make_remote=False).items():
            try:
                n = sync.pending(ad, self.db)
            except Exception:
                n = 0
            if n:
                out.append(f"{n} {k}")
        return ", ".join(out)

    def _toggle_startup(self):
        try:
            system.set_startup(self.v_startup.get())
        except OSError as ex:
            self.v_startup.set(False)
            messagebox.showinfo(APP_NAME, str(ex))

    def _save_client(self):
        try:
            self.gauth.set_client(self.v_cid.get(), self.v_csec.get())
            self.status("Google client ID saved on this PC.", GOOD)
        except ValueError as ex:
            messagebox.showinfo(APP_NAME, str(ex))
        self._refresh_settings()

    def _feature_toggled(self, key):
        self.db.set("google.feature." + key, self.v_feat[key].get())
        if self.v_feat[key].get() and self.gauth.signed_in() and not self.gauth.has_feature(key):
            messagebox.showinfo(APP_NAME, "Click “Sign in again” so Google can ask you to allow this part.")
        self._refresh_settings()

    def _sign_in(self):
        feats = [k for k, v in self.v_feat.items() if v.get()]
        if not feats:
            messagebox.showinfo(APP_NAME, "Tick at least one thing to sync first.")
            return
        if not self.gauth.client()[0]:
            self._save_client()
            if not self.gauth.client()[0]:
                return
        self.status("Your browser is opening for Google sign-in. Finish there, then come back.")
        self._bg(lambda: self.gauth.sign_in(feats), lambda s: (self.status("Signed in to Google.", GOOD),
                                                                self._refresh_settings(), self.sync_now()), "Sign-in")

    def _sign_out(self):
        if messagebox.askyesno(APP_NAME, "Sign out of Google? Your data on this PC stays. Anything already in "
                                         "Google stays there too."):
            self.gauth.sign_out()
            self._refresh_settings()

    def _ai_toggled(self):
        on = self.v_ai.get()
        if on and not self.ai.key():
            messagebox.showinfo(APP_NAME, "Paste your free Google AI Studio key and click Save first.")
            self.v_ai.set(False)
            return
        if on and not messagebox.askyesno(APP_NAME, gemini.WHAT_IS_SENT + "\n\nTurn on the AI helper?"):
            self.v_ai.set(False)
            return
        self.db.set("ai.enabled", on)
        if on:
            self.db.set("ai.confirmed_once", True)
        self._refresh_settings()

    def _save_ai_key(self):
        try:
            self.ai.set_key(self.v_aikey.get())
            self.v_aikey.set("")
            self.status("AI key saved on this PC.", GOOD)
        except ValueError as ex:
            messagebox.showinfo(APP_NAME, str(ex))
        self._refresh_settings()

    def _remove_ai_key(self):
        self.ai.set_key("")
        self.db.set("ai.enabled", False)
        self.v_ai.set(False)
        self._refresh_settings()

    def _backup_now(self):
        p = self.db.backup("manual", auto=False)
        self.status("Backed up to " + p, GOOD)

    def _restore_local(self):
        p = filedialog.askopenfilename(initialdir=backups_dir(), filetypes=[("Quick Launch backup", "*.db")])
        if p and messagebox.askyesno(APP_NAME, "Replace what's in the app now with this backup? I'll back up the "
                                               "current data first, and your meds on this PC are kept."):
            try:
                before = self.db.restore_from(p)
                messagebox.showinfo(APP_NAME, "Restored. Your data from before is saved here:\n" + before)
                self._refresh_current()
            except Exception as ex:
                messagebox.showerror(APP_NAME, f"That didn't work: {ex}")

    def _export(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", initialfile=time.strftime("QuickLaunch-%Y-%m-%d.json"),
                                         filetypes=[("Quick Launch export", "*.json")])
        if p:
            meds = messagebox.askyesno(APP_NAME, "Include your meds in the file? (Choose No if you'll share it.)")
            self.db.export_json(p, include_meds=meds)
            self.status("Exported to " + p, GOOD)

    def _import(self):
        p = filedialog.askopenfilename(filetypes=[("Quick Launch export", "*.json")])
        if p:
            try:
                c = self.db.import_json(p)
                messagebox.showinfo(APP_NAME, "Imported (a backup was made first):\n" +
                                    "\n".join(f"  {k}: {v}" for k, v in c.items()))
                self._refresh_current()
            except Exception as ex:
                messagebox.showerror(APP_NAME, f"I couldn't import that file: {ex}")

    def _show_text(self, title, text):
        w = self._dialog(title, 980, 720)
        box, t = self._text(w)
        box.pack(fill="both", expand=True, padx=self.S(18), pady=self.S(14))
        t.insert("1.0", text)
        t.config(state="disabled")
        row = tk.Frame(w, bg=PANEL)
        row.pack(fill="x", padx=self.S(18), pady=(0, self.S(14)))

        def copy():
            self.clipboard_clear()
            self.clipboard_append(text)
        ttk.Button(row, text="Close", style="Accent.TButton", command=w.destroy).pack(side="right")
        ttk.Button(row, text="Copy text", style="Soft.TButton", command=copy).pack(side="right", padx=8)

    def _show_sync_log(self):
        rows = self.db.sync_log()
        self._show_text("Sync log", "\n".join(f"{r['at']}  {r['message']}" for r in rows) or "Nothing synced yet.")

    def _open(self, path):
        try:
            system.open_item("folder", path)
        except Exception as ex:
            messagebox.showinfo(APP_NAME, str(ex))

    # ================================================================ sync plumbing
    def _adapters(self, make_remote=True):
        call = self.gauth.call
        out = {}
        if self.db.get("google.feature.calendar"):
            out["calendar"] = sync.RemindersAdapter(self.db, gapi.CalendarAPI(call))
        if self.db.get("google.feature.tasks"):
            out["tasks"] = sync.TodosAdapter(self.db, gapi.TasksAPI(call))
        if self.db.get("google.feature.notes"):
            out["notes"] = sync.NotesAdapter(self.db, gapi.DriveAPI(call))
        return out

    def sync_now(self, kinds=None, quiet=False):
        if self._sync_busy or not self.gauth.signed_in():
            return
        ads = {k: a for k, a in self._adapters().items() if (kinds is None or k in kinds) and self.gauth.has_feature(k)}
        if not ads:
            return
        self._sync_busy = True
        if not quiet:
            self.status("Syncing with Google…")

        def work():
            results = [sync.run(a, self.db) for a in ads.values()]
            if kinds is None and self.db.get("google.feature.backup") and self.gauth.has_feature("backup"):
                last = self.db.get("sync.backup.last", "")
                if not last or last[:10] != time.strftime("%Y-%m-%d"):      # once a day
                    try:
                        sync.DriveBackup(self.db, gapi.DriveAPI(self.gauth.call)).upload()
                    except Exception as ex:
                        log_error("drive backup: " + str(ex))
            return results

        def done(results):
            self._sync_busy = False
            msg = " · ".join(r.summary() for r in results)
            bad = any(r.error for r in results)
            self.status(("Sync: " + msg) if msg else "", BAD if bad else GOOD)
            self._refresh_current()

        def fail(ex):
            self._sync_busy = False
        self._bg(work, done, "Sync", on_error=fail, quiet=quiet)

    def _auto_sync(self):
        try:
            if self.agreed() and self.gauth.signed_in():
                self.sync_now(quiet=True)
        except Exception:
            log_error(traceback.format_exc())
        self.after(15 * 60 * 1000, self._auto_sync)

    def _drive_backup(self):
        if not (self.gauth.signed_in() and self.gauth.has_feature("backup")):
            messagebox.showinfo(APP_NAME, "Tick “Database backups → Google Drive” and sign in first.")
            return
        self.status("Backing up to Google Drive…")
        self._bg(lambda: sync.DriveBackup(self.db, gapi.DriveAPI(self.gauth.call)).upload(),
                 lambda f: self.status("Backed up to Drive as " + f["name"], GOOD), "Drive backup")

    def _drive_restore(self):
        if not (self.gauth.signed_in() and self.gauth.has_feature("backup")):
            messagebox.showinfo(APP_NAME, "Tick “Database backups → Google Drive” and sign in first.")
            return
        self._bg(lambda: sync.DriveBackup(self.db, gapi.DriveAPI(self.gauth.call)).list(), self._pick_drive_backup,
                 "Drive backups")

    def _pick_drive_backup(self, files):
        if not files:
            messagebox.showinfo(APP_NAME, "There are no backups in your Drive yet.")
            return
        w = self._dialog("Restore from Google Drive", 700, 500)
        tk.Label(w, text="Pick a backup. I'll back up what's here first, and your meds on this PC are kept.",
                 font=self.F(11), fg=MUTED, bg=PANEL).pack(anchor="w", padx=self.S(18), pady=(self.S(14), 4))
        lb = tk.Listbox(w, font=self.F(12), bg=PANEL2, fg=FG, relief="flat", highlightthickness=0)
        lb.pack(fill="both", expand=True, padx=self.S(18), pady=6)
        for f in files:
            lb.insert("end", f"{f['name']}   ({int(f.get('size', 0)) // 1024} KB)")

        def go():
            if not lb.curselection():
                return
            fid = files[lb.curselection()[0]]["id"]
            w.destroy()
            self._bg(lambda: sync.DriveBackup(self.db, gapi.DriveAPI(self.gauth.call)).restore(fid),
                     lambda before: (messagebox.showinfo(APP_NAME, "Restored. Your data from before is saved here:\n" + before),
                                     self._refresh_current()), "Restore")
        self._dialog_buttons(w, go, "Restore")

    def _bg(self, fn, on_done, what, on_error=None, quiet=False):
        """Run fn in a background thread; deliver the result on the UI thread."""
        def run():
            try:
                self.q.put(("ok", on_done, fn()))
            except Exception as ex:
                log_error(f"{what}: {traceback.format_exc()}")
                self.q.put(("err", (what, on_error, quiet), ex))
        threading.Thread(target=run, daemon=True).start()

    def _pump(self):
        try:
            while True:
                kind, cb, val = self.q.get_nowait()
                if kind == "ok":
                    cb(val)
                elif kind == "err":
                    what, on_error, quiet = cb
                    if on_error:
                        on_error(val)
                    if not quiet:
                        self.status(f"{what}: {val}", BAD)
                        messagebox.showinfo(APP_NAME, f"{what} didn't work:\n{val}")
                elif kind == "show":
                    self._show_window()
                elif kind == "quit":
                    self._quit()
        except queue.Empty:
            pass
        self.after(150, self._pump)

    # ================================================================ about / credits
    def _build_about_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["about"] = f
        mid = tk.Frame(f, bg=BG)
        mid.place(relx=0.5, rely=0.5, anchor="center")
        try:
            tk.Label(mid, image=self._img("brand_card.png", height=470), bg=BG).pack(side="left", padx=self.S(30))
        except Exception:
            pass
        txt = tk.Frame(mid, bg=BG)
        txt.pack(side="left", padx=self.S(30))
        tk.Label(txt, text=APP_TITLE, font=self.F(24, True), fg=FG, bg=BG).pack(anchor="w")
        tk.Label(txt, text=f"Version {VERSION}" + ("   (DRAFT build)" if AGREEMENT_IS_DRAFT else ""),
                 font=self.F(12), fg=MUTED, bg=BG).pack(anchor="w")
        tk.Label(txt, text=CREDIT, font=self.F(13, True), fg=ACCENT, bg=BG).pack(anchor="w", pady=(6, 0))
        tk.Label(txt, text="I made this free so you can open your favorite sites, programs, folders, files, notes and "
                           "reminders in one click. Free to use and share, including at work. Not open source. "
                           "No ads, no tracking, no stats.",
                 font=self.F(12), fg=FG, bg=BG, wraplength=self.S(620), justify="left").pack(anchor="w", pady=self.S(14))
        r = tk.Frame(txt, bg=BG)
        r.pack(anchor="w")
        ttk.Button(r, text="Agreement", style="Soft.TButton", command=lambda: self.show("agreement")).pack(side="left")
        ttk.Button(r, text="Credits", style="Soft.TButton", command=lambda: self.show("credits")).pack(side="left", padx=6)
        ttk.Button(r, text="License", style="Soft.TButton", command=self._show_license).pack(side="left")
        ttk.Button(r, text="Open data folder", style="Soft.TButton", command=lambda: self._open(data_dir())).pack(side="left", padx=6)
        tk.Label(txt, text="Your data folder: " + data_dir(), font=self.F(10), fg=MUTED, bg=BG,
                 wraplength=self.S(620), justify="left").pack(anchor="w", pady=(self.S(12), 0))

    def _show_license(self):
        try:
            with open(resource_path("LICENSE.txt"), "r", encoding="utf-8") as fh:
                self._show_text("License", fh.read())
        except OSError:
            pass

    def _build_credits_page(self):
        f = tk.Frame(self.body, bg=BG)
        self.pages["credits"] = f
        wrap = self._card(f)
        wrap.pack(fill="both", expand=True, padx=self.S(60), pady=self.S(22))
        self._title(wrap, "Credits and licenses", size=18).pack(anchor="w", padx=self.S(28), pady=(self.S(18), 6))
        box, t = self._text(wrap, spacing3=4)
        box.pack(fill="both", expand=True, padx=self.S(28), pady=(0, self.S(20)))
        try:
            with open(resource_path("CREDITS.txt"), "r", encoding="utf-8") as fh:
                t.insert("1.0", fh.read())
        except OSError:
            t.insert("1.0", "See CREDITS.txt.")
        t.config(state="disabled")

    # ================================================================ tray / closing
    def _start_tray(self):
        from .tray import Tray
        try:
            self.tray = Tray(resource_path(os.path.join("assets", "app_icon.png")), APP_TITLE,
                             on_open=lambda: self.q.put(("show", None, None)),
                             on_quit=lambda: self.q.put(("quit", None, None)))
        except Exception:
            self.tray = None

    def _show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def _on_close(self):
        if self.tray and self.tray.ok and self.db.get("tray.close_to_tray", True) and self.agreed():
            if not self.db.get("tray.told"):
                messagebox.showinfo(APP_NAME, "I'll keep running in the tray (by the clock) so your reminders still "
                                              "pop up. Right-click the icon and pick Quit to close me fully. You can "
                                              "change this in Settings.")
                self.db.set("tray.told", True)
            self._save_note(quiet=True)
            self.withdraw()
        else:
            self._quit()

    def _quit(self):
        try:
            self._save_note(quiet=True)
        except Exception:
            pass
        if self.tray:
            self.tray.stop()
        self.db.close()
        self.destroy()


def main():
    from . import winquiet
    winquiet.install()
    make_dpi_aware()
    if sys.platform == "win32":
        try:                                     # one copy at a time
            import ctypes
            ctypes.windll.kernel32.CreateMutexW(None, False, "TonyFordsQuickLaunchMutex")
            if ctypes.windll.kernel32.GetLastError() == 183:
                ctypes.windll.user32.MessageBoxW(None, "Quick Launch is already running. Look for its icon by the clock.",
                                                 APP_TITLE, 0x40)
                return
        except Exception:
            pass
    app = App(start_minimized="--minimized" in sys.argv)
    app.mainloop()
