<p align="center"><img src="assets/brand_banner.png" alt="Tony Ford's Quick Launch" width="100%"></p>

# Tony Ford's Quick Launch

**By Anthony W. Ford, Jr. (Tony Ford) & AI Team**

I made this free Windows app so you can open the things you use every day in **one click**: websites, programs, folders, files, notes and reminders, all in one tidy menu. **No ads, no accounts with me, no tracking, no stats.**

<p align="center"><img src="docs/screenshot_menu.png" alt="The menu" width="90%"></p>

## Download

Get **TonyFords-QuickLaunch-1.0.0.exe** from the [Releases page](https://github.com/AWFordJr/Tony-Fords-Quick-Launch/releases/latest). It's one file: no installer, nothing to set up. The SHA-256 checksum is on the same page so you can check it.

## What it does

- **One-click menu.** Save web links, programs (.exe), folders, files, text snippets, notes and reminders as tiles. Put them in your own groups, star favorites, search, and move them around.
- **Reminders.** Pick a date and time, and have it repeat every day, on weekdays, every week or every month. A popup appears (plus a Windows notification) with **Done** and **Snooze**. Type it the way you'd say it: *“remind me Friday 3pm to call mom”*. I always show it to you to check before I save it.
- **Notes.** A simple notes editor with search and a trash you can restore from.
- **To-do list.** Due dates, ticking things off, and clearing finished ones.
- **Meds reminders.** Daily reminders for each time, with a **Taken** / **Skip** log. *This is a personal reminder tool only. It's not medical advice and not a medical device. Always follow your doctor or pharmacist. Meds stay on your own PC and never sync anywhere.*
- **Tools.** A quick calculator and clipboard snippets.
- **Backups.** Everything lives in one SQLite database on your PC. I back it up automatically before updates, imports, restores and big syncs, and old backups are never overwritten. You can also export to a JSON file and import it on another PC.
- **Tray icon.** Close the window and it keeps running by the clock so reminders still pop up. **Start with Windows** is there too, and it's off until you turn it on.

Works **fully offline**. Google and AI are optional extras, and both are **off by default**.

<p align="center"><img src="docs/screenshot_reminders.png" alt="Reminders" width="45%"> <img src="docs/screenshot_notes.png" alt="Notes" width="45%"></p>
<p align="center"><img src="docs/screenshot_meds.png" alt="Meds reminders" width="45%"> <img src="docs/screenshot_settings.png" alt="Settings" width="45%"></p>

## Optional: Google sync (free, your own account)

Turn on only what you want. Each one asks Google for the smallest permission there is:

| Switch | What it does | Google permission |
|---|---|---|
| Calendar | Reminders sync both ways with a **separate “Quick Launch Reminders” calendar** | `calendar.app.created`: it can only see calendars the app made |
| Tasks | To-dos sync both ways with a **“Quick Launch”** list in Google Tasks | `tasks` |
| Notes to Drive | Each note becomes a plain-text file in a **“Quick Launch Notes”** folder | `drive.file`: only files the app made |
| Drive backup | A copy of the database goes to **“Quick Launch Backups”**, with meds and sign-in left out | `drive.file` |

How sync works: the newest change wins. If a note was changed in two places, the other version is kept as a **conflict copy**, both in the app and in Drive's *Conflicts* folder, so nothing is lost. When you delete something, Drive gets it in its **trash** only (you can get it back for 30 days). If you're offline, changes wait and go up next time.

You set it up once with **your own free Google project**, so nothing passes through me. The step-by-step guide is in the app (Settings > Google > *Open the setup guide*). There's no billing and no card.

> Google Keep has no public API for personal Gmail accounts, so notes go to Google Drive as plain text instead. You can open them from any device.

## Optional: AI helper (Gemini free tier, your own key)

Paste your own free Google AI Studio key and the helper can **summarize** or **tidy** a note, **help you write**, and turn plain words into a reminder that you confirm.

**What gets sent:** only the text you pick, and only when you press an AI button. Your meds, other notes, links and settings are never sent. It goes straight to Google with **your** key, not to me. On Google's free tier, Google may use what you send to improve its products, so don't send anything private. Your key is stored only on your PC, protected by Windows (DPAPI).

## Where your stuff is saved

`%AppData%\Tony Ford's AI Team\Quick Launch`

There's `quicklaunch.db` (everything), a `backups` folder, and `app.log` (errors, on your PC only). Nothing is sent to me.

## Run from source (Python 3.10+)

```
pip install pillow pystray
python run_app.py
```

Tests: `pip install pytest` then `python -m pytest tests`. These cover the database, reminder scheduling, plain-words parsing, sync logic against a fake Google backend, and the AI helper, which is mocked.

## Windows may warn you

The app isn't signed with a paid certificate, so Windows SmartScreen may say it doesn't recognize it. If you downloaded it from my official link, choose **More info**, then **Run anyway**. The SHA-256 checksum is on the download page.

## Credits

Built on free software: Python, SQLite, Tcl/Tk, Pillow, pystray, certifi, PyInstaller. The full list and licenses are in [CREDITS.txt](CREDITS.txt). I'm not connected to or endorsed by Google.

## License

Free to use and free to share, exactly as it is, including at a business. **No modifications. No profit. Not for use in paid content.** This is **not open source**. See [LICENSE.txt](LICENSE.txt).

The app comes **as-is, with no promises**, and I'm not responsible for how it's used or misused.

## Ideas and bugs

Got an idea or found a bug? Please open an **Issue** on this repo. I read them all.
