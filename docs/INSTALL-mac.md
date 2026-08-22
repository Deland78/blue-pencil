# Blue Pencil — Standalone Install on macOS

Run Blue Pencil entirely on your own Mac. The **only** thing that leaves your
computer is the call to the Anthropic API (that's the AI itself). Everything
else — the app, your stories, the database — runs locally.

You'll use the Terminal for a few one-time commands. Total setup is ~15 minutes.

---

## What you need

| Thing | Why | How you get it (below) |
|---|---|---|
| Homebrew | macOS package manager | one command |
| Python 3.11+ | backend | `brew install` |
| Node.js 20+ | frontend | `brew install` |
| MongoDB Community | stores your stories, locally | `brew install` |
| An Anthropic API key | the AI | your own key from [console.anthropic.com](https://console.anthropic.com) |

No Docker. No accounts except an Anthropic account for the API key.

---

## 1. Install Homebrew (skip if you have it)

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```
Follow the on-screen note about adding Homebrew to your PATH, then restart Terminal.

## 2. Install Python, Node, and MongoDB

```bash
brew install python@3.11 node
brew tap mongodb/brew
brew install mongodb-community
```

## 3. Start MongoDB (and keep it running across reboots)

```bash
brew services start mongodb-community
```
Check it's up:
```bash
brew services list        # mongodb-community should say "started"
```

## 4. Get the code and run setup

```bash
git clone https://github.com/Deland78/blue-pencil.git
cd blue-pencil
bash setup.sh
```
`setup.sh` creates a Python virtual environment, installs the backend and
frontend dependencies, and creates `backend/.env` from the template.

## 5. Add your API key

Open `backend/.env` in any editor and set your Anthropic API key:
```
ANTHROPIC_API_KEY=sk-ant-...your-key...
```
Leave `MONGO_URI=mongodb://localhost:27017` and `LOCAL_MODE=True` as they are.

## 6. Start the app

```bash
bash start-servers.sh
```
Then open **http://127.0.0.1:5173** in your browser. The first time, the library
is empty — click to create your first story.

To stop: press `Ctrl+C` in the Terminal running the servers.

---

## Troubleshooting

- **"backend/.env not found"** — run `bash setup.sh` first.
- **Warning about placeholder `ANTHROPIC_API_KEY`** — you haven't set the real key in `backend/.env` yet (step 5).
- **Backend won't start / can't connect to the database** — MongoDB isn't running. Run `brew services start mongodb-community` (step 3).
- **"port already in use" (8000 or 5173)** — something else is using the port. Find and stop it: `lsof -i :8000` (or `:5173`), then `kill <PID>`.
- **`python3` is too old** — `brew install python@3.11` and open a new Terminal so it's on your PATH.
- **`npm`/`node` not found** — `brew install node`, then reopen Terminal.

## Where your data lives

Your stories live in the local MongoDB database `ghost_writer_db` on your Mac.
Nothing is uploaded anywhere. To move a single story between machines, use the
in-app **Export / Import story** (a `.gwstory` file).
