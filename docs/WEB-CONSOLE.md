# SWARM web console

Start the local console with `py scripts/swarm.py dashboard` and open the
loopback URL printed by the command. Stop it with Ctrl+C. The console is a
read-only view of the existing Python engine and SQLite ledger.

## Components

`scripts/swarm_core/dashboard.py` serves the HTML, CSS and JavaScript assets.
`GET /api/snapshot` supplies current task summaries, provider observations,
quota windows, routing eligibility, resources, Qwen history and handoff metadata.
`GET /api/handoffs/ID` returns the stored handoff body for one ledger entry.
The browser never opens the database directly. The snapshot includes a schema
version and preserves unknown values when evidence is unavailable.

The console uses hash navigation and responsive CSS without a frontend build
step. Task search and state filters operate on the loaded snapshot. Task cards
open recorded evidence, and handoff cards retrieve the selected revision on
demand. Provider cards distinguish requested and observed model names. Qwen
holdouts remain evaluation-only. The page refreshes local observations every
60 seconds and reports refresh failures.

## Boundaries and limitations

The console does not approve or execute assignments. Current authentication,
lead identity and unobserved quota remain unknown. The owner still uses the
existing interactive workflow for approvals. Remote controls, device/session
management, emergency stop and editable settings remain unavailable pending
separately scoped work and review. The current handoff list is limited to the
latest 100 entries. No public hosting or remote access is provided.

The JavaScript interaction tests use a simulated DOM. Revision 26 also checked
navigation in a real local browser and inspected a 390-pixel viewport. Broader
browser and assistive-technology coverage remains outstanding.

## Revision 26 refresh behavior

The client checks snapshot schema version 1 and reports fetch failures,
unsupported versions and panel rendering errors separately. A failed panel
does not prevent other panels from rendering. Both morning and Opus holdout
reports appear in the Qwen view. Detail deep links, focus restoration and
structured provider cards remain proposed improvements.

## Revision 27 navigation

Hash routes support section URLs and task, provider, specialist role, Qwen
holdout and handoff detail IDs. Invalid or absent records display a status
message. Browser history updates views. Detail headings receive focus and the
prior link receives focus when navigating back. A skip link, section labels
and visible keyboard focus are provided. Snapshot refreshes and handoff reads
are coalesced. The dashboard remains read-only. See NIGHT-SHIFT-27.md for
browser evidence and limits.
