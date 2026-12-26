#!/usr/bin/env python3
"""公開データ(GTFS)から那覇空港発の便を抜き出し、data/timetable.json を作る。標準ライブラリだけで動く。

安全の考え方：公開データが、人が確認した表(data/manual.json)と合わないときは採用しない。
採用しなかった理由は data/report.md に書く。サイトは人が確認した表で動き続ける。
"""
import csv, io, json, re, sys, time, unicodedata, urllib.request, zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
HORIZON = 60          # 何日先まで作るか
MAX_ZIP = 60_000_000
OTTOP = "https://api3.ottop.org/download/gtfs/ooXuXei4op7y/"

# routes: 自動更新する路線 / check: 照合だけする路線(複数社が走らせるため)
FEEDS = [
    {"id": "ykb", "name": "やんばる急行バス", "routes": ["ykb", "hlt"],
     "urls": ["https://api.gtfs-data.jp/v2/organizations/yanbaru-expressbus/feeds/yanbaru-express-bus/files/feed.zip",
              OTTOP + "1360003007856"]},
    {"id": "oas", "name": "沖縄エアポートシャトル", "routes": ["oas", "rap"], "urls": [OTTOP + "360005005779"]},
    {"id": "okb", "name": "沖縄バス", "routes": [], "check": ["b111", "b117"], "urls": [OTTOP + "2360001000457"]},
    {"id": "toyo", "name": "東陽バス", "routes": [], "check": ["b111", "b117"], "urls": [OTTOP + "2360001015810"]},
    {"id": "tkb", "name": "東京バス", "routes": ["jet"], "urls": [OTTOP + "7011501003070"]},
    {"id": "daito", "name": "ダイトウ", "routes": ["jed"], "urls": [OTTOP + "8290002032402"]},
]

# 停留所名 → キー。上から順に見て、最初に合ったものを使う。空白・中点は除いて比べる
ALIAS = [(k, re.compile(p)) for k, p in [
    ("sesoko", "瀬底"), ("dbl", "ダブルツリー"), ("hil", "ヒルトン.*北谷"), ("gate", "北谷ゲートウェイ"),
    ("conv", "コンベンションセンター"), ("lagu", "ラグナガーデン"),
    ("nagoC", "名護市役所前"), ("nagoBT", "名護バスターミナル"), ("miya", "宮里"), ("motobu", "本部港"),
    ("kinen", "記念公園前|美ら海水族館"), ("orion", "オリオンホテル|ホテルオリオン|オリオンモトブ|エメラルドビーチ"), ("bise", "備瀬"),
    ("jungle", "ジャングリア"), ("kouri", "古宇利"), ("joushi", "今帰仁城跡"), ("yakuba", "今帰仁村?役場"),
    ("bel", "ベルパライソ"), ("unten", "運天港"),
    ("onnaeki", "おんなの駅|なかゆくい"), ("tiger", "タイガービーチ"), ("sanma", "サンマリーナビーチ"), ("moon", "ムーンビーチ"),
    ("mont", "モントレ"), ("kafuu", "カフー"), ("shera", "シェラトン"), ("rizzan", "リザン|マリオット"), ("ana", "万座ビーチ"),
    ("beb", "BEB|太田後原"), ("hyatt", "ハイアット.*瀬良垣"), ("nabee", "ナビービーチ"), ("hale", "ハレクラニ"), ("kari", "かりゆし"),
    ("buse", "ブセナ"), ("orie", "オリエンタル"), ("ritz", "リッツ"),
    ("rena", "ルネッサンス"), ("merc", "残波岬"), ("ali", "アリビラ"), ("hoshi", "星のや"), ("yomi", "読谷バスターミナル"),
    ("ken", "県庁北口"), ("bt", "那覇バスターミナル"), ("ryu", "琉大入口"), ("minami", "沖縄南"), ("ishi", "石川I"), ("gino", "宜野座I"),
]]
YOMI, CHATAN = {"rena", "merc", "ali", "hoshi", "yomi"}, {"gate", "hil", "dbl", "lagu"}
ONNA = {"onnaeki", "tiger", "sanma", "nabee"}
LIM = {"moon", "mont", "kafuu", "shera", "rizzan", "ana", "beb", "hyatt", "hale", "kari", "buse", "orie", "ritz"}

