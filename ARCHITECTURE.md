# Architecture

This document defines the accepted architecture, including the implemented
package-scan, package-review, and package-update runtime. Product intent is
defined in
[PRODUCT.md](PRODUCT.md), current work in [STATUS.md](STATUS.md), and fork
provenance in [UPSTREAM.md](UPSTREAM.md).

## Accepted architecture today

### Post-update service check before snapshot deletion (2026.9.1.26)

On 2026-12-26, before runtime implementation, the owner accepted a service
check inside Package Update that decides whether the safety snapshot may be
deleted. The demonstrated need: an update of LXC 113 (`suricata` 8.0.8 ->
8.0.9) passed dpkg sanity and `/bin/true` liveness, its snapshot was deleted
seconds later, and Suricata was left in a restart loop that
`systemctl --failed` did not list. Neither upstream nor the PVE API exposes
guest service state, so this needs the existing typed helper boundary.

Accepted scope:

- One new read-only typed helper operation, `check_services` (helper v6,
  protocol v1 unchanged). It runs one fixed `systemctl show` for loaded
  `*.service` units and returns only bounded unit names, states, and restart
  counters. No caller-controlled command, unit name, or argument exists.
- Update reads services three times: after the exact-plan gate and before the
  snapshot, directly after liveness, and again 60 seconds later. A service
  counts as working before the update when systemd reports it active.
- A service that worked before is broken when, at the last read, it is stopped
  or absent, failed, still starting, or restarting by itself: in `auto-restart`,
  or with a restart counter that grew between the two later reads. A counter
  that dropped between them was reset in between, so a value above zero also
  counts as an automatic restart; a drop to zero does not. Services that did not
  work before the update, and services that are new, are not judged.
- When every previously working service still works, the snapshot is deleted
  exactly as before. Otherwise Update ends `FAILED` with outcome
  `services_failed`, the snapshot is retained, and the notification names the
  services and explains how to restore the snapshot and what a restore loses.
- When services cannot be read after the update, the outcome is
  `service_check_failed` and the snapshot is retained. When they cannot be read
  before the update, it stops before the snapshot and before any mutation.
- There is no automatic rollback: restoring discards data written after the
  snapshot, so it stays the operator's explicit action.
- An older helper is handled by the existing mechanism: the Repairs issue shows
  the release-pinned bootstrap command, and an Update attempt stops with
  `helper_outdated` before the snapshot and any mutation. Other operations
  supported by that helper keep working.

The one-shot `skip_snapshot=True` Update runs the same check; it has no
snapshot to retain, so it only reports the result. Autoremove is explicitly out
of scope and keeps its current path. LXC Health is unchanged: it still performs
no service checks and never affects snapshot deletion. This adds no monitoring,
scheduler, persistence, rollback, or application-specific probe.

### Checkpoint A: explicit one-shot Package Update without a snapshot

On 2026-10-04, before runtime implementation, the owner accepted execution
plan A/B/C/D and authorized **Checkpoint A only**, based on main after PR #25
and release line `2026.9.1.20`. This decision adds `skip_snapshot: bool = False`
to the existing `hubinet_ops.easy_update` -> `async_start_easy_update()` ->
`PackageManager.async_start_update()` -> existing Update execution path.
It is an explicit choice for one Update attempt, never a saved mode or a
fallback after snapshot failure.

The default/native path remains snapshot-required: missing `VM.Snapshot`,
snapshot failure, or unconfirmed creation prevents package mutation. Native
Package Update explicitly passes `skip_snapshot=False`; its availability
continues to require snapshot permission. The button may exist without that
permission, so button existence no longer proves it. Its bounded
`snapshot_permission` attribute supplies that fact to normal Easy Update
eligibility.

Only `skip_snapshot=True` omits the snapshot permission gate, native listing,
retained-snapshot warning, name generation, creation/confirmation, and cleanup.
It rejoins the same mutation path. Current successful non-empty Scan, expected
scan attempt, token/review truth, fresh exact-plan equality, running LXC,
current coordinator truth, CONTROL authorization, Scan/Restore/Update/
Autoremove/Health exclusion, mutation/dpkg/liveness, Health hand-off,
invalidation, and fail-closed execution remain mandatory.

`PackageUpdateRecord.snapshot_skipped` reports the choice on that attempt.
Sensors and notifications must not imply a created/deleted snapshot when it
was skipped, or classify a pre-mutation failure/cancellation as snapshot failure
when no snapshot work failed. Autoremove remains snapshot-required and never
inherits this flag, including the existing opt-in Easy Update continuation.
There is no frontend "without snapshot" button in A. Checkpoints B/C/D,
version changes, and PR creation were outside the original A checkpoint;
the subsequent stage/B authorization is recorded below. Changes to PR #25's
Lovelace Resources mechanism remain outside the stage. The pre-runtime acceptance
checkpoint is commit `1988eaa`; A is implemented in the existing modules.
Permission is a native button capability attribute, available even while
approval makes that button unavailable. Failure/cancellation before any
snapshot work is `PLAN_FAILED`; after mutation starts, an interrupted or
unexpected result remains `MUTATION_UNCERTAIN`. Normal snapshot-work failures
remain `SNAPSHOT_FAILED`, with the existing retention/uncertainty facts.

### Checkpoint B: native Snapshot Create running

On 2026-10-04 the owner explicitly authorized Checkpoint B on the existing
A/B/C/D feature branch and Draft PR. The whole stage now targets development
release `2026.9.1.21`; this supersedes A's earlier task-local prohibition on a
version bump and PR creation. A stays implemented; C/D are not started.
PR #25's Lovelace Resources mechanism remains unchanged.

`start_snapshot_create_observation()` returns the exact config-entry-tracked
background task it already creates. The existing native Create button owns
that handle and derives `snapshot_create_running` solely from a non-null task
that is not done. It publishes the transient fact on that same button after
launch and from a done callback on that same task. No lifecycle enum, state
machine, second observer, poller, timer, persistence, new entity/coordinator,
or custom registry is introduced.

Create checks its own handle before another submission. Restore and Delete
resolve the existing Create entity by its stable entry/VMID unique ID through
HA's entity registry and button EntityComponent, then read that entity's
running property. Both check before acceptance and again after fresh native
snapshot validation, before mutation or LXC package-truth invalidation. The
check concerns only the same guest; native power behavior stays unchanged.

The task remains the existing `async_observe_task()` path with native POST,
returned UPID ownership, localized success/failure/uncertain notifications,
and confirmed-success-only refresh of the exact snapshot selector. Success,
failure, uncertainty, and cancellation all end running when that observation
task ends; uncertainty does not claim PVE success. Immediate completion, POST
failure, and observation-launch failure cannot leave a running fact stuck.

Full guest cards read the backend button fact, show a spinner and localized
"Creating..." / "Tworzenie...", and disable Create/Restore/Delete during
running. Reload/remount reconstructs it from entity state. Local service-call
`_busy` keeps its existing short request behavior and never owns PVE task
duration. C's skip button/responsive layout and D's mini width/RAM changes
are outside B. Existing transient ownership still ends on HA reload/restart;
no persistent task recovery or new PVE authority is added.

The pre-runtime acceptance checkpoint is `35a82ac`. B is implemented in the
existing button, orchestration, and guest-card modules. Running is a native
Create button capability attribute, retained even when coordinator failure
makes that entity unavailable. Restore/Delete read the live entity property,
not a potentially stale state projection; stable unique-ID resolution also
survives an entity rename. Their fresh-validation rejection publishes the
existing `NOT_STARTED` result and releases the ordinary LXC reservation without
invalidating package truth or submitting a mutation.

### Checkpoint C: full LXC skip action and responsive guest cards

On 2026-10-04, before runtime implementation, the owner explicitly authorized
Checkpoints C and D as one joint stage on the existing A/B/C/D branch and
Draft PR, still release line `2026.9.1.21`. A and B are owner-reviewed and stay
as implemented; this supersedes their statements that C/D are outside the
stage. PR #25's Lovelace Resources mechanism remains unchanged.

**One-shot Update without a snapshot, full LXC card only.** The full LXC card's
package row offers a second action beside the normal one when the shared Easy
Update view presents a current successful Scan with pending packages. It calls
the existing `hubinet_ops.easy_update` action with `skip_snapshot: true`,
`autoremove: false`, and the displayed `expected_scan_attempt`. The normal
Update action is unchanged: snapshot-required and gated by the native button's
`snapshot_permission` attribute. The skip action does not need that permission.
It is absent for VMs, both mini cards, and the standalone Easy Update card,
disabled while a card request is in flight or `snapshot_create_running` is
true, and never changes card configuration, the YOLO choice, or any setting.
There is no saved "always without snapshot" mode and no fallback from a failed
snapshot to skip. The backend stays the final authority and re-validates every
request exactly as Checkpoint A defines.

**Confirmation.** The skip action uses the existing arm/confirm mechanism: the
first tap arms, the second tap within the existing timeout submits. The armed
target is bound to the device, the action type, the displayed scan attempt,
and the displayed pending count. A changed device, scan attempt, pending
state, lost readiness, expiry, card disconnect/remount, or the submission
itself cancels it, so an arm for an older Scan can never run for a newer one.
No new confirmation framework, state machine, or store is added.

**Responsive layout inside the card.** All four guest cards keep every
control, chip, label, tile, select, and bar inside their own `ha-card` at
narrow widths through CSS only: the existing `container-type: inline-size`,
container queries, wrapping, `min-width: 0`, and `minmax(0, 1fr)` tracks, with
later actions moving to the next row. No `ResizeObserver`, resize listener, JS
width calculation, library, or `overflow: hidden` on the whole card is used.
Checkpoint B's semantics are preserved: the backend running fact drives the
spinner and blocks only Create/Restore/Delete; power controls stay independent.

The pre-runtime acceptance checkpoint is commit `e4d741d`; C is implemented in
the existing card and logic modules (`58cddce`). The shared Easy Update view
adds `skipSnapshot` only for a caller that passes `offerSkipSnapshot`, which
only the full LXC card does. It needs the package Update button, a parsable
displayed scan attempt, and the same "updates available" state as the normal
action. The armed target is
`JSON.stringify([device_id, "skip_snapshot", expected_scan_attempt, pending])`.
Every button of an action group keeps one fixed flex slot, so a longer armed
label wraps inside its own button and never moves a neighbour: arming skip
cannot put it under a tap aimed at the normal Update. A skip tap is also
refused while a card request is in flight, even from a not yet rebuilt button.

Real-browser validation found that the Home Assistant 2026.9.4 frontend no
longer ships `<ha-circular-progress>`, so B's Create spinner drew nothing there
while its label and blocking worked. B's markup and semantics are unchanged; a
CSS rule in the card draws the spinner on that element while it is undefined.

### Checkpoint D: mini width and optional VM guest memory

Accepted by the owner on 2026-10-04 together with Checkpoint C, before runtime
implementation.

**Mini grid default.** LXC mini, VM mini, and a saved legacy `compact` card
default to `{ columns: 9, min_columns: 6 }`. This is only the card's own
default: Home Assistant keeps applying a user's explicit `grid_options`, and no
dashboard is migrated or rewritten.

**Opt-in full QEMU listing.** The existing per-entry options flow gains one
boolean, `vm_guest_memory` (default off), alongside the unchanged automatic
Scan options and reload-on-save behavior; there is no per-VM setting. Off keeps
the lightweight `qemu.get()` without a `full` parameter. On requests
`qemu.get(full=1)`: still exactly one listing per online node per refresh under
the existing one-retry rule, never a request per VM and never
`/status/current`. No coordinator, poller, timer, interval, or cache is added.
The owner measured both listings at about 0.492 s on the owner node; that
evidence accepts the opt-in and does not make it the default.

**Memory semantics.** Off: host memory is the existing `mem` and guest memory
is unknown. On: host memory is `memhost`; guest memory is published only from
consistent balloon data of a running VM (positive `max_mem`, numeric finite
`total_mem` and `free_mem`, `0 <= free <= total`, and `mem == total - free`).
Incomplete, malformed, or contradictory balloon data makes guest memory
unknown, never a copied number. Failed guest validation does not make `mem` a
host value: `mem` is used as host memory only when the payload carries no
guest-override or full-memory evidence at all.

**Entities.** Two stable VM sensors, `vm_guest_memory` and
`vm_guest_memory_percentage`, are added through the existing `VM_SENSORS` and
exist regardless of the option (unknown when off or invalid). The existing
host memory sensors keep their unique IDs, history, and host meaning; guest
values are never written to them. Percentages divide by a positive `maxmem`;
telemetry is not clamped, so host memory may legitimately exceed 100%.

