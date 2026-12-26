#!/usr/bin/env python3
"""
GitHub Actions 每日自动抓单与全玩法量化脚本
数据源：中国体彩网官方接口 (sporttery.cn)
输出：data/latest.json 及 data/YYYY-MM-DD.json
"""

import datetime
import json
import math
import os
import urllib.request

SPORTTERY_API = "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry?poolCode=&channel=c"

def poisson_pmf(k, lam):
    return (math.exp(-lam) * (lam ** k)) / math.factorial(k)

def safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default

def fetch_sporttery_matches():
    req = urllib.request.Request(
        SPORTTERY_API,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://www.sporttery.cn/",
            "Accept": "application/json, text/plain, */*"
        }
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    matches = []
    groups = raw.get("value", {}).get("matchInfoList", [])
    for g in groups:
        for m in g.get("subMatchList", []):
            num = m.get("matchNumStr", "")
            league = m.get("leagueAbbName", "")
            home = m.get("homeTeamAbbName", "")
            away = m.get("awayTeamAbbName", "")
            match_date = m.get("matchDate", "")
            match_time = m.get("matchTime", "")
            kickoff = f"{match_date} {match_time}".strip()
            is_single = (m.get("had", {}) or {}).get("single") == "1"

            had = m.get("had") or {}
            hhad = m.get("hhad") or {}
            ttg = m.get("ttg") or {}

            sp_h = safe_float(had.get("h"))
            sp_d = safe_float(had.get("d"))
            sp_a = safe_float(had.get("a"))

            if sp_h > 1 and sp_d > 1 and sp_a > 1:
                inv_sum = (1/sp_h) + (1/sp_d) + (1/sp_a)
                ph, pd, pa = (1/sp_h)/inv_sum, (1/sp_d)/inv_sum, (1/sp_a)/inv_sum
                markets_had = [
                    {"opt": "主胜", "sp": sp_h, "prob": round(ph*100, 1), "ev": round((ph*sp_h - 1)*100, 1)},
                    {"opt": "平局", "sp": sp_d, "prob": round(pd*100, 1), "ev": round((pd*sp_d - 1)*100, 1)},
                    {"opt": "客胜", "sp": sp_a, "prob": round(pa*100, 1), "ev": round((pa*sp_a - 1)*100, 1)},
                ]
            else:
                markets_had = []

            goal_line = hhad.get("goalLine", "-1")
            h_sp_h = safe_float(hhad.get("h"))
            h_sp_d = safe_float(hhad.get("d"))
            h_sp_a = safe_float(hhad.get("a"))
            markets_hhad = []
            if h_sp_h > 1 and h_sp_d > 1 and h_sp_a > 1:
                h_sum = (1/h_sp_h) + (1/h_sp_d) + (1/h_sp_a)
                hph, hpd, hpa = (1/h_sp_h)/h_sum, (1/h_sp_d)/h_sum, (1/h_sp_a)/h_sum
                markets_hhad = [
                    {"opt": f"让胜({goal_line})", "sp": h_sp_h, "prob": round(hph*100, 1), "ev": round((hph*h_sp_h - 1)*100, 1)},
                    {"opt": f"让平({goal_line})", "sp": h_sp_d, "prob": round(hpd*100, 1), "ev": round((hpd*h_sp_d - 1)*100, 1)},
                    {"opt": f"让负({goal_line})", "sp": h_sp_a, "prob": round(hpa*100, 1), "ev": round((hpa*h_sp_a - 1)*100, 1)},
                ]

            markets_ttg = []
            ttg_keys = [("s0", "0球"), ("s1", "1球"), ("s2", "2球"), ("s3", "3球"), ("s4", "4球"), ("s5", "5球"), ("s6", "6球"), ("s7", "7+球")]
            ttg_sps = [(label, safe_float(ttg.get(k))) for k, label in ttg_keys if safe_float(ttg.get(k)) > 1]
            if ttg_sps:
                t_sum = sum(1/sp for _, sp in ttg_sps)
                for label, sp in ttg_sps:
                    pr = (1/sp) / t_sum
                    markets_ttg.append({"opt": label, "sp": sp, "prob": round(pr*100, 1), "ev": round((pr*sp - 1)*100, 1)})

            candidates = markets_had + markets_hhad
            best_pick = max(candidates, key=lambda x: x["prob"]) if candidates else {"opt": "待开盘", "sp": 0, "prob": 0, "ev": 0}
            grade = "S" if best_pick["prob"] >= 62 else ("A" if best_pick["prob"] >= 52 else "B")

            matches.append({
                "id": num,
                "league": league,
                "time": kickoff,
                "home": home,
                "away": away,
                "single": is_single,
                "grade": grade,
                "goalLine": goal_line,
                "bestPick": best_pick,
                "had": markets_had,
                "hhad": markets_hhad,
                "ttg": markets_ttg
            })
    return matches

def main():
    os.makedirs("data", exist_ok=True)
    now_utc = datetime.datetime.utcnow()
    now_bj = now_utc + datetime.timedelta(hours=8)
    today_str = now_bj.strftime("%Y-%m-%d")
    updated_at = now_bj.strftime("%Y-%m-%d %H:%M:%S (北京时间)")

    try:
        matches = fetch_sporttery_matches()
        payload = {
            "status": "ok",
            "date": today_str,
            "updatedAt": updated_at,
            "count": len(matches),
            "matches": matches
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        with open(f"data/{today_str}.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"[OK] 成功抓取 {len(matches)} 场比赛 -> data/latest.json")
    except Exception as e:
        print(f"[WARN] 抓取失败: {e}")
        if not os.path.exists("data/latest.json"):
            fallback = {
                "status": "error",
                "error": str(e),
                "date": today_str,
                "updatedAt": updated_at,
                "count": 0,
                "matches": []
            }
            with open("data/latest.json", "w", encoding="utf-8") as f:
                json.dump(fallback, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
