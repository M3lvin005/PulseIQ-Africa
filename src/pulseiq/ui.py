"""Streamlit UI helpers."""

from __future__ import annotations

import re
from collections.abc import Callable
from html import escape
from typing import Any

import pandas as pd
import streamlit as st

from .analytics import format_currency
from .brand import BRAND_SYMBOL
from .datasets import AssessmentStatus, DatasetAssessment, DatasetCapability, IssueSeverity
from .exports import safe_csv_bytes
from .portfolio_metrics import MetricStatus, MetricValue
from .privacy import DEMO_PRIVACY_POLICY
from .ui_models import ChartViewModel, EvidenceItem, InspectorState, JobProgress

THEME_MODES = ("System", "Light", "Dark")

LIGHT_THEME_TOKENS = """
        --pulse-color-scheme: light;
        --pulse-heading: #0B1F1C;
        --pulse-text: #1B2B28;
        --pulse-muted: #546A65;
        --pulse-border: #D5E2DE;
        --pulse-border-strong: #B6CBC4;
        --pulse-accent: #087A5B;
        --pulse-accent-strong: #065F46;
        --pulse-accent-soft: #E6F4EF;
        --pulse-accent-text: #065F46;
        --pulse-on-accent: #FFFFFF;
        --pulse-info: #0E7490;
        --pulse-success: #087A5B;
        --pulse-warning: #976000;
        --pulse-danger: #B9382F;
        --pulse-warning-track: #E7B957;
        --pulse-danger-track: #D66B63;
        --pulse-canvas: #F3F6FA;
        --pulse-surface: #FFFFFF;
        --pulse-surface-raised: #FFFFFF;
        --pulse-field: #FFFFFF;
        --pulse-table-head: #EAF5F1;
        --pulse-hover: #EDF7F3;
        --pulse-overlay: rgba(255, 255, 255, 0.96);
        --pulse-glass: rgba(255, 255, 255, 0.82);
        --pulse-glass-border: rgba(255, 255, 255, 0.72);
        --pulse-shadow-sm: none;
        --pulse-shadow-md: none;
        --pulse-shadow-float: none;
        --pulse-hero-start: linear-gradient(135deg, #091E2C 0%, #0A3D34 55%, #087A5B 100%);
        --pulse-hero-mid: #0A3D34;
        --pulse-hero-end: #087A5B;
        --pulse-hero-text: #FFFFFF;
        --pulse-hero-muted: #D3EFE6;
        --pulse-hero-pill: rgba(255, 255, 255, 0.14);
        --pulse-hero-pill-border: rgba(255, 255, 255, 0.28);
        --pulse-brand-shadow: none;
"""

DARK_THEME_TOKENS = """
        --pulse-color-scheme: dark;
        --pulse-heading: #ECFDF7;
        --pulse-text: #D7EBE4;
        --pulse-muted: #98B5AC;
        --pulse-border: #243D37;
        --pulse-border-strong: #36574E;
        --pulse-accent: #34D399;
        --pulse-accent-strong: #6EE7B7;
        --pulse-accent-soft: #12382E;
        --pulse-accent-text: #6EE7B7;
        --pulse-on-accent: #06211A;
        --pulse-info: #5EEAD4;
        --pulse-success: #34D399;
        --pulse-warning: #F0C66D;
        --pulse-danger: #FF938A;
        --pulse-warning-track: #A97922;
        --pulse-danger-track: #B85750;
        --pulse-canvas: #09111F;
        --pulse-surface: #0F1E1B;
        --pulse-surface-raised: #142723;
        --pulse-field: #0D1B18;
        --pulse-table-head: #153029;
        --pulse-hover: #17352D;
        --pulse-overlay: rgba(15, 30, 27, 0.97);
        --pulse-glass: rgba(20, 39, 35, 0.82);
        --pulse-glass-border: rgba(110, 231, 183, 0.22);
        --pulse-shadow-sm: none;
        --pulse-shadow-md: none;
        --pulse-shadow-float: none;
        --pulse-hero-start: linear-gradient(135deg, #07131D 0%, #0B2D26 60%, #0E5A47 100%);
        --pulse-hero-mid: #0B2D26;
        --pulse-hero-end: #0E5A47;
        --pulse-hero-text: #F2FDF9;
        --pulse-hero-muted: #C6ECE0;
        --pulse-hero-pill: rgba(255, 255, 255, 0.10);
        --pulse-hero-pill-border: rgba(255, 255, 255, 0.22);
        --pulse-brand-shadow: none;
"""

