import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import re
import os
import json
import base64
import shutil
import unicodedata
import requests
from io import BytesIO, StringIO
from difflib import SequenceMatcher

# Safe import for rapidfuzz with automatic built-in fallback
try:
    from rapidfuzz import process, fuzz
    HAS_RAPIDFUZZ = True
except ModuleNotFoundError:
    HAS_RAPIDFUZZ = False

# Optional PDF / Image libraries (handled gracefully if not installed)
try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ModuleNotFoundError:
    HAS_PDFPLUMBER = False

try:
    import fitz  # PyMuPDF
    HAS_PYMUPDF = True
except ModuleNotFoundError:
    HAS_PYMUPDF = False

try:
    from PIL import Image
    HAS_PIL = True
except ModuleNotFoundError:
    HAS_PIL = False

try:
    import pytesseract
    _tess_cmd = shutil.which("tesseract")
    if not _tess_cmd:
        for _cand in [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.join(os.path.expanduser("~"), r"AppData\Local\Programs\Tesseract-OCR\tesseract.exe"),
        ]:
            if os.path.exists(_cand):
                _tess_cmd = _cand
                break
    if _tess_cmd:
        pytesseract.pytesseract.tesseract_cmd = _tess_cmd
        HAS_TESSERACT = True
    else:
        try:
            _ = pytesseract.get_tesseract_version()
            HAS_TESSERACT = True
        except Exception:
            HAS_TESSERACT = False
except ModuleNotFoundError:
    HAS_TESSERACT = False

