#!/usr/bin/env python3
"""
jc-auto-hub v2 自动抓取脚本（半小时同步版）
数据源（100% 免费公开）：
  1. 500 彩票网竞彩足球实时固赔（https://trade.500.com/jczq/）
  2. 500 彩票网免费欧赔与凯利指数页（https://odds.500.com/fenxi/ouzhi-{fid}.shtml）
  3. Understat 五大联赛赛季 xG / xGA 攻防效率（https://understat.com/league/...）
  4. 自动拼接 FotMob / Sofascore 赛前伤停与首发直达链接
输出：data/daily.json 与 data/latest.json（与前端「竞彩免费量化中心」完全兼容）
"""

from __future__ import annotations

import json
import re
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

TOP5_LEAGUES = {"英超", "西甲", "意甲", "德甲", "法甲"}

UNDERSTAT_LEAGUES = [
    ("英超", "EPL"),
    ("西甲", "La_liga"),
    ("意甲", "Serie_A"),
    ("德甲", "Bundesliga"),
    ("法甲", "Ligue_1"),
]

CN_TO_UNDERSTAT: dict[str, str] = {
    # 英超
    "阿森纳": "Arsenal", "曼城": "Manchester City", "利物浦": "Liverpool",
    "切尔西": "Chelsea", "曼联": "Manchester United", "热刺": "Tottenham",
    "纽卡斯尔": "Newcastle United", "纽卡": "Newcastle United", "维拉": "Aston Villa",
    "阿斯顿维拉": "Aston Villa", "布莱顿": "Brighton", "西汉姆": "West Ham",
    "布伦特": "Brentford", "布伦特福德": "Brentford", "富勒姆": "Fulham",
    "水晶宫": "Crystal Palace", "伯恩茅斯": "Bournemouth", "狼队": "Wolverhampton Wanderers",
    "埃弗顿": "Everton", "诺丁汉": "Nottingham Forest", "森林": "Nottingham Forest",
    "利兹联": "Leeds", "桑德兰": "Sunderland", "伯恩利": "Burnley",
    "伊普斯维奇": "Ipswich", "莱斯特": "Leicester", "南安普顿": "Southampton",
    # 西甲
    "皇马": "Real Madrid", "皇家马德里": "Real Madrid", "巴萨": "Barcelona",
    "巴塞罗那": "Barcelona", "马竞": "Atletico Madrid", "马德里竞技": "Atletico Madrid",
    "毕尔巴鄂": "Athletic Club", "毕巴": "Athletic Club", "皇家社会": "Real Sociedad",
    "皇社": "Real Sociedad", "比利亚雷": "Villarreal", "黄潜": "Villarreal",
    "贝蒂斯": "Real Betis", "塞维利亚": "Sevilla", "巴伦西亚": "Valencia",
    "瓦伦西亚": "Valencia", "奥萨苏纳": "Osasuna", "塞尔塔": "Celta Vigo",
    "赫罗纳": "Girona", "马洛卡": "Mallorca", "赫塔费": "Getafe",
    "巴列卡诺": "Rayo Vallecano", "阿拉维斯": "Alaves", "西班牙人": "Espanyol",
    "莱万特": "Levante", "拉斯帕尔": "Las Palmas", "莱加内斯": "Leganes",
    "巴拉多利": "Real Valladolid", "埃尔切": "Elche",
    # 意甲
    "国米": "Inter", "国际米兰": "Inter", "AC米兰": "AC Milan", "米兰": "AC Milan",
    "尤文": "Juventus", "尤文图斯": "Juventus", "那不勒斯": "Napoli",
    "亚特兰大": "Atalanta", "拉齐奥": "Lazio", "罗马": "Roma",
    "佛罗伦萨": "Fiorentina", "紫百合": "Fiorentina", "博洛尼亚": "Bologna",
    "都灵": "Torino", "乌迪内斯": "Udinese", "热那亚": "Genoa",
    "卡利亚里": "Cagliari", "蒙扎": "Monza", "恩波利": "Empoli",
    "莱切": "Lecce", "维罗纳": "Verona", "帕尔马": "Parma Calcio 1913",
    "科莫": "Como", "威尼斯": "Venezia", "弗洛西诺": "Frosinone",
    "萨索洛": "Sassuolo",
    # 德甲
    "拜仁": "Bayern Munich", "多特": "Borussia Dortmund", "多特蒙德": "Borussia Dortmund",
    "勒沃库森": "Bayer Leverkusen", "药厂": "Bayer Leverkusen", "莱比锡": "RasenBallsport Leipzig",
    "斯图加特": "VfB Stuttgart", "法兰克福": "Eintracht Frankfurt", "弗赖堡": "Freiburg",
    "门兴": "Borussia M.Gladbach", "沃尔夫斯": "Wolfsburg", "狼堡": "Wolfsburg",
    "不来梅": "Werder Bremen", "奥格斯堡": "Augsburg", "美因茨": "Mainz 05",
    "柏林联合": "Union Berlin", "霍芬海姆": "Hoffenheim", "海登海姆": "Heidenheim",
    "圣保利": "St. Pauli", "波鸿": "Bochum", "基尔": "Holstein Kiel",
    "科隆": "FC Cologne", "汉堡": "Hamburger SV",
    # 法甲
    "巴黎": "Paris Saint Germain", "大巴黎": "Paris Saint Germain", "摩纳哥": "Monaco",
    "马赛": "Marseille", "里尔": "Lille", "里昂": "Lyon", "尼斯": "Nice",
    "朗斯": "Lens", "雷恩": "Rennes", "布雷斯特": "Brest",
    "斯特拉斯": "Strasbourg", "图卢兹": "Toulouse", "兰斯": "Reims",
    "南特": "Nantes", "欧塞尔": "Auxerre", "昂热": "Angers",
    "洛里昂": "Lorient", "特鲁瓦": "Troyes", "勒阿弗尔": "Le Havre",
    "蒙彼利埃": "Montpellier", "圣埃蒂安": "Saint-Etienne", "梅斯": "Metz",
}


