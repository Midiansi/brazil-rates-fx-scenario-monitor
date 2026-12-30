"""Brazil Macro — production entrypoint.

Every visit reads saved local JSON summaries and pre-generated PDFs; nothing
here touches the network, generates a PDF or runs pandas.  The page is a few
large HTML blocks, cached per language and per data-file version, so the first
render and language switches stay fast.
"""
from __future__ import annotations

import importlib
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import streamlit as st

from src import chart, content, copom, copom_content, fiscal, fiscal_content, formatting, freshness, lab_content, risk, runoff, runoff_content, page, thesis, lab, yearend, yearend_content

ROOT = Path(__file__).resolve().parent
THESIS_PATH = ROOT / "research" / "thesis.json"
SNAPSHOT_PATH = ROOT / "research" / "live_snapshot.json"
STUDY_PATH = ROOT / "research" / "study_2026-10-06.json"
RISK_PATH = ROOT / "research" / "risk_2026-10-07.json"
RISK_CSV_PATH = ROOT / "research" / "risk_forecasts.csv"
UPDATE_PATH = ROOT / "research" / "yearend_2026-12-30.json"
CSS_PATH = ROOT / "src" / "style.css"
LANGUAGES = {"EN": "en", "PT": "pt", "FR": "fr"}
PDF_NAMES = {"en": "Brazil_Rates_FX_Trade_Brief.pdf", "pt": "Brazil_Rates_FX_Trade_Brief_PT.pdf", "fr": "Brazil_Rates_FX_Trade_Brief_FR.pdf"}
MODULES = (formatting, content, lab_content, runoff_content, copom_content, fiscal_content, yearend_content, freshness, chart, thesis, risk, runoff, copom, fiscal, yearend, page, lab)  # dependency order


def _mtime(path: Path | str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _refresh_modules() -> float:
    """Reload local modules after a redeploy.

    Streamlit reruns this file in a long-lived process; without this, a deploy
    that changes ``src/`` can leave stale modules in memory until a reboot.
    """

    stamps = [_mtime(module.__file__) for module in MODULES]
    if any(getattr(module, "_loaded_mtime", stamp) != stamp for module, stamp in zip(MODULES, stamps)):
        for module in MODULES:
            importlib.reload(module)
    for module, stamp in zip(MODULES, stamps):
        module._loaded_mtime = stamp
    return max(stamps + [_mtime(CSS_PATH)])


@lru_cache(maxsize=4)
def _css(version: float) -> str:
    """Stylesheet with comments and indentation stripped (sent on every rerun)."""

    try:
        raw = CSS_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
    raw = re.sub(r"\s*\n\s*", "", raw)
    raw = re.sub(r"\s*([{};,>])\s*", r"\1", raw)
    return "<style>" + raw + "</style>"


@lru_cache(maxsize=24)
def _blocks(lang: str, lens: str, today: str, versions: tuple[float, ...]) -> dict[str, str]:
    saved_thesis = thesis.load_thesis(THESIS_PATH)
    snapshot = thesis.read_json(SNAPSHOT_PATH)
    report = thesis.read_json(RISK_PATH)
    return page.render(lang, saved_thesis, snapshot, datetime.fromisoformat(today).date(), lens, report)


@lru_cache(maxsize=8)
def _pdf(path: str, version: float) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError:
        return b""


def _lens() -> str:
    """``?lens=quant`` or ``?lens=commodities`` puts that reading first; anything else means quant."""

    requested = str(st.query_params.get("lens", "quant")).lower()
    return requested if requested in page.LENSES else "quant"


def _language() -> str:
    requested = str(st.query_params.get("lang", "en")).lower()
    if "language" not in st.session_state:
        st.session_state["language"] = next((label for label, code in LANGUAGES.items() if code == requested), "EN")
    return st.session_state["language"]


st.set_page_config(page_title="Brazil Macro · Romeo Mugnier de Almeida", page_icon="🇧🇷", layout="wide")
code_version = _refresh_modules()
st.html(_css(code_version))

_language()
top_left, top_right = st.columns([5, 1.4], vertical_alignment="center")
with top_right:
    choice = st.segmented_control(
        "Language / Idioma / Langue", options=list(LANGUAGES), key="language",
        label_visibility="collapsed", width="content",
    )
if choice is None:  # clicking the active option deselects it; keep the last language
    choice = st.session_state.get("_last_language", "EN")
st.session_state["_last_language"] = choice
lang = LANGUAGES[choice]
if st.query_params.get("lang", "en") != lang:
    st.query_params["lang"] = lang

today = datetime.now(timezone.utc).date().isoformat()
blocks = _blocks(lang, _lens(), today, (code_version, _mtime(THESIS_PATH), _mtime(SNAPSHOT_PATH), _mtime(STUDY_PATH), _mtime(RISK_PATH), _mtime(UPDATE_PATH)))
with top_left:
    st.html(blocks["top"])
st.html(blocks["hero"])

pdf_path = ROOT / "outputs" / PDF_NAMES[lang]
pdf_bytes = _pdf(str(pdf_path), _mtime(pdf_path))
if pdf_bytes:
    st.download_button(
        (yearend_content.TEXT[lang]["download"] if "proof" in blocks and blocks["proof"] else content.TEXT[lang]["download"]), data=pdf_bytes, file_name=pdf_path.name, mime="application/pdf",
        help=content.TEXT[lang]["download_help"], on_click="ignore", icon=":material/download:",
    )

if "chart_pricing" in blocks:  # the first visual sits under the call
    st.markdown(blocks["chart_pricing"], unsafe_allow_html=True)
if blocks.get("proof"):
    st.html(blocks["proof"])
if "toc" in blocks:  # its own element so CSS can pin it while the sections scroll
    st.html(blocks["toc"])
for name, markup in blocks.items():
    if name == "update" and markup:
        st.html(markup)
    elif name == "lab":
        st.html(markup)
        lab.render(lang, thesis.load_thesis(THESIS_PATH), _lens())
    elif name == "risk":
        st.html(markup)
        csv_bytes = _pdf(str(RISK_CSV_PATH), _mtime(RISK_CSV_PATH))
        if csv_bytes:
            st.download_button(lab_content.TEXT[lang]["risk_download"], csv_bytes, "brazilmacro_risk_forecasts.csv", "text/csv", on_click="ignore")
    elif name.startswith("body_"):
        st.html(markup)
    elif name.startswith("chart_") and name != "chart_pricing":  # inline SVG survives only through Markdown
        st.markdown(markup, unsafe_allow_html=True)
