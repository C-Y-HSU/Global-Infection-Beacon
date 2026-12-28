import json
import os
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from google import genai

TST = timezone(timedelta(hours=8))
RULES_BANNER = "同一個來源轉載一百次，只算一項證據。沒查到的消息，不等於沒發生。官方零新增，也不等於零感染。"
MODEL_NAME = "gemini-3.5-flash-lite"
HISTORY_RETENTION_DAYS = 30


def normalize_card_light(val: str) -> str:
    v = (val or "").strip().lower()
    if v in ("red", "yellow", "green"):
        return v
    return "yellow"


def prune_history(history_map: dict, now_dt: datetime, days: int = HISTORY_RETENTION_DAYS) -> dict:
    cutoff = now_dt - timedelta(days=days)
    kept = {}
    for cid, entry in history_map.items():
        last_str = str(entry.get("last_seen", "")).replace(" TST", "").strip()
        try:
            last_dt = datetime.strptime(last_str, "%Y-%m-%d %H:%M").replace(tzinfo=TST)
            if last_dt >= cutoff:
                kept[cid] = entry
        except Exception:
            kept[cid] = entry
    return kept


def analyze_item(client: genai.Client, item: dict) -> dict:
    prompt = f"""你是公共衛生與感染管制情報分析系統，請對以下單一去重後的事件進行「紅藍對抗」評估與單卡燈號分級，並嚴格只輸出 JSON 物件（不要加 markdown 標記）。

規則：
1. 同一個來源轉載一百次，只算一項證據（目前獨立來源數：{item.get('independent_sources', 1)}）。
2. 沒查到的消息，不等於沒發生。
3. 官方零新增，也不等於零感染。
4. 不可編造原文未提及的病例數或地點。

單卡燈號分級（代表該則資訊的關注與處置急迫度）：
- red：高危病原（如 MERS、伊波拉、麻疹、百日咳、新興呼吸道威脅）、明確群聚/機構感染、跨區擴散訊號，或重要致醫界通函。
- yellow：季節性升溫、境外動態尚無本土擴散、擴大採檢/清消、或資訊待確認（單一媒體報導原則上最高 yellow，除非高危病原或致醫界通函）。
- green：例行週報/背景統計無異常、已受控說明、或低急迫衛教/政策資訊。

事件資料：
- 類型：{"官方公告" if item.get("source_type") == "official" else "媒體新聞"}
- 地區：{item.get('region')}
- 來源：{", ".join(item.get('sources', []))}
- 發布時間：{item.get('published') or '未標示'}
- 標題：{item.get('title')}
- 摘要：{item.get('summary')}

請輸出以下 JSON 格式（繁體中文）：
{{
  "card_light": "green|yellow|red",
  "light_reason": "15-30字說明給此燈號的理由",
  "red_team": "官方可能低估的訊號（如漏診、通報延遲、檢測不足、不明原因群聚、跨區風險），50-100字。",
  "blue_team": "替代解釋或降噪說明（如季節性背景值、例行週報、舊聞、翻譯誤差、單一來源），50-100字。"
}}
"""
    for attempt in range(2):
        try:
            resp = client.models.generate_content(model=MODEL_NAME, contents=prompt)
            text = (resp.text or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = json.loads(text)
            parsed["card_light"] = normalize_card_light(parsed.get("card_light", "yellow"))
            return parsed
        except Exception as e:
            if "429" in str(e) and attempt == 0:
                print("觸發 429 限速，等待 60 秒後重試...")
                time.sleep(60)
                continue
            raise


def summarize_taiwan_light(client: genai.Client, items: list[dict]) -> dict:
    compact = [
        {
            "type": x.get("source_type"),
            "region": x.get("region"),
            "light": x.get("card_light", "yellow"),
            "published": x.get("published", ""),
            "title": x.get("title"),
            "red": x.get("red_team", "")[:80],
            "blue": x.get("blue_team", "")[:80],
        }
        for x in items[:20]
    ]
    prompt = f"""你是感染管制與流行病學總評估幕僚。請根據以下今日情報清單，嚴格只輸出 JSON（不要 markdown）：

燈號定義（形容台灣本島疫情狀況）：
- green（綠燈）：完整追蹤與充分檢測支持疫情受控。
- yellow（黃燈）：感染源不明、檢測分母缺失、追蹤未完成，或待驗證異常訊號。
- orange（橘燈）：確認跨境輸入、非動物暴露次級群聚，或可信證據支持病例異常增加。
- red（紅燈）：可信的持續性社區傳播、多代人傳人或跨國本土傳播證據。

情報清單：
{json.dumps(compact, ensure_ascii=False)}

請輸出：
{{
  "color": "green|yellow|orange|red",
  "headline": "一句話總結台灣本島燈號理由（繁體中文）",
  "spillover_risk": "國際疫情影響台灣的可能性與危害程度簡評（含低/中/高分級與理由）",
  "facility_action": "對住宿型長照機構的 1-2 句感管提醒"
}}
"""
    try:
        resp = client.models.generate_content(model=MODEL_NAME, contents=prompt)
        text = (resp.text or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        parsed = json.loads(text)
        if parsed.get("color") not in ("green", "yellow", "orange", "red"):
            parsed["color"] = "yellow"
        return parsed
    except Exception as e:
        return {
            "color": "yellow",
            "headline": f"總燈號評估暫時無法產生（{e}），預設為待驗證黃燈。",
            "spillover_risk": "請依最新 WHO DONs 與 TW CDC 公告人工判定。",
            "facility_action": "維持住民症狀日誌、發燒/呼吸道群聚警戒與探視分流。",
        }


def main():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("找不到環境變數 GEMINI_API_KEY")

    raw_path = Path("data/raw_candidates.json")
    if not raw_path.exists():
        raise FileNotFoundError("找不到 data/raw_candidates.json")

    raw_data = json.loads(raw_path.read_text(encoding="utf-8"))
    now_dt = datetime.now(TST)
    now_str = now_dt.strftime("%Y-%m-%d %H:%M TST")

    latest_path = Path("data/radar_latest.json")
    prev_map = {}
    if latest_path.exists():
        prev = json.loads(latest_path.read_text(encoding="utf-8"))
        prev_map = {x["id"]: x for x in prev.get("items", []) if "id" in x}

    history_path = Path("data/seen_history.json")
    history_map = {}
    if history_path.exists():
        hist_data = json.loads(history_path.read_text(encoding="utf-8"))
        history_map = hist_data.get("entries", {})

    client = genai.Client(api_key=api_key)
    output_items = []
    api_calls = 0

    for cand in raw_data.get("candidates", []):
        cid = cand["id"]
        prev_item = prev_map.get(cid)
        hist_entry = history_map.get(cid)
        cand_pub = cand.get("published", "")

        prev_failed = bool(prev_item and str(prev_item.get("red_team", "")).startswith("AI 分析失敗"))
        missing_light = bool(prev_item and "card_light" not in prev_item)

        if hist_entry is None:
            seen_status = "new"
            first_seen = now_str
            seen_count = 1
        else:
            first_seen = hist_entry.get("first_seen", now_str)
            seen_count = int(hist_entry.get("seen_count", 1)) + 1
            title_changed = hist_entry.get("title") != cand.get("title")
            sources_grew = cand.get("independent_sources", 1) > int(hist_entry.get("max_sources", 1))
            seen_status = "updated" if (title_changed or sources_grew) else "seen"

        if (
            prev_item
            and not prev_failed
            and not missing_light
            and prev_item.get("independent_sources") == cand.get("independent_sources")
        ):
            reused = dict(prev_item)
            reused["published"] = cand_pub or reused.get("published", "")
            reused["is_new_evidence"] = seen_status in ("new", "updated")
            reused["seen_status"] = seen_status
            reused["first_seen"] = first_seen
            reused["last_seen"] = now_str
            reused["seen_count"] = seen_count
            reused["source_type"] = cand.get("source_type", reused.get("source_type", "official"))
            reused["lang"] = cand.get("lang", reused.get("lang", "auto"))
            output_items.append(reused)
        else:
            if api_calls > 0:
                time.sleep(5)
            api_calls += 1

            try:
                rb = analyze_item(client, cand)
                red_text = rb.get("red_team", "")
                blue_text = rb.get("blue_team", "")
                card_light = normalize_card_light(rb.get("card_light", "yellow"))
                light_reason = rb.get("light_reason", "")
            except Exception as e:
                red_text = f"AI 分析失敗：{e}"
                blue_text = "請點擊來源連結人工複核。"
                card_light = "yellow"
                light_reason = "分析失敗，暫列待複核"

            output_items.append({
                "id": cid,
                "region": cand["region"],
                "title": cand["title"],
                "published": cand_pub,
                "source_type": cand.get("source_type", "official"),
                "lang": cand.get("lang", "auto"),
                "independent_sources": cand.get("independent_sources", 1),
                "cadence": cand.get("cadence", "irregular"),
                "is_new_evidence": seen_status in ("new", "updated"),
                "seen_status": seen_status,
                "first_seen": first_seen,
                "last_seen": now_str,
                "seen_count": seen_count,
                "card_light": card_light,
                "light_reason": light_reason,
                "red_team": red_text,
                "blue_team": blue_text,
                "url": cand["url"],
            })

        history_map[cid] = {
            "first_seen": first_seen,
            "last_seen": now_str,
            "seen_count": seen_count,
            "title": cand.get("title", ""),
            "url": cand.get("url", ""),
            "published": cand_pub or (hist_entry or {}).get("published", ""),
            "max_sources": max(
                int((hist_entry or {}).get("max_sources", 1)),
                int(cand.get("independent_sources", 1)),
            ),
        }

    history_map = prune_history(history_map, now_dt, days=HISTORY_RETENTION_DAYS)

    if api_calls > 0:
        time.sleep(5)
    overall = summarize_taiwan_light(client, output_items)

    result = {
        "updated_at": now_str,
        "rules_banner": RULES_BANNER,
        "overall_assessment": overall,
        "fetch_errors": raw_data.get("errors", []),
        "items": output_items,
    }
    latest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    history_path.write_text(
        json.dumps(
            {
                "updated_at": now_str,
                "retention_days": HISTORY_RETENTION_DAYS,
                "entries": history_map,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"完成紅藍對抗：共 {len(output_items)} 筆（本次呼叫 AI {api_calls + 1} 次，"
        f"燈號：{overall.get('color')}，歷史保留：{len(history_map)} 筆）"
    )


if __name__ == "__main__":
    main()
