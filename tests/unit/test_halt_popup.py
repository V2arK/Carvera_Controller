"""Which halt popup and actions the controller offers for each firmware halt reason."""

import time
from unittest.mock import Mock, patch

import pytest
from kivy.base import EventLoop
from kivy.uix.label import Label

from carveracontroller.CNC import CNC
from carveracontroller.main import ConfirmPopup, Makera, UnlockPopup

HALT_REASONS = {
    2: "Home Fail",
    21: "Hard Limit Triggered, reset needed",
    22: "X Axis Motor Error, reset needed",
    23: "Y Axis Motor Error, reset needed",
    24: "Z Axis Motor Error, reset needed",
    25: "Spindle Stall, reset needed",
    26: "SD card read fail, reset needed",
    41: "Spindle Alarm, power off/on needed",
}
MOTOR_ALARM_WARNING = (
    "The motor driver reported an alarm. The machine may have lost its position: "
    "unlock, check the axis, then home before running a job."
)
FIRMWARE_ALARM = "ALARM: X motor alarm triggered -  reset required"
MID_FADE_DURATION = 1.0  # s; long enough that some frame lands inside the 0.3-1 alpha band


@pytest.fixture(autouse=True)
def identity_translations():
    # Full-suite runs can leave tr on the host locale after integration setup.
    with patch("carveracontroller.main.tr._", side_effect=lambda s: s):
        yield


def _open_halt_popup(halt_reason, alarm_message=FIRMWARE_ALARM):
    root = Mock()
    root.unlock_popup.showing = False
    root.confirm_popup.showing = False
    root.played_lines = 0
    with (
        patch.dict(CNC.vars, {"halt_reason": halt_reason, "alarm_message": alarm_message, "playedlines": 0}),
        patch("carveracontroller.main.HALT_REASON", HALT_REASONS, create=True),
    ):
        Makera.open_halt_confirm_popup(root)
    return root


@pytest.mark.parametrize("halt_reason", [22, 23, 24])
def test_motor_alarm_offers_unlock_in_place_and_reset_but_not_safe_z(halt_reason):
    root = _open_halt_popup(halt_reason)

    root.unlock_popup.open.assert_called_once_with(root)
    root.confirm_popup.open.assert_not_called()
    assert root.unlock_popup.lb_title.text == "Machine Is Halted: " + HALT_REASONS[halt_reason]
    assert root.unlock_popup.lb_content.text == MOTOR_ALARM_WARNING
    assert root.unlock_popup.unlock_safe_z is None
    root.unlock_popup.unlock_stay()
    root.unlockMachine.assert_called_once_with()
    root.unlock_popup.reset_machine()
    root.resetMachine.assert_called_once_with()
    root.unlockMachineAndMoveToSafeZ.assert_not_called()


def test_plain_halt_offers_both_unlocks_without_reset():
    root = _open_halt_popup(2, alarm_message="ALARM: Homing fail")

    root.unlock_popup.open.assert_called_once_with(root)
    assert root.unlock_popup.lb_content.text == "ALARM: Homing fail"
    assert root.unlock_popup.reset_machine is None
    root.unlock_popup.unlock_stay()
    root.unlockMachine.assert_called_once_with()
    root.unlock_popup.unlock_safe_z()
    root.unlockMachineAndMoveToSafeZ.assert_called_once_with()


@pytest.mark.parametrize("halt_reason", [21, 25, 26])
def test_reset_only_halts_keep_the_reset_confirm(halt_reason):
    root = _open_halt_popup(halt_reason)

    root.unlock_popup.open.assert_not_called()
    root.confirm_popup.open.assert_called_once_with(root)
    assert root.confirm_popup.lb_content.text.endswith("Confirm to reset machine?")
    root.confirm_popup.confirm()
    root.resetMachine.assert_called_once_with()
    root.unlockMachine.assert_not_called()


def test_spindle_alarm_keeps_the_power_cycle_message():
    root = _open_halt_popup(41)

    root.unlock_popup.open.assert_not_called()
    root.confirm_popup.open.assert_called_once_with(root)
    assert root.confirm_popup.lb_content.text.endswith("Please manually switch off/on the machine!")


def _status_button_text(halt_reason):
    root = Mock()
    app = Mock(state="Idle", playing=False)
    with (
        patch.dict(CNC.vars, {"state": "Alarm", "halt_reason": halt_reason}),
        patch("carveracontroller.main.HALT_REASON", HALT_REASONS, create=True),
        patch("carveracontroller.main.App.get_running_app", return_value=app),
        patch("carveracontroller.main.demo_is_active", return_value=False),
    ):
        Makera.updateStatus(root)
    return root.status_drop_down.btn_unlock.text


@pytest.mark.parametrize(
    ("halt_reason", "expected"),
    [(2, "Unlock"), (21, "Reset"), (22, "Reset"), (23, "Reset"), (24, "Reset"), (26, "Reset"), (41, "Reset")],
)
def test_status_menu_one_tap_action_resets_every_halt_above_20(halt_reason, expected):
    assert _status_button_text(halt_reason) == expected


def _run_frames(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        EventLoop.idle()


def _real_halt_popup(popup_class):
    EventLoop.ensure_window()
    if popup_class is ConfirmPopup:
        return ConfirmPopup(lb_title=Label(), lb_content=Label())
    popup = UnlockPopup()
    popup.lb_title = Label()
    popup.lb_content = Label()
    return popup


def _halt_with(root, halt_reason):
    with (
        patch.dict(CNC.vars, {"halt_reason": halt_reason, "alarm_message": "", "playedlines": 0}),
        patch("carveracontroller.main.HALT_REASON", HALT_REASONS, create=True),
    ):
        Makera.open_halt_confirm_popup(root)


def _run_until_partly_faded_in(popup):
    deadline = time.monotonic() + 2 * MID_FADE_DURATION
    while popup._anim_alpha < 0.3 and time.monotonic() < deadline:
        EventLoop.idle()
    assert 0.3 <= popup._anim_alpha < 1


@pytest.mark.parametrize("is_mid_fade", [False, True])
@pytest.mark.parametrize(("popup_class", "halt_reason"), [(UnlockPopup, 2), (ConfirmPopup, 21)])
def test_dismiss_during_fade_in_leaves_the_popup_reopenable(popup_class, halt_reason, is_mid_fade):
    popup = _real_halt_popup(popup_class)
    root = Mock(played_lines=0)
    root.unlock_popup.showing = False
    root.confirm_popup.showing = False
    setattr(root, "unlock_popup" if popup_class is UnlockPopup else "confirm_popup", popup)
    if is_mid_fade:
        popup._anim_duration = MID_FADE_DURATION
    settle_seconds = popup._anim_duration + 0.4
    try:
        _halt_with(root, halt_reason)
        assert popup._is_open
        if is_mid_fade:
            _run_until_partly_faded_in(popup)
        popup.dismiss()
        _run_frames(settle_seconds)

        assert popup.showing is False
        assert not popup._is_open

        _halt_with(root, halt_reason)
        _run_frames(settle_seconds)

        assert popup._is_open
        assert popup.showing is True
    finally:
        popup.dismiss(animation=False)
