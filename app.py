import base64
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
import streamlit as st

TST = timezone(timedelta(hours=8))
MARKS_PATH = Path("data/user_marks.json")

st.set_page_config(page_title="疫情紅藍雷達", layout="wide")
st.title("疫情紅藍雷達（MVP）")


def _gh_config():
    try:
        token = st.secrets.get("GITHUB_TOKEN", "").strip()
        repo = st.secrets.get("GITHUB_REPO", "").strip()
        branch = st.secrets.get("GITHUB_BRANCH", "main").strip()
        if token and repo:
            return token, repo, branch
    except Exception:
        pass
    return "", "", "main"


def load_marks() -> tuple[dict, str | None]:
    """回傳 (marks_dict, github_sha)"""
    token, repo, branch = _gh_config()
    if token and repo:
        url = f"https://api.github.com/repos/{repo}/contents/data/user_marks.json?ref={branch}"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                payload = r.json()
                content = base64.b64decode(payload["content"]).decode("utf-8")
                return json.loads(content), payload.get("sha")
            if r.status_code == 404:
                return {}, None
        except Exception:
            pass

    if MARKS_PATH.exists():
        try:
            return json.loads(MARKS_PATH.read_text(encoding="utf-8")), None
        except Exception:
            return {}, None
    return {}, None