**Cards.** The existing RAM tile is extended, not duplicated: with guest data
the full VM card shows Guest and Host, each with percentage, amount, and a
thin bar; VM mini shows both percentages with two thin bars. Without guest
data only Host is shown as before. The tile's tap/history and its sparkline
stay the host sensor's; there is no guest sparkline, guest history, new tile,
or new dashboard section. A current amount derived from the host percentage
and maximum is presentation only and is never stored as telemetry.

The pre-runtime acceptance checkpoint is commit `e4d741d`; D is implemented in
`364719f` (backend) and `58cddce` (cards). `CONF_VM_GUEST_MEMORY` lives in
`const.py`; the coordinator reads the entry option once at construction and
`OptionsFlowWithReload` rebuilds it on save. `ProxmoxVMSensorEntityDescription`
gains an optional `full_value_fn` that replaces `value_fn` only while the
option is on, so with the option off every existing reader, including the raw
`mem` host values, runs unchanged. The pure readers live in the fork-owned
`vm_memory.py`.

A usable number is a JSON number: finite, non-negative, and not a boolean;
numeric text counts as malformed. Guest-override evidence is a `freemem` key, a
`ballooninfo` carrying `total_mem` or `free_mem`, or a `ballooninfo` that is
not an object. A present but unusable `memhost` is unknown rather than replaced
by `mem`, and a `freemem` that contradicts `free_mem` fails guest validation.
Accepted consequence: on a PVE that reports no `memhost`, turning the option on
leaves host memory unknown for VMs whose `mem` may be guest-side; turning it
off restores the previous value.

`vm_guest_memory_percentage` is enabled by default and `vm_guest_memory`
(bytes) is disabled by default, like the existing host bytes sensor. In the VM
cards the used amount comes from the bytes sensor when it is enabled and is
otherwise computed for display from the unrounded percentage state and the
maximum sensor. LXC tiles are unchanged.

### A/B/C/D final-review fix set

On 2026-10-04, after the owner's live validation of prerelease
`2026.9.1.21rc1` (review HEAD `0ec4ea9`) and a final deep review that found no
P1/P2 issue, the owner accepted this small fix set before the final review. It
adds no feature, changes no frontend file, and keeps release line
`2026.9.1.21`.

**F1: no stale running fact after unload.** A config-entry unload removes the
Create entity before the entry's observation task is cancelled. A removed
entity no longer writes state, so the task's done callback cannot publish
completion, and Home Assistant restores the entity from its stored
capabilities with `snapshot_create_running` still true. The existing Create
entity therefore clears that stored transient fact in its own removal hook,
before Home Assistant writes the restored state. Task ownership, the observer,
and the success, failure, uncertainty, and cancellation flow are unchanged; no
store, registry, or state machine is added. A newly set up entity starts with
the fact false.

**F2: backend guard for skip during Create.** The full LXC card already
disables the Update without a snapshot while `snapshot_create_running` is
true, but a stale frontend, another client, or a direct action call could still
start the package mutation. For `skip_snapshot=True` only, the Easy Update
action now asks Checkpoint B's existing live-entity truth for the same guest
before `confirm_review()` and rejects while its Create is running: nothing is
confirmed, the scan token is not consumed, no Update starts, and no package or
snapshot operation happens. Another guest's Create does not block, and the same
valid request is accepted once Create has finished. No lock, manager, or
registry is added, and the normal snapshot-required Update is not redesigned.

**F3: accepted residual.** Between the start of the native Create POST and
the moment its UPID and observation task handle exist, no running fact is
published yet, so Restore, Delete, or the F2 guard cannot see that Create. The
deep review confirmed that the second Restore/Delete check after fresh
validation works, that nothing can interleave between that check and the
native mutation, that the window exists only before the handle is created,
that the native PVE lock decides such a conflict, and that no destructive
effect was shown. The owner accepted this limit; no submission state, global
lock, or further lifecycle is added for it.

The pre-runtime documentation checkpoint is commit `152dc4b`; F1 is
implemented in `31cf829` and F2 in `02aca84`. F1 uses the Create entity's
`async_will_remove_from_hass`. Once Home Assistant marks an entity removed it
ignores that entity's state writes, and it builds the restored placeholder
state from the capabilities stored in the entity registry, so the hook sets
the stored `snapshot_create_running` capability to false through that
registry. F2 calls Checkpoint B's `snapshot_create_is_running()` and raises
the existing translated `snapshot_create_running` error. No frontend file
changed: the card modules are byte-identical to `2026.9.1.21rc1`.

### Native Lovelace card resources (2026.9.1.20)

On 2026-10-04, before implementation, the owner explicitly decided to replace
`frontend.add_extra_js_url` with Home Assistant's native Lovelace Resources
`module` delivery. This supersedes the index-HTML extra-module delivery and
the prohibition on writing Lovelace resource storage in the original Easy
Update card decision below. It changes card delivery only.

The integration still serves its shipped frontend directory through Home
Assistant's native static-path API. In native resource storage mode, setup
uses Home Assistant's resource collection to create or update one versioned,
relative module URL for the existing root card module. Existing entries for
that exact integration-served relative path are consolidated; other resources
and dashboard configuration are untouched. Home Assistant retrieves the
resource list and loads the module when Lovelace starts, after its frontend
and element registry are available. There is no extra-module registration,
custom loader, polling, retry, or new backend.

The manifest adds `lovelace` to the existing soft `after_dependencies` ordering.
Without the frontend, HTTP, or Lovelace, delivery is skipped and the integration
still operates. Registration errors are logged without disabling native PVE
or package functionality. The resource is global; the static directory is
served once per HA start and resource registration is idempotent at integration
and entry setup. It is not removed on a Proxmox entry unload. In YAML resource
mode, the operator uses the normal native resource declaration; the integration
does not rewrite YAML or add an in-memory resource overlay. A frontend reload
is required after installing or updating. The current readiness guard and
five card implementations are preserved.

The pre-implementation documentation checkpoint is commit `fa2dd32`.

The owner's 2026-10-04 P3 follow-up authorizes cleanup within the same draft
2026.9.1.20. HA's supported `async_remove_entry` hook runs after permanent
entry deletion. When no non-ignored Hubinet entry remains (disabled and
not-loaded hosts still count), it deletes only resources for the exact
integration-owned relative module path through the native storage collection.
It rechecks host presence after asynchronous collection loading and before
deletions. Unload/reload never invokes cleanup; entry setup restores the one
resource if a host is added again in the same HA runtime, without registering
the HTTP route twice. YAML resource declarations remain operator-owned. The P3
pre-implementation documentation checkpoint is commit `b1f0a42`.

This guarantee requires integration code to be available when the last entry
is removed. HACS 2.0.5's uninstall removes the files and refreshes the custom
component cache without calling HA's config-entry removal API. HA may skip
the remove callback when the integration is missing, so deleting files first
cannot guarantee cleanup. The supported uninstall order is to remove all
Hubinet entries in HA first, then remove the integration through HACS. If the
files were removed first, the operator removes the exact leftover resource
through HA's Resources UI. No HACS event listener or direct storage-file edit
is introduced.

### VM card, mini cards, and stat history (2026.9.1.17)

On 2026-10-03, before implementation, the owner accepted the mockup for these
frontend additions. They present and invoke existing entities only; there is no
backend, entity, or action change.

**Four guest cards from one implementation.** The card picker offers
`custom:hubinet-ops-lxc-card`, `custom:hubinet-ops-lxc-mini-card`,
`custom:hubinet-ops-vm-card`, and `custom:hubinet-ops-vm-mini-card` (plus the
unchanged Easy Update card). They share one element and one logic module with a
role table per guest kind; every card resolves entities by the configured
`device_id`, platform, and translation key (Restart by its `restart` device
class), never by names. The editor filters devices by integration and model
(`Container` or `VM`).

**VM card.** Status and uptime; CPU and RAM with 24-hour sparklines, disk and
network when those optional sensors are enabled; the native snapshot selector
with Create, Restore, and Delete; power with Start, Shut down (ACPI), Stop
(hard), and Restart, and under "More" Reset and Hibernate. There is no package
section: package updates exist only for LXC. Pause and Resume, and reading
`qmpstatus` to show a paused VM, are deferred to a later stage, because Proxmox
reports a paused VM as `running`.

**Confirmation.** Shut down, Stop, Restart, Reset, Hibernate, Restore, and
Delete need a second tap on the same target within four seconds, with the
existing confirmation semantics; Start and Create run on the first tap.

**Mini cards.** Status, CPU and RAM, and one action: on LXC mini the package
row's action (Update, Scan, or Details, from the shared Easy Update view); on VM
mini Start when stopped or Shut down (confirmed) when running. The previous
`compact` option of the LXC card leaves the editor; saved cards with
`compact: true` render as the LXC mini card.

**Stat history.** Tapping a CPU, RAM, disk, or network tile, or pressing Enter
or Space on it, opens Home Assistant's native more-info dialog for that sensor,
which shows its history. It is navigation only and never calls a service.

**Load order through 2026.9.1.19.** Home Assistant imports the card module in parallel with its own
app bundle, which can install a scoped custom-element registry polyfill that
replaces `window.customElements`; cards defined before it are invisible to
Home Assistant ("Custom element doesn't exist", endless spinner in the card
picker), depending on which download finishes first. The card module therefore
declares and defines nothing until `<home-assistant>` is defined. It uses the
native `whenDefined` promise, which the polyfill's native stand-in also resolves
when the registry is replaced during the wait. There is no timeout that permits
early registration. The initial 2026.9.1.18 fix had a 10-second fallback that
reintroduced the race when the app took longer to start; the 2026.9.1.19
correction removes that fallback. Version 2026.9.1.20 uses the native Lovelace
delivery described above and retains this readiness guard and all five types.

### Setup connection resilience (2026.9.1.16)

On 2026-10-03 the owner decided this divergence from upstream `proxmoxve`.
Upstream maps a `requests` `ConnectionError` during entry setup (the
`access/permissions` and `nodes` probe in `_init_proxmox`) to
`ConfigEntryError`, a permanent setup error: one dropped connection, for
example during a `pveproxy` restart or a short network outage, leaves the
entry failed until a manual reload. Saving the automatic Scan options reloads
the entry, which makes that easy to hit.

A setup-time `ConnectionError` is therefore mapped to `UpdateFailed` with the
existing `cannot_connect` translation, exactly as the refresh already does, so
Home Assistant keeps the entry in `SETUP_RETRY` and retries setup itself.

TLS errors arrive as `requests` `SSLError`, a `ConnectionError` subclass
handled first. An abrupt TLS EOF during setup (the peer closes the socket
mid-handshake) is a transient connection loss and is retried the same way: it is
recognized only by an `ssl.SSLEOFError` object in the exception chain
(`requests` `SSLError` -> urllib3 `MaxRetryError` -> urllib3 `SSLError` ->
`ssl.SSLEOFError`, linked through `__cause__`/`__context__` and
`args`/`.reason`), never by message text. Certificate verification
(`ssl.SSLCertVerificationError`) and every other TLS error remain a permanent
`ConfigEntryError`, because they need the user. `ConnectTimeout` already
retries. Authentication, permission, and node 4xx outcomes are unchanged. No
retry loop, delay, cache, or state is added; Home Assistant's own setup retry is
the only retry.

### Automatic Scan option and LXC card (2026.9.1.15)

On 2026-10-03, before implementation, the owner accepted two additions.

**Automatic Scan as an integration option.** Each config entry (Proxmox host)
gets an options flow with "automatic Scan" on/off (default off) and one daily
time. When on, the entry registers one Home Assistant `async_track_time_change`
callback at that local time; it is removed on entry unload, and changing the
options reloads the entry. The callback requests the same per-entry Scan that
Scan All performs, through the existing `PackageManager.async_start_scan` with
its validation, concurrency, and stopped/busy isolation. This is the only
accepted scheduler: a native HA time trigger with no queue, persistence, retry,
catch-up after downtime, or state beyond the entry options. It explicitly
supersedes the earlier "no Python scheduling" statements for this daily Scan
only; Update and Autoremove are never scheduled. With the option in place the
Scan automation blueprint and its provisioning are removed.