st.set_page_config(
    page_title="PDBBM // CYBER-MATCH ENGINE",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# --- FUZZY SCORING HELPERS ---
def token_sort_score(s1, s2):
    if HAS_RAPIDFUZZ:
        return fuzz.token_sort_ratio(s1, s2)
    t1 = " ".join(sorted(s1.split()))
    t2 = " ".join(sorted(s2.split()))
    return SequenceMatcher(None, t1, t2).ratio() * 100

def token_set_score(s1, s2):
    if HAS_RAPIDFUZZ:
        return fuzz.token_set_ratio(s1, s2)
    set1, set2 = set(s1.split()), set(s2.split())
    if not set1 or not set2:
        return 0
    inter = " ".join(sorted(set1 & set2))
    rest1 = " ".join(sorted(set1 - set2))
    rest2 = " ".join(sorted(set2 - set1))
    c1 = f"{inter} {rest1}".strip()
    c2 = f"{inter} {rest2}".strip()
    return max(
        SequenceMatcher(None, inter, c1).ratio(),
        SequenceMatcher(None, inter, c2).ratio(),
        SequenceMatcher(None, c1, c2).ratio()
    ) * 100

def combined_name_similarity(s1, s2):
    return max(token_sort_score(s1, s2), token_set_score(s1, s2))

def find_best_fuzzy(query, choices_dict, cutoff):
    if not choices_dict:
        return None
    if HAS_RAPIDFUZZ:
        return process.extractOne(query, choices_dict, scorer=fuzz.token_sort_ratio, score_cutoff=cutoff)
    best_idx = None
    best_str = None
    best_score = -1
    for idx, candidate in choices_dict.items():
        sc = combined_name_similarity(query, candidate)
        if sc >= cutoff and sc > best_score:
            best_score = sc
            best_idx = idx
            best_str = candidate
    if best_idx is not None:
        return (best_str, best_score, best_idx)
    return None

# --- SMART SYSTEM INITIATIVE DETECTOR (ID, NAME SCHEMA, LOCATION, BDAY) ---
def auto_pick_col(cols, keywords, default_idx=0):
    for i, c in enumerate(cols):
        c_low = str(c).lower().strip()
        for kw in keywords:
            if kw in c_low:
                return i
    return default_idx

def smart_detect_schema(df):
    cols = list(df.columns)
    id_idx = 0
    id_keywords = ["hohid", "hoh", "tfdcc", "appsheet", "client_id", "client id", "beneficiary id", "id"]
    found_id = False
    for kw in id_keywords:
        for i, c in enumerate(cols):
            c_low = str(c).lower().strip()
            if c_low in ["no", "no.", "#", "item", "seq"]:
                continue
            if kw == "id":
                if c_low == "id" or c_low.endswith("_id") or c_low.endswith(" id"):
                    id_idx = i
                    found_id = True
                    break
            elif kw in c_low:
                id_idx = i
                found_id = True
                break
        if found_id:
            break
    if not found_id and len(cols) > 1 and str(cols[0]).lower().strip() in ["no", "no.", "#"]:
        id_idx = 1

    last_idx = None
    first_idx = None
    mid_idx = None
    full_idx = None

    for i, c in enumerate(cols):
        c_low = str(c).lower().strip()
        if any(k in c_low for k in ["last name", "lastname", "surname", "lname"]):
            last_idx = i
        elif any(k in c_low for k in ["first name", "firstname", "given name", "fname"]):
            first_idx = i
        elif any(k in c_low for k in ["middle name", "middlename", "mname", "mi"]):
            mid_idx = i

    if last_idx is not None and first_idx is not None:
        mode = "Split Columns (Last, First, Middle)"
    else:
        mode = "Single Column (Full Name)"
        name_keywords = ["name of beneficiar", "beneficiary name", "full name", "fullname", "client name", "name"]
        for kw in name_keywords:
            for i, c in enumerate(cols):
                c_low = str(c).lower().strip()
                if i == id_idx or any(x in c_low for x in ["file", "user", "province", "region", "muni", "barangay"]):
                    continue
                if kw in c_low:
                    full_idx = i
                    break
            if full_idx is not None:
                break
        if full_idx is None:
            full_idx = 1 if len(cols) > 1 and id_idx == 0 else (2 if len(cols) > 2 else 0)

    loc_idx = None
    bday_idx = None
    for i, c in enumerate(cols):
        c_low = str(c).lower().strip()
        if loc_idx is None and any(k in c_low for k in ["municipality", "province", "city", "barangay", "address", "location"]):
            loc_idx = i
        if bday_idx is None and any(k in c_low for k in ["birth", "bday", "dob", "date of birth"]):
            bday_idx = i

    return {
        "id_col": cols[id_idx],
        "mode": mode,
        "full_col": cols[full_idx] if full_idx is not None else cols[0],
        "last_col": cols[last_idx] if last_idx is not None else cols[0],
        "first_col": cols[first_idx] if first_idx is not None else cols[0],
        "mid_col": cols[mid_idx] if mid_idx is not None else "(None)",
        "loc_col": cols[loc_idx] if loc_idx is not None else "(None)",
        "bday_col": cols[bday_idx] if bday_idx is not None else "(None)",
    }

# --- HELPER TO LOAD LOGOS INTO HTML HEADER ---
def get_base64_image(image_path):
    if os.path.exists(image_path):
        with open(image_path, "rb") as img_file:
            return base64.b64encode(img_file.read()).decode("utf-8")
    return None

logo_left_b64 = get_base64_image("logo.png")
logo_right_b64 = get_base64_image("Peace and Dev LOGO.jpg")

left_img_html = (
    f'<img src="data:image/png;base64,{logo_left_b64}" class="hud-logo" alt="DSWD Logo">'
    if logo_left_b64 else '<div class="hud-logo-placeholder">⚡</div>'
)
right_img_html = (
    f'<img src="data:image/jpeg;base64,{logo_right_b64}" class="hud-logo hud-logo-gold" alt="Peace and Dev Logo">'
    if logo_right_b64 else '<div class="hud-logo-placeholder">🛡️</div>'
)

# --- ULTRA-GLOWING CYBERPUNK EMERALD & AMBER HUD THEME ---
st.markdown("""
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@600;800&family=JetBrains+Mono:wght@400;600;700&family=Inter:wght@400;600;700&display=swap');

        [data-testid="collapsedControl"] {display: none !important;}
        section[data-testid="stSidebar"] {display: none !important;}

        [data-testid="stAppDeployButton"] {display: none !important;}
        .stDeployButton {display: none !important;}
        [data-testid="stToolbarActions"] {display: none !important;}
        [data-testid="stDecoration"] {display: none !important;}
        [data-testid="stStatusWidget"] {display: none !important;}
        footer {visibility: hidden !important;}
        #MainMenu {visibility: visible !important;}
        header[data-testid="stHeader"] {background: transparent !important;}

        .stApp {
            background-color: #05080a;
            background-image: 
                linear-gradient(rgba(0, 255, 157, 0.04) 1px, transparent 1px),
                linear-gradient(90deg, rgba(0, 255, 157, 0.04) 1px, transparent 1px);
            background-size: 32px 32px;
            color: #f8fafc !important;
            font-family: 'Inter', sans-serif;
        }

        label, .stMarkdown p, .stMarkdown li, [data-testid="stWidgetLabel"] p,
        div[role="radiogroup"] label p, [data-testid="stExpander"] summary p {
            color: #f8fafc !important;
            font-weight: 600 !important;
            font-size: 0.92rem !important;
        }
        [data-testid="stMetricLabel"] p {
            color: #ffb703 !important;
            font-family: 'JetBrains Mono', monospace !important;
            font-weight: 700 !important;
            font-size: 0.85rem !important;
        }

        div[data-baseweb="select"] > div {
            background-color: #0f172a !important;
            color: #ffffff !important;
            border: 1px solid #00ff9d !important;
        }
        div[data-baseweb="select"] span {
            color: #ffffff !important;
        }

        [data-testid="stFileUploaderDropzone"] {
            background: linear-gradient(145deg, rgba(11, 18, 21, 0.95), rgba(6, 36, 27, 0.55)) !important;
            border: 1.5px dashed #00ff9d !important;
            border-radius: 10px !important;
            color: #f8fafc !important;
            box-shadow: inset 0 0 18px rgba(0, 255, 157, 0.12), 0 0 14px rgba(0, 255, 157, 0.12) !important;
            transition: all 0.25s ease !important;
        }
        [data-testid="stFileUploaderDropzone"]:hover {
            border-style: solid !important;
            box-shadow: inset 0 0 25px rgba(0, 255, 157, 0.22), 0 0 24px rgba(0, 255, 157, 0.35) !important;
        }
        [data-testid="stFileUploaderDropzone"] * {
            color: #f8fafc !important;
        }

        button[data-baseweb="tab"] p {
            color: #e2e8f0 !important;
            font-family: 'Orbitron', sans-serif !important;
            font-size: 0.82rem !important;
        }
        button[data-baseweb="tab"][aria-selected="true"] p {
            color: #00ff9d !important;
            text-shadow: 0 0 12px rgba(0, 255, 157, 0.85);
        }

        .block-container {
            padding-top: 2.2rem;
            padding-bottom: 2.5rem;
            max-width: 96%;
        }

        @keyframes neonPulseGreen {
            0% { box-shadow: 0 0 10px #00ff9d, 0 0 22px rgba(0, 255, 157, 0.45); }
            50% { box-shadow: 0 0 20px #00ff9d, 0 0 40px rgba(0, 255, 157, 0.95); }
            100% { box-shadow: 0 0 10px #00ff9d, 0 0 22px rgba(0, 255, 157, 0.45); }
        }
        @keyframes neonPulseGold {
            0% { box-shadow: 0 0 10px #ffb703, 0 0 22px rgba(255, 183, 3, 0.45); }
            50% { box-shadow: 0 0 20px #ffb703, 0 0 40px rgba(255, 183, 3, 0.95); }
            100% { box-shadow: 0 0 10px #ffb703, 0 0 22px rgba(255, 183, 3, 0.45); }
        }
        @keyframes badgeBeacon {
            0% { box-shadow: 0 0 8px #00ff9d, inset 0 0 6px rgba(0, 255, 157, 0.3); border-color: #00ff9d; }
            50% { box-shadow: 0 0 22px #00ff9d, 0 0 35px rgba(0, 255, 157, 0.7), inset 0 0 12px rgba(0, 255, 157, 0.6); border-color: #ffffff; }
            100% { box-shadow: 0 0 8px #00ff9d, inset 0 0 6px rgba(0, 255, 157, 0.3); border-color: #00ff9d; }
        }

        .cyber-hud {
            background: linear-gradient(135deg, rgba(11, 18, 21, 0.96) 0%, rgba(6, 36, 27, 0.92) 60%, rgba(38, 27, 6, 0.92) 100%);
            border: 1.5px solid #00ff9d;
            border-left: 6px solid #00ff9d;
            border-right: 6px solid #ffb703;
            border-radius: 12px;
            padding: 1.1rem 1.6rem;
            margin-bottom: 1.2rem;
            box-shadow: 0 0 28px rgba(0, 255, 157, 0.28), inset 0 0 18px rgba(0, 255, 157, 0.08);
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 1.2rem;
        }
        .hud-logo {
            height: 72px;
            width: 72px;
            object-fit: contain;
            border-radius: 10px;
            background: rgba(255, 255, 255, 0.08);
            padding: 5px;
            border: 1.5px solid #00ff9d;
            box-shadow: 0 0 18px rgba(0, 255, 157, 0.65);
            flex-shrink: 0;
        }
        .hud-logo-gold {
            border-color: #ffb703;
            box-shadow: 0 0 18px rgba(255, 183, 3, 0.65);
        }
        .hud-center {
            flex-grow: 1;
            text-align: center;
        }
        .cyber-title {
            font-family: 'Orbitron', sans-serif;
            font-size: 1.55rem;
            font-weight: 800;
            letter-spacing: 1.5px;
            background: linear-gradient(90deg, #00ff9d 0%, #ffffff 50%, #ffb703 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin: 0;
        }
        .cyber-sub {
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.84rem;
            color: #e2e8f0;
            margin-top: 0.35rem;
            margin-bottom: 0;
        }
        .cyber-badge {
            display: inline-block;
            background: linear-gradient(90deg, rgba(0, 255, 157, 0.22), rgba(0, 200, 120, 0.32));
            border: 1.5px solid #00ff9d;
            color: #ffffff;
            text-shadow: 0 0 10px #00ff9d;
            font-family: 'JetBrains Mono', monospace;
            font-weight: 700;
            font-size: 0.76rem;
            letter-spacing: 0.8px;
            padding: 4px 14px;
            border-radius: 6px;
            margin-bottom: 0.5rem;
            animation: badgeBeacon 2.2s infinite ease-in-out;
        }

        .auto-detect-box {
            background: rgba(0, 255, 157, 0.07);
            border: 1px solid rgba(0, 255, 157, 0.4);
            border-left: 4px solid #00ff9d;
            border-radius: 8px;
            padding: 0.75rem 1rem;
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.82rem;
            color: #e2e8f0;
            margin-bottom: 0.8rem;
        }

        div[data-testid="stVerticalBlockBorderWrapper"] {
            background: rgba(11, 18, 21, 0.92) !important;
            border: 1.5px solid rgba(0, 255, 157, 0.45) !important;
            border-radius: 10px !important;
            box-shadow: 0 0 18px rgba(0, 255, 157, 0.14) !important;
        }

        div.stButton > button[kind="primary"] {
            background: linear-gradient(90deg, #00d684 0%, #00ff9d 50%, #5cffbe 100%) !important;
            color: #02120b !important;
            font-family: 'Orbitron', sans-serif !important;
            font-weight: 800 !important;
            font-size: 1rem !important;
            letter-spacing: 1.5px !important;
            border: 2px solid #ffffff !important;
            border-radius: 10px !important;
            padding: 0.75rem 1.4rem !important;
            animation: neonPulseGreen 2s infinite ease-in-out !important;
        }

        div.stButton > button[kind="secondary"] {
            background: linear-gradient(90deg, rgba(255, 183, 3, 0.22) 0%, rgba(245, 158, 11, 0.35) 100%) !important;
            color: #ffd166 !important;
            text-shadow: 0 0 8px rgba(255, 183, 3, 0.8) !important;
            border: 1.5px solid #ffb703 !important;
            border-radius: 8px !important;
            font-family: 'Orbitron', sans-serif !important;
            font-weight: 800 !important;
            letter-spacing: 1px !important;
            animation: neonPulseGold 2.4s infinite ease-in-out !important;
            transition: all 0.2s ease !important;
        }
        div.stButton > button[kind="secondary"]:hover {
            background: linear-gradient(90deg, #f59e0b 0%, #ffb703 100%) !important;
            color: #0f0a00 !important;
            text-shadow: none !important;
            box-shadow: 0 0 28px #ffb703, 0 0 45px #ffb703 !important;
            transform: translateY(-1px);
        }

        [data-testid="stFileUploaderDropzone"] button {
            background: linear-gradient(90deg, rgba(0, 255, 157, 0.25) 0%, rgba(0, 214, 132, 0.4) 100%) !important;
            color: #ffffff !important;
            text-shadow: 0 0 8px #00ff9d !important;
            border: 1.5px solid #00ff9d !important;
            border-radius: 8px !important;
            font-family: 'Orbitron', sans-serif !important;
            font-weight: 800 !important;
            letter-spacing: 0.8px !important;
            padding: 0.45rem 1.1rem !important;
            animation: neonPulseGreen 2.2s infinite ease-in-out !important;
            transition: all 0.2s ease !important;
        }
        [data-testid="stFileUploaderDropzone"] button:hover {
            background: linear-gradient(90deg, #00d684 0%, #00ff9d 100%) !important;
            color: #02120b !important;
            text-shadow: none !important;
            box-shadow: 0 0 28px #00ff9d, 0 0 45px #00ff9d !important;
            transform: scale(1.03);
        }

        div.stDownloadButton > button {
            background: linear-gradient(90deg, #f59e0b 0%, #ffb703 50%, #ffd166 100%) !important;
            color: #0f0a00 !important;
            font-family: 'Orbitron', sans-serif !important;
            font-weight: 800 !important;
            font-size: 1rem !important;
            letter-spacing: 1.5px !important;
            border: 2px solid #ffffff !important;
            border-radius: 10px !important;
            padding: 0.75rem 1.4rem !important;
            animation: neonPulseGold 2s infinite ease-in-out !important;
        }

        div[data-testid="stMetric"] {
            background: rgba(11, 18, 21, 0.95);
            border: 1px solid #ffb703;
            border-top: 4px solid #ffb703;
            padding: 0.9rem 1.1rem;
            border-radius: 10px;
            box-shadow: 0 0 18px rgba(255, 183, 3, 0.2);
        }
        div[data-testid="stMetricValue"] {
            font-family: 'Orbitron', sans-serif !important;
            color: #00ff9d !important;
            text-shadow: 0 0 14px rgba(0, 255, 157, 0.6);
        }

        div[data-baseweb="segmented-control"] {
            background-color: #091114 !important;
            border: 1.5px solid #00ff9d !important;
            border-radius: 10px !important;
            padding: 4px !important;
            box-shadow: 0 0 20px rgba(0, 255, 157, 0.35), inset 0 0 10px rgba(0, 255, 157, 0.12) !important;
        }
        div[data-baseweb="segmented-control"] button {
            border-radius: 7px !important;
            transition: all 0.2s ease !important;
        }
        div[data-baseweb="segmented-control"] button[aria-checked="true"] {
            background: linear-gradient(90deg, #00c97b 0%, #00ff9d 100%) !important;
            box-shadow: 0 0 18px #00ff9d, 0 0 30px rgba(0, 255, 157, 0.75) !important;
            border: 1px solid #ffffff !important;
        }
        div[data-baseweb="segmented-control"] button[aria-checked="true"] p {
            color: #02120b !important;
            font-weight: 800 !important;
            text-shadow: none !important;
        }
        div[data-baseweb="segmented-control"] button[aria-checked="false"] p {
            color: #e2e8f0 !important;
            font-weight: 600 !important;
        }
        div[data-baseweb="segmented-control"] button[aria-checked="false"]:hover p {
            color: #00ff9d !important;
            text-shadow: 0 0 8px #00ff9d !important;
        }
        div[data-baseweb="segmented-control"] [data-baseweb="tab-highlight"] {
            background-color: transparent !important;
        }

        hr {
            border-color: rgba(0, 255, 157, 0.3) !important;
        }
    </style>
""", unsafe_allow_html=True)

# --- GLOWING CYBERPUNK CURSOR FOLLOWER SCRIPT ---
components.html("""
    <script>
        const parentDoc = window.parent.document;
        if (!parentDoc.getElementById('cyber-cursor-glow')) {
            const glow = parentDoc.createElement('div');
            glow.id = 'cyber-cursor-glow';
            Object.assign(glow.style, {
                position: 'fixed',
                width: '28px',
                height: '28px',
                borderRadius: '50%',
                border: '2px solid #00ff9d',
                background: 'radial-gradient(circle, rgba(0,255,157,0.45) 0%, rgba(255,183,3,0.15) 60%, transparent 100%)',
                boxShadow: '0 0 18px #00ff9d, 0 0 32px rgba(0,255,157,0.6)',
                pointerEvents: 'none',
                transform: 'translate(-50%, -50%)',
                zIndex: '999999',
                transition: 'width 0.15s, height 0.15s, border-color 0.15s'
            });
            parentDoc.body.appendChild(glow);

            parentDoc.addEventListener('mousemove', (e) => {
                glow.style.left = e.clientX + 'px';
                glow.style.top = e.clientY + 'px';
            });
            parentDoc.addEventListener('mousedown', () => {
                glow.style.width = '42px';
                glow.style.height = '42px';
                glow.style.borderColor = '#ffb703';
                glow.style.boxShadow = '0 0 25px #ffb703, 0 0 45px #ffb703';
            });
            parentDoc.addEventListener('mouseup', () => {
                glow.style.width = '28px';
                glow.style.height = '28px';
                glow.style.borderColor = '#00ff9d';
                glow.style.boxShadow = '0 0 18px #00ff9d, 0 0 32px rgba(0,255,157,0.6)';
            });
        }
    </script>
""", height=0, width=0)

# --- TEXT NORMALIZATION FUNCTIONS ---
def normalize_text(val):
    if pd.isna(val) or str(val).strip().lower() in ["", "nan", "none", "n/a", "-"]:
        return ""
    text = str(val).upper().strip()
    text = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("utf-8")
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text

def normalize_date(val):
    if pd.isna(val) or str(val).strip() == "":
        return ""
    try:
        dt = pd.to_datetime(val, errors="coerce")
        if pd.notna(dt):
            return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    return normalize_text(val)

def build_name_keys(df, mode, col_full=None, col_last=None, col_first=None, col_mid=None):
    full_keys = []
    core_keys = []
    for _, row in df.iterrows():
        if mode == "Single Column (Full Name)":
            raw_full = normalize_text(row[col_full]) if col_full else ""
            full_keys.append(raw_full)
            tokens = sorted(raw_full.split())
            core_keys.append(" ".join(tokens))
        else:
            last = normalize_text(row[col_last]) if col_last else ""
            first = normalize_text(row[col_first]) if col_first else ""
            mid = normalize_text(row[col_mid]) if col_mid and col_mid != "(None)" else ""
            full_str = " ".join([p for p in [first, mid, last] if p]).strip()
            core_str = " ".join([p for p in [first, last] if p]).strip()
            full_keys.append(full_str)
            core_keys.append(core_str)
    return full_keys, core_keys

# ==============================================================================
# UPGRADED 3-TIER DUPLICATE SCANNER ENGINE (EXACT + INVERTED + FUZZY + GROUPS)
# ==============================================================================
def _strip_leading_number(text):
    return re.sub(r"^\s*\d+\s*[.)\-]+\s*", "", str(text or "")).strip()

def _flatten_name_rows(df_source, mode_s, full_s, last_s, first_s, mid_s, scan_all_cols=True):
    records = []
    target_cols = list(df_source.columns) if (scan_all_cols and mode_s == "Single Column (Full Name)") else []

    if target_cols:
        for r_idx, row in df_source.iterrows():
            for col in target_cols:
                raw_val = row[col]
                if pd.isna(raw_val) or str(raw_val).strip() == "":
                    continue
                cleaned_val = _strip_leading_number(raw_val)
                norm_val = normalize_text(cleaned_val)
                if not norm_val:
                    continue
                records.append({
                    "Source Row": r_idx + 1,
                    "Source Col": str(col),
                    "Original Value": str(raw_val).strip(),
                    "_full_key": norm_val,
                    "_core_key": " ".join(sorted(norm_val.split())),
                })
        return pd.DataFrame(records)

    work = df_source.copy().reset_index(drop=True)
    fk_list, ck_list = build_name_keys(work, mode_s, full_s, last_s, first_s, mid_s)
    for idx in range(len(work)):
        fk = normalize_text(_strip_leading_number(fk_list[idx]))
        ck = " ".join(sorted(fk.split()))
        if not fk:
            continue
        records.append({
            "Source Row": idx + 1,
            "Source Col": full_s if mode_s == "Single Column (Full Name)" else f"{last_s},{first_s}",
            "Original Value": str(work.loc[idx, full_s]).strip() if full_s else fk,
            "_full_key": fk,
            "_core_key": ck,
        })
    return pd.DataFrame(records)

def scan_smart_duplicates(df_source, mode_s, full_s, last_s, first_s, mid_s, fuzzy_cutoff=88, scan_all_cols=True):
    flat_df = _flatten_name_rows(df_source, mode_s, full_s, last_s, first_s, mid_s, scan_all_cols=scan_all_cols)
    if flat_df.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    work = flat_df.reset_index(drop=True)
    n = len(work)
    parent = list(range(n))
    match_reason = [""] * n
    match_score = [0.0] * n

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j, reason, score):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri
        if score > match_score[i]:
            match_score[i] = score
            match_reason[i] = reason
        if score > match_score[j]:
            match_score[j] = score
            match_reason[j] = reason

    # Pass 1: Exact Normalized Match (100%)
    full_groups = {}
    for idx, fk in enumerate(work["_full_key"]):
        if fk:
            full_groups.setdefault(fk, []).append(idx)

    for fk, idxs in full_groups.items():
        if len(idxs) > 1:
            base = idxs[0]
            for other in idxs[1:]:
                union(base, other, "TIER 1: EXACT MATCH (100%)", 100.0)

    # Pass 2: Inverted / Token-Sorted Core Match (95%)
    core_groups = {}
    for idx, ck in enumerate(work["_core_key"]):
        if ck:
            sorted_ck = " ".join(sorted(ck.split()))
            core_groups.setdefault(sorted_ck, []).append(idx)

    for sck, idxs in core_groups.items():
        if len(idxs) > 1:
            base = idxs[0]
            for other in idxs[1:]:
                if find(base) != find(other):
                    union(base, other, "TIER 2: INVERTED / CORE NAME (95%)", 95.0)
                else:
                    if match_score[base] < 95.0:
                        match_score[base] = 95.0
                        match_reason[base] = "TIER 2: INVERTED / CORE NAME (95%)"
                    if match_score[other] < 95.0:
                        match_score[other] = 95.0
                        match_reason[other] = "TIER 2: INVERTED / CORE NAME (95%)"

    # Pass 3: Fuzzy Typo Scan across all valid names
    valid_indices = [i for i in range(n) if work.loc[i, "_full_key"]]
    for a_pos in range(len(valid_indices)):
        i = valid_indices[a_pos]
        s1 = work.loc[i, "_full_key"]
        for b_pos in range(a_pos + 1, len(valid_indices)):
            j = valid_indices[b_pos]
            if find(i) == find(j):
                continue
            s2 = work.loc[j, "_full_key"]
            if abs(len(s1) - len(s2)) > 14:
                continue
            sc = round(combined_name_similarity(s1, s2), 1)
            if sc >= fuzzy_cutoff:
                union(i, j, f"TIER 3: FUZZY TYPO ({sc}%)", sc)

    comp_map = {}
    for i in valid_indices:
        root = find(i)
        comp_map.setdefault(root, []).append(i)

    dup_rows = []
    group_counter = 1
    for root, members in comp_map.items():
        if len(members) < 2:
            continue
        grp_id = f"DUP-{str(group_counter).zfill(3)}"
        group_counter += 1
        max_grp_score = max(match_score[m] for m in members)
        best_grp_reason = next((match_reason[m] for m in members if match_score[m] == max_grp_score), "DUPLICATE")
        for m in members:
            row_dict = {
                "Duplicate Group": grp_id,
                "Match Classification": match_reason[m] if match_reason[m] else best_grp_reason,
                "Similarity (%)": match_score[m] if match_score[m] > 0 else max_grp_score,
                "Normalized Name": work.loc[m, "_full_key"],
                "Source Row": int(work.loc[m, "Source Row"]),
                "Source Col": str(work.loc[m, "Source Col"]),
                "Original Value": str(work.loc[m, "Original Value"]),
            }
            dup_rows.append(row_dict)

    if not dup_rows:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    df_all_dups = pd.DataFrame(dup_rows).sort_values(by=["Duplicate Group", "Similarity (%)"], ascending=[True, False])
    df_exact_dups = df_all_dups[df_all_dups["Similarity (%)"] >= 95.0].copy()
    df_fuzzy_dups = df_all_dups[df_all_dups["Similarity (%)"] < 95.0].copy()
    return df_all_dups, df_exact_dups, df_fuzzy_dups