def safe_float(val: Any) -> float | None:
    try:
        v = float(str(val).strip())
        return v if v > 1.0 else None
    except (ValueError, TypeError):
        return None


def power_devig(h: float, d: float, a: float) -> tuple[float, float, float]:
    """Power-method devig to recover fair 3-way probabilities."""
    inv = [1.0 / h, 1.0 / d, 1.0 / a]
    lo, hi = 0.5, 2.0
    for _ in range(30):
        mid = (lo + hi) / 2.0
        s = sum(p ** mid for p in inv)
        if s > 1.0:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2.0
    probs = [p ** k for p in inv]
    total = sum(probs)
    return probs[0] / total, probs[1] / total, probs[2] / total


def fetch_500_jczq(session: requests.Session) -> list[dict[str, Any]]:
    """抓取 500 彩票网当日在售竞彩足球固赔与让球盘口。"""
    url = "https://trade.500.com/jczq/"
    resp = session.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = "gbk"
    soup = BeautifulSoup(resp.text, "lxml")

    matches: list[dict[str, Any]] = []
    for tr in soup.select("tr.bet-tb-tr"):
        fid = tr.get("fid") or tr.get("data-fixtureid") or ""
        code_el = tr.select_one("td.td-no a") or tr.select_one("td.td-no")
        match_id = code_el.get_text(strip=True) if code_el else ""
        if not match_id:
            continue

        league_el = tr.select_one("td.td-evt a") or tr.select_one("td.td-evt")
        league = league_el.get_text(strip=True) if league_el else "联赛"

        time_el = tr.select_one("td.td-endtime")
        kickoff = time_el.get_text(strip=True) if time_el else "待定"

        home_el = tr.select_one("td.td-team .team-l a") or tr.select_one("td.td-team .team-l")
        away_el = tr.select_one("td.td-team .team-r a") or tr.select_one("td.td-team .team-r")
        home_raw = home_el.get_text(strip=True) if home_el else ""
        away_raw = away_el.get_text(strip=True) if away_el else ""

        def split_rank(name_txt: str) -> tuple[str, str]:
            m = re.search(r"\[(\d+)\]", name_txt)
            rank = m.group(1) if m else "-"
            clean = re.sub(r"\[\d+\]", "", name_txt).strip()
            return clean, rank

        home, h_rank = split_rank(home_raw)
        away, a_rank = split_rank(away_raw)
        if not home or not away:
            continue

        bet_rows = tr.select("td.td-betbtn .betbtn-row")
        h = d = a = rh = rd = ra = None
        rq = -1
        single = bool(tr.select_one(".ico-dg, .dg-icon") or "单" in tr.get_text())

        if len(bet_rows) >= 1:
            p0 = [safe_float(x.get_text(strip=True)) for x in bet_rows[0].select("p.betbtn")]
            if len(p0) >= 3:
                h, d, a = p0[0], p0[1], p0[2]
        if len(bet_rows) >= 2:
            p1 = [safe_float(x.get_text(strip=True)) for x in bet_rows[1].select("p.betbtn")]
            if len(p1) >= 3:
                rh, rd, ra = p1[0], p1[1], p1[2]

        rq_els = tr.select("td.td-rang p")
        if len(rq_els) >= 2:
            rq_txt = rq_els[1].get_text(strip=True)
            try:
                rq = int(rq_txt.replace("+", ""))
            except ValueError:
                rq = -1

        if not (h and d and a):
            continue

        matches.append({
            "fid": str(fid),
            "id": match_id,
            "league": league,
            "top5": league in TOP5_LEAGUES,
            "time": kickoff,
            "home": home,
            "hRank": h_rank,
            "away": away,
            "aRank": a_rank,
            "single": single,
            "rq": rq,
            "h": round(h, 2),
            "d": round(d, 2),
            "a": round(a, 2),
            "rh": round(rh, 2) if rh else round(h * 1.8, 2),
            "rd": round(rd, 2) if rd else 3.55,
            "ra": round(ra, 2) if ra else 2.05,
        })

    return matches