def save_marks(marks: dict, gh_sha: str | None = None) -> tuple[bool, str | None, str]:
    """優先寫回 GitHub，未設定則寫回本機 data/user_marks.json"""
    MARKS_PATH.parent.mkdir(exist_ok=True)
    text = json.dumps(marks, ensure_ascii=False, indent=2)
    MARKS_PATH.write_text(text, encoding="utf-8")

    token, repo, branch = _gh_config()
    if not (token and repo):
        return True, None, "已暫存（未設定 GitHub Token，重新部署可能重置）"

    url = f"https://api.github.com/repos/{repo}/contents/data/user_marks.json"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    body = {
        "message": f"Update user marks ({datetime.now(TST).strftime('%Y-%m-%d %H:%M TST')})",
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if gh_sha:
        body["sha"] = gh_sha

    try:
        r = requests.put(url, headers=headers, json=body, timeout=15)
        if r.status_code in (200, 201):
            new_sha = r.json().get("content", {}).get("sha")
            return True, new_sha, "已同步儲存至 GitHub"
        return False, gh_sha, f"GitHub 寫入失敗（{r.status_code}）"
    except Exception as e:
        return False, gh_sha, f"GitHub 連線失敗：{e}"


data_path = Path("data/radar_latest.json")
if not data_path.exists():
    st.warning("尚未找到 data/radar_latest.json，請先執行抓取腳本。")
    st.stop()

data = json.loads(data_path.read_text(encoding="utf-8"))

if "user_marks" not in st.session_state:
    loaded, sha = load_marks()
    st.session_state["user_marks"] = loaded
    st.session_state["marks_sha"] = sha

user_marks: dict = st.session_state["user_marks"]

light_meta = {
    "green": ("🟢 綠燈", "完整追蹤與充分檢測支持疫情受控", st.success),
    "yellow": ("🟡 黃燈", "感染源不明、檢測分母缺失、追蹤未完成或待驗證異常訊號", st.warning),
    "orange": ("🟠 橘燈", "確認跨境輸入、非動物暴露次級群聚或可信證據支持病例異常增加", st.warning),
    "red": ("🔴 紅燈", "可信的持續性社區傳播、多代人傳人或跨國本土傳播證據", st.error),
}

overall = data.get("overall_assessment", {})
color_key = overall.get("color", "yellow")
light_label, light_def, banner_fn = light_meta.get(color_key, light_meta["yellow"])

with st.container(border=True):
    st.subheader(f"台灣本島總評估：{light_label}")
    st.caption(f"燈號定義：{light_def}")
    banner_fn(overall.get("headline", "尚無總評估摘要"))
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**🌍 國際疫情外溢／危害簡評**")
        st.write(overall.get("spillover_risk", "—"))
    with c2:
        st.markdown("**🏥 住宿型長照機構感管提醒**")
        st.write(overall.get("facility_action", "—"))

st.info(data.get("rules_banner", ""))
token_ok, _, _ = _gh_config()
sync_mode = "☁️ GitHub 永久同步中" if token_ok else "💾 本機暫存模式（設 Secrets 可永久跨裝置）"
st.caption(f"最後更新：{data.get('updated_at', '未知')}｜標記模式：{sync_mode}")

fetch_errors = data.get("fetch_errors", [])
if fetch_errors:
    with st.expander(f"抓取提醒（{len(fetch_errors)} 筆）"):
        for err in fetch_errors:
            st.write(err)

items_all = data.get("items", [])
regions = sorted({item.get("region", "OTHER") for item in items_all})
source_types = ["official", "news"]
card_lights = ["red", "yellow", "green"]

selected_region = st.sidebar.multiselect("地區篩選", regions, default=regions)
source_filter = st.sidebar.multiselect(
    "來源類型",
    source_types,
    default=source_types,
    format_func=lambda x: "🏛️ 官方公告" if x == "official" else "📰 媒體新聞",
)
light_filter = st.sidebar.multiselect(
    "單卡燈號篩選",
    card_lights,
    default=card_lights,
    format_func=lambda x: {"red": "🔴 紅燈", "yellow": "🟡 黃燈", "green": "🟢 綠燈"}.get(x, x),
)
read_filter = st.sidebar.radio(
    "閱讀狀態篩選",
    ["all", "unread", "read", "with_note"],
    format_func=lambda x: {
        "all": "全部顯示",
        "unread": "只看未讀",
        "read": "只看已讀",
        "with_note": "只看有備註",
    }.get(x, x),
)

items = []
read_count = 0
note_count = 0
for x in items_all:
    cid = x.get("id", x.get("title", ""))
    mark = user_marks.get(cid, {})
    is_read = bool(mark.get("read", False))
    note_txt = str(mark.get("note", "")).strip()
    if is_read:
        read_count += 1
    if note_txt:
        note_count += 1

    if x.get("region") not in selected_region:
        continue
    if x.get("source_type", "official") not in source_filter:
        continue
    if x.get("card_light", "yellow") not in light_filter:
        continue
    if read_filter == "unread" and is_read:
        continue
    if read_filter == "read" and not is_read:
        continue
    if read_filter == "with_note" and not note_txt:
        continue
    items.append(x)

st.caption(f"顯示 {len(items)} / {len(items_all)} 筆（已讀 {read_count}｜有備註 {note_count}）")

if not items:
    st.write("目前沒有符合條件的項目。")

card_badge = {
    "red": "🔴 紅燈",
    "yellow": "🟡 黃燈",
    "green": "🟢 綠燈",
}

for item in items:
    cid = item.get("id", item.get("title", ""))
    mark = user_marks.get(cid, {})
    is_read = bool(mark.get("read", False))
    saved_note = str(mark.get("note", ""))

    source_type = item.get("source_type", "official")
    badge = "🏛️ 官方" if source_type == "official" else "📰 新聞"
    c_light = item.get("card_light", "yellow")
    c_label = card_badge.get(c_light, "🟡 黃燈")
    c_reason = item.get("light_reason", "")
    lang = item.get("lang", "auto")
    published = item.get("published") or "未標示"
    read_tag = "✅ 已讀" if is_read else "🆕 未讀"

    with st.container(border=True):
        h_col, chk_col = st.columns([5, 1])
        with h_col:
            st.subheader(f"{read_tag}｜{c_label}｜{badge} [{item.get('region')}] {item.get('title')}")
        with chk_col:
            new_read = st.checkbox("已讀", value=is_read, key=f"read_{cid}")
            if new_read != is_read:
                user_marks[cid] = {
                    "read": new_read,
                    "note": saved_note,
                    "updated_at": datetime.now(TST).strftime("%Y-%m-%d %H:%M TST"),
                }
                ok, new_sha, msg = save_marks(user_marks, st.session_state.get("marks_sha"))
                st.session_state["marks_sha"] = new_sha
                st.toast(msg, icon="✅" if ok else "⚠️")
                st.rerun()

        reason_part = f"｜判定：{c_reason}" if c_reason else ""
        st.caption(
            f"來源時間：{published}｜類型：{source_type}｜語系：{lang}｜"
            f"獨立來源數：{item.get('independent_sources', 1)}｜"
            f"更新頻率：{item.get('cadence', 'unknown')}{reason_part}"
        )
        col1, col2 = st.columns(2)
        with col1:
            st.markdown("**🔴 紅隊（可能低估的訊號）**")
            st.write(item.get("red_team", ""))
        with col2:
            st.markdown("**🔵 藍隊（替代解釋／降噪）**")
            st.write(item.get("blue_team", ""))

        with st.expander(f"📝 個人備註（{'已填寫' if saved_note.strip() else '空白'}）", expanded=bool(saved_note.strip())):
            note_input = st.text_area(
                "留下記憶點（例如：已通知感控小組、需追蹤下週週報、與院內個案無關）",
                value=saved_note,
                key=f"note_{cid}",
                height=80,
                label_visibility="collapsed",
            )
            if st.button("儲存備註", key=f"save_note_{cid}"):
                user_marks[cid] = {
                    "read": bool(user_marks.get(cid, {}).get("read", False)),
                    "note": note_input.strip(),
                    "updated_at": datetime.now(TST).strftime("%Y-%m-%d %H:%M TST"),
                }
                ok, new_sha, msg = save_marks(user_marks, st.session_state.get("marks_sha"))
                st.session_state["marks_sha"] = new_sha
                st.toast(msg, icon="💾" if ok else "⚠️")
                st.rerun()

        if item.get("url"):
            st.link_button("查看來源", item["url"])