# ==============================================================================
# AI VISION + OCR EXTRACTION ENGINE FOR PDF & IMAGES (JPEG, PNG, WEBP)
# ==============================================================================
def _read_dotenv_key():
    for env_path in [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),
        os.path.join(os.getcwd(), ".env"),
    ]:
        if os.path.exists(env_path):
            try:
                with open(env_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        if k.strip() == "GEMINI_API_KEY":
                            return v.strip().strip('"').strip("'")
            except Exception:
                pass
    return ""

def get_gemini_api_key():
    session_key = str(st.session_state.get("runtime_gemini_key", "") or "").strip()
    if session_key:
        return session_key

    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key

    dotenv_key = _read_dotenv_key()
    if dotenv_key:
        return dotenv_key

    candidate_paths = [
        os.path.join(os.path.expanduser("~"), ".streamlit", "secrets.toml"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), ".streamlit", "secrets.toml"),
        os.path.join(os.getcwd(), ".streamlit", "secrets.toml"),
    ]
    if any(os.path.exists(p) for p in candidate_paths):
        try:
            return str(st.secrets.get("GEMINI_API_KEY", "") or "").strip()
        except Exception:
            return ""
    return ""

def extract_via_gemini_vision(file_bytes, mime_type):
    api_key = get_gemini_api_key()
    if not api_key:
        return pd.DataFrame(), "No API key configured"

    b64_data = base64.b64encode(file_bytes).decode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    prompt = (
        "Extract all beneficiary, person, or voucher rows from this document/image into a strict JSON array of objects. "
        "Each object MUST have these exact keys (use empty string \"\" if missing): "
        "\"ID\", \"Full Name\", \"Last Name\", \"First Name\", \"Middle Name\", \"Location\", \"Birthdate\". "
        "Return ONLY valid JSON array, no markdown fences or extra commentary."
    )
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]
        }]
    }
    try:
        res = requests.post(url, json=payload, timeout=45)
        if res.status_code == 200:
            raw_text = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text, flags=re.IGNORECASE).strip()
            records = json.loads(raw_text)
            if isinstance(records, list) and len(records) > 0:
                df = pd.DataFrame(records).astype(str)
                df.replace({"None": "", "nan": "", "null": ""}, inplace=True)
                return df, ""
            return pd.DataFrame(), "Gemini returned 0 rows"
        return pd.DataFrame(), f"Gemini API HTTP {res.status_code}"
    except Exception as exc:
        return pd.DataFrame(), f"Gemini request failed: {exc}"