CSS = """
<style>
    [data-testid="stTabs"] [role="tablist"] {
        width: fit-content;
        max-width: 100%;
        gap: 0.25rem;
        padding: 0.25rem;
        border: 1px solid var(--pulse-border);
        border-radius: 999px;
        background: var(--pulse-canvas);
    }
    [data-testid="stTabs"] [role="tab"] {
        color: var(--pulse-text) !important;
        min-height: 38px;
        padding: 0.45rem 1rem;
        border: none !important;
        border-radius: 999px !important;
        background: transparent !important;
        cursor: pointer;
    }
    [data-testid="stTabs"] [role="tab"] p {
        color: inherit !important;
        min-height: 0;
        white-space: nowrap;
    }
    [data-testid="stTabs"] .react-aria-SelectionIndicator,
    [data-testid="stTabs"] [data-baseweb="tab-highlight"] {
        display: none;
    }
    [data-testid="stTabs"] [role="tab"][aria-selected="true"],
    [data-testid="stTabs"] [role="tab"][aria-selected="true"] p {
        color: var(--pulse-on-accent) !important;
        font-weight: 700;
    }
    [data-testid="stTabs"] [role="tab"][aria-selected="true"] {
        background: var(--pulse-accent) !important;
        box-shadow: var(--pulse-shadow-sm);
    }
    button, input, textarea, select, [role="tab"], .react-aria-ComboBox {
        box-shadow: none !important;
    }
    button:focus:not(:focus-visible), [role="tab"]:focus:not(:focus-visible),
    input:focus:not(:focus-visible), textarea:focus:not(:focus-visible) {
        outline: none !important;
    }
    [data-testid="stTabs"] [role="tab"]::after {
        display: none !important;
    }
    button, [role="option"], summary { cursor: pointer; }
    button:disabled, [aria-disabled="true"] { cursor: not-allowed; }
    input, textarea { cursor: text; }
    [role="group"]:has(> input[role="combobox"]),
    .react-aria-ComboBox:focus-within {
        border-color: var(--pulse-border-strong) !important;
        box-shadow: none !important;
    }
    .stButton > button:active, .stDownloadButton > button:active,
    [data-testid="stTabs"] [role="tab"]:active {
        background: var(--pulse-accent-soft);
        color: var(--pulse-accent-text);
    }
    @media (hover: hover) and (pointer: fine) {
        [data-testid="stTabs"] [role="tab"]:hover {
            background: var(--pulse-hover);
            color: var(--pulse-accent-text) !important;
        }
    }
    @supports not (backdrop-filter: blur(1px)) {
        [data-testid="stTabs"] [role="tablist"] { background: var(--pulse-surface-raised); }
    }
    :root {
__THEME_TOKENS__
        --pulse-space-1: 0.25rem;
        --pulse-space-2: 0.5rem;
        --pulse-space-3: 0.75rem;
        --pulse-space-4: 1rem;
        --pulse-space-5: 1.5rem;
        --pulse-space-6: 2rem;
        --pulse-space-7: 3rem;
        --pulse-radius-sm: 0.5rem;
        --pulse-radius-md: 0.625rem;
        --pulse-radius-lg: 0.875rem;
        --pulse-radius-xl: 1rem;
        --pulse-transition: 180ms ease;
    }
__SYSTEM_THEME__
    html {
        color-scheme: __COLOR_SCHEME__;
        background: var(--pulse-canvas);
    }
    html, body, [class*="css"] {
        font-family: "Aptos", "Inter", "Segoe UI", system-ui, sans-serif;
    }
    .stApp {
        background: var(--pulse-canvas);
        color: var(--pulse-text);
        transition: background-color var(--pulse-transition), color var(--pulse-transition);
    }
    [data-testid="stHeader"] {
        background: transparent;
    }
    .stApp a {
        color: var(--pulse-accent-text);
    }
    .main .block-container, [data-testid="stMainBlockContainer"] {
        padding: 4.25rem clamp(var(--pulse-space-4), 2.5vw, 2.5rem) var(--pulse-space-7);
        max-width: 1440px;
    }
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] {
        gap: var(--pulse-space-5);
    }
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        min-width: 0;
    }
    [data-testid="stColumn"] > [data-testid="stVerticalBlock"] {
        gap: var(--pulse-space-4);
    }
    [data-testid="stHorizontalBlock"] {
        gap: var(--pulse-space-4);
    }
    h1, h2, h3 {
        color: var(--pulse-heading);
        letter-spacing: -0.025em;
    }
    h1 {
        font-size: clamp(1.8rem, 3vw, 2.6rem);
        line-height: 1.12;
    }
    h2 {
        font-size: clamp(1.25rem, 2vw, 1.55rem);
        line-height: 1.2;
    }
    [data-testid="stMainBlockContainer"] p,
    [data-testid="stMainBlockContainer"] li {
        line-height: 1.55;
    }
    [data-testid="stSidebar"] {
        background: var(--pulse-surface);
        border-right: 1px solid var(--pulse-border);
    }
    [data-testid="stSidebar"] > div:first-child {
        padding-top: 1.35rem;
    }
    [data-testid="stSidebar"] * {
        color: var(--pulse-text);
    }
    [data-testid="stSidebar"] [data-testid="stWidgetLabel"] p {
        color: var(--pulse-muted);
        font-size: 0.72rem;
        font-weight: 700;
        letter-spacing: 0.08em;
        text-transform: uppercase;
    }
    [data-testid="stWidgetLabel"] p {
        color: var(--pulse-muted) !important;
    }
    [data-testid="stWidgetLabel"],
    [data-testid="stMetricLabel"] {
        color: var(--pulse-muted) !important;
    }
    [data-testid="stSidebar"] div[role="radiogroup"] {
        gap: 0.25rem;
    }
    [data-testid="stSidebar"] div[role="radiogroup"] label {
        min-height: 40px;
        padding: 0.5rem 0.9rem;
        border-radius: 999px;
        transition: background-color var(--pulse-transition), color var(--pulse-transition);
    }
    [data-testid="stSidebar"] div[role="radiogroup"]
        label > div:first-child:not(:has([data-testid="stMarkdownContainer"])) {
        display: none !important;
    }
    [data-testid="stSidebar"] div[role="radiogroup"] label p {
        color: var(--pulse-text) !important;
        margin: 0 !important;
    }
    [data-testid="stSidebar"] div[role="radiogroup"] label:hover {
        background: var(--pulse-hover);
    }
    [data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) {
        background: var(--pulse-accent-soft);
    }
    [data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) p {
        color: var(--pulse-accent-text);
        font-weight: 700;
    }
    .pulse-brand {
        display: flex;
        align-items: center;
        gap: var(--pulse-space-3);
        padding: var(--pulse-space-1) 0.15rem 1.35rem;
    }
    .pulse-brand-mark {
        display: grid;
        place-items: center;
        width: 42px;
        height: 42px;
        flex: 0 0 42px;
        border-radius: 0.75rem;
        color: var(--pulse-hero-text) !important;
        background: #0B1739;
        box-shadow: var(--pulse-brand-shadow);
        font-size: 0.72rem;
        font-weight: 800;
        letter-spacing: -0.04em;
    }
    .pulse-brand-mark svg {
        width: 36px;
        height: 36px;
        display: block;
    }
    .pulse-brand-name {
        display: block;
        color: var(--pulse-heading) !important;
        font-weight: 800;
        line-height: 1.1;
    }
    .pulse-brand-meta {
        display: block;
        margin-top: 0.18rem;
        color: var(--pulse-muted) !important;
        font-size: 0.76rem;
    }
    .pulse-hero {
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-xl);
        padding: clamp(1rem, 2.2vw, 1.5rem) clamp(1.2rem, 2.5vw, 1.75rem);
        background: var(--pulse-hero-start);
        box-shadow: var(--pulse-shadow-md);
        margin-bottom: 1rem;
        overflow: hidden;
    }
    .pulse-hero h1 {
        max-width: 780px;
        margin: 0.5rem 0 0.35rem;
        color: var(--pulse-hero-text);
    }
    .pulse-hero p {
        max-width: 760px;
        color: var(--pulse-hero-muted);
        font-size: 0.98rem;
        margin-bottom: 0;
    }
    .pulse-card {
        display: flex;
        flex-direction: column;
        justify-content: flex-start;
        height: 100%;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        padding: var(--pulse-space-4);
        background: var(--pulse-surface);
        min-height: 108px;
        margin-bottom: 0.75rem;
        box-shadow: var(--pulse-shadow-sm);
    }
    .pulse-card strong {
        color: var(--pulse-heading);
        display: block;
        margin-bottom: 0.25rem;
    }
    .pulse-card span {
        color: var(--pulse-muted);
        font-size: 0.92rem;
    }
    .pulse-workflow {
        margin: 0 0 var(--pulse-space-5);
        padding: var(--pulse-space-4);
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        background: var(--pulse-glass);
        background: color-mix(in srgb, var(--pulse-glass) 88%, var(--pulse-surface));
        border-color: var(--pulse-glass-border);
        box-shadow: var(--pulse-shadow-sm);
        backdrop-filter: blur(16px) saturate(125%);
        -webkit-backdrop-filter: blur(16px) saturate(125%);
    }
    .pulse-workflow-head {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: var(--pulse-space-4);
        margin-bottom: var(--pulse-space-4);
    }
    .pulse-workflow-head strong {
        color: var(--pulse-heading);
        font-size: 0.94rem;
    }
    .pulse-workflow-head span {
        color: var(--pulse-muted);
        font-size: 0.78rem;
    }
    .pulse-workflow ol {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: var(--pulse-space-3);
        margin: 0;
        padding: 0;
        list-style: none;
        counter-reset: pulse-stage;
    }
    .pulse-workflow li {
        position: relative;
        min-width: 0;
        min-height: 92px;
        padding: var(--pulse-space-3) var(--pulse-space-3) var(--pulse-space-3) 3.25rem;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-md);
        background: var(--pulse-surface-raised);
        counter-increment: pulse-stage;
    }
    .pulse-workflow li::before {
        content: counter(pulse-stage);
        position: absolute;
        top: var(--pulse-space-3);
        left: var(--pulse-space-3);
        display: grid;
        width: 28px;
        height: 28px;
        place-items: center;
        border: 1px solid var(--pulse-border-strong);
        border-radius: 50%;
        color: var(--pulse-muted);
        background: var(--pulse-surface);
        font-size: 0.76rem;
        font-weight: 800;
    }
    .pulse-workflow li.is-current {
        border-color: var(--pulse-accent);
        background: var(--pulse-accent-soft);
    }
    .pulse-workflow li.is-current::before {
        color: var(--pulse-on-accent);
        background: var(--pulse-accent);
        border-color: var(--pulse-accent);
    }
    .pulse-workflow li.is-ready::before {
        color: var(--pulse-surface);
        background: var(--pulse-success);
        border-color: var(--pulse-success);
    }
    .pulse-workflow li.is-warning::before {
        color: var(--pulse-canvas);
        background: var(--pulse-warning);
        border-color: var(--pulse-warning);
    }
    .pulse-workflow li.is-blocked::before {
        color: var(--pulse-surface);
        background: var(--pulse-danger);
        border-color: var(--pulse-danger);
    }
    .pulse-workflow-label {
        display: block;
        min-width: 0;
        overflow-wrap: anywhere;
        color: var(--pulse-heading);
        font-size: 0.84rem;
        font-weight: 750;
        line-height: 1.25;
    }
    .pulse-workflow-value {
        display: block;
        margin-top: var(--pulse-space-1);
        color: var(--pulse-muted);
        font-size: 0.76rem;
        line-height: 1.4;
    }
    .st-key-data_intake,
    .st-key-risk_filters,
    .st-key-portfolio_filters,
    .st-key-portfolio_insights,
    .st-key-report_context,
    .st-key-report_delivery {
        margin-bottom: var(--pulse-space-5);
        padding: var(--pulse-space-4);
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        background: var(--pulse-glass);
        background: color-mix(in srgb, var(--pulse-glass) 88%, var(--pulse-surface));
        border-color: var(--pulse-glass-border);
        box-shadow: var(--pulse-shadow-sm);
        backdrop-filter: blur(16px) saturate(125%);
        -webkit-backdrop-filter: blur(16px) saturate(125%);
    }
    .st-key-data_intake [data-testid="stFileUploaderDropzone"] {
        min-height: 112px;
    }
    .st-key-risk_filters [data-testid="stHorizontalBlock"] {
        gap: var(--pulse-space-3);
    }
    .st-key-portfolio_filters [data-testid="stHorizontalBlock"],
    .st-key-report_delivery [data-testid="stHorizontalBlock"] {
        gap: var(--pulse-space-3);
    }
    .st-key-portfolio_insights ul,
    .st-key-report_context ul {
        margin-bottom: 0;
        padding-left: var(--pulse-space-5);
    }
    .status-pill {
        display: inline-block;
        padding: 0.28rem 0.58rem;
        border-radius: 999px;
        background: var(--pulse-hero-pill);
        color: var(--pulse-hero-text);
        font-size: 0.78rem;
        font-weight: 700;
        border: 1px solid var(--pulse-hero-pill-border);
    }
    .pulse-trust {
        margin: 0 0 1.1rem;
        padding: 1rem 1.1rem;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        background: var(--pulse-surface);
        box-shadow: var(--pulse-shadow-sm);
    }
    .pulse-trust-head {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        gap: 1rem;
        margin-bottom: 0.75rem;
    }
    .pulse-trust-head strong {
        color: var(--pulse-heading);
        font-size: 0.93rem;
    }
    .pulse-trust-head span {
        color: var(--pulse-muted);
        font-size: 0.78rem;
    }
    .pulse-trust ol {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 0.75rem;
        margin: 0;
        padding: 0;
        list-style: none;
    }
    .pulse-trust li {
        min-width: 0;
        padding: 0.75rem 0.9rem;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-md);
        background: var(--pulse-canvas);
    }
    .pulse-trust li.is-ready { border-color: var(--pulse-accent); background: var(--pulse-accent-soft); }
    .pulse-trust li.is-warning { border-color: var(--pulse-warning-track); }
    .pulse-trust li.is-blocked { border-color: var(--pulse-danger-track); }
    .pulse-trust-label {
        display: block;
        color: var(--pulse-muted);
        font-size: 0.72rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        text-transform: uppercase;
    }
    .pulse-trust-value {
        display: block;
        margin-top: 0.2rem;
        color: var(--pulse-heading);
        font-size: 0.87rem;
        font-weight: 700;
        white-space: normal;
        overflow-wrap: anywhere;
    }
    [data-baseweb="select"] > div,
    .react-aria-ComboBox {
        cursor: pointer !important;
    }
    [data-baseweb="select"] input,
    .react-aria-ComboBox input[role="combobox"] {
        caret-color: transparent !important;
        cursor: pointer !important;
        user-select: none !important;
    }
    div[data-testid="stMetric"] {
        background: var(--pulse-surface);
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        padding: 0.9rem 1rem;
        min-height: 112px;
        box-shadow: var(--pulse-shadow-sm);
    }
    [data-testid="stMetricLabel"] p {
        color: var(--pulse-muted) !important;
        font-size: 0.82rem;
    }
    [data-testid="stMetricValue"] {
        color: var(--pulse-heading) !important;
        font-size: clamp(1.45rem, 2vw, 1.85rem);
        font-variant-numeric: tabular-nums;
        font-weight: 750;
    }
    div[data-testid="stPlotlyChart"], [data-testid="stDataFrame"] {
        overflow: hidden;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        background: var(--pulse-surface);
        box-shadow: var(--pulse-shadow-sm);
    }
    .js-plotly-plot .plotly .main-svg,
    .js-plotly-plot .plotly .bg {
        background: transparent !important;
        fill: transparent !important;
    }
    .js-plotly-plot .xtick text,
    .js-plotly-plot .ytick text,
    .js-plotly-plot .gtitle,
    .js-plotly-plot .xtitle,
    .js-plotly-plot .ytitle,
    .js-plotly-plot .legendtext {
        fill: var(--pulse-text) !important;
    }
    .js-plotly-plot .gridlayer path {
        stroke: var(--pulse-border) !important;
    }
    .stButton > button,
    .stDownloadButton > button,
    [data-testid="stLinkButton"] a,
    [data-testid="stFormSubmitButton"] > button,
    [data-testid="stFileUploaderDropzone"] button {
        min-height: 44px;
        border-radius: 999px !important;
        padding-inline: 1.25rem !important;
        font-weight: 700;
        transition: background-color var(--pulse-transition), border-color var(--pulse-transition),
            color var(--pulse-transition), transform var(--pulse-transition);
    }
    a,
    .stMarkdown a {
        color: var(--pulse-accent-text);
        font-weight: 600;
        text-decoration: none !important;
    }
    a:hover,
    .stMarkdown a:hover {
        opacity: 0.85;
    }
    [data-testid="stHeaderActionElements"] {
        display: none !important;
    }
    [data-testid="stHeader"] {
        background: transparent !important;
        height: 2.25rem !important;
        min-height: 2.25rem !important;
    }
    [data-testid="stMainBlockContainer"],
    .main .block-container {
        padding-top: 0.75rem !important;
        padding-bottom: 2.5rem;
        max-width: 1200px;
    }
    .stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {
        color: var(--pulse-on-accent);
        background: var(--pulse-accent);
        border-color: var(--pulse-accent);
    }
    .stButton > button[kind="secondary"], .stDownloadButton > button[kind="secondary"] {
        color: var(--pulse-text);
        background: var(--pulse-surface);
        border-color: var(--pulse-border-strong);
    }
    @media (hover: hover) {
        .stButton > button[kind="secondary"]:hover,
        .stDownloadButton > button[kind="secondary"]:hover {
            color: var(--pulse-accent-text);
            background: var(--pulse-hover);
            border-color: var(--pulse-accent);
        }
    }
    [data-baseweb="input"] > div,
    [data-baseweb="select"] > div,
    [data-baseweb="textarea"] > div,
    [data-testid="stFileUploaderDropzone"],
    [data-testid="stNumberInputContainer"] {
        color: var(--pulse-text) !important;
        background: var(--pulse-field) !important;
        border-color: var(--pulse-border-strong) !important;
    }
    .react-aria-ComboBox {
        border: 1px solid var(--pulse-border-strong);
        border-radius: var(--pulse-radius-md);
        background: var(--pulse-field);
    }
    .react-aria-ComboBox input[role="combobox"],
    .react-aria-ComboBox button,
    [data-testid="stNumberInput"] button {
        color: var(--pulse-text) !important;
        background: var(--pulse-field) !important;
        border-color: var(--pulse-border-strong) !important;
    }
    [data-testid="stNumberInput"] button:hover,
    .react-aria-ComboBox button:hover {
        color: var(--pulse-accent-text) !important;
        background: var(--pulse-hover) !important;
    }
    [data-baseweb="popover"],
    [role="listbox"] {
        color: var(--pulse-text) !important;
        background: var(--pulse-surface-raised) !important;
        border: 1px solid var(--pulse-border-strong) !important;
        box-shadow: var(--pulse-shadow-float);
    }
    [role="option"] {
        color: var(--pulse-text) !important;
        background: transparent !important;
    }
    [role="option"][aria-selected="true"],
    [role="option"]:hover {
        color: var(--pulse-heading) !important;
        background: var(--pulse-hover) !important;
    }
    input, textarea, select {
        color: var(--pulse-text) !important;
        background: var(--pulse-field) !important;
    }
    [data-testid="stAlert"] {
        color: var(--pulse-text) !important;
        background: var(--pulse-surface-raised) !important;
        border: 1px solid var(--pulse-border-strong) !important;
        border-radius: var(--pulse-radius-md);
    }
    [data-testid="stAlert"] * {
        color: var(--pulse-text) !important;
    }
    [data-testid="stRadio"] label,
    [data-testid="stRadio"] label *,
    [data-testid="stFileUploader"] label,
    [data-testid="stFileUploader"] label *,
    [data-testid="stFileUploaderDropzone"] * {
        color: var(--pulse-text) !important;
    }
    [data-testid="stFileUploaderDropzone"] button {
        color: var(--pulse-text) !important;
        background: var(--pulse-surface) !important;
        border: 1px solid var(--pulse-border-strong) !important;
    }
    [data-testid="stCode"],
    [data-testid="stCode"] pre,
    [data-testid="stCode"] code {
        color: var(--pulse-text) !important;
        background: var(--pulse-surface-raised) !important;
        border-color: var(--pulse-border) !important;
    }
    [data-testid="stTooltipIcon"] svg {
        color: var(--pulse-muted) !important;
        fill: var(--pulse-muted) !important;
    }
    [data-testid="stMetricValue"],
    [data-testid="stMetricValue"] > div {
        white-space: normal !important;
        overflow: visible !important;
        text-overflow: clip !important;
        font-size: clamp(1.1rem, 1.7vw, 1.5rem) !important;
        line-height: 1.2 !important;
    }
    .pulse-card {
        height: 100%;
    }
    [data-testid="stExpander"] {
        overflow: hidden;
        color: var(--pulse-text);
        background: var(--pulse-surface);
        border-color: var(--pulse-border);
        border-radius: var(--pulse-radius-md);
    }
    [data-testid="stExpander"] summary,
    [data-testid="stExpander"] summary * {
        color: var(--pulse-text) !important;
    }
    [data-testid="stMetricLabel"] * {
        color: var(--pulse-muted) !important;
    }
    .st-key-theme_switcher,
    .st-key-mobile_navigation {
        background: var(--pulse-glass);
        background: color-mix(in srgb, var(--pulse-glass) 90%, var(--pulse-surface));
        border-color: var(--pulse-glass-border);
        backdrop-filter: blur(16px) saturate(130%);
        -webkit-backdrop-filter: blur(16px) saturate(130%);
    }
    .st-key-theme_switcher button[data-variant="segmented_control"] {
        color: var(--pulse-text) !important;
        background: var(--pulse-field) !important;
        border-color: var(--pulse-border) !important;
    }
    .st-key-theme_switcher button[data-variant="segmented_control"] * {
        color: inherit !important;
    }
    .st-key-theme_switcher button[data-variant="segmented_control"][data-selected="true"] {
        color: var(--pulse-accent-text) !important;
        background: var(--pulse-accent-soft) !important;
        border-color: var(--pulse-border-strong) !important;
    }
    .st-key-theme_switcher button[data-variant="segmented_control"]:hover,
    .st-key-theme_switcher button[data-variant="segmented_control"]:focus-visible {
        color: var(--pulse-accent-text) !important;
        background: var(--pulse-hover) !important;
        border-color: var(--pulse-border-strong) !important;
    }
    @supports not (backdrop-filter: blur(1px)) {
        .pulse-workflow,
        .st-key-data_intake,
        .st-key-risk_filters,
        .st-key-portfolio_filters,
        .st-key-portfolio_insights,
        .st-key-report_context,
        .st-key-report_delivery,
        .pulse-inspector,
        .st-key-activity_center,
        .st-key-theme_switcher,
        .st-key-mobile_navigation {
            background: var(--pulse-surface);
        }
    }
    [data-testid="stCaptionContainer"],
    [data-testid="stCaptionContainer"] p {
        color: var(--pulse-muted);
    }
    .small-muted {
        color: var(--pulse-muted);
        font-size: 0.88rem;
    }
    :focus-visible {
        outline: 2px solid var(--pulse-text) !important;
        outline-offset: 2px !important;
    }
    .skip-link {
        position: fixed;
        top: 0.5rem;
        left: 0.5rem;
        z-index: 1000000;
        padding: 0.65rem 0.85rem;
        color: var(--pulse-canvas) !important;
        background: var(--pulse-heading);
        border-radius: var(--pulse-radius-sm);
        transform: translateY(-200%);
    }
    .skip-link:focus {
        transform: translateY(0);
    }
    .semantic-table {
        width: 100%;
        border-collapse: collapse;
        margin: 0.5rem 0 1rem;
        font-variant-numeric: tabular-nums;
    }
    .semantic-table caption {
        text-align: left;
        font-weight: 700;
        color: var(--pulse-heading);
        padding-bottom: 0.5rem;
    }
    .semantic-table th, .semantic-table td {
        border: 1px solid var(--pulse-border);
        padding: 0.5rem 0.65rem;
        text-align: left;
        vertical-align: top;
    }
    .semantic-table tbody {
        color: var(--pulse-text);
        background: var(--pulse-surface);
    }
    .semantic-table thead th {
        background: var(--pulse-table-head);
        color: var(--pulse-heading);
    }
    .st-key-mobile_navigation {
        display: none;
    }
    .pulse-skeleton {
        min-height: 5.5rem;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-lg);
        background: linear-gradient(100deg, var(--pulse-surface) 30%, var(--pulse-hover) 45%, var(--pulse-surface) 60%);
        background-size: 240% 100%;
        animation: pulse-skeleton-shimmer 1.4s ease-in-out infinite;
    }
    .pulse-inspector {
        min-width: 0;
        padding: var(--pulse-space-4);
        border: 1px solid var(--pulse-border-strong);
        border-radius: var(--pulse-radius-lg);
        background: var(--pulse-glass);
        backdrop-filter: blur(14px) saturate(120%);
        -webkit-backdrop-filter: blur(14px) saturate(120%);
        box-shadow: var(--pulse-shadow-sm);
    }
    .pulse-inspector h3 {
        margin: 0 0 0.25rem;
        font-size: 1rem;
    }
    .pulse-inspector-meta {
        color: var(--pulse-muted);
        font-size: 0.84rem;
    }
    .pulse-inspector dl {
        display: grid;
        grid-template-columns: minmax(7rem, 0.75fr) minmax(0, 1.25fr);
        gap: 0.45rem 0.8rem;
        margin: 0.9rem 0 0;
    }
    .pulse-inspector dt {
        color: var(--pulse-muted);
        font-size: 0.78rem;
        font-weight: 700;
    }
    .pulse-inspector dd {
        min-width: 0;
        margin: 0;
        overflow-wrap: anywhere;
        color: var(--pulse-text);
        font-size: 0.86rem;
    }
    .pulse-activity {
        padding: 0.65rem 0.8rem;
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-md);
        background: var(--pulse-surface-raised);
    }
    .pulse-activity strong { color: var(--pulse-heading); }
    .pulse-activity span { color: var(--pulse-muted); font-size: 0.83rem; }
    .st-key-activity_center {
        margin-bottom: var(--pulse-space-4);
        border: 1px solid var(--pulse-border);
        border-radius: var(--pulse-radius-md);
        background: var(--pulse-surface);
    }
    @keyframes pulse-skeleton-shimmer {
        from { background-position: 100% 0; }
        to { background-position: -100% 0; }
    }
    .st-key-theme_switcher {
        position: static;
        margin-top: var(--pulse-space-4);
        margin-left: auto;
        width: fit-content !important;
        padding: 0;
        border: none;
        background: transparent !important;
        box-shadow: none;
    }
    .st-key-theme_switcher [data-baseweb="button-group"],
    .st-key-theme_switcher [role="radiogroup"] {
        gap: 0.35rem;
        background: transparent !important;
        border: none !important;
    }
    .st-key-theme_switcher button[data-variant="segmented_control"] {
        border-radius: 999px !important;
        padding: 0.35rem 0.9rem !important;
        min-height: 36px !important;
    }
    [data-testid="stFileUploaderDropzone"] {
        padding: 0.85rem 1rem !important;
        min-height: 0 !important;
        border-radius: var(--pulse-radius-lg) !important;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 0.75rem;
    }
    .st-key-theme_switcher > [data-testid="stElementContainer"] {
        width: auto;
    }
    .st-key-theme_switcher [data-testid="stWidgetLabel"] {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip: rect(0 0 0 0);
        white-space: nowrap;
    }
    @media (max-width: 1023px) {
        [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap;
        }
        [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 1 1 220px;
            min-width: min(100%, 220px);
        }
        .pulse-trust ol {
            grid-template-columns: repeat(2, minmax(0, 1fr));
            row-gap: 1rem;
        }
        .pulse-workflow ol {
            grid-template-columns: repeat(2, minmax(0, 1fr));
        }
        .st-key-report_context,
        .st-key-portfolio_insights {
            min-width: 0;
        }
    }
    @media (min-width: 1024px) and (max-width: 1199px) {
        .pulse-workflow ol {
            grid-template-columns: repeat(2, minmax(0, 1fr));
        }
        .pulse-workflow li { min-width: 0; }
    }
    @media (max-width: 767.98px) {
        [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 1 1 100% !important;
            min-width: 100% !important;
        }
        div[data-testid="stPlotlyChart"],
        div[data-testid="stPlotlyChart"] > div {
            width: 100% !important;
            max-width: 100% !important;
        }
        .pulse-trust ol,
        .pulse-workflow ol {
            grid-template-columns: 1fr !important;
        }
        .st-key-comparison_metrics [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 1 1 100%;
            min-width: 100%;
        }
        .st-key-comparison_metrics [data-testid="stMetricValue"] {
            white-space: normal;
            overflow-wrap: anywhere;
        }
        [data-testid="stSidebar"],
        [data-testid="stSidebarCollapsedControl"],
        [data-testid="stExpandSidebarButton"] {
            display: none;
        }
        [data-testid="stHeader"] {
            display: none;
        }
        .main .block-container, [data-testid="stMainBlockContainer"] {
            padding: var(--pulse-space-3) var(--pulse-space-3) calc(8rem + env(safe-area-inset-bottom)) !important;
        }
        .pulse-hero {
            border-radius: 14px;
            padding: 1.05rem 1.1rem 1.15rem;
        }
        .pulse-hero h1 {
            margin: 0.5rem 0 0.35rem;
            font-size: 1.75rem;
            line-height: 1.1;
        }
        .pulse-hero p {
            font-size: 0.88rem;
            line-height: 1.5;
        }
        .status-pill {
            font-size: 0.68rem;
        }
        .pulse-trust-head {
            align-items: flex-start;
            flex-direction: column;
            gap: 0.15rem;
        }
        .pulse-trust ol {
            grid-template-columns: 1fr;
            gap: 0.8rem;
        }
        .pulse-trust li {
            min-height: 48px;
        }
        .pulse-workflow {
            padding: var(--pulse-space-3);
        }
        .pulse-workflow-head {
            align-items: flex-start;
            flex-direction: column;
            gap: var(--pulse-space-1);
        }
        .pulse-workflow ol {
            grid-template-columns: 1fr;
            gap: var(--pulse-space-2);
        }
        .pulse-workflow li {
            min-height: 78px;
        }
        .pulse-inspector {
            padding: var(--pulse-space-3);
        }
        .pulse-inspector dl {
            grid-template-columns: minmax(6.25rem, 0.8fr) minmax(0, 1.2fr);
        }
        .st-key-data_intake,
        .st-key-risk_filters,
        .st-key-portfolio_filters,
        .st-key-portfolio_insights,
        .st-key-report_context,
        .st-key-report_delivery {
            padding: var(--pulse-space-3);
        }
        .st-key-mobile_navigation {
            position: fixed;
            z-index: 999999;
            right: 0.65rem;
            bottom: max(0.6rem, env(safe-area-inset-bottom));
            left: 0.65rem;
            width: auto !important;
            display: grid;
            grid-template-columns: minmax(0, 1fr);
            gap: 0.2rem;
            padding: 0.42rem;
            border: 1px solid var(--pulse-border);
            border-radius: var(--pulse-radius-xl);
            background: var(--pulse-surface-raised) !important;
            isolation: isolate;
            box-shadow: var(--pulse-shadow-float);
            backdrop-filter: blur(14px);
        }
        .st-key-mobile_navigation > [data-testid="stElementContainer"],
        .st-key-mobile_navigation [data-testid="stRadio"] {
            width: 100%;
        }
        .st-key-mobile_navigation [data-testid="stWidgetLabel"] {
            position: absolute;
            width: 1px;
            height: 1px;
            overflow: hidden;
            clip: rect(0 0 0 0);
            white-space: nowrap;
        }
        .st-key-mobile_navigation div[role="radiogroup"] {
            display: grid;
            grid-template-columns: repeat(5, minmax(0, 1fr));
            gap: 0.2rem;
        }
        .st-key-mobile_navigation div[role="radiogroup"] label {
            display: grid;
            min-width: 0;
            min-height: 50px;
            place-items: center;
            padding: 0.35rem 0.15rem;
            border-radius: 11px;
            color: var(--pulse-muted);
            font-size: 0.68rem;
            font-weight: 700;
            line-height: 1.15;
            text-align: center;
        }
        .st-key-mobile_navigation div[role="radiogroup"] label > div:first-child {
            width: 100%;
        }
        .st-key-mobile_navigation div[role="radiogroup"] label > div:first-child > div:first-child {
            width: 100%;
            justify-content: center;
        }
        .st-key-mobile_navigation div[role="radiogroup"] label div:has(+ [data-testid="stMarkdownContainer"]) {
            display: none;
        }
        .st-key-mobile_navigation [data-testid="stMarkdownContainer"] {
            width: 100%;
            text-align: center;
        }
        .st-key-mobile_navigation div[role="radiogroup"] label:has(input:checked) {
            color: var(--pulse-accent-text);
            background: var(--pulse-accent-soft);
        }
        .st-key-mobile_navigation div[role="radiogroup"] label:has(input:checked) p {
            color: var(--pulse-accent-text);
        }
        .st-key-theme_switcher {
            top: var(--pulse-space-2);
            right: var(--pulse-space-3);
        }
    }
    @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after {
            animation-duration: 0.01ms !important;
            animation-iteration-count: 1 !important;
            scroll-behavior: auto !important;
            transition-duration: 0.01ms !important;
        }
    }
    @media (prefers-reduced-motion: reduce) {
        .pulse-skeleton { animation: none; }
    }
</style>
"""


