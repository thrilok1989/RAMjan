"""📐 Alerts when structure forms on a chart — a new high-volume pivot or a new
Volume Order Block.

The property that matters most is the seed rule: the structure already on the
chart when the app loads must NOT be announced — only what forms afterwards, and
each thing once. `diff` is the pure heart of that, so it is tested directly; the
wiring that feeds it is checked on the parse tree.
"""

from __future__ import annotations

import ast
import pathlib

from mios_v5 import formation_alerts as FA

_ROOT = pathlib.Path(__file__).resolve().parents[2]


# ── the seed-or-diff rule ──────────────────────────────────────────────

def test_first_observation_seeds_and_announces_nothing():
    """The pivots/zones already there at load are remembered, never sent."""
    to_alert, updated = FA.diff(["a", "b", "c"], None)
    assert to_alert == []
    assert updated == {"a", "b", "c"}


def test_after_seeding_only_the_new_ones_alert():
    _, known = FA.diff(["a", "b"], None)          # seed
    to_alert, updated = FA.diff(["a", "b", "c", "d"], known)
    assert to_alert == ["c", "d"]                 # order preserved
    assert updated == {"a", "b", "c", "d"}


def test_a_thing_alerts_once_then_never_again():
    _, k = FA.diff(["a"], None)
    new1, k = FA.diff(["a", "b"], k)
    new2, k = FA.diff(["a", "b"], k)              # b already alerted
    assert new1 == ["b"] and new2 == []


def test_a_duplicate_within_one_batch_collapses():
    _, k = FA.diff([], None)
    to_alert, _ = FA.diff(["x", "x"], k)
    assert to_alert == ["x"]


# ── high-volume pivot ──────────────────────────────────────────────────

def test_the_pivot_signature_is_stable_and_identifiable():
    p = {"side": "HIGH", "price": 24512.0, "confirmed_at": 88, "norm": 3.1}
    assert FA.hvp_signature(p) == ("HIGH", 24512, 88)
    # a leg keeps paise so two nearby premium pivots stay distinct
    assert FA.hvp_signature({"side": "LOW", "price": 118.25, "confirmed_at": 5},
                            decimals=2) == ("LOW", 118.25, 5)
    # unidentifiable → None, never a blank alert
    assert FA.hvp_signature({"price": 100}) is None
    assert FA.hvp_signature({"side": "HIGH"}) is None


def test_the_pivot_message_names_the_chart_price_and_volume():
    p = {"side": "LOW", "price": 118.25, "confirmed_at": 5, "norm": 3.4}
    msg = FA.hvp_message("PUT", "ATM PE 24450", p, decimals=2)
    assert "ATM PE 24450" in msg and "118.25" in msg
    assert "low" in msg.lower() and "3.4" in msg


# ── volume order block ─────────────────────────────────────────────────

def test_the_vob_signature_ignores_status_so_a_block_is_not_re_announced():
    """A block going INTACT → BUILDING is the same block, not a new one — so
    status must not be part of its identity, or every status flip would alert."""
    intact = {"role": "support", "lower": 118.0, "upper": 124.0, "status": "INTACT"}
    building = dict(intact, status="BUILDING")
    assert FA.vob_signature(intact) == FA.vob_signature(building)
    assert FA.vob_signature({"role": "support"}) is None   # no band → None


def test_the_vob_message_names_the_role_band_and_status():
    z = {"role": "resistance", "lower": 130.0, "upper": 138.5, "status": "BUILDING"}
    msg = FA.vob_message("CALL", "ATM CE 24450", z)
    assert "ATM CE 24450" in msg and "resistance" in msg
    assert "130" in msg and "138.5" in msg and "BUILDING" in msg


# ── purity ─────────────────────────────────────────────────────────────

def test_the_module_reads_no_app_state_and_recomputes_nothing():
    tree = ast.parse((_ROOT / "mios_v5" / "formation_alerts.py").read_text())
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module)
        elif isinstance(n, ast.Import):
            imported |= {a.name for a in n.names}
    assert not any("vob_minimal" in m or "streamlit" in m for m in imported)
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "session_state" not in attrs
    called = {getattr(c.func, "id", "") or getattr(c.func, "attr", "")
              for c in ast.walk(tree) if isinstance(c, ast.Call)}
    assert not ({"high_volume_pivots", "analyze_vob_volume"} & called)