def parse_raw_lines_to_df(lines, source_label="DOC"):
    cleaned = []
    skip_words = [
        "republic of the philippines", "department of social welfare", "dswd",
        "page ", "prepared by", "approved by", "certified correct", "signature",
        "total", "date:", "memorandum", "subject:"
    ]
    for line in lines:
        ln = re.sub(r"\s+", " ", str(line)).strip()
        if len(ln) < 4:
            continue
        if any(sw in ln.lower() for sw in skip_words):
            continue
        cleaned.append(ln)

    rows = []
    for i, ln in enumerate(cleaned, start=1):
        id_match = re.match(r"^([A-Z0-9\-]{4,20})\s+([A-Za-zÑñ,.\-\s]{4,})$", ln)
        num_match = re.match(r"^(\d{1,4})[.)\-\s]+([A-Za-zÑñ,.\-\s]{4,})$", ln)
        if id_match and any(ch.isdigit() for ch in id_match.group(1)):
            rec_id = id_match.group(1).strip()
            rec_name = id_match.group(2).strip()
        elif num_match:
            rec_id = f"{source_label}-{num_match.group(1).zfill(3)}"
            rec_name = num_match.group(2).strip()
        else:
            rec_id = f"{source_label}-{str(i).zfill(3)}"
            rec_name = ln

        rows.append({"ID": rec_id, "Full Name": rec_name})

    return pd.DataFrame(rows) if rows else pd.DataFrame(columns=["ID", "Full Name"])

