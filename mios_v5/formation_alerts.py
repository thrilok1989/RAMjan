"""Alerts for structure forming on a chart — a new high-volume pivot, or a new
Volume Order Block.

Pure by design: signatures and wording only. `vob_minimal` owns the per-chart
memory (what has already been seen) and the send, the same split every other
alert in this file follows.

Both are "formed once, then it exists" events, so the alert must fire on the
FIRST appearance of a thing and never again for the same thing. Deciding what is
new is a question about history, which the app holds — so this module only turns
one pivot or one zone into a stable signature (for the app to diff against its
memory) and into a message. It never decides on its own that something is new,
and it seeds nothing.

The high-volume pivot fields come from `volume_points.high_volume_pivots`
(`side`/`price`/`confirmed_at`/`norm`); the VOB fields from
`vob_minimal.analyze_vob_volume` (`role`/`lower`/`upper`/`status`). Neither is
recomputed here — one owner each (ARCHITECTURE_PRINCIPLES §1).
"""

from __future__ import annotations

from typing import Any, List, Mapping, Optional, Sequence, Set, Tuple

#: The charts a formation can appear on. VOB is drawn on the option legs only —
#: the NIFTY terminal panel carries the profile/POC, not order blocks — so the
#: app asks for VOB on CALL/PUT and for pivots on all three.
CHARTS = ("NIFTY", "CALL", "PUT")


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x else x


def diff(signatures: Sequence[Any],
         known: Optional[Set[Any]]) -> Tuple[List[Any], Set[Any]]:
    """The seed-or-diff rule, made pure so it can be tested without the app.

    `known` is the set of signatures already seen for one (chart, kind), or
    `None` the very first time it is observed. Returns `(to_alert, updated)`:

    * First observation (`known is None`) → **seed**: `to_alert` is empty and
      `updated` is the current set. The structure that already existed when the
      app loaded is remembered, never announced — this is what stops the alert
      re-emitting the session's history on every refresh.
    * Afterwards → the signatures not in `known`, in input order, and `updated`
      is `known` plus everything seen now.

    Order is preserved and duplicates within one batch collapse, so a pivot that
    appears twice in one list is alerted once.
    """
    cur = list(dict.fromkeys(signatures))       # de-dup, keep order
    if known is None:
        return [], set(cur)
    to_alert = [s for s in cur if s not in known]
    return to_alert, known | set(cur)


# ── high-volume pivots ─────────────────────────────────────────────────

def hvp_signature(pivot: Mapping[str, Any],
                  decimals: int = 0) -> Optional[Tuple[Any, ...]]:
    """A stable id for one high-volume pivot: side, price, and the bar it was
    confirmed on. `None` when it cannot be identified — skip it rather than
    alert a blank. `confirmed_at` is included so two pivots at the same price on
    different bars are two events, not one.
    """
    side = str(pivot.get("side") or "").upper()
    price = _f(pivot.get("price"))
    if not side or price is None:
        return None
    return (side, round(price, decimals), pivot.get("confirmed_at"))


def _qty(x: float) -> str:
    """Contracts, compactly: 85k, 1.2L."""
    if x >= 1e5:
        return f"{x / 1e5:.1f}L"
    if x >= 1e3:
        return f"{x / 1e3:.0f}k"
    return f"{x:.0f}"