def fetch_500_ouzhi(session: requests.Session, fid: str) -> dict[str, Any]:
    """抓取 500 网免费欧赔与凯利指数页，提取平博/均赔与凯利离散度。"""
    if not fid:
        return {}
    url = f"https://odds.500.com/fenxi/ouzhi-{fid}.shtml"
    try:
        resp = session.get(url, headers=HEADERS, timeout=15)
        if not resp.ok:
            return {"ouzhiUrl": url}
        resp.encoding = "gbk"
        soup = BeautifulSoup(resp.text, "lxml")

        pin_odds: tuple[float, float, float] | None = None
        all_h: list[float] = []
        all_d: list[float] = []
        all_a: list[float] = []
        kelly_h: list[float] = []
        kelly_d: list[float] = []
        kelly_a: list[float] = []

        for tr in soup.select("tr[ttl='zy']"):
            company = tr.get_text(" ", strip=True)
            tds = tr.select("td")
            if len(tds) < 6:
                continue
            nums = [safe_float(x) for x in re.findall(r"\d+\.\d{2}", tds[2].get_text(" ", strip=True))]
            if len(nums) >= 6:
                oh, od, oa = nums[3], nums[4], nums[5]
            elif len(nums) >= 3:
                oh, od, oa = nums[0], nums[1], nums[2]
            else:
                continue
            if not (oh and od and oa):
                continue

            all_h.append(oh)
            all_d.append(od)
            all_a.append(oa)
            if "平博" in company or "Pinnacle" in company:
                pin_odds = (oh, od, oa)

            k_nums = [float(x) for x in re.findall(r"0\.\d{2}|1\.\d{2}", tds[5].get_text(" ", strip=True))]
            if len(k_nums) >= 6:
                kelly_h.append(k_nums[3])
                kelly_d.append(k_nums[4])
                kelly_a.append(k_nums[5])
            elif len(k_nums) >= 3:
                kelly_h.append(k_nums[0])
                kelly_d.append(k_nums[1])
                kelly_a.append(k_nums[2])

        if not pin_odds and all_h:
            pin_odds = (
                round(statistics.mean(all_h[:12]), 2),
                round(statistics.mean(all_d[:12]), 2),
                round(statistics.mean(all_a[:12]), 2),
            )

        kelly_var = None
        if len(kelly_h) >= 4:
            kelly_var = round(
                (statistics.pstdev(kelly_h[:15]) + statistics.pstdev(kelly_d[:15]) + statistics.pstdev(kelly_a[:15])) / 3.0 * 100.0,
                2,
            )

        out: dict[str, Any] = {"ouzhiUrl": url}
        if pin_odds:
            out["pinH"], out["pinD"], out["pinA"] = pin_odds
        if kelly_var is not None:
            out["kellyVar"] = kelly_var
        return out
    except Exception:
        return {"ouzhiUrl": url}