def extract_tabular_from_pdf_or_image(uploaded_file, key_prefix):
    file_name = uploaded_file.name.lower()
    file_bytes = uploaded_file.getvalue()

    if file_name.endswith(".pdf"):
        if HAS_PDFPLUMBER:
            try:
                all_tables = []
                with pdfplumber.open(BytesIO(file_bytes)) as pdf:
                    for page in pdf.pages:
                        tables = page.extract_tables()
                        for tbl in tables:
                            if tbl and len(tbl) > 1:
                                hdr = [str(c).strip() if c else f"Col_{idx}" for idx, c in enumerate(tbl[0])]
                                seen = {}
                                uniq_hdr = []
                                for h in hdr:
                                    if h in seen:
                                        seen[h] += 1
                                        uniq_hdr.append(f"{h}_{seen[h]}")
                                    else:
                                        seen[h] = 0
                                        uniq_hdr.append(h)
                                df_t = pd.DataFrame(tbl[1:], columns=uniq_hdr)
                                all_tables.append(df_t)
                if all_tables:
                    combined = pd.concat(all_tables, ignore_index=True).dropna(how="all")
                    if len(combined) > 0:
                        return combined.astype(str)
            except Exception:
                pass

        df_vision, v_err = extract_via_gemini_vision(file_bytes, "application/pdf")
        if not df_vision.empty:
            return df_vision

        text_lines = []
        if HAS_PYMUPDF:
            try:
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                for page in doc:
                    text_lines.extend(page.get_text("text").splitlines())
            except Exception:
                pass
        elif HAS_PDFPLUMBER:
            try:
                with pdfplumber.open(BytesIO(file_bytes)) as pdf:
                    for page in pdf.pages:
                        txt = page.extract_text() or ""
                        text_lines.extend(txt.splitlines())
            except Exception:
                pass

        if text_lines:
            parsed = parse_raw_lines_to_df(text_lines, source_label="PDF")
            if not parsed.empty:
                return parsed

        if HAS_PYMUPDF and HAS_PIL and HAS_TESSERACT:
            try:
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                ocr_lines = []
                for page in doc:
                    pix = page.get_pixmap(dpi=200)
                    img = Image.open(BytesIO(pix.tobytes("png")))
                    ocr_lines.extend(pytesseract.image_to_string(img).splitlines())
                if ocr_lines:
                    parsed = parse_raw_lines_to_df(ocr_lines, source_label="PDF-OCR")
                    if not parsed.empty:
                        return parsed
            except Exception:
                pass

        st.warning(f"⚠️ PDF extraction failed on `{uploaded_file.name}` ({v_err or 'no extractable text/OCR available'}). Add `GEMINI_API_KEY` above or install `pdfplumber` / Tesseract OCR.")
        return pd.DataFrame(columns=["ID", "Full Name"])

    else:
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp"
        }
        ext = os.path.splitext(file_name)[1]
        mime_type = mime_map.get(ext, "image/jpeg")

        df_vision, v_err = extract_via_gemini_vision(file_bytes, mime_type)
        if not df_vision.empty:
            return df_vision

        if HAS_PIL and HAS_TESSERACT:
            try:
                img = Image.open(BytesIO(file_bytes))
                raw_txt = pytesseract.image_to_string(img)
                lines = raw_txt.splitlines()
                if lines:
                    parsed = parse_raw_lines_to_df(lines, source_label="IMG")
                    if not parsed.empty:
                        return parsed
            except Exception:
                pass

        st.warning(
            f"⚠️ Image OCR failed on `{uploaded_file.name}` ({v_err or 'no Gemini API key or Tesseract OCR found'}). "
            f"I-expand ang **🔑 VISION OCR KEY** sa ibabaw ug ibutang ang imong `GEMINI_API_KEY`."
        )
        return pd.DataFrame(columns=["ID", "Full Name"])

def smart_load_file(uploaded_file, key_prefix):
    fname = uploaded_file.name.lower()
    if fname.endswith((".pdf", ".jpg", ".jpeg", ".png", ".webp")):
        with st.spinner(f"🔍 Extracting records from {uploaded_file.name}..."):
            df_extracted = extract_tabular_from_pdf_or_image(uploaded_file, key_prefix)
        if not df_extracted.empty:
            with st.expander(f"👁️ Preview Extracted Data ({len(df_extracted)} rows from {uploaded_file.name})", expanded=False):
                st.dataframe(df_extracted, use_container_width=True)
        return df_extracted

    if fname.endswith(".csv"):
        preview = pd.read_csv(uploaded_file, header=None, nrows=8, dtype=str)
        uploaded_file.seek(0)
        best_row = 0
        for idx, r in preview.iterrows():
            row_str = " ".join([str(x).lower() for x in r if pd.notna(x)])
            if any(k in row_str for k in ["name", "hohid", "tfdcc", "appsheet", "last", "first", "id"]):
                best_row = idx
                break
        return pd.read_csv(uploaded_file, header=best_row, dtype=str)
    else:
        def _resolve_excel_engine(up_file):
            name_low = str(getattr(up_file, "name", "") or "").lower()
            try:
                pos = up_file.tell()
            except Exception:
                pos = None
            try:
                up_file.seek(0)
                magic = up_file.read(8)
            except Exception:
                magic = b""
            finally:
                if pos is not None:
                    try:
                        up_file.seek(pos)
                    except Exception:
                        pass

            # ZIP-based modern Office formats (.xlsx, .xlsm, .xlsb)
            if magic.startswith(b"PK\x03\x04") or name_low.endswith((".xlsx", ".xlsm")):
                return "openpyxl"
            if name_low.endswith(".xlsb"):
                return "pyxlsb"
            # Legacy OLE2 compound file (.xls)
            if magic.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") or name_low.endswith(".xls"):
                try:
                    import xlrd  # noqa: F401
                    return "xlrd"
                except Exception:
                    st.error(
                        f"❌ Ang file nga `{getattr(up_file, 'name', 'Excel file')}` kay legacy `.xls` format pero wala pa na-install ang **`xlrd`** sa imong Python environment (`C:\\Users\\lbidulsa\\AppData\\Local\\Programs\\Python\\Python314`). "
                        "I-run sa terminal: `pip install xlrd` — o i-save as `.xlsx` sa Excel unya i-upload balik."
                    )
                    return None
            return None

        chosen_engine = _resolve_excel_engine(uploaded_file)
        if chosen_engine is None:
            return pd.DataFrame()

        try:
            xls = pd.ExcelFile(uploaded_file, engine=chosen_engine)
        except Exception as exc:
            st.error(f"❌ Dili mabasa ang Excel file `{getattr(uploaded_file, 'name', '')}` (`{chosen_engine}`): {exc}")
            return pd.DataFrame()

        sheet = xls.sheet_names[0]
        if len(xls.sheet_names) > 1:
            sheet = st.selectbox(f"Select Sheet ({key_prefix})", xls.sheet_names, key=f"sheet_{key_prefix}")
        preview = pd.read_excel(uploaded_file, sheet_name=sheet, header=None, nrows=8, dtype=str, engine=chosen_engine)
        best_row = None
        for idx, r in preview.iterrows():
            row_str = " ".join([str(x).lower() for x in r if pd.notna(x)])
            if any(k in row_str for k in ["name", "hohid", "tfdcc", "appsheet", "last", "first", "beneficiar"]):
                best_row = idx
                break
        if best_row is not None:
            return pd.read_excel(uploaded_file, sheet_name=sheet, header=best_row, dtype=str, engine=chosen_engine)
        df_no_hdr = pd.read_excel(uploaded_file, sheet_name=sheet, header=None, dtype=str, engine=chosen_engine)
        df_no_hdr.columns = [f"Column_{i+1}" for i in range(len(df_no_hdr.columns))]
        return df_no_hdr