# ── the wiring in vob_minimal ──────────────────────────────────────────

_SRC = (_ROOT / "vob_minimal.py").read_text()
_TREE = ast.parse(_SRC)


def _fn(name):
    return next(n for n in ast.walk(_TREE)
               if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(fn):
    return {getattr(c.func, "id", "") or getattr(c.func, "attr", "")
            for c in ast.walk(fn) if isinstance(c, ast.Call)}


def test_the_default_is_a_named_bool_constant_on_by_request():
    const = next(n for n in _TREE.body if isinstance(n, ast.Assign)
                 and any(getattr(t, "id", "") == "FORMATION_ALERTS_DEFAULT"
                         for t in n.targets))
    assert isinstance(const.value, ast.Constant) and const.value.value is True


def test_it_runs_after_v6_and_sends_to_telegram_seeding_first():
    assert "_notify_chart_formations" in _calls(_fn("_render_main_analyzer"))
    helper = _fn("_notify_chart_formations")
    calls = _calls(helper)
    assert "send_formation_alert" in calls             # → Telegram, as asked
    assert "diff" in calls                             # seed-or-diff rule used
    reads = {n.value for n in ast.walk(helper)
             if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert "_formation_alerts_on" in reads and "_formation_seen" in reads


def test_the_sidebar_toggle_reads_the_named_constant():
    checks = [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
              and getattr(n.func, "attr", "") == "checkbox"
              and any(isinstance(a, ast.Constant) and "HVP / VOB" in str(a.value)
                      for a in n.args)]
    assert checks, "no formation-alerts toggle"
    default = next((kw.value for kw in checks[0].keywords if kw.arg == "value"),
                   None)
    assert isinstance(default, ast.Name) and default.id == "FORMATION_ALERTS_DEFAULT"


def test_vob_formation_is_paused_by_default_but_gated_not_removed():
    """The owner paused the VOB formation alert — off by default, gated on a
    session flag so it can be re-enabled. HVP formation is NOT gated by it."""
    const = next(n for n in _TREE.body if isinstance(n, ast.Assign)
                 and any(getattr(t, "id", "") == "VOB_FORMATION_ALERTS_DEFAULT"
                         for t in n.targets))
    assert isinstance(const.value, ast.Constant) and const.value.value is False
    helper = _fn("_notify_chart_formations")
    consts = {n.value for n in ast.walk(helper)
              if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert "_vob_formation_on" in consts
    # both emits still present in source (hvp always, vob gated)
    seg = ast.get_source_segment(_SRC, helper) or ""
    assert "'hvp'" in seg and "'vob'" in seg


# ── where the formation note is delivered ──────────────────────────────
# The owner asked for these on the SECOND Telegram account. `vob_minimal`
# imports streamlit at module scope, so the router is lifted out by source and
# run against stubs — behaviour, not just shape.

def _router(alert_configured=True):
    """`send_formation_alert` with its sends stubbed. Returns (fn, log)."""
    src = ast.get_source_segment(_SRC, _fn("send_formation_alert"))
    log = []
    ns = {
        "TELEGRAM_ALERT_BOT_TOKEN": "tok" if alert_configured else "",
        "TELEGRAM_ALERT_CHAT_ID": "chat" if alert_configured else "",
        "send_telegram_alert_bot": lambda m: log.append(("alert_bot", m)),
        "send_discord_message": lambda m, force=False: log.append(("discord", m)),
        "send_telegram_message_sync": lambda m, force=False: log.append(("main_bot", m)),
    }
    exec(compile(src, "<router>", "exec"), ns)
    return ns["send_formation_alert"], log


def test_the_formation_note_goes_to_the_alert_bot_not_the_main_one():
    fn, log = _router()
    fn("📐 new HVP")
    assert ("alert_bot", "📐 new HVP") in log
    assert not any(where == "main_bot" for where, _ in log)


def test_discord_still_gets_its_copy_exactly_once():
    """Only the Telegram destination moved — the Discord mirror is unchanged,
    and must not double up now that two senders could each post it."""
    fn, log = _router()
    fn("📐 new HVP")
    assert [w for w, _ in log].count("discord") == 1


def test_an_unconfigured_alert_bot_falls_back_instead_of_dropping():
    """A note the owner asked for must not vanish because a secret is missing.
    The main-bot path posts to Discord itself, so this must not post twice."""
    fn, log = _router(alert_configured=False)
    fn("📐 new HVP")
    assert log == [("main_bot", "📐 new HVP")]


# ── buy/sell lean + call-vs-put volume in the pivot message ─────────────

def _piv(**kw):
    p = {"side": "HIGH", "price": 206.0, "confirmed_at": 9, "norm": 4.9, "index": 4}
    p.update(kw)
    return p


def test_message_is_unchanged_when_no_flow_is_given():
    plain = FA.hvp_message("CALL", "ATM CE 25800", _piv(), decimals=2)
    assert "Volume est." not in plain and "Call vs Put" not in plain
    assert "more high-volume" not in plain


def test_call_buying_reads_bullish_and_put_buying_reads_bearish():
    call = FA.hvp_message("CALL", "ATM CE 25750", _piv(),
                          flow={"buy_pct": 72, "ce_vol": 160000, "pe_vol": 100000,
                                "window": 15})
    assert "BUY-led" in call and "72% buy / 28% sell" in call
    assert "call buying — bullish lean" in call
    assert "CALL heavier (1.6×)" in call and "CE 1.6L vs PE 1.0L" in call
    put = FA.hvp_message("PUT", "ATM PE 25750", _piv(), flow={"buy_pct": 72})
    assert "put buying — bearish lean" in put


def test_selling_on_each_leg_reads_the_opposite_way():
    assert "call selling/writing — bearish or capping" in FA.flow_line("CALL", {"buy_pct": 25})
    assert "put selling/writing — bullish lean" in FA.flow_line("PUT", {"buy_pct": 25})
    assert "MIXED" in FA.flow_line("CALL", {"buy_pct": 50})
    assert "no clear side" in FA.flow_line("CALL", {"buy_pct": 50})


def test_put_heavier_and_balanced_and_missing_data():
    assert "PUT heavier (2.0×)" in FA.flow_line(
        "CALL", {"ce_vol": 50000, "pe_vol": 100000, "window": 15})
    assert "balanced" in FA.flow_line("CALL", {"ce_vol": 100000, "pe_vol": 105000})
    assert FA.flow_line("CALL", None) == "" and FA.flow_line("CALL", {}) == ""


def test_the_estimate_is_labelled_as_an_estimate():
    assert "not tick data" in FA.flow_line("CALL", {"buy_pct": 70})


def test_held_back_pivots_are_counted_in_the_next_message():
    m = FA.hvp_message("CALL", "ATM CE 25750", _piv(), more=3)
    assert "+3 more high-volume pivots since the last alert" in m
    assert "+1 more high-volume pivot since" in FA.hvp_message(
        "CALL", "ATM CE 25750", _piv(), more=1)


# ── the notifier: ATM roll, quality floor, cooldown (run the real source) ──

class _State(dict):
    pass


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t


def _notifier():
    ns_state = _State({"_formation_alerts_on": True})
    sent, clock = [], _Clock()

    class _St:
        session_state = ns_state

    ns = {
        "st": _St, "time": clock,
        "FORMATION_ALERTS_DEFAULT": True, "VOB_FORMATION_ALERTS_DEFAULT": False,
        "FORMATION_HVP_MIN_NORM": 3.0, "FORMATION_ALERT_COOLDOWN_S": 60,
        "send_formation_alert": lambda m: sent.append(m),
        "_hvp_flow_context": lambda *a, **k: {},
    }
    exec(compile(ast.get_source_segment(_SRC, _fn("_notify_chart_formations")),
                 "<notifier>", "exec"), ns)
    return ns["_notify_chart_formations"], ns_state, sent, clock


def _profiles(label, pivots):
    return {"call_label": label, "put_label": "ATM PE 25750",
            "CALL": {"hv_points": pivots}, "PUT": {"hv_points": []},
            "NIFTY": {"hv_points": []}}


def _pv(i, norm=4.0, price=None):
    return {"side": "HIGH", "price": price or 200.0 + i, "confirmed_at": i + 5,
            "norm": norm, "index": i}


def test_the_first_sight_seeds_silently_then_a_new_strong_pivot_alerts():
    fn, state, sent, clock = _notifier()
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1), _pv(2)])
    fn()
    assert sent == []                                   # seeded, not announced
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1), _pv(2), _pv(3)])
    fn()
    assert len(sent) == 1 and "ATM CE 25750" in sent[0]


