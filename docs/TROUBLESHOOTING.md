# Troubleshooting

## This window is locked

Open the link in the PowerShell window where SWARM runs. Each link works once, and a
new one is printed after use. A restart locks every browser again.

## SWARM stopped responding

Its black window was closed or SWARM stopped. Double-click **Start SWARM** again. Open **Missions**, choose the interrupted mission and press **Resume**.

## Windows says a file is not digitally signed

You opened a file that ends in `.ps1`, and Windows blocks those in a download. Open
**Start SWARM** in the SWARM folder instead. Copies from before 29 December 2026 have two
files with almost the same name there: choose the one without the hyphen.

## The port is in use

**Start SWARM** takes the next free port by itself. If it says that SWARM is already open
from this folder, look for its window. To choose a port yourself:

```powershell
& ".\Start SWARM.cmd" -Port 8790
```

## A mission is blocked

The reason is on the mission's **Summary**, with the details under **Checks**. The usual ones are:

| Reason | What to do |
| --- | --- |
| No usable answer, with provider failures | Free limits are used up. Wait, or connect another account, then press **Resume** |
| No free model is available | The same. Check **AI accounts** for errors |
| Stopped after 45 model requests | Press **Resume** for another 45 |
| Repairs keep failing | Open the failed check, then resume and tell the team what you see |

Finished tasks are kept. Resume does not repeat them.

## No models appear

Press **Test** on the account, then **Find free models** on **Models**. For FreeLLMAPI,
check that its app is running and the address is right.

## An account fails with 401 or 403

The key is wrong or revoked. Use **Replace key**. If the key is in an environment
variable, change it there and restart SWARM, because a running program keeps the old one.

## A preview is empty or says it failed to fetch

Pages in **Outputs** open without a server, and **Preview** lists the pages of your
project. If the app needs a server, start it in the terminal, then enter its address
on **Preview**. SWARM says when nothing answers there.

## Something else is wrong

Open **Settings**, then **Backup and report**, and press **Show the report**. It holds
no keys, messages or files. Nothing is sent: copy it and paste it where you ask for help.

## Muse is offline

Start it under **AI accounts**, **This PC**. If the button is off, the reason is beside it.
Muse needs a downloaded model, 14 GiB of free memory and 6 GiB on the graphics card.
Missions do not need Muse.