# --- SESSION STATE FOR UPLOADER RESET ---
if "uploader_key" not in st.session_state:
    st.session_state.uploader_key = 0
if "runtime_gemini_key" not in st.session_state:
    st.session_state.runtime_gemini_key = ""

# --- TOP CYBERPUNK HUD BANNER WITH LOGOS ---
st.markdown(f"""
    <div class="cyber-hud">
        {left_img_html}
        <div class="hud-center">
            <div class="cyber-badge">⚡ SYS.CORE // PDBBM DATA RECONCILIATION MATRIX v2.7 (SMART DUPLICATE + OCR)</div>
            <h1 class="cyber-title">CYBER-MATCH // BENEFICIARY CROSSMATCH ENGINE</h1>
            <p class="cyber-sub">[EXCEL • CSV • PDF • JPEG/PNG VISION OCR] • ZERO-RETENTION RAM PROCESSING</p>
        </div>
        {right_img_html}
    </div>
""", unsafe_allow_html=True)

# --- OPTIONAL RAM-ONLY VISION OCR KEY BAR (FOR IMAGE / SCANNED PDF) ---
with st.expander("🔑 VISION OCR KEY (RAM-Only — Needed only for Image / Scanned PDF OCR)", expanded=not bool(get_gemini_api_key())):
    ocr_status = "🟢 ACTIVE" if get_gemini_api_key() else ("🟡 LOCAL TESSERACT ONLY" if HAS_TESSERACT else "🔴 NOT SET (Excel/CSV still work without key)")
    st.caption(f"OCR Engine Status: {ocr_status}")
    st.text_input(
        "Gemini API Key (session RAM only — cleared on reset/close)",
        type="password",
        key="runtime_gemini_key",
        placeholder="AIzaSy... (optional for Excel/CSV)"
    )

# --- TOP HORIZONTAL NAVIGATION BAR + PURGE BUTTON ---
NAV_OPTIONS = ["⚡ TWO-FILE CROSSMATCH", "🧬 DUPLICATE SCANNER", "📡 SYSTEM PROTOCOL"]

nav_col1, nav_col2, nav_col3 = st.columns([2.6, 1.2, 0.9])
with nav_col1:
    raw_tab = st.segmented_control(
        "Navigation",
        options=NAV_OPTIONS,
        default=NAV_OPTIONS[0],
        key="main_nav_segmented",
        label_visibility="collapsed"
    )
    active_tab = raw_tab if raw_tab in NAV_OPTIONS else NAV_OPTIONS[0]
with nav_col2:
    st.markdown("<div style='text-align:right; padding-top:8px; font-family:JetBrains Mono, monospace; color:#00ff9d; font-size:0.8rem; font-weight:700;'>🔒 RAM-ONLY (AUTO-WIPES ON EXIT)</div>", unsafe_allow_html=True)
with nav_col3:
    if st.button("🧹 CLEAR / RESET", use_container_width=True):
        st.session_state.uploader_key += 1
        st.rerun()

st.divider()

SUPPORTED_TYPES = ["xlsx", "xls", "csv", "pdf", "jpg", "jpeg", "png", "webp"]