def test_an_atm_roll_does_not_replay_the_new_strikes_history():
    """The burst: CE 25750 → CE 25800 made a whole day of pivots look new."""
    fn, state, sent, clock = _notifier()
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1), _pv(2)])
    fn()
    history = [_pv(i, norm=4.5, price=300.0 + i) for i in range(10)]
    state["_leg_profiles"] = _profiles("ATM CE 25800", history)
    fn()
    assert sent == [], "a new strike's existing pivots must seed, not alert"
    state["_leg_profiles"] = _profiles("ATM CE 25800", history + [_pv(11, price=400.0)])
    fn()
    assert len(sent) == 1                               # only the genuinely new one


def test_weak_pivots_are_drawn_but_not_alerted():
    fn, state, sent, clock = _notifier()
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1)])
    fn()
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1), _pv(2, norm=2.4)])
    fn()
    assert sent == []


def test_the_cooldown_holds_alerts_back_and_counts_them_into_the_next():
    fn, state, sent, clock = _notifier()
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1)])
    fn()
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1), _pv(2)])
    fn()
    assert len(sent) == 1
    clock.t += 20
    state["_leg_profiles"] = _profiles("ATM CE 25750", [_pv(1), _pv(2), _pv(3), _pv(4)])
    fn()
    assert len(sent) == 1                               # inside the cooldown
    clock.t += 61
    state["_leg_profiles"] = _profiles(
        "ATM CE 25750", [_pv(1), _pv(2), _pv(3), _pv(4), _pv(5, norm=4.9)])
    fn()
    assert len(sent) == 2
    assert "+2 more high-volume pivots" in sent[1]      # the two held + none lost


