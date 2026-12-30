# Installation

## 1. Check Windows and Python

SWARM needs Windows 10 or 11 because it encrypts keys with Windows and runs tests
with PowerShell. It needs Python 3.11 or newer and nothing else.

```powershell
py --version
```

If Python is missing, install it from [python.org](https://www.python.org/downloads/).

## 2. Get SWARM

Download [SWARM.zip](https://swarm-workforce.vercel.app/download/SWARM.zip), right-click it and
choose **Extract All**. Pick a folder you own, such as `C:\Projects`. Avoid `Program Files`, where Windows blocks writing.

## 3. Start it

Double-click **Start SWARM** in the SWARM folder. It is the only file you need to open. If Windows shows a warning for a downloaded file,
choose **More info**, then **Run anyway**, if you trust where the file came from.

Your browser opens with a link that unlocks SWARM. Keep the black window open.
Press Ctrl+C there to stop. SWARM adds nothing to Windows startup.

If the window says that something is missing, it also says what to do. When port 8780 is
in use, for example by another SWARM, the next free one is taken.

To use an option, start it in PowerShell, in the SWARM folder:

```powershell
& ".\Start SWARM.cmd" -Port 8790
```

| Option | Effect |
| --- | --- |
| `-Port 8790` | Use another port |
| `-NoBrowser` | Print the link without opening it |

## 4. Connect a free account

Open **AI accounts** and choose **Add an account**. One is enough to start. Two or
more let a mission continue when one runs out. [Configuration](CONFIGURATION.md)
explains each provider. Press **Test** after saving.

## 5. Run a first mission

1. Open **Projects**, type a name and press **Create**.
2. Press **New mission**, pick an example or describe a goal, then press **Start mission**.
3. Watch the plan, the specialists and the checks in the mission that opens.
4. When it says **Done**, open **Outputs** to see the files, or press **Show in folder** in the chat.

## Update or remove

To update, stop SWARM, replace the source files and start it again. Your projects,
history and accounts are in `.auto-swarm`, which updates do not touch.

To remove SWARM, first copy any projects you want from `.auto-swarm\workspaces`,
then delete the SWARM folder. Revoke your keys on each provider's website, because
deleting a file does not cancel a key.

## Moving to a newer version

After its setup, SWARM looks for a new version once a day and tells you in the sidebar. Open **Settings**,
read what is new under **Updates**, and press **Update**. SWARM downloads it from its
website, compares it with the published SHA-256, tries whether it starts on this PC, and
opens again. If anything goes wrong, the version before stays. **Check for updates** looks
at once, and a switch there turns the daily look off.

You can also do it by hand, for example from a copy without **Updates** in Settings. Your
accounts, chats and projects lie in the SWARM folder, and a ZIP never holds any of them:

1. Close SWARM's black window.
2. Make a copy of the SWARM folder, so you can go back.
3. Extract the new ZIP to the place that holds the SWARM folder, and choose **Replace the
   files in the destination**.
4. Double-click **Start SWARM**. The version is under **Settings**.

Your keys work only in your own Windows account, so they do not move to another PC. All
versions are on the [releases page](https://swarm-workforce.vercel.app/releases.html).