def theme_css(theme_mode: str) -> str:
    """Return the complete semantic token sheet for one supported appearance mode."""

    if theme_mode not in THEME_MODES:
        raise ValueError(f"Unsupported theme mode: {theme_mode!r}.")
    tokens = DARK_THEME_TOKENS if theme_mode == "Dark" else LIGHT_THEME_TOKENS
    system_theme = (
        f"@media (prefers-color-scheme: dark) {{ :root {{ {DARK_THEME_TOKENS} }} }}" if theme_mode == "System" else ""
    )
    color_scheme = "light dark" if theme_mode == "System" else theme_mode.lower()
    return (
        CSS.replace("__THEME_TOKENS__", tokens)
        .replace("__SYSTEM_THEME__", system_theme)
        .replace("__COLOR_SCHEME__", color_scheme)
    )


def apply_page_style(theme_mode: str) -> None:
    st.markdown(theme_css(theme_mode), unsafe_allow_html=True)


def render_theme_switcher() -> None:
    """Render the single appearance control shared by phone and desktop layouts."""

    with st.container(key="theme_switcher"):
        st.segmented_control(
            "Appearance",
            THEME_MODES,
            key="theme_mode",
            label_visibility="collapsed",
        )


def sidebar_brand() -> None:
    """Render the compact product identity used by the workspace rail."""

    st.sidebar.markdown(
        f"""
        <div class="pulse-brand" aria-label="PulseIQ Africa">
            <span class="pulse-brand-mark" aria-hidden="true">{BRAND_SYMBOL}</span>
            <span>
                <span class="pulse-brand-name">PulseIQ Africa</span>
                <span class="pulse-brand-meta">Decision assurance</span>
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def mobile_navigation(current_page: str, *, on_change: Callable[[], None]) -> None:
    """Render a native small-screen control bound to the workspace page state."""

    pages = ("Home", "Upload Data", "Dashboard", "Anomaly Detection", "About Project")
    labels = {
        "Home": "Overview",
        "Upload Data": "Data",
        "Dashboard": "Portfolio",
        "Anomaly Detection": "Risk",
        "About Project": "More",
    }
    target = current_page if current_page in pages else "About Project"
    if st.session_state.get("mobile_navigation_for") != current_page:
        st.session_state.mobile_workspace_page = target
        st.session_state.mobile_navigation_for = current_page

    with st.container(key="mobile_navigation"):
        st.radio(
            "Primary navigation",
            pages,
            format_func=labels.__getitem__,
            horizontal=True,
            key="mobile_workspace_page",
            on_change=on_change,
        )


def hero(title: str, subtitle: str) -> None:
    st.markdown(
        f"""
        <div class="pulse-hero">
            <span class="status-pill">Governed decision workspace</span>
            <h1>{escape(title)}</h1>
            <p>{escape(subtitle)}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_trust_ribbon(
    assessment: DatasetAssessment | None,
    *,
    source: str,
    mapping_review_required: bool = False,
) -> None:
    """Summarize the evidence chain and next governed action before metrics."""

    if assessment is None:
        stages = (
            ("Source", "Waiting for data", "is-pending"),
            ("Meaning", "Not mapped", "is-pending"),
            ("Quality", "Checks pending", "is-pending"),
            ("Next action", "Upload a dataset", "is-warning"),
        )
        summary = "No evidence is active"
    else:
        warnings = sum(issue.severity is IssueSeverity.WARN for issue in assessment.issues)
        blocked = sum(item.status is AssessmentStatus.BLOCKED for item in assessment.capabilities)
        if assessment.is_blocked:
            quality_value = f"{blocked} workflow{'s' if blocked != 1 else ''} blocked"
            quality_tone = "is-blocked"
            action_value = "Resolve blocking issues"
            action_tone = "is-blocked"
            summary = "Action required before decision use"
        elif warnings:
            quality_value = f"{assessment.composite_score:.1f}% · {warnings} warning{'s' if warnings != 1 else ''}"
            quality_tone = "is-warning"
            action_value = "Review quality warnings"
            action_tone = "is-warning"
            summary = "Usable with visible cautions"
        else:
            quality_value = f"{assessment.composite_score:.1f}% · checks passed"
            quality_tone = "is-ready"
            action_value = "Review portfolio evidence"
            action_tone = "is-ready"
            summary = "Evidence chain is ready"

        mapping_value = "Review suggestions" if mapping_review_required else "Semantic contract set"
        mapping_tone = "is-warning" if mapping_review_required else "is-ready"
        stages = (
            ("Source", source, "is-ready"),
            ("Meaning", mapping_value, mapping_tone),
            ("Quality", quality_value, quality_tone),
            ("Next action", action_value, action_tone),
        )

    stage_html = "".join(
        '<li class="{tone}"><span class="pulse-trust-label">{label}</span>'
        '<span class="pulse-trust-value" title="{value}">{value}</span></li>'.format(
            tone=tone,
            label=escape(label),
            value=escape(value, quote=True),
        )
        for label, value, tone in stages
    )
    st.markdown(
        '<section class="pulse-trust" aria-labelledby="pulse-trust-title">'
        '<div class="pulse-trust-head"><strong id="pulse-trust-title">Workspace trust</strong>'
        f"<span>{escape(summary)}</span></div><ol>{stage_html}</ol></section>",
        unsafe_allow_html=True,
    )


def value_card(title: str, body: str) -> None:
    st.markdown(
        f'<div class="pulse-card"><strong>{escape(title)}</strong><span>{escape(body)}</span></div>',
        unsafe_allow_html=True,
    )


def render_decision_banner(title: str, status: str, reason: str, tone: str = "is-warning") -> None:
    """Display the core decision posture and plain-English reason clearly."""

    accent = {
        "is-ready": "var(--pulse-success)",
        "is-warning": "var(--pulse-warning)",
        "is-blocked": "var(--pulse-danger)",
    }.get(tone, "var(--pulse-accent)")
    st.markdown(
        f'<div class="pulse-card" style="border-left:4px solid {accent};margin-bottom:1rem;">'
        '<div style="display:flex;justify-content:space-between;align-items:center;'
        'gap:0.75rem;flex-wrap:wrap;margin-bottom:0.35rem;">'
        f'<strong style="margin:0;font-size:1.05rem;">{escape(title)}</strong>'
        f'<span style="padding:0.22rem 0.7rem;border-radius:999px;font-size:0.78rem;font-weight:700;'
        f'background:var(--pulse-accent-soft);color:{accent};">{escape(status)}</span>'
        "</div>"
        f"<span>{escape(reason)}</span></div>",
        unsafe_allow_html=True,
    )


def render_plain_summary(title: str, bullets: list[str]) -> None:
    """Render a plain-English 2x2 insight grid explaining what the analysis means."""

    cards = []
    for item in bullets:
        if ":" in item:
            heading, body = item.split(":", 1)
            cards.append(
                '<div style="padding:0.85rem 1rem;border:1px solid var(--pulse-border);'
                'border-radius:12px;background:var(--pulse-canvas);">'
                '<div style="font-size:0.75rem;font-weight:700;text-transform:uppercase;'
                'letter-spacing:0.04em;color:var(--pulse-accent-text);margin-bottom:0.25rem;">'
                f"{escape(heading.strip())}</div>"
                '<div style="font-size:0.9rem;line-height:1.45;color:var(--pulse-text);">'
                f"{escape(body.strip())}</div></div>"
            )
        else:
            cards.append(
                '<div style="padding:0.85rem 1rem;border:1px solid var(--pulse-border);'
                "border-radius:12px;background:var(--pulse-canvas);"
                'font-size:0.9rem;line-height:1.45;color:var(--pulse-text);">'
                f"{escape(item)}</div>"
            )
    st.markdown(
        f'<div class="pulse-card" style="margin-bottom:1rem;">'
        f'<strong style="font-size:1.02rem;margin-bottom:0.65rem;">{escape(title)}</strong>'
        '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0.7rem;">'
        f"{''.join(cards)}</div></div>",
        unsafe_allow_html=True,
    )


def style_chart(figure: Any, *, area: bool = False) -> Any:
    """Apply cohesive Emerald & Forest styling and responsive mobile-safe margins."""

    figure.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=16, r=16, t=52, b=20),
        font=dict(size=12),
        hovermode="x unified" if area else "closest",
        xaxis=dict(showgrid=False, zeroline=False),
        yaxis=dict(showgrid=True, gridcolor="rgba(128, 145, 140, 0.18)", zeroline=False),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    if area:
        figure.update_traces(
            line=dict(color="#087A5B", width=3),
            marker=dict(color="#087A5B", size=7),
            fill="tozeroy",
            fillcolor="rgba(8, 122, 91, 0.10)",
        )
    return figure


