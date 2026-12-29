# Security

## Report a problem

Please report a weakness privately, not in a public issue. On GitHub, open **Security** and choose
**Report a vulnerability**. If that button is missing, open an issue that only asks for a private way to
write, without any detail. Leave keys, private logs and private files out of a report.

Fixes go into a new version. Only the newest version is supported.

## What to know

SWARM runs on your own PC as your Windows user, and it is not a sandbox. Tests and generated code run with
your rights. SWARM listens on `127.0.0.1` only, encrypts keys and sign-ins for your Windows account, and asks
before it changes something in a connected app. The [security guide](docs/SECURITY.md) lists what is
protected and what is not.

The older command line workflow asks you to approve each exact assignment. Its optional relay is off by
default. Read [remote setup](docs/REMOTE.md) before you turn it on, and never open SWARM's own address to
a network.
