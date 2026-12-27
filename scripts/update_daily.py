#!/usr/bin/env python3
"""
GitHub Actions 每日全量抓单脚本 v4（防截断解析 500彩票网 赔率 + 泊松总进球）
"""

import datetime
import json
import math
import os
import re
import urllib.request

URL_500 = "https://trade.500.com/jczq/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.500.com/",
}

def safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default

def poisson_pmf(k, lam):
    return (math.exp(-lam) * (lam ** k)) / math.factorial(k)

def check_url_alive(url):
    try:
        req = urllib.request.Request(url, headers=HEADERS, method="GET")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception:
        return False

def build_market(labels, sps):
    if len(sps) != len(labels) or any(s <= 1.0 for s in sps):
        return []
    inv_sum = sum(1.0 / s for s in sps)
    res = []
    for lb, sp in zip(labels, sps):
        prob = (1.0 / sp) / inv_sum
        ev = prob * sp - 1.0
        res.append({
            "opt": lb,
            "sp": round(sp, 2),
            "prob": round(prob * 100, 1),
            "ev": round(ev * 100, 1),
        })
    return res

def estimate_ttg_from_1x2(ph, pa):
    diff = ph - pa
    lh = max(0.65, min(2.45, 1.38 + diff * 1.15))
    la = max(0.55, min(2.25, 1.18 - diff * 1.05))
    lam_total = lh + la
    res = []
    for g in range(7):
        pr = poisson_pmf(g, lam_total)
        sp_est = round(max(1.8, (1.0 / max(pr, 0.015)) * 0.88), 2)
        res.append({"opt": f"{g}球", "sp": sp_est, "prob": round(pr * 100, 1), "ev": -12.0})
    pr7 = max(0.01, 1.0 - sum(poisson_pmf(g, lam_total) for g in range(7)))
    res.append({"opt": "7+球", "sp": round(min(45.0, (1.0 / pr7) * 0.85), 2), "prob": round(pr7 * 100, 1), "ev": -15.0})
    return res

def get_attr(text, attr):
    m = re.search(rf'{attr}=["\']([^"\']*)["\']', text)
    return m.group(1).strip() if m else ""

def extract_odds_from_chunk(chunk):
    # 方式1：提取 data-sp="x.xx"
    sps = [safe_float(x) for x in re.findall(r'data-sp=["\'](\d+\.\d+)["\']', chunk)]
    sps = [x for x in sps if 1.01 <= x <= 50.0]
    if len(sps) >= 6:
        return sps[:3], sps[3:6]
    if len(sps) >= 3:
        return sps[:3], []

    # 方式2：提取标签内两位小数赔率（如 >1.85<）
    nums = [safe_float(x) for x in re.findall(r'>\s*(\d+\.\d{2})\s*<', chunk)]
    nums = [x for x in nums if 1.01 <= x <= 35.0]
    if len(nums) >= 6:
        return nums[:3], nums[3:6]
    if len(nums) >= 3:
        return nums[:3], []

    return [], []

def calc_recommendation(best_pick):
    prob = best_pick.get("prob", 0)
    ev = best_pick.get("ev", -15)
    if prob >= 62 and ev >= -12:
        return "S", "★★★★★ 强烈推荐"
    if prob >= 55 and ev >= -13:
        return "A", "★★★★☆ 稳健推荐"
    if prob >= 45:
        return "B", "★★★☆☆ 谨慎参考"
    return "C", "★★☆☆☆ 观望/博冷"

def fetch_from_500():
    req = urllib.request.Request(URL_500, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("gb18030", errors="ignore")

    # 按 bet-tb-tr 切分，避免嵌套 </tr> 导致赔率被截断
    parts = re.split(r'(?=<tr[^>]*class="[^"]*bet-tb-tr)', html)
    matches = []
    for chunk in parts[1:]:
        chunk = chunk[:15000]
        num = get_attr(chunk, "data-matchnum") or get_attr(chunk, "data-fixtureid")
        league = get_attr(chunk, "data-simpleleague")
        home = get_attr(chunk, "data-homesxname")
        away = get_attr(chunk, "data-awaysxname")
        if not home or not away:
            continue

        mdate = get_attr(chunk, "data-matchdate")
        mtime = get_attr(chunk, "data-matchtime") or get_attr(chunk, "pendtime")
        kickoff = f"{mdate} {mtime}".strip()
        goal_line = get_attr(chunk, "data-rangqiu") or "-1"
        is_single = 'data-isdg="1"' in chunk or "dg-icon" in chunk

        had_sps, hhad_sps = extract_odds_from_chunk(chunk)
        markets_had = build_market(["主胜", "平局", "客胜"], had_sps)
        markets_hhad = build_market(
            [f"让胜({goal_line})", f"让平({goal_line})", f"让负({goal_line})"],
            hhad_sps,
        )

        markets_ttg = []
        if len(markets_had) == 3:
            markets_ttg = estimate_ttg_from_1x2(markets_had[0]["prob"] / 100.0, markets_had[2]["prob"] / 100.0)

        candidates = markets_had + markets_hhad
        best_pick = max(candidates, key=lambda x: x["prob"]) if candidates else {"opt": "待开盘", "sp": 0, "prob": 0, "ev": 0}
        grade, rec_text = calc_recommendation(best_pick)

        matches.append({
            "id": num,
            "league": league,
            "time": kickoff,
            "home": home,
            "away": away,
            "single": is_single,
            "grade": grade,
            "recText": rec_text,
            "goalLine": goal_line,
            "bestPick": best_pick,
            "had": markets_had,
            "hhad": markets_hhad,
            "ttg": markets_ttg,
        })
    return matches

def main():
    os.makedirs("data", exist_ok=True)
    now_bj = datetime.datetime.utcnow() + datetime.timedelta(hours=8)
    today_str = now_bj.strftime("%Y-%m-%d")
    updated_at = now_bj.strftime("%Y-%m-%d %H:%M:%S (北京时间)")

    jc_report_url = "https://chinjiaqing.github.io/jc-daily-report/"
    fe_url = f"https://wlrwx.github.io/football-engine/{today_str}.html"
    ext_status = {
        "jcDailyReport": {"url": jc_report_url, "alive": check_url_alive(jc_report_url)},
        "footballEngine": {"url": fe_url, "alive": check_url_alive(fe_url)},
    }

    try:
        matches = fetch_from_500()
        payload = {
            "status": "ok",
            "source": "500.com",
            "date": today_str,
            "updatedAt": updated_at,
            "count": len(matches),
            "extStatus": ext_status,
            "matches": matches,
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        with open(f"data/{today_str}.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"[OK] 成功抓取 {len(matches)} 场比赛")
    except Exception as e:
        print(f"[WARN] 抓取失败: {e}")
        fallback = {
            "status": "error",
            "error": str(e),
            "date": today_str,
            "updatedAt": updated_at,
            "count": 0,
            "extStatus": ext_status,
            "matches": [],
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(fallback, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