# ==============================================================================
# TAB 1: TWO-FILE CROSSMATCH
# ==============================================================================
if active_tab == "⚡ TWO-FILE CROSSMATCH":
    uk = st.session_state.uploader_key
    col_up1, col_up2 = st.columns(2)
    with col_up1:
        with st.container(border=True):
            st.markdown("#### 🟩 NODE A // SOURCE MASTERLIST (Excel / CSV / PDF / Image)")
            file_a = st.file_uploader("Drop File A (.xlsx, .csv, .pdf, .jpg, .png)", type=SUPPORTED_TYPES, key=f"fa_{uk}")
            df_a = smart_load_file(file_a, "Node A") if file_a else None
    with col_up2:
        with st.container(border=True):
            st.markdown("#### 🟨 NODE B // TARGET DATASET (Excel / CSV / PDF / Image)")
            file_b = st.file_uploader("Drop File B (.xlsx, .csv, .pdf, .jpg, .png)", type=SUPPORTED_TYPES, key=f"fb_{uk}")
            df_b = smart_load_file(file_b, "Node B") if file_b else None

    if df_a is not None and df_b is not None and not df_a.empty and not df_b.empty:
        det_a = smart_detect_schema(df_a)
        det_b = smart_detect_schema(df_b)

        mapping_mode = st.radio(
            "🤖 SYSTEM INITIATIVE MODE:",
            ["⚡ AUTO-PILOT (1-Click Automatic Column Detection)", "🎛️ MANUAL OVERRIDE (Choose Specific Columns Yourself)"],
            horizontal=True
        )

        if mapping_mode == "⚡ AUTO-PILOT (1-Click Automatic Column Detection)":
            id_a, mode_a, full_a, last_a, first_a, mid_a, loc_a, bday_a = (
                det_a["id_col"], det_a["mode"], det_a["full_col"], det_a["last_col"],
                det_a["first_col"], det_a["mid_col"], det_a["loc_col"], det_a["bday_col"]
            )
            id_b, mode_b, full_b, last_b, first_b, mid_b, loc_b, bday_b = (
                det_b["id_col"], det_b["mode"], det_b["full_col"], det_b["last_col"],
                det_b["first_col"], det_b["mid_col"], det_b["loc_col"], det_b["bday_col"]
            )
            threshold = 85

            name_desc_a = full_a if mode_a == "Single Column (Full Name)" else f"{last_a}, {first_a}"
            name_desc_b = full_b if mode_b == "Single Column (Full Name)" else f"{last_b}, {first_b}"

            st.markdown(f"""
                <div class="auto-detect-box">
                    <strong>🤖 AUTO-DETECTED MAPPING READY (No setup needed — click Execute below, or switch to Manual Override to change):</strong><br>
                    • <strong>🟩 NODE A:</strong> ID = <code>{id_a}</code> | Match Name = <code>{name_desc_a}</code> | Location = <code>{loc_a}</code> | Birthdate = <code>{bday_a}</code><br>
                    • <strong>🟨 NODE B:</strong> ID = <code>{id_b}</code> | Match Name = <code>{name_desc_b}</code> | Location = <code>{loc_b}</code> | Birthdate = <code>{bday_b}</code>
                </div>
            """, unsafe_allow_html=True)

        else:
            with st.container(border=True):
                map_col1, map_col2 = st.columns(2)
                with map_col1:
                    st.markdown("#### 🟩 NODE A MANUAL MAPPING")
                    cols_a = list(df_a.columns)
                    id_a = st.selectbox("Primary ID Column", cols_a, index=cols_a.index(det_a["id_col"]), key="id_a")
                    mode_a = st.radio("Name Schema (Node A)", ["Single Column (Full Name)", "Split Columns (Last, First, Middle)"],
                                      index=0 if det_a["mode"] == "Single Column (Full Name)" else 1, horizontal=True, key="mode_a")
                    if mode_a == "Single Column (Full Name)":
                        full_a = st.selectbox("Full Name Column", cols_a, index=cols_a.index(det_a["full_col"]), key="full_a")
                        last_a = first_a = mid_a = None
                    else:
                        c1, c2, c3 = st.columns(3)
                        last_a = c1.selectbox("Last Name", cols_a, index=cols_a.index(det_a["last_col"]), key="last_a")
                        first_a = c2.selectbox("First Name", cols_a, index=cols_a.index(det_a["first_col"]), key="first_a")
                        mid_opts_a = ["(None)"] + cols_a
                        mid_a = c3.selectbox("Middle Name", mid_opts_a, index=mid_opts_a.index(det_a["mid_col"]), key="mid_a")
                        full_a = None

                    v1, v2 = st.columns(2)
                    loc_opts_a = ["(None)"] + cols_a
                    bday_opts_a = ["(None)"] + cols_a
                    loc_a = v1.selectbox("Province / Municipality", loc_opts_a, index=loc_opts_a.index(det_a["loc_col"]), key="loc_a")
                    bday_a = v2.selectbox("Birthdate", bday_opts_a, index=bday_opts_a.index(det_a["bday_col"]), key="bday_a")

                with map_col2:
                    st.markdown("#### 🟨 NODE B MANUAL MAPPING")
                    cols_b = list(df_b.columns)
                    id_b = st.selectbox("Primary ID Column", cols_b, index=cols_b.index(det_b["id_col"]), key="id_b")
                    mode_b = st.radio("Name Schema (Node B)", ["Single Column (Full Name)", "Split Columns (Last, First, Middle)"],
                                      index=0 if det_b["mode"] == "Single Column (Full Name)" else 1, horizontal=True, key="mode_b")
                    if mode_b == "Single Column (Full Name)":
                        full_b = st.selectbox("Full Name Column", cols_b, index=cols_b.index(det_b["full_col"]), key="full_b")
                        last_b = first_b = mid_b = None
                    else:
                        c1, c2, c3 = st.columns(3)
                        last_b = c1.selectbox("Last Name", cols_b, index=cols_b.index(det_b["last_col"]), key="last_b")
                        first_b = c2.selectbox("First Name", cols_b, index=cols_b.index(det_b["first_col"]), key="first_b")
                        mid_opts_b = ["(None)"] + cols_b
                        mid_b = c3.selectbox("Middle Name", mid_opts_b, index=mid_opts_b.index(det_b["mid_col"]), key="mid_b")
                        full_b = None

                    v1, v2 = st.columns(2)
                    loc_opts_b = ["(None)"] + cols_b
                    bday_opts_b = ["(None)"] + cols_b
                    loc_b = v1.selectbox("Province / Municipality", loc_opts_b, index=loc_opts_b.index(det_b["loc_col"]), key="loc_b")
                    bday_b = v2.selectbox("Birthdate", bday_opts_b, index=bday_opts_b.index(det_b["bday_col"]), key="bday_b")

                threshold = st.slider("Fuzzy Match Sensitivity Cutoff (%)", min_value=75, max_value=98, value=85)

        if st.button("⚡ EXECUTE MULTI-TIER CROSSMATCH", type="primary", use_container_width=True):
            with st.spinner("Scanning records & computing token-sort similarity vectors..."):
                work_a = df_a.copy()
                work_b = df_b.copy()

                work_a["_full_key"], work_a["_core_key"] = build_name_keys(work_a, mode_a, full_a, last_a, first_a, mid_a)
                work_b["_full_key"], work_b["_core_key"] = build_name_keys(work_b, mode_b, full_b, last_b, first_b, mid_b)

                work_a["_loc_key"] = work_a[loc_a].apply(normalize_text) if loc_a != "(None)" else ""
                work_b["_loc_key"] = work_b[loc_b].apply(normalize_text) if loc_b != "(None)" else ""

                work_a["_bday_key"] = work_a[bday_a].apply(normalize_date) if bday_a != "(None)" else ""
                work_b["_bday_key"] = work_b[bday_b].apply(normalize_date) if bday_b != "(None)" else ""

                exact_matches = []
                fuzzy_matches = []
                matched_b_indices = set()
                matched_a_indices = set()

                b_full_map = {}
                b_core_map = {}
                for idx_b, row_b in work_b.iterrows():
                    fk = row_b["_full_key"]
                    ck = row_b["_core_key"]
                    if fk:
                        b_full_map.setdefault(fk, []).append(idx_b)
                    if ck:
                        b_core_map.setdefault(ck, []).append(idx_b)

                for idx_a, row_a in work_a.iterrows():
                    fk_a = row_a["_full_key"]
                    ck_a = row_a["_core_key"]
                    if not fk_a and not ck_a:
                        continue

                    candidates = b_full_map.get(fk_a, [])
                    match_type = "TIER 1: EXACT MATCH (100%)"

                    if not candidates and ck_a in b_core_map:
                        candidates = b_core_map[ck_a]
                        match_type = "TIER 2: CORE KEY MATCH (95%)"

                    best_idx_b = None
                    for idx_b in candidates:
                        if idx_b in matched_b_indices:
                            continue
                        row_b = work_b.loc[idx_b]
                        bday_ok = True
                        loc_ok = True
                        if row_a["_bday_key"] and row_b["_bday_key"]:
                            bday_ok = (row_a["_bday_key"] == row_b["_bday_key"])
                        if row_a["_loc_key"] and row_b["_loc_key"]:
                            loc_ok = (token_set_score(row_a["_loc_key"], row_b["_loc_key"]) >= 85)

                        if bday_ok and loc_ok:
                            best_idx_b = idx_b
                            break

                    if best_idx_b is not None:
                        matched_a_indices.add(idx_a)
                        matched_b_indices.add(best_idx_b)
                        row_b = work_b.loc[best_idx_b]
                        exact_matches.append({
                            f"Node A ({id_a})": row_a[id_a],
                            f"Node B ({id_b})": row_b[id_b],
                            "Match Tier": match_type,
                            "Confidence (%)": 100 if "TIER 1" in match_type else 95,
                            "Node A Name": row_a["_full_key"],
                            "Node B Name": row_b["_full_key"],
                            "Node A Location": row_a["_loc_key"],
                            "Node B Location": row_b["_loc_key"],
                            "Node A Birthdate": row_a["_bday_key"],
                            "Node B Birthdate": row_b["_bday_key"],
                        })

                unmatched_b_indices = [i for i in work_b.index if i not in matched_b_indices and work_b.loc[i, "_full_key"]]
                b_choices = {i: work_b.loc[i, "_full_key"] for i in unmatched_b_indices}

                for idx_a, row_a in work_a.iterrows():
                    if idx_a in matched_a_indices or not row_a["_full_key"] or not b_choices:
                        continue
                    result = find_best_fuzzy(row_a["_full_key"], b_choices, threshold)
                    if result:
                        matched_str, score, idx_b = result
                        row_b = work_b.loc[idx_b]
                        matched_a_indices.add(idx_a)
                        matched_b_indices.add(idx_b)
                        del b_choices[idx_b]
                        fuzzy_matches.append({
                            f"Node A ({id_a})": row_a[id_a],
                            f"Node B ({id_b})": row_b[id_b],
                            "Match Tier": "TIER 3: FUZZY REVIEW",
                            "Confidence (%)": round(score, 1),
                            "Node A Name": row_a["_full_key"],
                            "Node B Name": row_b["_full_key"],
                            "Node A Location": row_a["_loc_key"],
                            "Node B Location": row_b["_loc_key"],
                            "Node A Birthdate": row_a["_bday_key"],
                            "Node B Birthdate": row_b["_bday_key"],
                        })

                df_exact = pd.DataFrame(exact_matches)
                df_fuzzy = pd.DataFrame(fuzzy_matches)
                df_unmatched_a = df_a.loc[[i for i in work_a.index if i not in matched_a_indices]].copy()
                df_unmatched_b = df_b.loc[[i for i in work_b.index if i not in matched_b_indices]].copy()

                st.success("⚡ SCAN COMPLETE // RECONCILIATION MATRIX GENERATED")
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("VERIFIED MATCHES", len(df_exact))
                m2.metric("FUZZY QUEUE (REVIEW)", len(df_fuzzy))
                m3.metric("UNMATCHED NODE A", len(df_unmatched_a))
                m4.metric("UNMATCHED NODE B", len(df_unmatched_b))

                tab1, tab2, tab3, tab4 = st.tabs([
                    f"🟢 VERIFIED MATCHES ({len(df_exact)})",
                    f"🟡 FUZZY REVIEW ({len(df_fuzzy)})",
                    f"🔴 UNMATCHED NODE A ({len(df_unmatched_a)})",
                    f"🔴 UNMATCHED NODE B ({len(df_unmatched_b)})"
                ])
                with tab1:
                    st.dataframe(df_exact, use_container_width=True)
                with tab2:
                    st.dataframe(df_fuzzy, use_container_width=True)
                with tab3:
                    st.dataframe(df_unmatched_a, use_container_width=True)
                with tab4:
                    st.dataframe(df_unmatched_b, use_container_width=True)

                output = BytesIO()
                with pd.ExcelWriter(output, engine="openpyxl") as writer:
                    df_exact.to_excel(writer, sheet_name="1_Verified_Matches", index=False)
                    df_fuzzy.to_excel(writer, sheet_name="2_Fuzzy_For_Review", index=False)
                    df_unmatched_a.to_excel(writer, sheet_name="3_Unmatched_Node_A", index=False)
                    df_unmatched_b.to_excel(writer, sheet_name="4_Unmatched_Node_B", index=False)

                st.download_button(
                    label="📥 EXPORT FULL RECONCILIATION MATRIX (.XLSX)",
                    data=output.getvalue(),
                    file_name="PDBBM_CyberMatch_Report.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True
                )