def render_workflow_steps(title: str, summary: str, stages: tuple[tuple[str, str, str], ...]) -> None:
    """Render an escaped ordered workflow with explicit, non-colour status copy."""

    allowed_tones = {"is-pending", "is-current", "is-ready", "is-warning", "is-blocked"}
    if not stages or any(tone not in allowed_tones for _, _, tone in stages):
        raise ValueError("Workflow stages require a supported status tone.")
    stage_html = "".join(
        f'<li class="{tone}"><span class="pulse-workflow-label">{escape(label)}</span>'
        f'<span class="pulse-workflow-value">{escape(value)}</span></li>'
        for label, value, tone in stages
    )
    st.markdown(
        '<section class="pulse-workflow" aria-labelledby="pulse-workflow-title">'
        f'<div class="pulse-workflow-head"><strong id="pulse-workflow-title">{escape(title)}</strong>'
        f"<span>{escape(summary)}</span></div><ol>{stage_html}</ol></section>",
        unsafe_allow_html=True,
    )


def render_skeleton(label: str = "Loading evidence", *, target: Any = None) -> None:
    """Render a non-interactive loading placeholder with an accessible label."""

    renderer = target if target is not None else st
    renderer.markdown(
        f'<div class="pulse-skeleton" role="status" aria-label="{escape(label, quote=True)}"></div>',
        unsafe_allow_html=True,
    )


