"""The 30 December 2026 year-end publication: meeting-by-meeting Selic compounding, 5 Dec audit, debt math and rendering."""
from __future__ import annotations

import copy
import json
import math
import re
import string
from datetime import date, timedelta
from html import unescape

import numpy as np
import pytest

from src.copom import average_cdi, business_days, contract_dv01, contract_value, expiry_pnl, zero_rate
from src.fiscal import mark
from src.page import render
from src.pdf_brief import render_pdf
from src.yearend import (
    CARRY_QUARTER_DU,
    build_yearend,
    debt_stabilizing_primary,
    forward_cdi,
    payer_carry_bp,
    payer_roll_bp,
    step_average_cdi,
    yearend_values,
)
from src.yearend_content import TEXT

from conftest import ROOT

TODAY = date(2026, 12, 30)


def read(name):
    return json.loads((ROOT / 'research' / name).read_text())


@pytest.fixture
def inputs():
    return read('thesis_snapshot_2026-12-30.json')


@pytest.fixture
def fiscal():
    return read('fiscal_2026-12-05.json')


@pytest.fixture
def copom():
    return read('copom_2026-11-05.json')


@pytest.fixture
def report(thesis):
    return thesis['current_update']


@pytest.fixture
def risk_report():
    return read('risk_2026-10-07.json')


def test_publication_reproduces_offline(report, inputs, fiscal, copom):
    assert build_yearend(inputs, fiscal, copom) == report
    assert report['as_of'] == '2026-12-30' and report['data_as_of'] == '2026-12-29'
    assert report['inputs_file'] == 'research/thesis_snapshot_2026-12-30.json'
    assert report['previous_file'] == 'research/fiscal_2026-12-05.json'
    assert report['earlier_file'] == 'research/copom_2026-11-05.json'
    assert report['status'] == 'no_position'


def test_future_prices_cannot_change_the_publication(inputs, fiscal, copom):
    altered = copy.deepcopy(inputs)
    altered['history']['ptax'].append(['2026-12-31', 20])
    altered['history']['us_2y'].append(['2026-12-31', 20])
    altered['history']['brent'].append(['2026-12-31', 1])
    altered['anbima_ettj']['curves']['2026-12-31'] = {'fixed_rate': {'21': 1, '504': 1}}
    assert build_yearend(altered, fiscal, copom) == build_yearend(inputs, fiscal, copom)


def test_business_days_match_an_independent_calendar(inputs, report):
    holidays = list(inputs['holidays_b3'])
    assert '2026-12-31' not in holidays  # ANBIMA does not list 31 Dec as a national holiday
    assert '2027-11-20' in holidays      # Consciência Negra national holiday
    hset = {date.fromisoformat(d) for d in holidays}
    exp28 = int(np.busday_count('2026-12-29', '2028-01-03', holidays=holidays))
    exp29 = int(np.busday_count('2026-12-29', '2029-01-02', holidays=holidays))
    assert business_days(date(2026, 12, 29), date(2028, 1, 3), hset) == exp28 == report['contracts']['jan28']['business_days'] == 254
    assert business_days(date(2026, 12, 29), date(2029, 1, 2), hset) == exp29 == report['contracts']['jan29']['business_days'] == 502


def test_meeting_by_meeting_step_path_exposes_straight_line_bias(report, inputs):
    priced = report['priced']
    holidays = {date.fromisoformat(d) for d in inputs['holidays_b3']}
    fm = inputs['focus_detail']['selic_by_meeting'][inputs['focus_detail']['latest_date']]
    steps_2027 = [(date.fromisoformat(r['effective']), fm[r['code']]) for r in inputs['copom']['calendar_2027']]
    steps_2028 = [(date.fromisoformat(r['effective']), fm[r['code']]) for r in inputs['copom']['calendar_2028_approx']]

    start, mat28, mat29 = date(2026, 12, 29), date(2028, 1, 3), date(2029, 1, 2)
    step28 = step_average_cdi(13.75, steps_2027, start, mat28, holidays)
    step29 = step_average_cdi(13.75, steps_2027 + steps_2028, start, mat29, holidays)
    focus28 = step_average_cdi(12.75, steps_2028, mat28, mat29, holidays)

    # Exact geometric consistency across Jan 2028 -> Jan 2029
    assert forward_cdi(step28, 254, step29, 502) == pytest.approx(focus28, abs=1e-9)
    assert priced['step_focus_jan28'] == pytest.approx(step28)
    assert priced['straight_line_bias_jan28_bp'] == pytest.approx((step28 - priced['straight_line_jan28']) * 100)
    assert 25 < priced['straight_line_bias_jan28_bp'] < 29  # ~27 bp downward straight-line bias

    # Zero risk premium left in 2027; +120 bp concentrated solely in 2028
    assert abs(priced['gap_2027_step_pp'] * 100) < 1.0
    assert 25 < priced['gap_2027_prev_step_pp'] * 100 < 35
    fwd28 = forward_cdi(13.42, 254, 13.29, 502)
    assert priced['forward_2028_market'] == pytest.approx(fwd28)
    assert priced['gap_2028_fwd_pp'] == pytest.approx(fwd28 - focus28)
    assert 1.15 < priced['gap_2028_fwd_pp'] < 1.25


