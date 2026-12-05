"""The 5 December (pre-Copom) publication: the 5 November rule applied as written, independent arithmetic and rendering."""
from __future__ import annotations

import copy
import json
import re
import string
from datetime import date
from html import unescape

import numpy as np
import pytest

from src.copom import MID_2027, average_cdi, business_days, contract_value, hikes_priced, zero_rate
from src.fiscal import build_fiscal, fiscal_values, mark
from src.fiscal_content import TEXT
from src.page import render
from src.pdf_brief import render_pdf

from conftest import ROOT

TODAY = date(2026, 12, 5)


def read(name):
    return json.loads((ROOT / 'research' / name).read_text())


@pytest.fixture
def inputs():
    return read('thesis_snapshot_2026-12-05.json')


@pytest.fixture
def copom():
    return read('copom_2026-11-05.json')


@pytest.fixture
def report(thesis):
    return thesis['current_update']


@pytest.fixture
def risk_report():
    return read('risk_2026-10-07.json')


def test_publication_reproduces_offline(report, inputs, copom):
    assert build_fiscal(inputs, copom) == report
    assert report['as_of'] == '2026-12-05' and report['data_as_of'] == '2026-12-04'
    assert report['inputs_file'] == 'research/thesis_snapshot_2026-12-05.json'
    assert report['previous_file'] == 'research/copom_2026-11-05.json'


def test_future_prices_cannot_change_the_publication(inputs, copom):
    altered = copy.deepcopy(inputs)
    altered['history']['ptax'].append(['2026-12-07', 20])
    altered['history']['us_2y'].append(['2026-12-07', 20])
    altered['history']['brent'].append(['2026-12-07', 1])
    altered['anbima_ettj']['curves']['2026-12-07'] = {'fixed_rate': {'21': 1, '504': 1}}
    assert build_fiscal(altered, copom) == build_fiscal(inputs, copom)


def test_the_published_plan_is_not_reset_after_the_fact(report, copom):
    """Size, floor, stop, target and expiry are the 5 November ones."""

    plan, rule = report['plan'], report['rule']
    assert (plan['contracts'], plan['dv01_brl'], plan['stop_bp'], plan['target_bp']) == (
        copom['plan']['contracts'], copom['plan']['dv01_brl'], copom['plan']['stop_bp'], copom['plan']['target_bp'])
    assert rule['entry_floor'] == copom['plan']['entry_floor'] == 14.0
    assert rule['expires'] == copom['rule']['expires'] == '2026-12-09'
    assert rule['written'] == '2026-10-27' and rule['defined'] == '2026-11-05'


def test_rule_was_not_triggered(report, inputs):
    rule, fiscal = report['rule'], inputs['press']['fiscal']
    # The law allows the centre of the target; it does not make it binding.
    assert fiscal['contingency_allowed'] and not fiscal['centre_binding']
    assert rule['conditions'] == {'copom_holds': True, 'firm_on_inflation': True, 'budget_target_in_law': False}
    assert not rule['entered'] and report['status'] == 'not_entered'
    settlements = report['contract']['settlements']
    assert settlements['2026-11-25'] >= 14.0 > settlements['2026-11-27']  # the floor held until the nomination
    assert not rule['floor_met_since_named']
    assert report['plan']['gap_exit_met']  # the plan's own exit: gap under 0.5 pp


def test_business_days_match_an_independent_calendar(inputs):
    holidays = [d for d in inputs['holidays_b3']]
    expected = int(np.busday_count('2026-12-04', '2028-01-03', holidays=holidays))
    assert business_days(date(2026, 12, 4), date(2028, 1, 3), {date.fromisoformat(d) for d in holidays}) == expected == 270


def test_official_curve_agrees_with_the_press_quote(report, inputs):
    contract = report['contract']
    curve = {int(k): v for k, v in inputs['anbima_ettj']['curves']['2026-12-04']['fixed_rate'].items()}
    assert contract['anbima_interpolated'] == pytest.approx(zero_rate(curve, 270))
    assert abs(contract['anbima_interpolated'] - contract['rate']) < 0.10


