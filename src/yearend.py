"""The 30 December 2026 year-end publication: audit of the 5 December call and 2027 curve pricing.

Everything here is arithmetic on ``research/thesis_snapshot_2026-12-30.json`` and the saved
5 December and 5 November reports, so the publication reproduces offline and later prices
cannot change it.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from src import formatting as f
from src.copom import CDI_SPREAD, average_cdi, business_days, contract_dv01, contract_value, expiry_pnl, forwards, zero_rate
from src.fiscal import mark

AS_OF = '2026-12-30'
PREVIOUS_DAY = '2026-12-04'
COPOM_DAY = '2026-12-09'
NOV_DAY = '2026-11-04'
DV01_TARGET = 1000.0
HALF_DV01 = 500.0
PAY_TRIGGER_F28 = 13.00
RECEIVE_TRIGGER_F29 = 14.00
CARRY_QUARTER_DU = 63  # about three months


def step_average_cdi(
    initial_selic: float,
    steps: list[tuple[date, float]],
    start: date,
    end: date,
    holidays: set[date],
    spread: float = CDI_SPREAD,
) -> float:
    """Annualised average overnight CDI along a meeting-by-meeting Selic step path.

    Each tuple in ``steps`` is ``(effective_date, new_selic_target)`` where the new target
    applies from the business day after each Copom decision. Counts exact B3 business days
    in ``[start, end)``.
    """

    ordered = sorted(steps)
    log_sum = 0.0
    du = 0
    day = start
    while day < end:
        if day.weekday() < 5 and day not in holidays:
            rate = initial_selic
            for eff, new_rate in ordered:
                if day >= eff:
                    rate = new_rate
                else:
                    break
            log_sum += math.log(1 + (rate - spread) / 100) / 252
            du += 1
        day += timedelta(days=1)
    if du == 0:
        raise ValueError('empty business-day window')
    return (math.exp(log_sum * 252 / du) - 1) * 100


def step_path_points(
    start: date,
    initial_selic: float,
    steps: list[tuple[date, float]],
    end: date,
) -> list[list[Any]]:
    """Piecewise-flat Selic coordinates for plotting, strictly increasing in date."""

    points: list[list[Any]] = [[start.isoformat(), initial_selic]]
    current = initial_selic
    for eff, new_rate in sorted(steps):
        if eff <= start or eff > end:
            if eff <= start:
                current = new_rate
                points[0][1] = current
            continue
        before = eff - timedelta(days=1)
        if before.isoformat() > points[-1][0]:
            points.append([before.isoformat(), current])
        points.append([eff.isoformat(), new_rate])
        current = new_rate
    if end.isoformat() > points[-1][0]:
        points.append([end.isoformat(), current])
    return points


def forward_cdi(rate_short: float, du_short: int, rate_long: float, du_long: int) -> float:
    """Implied annualised forward CDI between two DI maturities (252 business-day base)."""

    if du_long <= du_short:
        raise ValueError('long maturity must exceed short maturity')
    ratio = ((1 + rate_long / 100) ** (du_long / 252)) / ((1 + rate_short / 100) ** (du_short / 252))
    return (ratio ** (252 / (du_long - du_short)) - 1) * 100


def payer_carry_bp(rate: float, du: int, horizon_du: int, cdi: float) -> float:
    """Carry in entry-DV01 basis points for paying ``rate`` (tomar) over ``horizon_du`` at a flat yield.

    Positive when the contract trades below CDI: the payer's funded PU grows faster than the
    unmodified contract PU rolling closer to par.
    """

    pu0 = contract_value(rate, du)
    pu1 = contract_value(rate, du - horizon_du)
    dv01 = contract_dv01(rate, du)
    return (pu0 * (1 + cdi / 100) ** (horizon_du / 252) - pu1) / dv01


def payer_roll_bp(rate: float, du: int, horizon_du: int, roll_shift_pp: float) -> float:
    """Roll-down/up P&L in entry-DV01 basis points for paying ``rate`` when aging shifts yield by ``roll_shift_pp``."""

    pu_flat = contract_value(rate, du - horizon_du)
    pu_rolled = contract_value(rate + roll_shift_pp, du - horizon_du)
    dv01 = contract_dv01(rate, du)
    return (pu_flat - pu_rolled) / dv01


def debt_stabilizing_primary(dbgg_pct: float, real_rate_pct: float, real_gdp_pct: float) -> float:
    """Primary surplus (% of GDP) required to keep gross debt/GDP constant: ``((r - g)/(1 + g)) * d``."""

    r = real_rate_pct / 100
    g = real_gdp_pct / 100
    return ((r - g) / (1 + g)) * dbgg_pct


def build_yearend(snapshot: dict[str, Any], fiscal: dict[str, Any], copom: dict[str, Any]) -> dict[str, Any]:
    """Build the 30 December 2026 report from frozen inputs and saved earlier publications."""

    cutoff = snapshot['market_cutoff']
    start = date.fromisoformat(cutoff)
    series = snapshot['series']
    press = snapshot['press']
    decision = snapshot['copom']
    fed = snapshot['fed']
    macro = snapshot['macro_official']
    fdetail = snapshot['focus_detail']
    holidays = {date.fromisoformat(d) for d in snapshot['holidays_b3']}

    curves = {d: curve for d, curve in snapshot['anbima_ettj']['curves'].items() if d <= cutoff}
    today = curves[cutoff]
    fixed = {int(k): v for k, v in today['fixed_rate'].items()}

    # -- Policy, calendar & meeting-by-meeting Focus -------------------------
    selic = decision['selic']
    cdi = selic - CDI_SPREAD
    focus_annual = {
        key: {int(y): v for y, v in series[key]['values_by_reference_year'].items()}
        for key in ('focus_selic', 'focus_ipca', 'focus_fx')
    }
    focus_date = fdetail['latest_date']
    focus_m_now = fdetail['selic_by_meeting'][focus_date]
    focus_m_prev = fdetail['selic_by_meeting'][fdetail['previous_date']]

    cal_2027 = [(row['code'], date.fromisoformat(row['effective'])) for row in decision['calendar_2027']]
    cal_2028 = [(row['code'], date.fromisoformat(row['effective'])) for row in decision['calendar_2028_approx']]
    steps_2027_now = [(eff, focus_m_now[code]) for code, eff in cal_2027]
    steps_2028_now = [(eff, focus_m_now[code]) for code, eff in cal_2028]
    steps_all_now = steps_2027_now + steps_2028_now
    steps_2027_prev = [(eff, focus_m_prev[code]) for code, eff in cal_2027]

    # -- DI contracts & ANBIMA cross-check -----------------------------------
    di = press['di_futures']
    r28 = di[cutoff]['jan28']
    r29 = di[cutoff]['jan29']
    r31 = di[cutoff]['jan31']
    r35 = di[cutoff]['jan35']
    r37 = di[cutoff]['jan37']
    r28_prev = fiscal['contract']['rate']
    r28_nov = copom['contract']['rate']
    r29_prev_settle = di['2026-12-04_settlement']['jan29']
    r35_prev = fiscal['contract']['jan35']
    r28_copom_settle = di['2026-12-09_settlement']['jan28']
    r28_copom_close = di['2026-12-09']['jan28']
    r28_intraday_high = di['2026-12-08_intraday_high']['jan28']
    r28_settle = di['2026-12-28_settlement']['jan28']
    r29_settle = di['2026-12-28_settlement']['jan29']

    mat28 = date.fromisoformat(di['maturity_jan28'])
    mat29 = date.fromisoformat(di['maturity_jan29'])
    mat35 = date.fromisoformat(di['maturity_jan35'])
    du28 = business_days(start, mat28, holidays)
    du29 = business_days(start, mat29, holidays)
    du35 = business_days(start, mat35, holidays)

    dv01_28 = contract_dv01(r28, du28)
    dv01_29 = contract_dv01(r29, du29)
    n28 = round(DV01_TARGET / dv01_28)
    n29 = round(DV01_TARGET / dv01_29)

    # -- Core quantitative discovery: straight-line bias vs step path --------
    sl_anchors = [(start, selic)] + [(date(y, 12, 31), v) for y, v in sorted(focus_annual['focus_selic'].items()) if date(y, 12, 31) > start]
    sl_jan28 = average_cdi(sl_anchors, start, mat28)
    step_jan28 = step_average_cdi(selic, steps_2027_now, start, mat28, holidays)
    step_jan28_prev = step_average_cdi(selic, steps_2027_prev, date.fromisoformat(PREVIOUS_DAY), mat28, holidays)
    sl_bias_jan28_bp = (step_jan28 - sl_jan28) * 100

    sl_jan29 = average_cdi(sl_anchors, start, mat29)
    step_jan29 = step_average_cdi(selic, steps_all_now, start, mat29, holidays)
    sl_bias_jan29_bp = (step_jan29 - sl_jan29) * 100

    # Implied 2028 forward (Jan28 -> Jan29) and approximate-calendar sensitivity
    fwd_2028_market = forward_cdi(r28, du28, r29, du29)
    fwd_2028_anbima = forward_cdi(zero_rate(fixed, du28), du28, zero_rate(fixed, du29), du29)
    focus_2028_step = step_average_cdi(steps_2027_now[-1][1], steps_2028_now, mat28, mat29, holidays)
    focus_2028_plus7 = step_average_cdi(
        steps_2027_now[-1][1], [(eff + timedelta(days=7), rate) for eff, rate in steps_2028_now], mat28, mat29, holidays
    )
    focus_2028_minus7 = step_average_cdi(
        steps_2027_now[-1][1], [(eff - timedelta(days=7), rate) for eff, rate in steps_2028_now], mat28, mat29, holidays
    )
    calendar_2028_shift_7d_bp = max(abs(focus_2028_plus7 - focus_2028_step), abs(focus_2028_minus7 - focus_2028_step)) * 100
    gap_2027_step_pp = r28 - step_jan28
    gap_2027_sl_pp = r28 - sl_jan28
    gap_2027_prev_step_pp = r28_prev - step_jan28_prev
    gap_2029_step_pp = r29 - step_jan29
    gap_2028_fwd_pp = fwd_2028_market - focus_2028_step

    # Market forwards for the hero chart (ANBIMA zero curve, 29 Dec vs 4 Dec)
    fwds_now = forwards(fixed)
    fwds_prev = fiscal['priced']['forwards']
    end_2028 = (date(2028, 12, 31) - start).days / 365.25
    market_pts = [(0.0, selic)] + [((row['from_du'] + row['to_du']) / 2 / 252, row['selic_equivalent']) for row in fwds_now]
    market_end_2028 = next(
        r0 + (r1 - r0) * (end_2028 - t0) / (t1 - t0)
        for (t0, r0), (t1, r1) in zip(market_pts, market_pts[1:])
        if t0 <= end_2028 <= t1
    )
    survey_step_points = step_path_points(start, selic, steps_all_now, date(2028, 12, 31))

    # -- Curve decomposition (4 Dec -> 29 Dec, official ANBIMA) --------------
    prev_curve = fiscal['curve']
    # Extract 4 Dec 1y, 2y, 5y from fiscal['curve']['fixed'] + fiscal real/be, and 29 Dec from today
    real_2y, be_2y = today['real_rate']['504'], today['implied_inflation']['504']
    d_real_2y = real_2y - prev_curve['real_2y']
    d_be_2y = be_2y - prev_curve['breakeven_2y']
    real_share_2y = d_real_2y / (d_real_2y + d_be_2y) * 100

    real_5y, be_5y = today['real_rate']['1260'], today['implied_inflation']['1260']
    real_10y = today['real_rate']['2520']
    fixed_1y_prev = prev_curve['fixed']['252']
    fixed_5y_prev = prev_curve['fixed']['1260']

    # -- Carry & roll (quarter = 63 du, exact entry-DV01 basis) --------------
    carry_pay_f28_3m = payer_carry_bp(r28, du28, CARRY_QUARTER_DU, cdi)
    roll_shift_f28 = zero_rate(fixed, du28 - CARRY_QUARTER_DU) - zero_rate(fixed, du28)
    roll_pay_f28_3m = payer_roll_bp(r28, du28, CARRY_QUARTER_DU, roll_shift_f28)
    carry_rec_f29_3m = -payer_carry_bp(r29, du29, CARRY_QUARTER_DU, cdi)
    roll_shift_f29 = zero_rate(fixed, du29 - CARRY_QUARTER_DU) - zero_rate(fixed, du29)
    roll_rec_f29_3m = -payer_roll_bp(r29, du29, CARRY_QUARTER_DU, roll_shift_f29)
    carry_pay_f35_3m = payer_carry_bp(r35, du35, CARRY_QUARTER_DU, cdi)

    # -- Audit of 5 Nov & 5 Dec plans (expired 9 Dec, marked to 9 Dec & 29 Dec) -
    plan_contracts = copom['plan']['contracts']  # 116 contracts
    floor = copom['plan']['entry_floor']         # 14.00%
    audit_nov_to_expiry = mark(r28_nov, date.fromisoformat(NOV_DAY), r28_copom_settle, date.fromisoformat(COPOM_DAY), plan_contracts, cdi, holidays, mat28)
    audit_nov_to_cutoff = mark(r28_nov, date.fromisoformat(NOV_DAY), r28, start, plan_contracts, cdi, holidays, mat28)
    audit_dec_to_cutoff = mark(r28_prev, date.fromisoformat(PREVIOUS_DAY), r28, start, plan_contracts, cdi, holidays, mat28)

    # -- Payoff asymmetry across 4 2027-2028 macro regimes -------------------
    regimes = [
        (
            'recession',
            [(date(2027, 1, 28), 13.75), (date(2027, 3, 18), 13.50), (date(2027, 4, 29), 13.00), (date(2027, 6, 17), 12.50),
             (date(2027, 8, 5), 12.00), (date(2027, 9, 23), 11.75), (date(2027, 10, 28), 11.50), (date(2027, 12, 9), 11.25)],
            [(date(2028, 1, 27), 11.00), (date(2028, 3, 16), 10.75), (date(2028, 5, 4), 10.50), (date(2028, 6, 22), 10.25),
             (date(2028, 8, 3), 10.00), (date(2028, 9, 21), 9.75), (date(2028, 11, 2), 9.75), (date(2028, 12, 14), 9.75)],
        ),
        ('focus', steps_2027_now, steps_2028_now),
        (
            'hold',
            [(eff, 13.75) for _, eff in cal_2027],
            [(date(2028, 1, 27), 13.50), (date(2028, 3, 16), 13.25), (date(2028, 5, 4), 13.00), (date(2028, 6, 22), 12.75),
             (date(2028, 8, 3), 12.50), (date(2028, 9, 21), 12.50), (date(2028, 11, 2), 12.50), (date(2028, 12, 14), 12.50)],
        ),
        (
            'hike',
            [(date(2027, 1, 28), 13.75), (date(2027, 3, 18), 14.00), (date(2027, 4, 29), 14.25), (date(2027, 6, 17), 14.25),
             (date(2027, 8, 5), 14.25), (date(2027, 9, 23), 14.25), (date(2027, 10, 28), 14.25), (date(2027, 12, 9), 14.25)],
            [(date(2028, 1, 27), 14.25), (date(2028, 3, 16), 14.00), (date(2028, 5, 4), 14.00), (date(2028, 6, 22), 13.75),
             (date(2028, 8, 3), 13.75), (date(2028, 9, 21), 13.50), (date(2028, 11, 2), 13.50), (date(2028, 12, 14), 13.50)],
        ),
    ]
    scenarios = []
    for key, s27, s28 in regimes:
        avg28 = step_average_cdi(selic, s27, start, mat28, holidays)
        avg29 = step_average_cdi(selic, s27 + s28, start, mat29, holidays)
        scenarios.append({
            'key': key,
            'end_2027': s27[-1][1],
            'end_2028': s28[-1][1],
            'fair_jan28': avg28,
            'fair_jan29': avg29,
            'pay_jan28_bp': (avg28 - r28) * 100,
            'pay_jan28_pnl_brl': -expiry_pnl(r28, du28, n28, avg28),
            'rec_jan29_bp': (r29 - avg29) * 100,
            'rec_jan29_pnl_brl': expiry_pnl(r29, du29, n29, avg29),
        })

    # -- Debt-stabilizing primary balance math -------------------------------
    dbgg_nov = macro['dbgg_gdp_nov']
    gdp_2027_focus = fdetail['gdp_annual'][focus_date]['2027']
    p_star_2027 = debt_stabilizing_primary(dbgg_nov, real_5y, gdp_2027_focus)
    p_star_lr = debt_stabilizing_primary(dbgg_nov, real_10y, 2.0)
    p_star_optimistic = debt_stabilizing_primary(dbgg_nov, 5.5, 2.0)

    # -- Q1 2027 watch triggers ----------------------------------------------
    pay_f28_carry_3m_trigger = payer_carry_bp(PAY_TRIGGER_F28, du28, CARRY_QUARTER_DU, cdi)
    rec_f29_carry_3m_trigger = -payer_carry_bp(RECEIVE_TRIGGER_F29, du29, CARRY_QUARTER_DU, cdi)
    rec_f29_fwd28_at_hold = forward_cdi(cdi, du28, RECEIVE_TRIGGER_F29, du29)

    # -- FX, U.S. rates & commodities (strictly <= cutoff) -------------------
    ptax = {d: v for d, v in snapshot['history']['ptax'] if d <= cutoff}
    ptax_win = {d: v for d, v in ptax.items() if PREVIOUS_DAY < d <= cutoff}
    ptax_high_day = max(ptax_win, key=ptax_win.get)
    ptax_low_day = min(ptax_win, key=ptax_win.get)
    fed_mid = (fed['lower'] + fed['upper']) / 2
    monthly_carry = (((1 + selic / 100) / (1 + fed_mid / 100)) ** (1 / 12) - 1) * 100
    annual_fx_breakeven = ((1 + selic / 100) / (1 + fed_mid / 100) - 1) * 100

    brent = {d: v for d, v in snapshot['history']['brent'] if d <= cutoff}
    brent_day = max(brent)
    brl_bbl = brent[brent_day] * ptax[brent_day]
    old_oil = fiscal['oil']

    us2y = {d: v for d, v in snapshot['history']['us_2y'] if d <= cutoff}
    us_day = max(us2y)
    us10y = series['us_10_year_treasury']['value']

    comms = snapshot['commodities']

    return {
        'schema_version': 1,
        'id': AS_OF,
        'as_of': AS_OF,
        'data_as_of': cutoff,
        'status': 'no_position',
        'inputs_file': 'research/thesis_snapshot_2026-12-30.json',
        'previous_file': 'research/fiscal_2026-12-05.json',
        'earlier_file': 'research/copom_2026-11-05.json',
        'decision': {
            'meeting': decision['meeting'],
            'date': decision['decision_date'],
            'minutes': decision['minutes_date'],
            'rpm': decision['rpm_date'],
            'selic': selic,
            'cdi': cdi,
            'vote_for': decision['vote_for'],
            'vote_against': decision['vote_against'],
            'projections': decision['projections'],
            'gdp_projections': decision['gdp_projections'],
            'fx_assumption': decision['fx_assumption'],
            'previous_fx_assumption': decision['previous_fx_assumption'],
            'target': decision['target'],
            'ceiling': decision['ceiling'],
            'next_meeting': decision['next_meeting'],
            'next_minutes': decision['next_minutes'],
        },
        'fed': {
            'date': fed['decision_date'],
            'lower': fed['lower'],
            'upper': fed['upper'],
            'midpoint': fed_mid,
            'hike_bp': fed['hike_bp'],
            'vote_for': fed['vote_for'],
            'vote_against': fed['vote_against'],
            'sep_2027_median': fed['sep_2027_median'],
            'sep_2027_previous': fed['sep_2027_previous'],
            'next_meeting': fed['next_meeting'],
        },
        'contracts': {
            'jan28': {
                'ticker': 'DI1F28', 'maturity': mat28.isoformat(), 'business_days': du28,
                'rate': r28, 'previous_settlement': r28_settle, 'anbima_interpolated': zero_rate(fixed, du28),
                'previous_note': r28_prev, 'nov_note': r28_nov,
                'copom_settlement': r28_copom_settle, 'copom_close': r28_copom_close, 'dec8_intraday_high': r28_intraday_high,
                'fall_since_dec_bp': (r28_prev - r28) * 100, 'fall_since_nov_bp': (r28_nov - r28) * 100,
                'dv01_per_contract': dv01_28, 'contracts_for_1k': n28,
                'payer_carry_3m_bp': carry_pay_f28_3m, 'payer_roll_3m_bp': roll_pay_f28_3m,
                'payer_total_3m_bp': carry_pay_f28_3m + roll_pay_f28_3m,
            },
            'jan29': {
                'ticker': 'DI1F29', 'maturity': mat29.isoformat(), 'business_days': du29,
                'rate': r29, 'previous_settlement': r29_settle, 'anbima_interpolated': zero_rate(fixed, du29),
                'previous_settlement_dec4': r29_prev_settle, 'copom_settlement': di['2026-12-09_settlement']['jan29'],
                'fall_since_dec4_bp': (r29_prev_settle - r29) * 100,
                'dv01_per_contract': dv01_29, 'contracts_for_1k': n29,
                'receiver_carry_3m_bp': carry_rec_f29_3m, 'receiver_roll_3m_bp': roll_rec_f29_3m,
                'receiver_total_3m_bp': carry_rec_f29_3m + roll_rec_f29_3m,
            },
            'jan31': {'rate': r31, 'previous_settlement': di['2026-12-28_settlement']['jan31']},
            'jan35': {
                'rate': r35, 'previous_settlement': di['2026-12-28_settlement']['jan35'],
                'previous_note': r35_prev, 'copom_close': di['2026-12-09']['jan35'],
                'fall_since_dec_bp': (r35_prev - r35) * 100,
                'payer_carry_3m_bp': carry_pay_f35_3m,
            },
            'jan37': {'rate': r37},
            'spread_29_28_bp': (r29 - r28) * 100,
            'spread_29_28_dec4_bp': (r29_prev_settle - di['2026-12-04_settlement']['jan28']) * 100,
            'spread_29_28_change_bp': ((r29 - r28) - (r29_prev_settle - di['2026-12-04_settlement']['jan28'])) * 100,
            'spread_35_28_bp': (r35 - r28) * 100,
            'spread_35_28_dec4_bp': (r35_prev - r28_prev) * 100,
        },
        'priced': {
            'straight_line_jan28': sl_jan28,
            'step_focus_jan28': step_jan28,
            'straight_line_bias_jan28_bp': sl_bias_jan28_bp,
            'gap_2027_straight_line_pp': gap_2027_sl_pp,
            'gap_2027_step_pp': gap_2027_step_pp,
            'gap_2027_prev_step_pp': gap_2027_prev_step_pp,
            'straight_line_jan29': sl_jan29,
            'step_focus_jan29': step_jan29,
            'straight_line_bias_jan29_bp': sl_bias_jan29_bp,
            'gap_2029_step_pp': gap_2029_step_pp,
            'forward_2028_market': fwd_2028_market,
            'forward_2028_market_selic_eq': fwd_2028_market + CDI_SPREAD,
            'forward_2028_anbima': fwd_2028_anbima,
            'focus_2028_step': focus_2028_step,
            'focus_2028_step_selic_eq': focus_2028_step + CDI_SPREAD,
            'gap_2028_fwd_pp': gap_2028_fwd_pp,
            'calendar_2028_shift_7d_bp': calendar_2028_shift_7d_bp,
            'market_end_2028': market_end_2028,
            'gap_end_2028_pp': market_end_2028 - focus_annual['focus_selic'][2028],
            'forwards': fwds_now,
            'forwards_compare': fwds_prev,
            'survey_path': survey_step_points,
        },
        'curve': {
            'date': cutoff,
            'compare_date': PREVIOUS_DAY,
            'fixed': today['fixed_rate'],
            'ettj_pref_2394': today.get('ettj_pref', {}).get('2394'),
            'one_year': fixed[252], 'one_year_previous': fixed_1y_prev, 'one_year_change_bp': (fixed[252] - fixed_1y_prev) * 100,
            'two_year': fixed[504], 'two_year_previous': prev_curve['two_year'], 'two_year_change_bp': (fixed[504] - prev_curve['two_year']) * 100,
            'five_year': fixed[1260], 'five_year_previous': fixed_5y_prev, 'five_year_change_bp': (fixed[1260] - fixed_5y_prev) * 100,
            'real_2y': real_2y, 'real_2y_previous': prev_curve['real_2y'],
            'breakeven_2y': be_2y, 'breakeven_2y_previous': prev_curve['breakeven_2y'],
            'real_share_2y': real_share_2y,
            'real_5y': real_5y, 'real_5y_previous': snapshot['anbima_ettj']['compare_2026_12_04']['real_5y'],
            'breakeven_5y': be_5y, 'breakeven_5y_previous': snapshot['anbima_ettj']['compare_2026_12_04']['breakeven_5y'],
            'real_10y': real_10y, 'real_10y_previous': snapshot['anbima_ettj']['compare_2026_12_04']['real_10y'],
            'real_10y_change_bp': (real_10y - snapshot['anbima_ettj']['compare_2026_12_04']['real_10y']) * 100,
            'first_round_breakeven_share': fiscal['curve']['first_round_breakeven_share'],
        },
        'focus': {
            'date': focus_date,
            'previous_date': fiscal['focus']['date'],
            'selic': series['focus_selic']['values_by_reference_year'],
            'ipca': series['focus_ipca']['values_by_reference_year'],
            'fx': series['focus_fx']['values_by_reference_year'],
            'gdp': fdetail['gdp_annual'][focus_date],
            'primary_gdp': fdetail['primary_balance_gdp'][focus_date],
            'nominal_gdp': fdetail['nominal_balance_gdp'][focus_date],
            'dbgg_gdp': fdetail['dbgg_gdp'][focus_date],
            'previous_selic': fiscal['focus']['selic'],
            'previous_ipca': fiscal['focus']['ipca'],
            'previous_gdp_2027': fdetail['gdp_annual']['2026-11-27']['2027'],
            'selic_by_meeting_2027': {code: focus_m_now[code] for code, _ in cal_2027},
            'selic_by_meeting_2028': {code: focus_m_now[code] for code, _ in cal_2028},
        },
        'audit': {
            'nov_plan_expired': COPOM_DAY,
            'nov_plan_floor': floor,
            'nov_plan_entered': False,
            'dec_reentry_floor': floor,
            'dec_reentry_triggered': False,
            'max_intraday_jan28_dec5_to_29': r28_intraday_high,
            'copom_settlement_jan28': r28_copom_settle,
            'missed_nov_to_expiry_bp': (r28_nov - r28_copom_settle) * 100,
            'missed_nov_to_expiry_brl': audit_nov_to_expiry,
            'missed_nov_to_cutoff_bp': (r28_nov - r28) * 100,
            'missed_nov_to_cutoff_brl': audit_nov_to_cutoff,
            'missed_dec_to_cutoff_bp': (r28_prev - r28) * 100,
            'missed_dec_to_cutoff_brl': audit_dec_to_cutoff,
            'contracts': plan_contracts,
        },
        'fiscal': {
            **{k: v for k, v in press['fiscal'].items() if k != 'sources'},
            'dbgg_nov_gdp': dbgg_nov,
            'dlsp_nov_gdp': macro['dlsp_gdp_nov'],
            'nominal_deficit_12m_gdp': macro['nominal_deficit_12m_gdp'],
            'primary_deficit_12m_gdp': macro['primary_deficit_12m_gdp'],
            'treasury_peak_dbgg': macro['treasury_rpf_peak_dbgg'],
            'treasury_peak_year': macro['treasury_rpf_peak_year'],
            'p_star_2027_gdp': p_star_2027,
            'p_star_lr_gdp': p_star_lr,
            'p_star_optimistic_gdp': p_star_optimistic,
        },
        'macro': {k: v for k, v in macro.items() if k != 'sources'},
        'team': {k: v for k, v in press['team'].items() if k != 'sources'},
        'scenarios': scenarios,
        'triggers': {
            'review_date': '2027-01-28',
            'receive_jan29_floor': RECEIVE_TRIGGER_F29,
            'receive_jan29_distance_bp': (RECEIVE_TRIGGER_F29 - r29) * 100,
            'receive_jan29_gap_step_pp': RECEIVE_TRIGGER_F29 - step_jan29,
            'receive_jan29_fwd28_at_hold': rec_f29_fwd28_at_hold,
            'receive_jan29_fwd28_gap_pp': rec_f29_fwd28_at_hold - focus_2028_step,
            'receive_jan29_carry_3m_bp': rec_f29_carry_3m_trigger,
            'pay_jan28_ceiling': PAY_TRIGGER_F28,
            'pay_jan28_distance_bp': (r28 - PAY_TRIGGER_F28) * 100,
            'pay_jan28_gap_step_pp': PAY_TRIGGER_F28 - step_jan28,
            'pay_jan28_upside_hold_bp': (cdi - PAY_TRIGGER_F28) * 100,
            'pay_jan28_carry_3m_bp': pay_f28_carry_3m_trigger,
            'first_step_dv01_brl': HALF_DV01,
            'full_dv01_brl': DV01_TARGET,
        },
        'fx': {
            'previous': ptax[PREVIOUS_DAY],
            'copom_day': ptax[COPOM_DAY],
            'high': ptax[ptax_high_day], 'high_date': ptax_high_day,
            'low': ptax[ptax_low_day], 'low_date': ptax_low_day,
            'latest': ptax[cutoff], 'date': cutoff,
            'change_pct': (ptax[cutoff] / ptax[PREVIOUS_DAY] - 1) * 100,
            'policy_gap_pp': selic - fed_mid,
            'monthly_carry_pct': monthly_carry,
            'annual_breakeven_pct': annual_fx_breakeven,
            'annual_breakeven_fx': ptax[cutoff] * (1 + annual_fx_breakeven / 100),
            'equity_outflow_dec_brl_bn': press['flows_and_trade']['foreign_equity_outflow_dec_brl_bn'],
            'ca_12m_usd_bn': macro['current_account_12m_usd_bn'],
            'fdi_12m_usd_bn': macro['fdi_12m_usd_bn'],
            'reserves_usd_bn': macro['reserves_nov_usd_bn'],
        },
        'oil': {
            'date': brent_day,
            'previous_date': old_oil['date'],
            'previous': old_oil['latest'],
            'latest': brent[brent_day],
            'change_pct': (brent[brent_day] / old_oil['latest'] - 1) * 100,
            'brl_barrel_previous': old_oil['brl_barrel'],
            'brl_barrel': brl_bbl,
            'brl_barrel_change_pct': (brl_bbl / old_oil['brl_barrel'] - 1) * 100,
            'brl_barrel_before_vote': old_oil['brl_barrel_before_vote'],
            'trade_surplus_usd_bn': press['flows_and_trade']['trade_surplus_jan_nov_usd_bn'],
            'crude_oil_surplus_usd_bn': press['flows_and_trade']['crude_oil_surplus_jan_nov_usd_bn'],
            'oil_deriv_surplus_usd_bn': press['flows_and_trade']['oil_and_derivatives_surplus_jan_nov_usd_bn'],
            'other_goods_surplus_usd_bn': press['flows_and_trade']['other_goods_surplus_jan_nov_usd_bn'],
            'iron_ore_nov': comms['iron_ore']['latest'],
            'iron_ore_chg_pct': (comms['iron_ore']['latest'] / comms['iron_ore']['previous'] - 1) * 100,
            'soybeans_nov': comms['soybeans']['latest'],
            'soybeans_chg_pct': (comms['soybeans']['latest'] / comms['soybeans']['previous'] - 1) * 100,
            'sugar_nov': comms['sugar']['latest'],
            'sugar_chg_pct': (comms['sugar']['latest'] / comms['sugar']['previous'] - 1) * 100,
        },
        'us_rates': {
            'date': us_day,
            'us2y_previous': fiscal['us2y']['latest'],
            'us2y': us2y[us_day],
            'us2y_change_bp': (us2y[us_day] - fiscal['us2y']['latest']) * 100,
            'us10y_previous': snapshot['anbima_ettj']['compare_2026_12_04']['us10y_dec3'],
            'us10y': us10y,
        },
        'sources': [
            *({'key': f'copom_{i}', **src} for i, src in enumerate(decision['sources'])),
            *({'key': 'fed', **src} for src in fed['sources']),
            {'key': 'ptax', 'label': 'BCB · PTAX', 'date': cutoff, 'url': series['ptax_usd_brl_midpoint']['source_url']},
            {'key': 'anbima', 'label': 'ANBIMA · Term structure, 21 to 29 December', 'date': cutoff, 'url': snapshot['anbima_ettj']['url']},
            {'key': 'focus', 'label': 'BCB · Focus (annual and meeting-by-meeting Selic)', 'date': focus_date, 'url': series['focus_selic']['source_url']},
            {'key': 'treasury', 'label': 'U.S. Treasury · Par yields', 'date': us_day, 'url': series['us_2_year_treasury']['source_url']},
            {'key': 'brent', 'label': 'EIA · Brent spot, via FRED', 'date': brent_day, 'url': comms['brent']['source_url']},
            *({'key': f'macro_{i}', **src} for i, src in enumerate(macro['sources'])),
            *({'key': key, **src} for key in ('di_futures', 'fiscal', 'team', 'flows_and_trade') for src in press[key]['sources']),
        ],
    }


def yearend_values(report: dict[str, Any], lang: str) -> dict[str, str]:
    """Text placeholders for the 30 December note, all prefixed ``y_``."""

    n = lambda v, digits=2: f.num(v, digits, lang)
    pct = lambda v, digits=2, signed=False: f.pct(v, digits, lang, signed=signed)
    bp = lambda v: f.num(v, 0, lang)
    bp_s = lambda v: f.num(v, 0, lang, signed=True)
    prefix = {'en': 'R$', 'pt': 'R$ ', 'fr': 'R$ '}[lang]
    money = lambda v: f'{prefix}{f.num(abs(round(v, -3)), 0, lang)}'
    brl = lambda v: f'{"+" if round(v, -3) > 0 else "−" if round(v, -3) < 0 else ""}{money(v)}'
    long = lambda d: f.day(d, lang, year=False, long=True)
    short = lambda d: f.day(d, lang, year=False)

    dec = report['decision']
    fed = report['fed']
    c28 = report['contracts']['jan28']
    c29 = report['contracts']['jan29']
    c35 = report['contracts']['jan35']
    ct = report['contracts']
    pr = report['priced']
    cv = report['curve']
    fc = report['focus']
    au = report['audit']
    fi = report['fiscal']
    ma = report['macro']
    tm = report['team']
    tr = report['triggers']
    fx = report['fx']
    oil = report['oil']
    us = report['us_rates']
    sc = {row['key']: row for row in report['scenarios']}

    return {
        'y_date': f.day(report['as_of'], lang, long=True),
        'y_cutoff': long(report['data_as_of']),
        'y_short_now': short(report['data_as_of']),
        'y_short_prev': short(PREVIOUS_DAY),
        'y_short_copom': short(COPOM_DAY),
        'y_short_nov': short(NOV_DAY),
        # Policy & Fed
        'y_selic': pct(dec['selic']),
        'y_cdi': pct(dec['cdi']),
        'y_copom_date': long(dec['date']),
        'y_minutes_date': long(dec['minutes']),
        'y_next_copom': long(dec['next_meeting']),
        'y_review_date': f.day(tr['review_date'], lang, long=True),
        'y_copom_ipca27': pct(dec['projections']['2027'], 1),
        'y_copom_ipca27_prev': pct(dec['projections']['previous_2027'], 1),
        'y_copom_28q2': pct(dec['projections']['2028Q2'], 1),
        'y_copom_fx': f'{prefix}{n(dec["fx_assumption"], 2)}',
        'y_copom_fx_prev': f'{prefix}{n(dec["previous_fx_assumption"], 2)}',
        'y_copom_gdp27': pct(dec['gdp_projections']['2027'], 1),
        'y_fed_range': f.rate_range(fed['lower'], fed['upper'], lang),
        'y_fed_dot27': pct(fed['sep_2027_median'], 1),
        'y_fed_dot27_prev': pct(fed['sep_2027_previous'], 1),
        # Contracts
        'y_di28': pct(c28['rate']),
        'y_di28_prev': pct(c28['previous_note']),
        'y_di28_nov': pct(c28['nov_note']),
        'y_di28_copom': pct(c28['copom_settlement'], 3),
        'y_di28_copom_close': pct(c28['copom_close'], 2),
        'y_di28_high': pct(c28['dec8_intraday_high'], 2),
        'y_di28_anbima': pct(c28['anbima_interpolated']),
        'y_di28_fall_dec': bp(c28['fall_since_dec_bp']),
        'y_di28_fall_nov': bp(c28['fall_since_nov_bp']),
        'y_du28': str(c28['business_days']),
        'y_n28': str(c28['contracts_for_1k']),
        'y_di29': pct(c29['rate']),
        'y_di29_prev': pct(c29['previous_settlement_dec4'], 2),
        'y_di29_copom': pct(c29['copom_settlement'], 3),
        'y_di29_fall_dec': bp(c29['fall_since_dec4_bp']),
        'y_di29_anbima': pct(c29['anbima_interpolated']),
        'y_du29': str(c29['business_days']),
        'y_n29': str(c29['contracts_for_1k']),
        'y_di35': pct(c35['rate']),
        'y_di35_prev': pct(c35['previous_note'], 3),
        'y_di35_copom': pct(c35['copom_close'], 3),
        'y_di35_fall_dec': bp(c35['fall_since_dec_bp']),
        'y_spr29_28': bp_s(ct['spread_29_28_bp']),
        'y_spr29_28_prev': bp_s(ct['spread_29_28_dec4_bp']),
        'y_spr29_28_chg': bp(abs(ct['spread_29_28_change_bp'])),
        'y_spr35_28': bp(ct['spread_35_28_bp']),
        'y_spr35_28_prev': bp(ct['spread_35_28_dec4_bp']),
        # Core quant: meeting-by-meeting vs straight-line
        'y_sl28': pct(pr['straight_line_jan28']),
        'y_step28': pct(pr['step_focus_jan28']),
        'y_sl_bias28': bp(pr['straight_line_bias_jan28_bp']),
        'y_gap27_sl': bp(pr['gap_2027_straight_line_pp'] * 100),
        'y_gap27_step': bp(abs(pr['gap_2027_step_pp'] * 100)),
        'y_gap27_prev_step': bp(pr['gap_2027_prev_step_pp'] * 100),
        'y_step29': pct(pr['step_focus_jan29']),
        'y_gap29_step': bp(pr['gap_2029_step_pp'] * 100),
        'y_fwd28_mkt': pct(pr['forward_2028_market']),
        'y_fwd28_selic': pct(pr['forward_2028_market_selic_eq']),
        'y_fwd28_focus': pct(pr['focus_2028_step']),
        'y_fwd28_focus_selic': pct(pr['focus_2028_step_selic_eq']),
        'y_gap28_fwd': bp(pr['gap_2028_fwd_pp'] * 100),
        'y_gap28_chart': f.pp(pr['gap_end_2028_pp'], 1, lang),
        'y_focus_date': long(fc['date']),
        'y_selic27': pct(float(fc['selic']['2027'])),
        'y_selic28': pct(float(fc['selic']['2028'])),
        'y_ipca27': pct(float(fc['ipca']['2027'])),
        'y_ipca27_prev': pct(float(fc['previous_ipca']['2027'])),
        'y_ipca28': pct(float(fc['ipca']['2028'])),
        'y_gdp27': pct(fc['gdp']['2027'], 1),
        'y_gdp27_prev': pct(fc['previous_gdp_2027'], 1),
        'y_focus_prim27': pct(fc['primary_gdp']['2027'], 1),
        'y_focus_dbgg30': pct(fc['dbgg_gdp']['2030'], 1),
        # Curve
        'y_1y': pct(cv['one_year']),
        'y_1y_prev': pct(cv['one_year_previous']),
        'y_1y_chg': bp(abs(cv['one_year_change_bp'])),
        'y_2y': pct(cv['two_year']),
        'y_2y_prev': pct(cv['two_year_previous']),
        'y_2y_chg': bp(abs(cv['two_year_change_bp'])),
        'y_5y': pct(cv['five_year']),
        'y_5y_prev': pct(cv['five_year_previous']),
        'y_5y_chg': bp(abs(cv['five_year_change_bp'])),
        'y_real2': pct(cv['real_2y']),
        'y_real2_prev': pct(cv['real_2y_previous']),
        'y_be2': pct(cv['breakeven_2y']),
        'y_be2_prev': pct(cv['breakeven_2y_previous']),
        'y_real_share2': pct(cv['real_share_2y'], 0),
        'y_real5': pct(cv['real_5y']),
        'y_real10': pct(cv['real_10y']),
        'y_real10_prev': pct(cv['real_10y_previous']),
        'y_be_first_share': pct(cv['first_round_breakeven_share'], 0),
        # Carry & scenarios
        'y_carry_pay28': f.num(c28['payer_carry_3m_bp'], 0, lang, signed=True),
        'y_tot_pay28': f.num(c28['payer_total_3m_bp'], 0, lang, signed=True),
        'y_carry_rec29': f.num(c29['receiver_carry_3m_bp'], 0, lang, signed=True),
        'y_sc_rec_f28': pct(sc['recession']['fair_jan28']),
        'y_sc_rec_bp': bp_s(sc['recession']['pay_jan28_bp']),
        'y_sc_rec_pnl': brl(sc['recession']['pay_jan28_pnl_brl']),
        'y_sc_foc_f28': pct(sc['focus']['fair_jan28']),
        'y_sc_foc_bp': bp(abs(sc['focus']['pay_jan28_bp'])),
        'y_sc_foc_pnl': brl(sc['focus']['pay_jan28_pnl_brl']),
        'y_sc_hld_f28': pct(sc['hold']['fair_jan28']),
        'y_sc_hld_bp': bp_s(sc['hold']['pay_jan28_bp']),
        'y_sc_hld_pnl': brl(sc['hold']['pay_jan28_pnl_brl']),
        'y_sc_hik_f28': pct(sc['hike']['fair_jan28']),
        'y_sc_hik_bp': bp_s(sc['hike']['pay_jan28_bp']),
        'y_sc_hik_pnl': brl(sc['hike']['pay_jan28_pnl_brl']),
        'y_sc_foc_r29_pnl': brl(sc['focus']['rec_jan29_pnl_brl']),
        'y_sc_hik_r29_pnl': brl(sc['hike']['rec_jan29_pnl_brl']),
        # Audit
        'y_floor': pct(au['nov_plan_floor']),
        'y_miss_exp_bp': bp(au['missed_nov_to_expiry_bp']),
        'y_miss_exp_brl': money(au['missed_nov_to_expiry_brl']),
        'y_miss_nov_bp': bp(au['missed_nov_to_cutoff_bp']),
        'y_miss_nov_brl': money(au['missed_nov_to_cutoff_brl']),
        'y_miss_dec_bp': bp(au['missed_dec_to_cutoff_bp']),
        'y_miss_dec_brl': money(au['missed_dec_to_cutoff_brl']),
        # Fiscal & macro
        'y_dbgg': pct(fi['dbgg_nov_gdp'], 1),
        'y_nom_def': pct(fi['nominal_deficit_12m_gdp'], 1),
        'y_rpf_peak': pct(fi['treasury_peak_dbgg'], 1),
        'y_rpf_year': str(fi['treasury_peak_year']),
        'y_loa_eff': f.brl_bn(fi['loa_effective_surplus_bn'], lang),
        'y_loa_eff_pct': pct(fi['loa_effective_surplus_pct_gdp'], 1),
        'y_loa_head': f.brl_bn(fi['loa_headline_surplus_bn'], lang),
        'y_loa_excl': f.brl_bn(fi['loa_exclusions_bn'], lang),
        'y_pstar27': pct(fi['p_star_2027_gdp'], 1),
        'y_pstar_lr': pct(fi['p_star_lr_gdp'], 1),
        'y_pstar_opt': pct(fi['p_star_optimistic_gdp'], 1),
        'y_ec_cap': pct(fi['spending_cap_triggered_pct'], 1),
        'y_ipca15': pct(ma['ipca15_dec_12m'], 2),
        'y_ipca15_serv': pct(ma['ipca15_dec_underlying_services'], 2),
        'y_gdp_q3': pct(ma['gdp_q3_qoq'], 1, signed=True),
        'y_unemp': pct(ma['unemployment_nov'], 1),
        'y_caged': f.num(ma['caged_nov_net'], 0, lang, signed=True),
        'y_delinq': pct(ma['free_credit_delinquency_nov'], 1),
        'y_inaug': long(tm['inauguration']),
        # Triggers
        'y_tr_rec29': pct(tr['receive_jan29_floor']),
        'y_tr_rec29_dist': bp(tr['receive_jan29_distance_bp']),
        'y_tr_rec29_gap': bp(tr['receive_jan29_gap_step_pp'] * 100),
        'y_tr_rec29_fwd': bp(tr['receive_jan29_fwd28_gap_pp'] * 100),
        'y_tr_rec29_carry': f.num(tr['receive_jan29_carry_3m_bp'], 0, lang, signed=True),
        'y_tr_pay28': pct(tr['pay_jan28_ceiling']),
        'y_tr_pay28_dist': bp(tr['pay_jan28_distance_bp']),
        'y_tr_pay28_gap': bp(abs(tr['pay_jan28_gap_step_pp'] * 100)),
        'y_tr_pay28_hold': bp(tr['pay_jan28_upside_hold_bp']),
        'y_tr_pay28_carry': f.num(tr['pay_jan28_carry_3m_bp'], 0, lang, signed=True),
        'y_dv01_half': f'{prefix}{f.num(tr["first_step_dv01_brl"], 0, lang)}',
        'y_dv01_full': f'{prefix}{f.num(tr["full_dv01_brl"], 0, lang)}',
        # FX, U.S., oil & commodities
        'y_ptax': n(fx['latest'], 4),
        'y_ptax_prev': n(fx['previous'], 4),
        'y_ptax_copom': n(fx['copom_day'], 4),
        'y_ptax_high': n(fx['high'], 4),
        'y_ptax_high_day': long(fx['high_date']),
        'y_ptax_low': n(fx['low'], 4),
        'y_ptax_low_day': long(fx['low_date']),
        'y_fx_gap_pol': f.pp(fx['policy_gap_pp'], 2, lang),
        'y_fx_carry_m': pct(fx['monthly_carry_pct']),
        'y_fx_be_yr': pct(fx['annual_breakeven_pct'], 1),
        'y_fx_be_lvl': n(fx['annual_breakeven_fx'], 2),
        'y_eq_out': f.brl_bn(fx['equity_outflow_dec_brl_bn'], lang),
        'y_fdi': f.num(fx['fdi_12m_usd_bn'], 1, lang),
        'y_ca': f.num(abs(fx['ca_12m_usd_bn']), 1, lang),
        'y_us2y': pct(us['us2y']),
        'y_us2y_prev': pct(us['us2y_previous']),
        'y_us10y_prev': pct(us['us10y_previous']),
        'y_us10y': pct(us['us10y']),
        'y_us_short': short(us['date']),
        'y_brent': n(oil['latest'], 2),
        'y_brent_prev': n(oil['previous'], 2),
        'y_brent_chg': pct(abs(oil['change_pct']), 0),
        'y_brent_day': long(oil['date']),
        'y_brent_short': short(oil['date']),
        'y_rb': f'{prefix}{n(oil["brl_barrel"], 0)}',
        'y_rb_prev': f'{prefix}{n(oil["brl_barrel_previous"], 0)}',
        'y_rb_chg': pct(abs(oil['brl_barrel_change_pct']), 0),
        'y_rb_before': f'{prefix}{n(oil["brl_barrel_before_vote"], 0)}',
        'y_trade_surp': f.num(oil['trade_surplus_usd_bn'], 1, lang),
        'y_crude_surp': f.num(oil['crude_oil_surplus_usd_bn'], 1, lang),
        'y_oil_surp': f.num(oil['oil_deriv_surplus_usd_bn'], 1, lang),
        'y_other_surp': f.num(oil['other_goods_surplus_usd_bn'], 1, lang),
        'y_iron_chg': pct(oil['iron_ore_chg_pct'], 0, signed=True),
        'y_soy_chg': pct(oil['soybeans_chg_pct'], 0, signed=True),
        'y_sugar_chg': pct(oil['sugar_chg_pct'], 0, signed=True),
    }