def test_the_pivot_seen_key_includes_the_leg_label():
    seg = ast.get_source_segment(_SRC, _fn("_notify_chart_formations"))
    assert 'f"{kind}:{chart}:{labels.get(chart)}"' in seg


# ── the flow context helper (real source, real order-flow maths) ─────────

def _flow_ctx(legs):
    import pandas as pd  # noqa: F401
    from indicators import order_flow as _of

    class _St:
        session_state = {"_atm_leg_dfs": legs}

    ns = {"st": _St, "_of": _of}
    exec(compile(ast.get_source_segment(_SRC, _fn("_hvp_flow_context")),
                 "<flow>", "exec"), ns)
    return ns["_hvp_flow_context"]


def _leg(n=30, close_at_high=True):
    import pandas as pd
    rows = []
    for k in range(n):
        lo, hi = 100.0 + k * 0.1, 103.0 + k * 0.1
        c = hi if close_at_high else lo
        rows.append({"open": (lo + hi) / 2, "high": hi, "low": lo, "close": c,
                     "volume": 1000.0})
    return pd.DataFrame(rows)


def test_closing_at_the_high_reads_buy_led_and_at_the_low_sell_led():
    buy = _flow_ctx({"ATM CE 25750": _leg(close_at_high=True)})(
        "CALL", "ATM CE 25750", {"side": "HIGH", "price": 103.0 + 12 * 0.1, "index": 12})
    sell = _flow_ctx({"ATM CE 25750": _leg(close_at_high=False)})(
        "CALL", "ATM CE 25750", {"side": "HIGH", "price": 103.0 + 12 * 0.1, "index": 12})
    assert buy["buy_pct"] == 100 and sell["buy_pct"] == 0


def test_a_pivot_that_cannot_be_matched_gets_no_buy_sell_guess():
    got = _flow_ctx({"ATM CE 25750": _leg()})(
        "CALL", "ATM CE 25750", {"side": "HIGH", "price": 999.0, "index": 12})
    assert "buy_pct" not in got


def test_call_and_put_volume_are_summed_across_the_current_legs():
    legs = {"ATM CE 25750": _leg(), "ATM+1 CE 25800": _leg(),
            "ATM PE 25750": _leg()}
    got = _flow_ctx(legs)("CALL", "ATM CE 25750",
                          {"side": "HIGH", "price": 103.0 + 12 * 0.1, "index": 12})
    assert got["ce_vol"] == 2 * 15 * 1000.0 and got["pe_vol"] == 15 * 1000.0
    assert got["window"] == 15
    only_calls = _flow_ctx({"ATM CE 25750": _leg()})(
        "CALL", "ATM CE 25750", {"side": "HIGH", "price": 999.0, "index": 3})
    assert "ce_vol" not in only_calls                   # needs both sides to compare
