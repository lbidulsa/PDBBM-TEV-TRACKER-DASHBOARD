import os
import datetime
import re
import io
import requests
from PIL import Image
import pandas as pd
import plotly.express as px
import streamlit as st

# ---------------------------------------------------------
# 1. PAGE CONFIGURATION & SECURITY STYLING
# ---------------------------------------------------------
st.set_page_config(
    page_title="PDBBM TEV Executive Tracker",
    page_icon="✈️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ---------------------------------------------------------
# 2. GOOGLE SHEETS LIVE SYNC CONFIGURATION
# ---------------------------------------------------------
PUBLISHED_CSV_URL = st.secrets.get(
    "PUBLISHED_CSV_URL",
    "https://docs.google.com/spreadsheets/d/e/2PACX-1vTuXeMfsAR6xhb8rZXb_k-NJcERcbE7om2O7isdpHI_VpD6EdnJyT5kK6wFHjK0z7zMugyztwW4l-J-/pub?gid=656688492&single=true&output=csv"
)
APPSHEET_APP_NAME = "PDBBM-RPMODocumentTracker-270708318"
APPSHEET_TABLE_NAME = "TEV"

# Fast 10-second Live Cache Refresh
@st.cache_data(ttl=10, max_entries=5)
def load_tev_data():
    try:
        df = pd.read_csv(PUBLISHED_CSV_URL)
        df.columns = [str(col).strip() for col in df.columns]

        df = df.dropna(how='all')

        drn_c = df.columns[0]
        df = df[
            df[drn_c].notna()
            & (df[drn_c].astype(str).str.strip() != '')
            & (df[drn_c].astype(str).str.strip().str.upper() != 'NAN')
        ]

        date_c = None
        for c in df.columns:
            if any(k in c.lower() for k in ['date', 'time', 'received', 'created']):
                date_c = c
                break
        if not date_c and len(df.columns) > 1:
            date_c = df.columns[1]

        if date_c:
            df['parsed_date'] = pd.to_datetime(df[date_c], errors='coerce')
            df = (
                df.sort_values(by='parsed_date', ascending=False, na_position='last')
                .drop(columns=['parsed_date'])
            )
        else:
            df = df.iloc[::-1]

        return df.reset_index(drop=True)
    except Exception as e:
        st.error(f"Error connecting to Google Sheets: {e}")
        return pd.DataFrame()

def format_appsheet_file_url(val):
    if pd.isna(val) or not str(val).strip() or str(val).lower() == 'nan':
        return None
    val_str = str(val).strip()

    if val_str.startswith("http://") or val_str.startswith("https://"):
        return val_str

    drive_match = re.search(r'(?:id=|\/d\/)([a-zA-Z0-9_-]+)', val_str)
    if drive_match:
        file_id = drive_match.group(1)
        return f"https://drive.google.com/uc?export=view&id={file_id}"

    encoded_table = APPSHEET_TABLE_NAME.replace(" ", "%20")
    encoded_path = val_str.replace(" ", "%20").replace("/", "%2F")
    return (
        f"https://www.appsheet.com/template/gettablefileurl"
        f"?appName={APPSHEET_APP_NAME}&tableName={encoded_table}&fileName={encoded_path}"
    )

# Tight Physical Crop Function
@st.cache_data(ttl=1800, max_entries=20)
def get_clean_boxed_crop(img_url):
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        resp = requests.get(img_url, headers=headers, timeout=5)
        if resp.status_code != 200:
            return None

        img = Image.open(io.BytesIO(resp.content)).convert("RGB")
        width, height = img.size

        crop_area = (0, 0, int(width * 0.52), int(height * 0.80))
        cropped_img = img.crop(crop_area)

        cropped_img.thumbnail((1000, 1000))

        return cropped_img
    except Exception:
        return None

def clean_val(val, default="---"):
    if pd.isna(val) or str(val).strip().lower() == 'nan' or not str(val).strip():
        return default
    return str(val).strip()

def is_pure_date_or_time(text_val):
    """Returns True if the cell contains only a date/time/timestamp (not text remarks)."""
    s = str(text_val).strip()
    if not s:
        return True
    if re.fullmatch(r'[\d\s/\-:APMapm.]+', s):
        return True
    if re.fullmatch(r'[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}(\s+\d{1,2}:\d{2}(:\d{2})?\s*(AM|PM)?)?', s, re.IGNORECASE):
        return True
    parsed = pd.to_datetime(s, errors='coerce')
    if pd.notna(parsed) and not re.search(r'[A-Za-z]', s):
        return True
    return False

def get_text_remark(val):
    """Returns the cell value only if it contains actual text remarks (not a date-only value)."""
    if pd.isna(val):
        return ""
    s = str(val).strip()
    if not s or s.lower() == 'nan' or s == '---':
        return ""
    if is_pure_date_or_time(s):
        return ""
    return s

def find_dept_remark_col(columns, dept_keyword):
    """Finds the Remarks column for a specific department (excluding Date Reviewed columns)."""
    dept_low = dept_keyword.lower()
    for c in columns:
        c_low = str(c).strip().lower()
        if 'date' in c_low:
            continue
        if dept_low in c_low and any(k in c_low for k in ['remark', 'note', 'comment', 'update']):
            return c
    for c in columns:
        c_low = str(c).strip().lower()
        if 'date' in c_low:
            continue
        if c_low == dept_low:
            return c
    return None

def get_all_remark_like_columns(columns):
    """Finds all remark/note/comment/update/dept columns (excluding Date Reviewed columns)."""
    cols = []
    keywords = ['remark', 'note', 'comment', 'update', 'finance', 'accounting', 'budget', 'cash', 'treasury']
    for c in columns:
        c_low = str(c).strip().lower()
        if 'date' in c_low:
            continue
        if any(k in c_low for k in keywords):
            cols.append(c)
    return cols

def extract_text_remarks_for_row(row, df_columns, dept_rem_map):
    """Collects non-empty text remarks across remark/dept columns and any other text update columns."""
    items = []
    seen_cols = set()

    for _, col in dept_rem_map:
        if col and col not in seen_cols:
            seen_cols.add(col)
            txt = get_text_remark(row.get(col))
            if txt:
                items.append((col, txt))

    for col in get_all_remark_like_columns(df_columns):
        if col not in seen_cols:
            seen_cols.add(col)
            txt = get_text_remark(row.get(col))
            if txt:
                items.append((col, txt))

    # Fallback: if still empty, check remaining non-basic, non-file columns for status/update text
    basic_and_file_cols = set(df_columns[:6])
    for col in df_columns:
        if col in seen_cols or col in basic_and_file_cols:
            continue
        if 'date' in str(col).lower():
            continue
        txt = get_text_remark(row.get(col))
        if txt and not any(ext in txt.lower() for ext in ['.jpg', '.jpeg', '.png', '.pdf', 'http://', 'https://', 'drive.google']):
            items.append((col, txt))

    return items

def refresh_tev_data():
    st.cache_data.clear()
    st.toast("⚡ Refreshed latest TEV records!", icon="🔄")

df_tev = load_tev_data()

# ---------------------------------------------------------
# 3. HIGH-CONTRAST NEON CYBERPUNK THEME + SECURITY CSS
# ---------------------------------------------------------
st.markdown("""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;900&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', sans-serif;
    }

    /* Keep Streamlit Header & Toolbar visible for Sidebar Toggle (<<) and 3-Dots Theme Menu (⋮) */
    header[data-testid="stHeader"] {
        background: transparent !important;
    }

    /* Hide Deploy Button, Manage App Button, Toolbar Actions, Footer, Cloud Badge & Status Embed */
    .stAppDeployButton,
    button[data-testid="manage-app-button"],
    [data-testid="manage-app-button"],
    [data-testid="stToolbarActions"],
    [data-testid="stActionButtonIcon"],
    footer,
    [data-testid="stStatusWidget"],
    .viewerBadge_container__1QSob,
    .viewerBadge_link__1S137,
    .viewerBadge_text__1JaDK,
    div[class^="viewerBadge_"],
    div[class^="_profileContainer_"],
    div[class^="_terminalButton_"],
    div[class*="_terminalButton_"],
    iframe[title="Streamlit Cloud Status"],
    script[src*="streamlitstatus.com"],
    a[href*="streamlit.io/cloud"] {
        visibility: hidden !important;
        display: none !important;
        opacity: 0 !important;
        pointer-events: none !important;
    }

    /* Ensure Sidebar Collapse/Expand Button (<< / >) and 3-Dots MainMenu Stay Visible */
    [data-testid="stSidebarCollapseButton"],
    [data-testid="collapsedControl"],
    #MainMenu {
        visibility: visible !important;
        display: flex !important;
        opacity: 1 !important;
        pointer-events: auto !important;
    }

    .header-card {
        background: linear-gradient(135deg, #0F172A 0%, #1E1035 100%);
        border: 2px solid #00F5FF;
        border-radius: 14px;
        padding: 22px 28px;
        margin-bottom: 22px;
        box-shadow: 0 0 20px rgba(0, 245, 255, 0.3);
    }
    .header-title { font-size: 30px; font-weight: 900; color: #00F5FF; text-shadow: 0 0 10px rgba(0, 245, 255, 0.6); }
    .header-sub { font-size: 15px; color: #E2E8F0; font-weight: 500; }

    .metric-card {
        background: #0F172A;
        border: 2px solid #1E293B;
        border-radius: 12px;
        padding: 18px;
        text-align: center;
        box-shadow: 0 4px 15px rgba(0,0,0,0.5);
        transition: all 0.2s cubic-bezier(0.25, 0.8, 0.25, 1) !important;
    }
    .metric-card:hover {
        transform: translateY(-5px) scale(1.02) !important;
        border-color: #39FF14 !important;
        box-shadow: 0 0 25px rgba(57, 255, 20, 0.6), 0 0 35px rgba(0, 245, 255, 0.4) !important;
    }
    .metric-value {
        font-size: 28px;
        font-weight: 900;
        color: #00F5FF;
        margin-top: 5px;
        text-shadow: 0 0 12px rgba(0, 245, 255, 0.5);
    }
    .metric-label { font-size: 13px; font-weight: 700; color: #94A3B8; text-transform: uppercase; letter-spacing: 1px; }

    div.stButton > button, div.stDownloadButton > button {
        background: linear-gradient(135deg, #FF007F 0%, #7928CA 100%) !important;
        color: #FFFFFF !important;
        font-weight: 800 !important;
        border-radius: 10px !important;
        border: 1px solid #FF007F !important;
        padding: 10px 22px !important;
        transition: all 0.2s cubic-bezier(0.25, 0.8, 0.25, 1) !important;
        box-shadow: 0 0 15px rgba(255, 0, 127, 0.4) !important;
    }
    div.stButton > button:hover, div.stDownloadButton > button:hover {
        background: linear-gradient(135deg, #00F5FF 0%, #0070F3 100%) !important;
        color: #000000 !important;
        border-color: #00F5FF !important;
        box-shadow: 0 0 25px rgba(0, 245, 255, 0.9), 0 0 35px rgba(57, 255, 20, 0.6) !important;
        transform: translateY(-3px) scale(1.03) !important;
    }

    .stExpander {
        background-color: #0F172A !important;
        border: 1px solid #1E293B !important;
        border-radius: 12px !important;
        transition: all 0.2s ease !important;
    }
    .stExpander:hover {
        border-color: #FF007F !important;
        box-shadow: 0 0 20px rgba(255, 0, 127, 0.4) !important;
    }

    .remark-text-box {
        background: rgba(15, 23, 42, 0.92);
        border-left: 4px solid #00F5FF;
        border-radius: 8px;
        padding: 10px 14px;
        margin-top: 8px;
        color: #F8FAFC;
        font-size: 13px;
    }

    section[data-testid="stSidebar"] {
        border-right: 1px solid #1E293B;
    }
    </style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 4. SIDEBAR NAVIGATION WITH LOGO & REFRESH BUTTON
# ---------------------------------------------------------
logo_path = "logo.png"
if os.path.exists(logo_path):
    st.sidebar.image(logo_path, use_container_width=True)
elif os.path.exists("Peace and Dev LOGO.jpg"):
    st.sidebar.image("Peace and Dev LOGO.jpg", use_container_width=True)

st.sidebar.markdown("### ✈️ PDBBM TEV Portal")
st.sidebar.caption("AppSheet Live Synchronization")
st.sidebar.markdown("---")

# Force Cache Clear Button
st.sidebar.button("🔄 Sync / Refresh Data", use_container_width=True, on_click=refresh_tev_data)

st.sidebar.markdown("---")
st.sidebar.markdown("#### 🎯 Quick Program Filter")

program_col = next(
    (c for c in df_tev.columns if any(k in c.lower() for k in ['program', 'office', 'unit'])),
    None
)
selected_program = "All Programs"

if not df_tev.empty and program_col:
    prog_list = ["All Programs"] + sorted([
        str(p) for p in df_tev[program_col].dropna().unique()
        if str(p).strip() != "" and str(p).lower() != 'nan'
    ])
    selected_program = st.sidebar.selectbox("Select Program / Office:", prog_list)

st.sidebar.markdown("---")
st.sidebar.markdown(
    """
    <div style="text-align: center; font-size: 0.85em; color: #E0E6ED;">
        💻 <b>System Architect</b><br>
        Developed by <br><b style="color:#00F5FF;">LOUIE B. IDULSA - PDBBM ITO I</b><br>
        <i>DSWD FO X • 2026</i>
    </div>
    """,
    unsafe_allow_html=True
)

# ---------------------------------------------------------
# 5. MAIN HEADER & DASHBOARD
# ---------------------------------------------------------
st.markdown("""
    <div class="header-card">
        <div class="header-title">✈️ PDBBM TEV Executive Tracker</div>
        <div class="header-sub">Live Executive Dashboard • Latest Dates Priority</div>
    </div>
""", unsafe_allow_html=True)

if not df_tev.empty:
    with st.expander("🛠️ Detected Sheet Column Headers (Check if needed)", expanded=False):
        st.write(list(df_tev.columns))

    if selected_program != "All Programs" and program_col:
        df_filtered = df_tev[df_tev[program_col].astype(str) == selected_program].copy()
    else:
        df_filtered = df_tev.copy()

    drn_col = df_tev.columns[0]
    name_col = df_tev.columns[3] if len(df_tev.columns) > 3 else df_tev.columns[1]

    overall_status_col = next((c for c in df_tev.columns if 'status' in c.lower() or 'state' in c.lower()), None)

    attach_count = sum(
        1 for _, r in df_filtered.iterrows()
        if any(ext in str(v).lower() for v in r.values for ext in ['.jpg', '.png', '.pdf', 'tev_images', 'documents_files'])
    )
    acct_count = sum(
        1 for _, r in df_filtered.iterrows()
        if 'acct' in str(r.values).lower() or 'accounting' in str(r.values).lower()
    )
    fin_count = sum(1 for _, r in df_filtered.iterrows() if 'finance' in str(r.values).lower())

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.markdown(f"""
            <div class="metric-card">
                <div class="metric-label">Valid TEV Vouchers</div>
                <div class="metric-value">{len(df_filtered):,}</div>
            </div>
        """, unsafe_allow_html=True)
    with m2:
        st.markdown(f"""
            <div class="metric-card">
                <div class="metric-label">With Attachments</div>
                <div class="metric-value" style="color:#00F5FF;">{attach_count:,}</div>
            </div>
        """, unsafe_allow_html=True)
    with m3:
        st.markdown(f"""
            <div class="metric-card">
                <div class="metric-label">For Accounting</div>
                <div class="metric-value" style="color:#FFE600;">{acct_count:,}</div>
            </div>
        """, unsafe_allow_html=True)
    with m4:
        st.markdown(f"""
            <div class="metric-card">
                <div class="metric-label">Finance Tracked</div>
                <div class="metric-value" style="color:#39FF14;">{fin_count:,}</div>
            </div>
        """, unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    search_query = st.text_input("🔍 Quick Search (DRN #, Claimant / Et. Al, Station, Remarks, Updates, etc.):", "")

    if search_query:
        search_mask = df_filtered.astype(str).apply(
            lambda row: row.str.contains(search_query, case=False, na=False).any(),
            axis=1
        )
        df_searched = df_filtered[search_mask]
    else:
        df_searched = df_filtered

    st.markdown("---")

    st.subheader(f"📋 TEV Claim Records ({len(df_searched)}) — Latest Dates First")

    budget_rem_col = find_dept_remark_col(df_tev.columns, 'budget')
    acct_rem_col = find_dept_remark_col(df_tev.columns, 'accounting')
    cash_rem_col = find_dept_remark_col(df_tev.columns, 'cash')
    fin_rem_col = find_dept_remark_col(df_tev.columns, 'finance')

    dept_rem_map = [
        ("Finance", fin_rem_col),
        ("Accounting", acct_rem_col),
        ("Budget", budget_rem_col),
        ("Cash", cash_rem_col),
    ]

    if df_searched.empty:
        st.info("Walang nahanap na TEV record batay sa iyong hinahanap.")
    else:
        for idx, row in df_searched.iterrows():
            drn_val = clean_val(row.get(drn_col), "N/A")
            name_val = clean_val(row.get(name_col), "N/A")
            row_text_remarks = extract_text_remarks_for_row(row, df_tev.columns, dept_rem_map)

            remarks_badge = f"  |  💬 {len(row_text_remarks)} Remark(s)" if row_text_remarks else ""
            expander_title = f"📄 DRN: {drn_val}  |  Claimant/Et.Al: {name_val}{remarks_badge}"

            with st.expander(expander_title, expanded=False):
                col_info, col_status, col_attach = st.columns([2, 2, 1.5])

                with col_info:
                    st.markdown("##### 📌 Basic Information")
                    for c in df_tev.columns[:6]:
                        col_label = (
                            c if not c.startswith('Unnamed:')
                            else f"Field {c.split(':')[1] if ':' in c else c.split(' ')[1]}"
                        )
                        val_cleaned = clean_val(row[c])
                        st.write(f"**{col_label}:** {val_cleaned}")

                with col_status:
                    st.markdown("##### 🏛️ Department Tracking & Remarks")
                    b_txt = get_text_remark(row.get(budget_rem_col)) or "Pending / Process"
                    a_txt = get_text_remark(row.get(acct_rem_col)) or "Pending / Process"
                    c_txt = get_text_remark(row.get(cash_rem_col)) or "Pending / Process"
                    f_txt = get_text_remark(row.get(fin_rem_col)) or "Pending / Process"

                    st.markdown(f"• **Budget:** `{b_txt}`")
                    st.markdown(f"• **Accounting:** `{a_txt}`")
                    st.markdown(f"• **Cash:** `{c_txt}`")
                    st.markdown(f"• **Finance:** `{f_txt}`")

                    st.markdown("**💬 Remarks / Updates:**")
                    if row_text_remarks:
                        for r_col, r_text in row_text_remarks:
                            st.markdown(
                                f"""
                                <div class="remark-text-box">
                                    <b>{r_col}:</b> {r_text}
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                    else:
                        st.caption("ℹ️ Walang naka-encode nga text remarks sa entry na ito.")

                with col_attach:
                    st.markdown("##### 📎 Et. Al Attachment Verification")

                    found_file = None
                    for cell in row.values:
                        cell_str = str(cell).strip()
                        if cell_str.lower() != 'nan' and any(
                            ext in cell_str.lower()
                            for ext in ['.jpg', '.jpeg', '.png', '.pdf', 'tev_images', 'documents_files', 'tev_files', 'drive.google']
                        ):
                            found_file = cell_str
                            break

                    img_url = format_appsheet_file_url(found_file)

                    if img_url and any(ext in str(found_file).lower() for ext in ['.jpg', '.jpeg', '.png']):
                        clean_crop = get_clean_boxed_crop(img_url)
                        if clean_crop:
                            st.image(clean_crop, caption="Et. Al List Verification (Names & Details Only)", use_container_width=True)
                        else:
                            st.caption("ℹ️ Attachment preview unavailable.")
                    else:
                        st.caption("ℹ️ Walang naka-attach na image preview sa entry na ito.")

    st.markdown("---")

    tab1, tab2 = st.tabs(["📊 Analytics & Charts", "📥 Raw Masterlist Data"])

    with tab1:
        c1, c2 = st.columns(2)
        with c1:
            st.subheader("📊 Status Breakdown")
            if overall_status_col:
                fig1 = px.pie(
                    df_filtered,
                    names=overall_status_col,
                    hole=0.4,
                    color_discrete_sequence=px.colors.qualitative.Dark24
                )
                fig1.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig1, use_container_width=True)

        with c2:
            st.subheader("📋 Top Claims Summary")
            top_records = df_filtered.head(8)
            if name_col:
                fig2 = px.bar(
                    top_records,
                    x=drn_col,
                    y=df_filtered.index[:len(top_records)],
                    color_discrete_sequence=['#00F5FF']
                )
                fig2.update_layout(
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    yaxis_title="Record Index"
                )
                st.plotly_chart(fig2, use_container_width=True)

    with tab2:
        st.subheader("📋 Complete Table Data")
        st.dataframe(df_filtered, use_container_width=True)

        csv_data = df_filtered.to_csv(index=False).encode('utf-8')
        st.download_button(
            label="📄 Export CSV Report",
            data=csv_data,
            file_name=f"TEV_Report_{datetime.date.today().strftime('%Y%m%d')}.csv",
            mime="text/csv"
        )

else:
    st.warning("⚠️ Waiting for data from Google Sheets link...")

st.markdown("---")
st.markdown(
    """
    <div style="text-align: center; font-size: 0.85em; color: #E0E6ED; padding-bottom: 20px;">
        ✈️ <b>PDBBM TEV Executive Tracker</b> | Real-time AppSheet Integration<br>
        Developed by <b>LOUIE B. IDULSA - PDBBM ITO I</b> • DSWD Field Office X
    </div>
    """,
    unsafe_allow_html=True
)
