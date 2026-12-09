"""What the user sees when a USB serial port cannot be opened."""

import errno
from unittest.mock import Mock, patch

import pytest
import serial

from carveracontroller.main import Makera

DEVICE = "/dev/ttyUSB0"


@pytest.fixture(autouse=True)
def identity_translations():
    # Full-suite runs can leave tr on the host locale after integration setup.
    with patch("carveracontroller.main.tr._", side_effect=lambda s: s):
        yield


def _busy_error():
    # pyserial's own wording for an open() that fails with EBUSY (serialposix.Serial.open)
    return serial.SerialException(
        errno.EBUSY,
        f"could not open port {DEVICE}: [Errno 16] Device or resource busy: '{DEVICE}'",
    )


def _run_worker(error=None, opened=False, quiet=False):
    root = Mock()
    if error is not None:
        root.controller.open.side_effect = error
    else:
        root.controller.open.return_value = opened
    root.progress_popup._is_open = True
    with patch("carveracontroller.main.Clock.schedule_once", side_effect=lambda cb, _t: cb(0)):
        Makera._open_usb_worker(root, DEVICE, quiet)
    (success, message), _ = root._finish_usb_open.call_args
    with patch("carveracontroller.main.Clock.schedule_once"):
        Makera._finish_usb_open(root, success, message)
    return root, success


def test_busy_port_says_another_program_holds_it():
    root, _ = _run_worker(_busy_error())

    root.progress_popup.dismiss.assert_called_once_with()
    root.show_message_popup.assert_called_once()
    message = root.show_message_popup.call_args.args[0]
    assert message == (
        f"{DEVICE} is in use by another program (for example a serial gateway or another controller).\n"
        "Close that program, or connect over the network instead."
    )


def test_other_open_errors_show_the_os_reason():
    missing = serial.SerialException(errno.ENOENT, f"could not open port {DEVICE}: No such file or directory")
    root, _ = _run_worker(missing)

    message = root.show_message_popup.call_args.args[0]
    assert message.startswith(f"Could not open {DEVICE}:\n")
    assert "No such file or directory" in message
    assert "in use by another program" not in message


def test_open_refused_without_an_error_still_tells_the_user():
    root, success = _run_worker(opened=False)

    assert success is False
    root.show_message_popup.assert_called_once()
    assert root.show_message_popup.call_args.args[0] == f"Could not connect to {DEVICE}."


@pytest.mark.parametrize("error", [_busy_error(), None])
def test_quiet_reconnect_does_not_stack_popups(error):
    root, _ = _run_worker(error, quiet=True)

    root.progress_popup.dismiss.assert_called_once_with()
    root.show_message_popup.assert_not_called()


def test_successful_open_shows_no_message():
    root, success = _run_worker(opened=True)

    assert success is True
    root.show_message_popup.assert_not_called()
    root._remember_connection_method.assert_called_once_with("usb")


@pytest.mark.parametrize("quiet", [True, False])
def test_reconnect_passes_quiet_through_to_the_usb_worker(quiet):
    root = Mock()
    root._preferred_reconnect_method.return_value = "usb"
    root._resolve_usb_reconnect_path.return_value = DEVICE
    with patch("carveracontroller.main.demo_is_active", return_value=False):
        Makera.reconnect_last_connection(root, quiet=quiet)
    root.openUSB.assert_called_once_with(DEVICE, quiet=quiet)

    root._usb_connect_in_progress = False
    with (
        patch("carveracontroller.main.demo_is_active", return_value=False),
        patch("carveracontroller.main.Utils.list_identifiable_usb_devices", return_value=[]),
        patch("carveracontroller.main.Clock.schedule_once"),
        patch("carveracontroller.main.threading.Thread") as thread,
    ):
        Makera.openUSB(root, DEVICE, quiet=quiet)
    thread.assert_called_once_with(target=root._open_usb_worker, args=(DEVICE, quiet), daemon=True)
