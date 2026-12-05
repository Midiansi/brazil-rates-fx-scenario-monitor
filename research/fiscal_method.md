# 5 December 2026 publication: definitions and decision record

The note before the Copom's 283rd meeting (decision on 9 December). It tests the 5 November plan against the rule as published, prices what waiting cost and sets the conditions for any new trade. Market observations end on 4 December. Each series keeps its own date: PTAX and the ANBIMA curve through 4 December, U.S. Treasury yields through 3 December, Brent spot through 1 December, Focus dated 27 November.

## Inputs and reproduction

`thesis_snapshot_2026-12-05.json` freezes the official snapshot committed at `197bd9f` (the scheduled refresh of 5 December, 03:40 UTC). It adds labelled blocks:

- `anbima_ettj`: the official zero curves of 27 November to 4 December, downloaded from ANBIMA's CSV service and parsed with `parse_ettj` from `scripts/collect_study_inputs.py`. ANBIMA no longer served 24 to 26 November when this note was built, so those days have no curve. The 4 November curve comes from the saved 5 November report.
- `copom`: the 282nd meeting's decision and projections (unchanged since 5 November), the next meeting and minutes dates, and the wording of the 10 November minutes as reported by the press.
- `fed`: the 28 October decision, unchanged, and the next meeting.
- `press`: figures no official feed in this repository provides: B3 DI settlements (25, 26 and 27 November, 3 December) and closes (30 November, 4 December), the content and votes of PLP 299/2026, the second fiscal package, and the finance-minister nomination. Each carries the URL and date of the report it was copied from, and the note labels them as press-reported.
- `holidays_b3`: the national holidays used to count business days.

Run `python scripts/build_fiscal.py` to reproduce `fiscal_2026-12-05.json`, then `python scripts/generate_market_brief.py` for the PDFs and Markdown note. In `thesis.json`, `current_update_file` selects this report, `previous_update_file` the 5 November note and `earlier_update_file` the 27 October note; both stay on the page under the scorecard. The 5 November briefs are in `outputs/archive/2026-11-05/`.

## The rule test

The rule is the one published on 5 November, with the operational definition written then: "confirmed" means a filed bill that makes the centre of the 2027 target binding. Entry is at the first settlement after the trigger, only at 14.00% or above. Nothing in the rule, the size, the floor, the stop, the target or the expiry is changed here; `tests/test_fiscal.py` checks that.

| Condition | Status on 5 December | Evidence |
| --- | --- | --- |
| Holds | Met | Selic still 13.75% |
| Firm on inflation | Met | Minutes of 10 November: policy "substancialmente contracionista", "aumento significativo da incerteza", no guidance |
| Centre of the 2027 target binding | Not met | PLP 299/2026, signed 24 November, says the government *poderá* (may) freeze spending to reach the centre; the floor of R$36.6 bn still meets the target |
| January 2028 at 14.00% or above | Not met since 27 November | Settled 14.293% on 25 November and 13.672% on 27 November; 13.76% at the 4 December close |

Counting the law would have been defensible, and the note says so. It is scored as not triggered because the published condition asked for more. The plan expires on 9 December as written; the next note records the outcome.

## What is priced

The same conventions as the 5 November note. January 2028 (DI1F28) matures on 3 January 2028, 270 business days from 4 December.

**Hikes priced.** `hikes_priced` solves for a straight-line rise in the Selic to 30 June 2027, flat afterwards, so that the average overnight rate (Selic minus 0.10 pp) equals the DI rate. The result is 15 bp, against 103 bp on 4 November.

**Economists' path.** A straight line from today's Selic through the Focus year-end medians of 27 November. To January 2028 it averages 13.30%. The gap to the contract is 0.46 pp, under the plan's 0.5 pp exit.

**Who closed the gap.** The gap fell from 1.41 pp to 0.46 pp. The market's part is the fall in the contract, 14.39% to 13.76% (0.63 pp). The economists' part is the rise in their path average (0.32 pp). The two periods start on different dates (4 November and 4 December), so the split is approximate; the two parts add up to the change by construction.

**Curve.** The 2-year ANBIMA zero rate and its split between implied inflation and the real rate use the formula of the study and of the 5 November note, `d_breakeven / (d_breakeven + d_real)`, with 4 November as the base. The official curve interpolated flat-forward to 270 business days gives 13.70%, against the press-reported 13.76% close; the test requires them to agree within 10 bp.

## What waiting cost

Three hypothetical entries, none allowed by the rule, marked at the 4 December close with the plan's 116 contracts:

- the 4 November close, 14.39%: the view alone, without the trigger;
- the 25 November settlement, 14.293%: the first settlement after the law was signed, had it counted;
- the 27 November settlement, 13.672%: after the nomination, below the floor.

`mark` computes `contracts × (PU(rate_end, du_end) − PU(rate_entry, du_entry) × (1 + CDI)^(held/252))`, where `held` is the business days between entry and the mark and CDI is 13.65%. This is B3's daily correction of the contract price, so the result includes carry. Costs, margin and execution are ignored. The 4 November close is a last trade, not a settlement; the 5 November plan would have entered at a settlement.

## Re-entry

A new trade needs the three 5 November conditions, a filed second package whose savings count inside the 2027 target, and January 2028 back at 14.00% or above. At 14.00% the contract would price about 48 bp of hikes and a 0.7 pp gap to today's economists. The floor is kept from 5 November rather than re-set. New dated levels would be published before any entry.

## Limits

DI rates are press-reported; settlements and closes are labelled. The content of PLP 299/2026 comes from press summaries of the approved text, not from the law as published in the Diário Oficial. The wording of the Copom minutes is taken from press reports. The 27 November nomination date is the day the press reported it as official. ANBIMA's curve is a fitted model, forward rates contain premia, and the hikes-priced figure depends on the assumed path shape. No position was opened.
