"""Gateway notices show in a non-blocking banner instead of raising an alarm."""

import time
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from kivy.base import EventLoop
from kivy.core.window import Window
from kivy.tests.common import UnitTestTouch
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.widget import Widget

import carveracontroller.main as main_module
from carveracontroller.CNC import CNC
from carveracontroller.Controller import Controller
from carveracontroller.main import GatewayNoticeBanner, Makera

GATEWAY_NOTICES = [
    "error: Machine is busy. (upload decompressing)",
    "gateway: no reply within 30 s; the line may still run",
    "error: not allowed through the gateway (config-set)",
]
PRIOR_ALARM = "ALARM: Homing fail"
RED = (250 / 255, 105 / 255, 102 / 255, 1)


class _TouchRecorder(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.seen = []

    def on_touch_down(self, touch):
        self.seen.append("down")
        return True

    def on_touch_move(self, touch):
        self.seen.append("move")
        return True

    def on_touch_up(self, touch):
        self.seen.append("up")
        return True


@pytest.fixture
def alarm_message():
    saved = CNC.vars.get("alarm_message", "")
    CNC.vars["alarm_message"] = PRIOR_ALARM
    yield
    CNC.vars["alarm_message"] = saved


@pytest.fixture
def banner():
    EventLoop.ensure_window()
    notice = GatewayNoticeBanner()
    yield notice
    notice.hide()
    if notice._hide_event is not None:
        notice._hide_event.cancel()


def _settle():
    for _ in range(4):
        EventLoop.idle()


def _parse(line):
    host = SimpleNamespace(log=Queue(), MSG_NORMAL=Controller.MSG_NORMAL, MSG_ERROR=Controller.MSG_ERROR)
    Controller.parseLine(host, line)
    return [host.log.get_nowait() for _ in range(host.log.qsize())]


@pytest.mark.parametrize("line", GATEWAY_NOTICES)
def test_gateway_notice_leaves_alarm_message_unchanged(alarm_message, line):
    _parse(line)

    assert CNC.vars["alarm_message"] == PRIOR_ALARM


def test_busy_notice_still_logs_as_an_error_line(alarm_message):
    assert _parse(GATEWAY_NOTICES[0]) == [(Controller.MSG_ERROR, GATEWAY_NOTICES[0])]


def test_other_error_still_sets_alarm_message(alarm_message):
    entries = _parse("ERROR: Soft limit triggered")

    assert entries == [(Controller.MSG_ERROR, "ERROR: Soft limit triggered")]
    assert CNC.vars["alarm_message"] == "Soft limit triggered"


def _run_monitor_once(line, msg=Controller.MSG_ERROR):
    root = Mock()
    root.stop.is_set.side_effect = [False, True]
    root.controller.log = Queue()
    root.controller.log.put((msg, line))
    root.controller.posUpdate = False
    root.controller.diagnoseUpdate = False
    root.controller.loadNUM = 0
    root.decompstatus = False
    with patch.object(main_module, "Clock") as clock, patch.object(main_module.time, "sleep"):
        Makera.monitorSerial(root)
    return root, clock


def _banner_calls(root, clock):
    return [
        c.args[0]
        for c in clock.schedule_once.call_args_list
        if getattr(c.args[0], "func", None) is root.gateway_notice.show
    ]


@pytest.mark.parametrize("line", GATEWAY_NOTICES)
def test_monitor_schedules_the_banner_on_the_ui_thread(line):
    root, clock = _run_monitor_once(line)

    scheduled = _banner_calls(root, clock)
    assert [p.args for p in scheduled] == [(line,)]
    root.gateway_notice.show.assert_not_called()


def test_monitor_keeps_the_red_mdi_line_for_a_notice():
    root, _clock = _run_monitor_once(GATEWAY_NOTICES[0])

    entries = root._append_to_mdi.call_args.args[0]
    assert entries[0]["text"] == GATEWAY_NOTICES[0]
    assert entries[0]["color"] == RED


def test_monitor_does_not_show_the_banner_for_other_errors():
    root, clock = _run_monitor_once("ERROR: Soft limit triggered")

    assert _banner_calls(root, clock) == []


@pytest.mark.parametrize("line", GATEWAY_NOTICES)
def test_show_sets_text_and_schedules_the_hide(banner, line):
    banner.show(line)

    assert banner.text == line
    assert banner.parent is Window
    assert banner._hide_event.is_triggered
    assert banner._hide_event.timeout == main_module.GATEWAY_NOTICE_SECONDS == 4


def test_second_notice_replaces_the_first_and_restarts_the_timer(banner):
    banner.show(GATEWAY_NOTICES[0])
    first = banner._hide_event

    banner.show(GATEWAY_NOTICES[1])

    assert banner.text == GATEWAY_NOTICES[1]
    assert not first.is_triggered
    assert banner._hide_event is not first
    assert banner._hide_event.is_triggered
    assert [w for w in Window.children if w is banner] == [banner]


def test_banner_hides_after_its_timeout(banner):
    with patch.object(main_module, "GATEWAY_NOTICE_SECONDS", 0.05):
        banner.show(GATEWAY_NOTICES[0])
    assert banner.parent is Window

    deadline = time.monotonic() + 2
    while banner.parent is not None and time.monotonic() < deadline:
        EventLoop.idle()

    assert banner.parent is None


def test_banner_is_a_plain_label_not_a_modal(banner):
    assert isinstance(banner, Label)
    assert not isinstance(banner, ModalView)


def test_banner_sits_above_an_open_modal(banner):
    modal = ModalView(size_hint=(0.5, 0.5))
    modal.open(animation=False)
    try:
        banner.show(GATEWAY_NOTICES[0])

        assert banner.parent is Window
        assert Window.children.index(banner) < Window.children.index(modal)
    finally:
        modal.dismiss(animation=False)


def test_new_notice_raises_the_banner_above_a_modal_opened_after_it(banner):
    banner.show(GATEWAY_NOTICES[0])
    modal = ModalView(size_hint=(0.5, 0.5))
    modal.open(animation=False)
    try:
        assert Window.children.index(modal) < Window.children.index(banner)

        banner.show(GATEWAY_NOTICES[1])

        assert Window.children.index(banner) < Window.children.index(modal)
    finally:
        modal.dismiss(animation=False)


def test_banner_sits_below_the_top_bar(banner):
    banner.show(GATEWAY_NOTICES[0])
    _settle()

    assert banner.top <= Window.height - main_module.dp(main_module.GATEWAY_NOTICE_TOP_DP)
    assert banner.height > 0
    assert banner.center_x == pytest.approx(Window.width / 2)


def _resize_window(system_size):
    Window.size = system_size
    deadline = time.monotonic() + 2
    while list(Window.system_size) != list(system_size) and time.monotonic() < deadline:
        EventLoop.idle()
    _settle()


def _expected_top():
    return Window.height - main_module.dp(main_module.GATEWAY_NOTICE_TOP_DP)


def test_banner_follows_a_window_resize_while_shown(banner):
    original = tuple(Window.system_size)
    try:
        banner.show(GATEWAY_NOTICES[0])
        banner.show(GATEWAY_NOTICES[1])
        top_before = banner.top

        _resize_window((700, 500))

        assert banner.top != pytest.approx(top_before)
        assert banner.top == pytest.approx(_expected_top())
        assert banner.center_x == pytest.approx(Window.width / 2)

        banner.hide()
        top_hidden = banner.top
        _resize_window(original)

        assert _expected_top() != pytest.approx(top_hidden)
        assert banner.top == pytest.approx(top_hidden)
    finally:
        _resize_window(original)


def test_touches_on_the_banner_reach_the_widget_below(banner):
    recorder = _TouchRecorder(size=Window.size, pos=(0, 0))
    Window.add_widget(recorder)
    try:
        banner.show(GATEWAY_NOTICES[0])
        _settle()
        x, y = banner.center
        assert Window.children.index(banner) < Window.children.index(recorder)
        assert banner.collide_point(x, y)

        touch = UnitTestTouch(x, y)
        touch.touch_down()
        touch.touch_move(x + 5, y)
        touch.touch_up()

        assert recorder.seen == ["down", "move", "up"]
    finally:
        Window.remove_widget(recorder)