def test_hikes_priced_solve_for_the_contract_rate(report):
    start, end = date(2026, 12, 4), date(2028, 1, 3)
    selic, rate = report['decision']['selic'], report['contract']['rate']
    hikes = report['priced']['hikes_bp_by_mid_2027']
    path = [(start, selic), (MID_2027, selic + hikes / 100), (end, selic + hikes / 100)]
    assert average_cdi(path, start, end) == pytest.approx(rate, abs=1e-6)
    assert 0 < hikes < 25  # the note says "about 15"
    floor = report['plan']['hikes_at_floor_bp']
    assert floor == pytest.approx(hikes_priced(14.0, selic, start, end)) and 40 < floor < 60


def test_gap_is_split_between_market_and_economists(report, copom):
    focus = report['focus']['selic']
    start, end = date(2026, 12, 4), date(2028, 1, 3)
    path = average_cdi([(start, 13.75), (date(2026, 12, 31), focus['2026']), (date(2027, 12, 31), focus['2027']),
                        (date(2028, 12, 31), focus['2028']), (date(2029, 12, 31), focus['2029'])], start, end)
    priced = report['priced']
    assert priced['survey_path_average'] == pytest.approx(path)
    assert priced['gap_pp'] == pytest.approx(13.76 - path) and priced['gap_pp'] < 0.5
    assert priced['previous_gap_pp'] == copom['priced']['gap_pp']
    assert priced['closed_by_market_pp'] + priced['closed_by_survey_pp'] == pytest.approx(priced['previous_gap_pp'] - priced['gap_pp'])
    assert priced['closed_by_market_pp'] == pytest.approx(14.39 - 13.76)


def test_curve_change_is_recomputed_from_the_raw_curves(report, inputs, copom):
    today = inputs['anbima_ettj']['curves']['2026-12-04']
    old = read('thesis_snapshot_2026-11-05.json')['anbima_ettj']['curves']['2026-11-04']
    d_be = today['implied_inflation']['504'] - old['implied_inflation']['504']
    d_real = today['real_rate']['504'] - old['real_rate']['504']
    assert report['curve']['breakeven_share'] == pytest.approx(d_be / (d_be + d_real) * 100)
    assert report['curve']['two_year_change_bp'] == pytest.approx((today['fixed_rate']['504'] - old['fixed_rate']['504']) * 100)


def test_marking_a_hypothetical_entry(report, inputs):
    holidays = {date.fromisoformat(d) for d in inputs['holidays_b3']}
    maturity, cutoff = date(2028, 1, 3), date(2026, 12, 4)
    # Entered and marked on the same day at the same rate: nothing gained.
    assert mark(13.76, cutoff, 13.76, cutoff, 116, 13.65, holidays, maturity) == pytest.approx(0, abs=1e-6)
    rows = {row['key']: row for row in report['plan']['entries']}
    for row in rows.values():
        start = date.fromisoformat(row['date'])
        held = business_days(start, cutoff, holidays)
        paid = contract_value(row['rate'], business_days(start, maturity, holidays)) * 1.1365 ** (held / 252)
        assert row['pnl_brl'] == pytest.approx(116 * (contract_value(13.76, 270) - paid))
        assert row['move_bp'] == pytest.approx((row['rate'] - 13.76) * 100)
        assert not row['allowed']
    # Higher entries made more; the post-news entry, below the floor, lost.
    assert rows['note']['pnl_brl'] > rows['law']['pnl_brl'] > 0 > rows['named']['pnl_brl']
    assert not rows['named']['above_floor'] and rows['law']['above_floor']
    # About R$1,000 per basis point, plus a little carry.
    assert rows['note']['pnl_brl'] == pytest.approx(63 * 1000, rel=0.05)


def test_reais_per_barrel_use_the_same_day_for_both_series(report, inputs, copom):
    ptax, brent = dict(inputs['history']['ptax']), dict(inputs['history']['brent'])
    oil = report['oil']
    assert oil['brl_barrel'] == pytest.approx(ptax[oil['date']] * brent[oil['date']])
    assert oil['brl_barrel_previous'] == copom['oil']['brl_barrel']['latest']


def test_fx_window_uses_official_closes_only(report, inputs):
    ptax = dict(inputs['history']['ptax'])
    window = {d: v for d, v in ptax.items() if '2026-11-04' < d <= '2026-12-04'}
    assert report['fx']['high'] == max(window.values()) and report['fx']['high_date'] == '2026-11-23'
    assert report['fx']['latest'] == ptax['2026-12-04']


