"""The 5 December publication: the 5 November plan tested against its own rule, before the 9 December Copom.

Everything here is arithmetic on ``research/thesis_snapshot_2026-12-05.json`` and the saved
5 November report, so the note reproduces offline and later prices cannot change it.
The rule and the levels are the ones published on 5 November; nothing is re-set after the fact.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from src import formatting as f
from src.copom import CDI_SPREAD, average_cdi, business_days, contract_dv01, contract_value, forwards, hikes_priced, zero_rate

AS_OF = '2026-12-05'
PREVIOUS_DAY = '2026-11-04'           # the 5 November note's market cutoff
SIGNED, NAMED = '2026-11-24', '2026-11-27'  # the budget law is signed; Trabuco is named
SIGNED_SETTLEMENT = '2026-11-25'      # first B3 settlement after the law was signed


def mark(entry: float, entry_day: date, rate: float, day: date, contracts: int, cdi: float, holidays: set[date], maturity: date) -> float:
    """R$ result of receiving ``entry`` on ``entry_day`` and marking it at ``rate`` on ``day``, before costs.

    The position's value is the change in the contract price (PU) after the PU paid at entry
    has been corrected by the overnight rate for the business days held, as B3 does daily.
    """

    held = business_days(entry_day, day, holidays)
    paid = contract_value(entry, business_days(entry_day, maturity, holidays)) * (1 + cdi / 100) ** (held / 252)
    return contracts * (contract_value(rate, business_days(day, maturity, holidays)) - paid)


def build_fiscal(snapshot: dict[str, Any], copom: dict[str, Any]) -> dict[str, Any]:
    """``copom`` is the saved 5 November report, whose plan this note tests."""

    cutoff = snapshot['market_cutoff']
    start = date.fromisoformat(cutoff)
    series, press, decision = snapshot['series'], snapshot['press'], snapshot['copom']
    curves = {d: curve for d, curve in snapshot['anbima_ettj']['curves'].items() if d <= cutoff}
    today = curves[cutoff]
    fixed = {int(k): v for k, v in today['fixed_rate'].items()}
    holidays = {date.fromisoformat(d) for d in snapshot['holidays_b3']}

    # -- Policy and survey ---------------------------------------------------
    selic = decision['selic']
    cdi = selic - CDI_SPREAD
    focus = {key: {int(y): v for y, v in series[key]['values_by_reference_year'].items()} for key in ('focus_selic', 'focus_ipca', 'focus_fx')}
    old_focus = copom['focus']

    # -- The contract --------------------------------------------------------
    di = press['di_futures']
    rate = di[cutoff]['jan28']
    maturity = date.fromisoformat(di['maturity_jan28'])
    du = business_days(start, maturity, holidays)
    old = copom['contract']['rate']
    settlements = {d.split('_')[0]: v['jan28'] for d, v in di.items() if d.endswith('_settlement')}
    contracts, old_dv01 = copom['plan']['contracts'], copom['plan']['dv01']

    # -- What is priced ------------------------------------------------------
    anchors = [(date(year, 12, 31), value) for year, value in sorted(focus['focus_selic'].items()) if date(year, 12, 31) > start]
    survey_points = [(start, selic), *anchors]
    path = average_cdi(survey_points, start, maturity)
    hikes = hikes_priced(rate, selic, start, maturity)
    end_2027 = (date(2027, 12, 31) - start).days / 365.25
    market_points = [(0.0, selic)] + [((row['from_du'] + row['to_du']) / 2 / 252, row['selic_equivalent']) for row in forwards(fixed)]
    market_end_2027 = next(r0 + (r1 - r0) * (end_2027 - t0) / (t1 - t0) for (t0, r0), (t1, r1) in zip(market_points, market_points[1:]) if t0 <= end_2027 <= t1)
    old_gap = copom['priced']['gap_pp']
    gap = rate - path
    market_part = old - rate                                   # the contract came down
    survey_part = path - copom['priced']['survey_path_average']  # economists moved up
    floor = copom['plan']['entry_floor']

    # -- Curve since the 5 November note (official ANBIMA curves) -------------
    nov = {'fixed': copom['curve']['two_year'], 'be': copom['curve']['breakeven_2y'], 'real': copom['curve']['real_2y']}
    be, real = today['implied_inflation']['504'], today['real_rate']['504']
    d_be, d_real = be - nov['be'], real - nov['real']
    trabuco = curves[NAMED]['fixed_rate']['504']

    # -- The rule, as published on 5 November --------------------------------
    fiscal = press['fiscal']
    conditions = {'copom_holds': selic == series['selic_target']['value'], 'firm_on_inflation': True,
                  'budget_target_in_law': bool(fiscal['centre_binding'])}
    entered = all(conditions.values()) and max(settlements.values()) >= floor

    # -- What waiting cost: hypothetical entries marked at the cutoff --------
    entries = [
        {'key': 'note', 'date': PREVIOUS_DAY, 'rate': old, 'allowed': False},
        {'key': 'law', 'date': SIGNED_SETTLEMENT, 'rate': settlements[SIGNED_SETTLEMENT], 'allowed': False},
        {'key': 'named', 'date': NAMED, 'rate': settlements[NAMED], 'allowed': False},
    ]
    for row in entries:
        row['move_bp'] = (row['rate'] - rate) * 100
        row['above_floor'] = row['rate'] >= floor
        row['pnl_brl'] = mark(row['rate'], date.fromisoformat(row['date']), rate, start, contracts, cdi, holidays, maturity)

    # -- Re-entry: the same floor, measured against today's survey ------------
    gap_at_floor = floor - path
    hikes_at_floor = hikes_priced(floor, selic, start, maturity)

    # -- FX, oil, U.S. -------------------------------------------------------
    ptax = dict(snapshot['history']['ptax'])
    window = {d: v for d, v in ptax.items() if PREVIOUS_DAY < d <= cutoff}
    high_day = max(window, key=window.get)
    brent = {d: v for d, v in snapshot['history']['brent'] if d <= cutoff}
    brent_day = max(brent)
    old_oil = copom['oil']
    us2y = {d: v for d, v in snapshot['history']['us_2y'] if d <= cutoff}
    us_day = max(us2y)
    fed = series['fed_target_range']['midpoint']

    return {
        'schema_version': 1, 'id': AS_OF, 'as_of': AS_OF, 'data_as_of': cutoff,
        'status': 'in_trade' if entered else 'not_entered',
        'inputs_file': 'research/thesis_snapshot_2026-12-05.json',
        'previous_file': 'research/copom_2026-11-05.json',
        'decision': {'meeting': decision['meeting'], 'date': decision['decision_date'], 'selic': selic, 'cdi': cdi,
                     'vote_for': decision['vote_for'], 'vote_against': decision['vote_against'], 'projections': decision['projections'],
                     'fx_assumption': decision['fx_assumption'], 'target': decision['target'], 'ceiling': decision['ceiling'],
                     'minutes': decision['minutes']['date'], 'next_meeting': decision['next_meeting'], 'next_minutes': decision['next_minutes']},
        'fed': {'lower': snapshot['fed']['lower'], 'upper': snapshot['fed']['upper'], 'next_meeting': snapshot['fed']['next_meeting']},
        'contract': {'ticker': copom['contract']['ticker'], 'maturity': maturity.isoformat(), 'business_days': du, 'rate': rate,
                     'previous_settlement': settlements['2026-12-03'], 'anbima_interpolated': zero_rate(fixed, du),
                     'previous_note': old, 'fall_since_note_bp': (old - rate) * 100,
                     'settlements': settlements, 'close_2026_11_30': di['2026-11-30']['jan28'],
                     'trabuco_day_bp': (settlements['2026-11-26'] - settlements[NAMED]) * 100,
                     'jan35': di[cutoff]['jan35'], 'jan35_week_bp': (di[cutoff]['jan35'] - di['2026-12-03_settlement']['jan35']) * 100,
                     'jan31_trabuco_bp': di['nov27_jan31_intraday_fall_bp'], 'dv01_per_contract': contract_dv01(rate, du)},
        'priced': {'hikes_bp_by_mid_2027': hikes, 'survey_path_average': path, 'gap_pp': gap, 'previous_gap_pp': old_gap,
                   'previous_hikes_bp': copom['priced']['hikes_bp_by_mid_2027'],
                   'closed_by_market_pp': market_part, 'closed_by_survey_pp': survey_part,
                   'market_share': market_part / (old_gap - gap) * 100,
                   'market_end_2027': market_end_2027, 'gap_end_2027_pp': market_end_2027 - focus['focus_selic'][2027],
                   'forwards': forwards(fixed), 'forwards_compare': copom['priced']['forwards'],
                   'survey_path': [[d.isoformat(), v] for d, v in survey_points]},
        'curve': {'date': cutoff, 'compare_date': PREVIOUS_DAY, 'fixed': today['fixed_rate'],
                  'two_year': fixed[504], 'two_year_previous': nov['fixed'], 'two_year_change_bp': (fixed[504] - nov['fixed']) * 100,
                  'two_year_trabuco': trabuco, 'two_year_since_trabuco_bp': (fixed[504] - trabuco) * 100,
                  'breakeven_2y': be, 'breakeven_2y_previous': nov['be'], 'real_2y': real, 'real_2y_previous': nov['real'],
                  'breakeven_share': d_be / (d_be + d_real) * 100, 'first_round_breakeven_share': copom['curve']['first_round_breakeven_share']},
        'focus': {'date': series['focus_selic']['latest_observation_date'], 'previous_date': old_focus['date'],
                  'selic': series['focus_selic']['values_by_reference_year'], 'ipca': series['focus_ipca']['values_by_reference_year'],
                  'fx': series['focus_fx']['values_by_reference_year'],
                  'previous_selic': old_focus['selic'], 'previous_ipca': old_focus['ipca'], 'previous_fx': old_focus['fx']},
        'fx': {'previous': ptax[PREVIOUS_DAY], 'high': ptax[high_day], 'high_date': high_day,
               'before_named': ptax['2026-11-26'], 'named': ptax[NAMED], 'named_move_pct': (ptax[NAMED] / ptax['2026-11-26'] - 1) * 100,
               'latest': ptax[cutoff], 'date': cutoff, 'since_note_pct': (ptax[cutoff] / ptax[PREVIOUS_DAY] - 1) * 100,
               'since_named_pct': (ptax[cutoff] / ptax[NAMED] - 1) * 100,
               'vs_copom_assumption_pct': (ptax[cutoff] / decision['fx_assumption'] - 1) * 100,
               'monthly_carry_pct': (((1 + selic / 100) / (1 + fed / 100)) ** (1 / 12) - 1) * 100},
        'oil': {'date': brent_day, 'previous_date': old_oil['date'], 'previous': old_oil['latest'], 'latest': brent[brent_day],
                'change_pct': (brent[brent_day] / old_oil['latest'] - 1) * 100,
                'brl_barrel_previous': old_oil['brl_barrel']['latest'], 'brl_barrel': brent[brent_day] * ptax[brent_day],
                'brl_barrel_change_pct': (brent[brent_day] * ptax[brent_day] / old_oil['brl_barrel']['latest'] - 1) * 100,
                'brl_barrel_before_vote': old_oil['brl_barrel']['before']},
        'us2y': {'previous': copom['us2y']['latest'], 'latest': us2y[us_day], 'date': us_day, 'change_bp': (us2y[us_day] - copom['us2y']['latest']) * 100},
        'fiscal': {key: fiscal[key] for key in fiscal if key != 'sources'},
        'team': {key: value for key, value in press['team'].items() if key != 'sources'},
        'rule': {'written': '2026-10-27', 'defined': copom['as_of'], 'conditions': conditions, 'entry_floor': floor,
                 'floor_met_since_named': max(v for d, v in settlements.items() if d >= NAMED) >= floor,
                 'expires': copom['rule']['expires'], 'entered': entered},
        'plan': {'contracts': contracts, 'dv01': old_dv01, 'dv01_brl': copom['plan']['dv01_brl'], 'stop_bp': copom['plan']['stop_bp'], 'target_bp': copom['plan']['target_bp'],
                 'entries': entries, 'gap_exit_pp': 0.5, 'gap_exit_met': gap < 0.5,
                 'gap_at_floor_pp': gap_at_floor, 'hikes_at_floor_bp': hikes_at_floor, 'floor_distance_bp': (floor - rate) * 100},
        'sources': [
            {'key': 'copom_minutes', **decision['minutes']['sources'][1]},
            {'key': 'ptax', 'label': 'BCB · PTAX', 'date': cutoff, 'url': series['ptax_usd_brl_midpoint']['source_url']},
            {'key': 'anbima', 'label': 'ANBIMA · Term structure, 27 November to 4 December', 'date': cutoff, 'url': snapshot['anbima_ettj']['url']},
            {'key': 'focus', 'label': 'BCB · Focus', 'date': series['focus_selic']['latest_observation_date'], 'url': series['focus_selic']['source_url']},
            {'key': 'treasury', 'label': 'U.S. Treasury · Par yields', 'date': us_day, 'url': series['us_2_year_treasury']['source_url']},
            {'key': 'brent', 'label': 'EIA · Brent spot, via FRED', 'date': brent_day, 'url': snapshot['commodities']['brent']['source_url']},
            {'key': 'copom_minutes_press', **decision['minutes']['sources'][0]},
            *({'key': key, **source} for key in ('di_futures', 'fiscal', 'team') for source in press[key]['sources']),
        ],
    }


def fiscal_values(report: dict[str, Any], lang: str) -> dict[str, str]:
    """Text placeholders for the note, all prefixed ``d_`` so earlier notes keep their own."""

    n = lambda v, digits=2: f.num(v, digits, lang)
    pct = lambda v, digits=2: f.pct(v, digits, lang)
    bp = lambda v: f.num(v, 0, lang)
    prefix = {'en': 'R$', 'pt': 'R$ ', 'fr': 'R$ '}[lang]
    money = lambda v: f'{prefix}{f.num(abs(round(v, -3)), 0, lang)}'
    brl = lambda v: f'{"+" if v > 0 else "−" if v < 0 else ""}{money(v)}'
    long = lambda d: f.day(d, lang, year=False, long=True)
    short = lambda d: f.day(d, lang, year=False)
    decision, contract, priced, curve, focus = (report[k] for k in ('decision', 'contract', 'priced', 'curve', 'focus'))
    fx, oil, us, plan, fiscal, rule = (report[k] for k in ('fx', 'oil', 'us2y', 'plan', 'fiscal', 'rule'))
    entry = {row['key']: row for row in plan['entries']}
    selic_f, ipca_f = focus['selic'], focus['ipca']
    old_selic, old_ipca = focus['previous_selic'], focus['previous_ipca']
    s = contract['settlements']
    return {
        'd_date': f.day(report['as_of'], lang, long=True), 'd_cutoff': long(report['data_as_of']),
        'd_short_now': short(report['data_as_of']), 'd_short_prev': short('2026-11-04'), 'd_short_named': short('2026-11-27'),
        'd_selic': pct(decision['selic']), 'd_cdi': pct(decision['cdi']), 'd_target': pct(decision['target'], 0),
        'd_ipca27_copom': pct(decision['projections']['2027'], 1),
        'd_minutes': long(decision['minutes']), 'd_copom': long(decision['next_meeting']), 'd_next_minutes': long(decision['next_minutes']),
        'd_fed_range': f.rate_range(report['fed']['lower'], report['fed']['upper'], lang),
        # the contract
        'd_di28': pct(contract['rate']), 'd_di28_prev': pct(contract['previous_note']), 'd_di28_fall': bp(contract['fall_since_note_bp']),
        'd_di28_settle': pct(contract['previous_settlement'], 3), 'd_di28_anbima': pct(contract['anbima_interpolated']),
        'd_di28_law': pct(s['2026-11-25'], 2), 'd_di28_before_named': pct(s['2026-11-26'], 2), 'd_di28_named': pct(s['2026-11-27'], 2),
        'd_di28_nov30': pct(contract['close_2026_11_30']), 'd_trabuco_bp': bp(contract['trabuco_day_bp']),
        'd_di35': pct(contract['jan35'], 2), 'd_di35_day': bp(contract['jan35_week_bp']), 'd_di31_fall': bp(contract['jan31_trabuco_bp']),
        'd_du': str(contract['business_days']),
        # pricing
        'd_hikes': bp(5 * round(priced['hikes_bp_by_mid_2027'] / 5)), 'd_hikes_prev': bp(25 * round(priced['previous_hikes_bp'] / 25)),
        'd_path': pct(priced['survey_path_average'], 1), 'd_gap': f.pp(priced['gap_pp'], 2, lang), 'd_gap_prev': f.pp(priced['previous_gap_pp'], 1, lang),
        'd_gap27': f.pp(priced['gap_end_2027_pp'], 1, lang),
        'd_closed_market': f.pp(priced['closed_by_market_pp'], 2, lang), 'd_closed_survey': f.pp(priced['closed_by_survey_pp'], 2, lang),
        'd_market_share': pct(priced['market_share'], 0),
        'd_focus_date': long(focus['date']), 'd_focus_prev_date': long(focus['previous_date']),
        'd_selic26': pct(float(selic_f['2026'])), 'd_selic27': pct(float(selic_f['2027'])), 'd_selic28': pct(float(selic_f['2028'])),
        'd_selic26_old': pct(float(old_selic['2026'])), 'd_selic27_old': pct(float(old_selic['2027'])),
        'd_ipca27': pct(float(ipca_f['2027']), 1), 'd_ipca27_old': pct(float(old_ipca['2027']), 1), 'd_ipca26': pct(float(ipca_f['2026']), 1),
        # curve
        'd_2y': pct(curve['two_year']), 'd_2y_prev': pct(curve['two_year_previous']), 'd_2y_change': bp(abs(curve['two_year_change_bp'])),
        'd_2y_named': pct(curve['two_year_trabuco']), 'd_2y_since_named': bp(abs(curve['two_year_since_trabuco_bp'])),
        'd_be': pct(curve['breakeven_2y']), 'd_be_prev': pct(curve['breakeven_2y_previous']), 'd_real': pct(curve['real_2y'], 1),
        'd_real_prev': pct(curve['real_2y_previous'], 1), 'd_be_share': pct(curve['breakeven_share'], 0),
        'd_be_first_share': pct(curve['first_round_breakeven_share'], 0),
        # fx, oil, U.S.
        'd_ptax': n(fx['latest'], 4), 'd_ptax_prev': n(fx['previous'], 4), 'd_ptax_high': n(fx['high'], 4), 'd_ptax_high_day': long(fx['high_date']),
        'd_ptax_before_named': n(fx['before_named'], 4), 'd_ptax_named': n(fx['named'], 4), 'd_ptax_named_move': pct(abs(fx['named_move_pct']), 1),
        'd_fx_since': pct(fx['since_note_pct'], 1), 'd_fx_since_named': pct(fx['since_named_pct'], 1),
        'd_fx_copom': f'{prefix}{n(decision["fx_assumption"], 2)}', 'd_fx_gap': pct(fx['vs_copom_assumption_pct'], 1), 'd_fx_carry': pct(fx['monthly_carry_pct']),
        'd_brent': n(oil['latest'], 2), 'd_brent_prev': n(oil['previous'], 2), 'd_brent_change': pct(abs(oil['change_pct']), 0),
        'd_brent_day': long(oil['date']), 'd_brent_short': short(oil['date']), 'd_brent_prev_short': short(oil['previous_date']),
        'd_rb': f'{prefix}{n(oil["brl_barrel"], 0)}', 'd_rb_prev': f'{prefix}{n(oil["brl_barrel_previous"], 0)}',
        'd_rb_change': pct(abs(oil['brl_barrel_change_pct']), 0), 'd_rb_before_vote': f'{prefix}{n(oil["brl_barrel_before_vote"], 0)}',
        'd_us': pct(us['latest']), 'd_us_prev': pct(us['previous']), 'd_us_change': bp(abs(us['change_bp'])), 'd_us_short': short(us['date']),
        # fiscal and team
        'd_bill': fiscal['bill'], 'd_senate': long(fiscal['senate_vote']), 'd_camara': long(fiscal['camara_vote']), 'd_signed': long(fiscal['signed']),
        'd_votes_for': str(fiscal['camara_for']), 'd_votes_against': str(fiscal['camara_against']),
        'd_fiscal_target': f.brl_bn(fiscal['target_2027_bn'], lang), 'd_fiscal_floor': f.brl_bn(fiscal['floor_2027_bn'], lang),
        'd_cap': pct(fiscal['spending_growth_cap_pct'], 1), 'd_cap_normal': pct(fiscal['spending_growth_normal_pct'], 1),
        'd_carve': f.brl_bn(fiscal['carve_out_2026_bn'], lang),
        'd_impact_low': f.num(fiscal['impact_2027_low_bn'], 1, lang), 'd_impact_high': f.brl_bn(fiscal['impact_2027_high_bn'], lang),
        'd_pkg_low': f.num(fiscal['second_package_low_bn'], 0, lang), 'd_pkg_high': f.brl_bn(fiscal['second_package_high_bn'], lang).replace(f.num(fiscal['second_package_high_bn'], 1, lang), f.num(fiscal['second_package_high_bn'], 0, lang)),
        'd_report_day': long(fiscal['health_education_report']),
        'd_accepted': long(report['team']['accepted']), 'd_named': long(report['team']['named']),
        # the plan
        'd_floor': pct(rule['entry_floor']), 'd_contracts': str(plan['contracts']), 'd_dv01': money(plan['dv01_brl']),
        'd_expiry': long(rule['expires']),
        'd_floor_distance': bp(plan['floor_distance_bp']), 'd_gap_at_floor': f.pp(plan['gap_at_floor_pp'], 1, lang),
        'd_hikes_at_floor': bp(5 * round(plan['hikes_at_floor_bp'] / 5)),
        'd_entry_note': pct(entry['note']['rate']), 'd_entry_law': pct(entry['law']['rate'], 3), 'd_entry_named': pct(entry['named']['rate'], 3),
        'd_move_note': bp(entry['note']['move_bp']), 'd_move_law': bp(entry['law']['move_bp']), 'd_move_named': f.num(entry['named']['move_bp'], 0, lang, signed=True),
        'd_missed': money(entry['note']['pnl_brl']), 'd_gain_law': money(entry['law']['pnl_brl']), 'd_loss_named': money(entry['named']['pnl_brl']), 'd_pnl_note': brl(entry['note']['pnl_brl']), 'd_pnl_law': brl(entry['law']['pnl_brl']), 'd_pnl_named': brl(entry['named']['pnl_brl']),
    }