**Hubinet-Ops LXC card.** A second card, `custom:hubinet-ops-lxc-card`, ships in
its own module that the delivered card module imports with the same release
query, so no extra resource is needed. It is configured by one LXC Container
device, the YOLO choice, an optional name, and `compact`. It presents existing facts only: container status and uptime,
CPU and RAM with 24-hour sparklines read from Home Assistant history, disk and
network when those optional sensors are enabled, the Easy Update package state,
Health and unused packages, the native snapshot selector, and power controls. It
invokes existing entities and actions only: Easy Update, Scan, snapshot Create,
selecting a snapshot then pressing the existing Restore or Delete button, and
Start, Stop, Restart. Stop, Restart, Restore, and Delete require a second tap
within four seconds; nothing acts on render. Entities are resolved by
`device_id`, platform, and translation key (Restart by its `restart` device
class), never by names. Shutdown for LXC is out of scope.

### Cleanup and refresh resilience (2026.9.1.15)

On 2026-10-03, before implementation, the owner decided the following. Nothing
has been released to other users, so backward compatibility for the removed
artifacts is not required.

- **One-click Update script blueprint removed.** The Easy Update card is the
  only Easy path. The blueprint source, its provisioning, the Mushroom example,
  and their documentation are removed. The integration never deletes files in
  the user's configuration; old copies are the user's own business.
- **Card shows missing data honestly.** The Easy Update card distinguishes a
  stopped LXC (native container status `stopped`/`suspended`) from missing
  current Proxmox data (entities unavailable because the latest refresh failed)
  and shows the latter as "no current data from Proxmox", never as "LXC is not
  running".
- **Refresh resilience (owner-approved divergence from upstream `proxmoxve`).**
  A live Restore made one refresh take 22 s and an earlier one fail with an
  HTTP error, which upstream reports as `no_nodes_found` and which makes every
  entity of the host unavailable until the next poll. The coordinator therefore
  retries one failed read once after a short delay when the failure is a
  server-side error (HTTP 5xx) or a read timeout; never for 4xx. When the node's
  storage or backup read still fails, that node keeps its previous storage and
  backup values for this refresh instead of failing the whole host; those are
  informational and dropping them would delete storage devices. When the node
  list, VM list, or LXC list still fails, the refresh fails as before, because
  presenting old guest lists as current would violate current-truth rules; the
  error now names the failed request and the Proxmox status instead of "no
  active nodes". No cache, queue, background retry, or new state is added.
- **Package-review actions removed (owner decision after review).** The
  response-only actions `hubinet_ops.get_package_plan` and
  `hubinet_ops.confirm_package_review` existed only for the removed script
  blueprint. They, their service definitions, translations, icons, and the
  `PackageReviewEntityFeature` bit are removed. The scan token, Review/Approve
  buttons, and `easy_update` (which confirms its own exact plan in Python) are
  unchanged. The Easy Update card picker now lists Container devices that have
  the package Update button, whose native device class is `update`
  (`ButtonDeviceClass.UPDATE`, used by no other Hubinet-Ops entity); Easy
  Update needs snapshot permission by default. Checkpoint A supersedes the
  former button-existence permission assumption: the picker and default device
  use the button for package capability, while the normal Easy Update action
  additionally requires its explicit `snapshot_permission=True` attribute.
  Without it the card shows the count and opens details. The public
  actions are `easy_update` and `scan_all_packages`.
