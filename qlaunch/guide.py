"""Plain-words setup guides shown inside the app."""

GOOGLE_GUIDE = """\
HOW TO TURN ON GOOGLE SYNC (free, about 10 minutes, one time)

You don't need this. Quick Launch works fully without Google. Sync just keeps a copy of your reminders, to-dos and notes in your own Google account, so you can see them on your phone and nothing is lost if this PC dies.

Why do I have to set this up myself?
I don't run a server and I don't want your data. So you make your own free "key" (called an OAuth client ID) in your own Google account, and Quick Launch talks straight to Google with it. Nothing goes through me. It costs nothing, and you never need to add a card or turn on billing. If Google ever asks for billing, stop: you don't need it.

1. Make a free Google Cloud project
   - Go to https://console.cloud.google.com and sign in with your Gmail.
   - At the top, click the project picker, then "New project". Name it "My Quick Launch". Click Create.
   - If it asks about a free trial or billing, skip it. You don't need either.

2. Turn on the APIs you want (only the ones you'll use)
   - In the search box at the top, search for each name below, open it, and click "Enable":
       Google Calendar API   (for reminders)
       Google Tasks API      (for to-dos)
       Google Drive API      (for notes and backups)

3. Set up the sign-in screen
   - Search for "Google Auth Platform" (also called "OAuth consent screen") and click "Get started".
   - App name: My Quick Launch. Support email: your Gmail. Audience: External. Contact email: your Gmail. Agree and Create.
   - Open "Audience" and under "Test users" add your own Gmail address.
     (While the app is in "Testing", Google asks you to sign in again about once a week. That's normal.
      You can avoid it by clicking "Publish app" on the Audience page; for your own personal use you don't need Google to review it. Google will then show a "Google hasn't verified this app" screen when you sign in: click Advanced, then "Go to My Quick Launch". It's your own app, so that's safe.)

4. Make the client ID
   - Open "Clients" and click "Create client".
   - Application type: Desktop app. Name: Quick Launch. Click Create.
   - Copy the Client ID (it ends with .apps.googleusercontent.com) and the Client secret.
     For desktop apps Google says the "secret" isn't really secret, but still keep it to yourself.

5. Back in Quick Launch
   - Settings > Google: paste the Client ID and Client secret and click Save.
   - Tick only the parts you want: Calendar, Tasks, Notes to Drive, Drive backup.
   - Click "Sign in with Google". Your browser opens. Pick your Gmail and allow ONLY what's listed.
   - Done. Click "Sync now", or let it sync by itself every 15 minutes.

What each switch can see
   - Calendar: makes ONE new calendar called "Quick Launch Reminders" and can only see events on calendars the app made. It can't see your other calendars.
   - Tasks: your Google Tasks lists. The app only uses its own list called "Quick Launch".
   - Notes to Drive / Drive backup: ONLY files and folders this app makes ("Quick Launch Notes" and "Quick Launch Backups"). It can't see anything else in your Drive.
   - Meds never sync. They stay on this PC.

Using a second PC?
   Use the same Client ID and secret there, so both PCs can see the same notes folder.

To stop
   Settings > Google > Sign out. You can also remove access any time at https://myaccount.google.com/permissions
   Your data on this PC stays. Anything already in Google stays there until you delete it.
"""

AI_GUIDE = """\
HOW TO TURN ON THE AI HELPER (free, about 2 minutes, optional)

The AI helper can summarize a note, tidy it up, help you write, and turn plain words like "remind me Friday 3pm to call mom" into a reminder that you check before it's saved.

1. Go to https://aistudio.google.com/apikey and sign in with your Gmail.
2. Click "Create API key". If it asks, let it make a new project. Don't add billing: the free tier is all you need.
3. Copy the key (it starts with AIza...).
4. In Quick Launch: Settings > AI helper: paste the key, click Save, and tick "Turn on the AI helper".

The free tier has daily limits. If you hit one, just try again later (it resets each day).
Your key is saved only on this PC, protected by Windows. To remove it, click "Remove key".
"""