norm = lambda s: re.sub(r"[\s・･]", "", unicodedata.normalize("NFKC", s or ""))
hhmm = lambda m: f"{m // 60}:{m % 60:02d}"


def stop_key(name):
    n = norm(name)
    if "那覇空港" in n:
        return "AIRPORT"
    return next((k for k, p in ALIAS if p.search(n)), None)


def minutes(t):
    m = re.match(r"\s*(\d{1,2}):(\d{2})", t or "")
    return int(m[1]) * 60 + int(m[2]) if m else None


def download(urls):
    err = None
    for url in urls:
        for wait in (0, 5, 20):
            time.sleep(wait)
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "naha-airport-bus-timetable/1.0"}), timeout=90) as r:
                    b = r.read(MAX_ZIP + 1)
                if len(b) > MAX_ZIP:
                    raise ValueError("ファイルが大きすぎます")
                zipfile.ZipFile(io.BytesIO(b))
                return b
            except Exception as e:
                err = e
                if url.startswith("file:"):
                    break
    raise RuntimeError(f"取得できませんでした（{err}）")


def classify(feed, route, keys):
    """1便がどの路線キーに当たるかを決める。対象外なら None"""
    ks, name = set(keys), norm(route.get("route_short_name", "") + " " + route.get("route_long_name", ""))
    if feed == "ykb":
        return "hlt" if "sesoko" in ks else "ykb"
    if feed == "oas":
        return "oas" if ks & ONNA else "rap"
    if feed == "kkb":
        return "kkb" if "gate" in ks else None
    if feed == "tkb":
        return "jet" if "jungle" in ks else "tk" if "gate" in ks else None
    if feed == "daito":
        return "jed" if "jungle" in ks else None
    if feed in ("okb", "toyo"):
        num = re.search(r"(?<!\d)(111|117)(?!\d)", name)
        if num:
            return "b" + num[1]
        if feed == "toyo" or re.fullmatch(r"\d+番?", norm(route.get("route_short_name", ""))):
            return None
        return "limb" if ks & YOMI else "lima" if ks & CHATAN else "lim" if ks & LIM else None