- **LXC card confirmation is bound to its target.** An armed tap records the
  action, its exact target (this LXC's button; for Restore and Delete also the
  backend's `selected_snapshot` identity), and its 4 s deadline. A second tap
  runs only if all three still match; disconnecting the card, choosing another
  snapshot, expiry, or any change of target cancels it. The card reads the
  selection only from `selected_snapshot`, never from the select's state.

### Easy Update card and action (Variant C, 2026.9.1.14)

On 2026-10-03, before implementation, the owner explicitly accepted Variant C:
a native Hubinet-Ops dashboard card that a user finds through **Dashboard ->
Add card -> search "Hubinet"**, configures by choosing one LXC device and an
optional YOLO Autoremove switch, and saves. Manual mapping of five entities is
no longer the primary Easy Update path. This decision explicitly supersedes, for
this card and action only, the earlier "no custom frontend", "no custom card or
panel", and "no custom target resolver" statements recorded below in the package
review and package update sections. Every other rejection in those sections
still stands.

**Action.** One fork-owned domain action, `hubinet_ops.easy_update`, registered
once in `async_setup` beside Scan All, takes `device_id` (required), `autoremove`
(default false), an optional `expected_scan_attempt`, and, since Checkpoint A,
`skip_snapshot` (default false, scoped to one Update). Its target identity is
the Home Assistant `device_id` of one Hubinet-Ops Container device. Resolution is
exact and read-only: device registry entry -> a loaded `hubinet_ops` config entry
among its config entries -> that entry's existing coordinator `package_node` data
-> the one current container whose existing device identifier
`(hubinet_ops, f"{entry_id}_container_{vmid}")` is on the device. QEMU, node,
storage, other-integration, other-node, unloaded-entry, and unconfigured-transport
targets are rejected. No names, entity IDs, prefixes, or substrings are used, and
no inventory or mapping is stored. This narrow resolver is the only custom target
resolution accepted; the package-review actions keep native entity targeting.

In one synchronous event-loop callback, with no `await` between the steps, the
action requires the current successful non-empty `PackageScanRecord`; when
`expected_scan_attempt` is given it must equal that record's existing
`last_attempt`, so a click authorizes only the scan observation it displayed.
It then calls the existing `PackageManager.confirm_review()` with the record's
own token and the existing `async_start_update()`. Cheap read-only prechecks of
running state, `VM.Snapshot` permission unless explicitly skipped, Restore
reservation, and same-target
running work avoid leaving review state behind on predictable rejections; the
manager remains authoritative for every check. Accepted work runs as the
existing background Update, so the action returns immediately after acceptance
and its errors are translated user-facing exceptions.

**YOLO continuation.** Only when `autoremove` is true, the action starts one
bounded, ephemeral, config-entry-tracked continuation bound to the exact Update
attempt it just started. It keeps the 2026.9.1.12 blueprint semantics exactly:

- it waits while that same Update attempt is running, then requires that same
  attempt (unchanged `last_attempt`) to have finished `SUCCESS`;
- it waits until Health for that LXC is no longer `running`; the Health result
  (`healthy`, `degraded`, `failed`, or unknown) is not a new gate, and Health
  never changes mutation truth;
- it requires fresh positive cleanup evidence (`observed_at` not earlier than the
  Update attempt, non-empty candidates) plus the existing Autoremove conditions
  (running guest, `VM.Snapshot`, no Restore reservation, no running Scan, Update,
  Autoremove, or Health), then calls the existing `async_start_autoremove()` once.

It is woken through the existing coordinator listener that the manager already
notifies, shares the blueprint's one-hour observation bound, stops on any failed,
uncertain, changed, or stale fact, never retries, and is cancelled by entry
unload. A failed or uncertain Update, timeout, Home Assistant restart, or reload
never starts Autoremove. The continuation adds no record, status, persistence,
queue, scheduler, worker, or manager state; it is the Python equivalent of the
blueprint's `wait_template`, not a second lifecycle.

**Original frontend delivery (2026.9.1.14–19).** The card is one dependency-free ES module (plus a pure
logic module) shipped inside `custom_components/hubinet_ops/frontend/`, so HACS
installs it with the integration. `async_setup` serves that directory through
`hass.http.async_register_static_paths` with cache headers and registers the
card module through `frontend.add_extra_js_url` with a `?v=<integration version>`
query, so no manual dashboard resource is needed in storage or YAML dashboards.
Lovelace resource storage is not written. Delivery failure is logged and never
disables native or package functionality. The manifest lists `frontend` and
`http` as `after_dependencies`: both are Home Assistant stage-0 default
integrations, so they are already loaded, and delivery is skipped when they are
not. A browser refresh is needed after install or update
because the frontend imports extra modules at page load.

**Card.** `custom:hubinet-ops-easy-update-card` registers in `window.customCards`
(name "Hubinet-Ops Easy Update") and uses the built-in `getConfigForm` editor: a
device selector filtered to `integration: hubinet_ops`, `model: Container`, and
devices with a package-review-capable sensor, plus the `autoremove` switch and an
optional name. The card stores only `device_id`. At runtime it finds display
entities through the frontend entity registry by `device_id`, platform
`hubinet_ops`, and fixed translation key, so entity renames do not matter. It
only presents existing backend facts (pending count, `scan_status`,
`last_attempt`, `security_updates`, update status and outcome, unused count,
Health, container status) and invokes existing actions: Easy Update, the existing
Scan button, or opening the device. It never calculates plans, security, or
mutation truth, never acts on render, and the user click remains the
authorization event.

The One-click Update script blueprint was kept here as an advanced
alternative; the 2026.9.1.15 owner decision above removed it. The Scan
blueprint and Scan All are unchanged. New LXCs become selectable automatically
through normal discovery; dashboards are never edited by the integration.

Accepted residuals: one browser refresh after install or update; the
package-capable device filter is client-side and degrades to all Hubinet LXCs
with backend rejection; a reused VMID can restore the same `device_id` and the
card then shows the new LXC with fresh state; a start rejected after
confirmation leaves the same exact plan reviewed, as with the blueprint.

The pre-implementation documentation checkpoint is commit `7d38bf8`. The
implementation lives in the fork-owned `easy_update.py`, `services.py`,
`frontend.py`, and `frontend/`.

### Easy UX delivery and Scan All (2026.9.1.13)

Historical record: in 2026.9.1.15 the owner replaced the Scan blueprint with the
per-host automatic Scan option; `blueprint_delivery.py`, the shipped blueprint,
and its setup hooks are removed, and no blueprint is provisioned anymore. Scan
All remains.

The owner explicitly accepted this narrow correction before implementation.
The implemented setup hooks delegate to fork-owned `services.py` and
`blueprint_delivery.py`; the documentation checkpoint is commit `ec877c8`.
Blueprint YAML has one shipped source of truth inside the integration package.
On integration setup/load, off-loop filesystem I/O synchronizes only the two
managed files under `blueprints/{automation,script}/hubinet_ops/` in the HA
configuration directory. Missing directories are created; identical files are
left alone and changed managed copies are replaced atomically. Provisioning
failure is logged and cannot disable native Proxmox functionality. No user
automation or script instance is created or enabled; unrelated files and old
manual imports are never searched or removed.

The targetless `hubinet_ops.scan_all_packages` action considers upstream-
discovered LXCs across currently loaded entries with configured package
transport, scoped to each entry's existing package node. It delegates each
request to the existing `PackageManager.async_start_scan` with current running
state. Stopped or conflicting targets do not stop others; existing manager
validation, task ownership, and scan semaphore remain authoritative. This adds
no inventory, manager, scheduler, queue, persistence, policy, permission,
helper, or package lifecycle change.

The Polish automatic Scan blueprint has only daily time, startup enablement,
and startup delay inputs, and calls Scan All without entity selection or button
presses. One automation covers the installation. The one-click Update script
blueprint provisioned here was removed in 2026.9.1.15. Managed blueprint copies
should be forked into a different namespace for customization. Old manual
2026.9.1.12 imports may remain duplicates until the user removes them.

### Easy Update UX

The maintainer accepted Easy Update UX for release 2026.9.1.12 before
implementation. Historical record: since 2026.9.1.14 the Easy Update card is
the Easy path, and in 2026.9.1.15 the owner removed the script blueprint and
Mushroom example described below, and then the Scan automation blueprint.
It was an optional Home Assistant YAML composition layer:
an automation blueprint schedules Scan (using Scan All since 2026.9.1.13),
a script blueprint composes one LXC's existing entity actions and buttons,
and a Mushroom dashboard example presents existing summary facts.

One explicit script click reads the current successful non-empty package plan
through `hubinet_ops.get_package_plan`, confirms its exact returned token
through `hubinet_ops.confirm_package_review`, verifies the response, and presses
Update once. Both responses are keyed by the targeted pending-package sensor
entity ID. The script never scans to replace the clicked plan, bypasses token
confirmation, or recreates the backend's plan/snapshot/mutation/dpkg/liveness/
cleanup/Health lifecycle. The backend remains authoritative and unchanged.

With the user-selected `autoremove_after_update` option (default false), the
script may observe the same new Update attempt until terminal success, then
press the existing Autoremove button only with fresh positive cleanup evidence
and button availability. Observation has a bounded deadline; timeout or script
interruption never cancels the backend operation. Automatic post-Update Health
may temporarily keep that button unavailable and remains backend-owned.

Easy, YOLO (opt-in post-Update Autoremove), and Manual/Advanced are user-facing
composition choices, not backend modes. Manual Scan, Review, Approve, Update,
Autoremove, and Health remain intact; viewing individual package rows is optional
UX. There is no Python scheduling, automatic backend approval/Autoremove,
new manager/coordinator, persistent workflow, queue, worker, policy store,
snapshot orchestration, or hidden endpoint. Python changes for this stage are
limited to release metadata for 2026.9.1.12; the accepted 2026.9.1.13 runtime
additions are documented above. The implementation uses native HA daily/start
triggers, the narrow Scan All action, script `single`
mode, and one hour shared across terminal Update observation and Autoremove
button availability. Existing `last_attempt` and cleanup `observed_at` facts
distinguish the new attempt and fresh evidence; no new identity or state is
introduced. A new Scan during plan retrieval stops the script, and an old
Update SUCCESS cannot authorize cleanup. The pre-implementation checkpoint is
commit `9f87618`.

### Provenance

```text
homeassistant/core
proxmoxve @ 2026.9.1
        |
        | fork / copied baseline
        v
custom_components/hubinet_ops
```

Hubinet-Ops is a domain-isolated copy of the upstream integration, not a
runtime wrapper around or caller of `homeassistant.components.proxmoxve`.
Upstream behavior and structure are the baseline and should remain as close as
practical to the official `proxmoxve` integration.

### Runtime

```text
Home Assistant
    |
    v
custom_components/hubinet_ops
    |
    v
proxmoxer
    |
    v
Proxmox VE API
```

The installed Hubinet-Ops integration calls `proxmoxer` directly. It does not
delegate at runtime to an installed official `proxmoxve` integration.

### Upstream ownership

The upstream-derived integration continues to own:

- config flow;
- authentication;
- the Proxmox API connection through `proxmoxer`;
- coordinator refresh;
- node, VM, and LXC identity;
- discovery;
- native entities;
- native lifecycle operations; and
- native snapshots and other native PVE functionality.

Package code consumes upstream identity and state; it does not replace this
ownership. It must not introduce a second Proxmox inventory, duplicate
discovery, resource UUID authority, reconciliation, publication, SQLite
authority, a backend HTTP service, `hostd`, or a generic job framework.

### Hubinet-Ops runtime ownership

Hubinet-Ops owns:

- its domain-isolated fork identity;
- the technically required custom-integration adaptations recorded in
  [UPSTREAM.md](UPSTREAM.md);
- the guided-enrollment bootstrap described below; and
- the package scan, review, and update subsystem described below.

### Native snapshot selection and Restore

On 2026-09-11, before implementation, the maintainer accepted the PR #12
native snapshot Restore architecture. The feature is additive to the
upstream-derived integration and preserves native PVE as authority:

```text
Home Assistant -> proxmoxer -> native PVE snapshot API
```

The fork-owned `snapshots.py` is a thin, stateless adapter for listing QEMU and
LXC snapshots, exact execution-time validation, native rollback submission
with `start=1`, and bounded native UPID observation. It has no package-manager
knowledge and is not a manager, registry, database, durable workflow, rollback
framework, inventory, or coordinator. The existing
`packages/snapshots.py` remains separate package-update safety-snapshot glue.

Each eligible QEMU VM and LXC receives one presentation-only **Snapshot to
restore** select and one separate explicit **Restore** button. Select options
are exact native snapshot names ordered newest-first, excluding `current`,
`vzdump`, malformed names, and rows with active or incomplete `snapstate`.
Nothing is selected by default. The select polls only its native snapshot
endpoint, approximately every 300 seconds, with Home Assistant's native entity
platform limiting snapshot polling to three concurrent updates. Snapshot
enumeration is not added to the normal upstream-derived coordinator or another
`DataUpdateCoordinator`. Restore reads only the select's explicit
`selected_snapshot` attribute, consumes an accepted choice through an
entry-and-target-scoped dispatcher signal, performs a fresh native snapshot
list, and revalidates that exact target before rollback.

Rollback completion is classified through bounded observation of the native
PVE UPID as `NOT_STARTED`, `SUCCESS`, `FAILED`, or `UNCERTAIN`. An absolute
observation deadline is shared across a small bounded number of transient-read
retries. Unknown or uncertain evidence fails closed; no timer assumes a task
finished, and no persistent recovery or reconciliation is introduced. Restore
does not force an immediate coordinator refresh; native guest state converges
through the normal upstream coordinator poll.

LXC Restore and package operations share one minimal ephemeral exclusion rule
owned by `PackageManager`, conceptually `_restore_reserved: set[(node, vmid)]`.
Package start/claim callbacks and Restore reservation are synchronous event-loop
transitions with no await between checking and publishing ownership. Restore
is rejected while Scan, Update, Autoremove, or another Restore is active for
the target; those package operations are rejected while Restore owns the
reservation.

The accepted LXC flow is reservation, fresh native listing and exact
validation, synchronous package-truth invalidation on the Home Assistant event
loop, then native rollback submission and UPID observation. Invalidation makes
pending and unused values unknown, removes current successful Scan, Review,
viewed-token, and cleanup evidence, dismisses actionable review and cleanup
notifications, and fences the target, while preserving historical terminal
Update and Autoremove results. A manual Scan is required to establish new
current truth.

Reservations are released for `NOT_STARTED`, `SUCCESS`, and `FAILED`. If
submission may have started but the outcome is `UNCERTAIN`, including
cancellation after possible submission, the reservation remains until the
integration reloads or Home Assistant restarts. Target pruning does not clear
it. This is ordinary in-memory concurrency state, not lifecycle or recovery
architecture.

Two residuals are explicitly accepted for PR #12. A rollback initiated
externally in PVE may occur entirely between normal coordinator polls and
leave package evidence stale; detecting external rollback is out of scope.
Reload or restart loses ephemeral package/Restore operation ownership;
persistent recovery is also out of scope.

### Native snapshot Create task observation

On 2026-09-13, before implementation, the maintainer accepted the native
snapshot Create observation architecture for release 2026.9.1.9. Native Create
remains the upstream-derived native PVE snapshot POST. After that POST returns
a UPID, Hubinet observes the exact native task in a config-entry-tracked
background task so the button press is not held for task completion. A terminal
`SUCCESS`, `FAILED`, or `UNCERTAIN` result is reported through a persistent
notification. Only confirmed `SUCCESS` asks the exact guest's presentation-only
snapshot selector to refresh through Home Assistant's normal entity update
path; the main coordinator remains uninvolved.

Two residuals are accepted for this behavior. If the exact selector already
has an entity update in flight from before the PVE commit, Home Assistant may
collapse the targeted refresh into that update; normal polling self-heals
within approximately 300 seconds, without delay or retry machinery. An
ambiguous upstream POST transport or server failure can occur after PVE has
accepted the task but before Hubinet receives a usable UPID; existing button
error behavior remains authoritative and normal selector polling may later
reveal the created snapshot, without task reconstruction or transport
ownership.

### Native snapshot Delete

On 2026-09-26, before runtime implementation, the maintainer explicitly
accepted native snapshot Delete for release 2026.9.1.11. One **Delete snapshot**
button per eligible QEMU VM and LXC consumes the exact explicit choice from
the existing selector, using Restore's collision-safe `selected_snapshot`
identity lookup. Acceptance requires the current guest and existing selector
permission boundary; execution freshly lists native snapshots and requires
that exact name to remain present and eligible. This accepted flow is
implemented in the existing `snapshot_restore.py` orchestration and thin
native adapter; the historical module name is retained.

The thin stateless `snapshots.py` adapter submits exactly one ordinary native
`DELETE /nodes/{node}/{qemu|lxc}/{vmid}/snapshot/{snapname}`, with no force
argument. Existing bounded native UPID observation runs in a config-entry-
tracked background task and publishes localized `SUCCESS`, `FAILED`,
`NOT_STARTED`, or `UNCERTAIN` evidence. Only confirmed success signals the exact
guest selector to refresh; no full coordinator refresh is introduced.

Operator choice is authoritative: manually created and Hubinet-created native
snapshots are equally deletable, with no prefix allowlist or confirmation
workflow. Names outside `homeassistant_snapshot_` and `hubinet-preupd-` may
receive only the non-blocking naming-heuristic warning that the snapshot does
not appear to have been created by Hubinet-Ops. This is not ownership truth.

The maintainer's independent-review instruction conditionally accepts one
narrow in-flight package conflict check, now justified by executable evidence:
deleting a safety snapshot during APT caused Update and Autoremove to publish
false retained-snapshot records and notifications on both failure and successful
mutation followed by cleanup. For LXC only, a selected `hubinet-preupd-*` name
is rejected while that target's existing Update or Autoremove record is
`RUNNING`. Check before consuming selection and again after fresh native listing,
immediately before submission. This preserves the current transaction's own
reporting; it is not ownership authority or a general deletion restriction.
Other names, QEMU, Scan, Health, and completed package attempts do not participate.
Use existing ephemeral records only, with no new reservation or persistent state.
The correction is implemented in the existing Delete orchestration, with the
pre-runtime documentation checkpoint recorded as commit `636136e`.

Delete neither rolls back the guest nor invalidates package or Health truth.
It uses no package reservation or package snapshot cleanup helper; the latter
retains its existing prefix protection. Native PVE locks and task semantics
remain authoritative. No second selector, inventory, manager, persistent
metadata, lifecycle framework, retry, scheduler, helper, or bootstrap behavior
change is accepted. The bootstrap's default release pin alone advances to
2026.9.1.11 alongside the integration version, preserving release parity.
The existing Create selector-refresh residual also applies to Delete: an already-running entity update can absorb the targeted refresh,
with normal polling self-healing within approximately 300 seconds.

### Helper repair and explicit package cleanup boundary

On 2026-09-10, before implementation, the maintainer accepted helper-upgrade
UX and explicit unused-package cleanup for the next release. Protocol v1
remains the wire compatibility authority; helper v4 is the shipped helper (at
the time; the current helper is v6).
Observed helper version is only operator-facing stale-helper evidence, never a
global feature gate. Helper probing is one lifecycle-tracked, best-effort
background observation and cannot delay or disable native Proxmox setup.

Stale-helper repair uses the plain release-pinned bootstrap, without `--reset`,
credential rotation, or re-enrollment. Cleanup evidence is separate,
ephemeral, package-manager-owned state, never synthetic `PackageScanResult`
state. Normal Scan may discover candidates; successful Package Update performs
only a read-only cleanup observation with no hidden `apt-get update`.
Autoremove is always explicit. A non-empty exact plan becomes actionable only
after successful presentation and is revalidated by full package identity
before mutation. Execution reuses the existing native PVE snapshot, dpkg
sanity, liveness, and exact snapshot-cleanup path. This adds no CleanupManager,
database, persistence, scheduler, recovery or workflow framework, automatic
autoremove, or Post-update Health.

### LXC Health

On 2026-09-13, before implementation, the maintainer accepted generic
point-in-time LXC Health for package-eligible containers, for release
2026.9.1.10. Health answers only "does this LXC look technically healthy at
the guest OS/package level?", never "is the application inside the LXC
functionally healthy?". It is diagnostic, ephemeral, `PackageManager`-owned,
helper-backed, manually runnable, and automatically run immediately after a
successful Update or Autoremove. It is explicitly separate from package
mutation truth: a successful Update or Autoremove remains successful
regardless of the subsequent Health outcome, and Health evidence never
retroactively changes Update outcome, Autoremove outcome, the snapshot
deletion decision, package evidence, scan tokens, Restore
reservation/fencing, or cleanup evidence.

Health is point-in-time only, not periodic monitoring: there is no scheduler,
poller, TTL, or staleness timer. It uses helper v5 under the unchanged
protocol v1, through one new fixed typed helper operation, `check_health`,
validated and executed through the existing exact request-shape validation,
`_validate_local_node`, `_validate_target`, `_guest_command`, `_run_bounded`,
per-VMID `flock`, deadline handling, and bounded-output handling. No native
PVE `lxc(vmid).status.current` call is added for Health, and Health never
triggers a coordinator refresh; helper-side `pct config`/`pct status` remain
execution-time authoritative, and HA-side coordinator data is used only for
button availability gating.

The helper performs, in order: local-node and target validation (a stopped or
unavailable target yields an unestablished, never `FAILED`, Health result);
one minimal fixed `pct exec <vmid> -- /bin/true` guest-execution check;
fixed `dpkg-query`-based inventory classification; and a fixed
`test -e /var/run/reboot-required` check. When that exec check fails, the
helper re-checks native status: still running is a positive `FAILED`
(`guest_exec_failed`), while a guest that disappeared is `UNKNOWN`
(`guest_unavailable`) and discards any evidence already collected rather than
mixing it with a stale result. When the exec check succeeds but the reboot
probe itself later finds the guest gone, the same discard-to-UNKNOWN applies.
Only the reboot marker's positive presence is reliable evidence; its absence
(`test -e` exit 1) is only a lack of positive evidence, never exposed as
`reboot_required: false`. Any other nonzero probe result while the guest is
still running means the probe itself did not run, so it is a bounded helper
failure (`UNKNOWN`), never `reboot_required: null` that could read as
`HEALTHY`. The one exception is an already-established interrupted dpkg
state: a reboot probe that fails or times out while the guest is still
confirmed running leaves that `FAILED` evidence intact with the reboot
dimension unestablished, because reboot evidence can never change `FAILED`.

The dpkg classification reads the inventory once; a clean inventory is `ok`
with no further dpkg command. `half-installed` is the only dpkg state that can
become positive `FAILED` evidence. `half-configured` is deliberately
classified like `unpacked`/`triggers-awaited`/`triggers-pending` as
`pending` (`UNKNOWN`), never `FAILED`: apt's `dpkg --unpack
--auto-deconfigure` legitimately leaves a Breaks-deconfigured package
half-configured across later successful dpkg runs, and between those runs
apt holds only its frontend lock, so a clear dpkg database lock does not mean
the apt frontend is inactive (reproduced with real apt 3.0.3 and dpkg
1.22.22). A genuinely failed configuration is therefore reported as
`UNKNOWN` rather than risking a false `FAILED`. When any identity is
half-installed, the helper re-reads the inventory a second time before
auditing the lock with `dpkg --audit` -- in that order, not
audit-then-reread -- so a dpkg run that starts after the audit but finishes
before a stale ordering's second read could never masquerade as a persistent
failure. When the first read shows only pending identities, there is no
second read: the lock is audited directly and a clear lock is `pending`, a
point-in-time observation of the first read that may already have resolved by
the time it is reported. A busy or otherwise uncertain lock at audit time
(nonzero exit, oversized or non-UTF8 output) always wins over the read
comparison and over `pending`. `dpkg --audit` is not itself a lock probe: it
takes no lock, exits 0, and tests the dpkg database lock (`fcntl` `F_GETLK`
on `/var/lib/dpkg/lock`, never apt's frontend lock) only once the database
it read shows a problem, so a missing busy notice proves a clear database
lock only when the audit output itself reports a half-installed package --
either under its "only half installed" section or, for a reinst-required
package (such as an unpack killed mid-way), under dpkg's "in a mess"
section, which is the only place audit lists such a package; otherwise the
result is `changed` (`UNKNOWN`). Only when the lock is clear in that sense
and every original half-installed identity's status is *exactly* unchanged
across both reads -- so half-installed progressing to half-configured is not
mistaken for a stuck state -- is that reported as an interrupted package
manager. Audit's report is not matched to package identities and no further
read follows it: outside a running dpkg, which holds the database lock, a
half-installed package exists only after a failed or killed dpkg run, so
audit's own half-installed report with a clear database lock is the positive
evidence even if it names a different package than the persisted reads. The
helper returns only bounded booleans/enums/ints -- never package names, dpkg stdout,
or other guest text -- and Home Assistant strictly validates both the exact
evidence shape and its logical consistency (for example, `guest_exec: true`
requires a non-null `dpkg`; `guest_exec: false` requires every other field be
null; `dpkg: interrupted` requires a positive count and every other value
requires none), rejecting a type-valid but self-contradictory response as
`malformed_evidence`. A non-mapping response or an incompatible
`protocol_version` is `protocol_mismatch`; a structurally valid protocol-1
envelope with the wrong operation echo (the expected old-helper case) is
`helper_outdated`.

Top-level Health state is `healthy`, `degraded`, `failed`, or Home Assistant's
native `unknown`, represented as the sensor's `native_value` being `None`
(never a literal `"unknown"` enum option). `FAILED` requires positive
evidence only -- a guest-execution failure while the guest is still confirmed
running, or a persistently interrupted dpkg state as defined above.
`DEGRADED` requires a clean dpkg state plus a positive reboot-required
marker. Every other unresolved condition -- a stopped or vanished guest,
timeout, helper-outdated, protocol mismatch, transport/auth/host-key failure,
malformed or contradictory evidence, an unsupported guest, a busy or
uncertain package manager lock, packages merely pending/triggers-pending, or
inventory that changed between the two reads or before the audit, or a
reboot-required probe that could not run -- is `UNKNOWN`. `FAILED` takes
precedence over `DEGRADED`, and any required-check `UNKNOWN` prevents both
`HEALTHY` and `DEGRADED`. This explicitly excludes `systemctl --failed`/
failed-unit checks, CPU/RAM/uptime verdicts, and any application-specific
probe.

`PackageManager` owns `_health_records[(node, vmid)]` and
`_health_tasks[(node, vmid)]` as small ephemeral records, the same shape of
state as existing scan/update/cleanup records; there is no second manager,
coordinator, database, or persistent health history, and nothing survives a
Home Assistant restart or reload -- a fresh sensor reads `native_value: None`
with `check_status: never`. Health RUNNING joins the existing same-VMID
`PackageManager` busy model: while Health is RUNNING for a VMID, Scan,
Update, Autoremove, and another Health start are all rejected for that VMID,
and Health itself is rejected while Scan, Update, Autoremove, or a Restore
reservation is active for that VMID. The Scan, Update, and Autoremove buttons
mirror a same-target Health RUNNING record as unavailable; that is
presentation only, and the manager's busy checks remain authoritative. Manual
Restore may still begin while Health runs; Restore's existing invalidation path additionally discards and
cancels any Health evidence/task for that target, and `begin_restore` itself
is unchanged. Health evidence is likewise invalidated and its task cancelled
on a non-running observation, on Restore invalidation, when a new Update or
Autoremove is accepted, and on target pruning, using the same
identity-guarded late-result-discard pattern already used for scan/update/
cleanup records so a stale completion can never republish over newer state.

Automatic post-operation Health is a re-entrancy-safe, synchronous hand-off
inside `PackageManager`: a defensive Health `RUNNING` claim happens *before*
the terminal Update/Autoremove `SUCCESS` is published (not merely without an
`await` after it), because Home Assistant listeners reacting to that state
publication can run eagerly/re-entrantly. The claim is skipped, never
overwriting an existing one, if the target is unexpectedly already busy with
a same-VMID Scan, Restore reservation, or another Health attempt; it is never
blocked by the same-VMID Update/Autoremove attempt that is itself finishing.
Once claimed, the mutation result and its existing notification publish
exactly as before, and only then does a separate config-entry-tracked
background task begin the Health check. A failed Update or Autoremove never
starts Health, and neither does the config-entry unload/reload cancellation
path for an already-successful mutation still waiting on its post-success
cleanup observation -- that path terminalizes the mutation `SUCCESS` as usual
but claims no Health, so no new diagnostic work can escape the unload. Health
task creation (manual or post-operation) owns its coroutine explicitly, closing
it if creation itself fails, and only records the task if it is not already
done, so a helper that resolves without ever truly suspending cannot leave a
stale entry behind. On any task-creation failure, only the just-claimed
`RUNNING` record is removed and the failure is logged (or, for the manual
button, re-raised to the caller); the already-published mutation outcome is
never touched.

Presentation is `button.<lxc>_health_check` (available only when transport is
configured, the coordinator reports the guest running, and no same-VMID
Scan/Update/Autoremove/Restore/Health is active) and `sensor.<lxc>_health`,
whose bounded attributes are exactly check status, timestamp, source
(manual/update/autoremove), reason, `guest_exec`, `dpkg`,
`unfinished_package_count`, and `reboot_required`. The helper's internal
`guest_exec_unavailable` discriminator -- which distinguishes a positive exec
failure while still running (FAILED) from the guest having become unavailable
(UNKNOWN) -- is a classifier input only and is never exposed on the sensor.
There are no Health notifications in v1 -- the sensor is the single source of
truth, and operators may build their own automations on it -- and
`packages/presentation.py` is unchanged.

Health has its own timeout model, separate from Scan's: a 60-second helper
operation deadline, a 20-second bound for Health's own guest commands
(inventory reads, `dpkg --audit`, the reboot-required probe), the existing
10-second `/bin/true` bound, and a 90-second Home Assistant transport bound
above that 60-second helper deadline. Health blocks same-VMID
Scan/Update/Autoremove/Health, so it does not share their much larger
scan/mutation-sized bounds.

## Guided fresh-install enrollment

The default config-flow path is a guided setup layered beside the preserved
upstream-compatible existing-credentials path. It first collects only the
user-entered PVE API host, port, and SSL-verification preference. Duplicate
host detection happens at that point, before any bootstrap instruction is
shown.

The next form displays one command pinned to the exact installed integration
version. The root-run PVE bootstrap provisions only the fixed product
resources: user `hubinetnext@pve`, role `HubinetOpsNext`, token ID `ha`, the
root ACL, the forced-command helper, and the restricted key in
`/root/.ssh/authorized_keys2`. The exact role privileges are
`Datastore.Audit`, `Sys.Audit`, `Sys.Modify`, `Sys.PowerMgmt`, `VM.Audit`,
`VM.PowerMgmt`, and `VM.Snapshot` (`Sys.Modify` added in 2026.9.1.24; see
"Guided role includes `Sys.Modify`"). The bootstrap verifies that effective sshd configuration
already enables `.ssh/authorized_keys2`; it never edits sshd configuration or
the other authorized-key files. It also stops before mutation when effective
sshd policy disables public-key authentication or root login.

The fixed `HubinetOpsNext` role, `hubinetnext@pve` user,
`hubinetnext@pve!ha` token, and
`/usr/local/sbin/hubinet-package-scan-helper` are namespaced product-owned
resources and may be reconciled by their exact identities. In contrast,
`/root/.ssh/authorized_keys2` is a shared system resource for which Hubinet
requires exclusive use in this release. Bootstrap may write it only when it
has no active key lines or when ownership is positively proven by exactly one
full managed Hubinet line. Every other active state is foreign or ambiguous,
stops bootstrap before provisioning mutation, and is never merged, removed,
or rewritten—even with `--reset`. Comments and partial line matches are not
ownership evidence.

Bootstrap creates `/root/.ssh` with root ownership and mode `0700` only when
it is absent; it does not change metadata on an existing directory. It
enforces root ownership and mode `0600` whenever it creates or replaces its
own `authorized_keys2` file. Plain repair also re-enables the product-owned
PVE user and clears its expiry, so manually disabling that user is not a
durable override across an explicit repair run.

The bootstrap prints one bounded `HUBINET1-` base64url JSON enrollment value.
It carries only the version, PVE token secret, compact Ed25519 private client
key, and local PVE Ed25519 SSH host public key. The value is sensitive,
temporary setup transport and is never persisted verbatim, but remains usable
while the credentials it contains remain valid. Operators discard terminal
and clipboard copies after enrollment.

The bootstrap has three finite lifecycle results. A fresh run reconciles the
fixed role, user, root ACL, and exact release helper, creates the two
credentials, and emits enrollment. A plain repair run always reconciles those
deterministic resources but never rotates valid credentials and emits no
enrollment when they already exist. If its fixed token exists but the Hubinet
key in `authorized_keys2` is missing or broken, deterministic repair may
complete, but bootstrap reports incomplete credential state and directs the
operator to `--reset` and Home Assistant re-enrollment. Explicit `--reset`
reconciles deterministic resources, rotates only the Hubinet SSH client key
and fixed API token, and emits new enrollment; those replacements invalidate
the old Hubinet credentials.

Before creating a config entry, Home Assistant strictly parses and imports the
enrollment, validates the fixed API identity against the user-entered API
endpoint, connects to the user-entered SSH endpoint using only the in-memory
private key and enrolled pinned host key, and invokes the helper's typed
`probe` operation. Protocol version is the compatibility authority; helper
version is informational. The authenticated probe returns the local PVE node,
which must be present in upstream API discovery. Only then is one entry created
with the token secret, private key, host public key, and `package_node` in
`entry.data`. There is no setup store, filesystem credential staging, custom
inventory, or durable enrollment state. For an existing guided entry,
Reconfigure offers guided re-enrollment beside the upstream-compatible
advanced credential path. Guided reauth uses the same `--reset` enrollment
pipeline. Endpoint, API auth, SSH trust, `package_node`, and discovered nodes
are replaced atomically and the entry is reloaded only after every check
succeeds. An advanced host change clears stale package SSH trust while leaving
native Proxmox functionality available.

Config-entry version 4 removes runtime use of `/config/.ssh/hubinet_ops` and
`/config/.ssh/known_hosts`. Migration imports an existing file-based identity
only when both files, the configured host key, and a single upstream node are
unambiguous; any active OpenSSH marker line refuses the whole import, and the
migration never deletes or modifies the old files. An unsafe or ambiguous
legacy identity is left unimported, so native Proxmox operation continues while
package controls remain unavailable until Reconfigure → Re-enroll. Malformed
package trust already stored in an entry likewise disables only package
controls and cannot prevent the upstream-derived native integration from
loading.

## Implemented package-scan architecture

This section describes the implemented form of the package-scan architecture
accepted by the maintainer.

### Ownership boundary

Package behavior belongs in a small subsystem with a package manager as its
boundary:

```text
Upstream HA ProxmoxVE-derived coordinator
        |
        | node / VMID / runtime state
        v
packages/manager.py
        |
        +---- ephemeral scan state
        +---- package-scan concurrency
        +---- package transport
        |
        v
async SSH transport
        |
        v
forced-command helper on PVE host
        |
        v
pct exec <vmid>
        |
        v
Debian/Ubuntu guest
        |
        +---- apt
        +---- dpkg
        |
        v
package evidence
        |
        v
pure package parser
        |
        v
ScanRecord
        |
        v
Home Assistant summary entities
```

The exact Python file layout may vary slightly, but these responsibility
boundaries are binding. The upstream-derived coordinator supplies identity and
runtime inputs and may hold a package-manager reference for integration
composition. It must not become the package subsystem or accumulate package
scan, review, update, health, or package-specific orchestration state and
methods.

### Identity and endpoint

Network endpoint and PVE resource identity are separate:

- SSH endpoint: the existing configured Proxmox `CONF_HOST`;
- expected PVE node: upstream coordinator node identity;
- VMID: upstream coordinator LXC identity; and
- current typed operation: `scan_packages`, `plan_packages`, `update_packages`,
  or the fixed liveness `ping`.

Each request is conceptually
`(endpoint, expected_node, vmid, operation)`. The SSH destination must not be
derived from the PVE node name. The helper response must carry enough target
identity to verify the expected node and VMID.

The helper-authenticated local node is stored as `package_node`. Package
sensors and buttons are created only for upstream-discovered LXCs whose node
equals that value. Native entities continue to cover every API-discovered
cluster node. Current single-host scope has no separate
`package_scan_ssh_host`, cluster routing, node-address map, static VMID
allowlist, or manually synchronized inventory. A future need for separate API
and SSH endpoints requires another explicit architecture decision. Ordinary
VMID and execution-time target validation remain required.

### State semantics

Package-scan state is ephemeral, package-subsystem-owned state, conceptually a
`ScanRecord`. It must distinguish never scanned, running, last attempt
succeeded, and last attempt failed.

| Latest scan state | Current pending-package sensor state |
| --- | --- |
| Success | Exact pending count, including zero |
| Never scanned | Unknown |
| Running | Unknown |
| Failed | Unknown |

A failed or running scan must not leave an earlier successful count presented
as current evidence. Bounded diagnostic metadata such as last-attempt time,
running status, and last error classification may be retained only when it
cannot be mistaken for current package evidence.

There is no persistent scan store. A Home Assistant restart may reset scan
state to never-scanned and unknown.

### Concurrency

Package scans have their own concurrency controls inside the package manager:

- at most one scan per VMID within a config entry; and
- at most two package scans concurrently per config entry (configured
  Proxmox host).

Each config entry (configured Proxmox host) owns one package manager and
therefore its own independent bounds. Two config entries for two different
Proxmox hosts do not throttle one another; this is not cluster routing, a
node-address map, a shared worker pool, or cross-entry coordination -- it
is ordinary per-entry state, consistent with the rest of this subsystem.

Locks or semaphores may implement these bounds. A scan trigger must not occupy
the native PVE button semaphore for the full remote scan, change native button
semantics, or change upstream `PARALLEL_UPDATES = 1`.

This design has no scheduler, durable queue, worker service, job database, or
retry worker.

### Host-control boundary

The accepted Home Assistant-side transport is `asyncssh`, not a local system
`ssh` subprocess:

```text
Home Assistant
    |
    v
asyncssh
    |
    v
PVE sshd
    |
    v
forced command
    |
    v
typed helper operation
```

Official Home Assistant integrations already use `asyncssh`. It fits native
asynchronous Home Assistant operation, avoids dependence on a system SSH
executable, and avoids client-side subprocess, process-group, and selector
machinery.

The integration connects to the configured `CONF_HOST` on SSH port 22 as root.
It uses only the Ed25519 private client key and the pinned Ed25519 PVE host key
stored in the config entry. Both are imported deliberately from in-memory
bytes; the user-entered host is combined with the enrolled public key to build
the trust input. The transport itself fails before connecting when either
trust input is absent, and host-key mismatch is distinct from authentication
failure. Password, keyboard-interactive, agent, PKCS#11, GSS, and host-based
client authentication are disabled, and local SSH configuration is not
loaded. Setup probe requests have a 30-second transport timeout; package scans
and execution-time plans retain their 300-second transport timeout. Mutation
and liveness operations have separate bounded helper and transport timeouts,
with each transport timeout longer than its corresponding helper deadline.

The PVE host helper remains a root-owned forced-command boundary. It accepts no
caller-supplied remote shell command text. It must:

- accept only typed, validated operations: `scan_packages`, `plan_packages`,
  `update_packages`, and the fixed liveness `ping`;
- validate VMID and expected operation;
- use fixed `pct exec` command shapes;
- perform no package mutation during scan or execution-time planning;
- return structured, bounded evidence;
- bound stdout and stderr; and
- bound execution time.

The helper also accepts the read-only `probe`, which resolves only the
PVE-native local node and never calls `pct`. The helper has one global
operation deadline per request. Individual guest commands may
have smaller bounds, but sequential commands must share the remaining global
time. The Home Assistant transport deadline must exceed the helper deadline so
the helper normally terminates with a classified result first. A compatible
shape is approximately 300 seconds for transport, 240 seconds globally in the
helper, and at most 120 seconds per command subject to remaining time; exact
constants are implementation details.

A simple, appropriately scoped host-side non-blocking `flock` at the unchanged
path `/run/lock/hubinet-ops-package-scan-{vmid}.lock` prevents overlapping
`scan_packages`, `plan_packages`, and `update_packages` operations for one
VMID. It is ordinary per-request concurrency protection, not a durable lease,
job owner, or database-backed lock.

The helper validates target facts as close as practical to `pct exec` and
fails safely when the VMID is no longer an LXC, the guest is stopped or
unavailable when execution requires it, or expected node/target identity does
not match. Coordinator state must not be assumed fresh throughout a long scan.
No cryptographic incarnation proof, resource UUID authority, generation, or
fencing machinery is required by the trusted environment threat model in
[PRODUCT.md](PRODUCT.md).

Because the helper is separately deployed, responses expose a small explicit
compatibility contract: protocol version, helper or implementation version,
operation, and target identity. Incompatible protocol versions fail clearly
rather than appearing as arbitrary execution or parser failures. No generic
version-negotiation framework is needed.

### Parser and evidence rules

Parsing remains pure and separate from I/O. It preserves proven donor behavior
where appropriate:

- strict `/etc/os-release` handling and Debian/Ubuntu support;
- native architecture and exact `dpkg` inventory;
- binary identity as `(name, architecture)` with multiarch handling;
- APT `Inst` and `Conf` evidence;
- malformed-plan rejection;
- security-origin and reboot-required evidence;
- unfinished-`dpkg` detection; and
- bounded evidence.

Malformed or ambiguous evidence remains fail-closed.

Unfinished `dpkg` states—`half-installed`, `unpacked`, `half-configured`,
`triggers-awaited`, and `triggers-pending`—and APT evidence such as
`N not fully installed or removed` make the scan fail. They should receive a
specific semantic classification such as `DPKG_UNFINISHED`, not merely a
generic malformed-parser error. The helper must not run `dpkg --configure -a`
or otherwise auto-repair the guest.

When evidence is syntactically valid but contradicts because package state
changed between observations, use a semantic classification such as
`GUEST_CHANGED_DURING_SCAN` where distinguishable. No automatic retry is
required; the operator may scan again.

Evidence that is not reliably known remains tri-state:

- `reboot_required` is true with positive evidence, false only with reliable
  evidence that no reboot is required, and otherwise unknown;
- security classification is true with positive security-origin evidence,
  false with reliable non-security evidence, and otherwise unknown.

Missing or unreadable reboot evidence is not false. Missing or ambiguous
origin metadata is not non-security.

APT's not-upgraded/kept-back count is separate bounded evidence, such as
`not_upgraded_count`. It is not part of the pending, reviewable, or executable
package plan. For example, `3 upgraded, 41 not upgraded` means a pending plan
count of 3 and a not-upgraded count of 41.

### Home Assistant presentation

Package entities are bounded summary surfaces, not stores for full package
rows. Summary attributes may include OS information, reboot-required
tri-state, security and unknown-security counts, held-back/not-upgraded count,
last-attempt time, running status, and last error classification. Exact package
rows remain inside package-subsystem state.

Exact rows are exposed only through the package-review action described below.
Package-specific entities are exposed only when the config entry contains all
enrolled SSH trust and a `package_node`, and only for LXCs on that node.

### Package flow boundary

The implemented package path is:

```text
scan
    -> review
    -> approve
    -> execution-time exact-plan verification
    -> explicit update
    -> package-manager sanity
    -> generic LXC liveness
```

Update execution verifies that the execution-time simulated plan exactly
matches the reviewed plan before a snapshot or mutation. The accepted boundary
remains
`upstream identity/state -> package manager -> typed package operations -> pure
package evidence/parser`.

Post-update application health remains future work. The implemented update
adds no approval persistence, durable update jobs, rollback, or application
health machinery.

## Explicitly rejected or modified package-scan architecture

- **Rejected: stale successful count after failure.** Never-scanned, running,
  or latest-failed state makes the current package count unknown.
- **Rejected: relaxed unfinished-`dpkg` handling.** Unfinished package-manager
  state remains fail-closed and should be classified specifically.
- **Rejected: static VMID allowlists.** Upstream PVE identity and discovery
  remain the resource source of truth.
- **Modified: separate SSH endpoint option.** Current single-host scope reuses
  `CONF_HOST`; it adds no second endpoint option.
- **Accepted: forced-command SSH boundary.** The host helper remains a narrow,
  typed control boundary.
- **Accepted: `asyncssh` client transport.** Home Assistant uses native async
  SSH rather than the system `ssh` executable.

## Package review architecture

Historical note: the `get_package_plan` and `confirm_package_review` actions
described in this section were removed in 2026.9.1.15 and are not a supported
API. The scan token, review state, and the Review and Approve buttons remain as
described.

This section describes the implemented form of the package-review
architecture accepted by the maintainer and independently red-teamed
against Home Assistant Core `2026.9.1`; see [STATUS.md](STATUS.md) for
current implementation state. It builds on the package-scan architecture
above and does not replace any part of it.

### State ownership and lifetime

Review state belongs to the existing package subsystem (`PackageManager`) and
is ephemeral, exactly like scan state. There is no persistence, recovery, or
reconstruction of scan or review state after a Home Assistant restart,
integration reload, or `PackageManager` reconstruction. Uncertain ephemeral
state is discarded, not reconstructed; the operator scans and reviews again.
This design does not need to prove historical package state or historical LXC
identity.

Review adds no new object. The existing successful `PackageScanRecord`
conceptually gains two fields:

- `token: str | None`
- `reviewed: bool`

There is no separate review object, no duplicate copy of the reviewed plan, no
copy of the reviewed token, no review timestamp, no review database, and no
review history. `reviewed == True` means exactly that the `result.packages`
stored on this same immutable successful record were explicitly confirmed.
Confirmation preserves the existing `result` and scan token unchanged; the
record itself stays frozen, and every state transition replaces the whole
record rather than mutating it in place.

### Reviewed-plan equality

The exact reviewed/executable package plan is defined only by the canonically
ordered tuple of `(name, architecture, installed_version, candidate_version)`
taken from `result.packages`, using the parser's existing `(name,
architecture)` sort and duplicate-identity rejection. `origin`,
`security`, `os_id`, `os_version`, `reboot_required`, and
`not_upgraded_count` are informational only and never bear on equality.
`origin` and `security` remain visible to the operator as context. This
design does not expand the trust model into hostile-repository or
supply-chain identity.

### Scan token

Every successful package scan produces one fresh opaque scan token
(conceptually `secrets.token_urlsafe(16)` or equivalent ~128-bit JSON-safe
randomness), consistently called the **scan token**. The token:

- belongs to one successful scan observation and changes on every later
  successful scan, even when the package rows are unchanged;
- is present only for `SUCCESS`, and absent for `NEVER`, `RUNNING`, and
  `FAILED`;
- is discarded when the record is replaced, when the target is pruned, and on
  reload/restart;
- is never persisted or restored.

The token is not a secret, not authentication, not authority, not a resource
UUID, not resource identity, not a generation/incarnation identifier, not
attestation, and encodes no node, VMID, or config-entry data. Its only
purpose is optimistic concurrency between `get_package_plan` and
`confirm_package_review` (show scan A -> token A; new scan B -> token B;
confirming with token A now returns `reviewed: false` because the current
token is B). There is no monotonic revision counter, no seeded counter, and
no plan-content fingerprint used as the confirmation token.

### Invalidation is whole-record replacement

There is no separate invalidation subsystem; every transition replaces or
deletes the whole `PackageScanRecord`:

- **New scan starts:** the previous successful record is immediately replaced
  by `RUNNING`; the old review and old scan token are gone.
- **New scan succeeds:** a new `SUCCESS` record is created with a fresh scan
  token and `reviewed = False`, even when the rows are identical to the
  previous scan. Review is never carried forward.
- **Scan fails:** the record becomes `FAILED`; review is gone and no token is
  present.
- **Target disappears / is pruned:** the target's package record is deleted;
  review and token go with it.
- **Target is observed non-running:** all current package evidence is deleted as
  described below.
- **VMID reappears later:** it starts with fresh package state and inherits
  no review. This design does not prove whether it is "the same LXC."
- **HA restart / integration reload:** all ephemeral state, including review
  and tokens, is gone; nothing is reconstructed.

### Leaving the running state invalidates package evidence

A target observed as not running loses its whole `PackageScanRecord`, scan
token and review, viewed token, cleanup evidence, rendered review plan, and
rendered cleanup candidate plan. An in-flight Scan is cancelled when that
evidence is removed so its `RUNNING` record and task ownership disappear
together. In-flight Package Update and Autoremove attempts are not cancelled
by this rule, and their terminal records remain as historical facts.

When the target becomes running again, pending and unused package values are
unknown until the operator explicitly runs Scan. This introduces no automatic
Scan or `apt-get update`, TTL, transition registry, second inventory, or
scheduler. This rule supersedes the former stop/start-preserves-review rule:
live rollback testing demonstrated that the old rule could expose stale
package state as current truth.

### No review TTL

There is no review expiry, no timer, no `reviewed_at` freshness deadline, and
no expiry callback. A timer cannot prove freshness: packages can change
before a deadline, and an unchanged plan can remain correct after one. The
freshness mechanism is future execution-time exact-plan equality (see
"Future update handoff"), not elapsed time.

### Empty plan

A successful scan with zero pending packages may still be viewed:
`get_package_plan` may return `status: success`, a token, `reviewed: false`,
and `packages: []`. Confirming an empty plan does not create review state; it
always returns `{"reviewed": false}`. There is no `reviewed = True` state for
a zero-package plan.

### Action surface (historical, removed in 2026.9.1.15)

Exactly two package-review entity actions exist:

- `hubinet_ops.get_package_plan`
- `hubinet_ops.confirm_package_review`

Both are registered from the sensor platform and both use
`SupportsResponse.ONLY`. This is intentional even for confirmation, which
mutates ephemeral metadata: Home Assistant Core `2026.9.1` has no separate
"mutating action with mandatory response" mode, and the caller must receive
an explicit acknowledgement.

### Actions are restricted to `PackageScanSensor`

Registering an entity service from `sensor.py` does not automatically
restrict it to `PackageScanSensor`; the shared `(sensor, hubinet_ops)` entity
mapping also contains ordinary CPU, RAM, status, storage, and other
Hubinet-Ops sensors that must remain ineligible. `PackageScanSensor` must
therefore expose a private/custom supported-feature bit for package-review
actions, and both actions must be registered with native
`required_features`, using Home Assistant-native entity-service filtering.
This design adds no custom target resolver, no manual node/VMID routing, no
second inventory, and no custom config-entry lookup architecture.

### `get_package_plan` contract

The action returns one response per eligible package sensor and never
changes state; it is not review confirmation. For a successful scan it
returns `status`, `token`, `reviewed`, and `packages[]`, where each package
row is a primitive JSON dictionary containing at least `name`,
`architecture`, `installed_version`, `candidate_version`, `origin`, and
`security` (`origin`/`security` informational only, rows never truncated).
For `NEVER`, `RUNNING`, or `FAILED` it returns `status` only -- never a token
or exact rows.

### `confirm_package_review` contract

The input field is `token`; the target is selected through the package
sensor entity as usual. Confirmation succeeds only when the current record
exists, is successful, has a current token, that token equals the supplied
token, and the package plan is non-empty; on success the manager replaces
the record with `reviewed = True`, preserving the exact same `result` and
token, and returns `{"reviewed": true}`. Otherwise -- stale/wrong token, no
current successful scan, or an empty package plan -- it returns
`{"reviewed": false}`. These are expected business outcomes and must not
raise exceptions.

### Multi-target confirmation is independent per sensor

Home Assistant can dispatch one entity service call to multiple eligible
entities concurrently (for example confirming `sensor.ct106_...` and
`sensor.ct107_...` in one call with different `reviewed` results). There is
no cross-target transaction, no rollback, and no all-or-none review; a stale
token on one target must not raise an exception because another target
already succeeded. Expected business rejection is per-entity response data.
Unexpected programming/runtime failures may still raise normally.

### Unavailable targets

Package-review actions inherit `PackageScanSensor.available`; a stopped LXC
is unavailable. For a response-required action with no eligible target
remaining, Home Assistant Core provides the caller-visible failure -- no
special Hubinet-Ops unavailable-target routing layer is added. With mixed
targets, unavailable targets may be omitted while available eligible package
sensors return their own responses.

### Concurrency and atomicity

Both actions live on the sensor platform, where `PARALLEL_UPDATES = 0` holds
no entity-platform semaphore. Review actions must not use the native Proxmox
button semaphore, package-scan concurrency slots, a review queue, a
scheduler, or an `asyncio` lock. `confirm_package_review`'s check-and-write
(read current record, validate the current scan token, replace the record
with `reviewed = True`) must be one synchronous, event-loop-atomic operation
with no `await` between those steps, preserving the same stale
scan-completion object-identity protection used elsewhere in the subsystem.

### HA entity/state surfaces remain bounded

Exact package rows and the scan token are never placed in sensor attributes.
The token and rows remain obtainable from `get_package_plan`; the package
sensor may expose only bounded review metadata, `reviewed: bool`. Package
Update supersedes the earlier no-review-button decision with a native Review
button that renders the current full plan in a persistent notification and
stores only that rendered record's token as ephemeral `viewed_token[(node,
vmid)]`. The separate Approve button calls the existing confirmation logic
with exactly that stored token, so it never means "approve whatever is current
now." A new scan invalidates `viewed_token`, and successful approval clears it.
There is still no review entity or review binary sensor. (The former "no custom
frontend" rule is superseded only by the owner-accepted Easy Update card; see
[Easy Update card and action](#easy-update-card-and-action-variant-c-20269114).)

### Exact rows are transient response data

Exact package rows returned by `get_package_plan` are primitive JSON
dictionaries and are transient action-response data only: they are not
sensor state, not sensor attributes, not recorder history, and not
persistent review storage. This design adds no custom WebSocket API and no
panel. Its original "no custom frontend, no custom card" statement is
superseded only by the owner-accepted Easy Update card, which never shows or
stores exact rows or tokens. The reviewable plan is never truncated.

### Cross-target and restart token behavior

A token obtained from one package sensor (e.g. CT107) presented while
confirming a different package sensor (e.g. CT106) must return
`{"reviewed": false}`, because CT106's current successful record carries its
own, different fresh scan token; no target data needs to be encoded into the
token itself. After a reload/restart, a stale previously held token must not
confirm any new successful observation, because each new successful
observation receives a fresh random token. No resource-identity machinery is
required.

### Implemented update handoff

Package update receives only the current package record when `reviewed` is
`True`, plus
`result.packages`, projected as the canonically ordered tuple `(name,
architecture, installed_version, candidate_version)` per row. It independently
obtains a fresh exact package plan and requires
`fresh_plan == reviewed_plan`; if they differ, it stops and requires the
operator to scan and review again. The scan token has no role in execution
equality -- its job ends once review is confirmed.

### Inst/Conf symmetry and key lifecycle

Inst/Conf symmetry (`C1`) was closed during Package Update design. Review rows
and equality fields are derived from `Inst`; `Conf` contributes no review
equality field; and the parser already rejects a `Conf` that configures
something outside the `Inst` plan. No reverse "every Inst must have a Conf"
validator is justified without a demonstrated real failure, so the existing
asymmetric validation remains accepted. Private-key lifecycle (`C2`) is also
closed and is not an open package-review design concern.

### Explicitly rejected package-review architecture

Package review does not introduce: durable approval; persisted review;
review recovery; historical LXC identity proof; incarnation ID; resource
generation authority; resource UUID authority; fencing; reconciliation; a
review database; SQLite; backend HTTP; `hostd`; a worker; a scheduler; a
queue; a review TTL; a review timer; cryptographic plan attestation; token
authority; a content-derived confirmation hash; a duplicate reviewed-plan
copy; a generalized workflow/state machine; a review entity; a custom
WebSocket API; a second inventory; a cross-target transaction; or post-update
health architecture. The former rejections of "a custom frontend" and "a custom
target resolver" are superseded only for the owner-accepted Easy Update card and
its exact `device_id` resolver; package-review actions remain natively targeted.

## Package Update maintainer decision record

On 2026-09-09, before Package Update implementation began, the maintainer
explicitly approved the architecture governing PR #9. PR #9 records that prior
decision; neither the pull request nor its code created the acceptance. The
decision was recorded late because the previous workflow permitted project
memory synchronization to be deferred until handoff; `AGENTS.md` now requires
a pre-implementation acceptance checkpoint.

The accepted scope was Scan -> Review -> Approve -> execution-time exact-plan
verification -> native PVE safety snapshot -> fixed hardened bare
`apt-get upgrade` -> post-mutation dpkg sanity -> generic LXC liveness -> exact
current-snapshot cleanup. State remains ephemeral, with no automatic rollback,
persistence or recovery, scheduler or worker, or application-health subsystem.

## Package update architecture

This section records the Package Update architecture explicitly accepted by
the maintainer and implemented in this repository. It extends the existing
package manager and transport boundaries; it does not add another Proxmox API
layer, backend, durable workflow, or snapshot subsystem.

### Operator flow and state

The manual/advanced update interface begins with explicit operator actions:

```text
Scan pending packages
    -> Review package update
    -> persistent notification with the full exact plan
    -> Approve reviewed plan
    -> Update packages
    -> execution-time plan gate
    -> native temporary snapshot
    -> fixed APT mutation and dpkg sanity
    -> native running status plus fixed /bin/true PONG
    -> services that worked before still work (2026.9.1.26)
    -> delete that exact temporary snapshot
    -> truthful result notification
```

There are no scheduled or automatic updates. Review stores only the current
scan token as ephemeral Home Assistant-local `viewed_token` state, and Approve
passes exactly that token to `confirm_review()`. A new scan invalidates the
viewed token, and successful approval clears it.

Update lifecycle is a separate small ephemeral `PackageUpdateRecord` with
`NEVER`, `RUNNING`, `SUCCESS`, and `FAILED` status plus a bounded outcome and
orthogonal facts such as liveness, actual changed-package count, retained
snapshot name, and cleanup failure. It is not part of `PackageScanRecord` and
has no persistence, history, job ID, resume, or restart recovery. The Package
Update sensor contains only bounded outcome attributes and remains readable
when a still-discovered LXC is stopped. Package rows never appear in entity
attributes.

When Update is accepted, the manager synchronously revalidates the current
successful, non-empty, reviewed record and target state, rejects an overlapping
scan or update for that VMID, immediately replaces the scan record with
`NEVER`, and publishes `RUNNING` update state before starting background work.
One update may run at a time per config entry; scan slots remain independent,
so an unrelated VMID scan need not wait behind a long update.

### Execution-time plan gate and APT semantics

The background operation calls `plan_packages`, which simulates against the
APT package lists already present in the guest and does **not** run
`apt-get update`. The canonical equality-bearing tuple is exactly `(name,
architecture, installed_version, candidate_version)`. Origin, security,
OS identity/version, reboot-required state, and not-upgraded count are
informational and do not affect equality. If the fresh tuple differs from the
reviewed tuple, the operation records `PLAN_CHANGED`, creates no snapshot,
mutates nothing, and requires a normal Scan -> Review -> Approve cycle. The
execution-time result is never promoted into a `PackageScanRecord`.

Scan and execution simulation use the same relevant explicit hardened APT
options, including `APT::Ignore-Hold=false`, so guest configuration cannot make
the two paths permanently disagree about held packages. The mutation is one
fixed bare `apt-get upgrade`, under `LC_ALL=C` and
`DEBIAN_FRONTEND=noninteractive`, with the accepted options that prohibit new
packages, removals, force-yes, downgrades, essential removal, held-package
changes, and unauthenticated packages, and use dpkg `--force-confdef` plus
`--force-confold`. Reviewed names and versions are never inserted into argv,
and no caller-controlled shell command exists.

Once the pre-mutation gate passes, later repository candidate drift is normal
life. A successful upgrade that installs a newer candidate than Review showed
is not a failure solely for that reason. There are no exact-version argv
arguments, post-install candidate fences, repository locks, or dpkg pre-install
hooks. The post-mutation inventory read is only package-manager sanity: it must
parse cleanly and contain no unfinished dpkg state. It does not compare final
installed versions with reviewed candidate versions. When both inventories are
available, the result count reports identities whose observed installed-version
row actually changed; that count is reporting, not another safety gate.

### Native PVE snapshot lifecycle

This lifecycle applies to NORMAL/default and native Update. The explicit
Checkpoint A one-shot skip omits it entirely, including retained-name warnings
and cleanup; it never falls back here after a failed snapshot.

`packages/snapshots.py` is small stateless proxmoxer glue used only by this
operation. It uses the native PVE API to list LXC snapshots, create one
snapshot, read task status, delete the exact current snapshot, and list again.
It contains no SSH, `pct`, or `pvesh` snapshot operation and is not a snapshot
ownership, rollback, registry, or recovery framework.

Temporary names use the recognizable `hubinet-preupd-` prefix and a bounded
timestamp/random suffix. Validation follows PVE's current
`pve-snapshot-name` schema: a pve-configid-style value no longer than 40
characters, excluding reserved `current` and `vzdump`. Before creation, the
native listing is filtered by prefix only to warn about a bounded number of
old retained names. Those snapshots do not block the update and are never
selected for deletion, cleaned up, or reconstructed into old attempts.

Create and delete calls must return a valid UPID. The adapter polls
`/nodes/{node}/tasks/{upid}/status` with a fixed interval and bounded poll
count. `running` continues polling; terminal `OK` and PVE's terminal
`WARNINGS: N` form are successful; error, malformed, unknown, or timeout
evidence is never successful. After create success, an exact listing row must
exist without transient `snapstate` before APT may run. After delete success,
the exact name must be absent. Sleeps pace polling but never prove completion.

If a usable complete snapshot cannot be confirmed, package mutation does not
run. If the adapter cannot prove whether the attempted snapshot exists, it is
reported as potentially retained and is not guessed at or automatically
cleaned. Cleanup targets only the exact generated name held by the current
background operation; it never selects newest, first, last, or a prefix match.

### Mutation, liveness, and retention

After a confirmed exact temporary snapshot, or the explicit Checkpoint A
one-shot skip, `update_packages` runs the same fixed mutation and post-mutation
dpkg sanity. Generic liveness then
requires both native PVE LXC status `running` and the existing typed guest
helper boundary returning PONG for fixed `/bin/true`, with one bounded retry.
It checks no DNS, HTTP, port, network service, process, container runtime,
database, log, or application-specific health. The separate
[post-update service check](#post-update-service-check-before-snapshot-deletion-20269126)
then compares systemd service states with the read taken before the snapshot.

Mutation failure or timeout, uncertain transport outcome, dpkg sanity failure,
failed liveness, a broken or unverifiable service, or interruption retains the
safety snapshot and reports its
exact name when known. There is no automatic rollback or automatic safety
snapshot deletion on these paths. If mutation, dpkg sanity, liveness, and the
service check all
succeed but exact snapshot deletion cannot be confirmed, the package update
remains `SUCCESS`; cleanup failure and the retained exact name are reported as
separate facts.

Persistent notifications cover the full review plan, a changed-plan stop,
successful update, failed or uncertain update, successful update with cleanup
failure, helper-outdated guidance, and bounded warnings for old retained
snapshots. Foreign package/helper/snapshot text is escaped or mapped to bounded
translated prose rather than rendered as arbitrary UI content. The existing
package-review entity actions remain supported for automations; the buttons are
the normal operator workflow. Every press independently revalidates state, and
the Update button additionally requires native `VM.Snapshot` permission.

### Explicitly absent package-update architecture

Package Update introduces no database, SQLite store, backend service, host
daemon, durable job, journal, scheduler, worker, queue, startup recovery,
incarnation/generation authority, reconciliation framework, snapshot ownership
framework, rollback framework, automatic rollback, automatic snapshot cleanup,
application-health framework, duplicate Proxmox coordinator, or duplicate API
wrapper. Its original "custom frontend" exclusion is superseded only by the
owner-accepted Easy Update card and action, which add no Update lifecycle.

## Upstream sync to Home Assistant Core 2026.11.1

On 2026-11-11 the maintainer explicitly decided, before implementation began,
to add the upstream `proxmoxve` changes made between the `2026.9.1` baseline
and Home Assistant Core `2026.11.1` to this fork without losing any fork-owned
feature. The minimum supported Home Assistant version becomes `2026.11.0`
(`hacs.json`), so Core APIs introduced in 2026.11 may be used directly. This
section records that decision; the pull request and its code did not create the
acceptance.

Accepted scope, applied as a three-way merge of the upstream changes into the
existing upstream-derived files:

- Upstream's node software-update entity: `Platform.UPDATE`, the `update.py`
  platform, `ProxmoxUpdateInfo`/`update_version`/`is_proxmox_package`,
  `proxmox_node_url`, the `Sys.Modify` constant, and the per-node `version` and
  `apt/update` reads. The two reads go through the fork's existing
  retry-once reader. When one of them still fails for a node, that node keeps
  its previous value for that refresh, as storage and backup do; a failure
  never fails the whole host once a first refresh has succeeded; on the very
  first refresh, with no previous value, a failure fails that refresh like a
  storage or backup failure does. `apt/update` is requested only when the
  credentials hold `Sys.Modify`.
- Upstream's node availability fix (`requires_online_node`), the node status
  option `unknown`, `entry_type=SERVICE` on guest and storage devices, the
  diagnostics noise reduction for the update list, and the Core 2026.11
  device registry method `async_get_or_create_from_info`. The fork keeps its
  own `async_unload_entry`/`async_migrate_entry` logic and their boolean
  returns, which Core still accepts from custom integrations, instead of
  adopting `async_unload_platforms_or_raise` and `None` returns.
- Upstream's tests, fixtures, and snapshots for those changes, adapted to the
  fork the same way the baseline tests were.

Explicitly not adopted, and left as a fork divergence:

- Upstream's change of the uptime sensors to the `UPTIME` device class with the
  `translation_key` removed. The dashboard cards resolve entities by
  `translation_key` and read seconds, and users' automations depend on the
  numeric state. The fork keeps its existing uptime sensors.
- Upstream's rewrite of `is_granted` (no fallback to `/`, membership test
  instead of a value test). It cannot be verified without a live PVE host and
  gates Restore, Delete, Update, and Easy Update. The fork keeps its existing
  helper; the new `Sys.Modify` check uses it unchanged.
- Upstream's manifest metadata (`categories`, `connectivity`,
  `quality_scale: gold`), which has no runtime meaning for a custom
  integration.

Superseded on 2026-11-11 by the maintainer's decision recorded in the next
section: the guided-enrollment role does include `Sys.Modify`.

No new custom architecture is introduced: no coordinator, API wrapper, store,
worker, or framework beyond what upstream's update platform itself uses. After
the sync `UPSTREAM.md` keeps `2026.9.1` as the initial baseline and records that
the fork has absorbed upstream through `2026.11.1`, with every divergence from
it (the uptime sensors, `is_granted`, the manifest metadata, and the kept
boolean returns and unload logic) listed there.

## Guided role includes `Sys.Modify` (release 2026.9.1.24)

On 2026-11-11, before implementation, the maintainer decided that the product
is upstream plus the fork's additions, and that any privilege an adopted
upstream feature needs is added to the fixed guided role rather than leaving the
feature silently absent. Upstream's node software-update entity reads
`apt/update`, which requires `Sys.Modify`. The exact `HubinetOpsNext` role
privileges therefore become `Datastore.Audit`, `Sys.Audit`, `Sys.Modify`,
`Sys.PowerMgmt`, `VM.Audit`, `VM.PowerMgmt`, and `VM.Snapshot`.

Scope: only the bootstrap's role privilege set (creation, exactness check, and
`pveum role modify` of an existing role) and its tests. The role name, user,
token, root ACL with propagation, helper, and forced command are unchanged. An
existing guided host receives the privilege by re-running the release-pinned
bootstrap command, which already restores the role to the exact set; the
integration reads permissions only at setup, so the entry must be reloaded
afterwards.

Security consequence, accepted by the maintainer: PVE's `Sys.Modify` is broad.
With the ACL on `/` and propagation, it lets the fixed Hubinet identity (and so
anyone holding the HA token) change node network configuration (create, edit,
delete interfaces; apply or revert), start, stop, restart or reload node
services such as sshd, pveproxy, corosync and pve-cluster, change apt
repositories and run `apt-get update`, initialize disks with a GPT, and change
other node-level settings such as DNS, hosts and time. A compromised HA token can
therefore cause a node or cluster outage, not only guest power and snapshot
actions. The role already allowed node shutdown and reboot (`Sys.PowerMgmt`).
The fork's own code uses `Sys.Modify` at one call site, the `apt/update` listing
(PVE's `GET /nodes/{node}/apt/update` requires it; `Sys.Audit` is not enough),
and adds no action that modifies a node. That GET reads the package cache and may
rewrite it. A narrower alternative, not adopted, would be a second role holding
only `Sys.Modify` with its ACL on `/nodes` instead of `/`.

Visible effect: for guided hosts every online node now gets one `apt/update`
read per refresh and an `update.<node>_software_update` entity (configuration
category, release notes only, no install), so pending PVE package updates appear
in Home Assistant's Updates page. A persistent `apt/update` failure on the first
refresh now fails setup for guided hosts as well, as it already did for manual
credentials holding `Sys.Modify`.

### Repairs issue for a guided role without `Sys.Modify` (release 2026.9.1.25)

On 2026-11-11 the maintainer decided, before implementation, that an existing
guided host whose role still lacks `Sys.Modify` must be told so in Home
Assistant, with the action to take, instead of silently having no node update
entity. This reuses the existing Repairs mechanism of the stale-helper issue: one
non-fixable warning per config entry (`role_missing_sys_modify_<entry_id>`) whose
text carries the same release-pinned bootstrap command, says it is a normal repair
run without `--reset`, and says to reload Hubinet-Ops afterwards. It is evaluated
from the permissions the coordinator already reads at setup, so it adds no API
call. It is created only for guided entries, defined as entries using the fixed
guided identity (user `hubinetnext@pve`, token ID `ha`, API-token
authentication), never for advanced manual credentials, even when those keep a
stored package node after a migration or an advanced reconfigure, because the
bootstrap can only repair the Hubinet role. It is cleared when the privilege is
present or the entry is unloaded, and it is registered with its config entry so
Home Assistant also removes it when the entry is removed while not loaded. No new
store, scheduler, or detection layer.