def render_job_progress(progress: JobProgress) -> None:
    """Render truthful progress copy for local or production-backed work."""

    percent = max(0, min(100, int(progress.percent)))
    state_label = progress.state.value.replace("_", " ").title()
    detail = progress.error or f"{progress.phase} · {percent}% · {state_label}"
    st.markdown(
        f'<div class="pulse-activity" role="status" aria-live="polite">'
        f"<strong>{escape(progress.job_id)}</strong><br><span>{escape(detail)}</span></div>",
        unsafe_allow_html=True,
    )


def render_evidence_inspector(
    title: str,
    dataframe: pd.DataFrame,
    *,
    key: str,
    id_column: str,
    label_columns: tuple[str, ...] = (),
    detail_columns: tuple[str, ...] = (),
    page_size: int = 250,
) -> InspectorState:
    """Render a responsive selectable evidence inspector and return its state."""

    total_count = len(dataframe)
    if dataframe.empty or id_column not in dataframe.columns:
        st.info("No evidence is available for this selection.")
        return InspectorState(title, 0, total_count, None)

    if page_size < 1:
        raise ValueError("Evidence inspector page_size must be positive.")
    source_rows = dataframe.reset_index(drop=True)
    page_count = (total_count + page_size - 1) // page_size
    rows = source_rows.iloc[:page_size]
    identifiers = rows[id_column].astype(str).tolist()
    label_columns = tuple(column for column in label_columns if column in source_rows.columns)
    detail_columns = tuple(column for column in detail_columns if column in source_rows.columns)

    def option_label(identifier: str) -> str:
        match = rows.loc[rows[id_column].astype(str).eq(identifier)].iloc[0]
        context = " · ".join(str(match[column]) for column in label_columns if pd.notna(match[column]))
        return f"{identifier}{f' · {context}' if context else ''}"

    selector_column, detail_column = st.columns([0.9, 1.1])
    with selector_column:
        page_number = 1
        if page_count > 1:
            page_number = st.selectbox(
                f"{title} page",
                range(1, page_count + 1),
                format_func=lambda value: f"Page {value} of {page_count}",
                key=f"{key}_page",
            )
        rows = source_rows.iloc[(page_number - 1) * page_size : page_number * page_size]
        identifiers = rows[id_column].astype(str).tolist()
        selected = st.selectbox(
            f"{title} item",
            identifiers,
            format_func=option_label,
            key=f"{key}_selection",
            help="Select an item to inspect its complete source evidence.",
        )
    selected_row = rows.loc[rows[id_column].astype(str).eq(str(selected))].iloc[0]
    status = str(selected_row.get("risk_level", selected_row.get("status", "Review")))
    summary = str(selected_row.get("anomaly_notes", selected_row.get("summary", "Selected evidence")))
    detail_pairs: list[tuple[str, str]] = [(id_column.replace("_", " ").title(), str(selected))]
    for column in detail_columns:
        value = selected_row[column]
        if pd.isna(value):
            rendered = "Not available"
        elif isinstance(value, float):
            rendered = f"{value:,.2f}"
        else:
            rendered = str(value)
        detail_pairs.append((column.replace("_", " ").title(), rendered))
    item = EvidenceItem(str(selected), option_label(str(selected)), status, summary, tuple(detail_pairs))
    with detail_column:
        st.markdown(
            '<section class="pulse-inspector" aria-live="polite">'
            f"<h3>{escape(title)}</h3>"
            f'<div class="pulse-inspector-meta">{escape(item.status)} · {escape(item.summary)}</div>'
            "<dl>"
            + "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in item.fields)
            + "</dl></section>",
            unsafe_allow_html=True,
        )
    return InspectorState(title, total_count, total_count, item.identifier)