def flow_line(chart: str, flow: Optional[Mapping[str, Any]]) -> str:
    """Who was probably behind a high-volume pivot, and which side is heavier.

    `flow` comes from the app (it owns the candles): `buy_pct` — the estimated
    buy share of the volume behind the pivot — and `ce_vol` / `pe_vol` over the
    last `window` bars across the ATM±1 legs. Any key may be missing; an empty
    string comes back when nothing is known.

    Honest about what it is: the buy/sell split is estimated from where each
    1-minute candle closed inside its range, not from tick data, so it is a lean,
    not a fact — and the line says so.

    Reading an OPTION's buy/sell needs the leg, because the same buying means
    opposite things: call buying is bullish, put buying is bearish; call
    selling/writing is bearish-or-capping, put selling/writing is bullish.
    """
    if not flow:
        return ""
    lines: List[str] = []
    bp = _f(flow.get("buy_pct"))
    if bp is not None:
        sp = 100.0 - bp
        if bp >= 60:
            lead, side = "BUY-led", "buy"
        elif bp <= 40:
            lead, side = "SELL-led", "sell"
        else:
            lead, side = "MIXED", "mixed"
        meaning = {
            ("CALL", "buy"): "call buying — bullish lean",
            ("CALL", "sell"): "call selling/writing — bearish or capping lean",
            ("PUT", "buy"): "put buying — bearish lean",
            ("PUT", "sell"): "put selling/writing — bullish lean",
        }.get((chart, side), "no clear side" if side == "mixed" else "")
        tail = f" — {meaning}" if meaning else ""
        lines.append(f"📊 Volume est.: <b>{lead}</b> "
                     f"({bp:.0f}% buy / {sp:.0f}% sell){tail}")
    ce, pe = _f(flow.get("ce_vol")), _f(flow.get("pe_vol"))
    if ce is not None and pe is not None and ce + pe > 0:
        w = int(flow.get("window") or 15)
        if pe <= 0:
            word = "CALL much heavier"
        elif ce <= 0:
            word = "PUT much heavier"
        else:
            r = ce / pe
            word = (f"CALL heavier ({r:.1f}×)" if r >= 1.2 else
                    f"PUT heavier ({1 / r:.1f}×)" if r <= 1 / 1.2 else "balanced")
        lines.append(f"⚖️ Call vs Put volume (last {w} min, ATM±1): "
                     f"<b>{word}</b> — CE {_qty(ce)} vs PE {_qty(pe)}")
    if not lines:
        return ""
    lines.append("<i>(estimated from 1-min candles, not tick data)</i>")
    return "\n" + "\n".join(lines)


def hvp_message(chart: str, label: Optional[str], pivot: Mapping[str, Any],
                decimals: int = 0, flow: Optional[Mapping[str, Any]] = None,
                more: int = 0) -> str:
    """One new pivot → the Telegram/alert text.

    `flow` (optional) adds the buy/sell lean and the call-vs-put volume; `more`
    says how many further new pivots were held back by the cooldown since the
    last alert. Both default to nothing, so the plain message is unchanged.
    """
    label = label or chart
    side = str(pivot.get("side") or "").upper()
    price = _f(pivot.get("price"))
    norm = _f(pivot.get("norm"))
    # a swing HIGH is overhead (resistance-side), a swing LOW underneath
    kind = "high" if side == "HIGH" else "low"
    icon = "🔺" if side == "HIGH" else "🔻"
    vol = f" on {norm:.1f}× volume" if norm is not None else ""
    price_s = "—" if price is None else f"₹{price:,.{decimals}f}"
    extra = (f"\n(+{int(more)} more high-volume pivot"
             f"{'s' if int(more) != 1 else ''} since the last alert)"
             if more and int(more) > 0 else "")
    from . import bias_ball as _bb
    return _bb.prefix(
        _bb.hvp_bias(chart, side),
        f"{icon} <b>New high-volume {kind} — {label}</b>\n"
        f"A high-volume swing {kind} formed at {price_s}{vol} — "
        f"a fresh level to watch."
        f"{flow_line(chart, flow)}{extra}")


# ── volume order blocks ────────────────────────────────────────────────

def vob_signature(zone: Mapping[str, Any]) -> Optional[Tuple[Any, ...]]:
    """A stable id for one VOB: its role and its band. `None` when the band
    cannot be read. Status is deliberately NOT in the signature — a zone that
    goes INTACT → BUILDING is the same block, not a new one."""
    role = str(zone.get("role") or zone.get("zone_type") or "").lower()
    lo = _f(zone.get("lower"))
    hi = _f(zone.get("upper"))
    if not role or lo is None or hi is None:
        return None
    return (role, round(lo, 2), round(hi, 2))


def vob_message(chart: str, label: Optional[str], zone: Mapping[str, Any],
                decimals: int = 2) -> str:
    """One new VOB → the Telegram/alert text."""
    label = label or chart
    role = str(zone.get("role") or zone.get("zone_type") or "").lower()
    # bullish block = support, bearish = resistance
    if role in ("support", "bullish"):
        icon, word = "🛡", "support"
    elif role in ("resistance", "bearish"):
        icon, word = "🧱", "resistance"
    else:
        icon, word = "🧊", role or "zone"
    lo = _f(zone.get("lower"))
    hi = _f(zone.get("upper"))
    status = str(zone.get("status") or "").upper()
    band = ("—" if lo is None or hi is None
            else f"₹{lo:,.{decimals}f}–₹{hi:,.{decimals}f}")
    tail = f" ({status})" if status else ""
    from . import bias_ball as _bb
    return _bb.prefix(
        _bb.vob_bias(chart, role),
        f"{icon} <b>New VOB {word} — {label}</b>\n"
        f"A volume order block formed at {band}{tail}.")