def test_2028_calendar_sensitivity_is_small(report, inputs):
    holidays = {date.fromisoformat(d) for d in inputs['holidays_b3']}
    fm = inputs['focus_detail']['selic_by_meeting'][inputs['focus_detail']['latest_date']]
    steps_2028 = [(date.fromisoformat(r['effective']), fm[r['code']]) for r in inputs['copom']['calendar_2028_approx']]
    mat28, mat29 = date(2028, 1, 3), date(2029, 1, 2)
    base = report['priced']['focus_2028_step']
    for delta in (-7, 7):
        shifted = step_average_cdi(12.75, [(d + timedelta(days=delta), r) for d, r in steps_2028], mat28, mat29, holidays)
        assert abs(shifted - base) * 100 < 4.0
    assert 3.0 < report['priced']['calendar_2028_shift_7d_bp'] < 4.0


def test_carry_and_roll_are_strictly_additive_in_entry_dv01(report, inputs):
    fixed = {int(k): v for k, v in inputs['anbima_ettj']['curves']['2026-12-29']['fixed_rate'].items()}
    c28, c29 = report['contracts']['jan28'], report['contracts']['jan29']
    cdi = report['decision']['cdi']

    # Exact PU decomposition for paying DI1F28 over 63 du
    r28, du28 = c28['rate'], c28['business_days']
    roll_shift = zero_rate(fixed, du28 - CARRY_QUARTER_DU) - zero_rate(fixed, du28)
    pu0 = contract_value(r28, du28)
    pu_funded = pu0 * (1 + cdi / 100) ** (CARRY_QUARTER_DU / 252)
    pu_rolled = contract_value(r28 + roll_shift, du28 - CARRY_QUARTER_DU)
    dv01 = contract_dv01(r28, du28)
    total_exact = (pu_funded - pu_rolled) / dv01

    assert c28['payer_carry_3m_bp'] == pytest.approx(payer_carry_bp(r28, du28, CARRY_QUARTER_DU, cdi))
    assert c28['payer_roll_3m_bp'] == pytest.approx(payer_roll_bp(r28, du28, CARRY_QUARTER_DU, roll_shift))
    assert c28['payer_total_3m_bp'] == pytest.approx(total_exact, abs=1e-9)
    assert 5 < c28['payer_carry_3m_bp'] < 7 and 9 < c28['payer_total_3m_bp'] < 11

    # Receiving DI1F29 bleeds negative carry now, flips positive at the 14.00% trigger
    assert c29['receiver_carry_3m_bp'] < -4
    assert report['triggers']['receive_jan29_carry_3m_bp'] > 4


def test_debt_stabilizing_primary_math(report):
    fi, cv = report['fiscal'], report['curve']
    d = fi['dbgg_nov_gdp']
    g27 = report['focus']['gdp']['2027']
    assert fi['p_star_2027_gdp'] == pytest.approx(debt_stabilizing_primary(d, cv['real_5y'], g27))
    assert fi['p_star_lr_gdp'] == pytest.approx(debt_stabilizing_primary(d, cv['real_10y'], 2.0))
    assert fi['p_star_optimistic_gdp'] == pytest.approx(debt_stabilizing_primary(d, 5.5, 2.0))
    # Even the optimistic 5.5% real / 2% growth benchmark exceeds LOA effective surplus and Focus
    assert fi['p_star_2027_gdp'] > fi['p_star_lr_gdp'] > fi['p_star_optimistic_gdp'] > fi['loa_effective_surplus_pct_gdp']
    assert fi['loa_effective_surplus_pct_gdp'] > report['focus']['primary_gdp']['2027']


def test_expiry_payoff_asymmetry(report):
    c28, c29 = report['contracts']['jan28'], report['contracts']['jan29']
    sc = {row['key']: row for row in report['scenarios']}
    for row in sc.values():
        assert row['pay_jan28_pnl_brl'] == pytest.approx(-expiry_pnl(c28['rate'], c28['business_days'], c28['contracts_for_1k'], row['fair_jan28']))
        assert row['rec_jan29_pnl_brl'] == pytest.approx(expiry_pnl(c29['rate'], c29['business_days'], c29['contracts_for_1k'], row['fair_jan29']))
    # Paying Jan 2028 has severely capped hold upside vs recession downside
    assert 20 < sc['hold']['pay_jan28_bp'] < 26
    assert sc['recession']['pay_jan28_bp'] < -85
    assert abs(sc['recession']['pay_jan28_pnl_brl']) > 3.5 * sc['hold']['pay_jan28_pnl_brl']
    assert abs(sc['focus']['pay_jan28_bp']) < 1.0