def metric_value(label: str, value: str | int | float | None, help_text: str | None = None) -> None:
    st.metric(label, value, help=help_text)


def currency_metric(value: float | int) -> str:
    return format_currency(float(value))


def require_dataset_message() -> None:
    st.info(
        "Load the demo dataset or upload a CSV or Excel worksheet from the Upload Data page to activate this section."
    )


def render_dataset_assessment(assessment: DatasetAssessment) -> None:
    """Render an accessible summary, exact dimension values, and recovery actions."""

    blocked = [
        item.capability.value.replace("_", " ")
        for item in assessment.capabilities
        if item.status is AssessmentStatus.BLOCKED
    ]
    warnings = [issue for issue in assessment.issues if issue.severity is IssueSeverity.WARN]
    if blocked:
        st.error(f"Dataset blocked for: {', '.join(blocked)}. Resolve the blocking issues below.")
    elif warnings:
        st.warning(f"Dataset ready with {len(warnings)} quality warning(s). Review them before relying on results.")
    else:
        st.success("Dataset ready for all supported prototype capabilities.")

    st.header("Quality dimensions")
    render_semantic_table(
        "Dataset quality dimensions",
        pd.DataFrame(
            [
                {
                    "Dimension": item.dimension.value.title(),
                    "Score": f"{item.score:.1f}%",
                }
                for item in assessment.dimensions
            ]
        ),
    )

    if assessment.issues:
        st.header("Validation issues and recovery")
    for issue in assessment.issues:
        count = f" Affected values: {issue.count:,}." if issue.count is not None else ""
        message = f"{issue.message}{count} Recovery: {issue.recovery}"
        if issue.severity is IssueSeverity.BLOCK:
            st.error(message)
        elif issue.severity is IssueSeverity.WARN:
            st.warning(message)
        else:
            st.info(message)


