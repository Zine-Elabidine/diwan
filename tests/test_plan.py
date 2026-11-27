"""The last plan windows are kept across runs so a one-shot can refuse before retrying."""

import time

from tarjuman import Limits, Window
from tarjuman.fake import Fake

from diwan import plan
from diwan.agent import Agent
from diwan.log import Log
from diwan.tools import default_tools
from helpers import say

FUTURE = int(time.time()) + 3600
PAST = int(time.time()) - 3600


def test_windows_survive_a_restart(tmp_path):
    plan.save("claude-code", Limits(Window(0.2, FUTURE, "allowed"),
                                    Window(0.13, FUTURE, "allowed")))
    got = plan.saved("claude-code")
    assert got.five_hour.utilization == 0.2 and got.weekly.reset == FUTURE
    assert plan.saved("other") is None


def test_a_spent_window_blocks_with_its_reset_time():
    plan.save("claude-code", Limits(Window(1.0, FUTURE, "rejected"), None))
    why = plan.blocked("claude-code")
    assert "5h window is spent" in why
    assert time.strftime("%a %H:%M", time.localtime(FUTURE)) in why


def test_a_window_that_already_reset_does_not_block():
    plan.save("claude-code", Limits(Window(1.0, PAST, "rejected"), None))
    assert plan.blocked("claude-code") is None


def test_an_allowed_plan_never_blocks():
    plan.save("claude-code", Limits(Window(0.9, FUTURE, "allowed"),
                                    Window(0.5, FUTURE, "allowed")))
    assert plan.blocked("claude-code") is None


def test_nothing_saved_never_blocks(tmp_path):
    assert plan.blocked("claude-code") is None


def test_a_rejected_window_without_a_reset_does_not_block():
    plan.save("claude-code", Limits(Window(1.0, None, "rejected"), None))
    assert plan.blocked("claude-code") is None   # nothing to wait for: try anyway


def test_the_agent_records_the_windows_after_a_turn(tmp_path):
    fake = Fake([say("hello")])
    fake.limits = Limits(Window(0.4, FUTURE, "allowed"), Window(0.1, FUTURE, "allowed"))
    log = Log.new(cwd=str(tmp_path))
    a = Agent(fake, "m", log, default_tools(), "sys", sleep=lambda s: None)
    ended = a.turn("hi")
    assert ended.plan is not None and ended.plan.five_hour.utilization == 0.4
    assert plan.saved(fake.provider).five_hour.utilization == 0.4


def test_a_provider_without_windows_writes_nothing(tmp_path):
    log = Log.new(cwd=str(tmp_path))
    a = Agent(Fake([say("hi")]), "m", log, default_tools(), "sys", sleep=lambda s: None)
    a.turn("hi")
    assert plan.saved("fake") is None