def fetch_understat_xg(session: requests.Session) -> dict[str, dict[str, float]]:
    """抓取 Understat 五大联赛赛季场均 xG / xGA。"""
    now = datetime.now(CST)
    season = now.year - 1 if now.month < 8 else now.year
    xg_map: dict[str, dict[str, float]] = {}

    for _, slug in UNDERSTAT_LEAGUES:
        url = f"https://understat.com/league/{slug}/{season}"
        try:
            resp = session.get(url, headers=HEADERS, timeout=15)
            if not resp.ok:
                continue
            m = re.search(r"teamsData\s*=\s*JSON\.parse\('([^']+)'\)", resp.text)
            if not m:
                continue
            raw_json = bytes(m.group(1), "utf-8").decode("unicode_escape")
            teams_data = json.loads(raw_json)
            for team in teams_data.values():
                title = team.get("title", "")
                history = team.get("history", [])
                if not title or not history:
                    continue
                n = len(history)
                avg_xg = sum(float(g.get("xG", 0.0)) for g in history) / n
                avg_xga = sum(float(g.get("xGA", 0.0)) for g in history) / n
                xg_map[title] = {"xg": round(avg_xg, 2), "xga": round(avg_xga, 2)}
        except Exception:
            continue
        time.sleep(0.3)

    return xg_map


def lookup_team_xg(cn_name: str, xg_map: dict[str, dict[str, float]]) -> tuple[str | None, dict[str, float] | None]:
    en = CN_TO_UNDERSTAT.get(cn_name)
    if en and en in xg_map:
        return en, xg_map[en]
    for k, v in CN_TO_UNDERSTAT.items():
        if k in cn_name or cn_name in k:
            if v in xg_map:
                return v, xg_map[v]
    return en, None


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    matches = fetch_500_jczq(session)
    if not matches:
        print("Warning: 0 matches fetched from 500.com; preserving existing data/daily.json.")
        return

    xg_map = fetch_understat_xg(session)

    for m in matches:
        ouzhi = fetch_500_ouzhi(session, m.get("fid", ""))
        m.update(ouzhi)

        if m.get("pinH") and m.get("pinD") and m.get("pinA"):
            fh, fd, fa = power_devig(m["pinH"], m["pinD"], m["pinA"])
            m["evH"] = round((fh * m["h"] - 1.0) * 100.0, 2)
            m["evD"] = round((fd * m["d"] - 1.0) * 100.0, 2)
            m["evA"] = round((fa * m["a"] - 1.0) * 100.0, 2)
            m["evBest"] = max(m["evH"], m["evD"], m["evA"])

        en_h, h_xg = lookup_team_xg(m["home"], xg_map)
        en_a, a_xg = lookup_team_xg(m["away"], xg_map)
        if h_xg:
            m["homeXg"] = h_xg["xg"]
            m["homeXga"] = h_xg["xga"]
        if a_xg:
            m["awayXg"] = a_xg["xg"]
            m["awayXga"] = a_xg["xga"]

        q_team = quote(en_h or m["home"])
        m["fotmobUrl"] = f"https://www.fotmob.com/search?q={q_team}"
        m["sofascoreUrl"] = f"https://www.sofascore.com/search?q={q_team}"
        time.sleep(0.35)

    payload = {
        "updated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M CST"),
        "source": "500.com (固赔+欧赔/凯利) + Understat (五大联赛xG)",
        "count": len(matches),
        "matches": matches,
    }

    for fname in ("daily.json", "latest.json"):
        out_path = DATA_DIR / fname
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Successfully updated {len(matches)} matches at {payload['updated_at']}")


if __name__ == "__main__":
    main()
