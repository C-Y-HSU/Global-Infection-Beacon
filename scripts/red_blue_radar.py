import json
import os
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from google import genai

TST = timezone(timedelta(hours=8))
RULES_BANNER = "同一個來源轉載一百次，只算一項證據。沒查到的消息，不等於沒發生。官方零新增，也不等於零感染。"
MODEL_NAME = "gemini-3.5-flash-lite"


def analyze_item(client: genai.Client, item: dict) -> dict:
    prompt = f"""你是公共衛生情報分析系統，請對以下單一去重後的事件進行「紅藍對抗」評估，並嚴格只輸出 JSON 物件（不要加 markdown 標記）。

規則：
1. 同一個來源轉載一百次，只算一項證據（目前獨立來源數：{item.get('independent_sources', 1)}）。
2. 沒查到的消息，不等於沒發生。
3. 官方零新增，也不等於零感染。
4. 不可編造原文未提及的病例數或地點。

事件資料：
- 類型：{"官方公告" if item.get("source_type") == "official" else "媒體新聞"}
- 地區：{item.get('region')}
- 來源：{", ".join(item.get('sources', []))}
- 標題：{item.get('title')}
- 摘要：{item.get('summary')}

請輸出以下 JSON 格式（繁體中文）：
{{
  "red_team": "官方可能低估的訊號（如漏診、通報延遲、檢測不足、不明原因群聚、跨區風險），50-100字。",
  "blue_team": "替代解釋或降噪說明（如季節性背景值、例行週報、舊聞、翻譯誤差、單一來源），50-100字。"
}}
"""
    last_err = None
    for attempt in range(2):
        try:
            resp = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
            )
            text = (resp.text or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            return json.loads(text)
        except Exception as e:
            last_err = e
            if "429" in str(e) and attempt == 0:
                print("觸發 429 限速，等待 60 秒後重試...")
                time.sleep(60)
                continue
            raise last_err


def main():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("找不到環境變數 GEMINI_API_KEY")

    raw_path = Path("data/raw_candidates.json")
    if not raw_path.exists():
        raise FileNotFoundError("找不到 data/raw_candidates.json，請先執行 fetch_and_dedup.py")

    raw_data = json.loads(raw_path.read_text(encoding="utf-8"))
    latest_path = Path("data/radar_latest.json")
    prev_map = {}
    if latest_path.exists():
        prev = json.loads(latest_path.read_text(encoding="utf-8"))
        prev_map = {x["id"]: x for x in prev.get("items", []) if "id" in x}

    client = genai.Client(api_key=api_key)
    output_items = []
    api_calls = 0

    for cand in raw_data.get("candidates", []):
        cid = cand["id"]
        prev_item = prev_map.get(cid)
        prev_failed = bool(prev_item and str(prev_item.get("red_team", "")).startswith("AI 分析失敗"))

        if (
            prev_item
            and not prev_failed
            and prev_item.get("independent_sources") == cand.get("independent_sources")
        ):
            reused = dict(prev_item)
            reused["is_new_evidence"] = False
            reused["source_type"] = cand.get("source_type", reused.get("source_type", "official"))
            reused["lang"] = cand.get("lang", reused.get("lang", "auto"))
            output_items.append(reused)
            continue

        # 每次呼叫前先間隔 5 秒，避免超過 Free Tier 15 RPM
        if api_calls > 0:
            time.sleep(5)
        api_calls += 1

        try:
            rb = analyze_item(client, cand)
            red_text = rb.get("red_team", "")
            blue_text = rb.get("blue_team", "")
        except Exception as e:
            red_text = f"AI 分析失敗：{e}"
            blue_text = "請點擊來源連結人工複核。"

        output_items.append({
            "id": cid,
            "region": cand["region"],
            "title": cand["title"],
            "source_type": cand.get("source_type", "official"),
            "lang": cand.get("lang", "auto"),
            "independent_sources": cand.get("independent_sources", 1),
            "cadence": cand.get("cadence", "irregular"),
            "is_new_evidence": True,
            "red_team": red_text,
            "blue_team": blue_text,
            "url": cand["url"],
        })

    result = {
        "updated_at": datetime.now(TST).strftime("%Y-%m-%d %H:%M TST"),
        "rules_banner": RULES_BANNER,
        "fetch_errors": raw_data.get("errors", []),
        "items": output_items,
    }
    latest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成紅藍對抗：共 {len(output_items)} 筆（本次呼叫 AI {api_calls} 次）")


if __name__ == "__main__":
    main()