def parse(blob, feed, start):
    """GTFS を読み、{路線キー: {"trips": {(発, 停車順): 運行日集合}}} と、対応づかなかった停留所名を返す"""
    z = zipfile.ZipFile(io.BytesIO(blob))
    names = {n.rsplit("/", 1)[-1]: n for n in z.namelist()}

    def rows(f, need=True):
        if f not in names:
            if need:
                raise ValueError(f"{f} がありません")
            return
        with z.open(names[f]) as h:
            yield from csv.DictReader(io.TextIOWrapper(h, "utf-8-sig", newline=""))

    end = start + timedelta(days=HORIZON - 1)
    days = [start + timedelta(days=i) for i in range(HORIZON)]
    ymd = lambda s: date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    svc = {}
    wk = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    for r in rows("calendar.txt", False):
        a, b = ymd(r["start_date"]), ymd(r["end_date"])
        svc[r["service_id"]] = {d for d in days if a <= d <= b and r[wk[d.weekday()]].strip() == "1"}
    for r in rows("calendar_dates.txt", False):
        d = ymd(r["date"])
        if start <= d <= end:
            s = svc.setdefault(r["service_id"], set())
            s.add(d) if r["exception_type"].strip() == "1" else s.discard(d)

    stops, zone = {}, {}
    for r in rows("stops.txt"):
        stops[r["stop_id"]], zone[r["stop_id"]] = r["stop_name"], (r.get("zone_id") or "").strip()
    price = {r["fare_id"]: round(float(r["price"])) for r in rows("fare_attributes.txt", False)}
    rules, ruled = {}, set()
    for r in rows("fare_rules.txt", False):
        ruled.add(r["fare_id"])
        if not (r.get("contains_id") or "").strip() and r["fare_id"] in price:
            key = tuple((r.get(c) or "").strip() for c in ("route_id", "origin_id", "destination_id"))
            rules.setdefault(key, set()).add(price[r["fare_id"]])
    flat = {v for k, v in price.items() if k not in ruled}

    def fare(rid, a, b):
        """2停留所間の運賃。候補が1つに決まらないときは使わない"""
        for key in ((rid, zone[a], zone[b]), ("", zone[a], zone[b]), (rid, "", zone[b]), (rid, zone[a], ""), (rid, "", ""), None):
            got = flat if key is None else rules.get(key, set())
            if got:
                return next(iter(got)) if len(got) == 1 else None

    routes = {r["route_id"]: r for r in rows("routes.txt")}
    trips = {r["trip_id"]: r for r in rows("trips.txt")}
    airport = {i for i, n in stops.items() if stop_key(n) == "AIRPORT"}
    calls = {}
    for r in rows("stop_times.txt"):
        calls.setdefault(r["trip_id"], []).append(r)

    out, unknown, fares = {}, {}, {}
    for tid, cs in calls.items():
        if tid not in trips or not any(c["stop_id"] in airport for c in cs):
            continue
        cs.sort(key=lambda c: int(c["stop_sequence"]))
        # 国内線の乗り場を優先。降車専用や、空港が終点の便は対象外
        ap = [i for i, c in enumerate(cs) if c["stop_id"] in airport and (c.get("pickup_type") or "0").strip() != "1" and i < len(cs) - 1]
        if not ap:
            continue
        i0 = next((i for i in ap if "国際" not in norm(stops[cs[i]["stop_id"]])), ap[0])
        dep = minutes(cs[i0].get("departure_time") or cs[i0].get("arrival_time"))
        if dep is None:
            continue
        seq, miss, cost = [], [], {}
        for c in cs[i0 + 1:]:
            if (c.get("drop_off_type") or "0").strip() == "1" and stop_key(stops.get(c["stop_id"])) not in ("ken", "bt"):
                continue
            k, t = stop_key(stops.get(c["stop_id"], "")), minutes(c.get("arrival_time") or c.get("departure_time"))
            if k is None:
                miss.append(stops.get(c["stop_id"], "?"))
            elif k != "AIRPORT" and t is not None and k not in [x[0] for x in seq]:
                seq.append((k, t))
                cost[k] = fare(trips[tid]["route_id"], cs[i0]["stop_id"], c["stop_id"])
        route = classify(feed, routes.get(trips[tid]["route_id"], {}), [k for k, _ in seq])
        if not route or not seq:
            unknown.setdefault("?", set()).update(miss)
            continue
        ts = [dep] + [t for _, t in seq]
        if any(b < a for a, b in zip(ts, ts[1:])):
            raise ValueError(f"時刻の順番がおかしい便があります（{hhmm(dep)}発）")
        unknown.setdefault(route, set()).update(miss)
        for k, v in cost.items():
            if v and v >= 100:
                fares.setdefault(route, {}).setdefault(k, set()).add(v)
        run = svc.get(trips[tid]["service_id"], set())
        if run:
            out.setdefault(route, {}).setdefault((dep, tuple(seq)), set()).update(run)
    return out, unknown, {r: {k: min(v) for k, v in x.items() if len(v) == 1} for r, x in fares.items()}