def render_chart_data_table(
    title: str,
    dataframe: pd.DataFrame,
    *,
    view_model: ChartViewModel | None = None,
) -> None:
    """Provide narrative, semantic-table, and safe-export parity for one chart."""

    chart = view_model or ChartViewModel(
        title=title,
        narrative="The exact values are available in the accessible table below.",
        table_caption=f"Data for {title}",
        export_name=_chart_export_name(title),
    )
    st.caption(f"Chart: {chart.title}. {chart.narrative}")
    with st.expander(f"Data table: {chart.title}"):
        render_semantic_table(chart.table_caption, dataframe)
        st.download_button(
            f"Download {chart.title} data",
            data=safe_csv_bytes(dataframe, privacy_policy=DEMO_PRIVACY_POLICY),
            file_name=chart.export_name,
            mime="text/csv",
            key=f"chart_export_{chart.export_name}",
        )


def _chart_export_name(title: str) -> str:
    """Create a filesystem-safe export name from user-facing chart copy."""

    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "chart"
    return f"{slug}.csv"


def render_semantic_table(caption: str, dataframe: pd.DataFrame) -> None:
    """Render a compact escaped table with explicit caption and header scopes."""

    headers = "".join(f'<th scope="col">{escape(str(column))}</th>' for column in dataframe.columns)
    rows: list[str] = []
    for values in dataframe.itertuples(index=False, name=None):
        cells: list[str] = []
        for index, value in enumerate(values):
            tag = "th" if index == 0 else "td"
            scope = ' scope="row"' if index == 0 else ""
            cells.append(f"<{tag}{scope}>{escape(str(value))}</{tag}>")
        rows.append(f"<tr>{''.join(cells)}</tr>")
    st.markdown(
        f'<table class="semantic-table"><caption>{escape(caption)}</caption>'
        f"<thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table>",
        unsafe_allow_html=True,
    )