def test_audit_respects_original_november_and_december_rules(report, inputs, fiscal, copom):
    au = report['audit']
    holidays = {date.fromisoformat(d) for d in inputs['holidays_b3']}
    mat28 = date(2028, 1, 3)
    assert au['nov_plan_expired'] == copom['rule']['expires'] == '2026-12-09'
    assert au['nov_plan_floor'] == copom['plan']['entry_floor'] == 14.0
    assert au['contracts'] == copom['plan']['contracts'] == 116
    assert not au['nov_plan_entered'] and not au['dec_reentry_triggered']
    assert au['max_intraday_jan28_dec5_to_29'] < au['nov_plan_floor']
    assert au['copom_settlement_jan28'] < au['nov_plan_floor']

    exp_expiry = mark(14.39, date(2026, 11, 4), 13.744, date(2026, 12, 9), 116, 13.65, holidays, mat28)
    exp_cutoff = mark(14.39, date(2026, 11, 4), 13.42, date(2026, 12, 29), 116, 13.65, holidays, mat28)
    exp_dec = mark(13.76, date(2026, 12, 4), 13.42, date(2026, 12, 29), 116, 13.65, holidays, mat28)
    assert au['missed_nov_to_expiry_brl'] == pytest.approx(exp_expiry)
    assert au['missed_nov_to_cutoff_brl'] == pytest.approx(exp_cutoff)
    assert au['missed_dec_to_cutoff_brl'] == pytest.approx(exp_dec)
    assert au['missed_nov_to_cutoff_bp'] == pytest.approx(97.0)
    assert au['missed_dec_to_cutoff_bp'] == pytest.approx(34.0)


def test_curve_decomposition_and_real_yield_share(report, inputs, fiscal):
    today = inputs['anbima_ettj']['curves']['2026-12-29']
    d_real = today['real_rate']['504'] - fiscal['curve']['real_2y']
    d_be = today['implied_inflation']['504'] - fiscal['curve']['breakeven_2y']
    assert report['curve']['real_share_2y'] == pytest.approx(d_real / (d_real + d_be) * 100)
    assert 70 < report['curve']['real_share_2y'] < 80
    assert abs(report['curve']['real_10y_change_bp']) < 2.0
    assert '2520' not in report['curve']['fixed']  # ANBIMA left 2520 du blank; never fabricated


def test_common_date_oil_fx_and_imf_changes(report, inputs):
    ptax, brent = dict(inputs['history']['ptax']), dict(inputs['history']['brent'])
    oil = report['oil']
    assert oil['date'] == '2026-12-22'
    assert oil['brl_barrel'] == pytest.approx(ptax[oil['date']] * brent[oil['date']])
    comms = inputs['commodities']
    assert oil['iron_ore_chg_pct'] == pytest.approx((comms['iron_ore']['latest'] / comms['iron_ore']['previous'] - 1) * 100)
    assert oil['soybeans_chg_pct'] == pytest.approx((comms['soybeans']['latest'] / comms['soybeans']['previous'] - 1) * 100)
    assert oil['sugar_chg_pct'] == pytest.approx((comms['sugar']['latest'] / comms['sugar']['previous'] - 1) * 100)
    assert oil['iron_ore_chg_pct'] < 0 and oil['soybeans_chg_pct'] < 0 and oil['sugar_chg_pct'] < 0


def test_every_source_is_dated_and_linked(report):
    assert len(report['sources']) >= 15
    for source in report['sources']:
        assert source['url'].startswith('https://') and source['label'] and date.fromisoformat(source['date'])
        assert source['date'] <= report['as_of']


def test_languages_have_matching_fields_and_placeholders(report):
    def fields(value):
        if isinstance(value, str):
            return {field for _, field, _, _ in string.Formatter().parse(value) if field}
        if isinstance(value, dict):
            return {key: fields(item) for key, item in value.items()}
        return [fields(item) for item in value]
    assert fields(TEXT['en']) == fields(TEXT['pt']) == fields(TEXT['fr'])
    assert set(yearend_values(report, 'en')) == set(yearend_values(report, 'pt')) == set(yearend_values(report, 'fr'))