# ==============================================================================
# TAB 2: UPGRADED SINGLE-FILE DUPLICATE CHECKER
# ==============================================================================
elif active_tab == "🧬 DUPLICATE SCANNER":
    with st.container(border=True):
        st.markdown("#### 🧬 SMART DUPLICATE ANOMALY SCANNER (Exact + Inverted Name + Fuzzy Typo)")
        single_file = st.file_uploader(
            "Drop Target Dataset (.xlsx, .csv, .pdf, .jpg, .png)",
            type=SUPPORTED_TYPES,
            key=f"single_f_{st.session_state.uploader_key}"
        )
        if single_file:
            df_s = smart_load_file(single_file, "Single File")
            if df_s is not None and not df_s.empty:
                det_s = smart_detect_schema(df_s)
                cols_s = list(df_s.columns)
                c1, c2, c3, c4 = st.columns(4)
                mode_s = c1.selectbox("Name Schema", ["Single Column (Full Name)", "Split Columns (Last, First, Middle)"],
                                      index=0 if det_s["mode"] == "Single Column (Full Name)" else 1)
                if mode_s == "Single Column (Full Name)":
                    full_s = c2.selectbox("Full Name Column", cols_s, index=cols_s.index(det_s["full_col"]))
                    last_s = first_s = mid_s = None
                else:
                    last_s = c2.selectbox("Last Name", cols_s, index=cols_s.index(det_s["last_col"]))
                    first_s = c3.selectbox("First Name", cols_s, index=cols_s.index(det_s["first_col"]))
                    mid_opts_s = ["(None)"] + cols_s
                    mid_s = c4.selectbox("Middle Name (Optional)", mid_opts_s, index=mid_opts_s.index(det_s["mid_col"]))
                    full_s = None

                dup_cutoff = st.slider(
                    "Fuzzy Duplicate Sensitivity Cutoff (%)",
                    min_value=75,
                    max_value=98,
                    value=85,
                    help="100% = Exact Match | 95% = Inverted/Core Name Match | 85% = Catches minor OCR, middle initial, or encoding typos"
                )

                scan_all_cols_s = st.checkbox(
                    "Scan across ALL columns (recommended for side-by-side numbered lists like RSO CAMIGUIN.xlsx)",
                    value=(len(cols_s) >= 2 and mode_s == "Single Column (Full Name)")
                )

                if st.button("🧬 EXECUTE SMART DUPLICATE SCAN", type="primary", use_container_width=True):
                    with st.spinner("Scanning dataset for exact, inverted, and fuzzy duplicate clusters..."):
                        df_all_dups, df_exact_dups, df_fuzzy_dups = scan_smart_duplicates(
                            df_s, mode_s, full_s, last_s, first_s, mid_s,
                            fuzzy_cutoff=dup_cutoff, scan_all_cols=scan_all_cols_s
                        )

                    if df_all_dups.empty:
                        st.success("✅ ZERO DUPLICATE ANOMALIES DETECTED IN THIS DATASET.")
                    else:
                        num_groups = df_all_dups["Duplicate Group"].nunique()
                        st.warning(f"⚠️ DETECTED {len(df_all_dups)} DUPLICATE ROWS ACROSS {num_groups} CLUSTER GROUPS")

                        dm1, dm2, dm3 = st.columns(3)
                        dm1.metric("TOTAL DUPLICATE ROWS", len(df_all_dups))
                        dm2.metric("EXACT & INVERTED (≥95%)", len(df_exact_dups))
                        dm3.metric("FUZZY TYPO REVIEW (<95%)", len(df_fuzzy_dups))

                        dtab1, dtab2, dtab3 = st.tabs([
                            f"📋 ALL DUPLICATES ({len(df_all_dups)})",
                            f"🔴 EXACT & INVERTED ({len(df_exact_dups)})",
                            f"🟡 FUZZY TYPO REVIEW ({len(df_fuzzy_dups)})"
                        ])
                        with dtab1:
                            st.dataframe(df_all_dups, use_container_width=True, hide_index=True)
                        with dtab2:
                            st.dataframe(df_exact_dups, use_container_width=True, hide_index=True)
                        with dtab3:
                            st.dataframe(df_fuzzy_dups, use_container_width=True, hide_index=True)

                        dup_output = BytesIO()
                        with pd.ExcelWriter(dup_output, engine="openpyxl") as writer:
                            df_all_dups.to_excel(writer, sheet_name="1_All_Duplicates", index=False)
                            df_exact_dups.to_excel(writer, sheet_name="2_Exact_and_Inverted", index=False)
                            df_fuzzy_dups.to_excel(writer, sheet_name="3_Fuzzy_Typo_Review", index=False)

                        st.download_button(
                            label="📥 EXPORT DUPLICATE AUDIT REPORT (.XLSX)",
                            data=dup_output.getvalue(),
                            file_name="PDBBM_Duplicate_Audit_Report.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            use_container_width=True
                        )

# ==============================================================================
# TAB 3: MATCHING LOGIC & GUIDE
# ==============================================================================
elif active_tab == "📡 SYSTEM PROTOCOL":
    with st.container(border=True):
        st.markdown("""
        ### 📡 CYBER-MATCH PROTOCOL // ACCURACY ARCHITECTURE & PRIVACY
        * **📄 MULTI-FORMAT OCR & PDF PARSER:** Supports **Excel (`.xlsx`, `.xls`), CSV, PDF (digital & scanned), and Images (`.jpg`, `.jpeg`, `.png`, `.webp`)**.
        * **🧬 SMART DUPLICATE CLUSTERING:** Groups duplicate entries into numbered clusters (`DUP-001`, `DUP-002`) across Exact Matches (100%), Inverted/Core Names (95%), and Fuzzy Typos, with direct `.XLSX` audit export.
        * **🤖 AUTO-PILOT INITIATIVE:** Automatically skips row-number columns (`NO.`), detects `HOHID`, `TFDCC ID`, or `AppSheet ID`, and identifies `Name of Beneficiaries` or split name columns without manual setup.
        * **🔒 ZERO-RETENTION DATA PRIVACY:** All files are processed strictly in volatile browser session RAM. Nothing is saved to disk, cloud storage, or history—closing or refreshing the page permanently erases all uploaded data.
        """)