def require_dataset_capability(
    assessment: DatasetAssessment,
    capability: DatasetCapability,
) -> bool:
    """Render recovery guidance and return false when an operation is blocked."""

    if assessment.can(capability):
        return True

    label = capability.value.replace("_", " ")
    st.error(f"{label.title()} is blocked because required dataset inputs are unavailable or invalid.")
    relevant_issues = [issue for issue in assessment.issues if capability in issue.affected_capabilities]
    for issue in relevant_issues:
        st.write(f"- {issue.message} Recovery: {issue.recovery}")
    return False


def render_governed_metric(metric: MetricValue) -> None:
    """Render a metric value together with its interpretation metadata."""

    if metric.status is MetricStatus.UNAVAILABLE:
        display_value = "Not available"
    elif metric.value is None:
        raise ValueError(f"Available metric {metric.metric_id.value} has no value.")
    elif metric.unit == "currency":
        display_value = f"{metric.currency} {float(metric.value):,.0f}"
    elif metric.unit == "percent":
        display_value = f"{float(metric.value):.1f}%"
    elif isinstance(metric.value, int):
        display_value = f"{metric.value:,}"
    else:
        display_value = str(metric.value)

    provenance = [
        f"Definition: {metric.definition_version}",
        f"Source: {metric.source_reference}",
        f"Quality: {metric.quality_status.value}",
    ]
    if metric.logic_version:
        provenance.append(f"Logic: {metric.logic_version}")
    if metric.period:
        provenance.append(f"Period: {metric.period.start.isoformat()} to {metric.period.end.isoformat()}")
    if metric.unavailable_reason:
        provenance.append(f"Unavailable: {metric.unavailable_reason}")
    if metric.recovery:
        provenance.append(f"Recovery: {metric.recovery}")
    st.metric(metric.label, display_value, help="\n\n".join(provenance))