def test_note_copy_has_no_em_dashes():
    source = (ROOT / 'src' / 'yearend_content.py').read_text(encoding='utf-8')
    assert '—' not in source


@pytest.mark.parametrize('lang', ['en', 'pt', 'fr'])
def test_first_screen_states_the_call_and_archived_notes_stay(thesis, inputs, risk_report, lang):
    blocks = render(lang, thesis, inputs, TODAY, 'quant', risk_report)
    page = ''.join(blocks.values())
    text = unescape(re.sub(r'<[^>]+>', ' ', page))
    assert not re.search(r'\{[a-z_0-9]+\}', text)
    hero = unescape(blocks['hero'])
    assert 'datetime="2026-12-30"' in hero
    assert ('13.42' if lang == 'en' else '13,42') in hero
    assert ('14.00' if lang == 'en' else '14,00') in hero
    assert ('13.00' if lang == 'en' else '13,00') in hero
    assert TEXT[lang]['status'] in hero and TEXT[lang]['ticket_label'] in hero
    assert list(blocks).index('chart_pricing') < list(blocks).index('update')
    assert page.index('id="view"') < page.index('id="update"') < page.index('id="scorecard"') < page.index('id="lab"') < page.index('id="quant"') < page.index('id="archive"')
    # All three earlier notes stay under the scorecard, newest first.
    assert (
        page.index('id="scorecard"')
        < page.index('class="previous-note"')
        < page.index('class="previous-note earlier-note"')
        < page.index('class="previous-note runoff-note"')
        < page.index('id="lab"')
    )


def test_track_record_counts_all_17_dated_calls(thesis, inputs, risk_report):
    proof = render('en', thesis, inputs, TODAY, 'quant', risk_report)['proof']
    assert '17 dated calls checked so far.' in unescape(re.sub(r'<[^>]+>', ' ', proof))
    numbers = re.findall(r'<dt>([^<]+)</dt><dd>(\d+)</dd>', proof)
    assert numbers == [('Confirmed', '7'), ('Partly right', '7'), ('Missed', '3'), ('Paper trades entered', '0')]


def test_every_cv_claim_stays_on_the_page(thesis, inputs, risk_report):
    """Recruiters check the CV against the site, so these figures must stay visible and reachable."""

    page = ''.join(render('en', thesis, inputs, TODAY, 'quant', risk_report).values())
    text = unescape(re.sub(r'<[^>]+>', ' ', page))
    for claim in ('2,700', '2.3%', '1.3%', 'Kupiec', '−4.55%', '8.1σ', '61%', '28%', '11 official data feeds', 'six commodities', 'Seven first-round elections'):
        assert claim in text, claim
    for section in ('update', 'scorecard', 'lab', 'risk', 'quant', 'commodities', 'archive', 'methods'):
        assert f'id="{section}"' in page, section


def test_market_chart_plots_step_path_and_compares_dec4_to_dec29(thesis, inputs):
    chart = render('en', thesis, inputs, TODAY)['chart_pricing']
    assert chart.count('<svg') == 2 and 'Economists (Focus steps)' in chart and 'Selic today' in chart
    assert 'Market, 29 Dec' in chart and 'Market, 4 Dec' in chart
    assert '<title' in chart and '<figcaption' in chart and '\n\n' not in chart
    desktop_svg = chart[:chart.index('</svg>')]
    right_ys = sorted(
        float(re.search(rf'y="([\d.]+)"[^>]*>{re.escape(lbl)}</text>', desktop_svg).group(1))
        for lbl in ('Market, 29 Dec', 'Market, 4 Dec', 'Economists (Focus steps)', 'Selic today')
    )
    assert all(b - a >= 15.0 for a, b in zip(right_ys, right_ys[1:]))


def test_missing_earlier_notes_do_not_break_the_page(thesis, inputs):
    old = copy.deepcopy(thesis)
    old.pop('previous_update')
    old.pop('earlier_update')
    old.pop('runoff_update')
    page = ''.join(render('en', old, inputs, TODAY).values())
    assert 'id="update"' in page and 'previous-note' not in page


def test_pdf_states_decision_and_quant_findings(thesis, inputs, tmp_path):
    from pypdf import PdfReader
    path = render_pdf(thesis, inputs, tmp_path / 'brief.pdf', 'en')
    reader = PdfReader(path)
    assert len(reader.pages) == 2
    text = re.sub(r'\s+', ' ', ' '.join(page.extract_text() for page in reader.pages))
    assert 'Zero premium in 2027, real fiscal risk in 2028.' in text
    assert '13.42%' in text and '13.29%' in text and '14.00%' in text and '13.00%' in text
    assert '27 bp' in text and '+120 bp' in text and '−R$104,000' in text and 'Paper only' in text
