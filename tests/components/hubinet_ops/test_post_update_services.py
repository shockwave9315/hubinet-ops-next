"""Tests for the service check which guards safety-snapshot deletion."""

import asyncio
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.hubinet_ops.packages.models import (
    BrokenService,
    GuestService,
    HealthCheckStatus,
    PackageUpdateError,
    PackageUpdateOutcome,
    PackageUpdateRecord,
    PackageUpdateStatus,
    ServiceFault,
    find_broken_services,
)
from custom_components.hubinet_ops.packages.presentation import notify_update_complete
from custom_components.hubinet_ops.packages.transport import (
    SERVICES_TRANSPORT_TIMEOUT_SECONDS,
)
from homeassistant.components import persistent_notification as pn
from homeassistant.core import HomeAssistant

from . import setup_integration
from .test_package_helper import FakeHelperRunner, _request, helper
from .test_package_transport import _operation_response, _transport
from .test_packages import (
    UpdateTransport,
    _forbid_snapshot_operations,
    _review_target,
    _snapshot_patches,
    _update_manager,
)

SNAPSHOT = "hubinet-preupd-20260908120000-ab12cd"
UNIT = "suricata.service"
RUNNING = GuestService("active", "running", 0)
LOOPING = GuestService("activating", "auto-restart", 5)


def _error(outcome: PackageUpdateOutcome) -> PackageUpdateError:
    return PackageUpdateError(outcome, "service read failed")


# ---------------------------------------------------------------------------
# CLASSIFIER
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("after", "settled", "fault"),
    [
        (RUNNING, RUNNING, None),
        # The update restarted it once and it stayed up.
        (GuestService("active", "running", 1), GuestService("active", "running", 1), None),
        # Slow start which finished within the settle time.
        (GuestService("activating", "start", 0), RUNNING, None),
        (RUNNING, GuestService("reloading", "reload", 0), None),
        (LOOPING, GuestService("activating", "auto-restart", 11), ServiceFault.RESTARTING),
        (LOOPING, GuestService("activating", "auto-restart-queued", 5), ServiceFault.RESTARTING),
        # Sampled while up, but the counter proves the loop.
        (
            GuestService("active", "running", 1),
            GuestService("active", "running", 7),
            ServiceFault.RESTARTING,
        ),
        (
            GuestService("activating", "start", 1),
            GuestService("activating", "start", 7),
            ServiceFault.RESTARTING,
        ),
        (LOOPING, GuestService("failed", "failed", 6), ServiceFault.FAILED),
        (RUNNING, GuestService("inactive", "dead", 0), ServiceFault.STOPPED),
        (RUNNING, GuestService("deactivating", "stop-sigterm", 0), ServiceFault.STOPPED),
        (RUNNING, None, ServiceFault.STOPPED),
        (
            GuestService("activating", "start", 0),
            GuestService("activating", "start", 0),
            ServiceFault.STARTING,
        ),
    ],
)
def test_classifies_a_service_which_worked_before(
    after: GuestService, settled: GuestService | None, fault: ServiceFault | None
) -> None:
    """Only a service that settles into a stable active state still works."""
    result = find_broken_services(
        {UNIT: RUNNING}, {UNIT: after}, {} if settled is None else {UNIT: settled}
    )
    assert result == (() if fault is None else (BrokenService(UNIT, fault),))


def test_ignores_services_which_did_not_work_before_or_are_new() -> None:
    """An update is not blamed for old failures or judged on new units."""
    before = {
        "old-failure.service": GuestService("failed", "failed", 0),
        "old-loop.service": LOOPING,
        "unused.service": GuestService("inactive", "dead", 0),
    }
    settled = {**before, "new.service": GuestService("failed", "failed", 0)}
    assert find_broken_services(before, settled, settled) == ()


def test_restart_counter_reset_by_the_update_is_not_a_loop() -> None:
    """Restarting a unit resets its counter; only later growth matters."""
    before = {UNIT: GuestService("active", "running", 9)}
    assert find_broken_services(before, {UNIT: RUNNING}, {UNIT: RUNNING}) == ()


@pytest.mark.parametrize(("restarts", "broken"), [(0, False), (2, True), (8, False)])
def test_counter_reset_between_the_later_reads_cannot_hide_a_loop(
    restarts: int, broken: bool
) -> None:
    """After a reset, a nonzero counter still proves automatic restarts."""
    after = {UNIT: GuestService("active", "running", 8)}
    settled = {UNIT: GuestService("active", "running", restarts)}
    assert bool(find_broken_services({UNIT: RUNNING}, after, settled)) is broken


