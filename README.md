# Ronthon

An agent that runs on your computer. It finds online hackathons, reads their rules, builds an entry (working prototype, slide deck, narrated demo video, write-up), submits it, and watches your Gmail. It mails you when you are selected.

## Start

1. Install [Python](https://www.python.org/downloads/) 3.11 to 3.13 (on Windows, tick "Add python.exe to PATH") and [Google Chrome](https://www.google.com/chrome/).
2. Download this repository and unzip it.
3. Windows: double-click `start.bat`. Mac or Linux: run `./start.sh`. The first start installs everything.
4. The dashboard opens at http://127.0.0.1:7717. Fill in **Setup** once. After that the agent works by itself while the computer is on.

To start it automatically with the computer, run this in the folder (Windows):

```bash
.venv\Scripts\python -m ronthon autostart
```

Mac or Linux:

```bash
.venv/bin/python -m ronthon autostart
```

## What setup asks for

| Item | Why |
|---|---|
| Sign in to Devpost, Unstop, Devfolio, YouTube | Entries are sent from your own accounts. You type the passwords in a normal Chrome window; the agent never sees them. |
| Your details | Forms are filled only with what you wrote here. |
| Claude sign-in | Does the thinking, through your own Claude plan (Pro or higher). No API key. The start file installs Claude Code if needed and opens the sign-in. |
| GitHub token (`public_repo`) | Publishes each project and its live demo. |
| Gmail app password | Reads results, sends you the good news. |

## What it will not do

- Enter events that charge a fee, need you in person, ban AI-made or automated work, or take the rights to the project.
- Make things up. Write-ups are checked against the code, and form entries against your details. Entries say an AI agent made them.
- Get around CAPTCHAs, type passwords or codes, or pay for anything. Such entries wait under **Needs you**, without a mail.
- Send an entry twice. If the result of a send is unclear, it asks you to look.

It mails you in one other case: when Claude is signed out, because then nothing runs at all.

## Limits

- **It uses your Claude plan's own limits**, the same ones your chats use. It starts nothing new above 70% (change this in Setup), waits for the reset, and continues where it stopped. On a small plan an entry can take several limit windows. The sign-in is for your personal use: do not run it for other people.
- Prototypes are self-contained browser apps. Events that require a server, a sponsor's cloud, hardware or a native mobile app are skipped.
- **Devpost and YouTube are on.** Devpost's terms forbid automated software on the site, and YouTube restricts it, so those accounts could be closed. You can switch them off in Setup. With YouTube off, videos are hosted on your GitHub page, and events that accept only YouTube links wait under **Needs you**.
- Other sites and events can have such rules too. The agent skips events whose own rules forbid it, but you are responsible for your accounts.
- Untick "Submit without asking me" in Setup to approve every entry before it goes out.

## Where things are kept

Everything (settings, keys, sign-ins, entries) is in the `.ronthon` folder in your home folder. Keep it private. Delete it to start fresh.

## For developers

```bash
pip install -r requirements.txt pytest && python -m pytest
```

The tests run a full journey in a real browser against a local hackathon site. Claude, the voice and GitHub are replaced by stand-ins.

| File | Job |
|---|---|
| `runner.py` | The loop, retries, weekly limit |
| `llm.py` | Talks to Claude Code, plan limits |
| `discover.py`, `reader.py` | Finding events, reading rules, deciding |
| `builder.py`, `deck.py`, `video.py` | Prototype, deck, video, fact check |
| `publish.py`, `submit.py` | GitHub, form filling and its safety checks |
| `inbox.py` | Results by mail |
| `web.py` | Dashboard |