def test_every_source_is_dated_and_linked(report):
    assert len(report['sources']) >= 10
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
    assert set(fiscal_values(report, 'en')) == set(fiscal_values(report, 'pt')) == set(fiscal_values(report, 'fr'))


def test_note_copy_has_no_em_dashes():
    source = (ROOT / 'src' / 'fiscal_content.py').read_text(encoding='utf-8')
    assert '—' not in source


@pytest.mark.parametrize('lang', ['en', 'pt', 'fr'])
def test_the_first_screen_states_the_call_and_the_rule(thesis, inputs, risk_report, lang):
    blocks = render(lang, thesis, inputs, TODAY, 'quant', risk_report)
    page = ''.join(blocks.values())
    text = unescape(re.sub(r'<[^>]+>', ' ', page))
    assert not re.search(r'\{[a-z_0-9]+\}', text)
    hero = unescape(blocks['hero'])
    assert 'datetime="2026-12-05"' in hero
    assert ('13.76' if lang == 'en' else '13,76') in hero and ('14.00' if lang == 'en' else '14,00') in hero
    assert TEXT[lang]['status'] in hero and TEXT[lang]['ticket_label'] in hero
    assert list(blocks).index('chart_pricing') < list(blocks).index('update')
    assert page.index('id="view"') < page.index('id="update"') < page.index('id="scorecard"') < page.index('id="lab"') < page.index('id="quant"') < page.index('id="archive"')
    # Both earlier notes stay, newest first.
    assert page.index('id="scorecard"') < page.index('class="previous-note"') < page.index('class="previous-note earlier-note"') < page.index('id="lab"')


def test_track_record_counts_every_scored_call(thesis, inputs, risk_report):
    proof = render('en', thesis, inputs, TODAY, 'quant', risk_report)['proof']
    assert '14 dated calls checked so far.' in unescape(re.sub(r'<[^>]+>', ' ', proof))
    numbers = re.findall(r'<dt>([^<]+)</dt><dd>(\d+)</dd>', proof)
    assert numbers == [('Confirmed', '6'), ('Partly right', '6'), ('Missed', '2'), ('Paper trades entered', '0')]


def test_every_cv_claim_stays_on_the_page(thesis, inputs, risk_report):
    """Recruiters check the CV against the site, so these figures must stay visible and reachable."""

    page = ''.join(render('en', thesis, inputs, TODAY, 'quant', risk_report).values())
    text = unescape(re.sub(r'<[^>]+>', ' ', page))
    for claim in ('2,700', '2.3%', '1.3%', 'Kupiec', '−4.55%', '8.1σ', '61%', '28%', '11 official data feeds', 'six commodities', 'Seven first-round elections'):
        assert claim in text, claim
    for section in ('update', 'scorecard', 'lab', 'risk', 'quant', 'commodities', 'archive', 'methods'):
        assert f'id="{section}"' in page, section


def test_the_market_chart_compares_both_notes(thesis, inputs):
    chart = render('en', thesis, inputs, TODAY)['chart_pricing']
    assert chart.count('<svg') == 2 and 'Economists (Focus)' in chart and 'Selic today' in chart
    assert 'Market, 4 Dec' in chart and 'Market, 4 Nov' in chart
    assert '<title' in chart and '<figcaption' in chart and '\n\n' not in chart


def test_missing_earlier_notes_do_not_break_the_page(thesis, inputs):
    old = copy.deepcopy(thesis)
    old.pop('previous_update')
    old.pop('earlier_update')
    page = ''.join(render('en', old, inputs, TODAY).values())
    assert 'id="update"' in page and 'previous-note' not in page


def test_pdf_states_the_plan_and_what_it_cost(thesis, inputs, tmp_path):
    from pypdf import PdfReader
    path = render_pdf(thesis, inputs, tmp_path / 'brief.pdf', 'en')
    text = re.sub(r'\s+', ' ', ' '.join(page.extract_text() for page in PdfReader(path).pages))
    assert 'Receive DI January 2028' in text
    assert 'Did my rule trigger?' in text and 'What did waiting cost?' in text and 'Paper only' in text
    assert '+R$65,000' in text and '13.76%' in text