# ---------------------------------------------------------------------------
# UPDATE LIFECYCLE
# ---------------------------------------------------------------------------


async def _run_update(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: UpdateTransport,
    **manager_kwargs: Any,
) -> tuple[PackageUpdateRecord, AsyncMock, AsyncMock, Any]:
    """Run one snapshot-guarded Update and return its record and snapshot mocks."""
    manager, _ = _update_manager(hass, entry, transport, **manager_kwargs)
    await _review_target(manager, "pve1", 200)
    patches = _snapshot_patches()
    with patches[0], patches[1] as create, patches[2] as delete, patches[3]:
        await manager.async_start_update(
            "pve1", 200, target_is_running=True, snapshot_permission=True
        )
    return manager.update_record("pve1", 200), create, delete, manager


async def test_healthy_services_delete_the_snapshot_only_after_the_settle_time(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Three reads and a 60-second wait precede the unchanged snapshot deletion."""
    transport = UpdateTransport()
    sleep = AsyncMock()
    record, _create, delete, _ = await _run_update(
        hass, mock_config_entry, transport, sleep=sleep
    )
    assert record.status is PackageUpdateStatus.SUCCESS
    assert record.broken_services == ()
    assert transport.service_calls == 3
    sleep.assert_awaited_once_with(60.0)
    delete.assert_awaited_once()


async def test_suricata_restart_loop_retains_the_snapshot(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """The original incident: liveness passes while a service loops forever."""
    transport = UpdateTransport()
    transport.service_reads = [
        {UNIT: RUNNING, "ssh.service": RUNNING},
        {UNIT: GuestService("activating", "auto-restart", 1), "ssh.service": RUNNING},
        {UNIT: GuestService("activating", "auto-restart", 7), "ssh.service": RUNNING},
    ]
    complete = MagicMock()
    record, _create, delete, manager = await _run_update(
        hass, mock_config_entry, transport, complete_callback=complete
    )
    assert record.status is PackageUpdateStatus.FAILED
    assert record.outcome is PackageUpdateOutcome.SERVICES_FAILED
    assert record.broken_services == (BrokenService(UNIT, ServiceFault.RESTARTING),)
    assert record.snapshot_retained is True
    assert record.snapshot_name == SNAPSHOT
    assert record.changed_package_count == 2
    assert record.liveness is True
    delete.assert_not_awaited()
    complete.assert_called_once_with("pve1", 200, record)
    # A failed Update starts neither Health nor a cleanup observation; the one
    # call belongs to the preceding Scan.
    assert transport.plan_autoremove_calls == 1
    assert manager.health_record("pve1", 200).check_status is HealthCheckStatus.NEVER


@pytest.mark.parametrize(
    "cause",
    [
        PackageUpdateOutcome.SERVICE_CHECK_FAILED,
        # Even these answers must not hide that the packages were updated.
        PackageUpdateOutcome.HELPER_OUTDATED,
        PackageUpdateOutcome.GUEST_UNAVAILABLE,
    ],
)
@pytest.mark.parametrize("failing_read", [1, 2])
async def test_unreadable_services_after_the_update_retain_the_snapshot(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    failing_read: int,
    cause: PackageUpdateOutcome,
) -> None:
    """Unknown service state never authorizes deleting the only way back."""
    transport = UpdateTransport()
    good = {UNIT: RUNNING}
    transport.service_reads = [good] * failing_read + [_error(cause)]
    record, _create, delete, _ = await _run_update(hass, mock_config_entry, transport)
    assert record.status is PackageUpdateStatus.FAILED
    assert record.outcome is PackageUpdateOutcome.SERVICE_CHECK_FAILED
    assert str(cause) in record.error_message
    # The guest may have stopped since its last PONG, so claim neither state.
    assert record.liveness is None
    assert record.snapshot_retained is True
    assert record.changed_package_count == 2
    delete.assert_not_awaited()


async def test_one_transient_read_failure_is_retried(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A single lost read neither blocks the update nor strands a snapshot."""
    transport = UpdateTransport()
    good = {UNIT: RUNNING}
    lost = _error(PackageUpdateOutcome.SERVICE_CHECK_FAILED)
    transport.service_reads = [lost, good, lost, good, lost, good]
    record, _create, delete, _ = await _run_update(hass, mock_config_entry, transport)
    assert record.status is PackageUpdateStatus.SUCCESS
    assert transport.service_calls == 6
    delete.assert_awaited_once()


@pytest.mark.parametrize(
    ("outcome", "reads"),
    [
        (PackageUpdateOutcome.SERVICE_CHECK_FAILED, 2),
        # The shipped helper answers with guidance; retrying cannot help.
        (PackageUpdateOutcome.HELPER_OUTDATED, 1),
    ],
)
async def test_unreadable_services_before_the_update_change_nothing(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    outcome: PackageUpdateOutcome,
    reads: int,
) -> None:
    """Without a baseline there is no snapshot and no package mutation."""
    transport = UpdateTransport()
    transport.service_reads = [_error(outcome)]
    record, create, delete, _ = await _run_update(hass, mock_config_entry, transport)
    assert record.status is PackageUpdateStatus.FAILED
    assert record.outcome is outcome
    assert record.snapshot_retained is False
    assert record.changed_package_count is None
    assert transport.service_calls == reads
    assert transport.update_calls == 0
    create.assert_not_awaited()
    delete.assert_not_awaited()


async def test_cancellation_during_the_settle_time_retains_the_snapshot(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Unloading Home Assistant while waiting never deletes the snapshot."""
    transport = UpdateTransport()
    waiting = asyncio.Event()

    async def wait_forever(_seconds: float) -> None:
        waiting.set()
        await asyncio.Event().wait()

    manager, _ = _update_manager(
        hass, mock_config_entry, transport, sleep=wait_forever
    )
    await _review_target(manager, "pve1", 200)
    patches = _snapshot_patches()
    with patches[0], patches[1], patches[2] as delete, patches[3]:
        task = manager.async_start_update(
            "pve1", 200, target_is_running=True, snapshot_permission=True
        )
        await waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    record = manager.update_record("pve1", 200)
    assert record.status is PackageUpdateStatus.FAILED
    assert record.snapshot_retained is True
    assert record.snapshot_name == SNAPSHOT
    delete.assert_not_awaited()


async def test_skip_snapshot_update_still_reports_a_broken_service(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """The one-shot skip has nothing to retain but must not claim success."""
    transport = UpdateTransport()
    transport.service_reads = [{UNIT: RUNNING}, {UNIT: LOOPING}]
    manager, _ = _update_manager(hass, mock_config_entry, transport)
    await _review_target(manager, "pve1", 200)
    with _forbid_snapshot_operations():
        await manager.async_start_update(
            "pve1",
            200,
            target_is_running=True,
            snapshot_permission=False,
            skip_snapshot=True,
        )
    record = manager.update_record("pve1", 200)
    assert record.outcome is PackageUpdateOutcome.SERVICES_FAILED
    assert record.snapshot_skipped is True
    assert record.snapshot_retained is False


# ---------------------------------------------------------------------------
# NOTIFICATION
# ---------------------------------------------------------------------------


def _message(hass: HomeAssistant, record: PackageUpdateRecord) -> str:
    notify_update_complete(hass, "pve1", 200, record)
    return pn._async_get_or_create_notifications(hass)[  # noqa: SLF001
        "hubinet_ops_package_update_pve1_200"
    ]["message"]


async def test_notification_names_services_and_explains_the_way_back(
    hass: HomeAssistant,
    mock_proxmox_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    package_transport_material: None,
) -> None:
    """The operator learns what broke, how to go back, and what that loses."""
    await setup_integration(hass, mock_config_entry)
    message = _message(
        hass,
        PackageUpdateRecord(
            status=PackageUpdateStatus.FAILED,
            outcome=PackageUpdateOutcome.SERVICES_FAILED,
            snapshot_retained=True,
            snapshot_name=SNAPSHOT,
            changed_package_count=1,
            broken_services=(
                BrokenService(UNIT, ServiceFault.RESTARTING),
                BrokenService("web.service", ServiceFault.STOPPED),
            ),
        ),
    )
    assert "`suricata.service` (restarting by itself), `web.service` (stopped)" in message
    assert f"retained as {SNAPSHOT}" in message
    assert f"choose {SNAPSHOT} in Snapshot to restore, and press Restore" in message
    assert "discards data written after the snapshot" in message

    message = _message(
        hass,
        PackageUpdateRecord(
            status=PackageUpdateStatus.FAILED,
            outcome=PackageUpdateOutcome.SERVICES_FAILED,
            snapshot_skipped=True,
            changed_package_count=1,
            broken_services=tuple(
                BrokenService(f"s{index:02}.service", ServiceFault.FAILED)
                for index in range(12)
            ),
        ),
    )
    assert "`s09.service` (failed), and 2 more" in message
    assert "s10.service" not in message
    assert "press Restore" not in message


async def test_notification_separates_unchecked_before_from_unchecked_after(
    hass: HomeAssistant,
    mock_proxmox_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    package_transport_material: None,
) -> None:
    """"Nothing changed" and "updated but unchecked" are different facts."""
    await setup_integration(hass, mock_config_entry)
    before = _message(
        hass,
        PackageUpdateRecord(
            status=PackageUpdateStatus.FAILED,
            outcome=PackageUpdateOutcome.SERVICE_CHECK_FAILED,
        ),
    )
    assert "no package was changed" in before
    after = _message(
        hass,
        PackageUpdateRecord(
            status=PackageUpdateStatus.FAILED,
            outcome=PackageUpdateOutcome.SERVICE_CHECK_FAILED,
            snapshot_retained=True,
            snapshot_name=SNAPSHOT,
            changed_package_count=0,
        ),
    )
    assert "the packages were updated" in after
    assert "press Restore" in after


# ---------------------------------------------------------------------------
# HELPER OPERATION
# ---------------------------------------------------------------------------

# Property order as printed by systemd 257 for a real restart loop.
SYSTEMCTL_OUTPUT = """\
NRestarts=0
Id=ssh.service
ActiveState=active
SubState=running

NRestarts=7
Id=suricata.service
ActiveState=activating
SubState=auto-restart

NRestarts=0
Id=systemd-fsck@dev-disk-by\\x2duuid.service
ActiveState=inactive
SubState=dead
"""


class ServicesRunner(FakeHelperRunner):
    """Answer the fixed service command on top of the common fake runner."""

    def __init__(self, stdout: str, returncode: int = 0, **kwargs: Any) -> None:
        """Configure the systemctl result."""
        super().__init__(**kwargs)
        self.stdout = stdout
        self.returncode = returncode

    def __call__(self, argv, timeout, max_output):
        """Return the configured service evidence."""
        if "systemctl" in argv:
            self.calls.append((argv, timeout, max_output))
            return helper.CommandResult(self.returncode, self.stdout.encode(), b"")
        return super().__call__(argv, timeout, max_output)


def _check(runner: FakeHelperRunner) -> dict[str, Any]:
    return helper.handle_request(
        _request(operation="check_services"),
        runner=runner,
        lock_factory=lambda _vmid: nullcontext(),
    )


def test_helper_reads_services_with_one_fixed_read_only_command() -> None:
    """The operation validates the target, then only asks systemd for state."""
    runner = ServicesRunner(SYSTEMCTL_OUTPUT)
    response = _check(runner)
    assert response["ok"] is True
    assert response["operation"] == "check_services"
    assert response["evidence"] == {
        "services": [
            {
                "unit": "ssh.service",
                "active_state": "active",
                "sub_state": "running",
                "restarts": 0,
            },
            {
                "unit": "suricata.service",
                "active_state": "activating",
                "sub_state": "auto-restart",
                "restarts": 7,
            },
            {
                "unit": "systemd-fsck@dev-disk-by\\x2duuid.service",
                "active_state": "inactive",
                "sub_state": "dead",
                "restarts": 0,
            },
        ]
    }
    assert [call[0] for call in runner.calls] == [
        ("readlink", "-f", "/etc/pve/local"),
        ("pct", "config", "200"),
        ("pct", "status", "200"),
        ("pct", "exec", "200", "--", *helper.SERVICES_COMMAND),
    ]


@pytest.mark.parametrize(
    ("stdout", "returncode", "classification"),
    [
        ("", 1, "execution_failed"),  # not booted with systemd
        ("", 0, "malformed_evidence"),
        ("Id=a.service\nActiveState=active\nSubState=running\n", 0, "malformed_evidence"),
        (SYSTEMCTL_OUTPUT + "\n" + SYSTEMCTL_OUTPUT, 0, "malformed_evidence"),
        (SYSTEMCTL_OUTPUT.replace("ssh.service", "<b>.service"), 0, "malformed_evidence"),
        (SYSTEMCTL_OUTPUT.replace("NRestarts=7", "NRestarts=x"), 0, "malformed_evidence"),
    ],
)
def test_helper_rejects_unusable_service_output(
    stdout: str, returncode: int, classification: str
) -> None:
    """Partial or foreign output is a failure, never a shorter service list."""
    response = _check(ServicesRunner(stdout, returncode))
    assert response["ok"] is False
    assert response["error"]["classification"] == classification


def test_helper_refuses_services_of_a_stopped_guest() -> None:
    """A stopped guest is reported as unavailable, not as having no services."""
    response = _check(ServicesRunner(SYSTEMCTL_OUTPUT, status="stopped"))
    assert response["error"]["classification"] == "guest_unavailable"


# ---------------------------------------------------------------------------
# TRANSPORT
# ---------------------------------------------------------------------------


def _row(**overrides: Any) -> dict[str, Any]:
    return {
        "unit": UNIT,
        "active_state": "active",
        "sub_state": "running",
        "restarts": 0,
        **overrides,
    }


async def test_transport_returns_typed_services(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """Helper rows become one typed mapping."""
    transport, *_ = await _transport(
        hass, tmp_path, _operation_response("check_services", {"services": [_row()]})
    )
    assert await transport.async_check_services("pve1", 200) == {UNIT: RUNNING}
    assert helper.SERVICES_OPERATION_TIMEOUT_SECONDS < SERVICES_TRANSPORT_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    "evidence",
    [
        {},
        {"services": []},
        {"services": [_row()], "extra": 1},
        {"services": [_row(), _row()]},
        {"services": [_row(unit="`x`.service")]},
        {"services": [_row(unit="cron.timer")]},
        {"services": [_row(active_state="")]},
        {"services": [_row(sub_state=None)]},
        {"services": [_row(restarts=-1)]},
        {"services": [_row(restarts=True)]},
        {"services": [_row(extra="x")]},
    ],
)
async def test_transport_rejects_malformed_services(
    hass: HomeAssistant, tmp_path: Path, evidence: dict[str, Any]
) -> None:
    """Anything but a complete valid list means the services are unknown."""
    transport, *_ = await _transport(
        hass, tmp_path, _operation_response("check_services", evidence)
    )
    with pytest.raises(PackageUpdateError) as caught:
        await transport.async_check_services("pve1", 200)
    assert caught.value.outcome is PackageUpdateOutcome.SERVICE_CHECK_FAILED


@pytest.mark.parametrize(
    ("classification", "outcome"),
    [
        ("package_manager_busy", PackageUpdateOutcome.SERVICE_CHECK_FAILED),
        ("timeout", PackageUpdateOutcome.SERVICE_CHECK_FAILED),
        ("execution_failed", PackageUpdateOutcome.SERVICE_CHECK_FAILED),
        ("guest_unavailable", PackageUpdateOutcome.GUEST_UNAVAILABLE),
    ],
)
async def test_transport_maps_helper_failures(
    hass: HomeAssistant,
    tmp_path: Path,
    classification: str,
    outcome: PackageUpdateOutcome,
) -> None:
    """A read failure is never reported as a package-manager failure."""
    response = {
        "protocol_version": 1,
        "helper_version": 6,
        "operation": "check_services",
        "target": {"node": "pve1", "vmid": 200},
        "ok": False,
        "error": {"classification": classification, "message": "failed"},
    }
    transport, *_ = await _transport(hass, tmp_path, response)
    with pytest.raises(PackageUpdateError) as caught:
        await transport.async_check_services("pve1", 200)
    assert caught.value.outcome is outcome


async def test_shipped_v5_helper_is_reported_as_outdated(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """A v5 helper rejects the operation with the generic scan echo."""
    transport, *_ = await _transport(
        hass,
        tmp_path,
        {
            "protocol_version": 1,
            "helper_version": 5,
            "operation": "scan_packages",
            "target": {},
            "ok": False,
            "error": {"classification": "execution_failed", "message": "unknown"},
        },
    )
    with pytest.raises(PackageUpdateError) as caught:
        await transport.async_check_services("pve1", 200)
    assert caught.value.outcome is PackageUpdateOutcome.HELPER_OUTDATED
    assert transport.observed_helper_version == 5
