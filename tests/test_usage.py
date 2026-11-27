"""Plan usage in both front-ends: the subscription reports windows, not money."""

import time
from types import SimpleNamespace

from tarjuman import Limits, Usage, Window

from diwan.commands import _usage
from diwan.present import fmt_plan, plan_detail

FIVE = Window(0.0, 1795804800, "allowed")
WEEK = Window(0.13, 1796360400, "allowed")


def test_the_status_line_names_both_windows():
    text, style = fmt_plan(Limits(FIVE, WEEK))
    assert text == "plan 5h 0% · 7d 13%"
    assert style == "dim"


def test_the_style_warms_up_as_a_window_fills():
    assert fmt_plan(Limits(Window(0.85, None, None), WEEK))[1] == "yellow"
    assert fmt_plan(Limits(FIVE, Window(0.96, None, None)))[1] == "red"


def test_a_window_without_a_number_still_shows():
    assert fmt_plan(Limits(Window(None, None, "allowed"), None))[0] == "plan 5h ?"


def test_the_detail_line_has_utilization_reset_and_status():
    lines = plan_detail(Limits(FIVE, WEEK)).splitlines()
    assert lines[0].startswith("5h: 0% used · resets ")
    assert lines[0].endswith("· allowed")
    reset = time.strftime("%a %H:%M", time.localtime(FIVE.reset))
    assert reset in lines[0]


def test_usage_command_reports_the_plan_instead_of_money():
    totals = Usage(input=12000, cache_read=9000, cache_write=0, output=400, reasoning=0,
                   cost=0.0181)
    session = SimpleNamespace(agent=SimpleNamespace(
        total=totals, provider=SimpleNamespace(limits=Limits(FIVE, WEEK))))
    reply = _usage(session, "")
    assert "7d 13%" not in reply.text          # the status line is the footer's job
    assert "7d: 13% used" in reply.text and "$0.0181" not in reply.text


def test_usage_command_keeps_the_cost_for_an_api_key_provider():
    totals = Usage(input=12000, cache_read=0, cache_write=0, output=400, reasoning=0,
                   cost=0.0181)
    session = SimpleNamespace(agent=SimpleNamespace(
        total=totals, provider=SimpleNamespace(limits=None)))
    reply = _usage(session, "")
    assert "$0.0181" in reply.text