def manual_trips(manual, route):
    res = {}
    for t in manual["tables"].values():
        if t["r"] == route:
            ks = t["stops"].split()
            for row in t["rows"]:
                v = [None if x == "-" else int(x) // 100 * 60 + int(x) % 100 for x in row.split()]
                res[v[0]] = {k: m for k, m in zip(ks, v[1:]) if m is not None}
    return res


def judge(route, trips, base, before, accept, unknown):
    """採用してよいか。(可否, 記録する文の一覧) を返す"""
    log = []
    used = {k for _, s in trips for k, _ in s}
    lost = {k for s in base.values() for k in s} - used
    if lost and route not in accept:
        u = "、".join(sorted(unknown)[:25]) or "なし"
        return False, [f"公開データに見つからない停留所があります：{' '.join(sorted(lost))}。対応づかなかった名前：{u}"]
    deps = {d for d, _ in trips}
    old = {t["dep"] for t in before["trips"]} if before else set(base)
    if len(deps) * 2 < len(old) and route not in accept:
        return False, [f"便数が半分未満に減りました（{len(old)}本→{len(deps)}本）"]
    if not before and base and route not in accept and len(deps & set(base)) * 2 < len(base):
        return False, [f"発車時刻が確認済みの表と半分以上合いません。公開データ：{' '.join(hhmm(d) for d in sorted(deps))}"]
    if deps - old:
        log.append("増えた発車時刻：" + " ".join(hhmm(d) for d in sorted(deps - old)))
    if old - deps:
        log.append("なくなった発車時刻：" + " ".join(hhmm(d) for d in sorted(old - deps)))
    return True, log


def main():
    now = datetime.now(JST)
    today = now.date()
    read = lambda p: json.loads((ROOT / p).read_text("utf-8"))
    manual, cfg = read("data/manual.json"), read("tools/config.json")
    accept, stop = set(cfg.get("accept", [])), set(cfg.get("manual_only", []))
    try:
        prev = read("data/timetable.json").get("auto", {})
    except (OSError, ValueError):
        prev = {}
    auto, report = {}, []

    def keep(route, why):
        """前に採用したデータが期間内なら残す"""
        p = prev.get(route)
        kept = bool(p and p["to"] >= today.isoformat() and route not in stop)
        if kept:
            auto[route] = p
        report.append((route, f"{why} → {'前回の公開データ' if kept else '人が確認した表'}を使用"))

    for f in FEEDS:
        try:
            found, unknown, fares = parse(download(cfg.get("urls", {}).get(f["id"]) or f["urls"]), f["id"], today)
        except Exception as e:
            for r in f["routes"] or f.get("check", []):
                keep(r, f"{f['name']}：{e}") if f["routes"] else report.append((r, f"{f['name']}：{e}"))
            continue
        for r in f["routes"]:
            if r in stop:
                report.append((r, "設定により、人が確認した表を使用"))
                continue
            trips = found.get(r)
            if not trips:
                keep(r, f"{f['name']}の公開データに便が見つかりません（対応づかなかった停留所名：{'、'.join(sorted(unknown.get('?', []))[:25]) or 'なし'}）")
                continue
            ok, log = judge(r, trips, manual_trips(manual, r), prev.get(r), accept, unknown.get(r, set()))
            if not ok:
                keep(r, log[0])
                continue
            last = max(max(d) for d in trips.values())
            n = (last - today).days + 1
            have = {k: v for t in manual["tables"].values() if t["r"] == r for k, v in t["fares"].items()}
            cost = fares.get(r, {})
            diff = [f"{k} {have[k]}円→{v}円" for k, v in cost.items() if k in have and have[k] != v]
            log.append(f"運賃{len(cost)}か所" + ("、確認済みの表と違う運賃：" + "、".join(diff) if diff else ""))
            auto[r] = {"feed": f["name"], "checked": today.isoformat(), "from": today.isoformat(), "to": last.isoformat(), "fares": cost,
                       "trips": [{"dep": dep, "s": [list(x) for x in seq], "d": "".join("1" if today + timedelta(days=i) in ds else "0" for i in range(n))}
                                 for (dep, seq), ds in sorted(trips.items(), key=lambda x: x[0])]}
            report.append((r, f"公開データを採用（{len(trips)}本、{last.isoformat()}まで）" + ("。" + "。".join(log) if log else "")))
        for r in f.get("check", []):
            deps, base = {d for d, _ in found.get(r, {})}, set(manual_trips(manual, r))
            if not deps:
                report.append((r, f"{f['name']}の公開データに便がなく、照合できません"))
            elif deps - base:
                report.append((r, f"要確認：{f['name']}の公開データにあり、確認済みの表にない発車時刻 " + " ".join(hhmm(d) for d in sorted(deps - base))))
            else:
                report.append((r, f"{f['name']}の{len(deps)}本は確認済みの表と一致"))

    data = {"updated": now.isoformat(timespec="seconds"), "manual": manual, "auto": auto}
    (ROOT / "data/timetable.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    md = f"# 更新の結果\n\n{now:%Y-%m-%d %H:%M} 実行\n\n" + "".join(f"- `{r}` {t}\n" for r, t in report)
    (ROOT / "data/report.md").write_text(md, "utf-8")
    print(md)


if __name__ == "__main__":
    main()
