# -*- coding: utf-8 -*-
"""
포켓몬 카드 도감 — 독립 실행 웹앱 백엔드 (Flask)

- 표준 라이브러리 + Flask + requests (선택: Pillow — 이미지 프록시 리사이즈)
- 실행: 로컬은 `python app.py` (PORT 환경변수, 기본 5057),
        프로덕션은 `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4`
- 데이터 디렉터리: DATA_DIR 환경변수(없으면 이 파일이 있는 폴더)의 pokedex.db (SQLite)
- 방문자 식별: px_uid 쿠키(무작위 UUID). 쿠키가 없으면 새로 발급해 응답의 Set-Cookie 로 저장한다.
  → 방문자마다 '내 도감'과 '하루 3회 정식 팩' 횟수가 분리된다.
  → (fallback) 예전 미니앱 런타임이 넘겨주던 X-User 헤더가 있으면 그 값을 그대로 쓴다.
- 페이지: GET / (index.html), GET /assets/<path> (assets/), GET /privacy (개인정보처리방침)
- /api/load : 첫 화면 부팅용 부분 데이터(팩은 메타만, pool 은 앞 30장만)
  → 페이지의 loadFullCatalog() 가 /api/catalog 의 전체 데이터와 합친다.
- /api/catalog : 전체 cards(100종) + places(194곳) + pool(210장) + packs(슬롯·확률표·보너스 포함)
- /api/price?q= : 로컬 100종+카드풀 → 포켓몬코리아 공식 카드 DB 실시간 검색
  → 스니덩(SNKRDUNK) 실시간 검색 → 번개장터 실시간(가능 시) → 4대 플랫폼 링크
- /api/cardimg?u= : 공식 카드 도감 이미지 프록시(허용 경로만)
"""
import json
import mimetypes
import os
import random
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, Response, abort, g, jsonify, request, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or BASE_DIR
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception:
    pass
DB_PATH = os.path.join(DATA_DIR, "pokedex.db")
KST = timezone(timedelta(hours=9))

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
# 번개장터 검색 링크에 붙이는 '판매완료 포함' 필터 (status=["SOLD_OUT"])
BUNJANG_SOLDOUT_PARAM = "&status=%5B%22SOLD_OUT%22%5D"
DAILY_PACK_LIMIT = 3

app = Flask(__name__)
try:
    app.json.ensure_ascii = False   # 한글을 UTF-8 그대로 (응답 크기 절감)
except Exception:
    pass

# 일부 서버 환경은 .m4a 를 application/octet-stream 으로 내려 브라우저가 재생을 거부할 수 있다.
mimetypes.add_type("audio/x-m4a", ".m4a")
mimetypes.add_type("audio/mp4", ".m4a")   # IANA 표준 (Safari·Chrome·Firefox 재생 지원)

import pokedex_data


def cards_doc():
    return pokedex_data.CARDS_DATA


def places_doc():
    return pokedex_data.PLACES_DATA


def kst_today():
    return datetime.now(KST).date()


def daily_pack_id(day=None):
    """오늘의 정식 팩: 날짜에 따라 3개 팩 중 하나를 고정 배정(같은 날엔 항상 같은 값)."""
    day = day or kst_today()
    packs = cards_doc()["packs"]
    return packs[day.toordinal() % len(packs)]["id"]


# ---------------------------------------------------------------- database
_SCHEMA = """
CREATE TABLE IF NOT EXISTS opens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user TEXT NOT NULL,
    date TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_opens_user_date ON opens(user, date, mode);
CREATE TABLE IF NOT EXISTS owned (
    user TEXT NOT NULL,
    card_id TEXT NOT NULL,
    qty INTEGER NOT NULL DEFAULT 1,
    first_at TEXT NOT NULL,
    last_at TEXT NOT NULL,
    PRIMARY KEY (user, card_id)
);
"""


def db():
    con = sqlite3.connect(DB_PATH, timeout=6)
    con.executescript(_SCHEMA)
    return con


# ---------------------------------------------------------------- visitor id (px_uid cookie)
UID_COOKIE = "px_uid"
UID_MAX_AGE = 60 * 60 * 24 * 365 * 2  # 2년
_UID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


def _cookie_secure():
    """HTTPS(또는 COOKIE_SECURE=1)일 때만 쿠키에 Secure 속성을 붙인다."""
    if request.is_secure:
        return True
    return os.environ.get("COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes", "on")


@app.before_request
def _resolve_visitor():
    """방문자 식별: px_uid 쿠키 → (fallback) X-User 헤더 → 새 UUID 발급 후 Set-Cookie."""
    cookie_uid = (request.cookies.get(UID_COOKIE) or "").strip()
    if cookie_uid and _UID_RE.match(cookie_uid):
        g.px_uid = cookie_uid
        return
    header_uid = (request.headers.get("X-User") or "").strip()[:80]
    if header_uid:
        # 예전 미니앱 런타임(같은 사람에게 항상 같은 값) 호환용 fallback
        g.px_uid = header_uid
        return
    new_uid = "v_" + uuid.uuid4().hex
    g.px_uid = new_uid
    g.px_uid_issue = new_uid


@app.after_request
def _issue_visitor_cookie(resp):
    uid = getattr(g, "px_uid_issue", None)
    if uid:
        resp.set_cookie(
            UID_COOKIE,
            uid,
            max_age=UID_MAX_AGE,
            path="/",
            httponly=True,
            samesite="Lax",
            secure=_cookie_secure(),
        )
    return resp


def current_user():
    """현재 방문자의 식별자 — px_uid 쿠키(또는 fallback X-User) 기준."""
    uid = getattr(g, "px_uid", None)
    if uid:
        return uid[:80]
    return (request.cookies.get(UID_COOKIE) or request.headers.get("X-User") or "local")[:80]


def user_id():
    # 예전 이름 유지 — 모든 저장/조회는 방문자별 current_user() 로 분리된다.
    return current_user()


def collection_summary(con, user):
    doc = cards_doc()
    pool = doc["pool"]
    by_id = {c["id"]: c for c in pool}
    rows = con.execute(
        "SELECT card_id, qty, first_at, last_at FROM owned WHERE user=? ORDER BY last_at DESC",
        (user,),
    ).fetchall()
    owned_cards = []
    total_value = 0
    for cid, qty, first_at, last_at in rows:
        c = by_id.get(cid)
        if not c:
            continue
        value = c["est_price_krw"] * qty
        total_value += value
        owned_cards.append(
            {
                "id": cid,
                "name": c["name"],
                "number": c["number"],
                "rarity": c["rarity"],
                "image": c.get("image"),
                "atlas": c.get("atlas"),
                "pos": c.get("pos"),
                "qty": qty,
                "est_price_krw": c["est_price_krw"],
                "value_krw": value,
                "first_at": first_at,
                "last_at": last_at,
            }
        )
    history = [
        {"date": r[0], "pack_id": r[1], "mode": r[2]}
        for r in con.execute(
            "SELECT date, pack_id, mode FROM opens WHERE user=? ORDER BY id DESC LIMIT 8",
            (user,),
        ).fetchall()
    ]
    practice_count = con.execute(
        "SELECT COUNT(*) FROM opens WHERE user=? AND mode='practice'", (user,)
    ).fetchone()[0]
    today = kst_today().isoformat()
    opened_today_count = con.execute(
        "SELECT COUNT(*) FROM opens WHERE user=? AND date=? AND mode='daily'",
        (user, today),
    ).fetchone()[0]
    opened_today = opened_today_count >= DAILY_PACK_LIMIT
    return {
        "unique_count": len(owned_cards),
        "pool_total": len(pool),
        "total_qty": sum(c["qty"] for c in owned_cards),
        "total_value_krw": total_value,
        "owned": owned_cards,
        "history": history,
        "practice_count": practice_count,
        "today": today,
        "today_daily_opened": opened_today,
        "today_daily_count": opened_today_count,
        "today_daily_limit": DAILY_PACK_LIMIT,
    }


# ---------------------------------------------------------------- /api/load
_PACK_META_KEYS = ("id", "name", "code", "tagline", "theme", "theme2", "series", "released", "image")


def pack_meta(p):
    """/api/load 에 싣는 팩 메타(슬롯·확률표·pool 제외). 상세는 /api/catalog."""
    return {k: p[k] for k in _PACK_META_KEYS if k in p}


@app.get("/api/load")
def api_load():
    doc = cards_doc()
    places = places_doc()
    day = kst_today()
    src_pool = doc["pool"]
    pool_slice = src_pool[:30]
    payload = {
        "service": "pokedex-web",
        "updated_at": doc["updated_at"],
        "checked_at": doc["checked_at"],
        "fx_jpy_krw": doc["fx_jpy_krw"],
        "fx_note": doc["fx_note"],
        "sources": doc["sources"],
        "notes": doc.get("notes", ""),
        "atlas": doc.get("atlas"),
        "grade_meta": doc.get("grade_meta"),
        "server_date": day.isoformat(),
        "daily_pack_id": daily_pack_id(day),
        "daily_pack_limit": DAILY_PACK_LIMIT,
        "daily_rule": f"오늘의 정식 팩은 하루 {DAILY_PACK_LIMIT}회 무료(도감 기록), 연습 시뮬레이터는 횟수 제한 없이 기록 분리",
        "cards": doc["cards"][:18],
        "cards_partial": len(doc["cards"]) > 18,
        "total_cards_count": len(doc["cards"]),
        # 응답 64KB 제한: 팩은 메타만, pool 은 앞 30장만 싣고 상세는 /api/catalog 에서 합친다.
        "pool": pool_slice,
        "pool_partial": len(src_pool) > len(pool_slice),
        "packs": [pack_meta(p) for p in doc["packs"]],
        "packs_detail": False,
        "pool_total": doc["pool_total"],
        "places_meta": {
            "updated_at": places["updated_at"],
            "source": places["source"],
            "disclaimer": places["disclaimer"],
        },
        "regions": places.get("regions", []),
        "places": places["places"][:20],
        "places_partial": len(places["places"]) > 20,
        "total_places_count": len(places["places"]),
    }
    return jsonify(payload)


def _price_compact(p):
    """시세 도감 응답용 압축 가격 객체 — 검색 URL 대신 실제 매물/상품 링크(link) 하나만 싣는다."""
    if not isinstance(p, dict):
        return {}
    out = {k: p[k] for k in ("krw", "jpy", "note") if p.get(k) is not None}
    link = p.get("listing_url") or p.get("url")
    if link:
        out["link"] = link
    return out


def _catalog_card(c):
    """192KB 제한 대응: 카드 상세 응답에서 중복 필드(별칭·긴 검색 URL)를 덜어낸다."""
    out = {k: v for k, v in c.items() if k not in ("prices", "aliases")}
    out["prices"] = {k: _price_compact(v) for k, v in c.get("prices", {}).items()}
    return out


@app.get("/api/catalog")
def api_catalog():
    doc = cards_doc()
    places = places_doc()
    return jsonify({
        "cards": [_catalog_card(c) for c in doc["cards"]],
        "places": places["places"],
        "pool": doc["pool"],
        "packs": doc["packs"],
        "pool_total": doc["pool_total"],
        "atlas": doc.get("atlas"),
        "daily_pack_id": daily_pack_id(),
        "grade_meta": doc.get("grade_meta"),
        "fx_usd_krw": doc.get("fx_usd_krw"),
    })


# ---------------------------------------------------------------- /api/price
def _local_match(q):
    """로컬 DB(시세 도감 100종 + 팩 카드풀)에서 카드명/영문/번호/세트명 검색."""
    qn = (q or "").strip().lower().replace(" ", "")
    if not qn:
        return [], []
    doc = cards_doc()
    tokens = [t for t in qn.replace("#", "").split() if t] or [qn]

    def hit(text):
        t = (text or "").lower().replace(" ", "")
        return any(tok in t for tok in tokens) or qn in t

    dex_hits = []
    for c in doc["cards"]:
        hay = " ".join(
            [c["name"], c.get("card_name", ""), c["number"], c["set"], " ".join(c.get("aliases", []))]
        )
        if hit(hay):
            dex_hits.append(
                {
                    "id": c["id"],
                    "name": c["name"],
                    "card_name": c["card_name"],
                    "number": c["number"],
                    "set": c["set"],
                    "rarity": c["rarity"],
                    "atlas": c.get("atlas"),
                    "pos": c.get("pos"),
                    "official_id": c.get("official_id"),
                    "prices": {k: _price_compact(v) for k, v in c["prices"].items()},
                    "lowest_krw": c["lowest_krw"],
                    "psa10_krw": c.get("psa10_krw"),
                    "brg10_krw": c.get("brg10_krw"),
                    "grade_edition": c.get("grade_edition"),
                    "grade_source": c.get("grade_source"),
                    "grade_url": c.get("grade_url"),
                    "psa10_orig": c.get("psa10_orig"),
                }
            )
    dex_ids = {c["id"] for c in dex_hits}
    pool_hits = []
    for c in doc["pool"]:
        if c["id"] in dex_ids:
            continue
        hay = " ".join([c["name"], c["number"], c["rarity"]])
        if hit(hay):
            pool_hits.append(
                {
                    "id": c["id"],
                    "name": c["name"],
                    "number": c["number"],
                    "rarity": c["rarity"],
                    "image": c.get("image"),
                    "atlas": c.get("atlas"),
                    "pos": c.get("pos"),
                    "est_price_krw": c["est_price_krw"],
                }
            )
    return dex_hits[:16], pool_hits[:16]


def _live_bunjang(q):
    """번개장터 실시간 조회 (글로벌 번개장터 JSON-LD 경유, 타임아웃 5초). 실패해도 예외를 밖으로 던지지 않는다."""
    q = (q or "").strip()[:60]
    if not q:
        return {"ok": False, "code": "empty", "message": "검색어가 비어 있습니다."}
    url = "https://globalbunjang.com/search"
    params = {"q": q, "sort": "PRICE_ASC"}
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9",
    }
    try:
        r = requests.get(url, params=params, headers=headers, timeout=5)
        if r.status_code != 200:
            return {
                "ok": False,
                "code": "http_%d" % r.status_code,
                "message": "번개장터 실시간 검색 응답 오류(HTTP %d)." % r.status_code,
            }
        lds = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', r.text, re.S)
        elems = []
        for ld in lds:
            if "SearchResultsPage" not in ld and "Product" not in ld:
                continue
            try:
                d = json.loads(ld)
            except Exception:
                continue
            if isinstance(d, dict):
                me = d.get("mainEntity")
                if isinstance(me, dict) and isinstance(me.get("itemListElement"), list):
                    elems = me["itemListElement"]
                    break
        fx = float(cards_doc().get("fx_usd_krw") or 1342.87)
        listings = []
        for el in elems:
            it = el.get("item") if isinstance(el, dict) else None
            if not isinstance(it, dict):
                continue
            offers = it.get("offers") or {}
            avail = str(offers.get("availability") or "")
            if avail and "InStock" not in avail:
                continue
            try:
                usd = float(str(offers.get("price") or "0").replace(",", ""))
            except Exception:
                usd = 0.0
            if usd <= 0:
                continue
            price = int(round((usd * fx) / 100.0) * 100)
            gurl = str(it.get("url") or "")
            m = re.search(r"/product/(\d+)", gurl)
            pid = m.group(1) if m else ""
            listings.append(
                {
                    "pid": pid,
                    "title": str(it.get("name") or "")[:120],
                    "price": price,
                    "url": ("https://m.bunjang.co.kr/products/%s" % pid) if pid else gurl,
                }
            )
        listings = [x for x in listings if x["price"] > 0][:12]
        if not listings:
            return {"ok": True, "count": 0, "listings": [], "min_price": None, "avg_price": None}
        prices = sorted(x["price"] for x in listings)
        return {
            "ok": True,
            "count": len(listings),
            "min_price": prices[0],
            "avg_price": int(round(sum(prices) / len(prices))),
            "median_price": prices[len(prices) // 2],
            "listings": listings,
        }
    except requests.exceptions.Timeout:
        return {"ok": False, "code": "timeout", "message": "번개장터 실시간 조회가 5초 안에 끝나지 않았습니다."}
    except Exception as e:
        return {"ok": False, "code": "error", "message": "번개장터 실시간 조회 실패: %s" % str(e)[:120]}


_OFFICIAL_H = {
    "User-Agent": UA,
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://pokemoncard.co.kr/cards",
    "Origin": "https://pokemoncard.co.kr",
    "X-Requested-With": "XMLHttpRequest",
}


def _official_detail(cn):
    """공식 카드 상세 페이지에서 이름·번호·레어도·세트·이미지 경로 추출."""
    try:
        r = requests.get(
            "https://pokemoncard.co.kr/cards/detail/%s" % cn,
            headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"},
            timeout=4,
        )
        if r.status_code != 200:
            return None
        h = r.text
        t = re.search(r'<span class="card-hp title">([^<]*)</span>', h)
        p = re.search(r'<span class="p_num">([^<]*)(?:<span id="no_wrap_by_admin">([^<]*)</span>)?', h)
        st = re.search(r'class="search_href">([^<]*)</a>', h)
        im = re.search(r'<img src="([^"]+)" class="feature_image"', h)
        if not t:
            return None
        img = ""
        if im:
            src = im.group(1)
            m = re.search(r"data/(wmimages/[^\"?]+(?:\?w=\d+)?)", src)
            if m:
                img = m.group(1)
        return {
            "card_num": cn,
            "name": t.group(1).strip(),
            "number": p.group(1).strip() if p else "",
            "rarity": (p.group(2).strip() if p and p.group(2) else ""),
            "set": st.group(1).strip() if st else "",
            "img": img,
            "detail_url": "https://pokemoncard.co.kr/cards/detail/%s" % cn,
        }
    except Exception:
        return None


def _live_official(q):
    """포켓몬코리아 공식 카드 DB 실시간 검색 (세션 쿠키 필요)."""
    q = (q or "").strip()[:60]
    if not q:
        return {"ok": False, "message": "검색어가 비어 있습니다."}
    try:
        s = requests.Session()
        s.get("https://pokemoncard.co.kr/cards", headers={"User-Agent": UA}, timeout=4)
        r = s.post(
            "https://pokemoncard.co.kr/v2/ajax2_dev2",
            data={"action": "search_text_cards", "search_text": q, "search_params": "all", "limit": "0"},
            headers=_OFFICIAL_H,
            timeout=4,
        )
        j = r.json()
        res = j.get("result") or {}
        rows = list(res.values()) if isinstance(res, dict) else list(res or [])
        cand = []
        for it in rows[:10]:
            cn = it.get("CardNum")
            if cn and cn not in cand:
                cand.append(cn)
        items = []
        if cand:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=6) as ex:
                for d in ex.map(_official_detail, cand):
                    if d:
                        items.append(d)
        return {"ok": True, "count": len(items), "items": items[:8]}
    except requests.exceptions.Timeout:
        return {"ok": False, "message": "공식 카드 도감 조회가 4초 안에 끝나지 않았습니다."}
    except Exception as e:
        return {"ok": False, "message": "공식 카드 도감 실시간 조회 실패: %s" % str(e)[:100]}


def _live_snk(q):
    """스니덩(SNKRDUNK) 실시간 검색 — 상품 타일 라벨/가격 파싱."""
    q = (q or "").strip()[:60]
    if not q:
        return {"ok": False, "message": "검색어가 비어 있습니다."}
    try:
        r = requests.get(
            "https://snkrdunk.com/search",
            params={"keywords": q, "brandIds": "pokemon"},
            headers={"User-Agent": UA, "Accept-Language": "ja-JP,ja;q=0.9"},
            timeout=4,
        )
        if r.status_code != 200:
            return {"ok": False, "message": "스니덩 검색 응답 오류(HTTP %d)" % r.status_code}
        import html as H2
        raw = re.findall(r'<a href="(https://snkrdunk\.com/[^"]+)"[^>]*aria-label="([^"]+)"', r.text)
        fx = float(cards_doc().get("fx_jpy_krw") or 8.33)
        seen = set()
        items = []
        for href, label in raw:
            label = H2.unescape(label)
            m = re.match(r"^(.*?)\s*-\s*¥([\d,]+)$", label)
            if not m:
                continue
            name = m.group(1).strip()
            price = int(m.group(2).replace(",", ""))
            url = re.sub(r"/used/\d+$", "", href)
            if not price or url in seen:
                continue
            seen.add(url)
            items.append({"name": name[:90], "price": price, "krw": int(round((price * fx) / 100.0) * 100), "url": url})
        items.sort(key=lambda x: x["price"])
        return {"ok": True, "count": len(items), "items": items[:8]}
    except requests.exceptions.Timeout:
        return {"ok": False, "message": "스니덩 검색이 4초 안에 끝나지 않았습니다."}
    except Exception as e:
        return {"ok": False, "message": "스니덩 실시간 조회 실패: %s" % str(e)[:100]}


@app.get("/api/price")
def api_price():
    q = (request.args.get("q") or "").strip()[:60]
    dex_hits, pool_hits = _local_match(q)
    live = {"ok": False, "code": "empty", "message": "검색어를 입력해 주세요."}
    official = {"ok": False, "message": "검색어를 입력해 주세요."}
    snk = {"ok": False, "message": "검색어를 입력해 주세요."}
    if q:
        # 실패해도 로컬 시세로 답한다. 실패는 숨기지 않고 ok=false 로 함께 내려준다.
        official = _live_official(q)
        snk = _live_snk(q)
        live = _live_bunjang(q)
    bq = requests.utils.quote(q or "")
    return jsonify(
        {
            "query": q,
            "checked_at": cards_doc()["checked_at"],
            "live": live,
            "official": official,
            "snkrdunk": snk,
            "local": {"dex": dex_hits, "pool": pool_hits, "dex_count": len(dex_hits), "pool_count": len(pool_hits)},
            "links": {
                "bunjang": "https://m.bunjang.co.kr/search/products?q=" + bq + BUNJANG_SOLDOUT_PARAM,
                "kream": "https://kream.co.kr/search?keyword=" + bq,
                "snkrdunk": "https://snkrdunk.com/search?keywords=" + bq,
                "mercari": "https://jp.mercari.com/search?keyword=" + bq,
            },
            "bunjang_search_url": "https://m.bunjang.co.kr/search/products?q=" + bq + BUNJANG_SOLDOUT_PARAM,
            "kream_search_url": "https://kream.co.kr/search?keyword=" + bq,
            "snkrdunk_search_url": "https://snkrdunk.com/search?keywords=" + bq,
            "guide": (
                "1) 로컬 100종 시세 도감 + 팩 카드풀 검색 → 2) 포켓몬코리아 공식 카드 도감 실시간 검색 → "
                "3) 스니덩 실시간 검색 → 4) 번개장터 실시간(가능 시) → 5) 번개장터·KREAM·스니덩·메루카리 검색 링크 순으로 보여줍니다."
            ),
        }
    )


_IMG_RE = re.compile(r"^wmimages/[A-Za-z0-9_./\-]+\.(?:png|webp|jpg)(?:\?[A-Za-z0-9_=&]+)?$")


@app.get("/api/official-feed")
def api_official_feed():
    """포켓몬코리아 공식 카드 도감 무한 스크롤 피드 (12장씩 페이지네이션)."""
    try:
        offset = max(0, int(request.args.get("offset") or 0))
    except Exception:
        offset = 0
    limit = 12
    page_base = (offset // 30) * 30
    in_page_idx = offset % 30
    try:
        s = requests.Session()
        s.get("https://pokemoncard.co.kr/cards", headers={"User-Agent": UA}, timeout=4)
        rows = []
        r = s.post(
            "https://pokemoncard.co.kr/v2/ajax2_dev2",
            data={"action": "search_text_cards", "search_text": "", "search_params": "all", "limit": str(page_base)},
            headers=_OFFICIAL_H,
            timeout=4,
        )
        res = r.json().get("result") or {}
        batch = list(res.values()) if isinstance(res, dict) else list(res or [])
        rows.extend(batch[in_page_idx:])
        if len(rows) < limit and len(batch) == 30:
            r2 = s.post(
                "https://pokemoncard.co.kr/v2/ajax2_dev2",
                data={"action": "search_text_cards", "search_text": "", "search_params": "all", "limit": str(page_base + 30)},
                headers=_OFFICIAL_H,
                timeout=4,
            )
            res2 = r2.json().get("result") or {}
            batch2 = list(res2.values()) if isinstance(res2, dict) else list(res2 or [])
            rows.extend(batch2)
        rows = rows[:limit]
        cand = []
        fallback_img = {}
        for it in rows:
            cn = it.get("CardNum")
            if cn and cn not in cand:
                cand.append(cn)
                if it.get("feature_image"):
                    fallback_img[cn] = it["feature_image"]
        items = []
        if cand:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=12) as ex:
                for d in ex.map(_official_detail, cand):
                    if d:
                        if not d.get("img") and fallback_img.get(d["card_num"]):
                            d["img"] = fallback_img[d["card_num"]]
                        bq = requests.utils.quote("%s %s" % (d["name"], d["number"]))
                        d["links"] = {
                            "bunjang": "https://m.bunjang.co.kr/search/products?q=" + bq + BUNJANG_SOLDOUT_PARAM,
                            "kream": "https://kream.co.kr/search?keyword=" + bq,
                            "snkrdunk": "https://snkrdunk.com/search?keywords=" + bq,
                            "mercari": "https://jp.mercari.com/search?keyword=" + bq,
                        }
                        items.append(d)
        return jsonify({"ok": True, "offset": offset, "next_offset": offset + len(rows), "has_more": len(rows) == limit, "items": items})
    except Exception as e:
        return jsonify({"ok": False, "offset": offset, "items": [], "message": "공식 도감 피드 조회 실패: %s" % str(e)[:100]}), 200


@app.get("/api/cardimg")
def api_cardimg():
    """공식 카드 도감 이미지 프록시 (pokemoncard.co.kr wmimages 경로만 허용, 192KB 제한 대응 리사이즈)."""
    u = (request.args.get("u") or "").strip()
    if not _IMG_RE.match(u) or ".." in u:
        abort(404)
    url = "https://pokemoncard.co.kr/public-assets/home/data/cards.image_www/data/" + u
    try:
        r = requests.get(
            url,
            headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9", "Referer": "https://pokemoncard.co.kr/"},
            timeout=6,
        )
    except Exception:
        abort(502)
    if r.status_code != 200 or not r.content:
        abort(404)
    data = r.content
    ctype = r.headers.get("Content-Type") or "image/webp"
    try:
        import io
        from PIL import Image

        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        if w > 260:
            nh = max(1, int(h * 260 / w))
            im = im.resize((260, nh), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=80, optimize=True)
        data = buf.getvalue()
        ctype = "image/jpeg"
    except Exception:
        pass
    return Response(data, mimetype=ctype, headers={"Cache-Control": "public, max-age=86400"})


# ---------------------------------------------------------------- /api/open-pack
def _draw_card(rng, table, pool_by_rarity):
    """슬롯 확률표(table)에 따라 레어도를 뽑고, 해당 레어도 풀에서 카드 1장을 고른다."""
    r = rng.random()
    acc = 0.0
    picked = table[-1][0]
    for rarity, w in table:
        acc += w
        if r <= acc:
            picked = rarity
            break
    cands = pool_by_rarity.get(picked) or pool_by_rarity.get(table[-1][0]) or []
    return rng.choice(cands)


@app.post("/api/open-pack")
def api_open_pack():
    body = request.get_json(silent=True) or {}
    pack_id = str(body.get("pack_id") or "").strip()
    mode = str(body.get("mode") or "practice").strip()
    if mode not in ("daily", "practice"):
        return jsonify({"ok": False, "code": "bad_mode", "message": "mode 는 daily 또는 practice 여야 합니다."}), 400

    doc = cards_doc()
    packs = {p["id"]: p for p in doc["packs"]}
    if pack_id not in packs:
        return jsonify({"ok": False, "code": "bad_pack", "message": "알 수 없는 팩입니다.", "packs": list(packs)}), 400

    pack = packs[pack_id]
    pool_by_id = {c["id"]: c for c in doc["pool"]}
    pool_by_rarity = {}
    for cid in pack["pool"]:
        c = pool_by_id.get(cid)
        if c:
            pool_by_rarity.setdefault(c["rarity"], []).append(c)

    user = user_id()
    today = kst_today().isoformat()
    con = db()
    try:
        if mode == "daily":
            prev_cnt = con.execute(
                "SELECT COUNT(*) FROM opens WHERE user=? AND date=? AND mode='daily'",
                (user, today),
            ).fetchone()[0]
            if prev_cnt >= DAILY_PACK_LIMIT:
                return (
                    jsonify(
                        {
                            "ok": False,
                            "code": "already_opened",
                            "message": f"오늘의 정식 팩 {DAILY_PACK_LIMIT}회를 모두 열었어요! 연습 시뮬레이터에서는 계속 즐길 수 있어요.",
                            "date": today,
                            "collection": collection_summary(con, user),
                        }
                    ),
                    409,
                )

        rng = random.SystemRandom()
        drawn = []
        for slot in pack["slots"]:
            c = _draw_card(rng, slot["table"], pool_by_rarity)
            drawn.append((slot["label"], c))

        # SWSH LEGEND BONUS: 극희박 확률(rate)로 마지막 슬롯이 소드&실드 레전드 카드로 대체된다.
        bonus = pack.get("bonus") or {}
        if bonus.get("pool") and drawn:
            try:
                brate = float(bonus.get("rate") or 0)
            except Exception:
                brate = 0.0
            if brate > 0 and rng.random() < brate:
                bc = pool_by_id.get(rng.choice(bonus["pool"]))
                if bc:
                    drawn[-1] = (bonus.get("label") or "LEGEND BONUS", bc)

        owned_before = {
            r[0] for r in con.execute("SELECT card_id FROM owned WHERE user=?", (user,)).fetchall()
        }
        now = datetime.now(KST).isoformat(timespec="seconds")
        cards_out = []
        for label, c in drawn:
            is_new = c["id"] not in owned_before
            if mode == "daily":
                row = con.execute(
                    "SELECT qty FROM owned WHERE user=? AND card_id=?", (user, c["id"])
                ).fetchone()
                if row:
                    con.execute(
                        "UPDATE owned SET qty=qty+1, last_at=? WHERE user=? AND card_id=?",
                        (now, user, c["id"]),
                    )
                else:
                    con.execute(
                        "INSERT INTO owned(user, card_id, qty, first_at, last_at) VALUES(?,?,1,?,?)",
                        (user, c["id"], now, now),
                    )
                    owned_before.add(c["id"])
            cards_out.append(
                {
                    "id": c["id"],
                    "name": c["name"],
                    "number": c["number"],
                    "rarity": c["rarity"],
                    "image": c.get("image"),
                    "atlas": c.get("atlas"),
                    "pos": c.get("pos"),
                    "est_price_krw": c["est_price_krw"],
                    "slot": label,
                    "is_new": bool(is_new) if mode == "daily" else False,
                }
            )

        con.execute(
            "INSERT INTO opens(user, date, pack_id, mode, created_at, payload) VALUES(?,?,?,?,?,?)",
            (
                user,
                today,
                pack_id,
                mode,
                now,
                json.dumps([x["id"] for x in cards_out], ensure_ascii=False),
            ),
        )
        con.commit()
        summary = collection_summary(con, user)
    finally:
        con.close()

    return jsonify(
        {
            "ok": True,
            "mode": mode,
            "pack_id": pack_id,
            "pack_name": pack["name"],
            "date": today,
            "cards": cards_out,
            "saved_to_collection": mode == "daily",
            "collection": summary,
        }
    )


# ---------------------------------------------------------------- /api/collection
@app.get("/api/collection")
def api_collection():
    con = db()
    try:
        summary = collection_summary(con, user_id())
    finally:
        con.close()
    doc = cards_doc()
    summary["today_daily_pack_id"] = daily_pack_id()
    summary["pool"] = [
        {
            "id": c["id"],
            "name": c["name"],
            "number": c["number"],
            "rarity": c["rarity"],
            "image": c.get("image"),
            "atlas": c.get("atlas"),
            "pos": c.get("pos"),
            "est_price_krw": c["est_price_krw"],
        }
        for c in doc["pool"]
    ]
    return jsonify(summary)


# ---------------------------------------------------------------- privacy
PRIVACY_HTML = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>개인정보처리방침 · 포켓몬 카드 도감</title>
<style>
  :root{color-scheme:dark}
  *{box-sizing:border-box}
  body{margin:0; background:#0f172a; color:#eef3fc; font-family:Pretendard, "Apple SD Gothic Neo", "Noto Sans KR", sans-serif; line-height:1.65}
  .wrap{max-width:760px; margin:0 auto; padding:28px 18px 64px}
  .top{display:flex; align-items:center; gap:10px; margin-bottom:18px}
  .dot{width:14px; height:14px; border-radius:50%; background:#38bdf8; box-shadow:0 0 12px #38bdf8}
  h1{font-size:22px; margin:0}
  h2{font-size:16px; margin:26px 0 8px; color:#a3e635}
  p, li{font-size:14px; color:#cfd9ee}
  ul{padding-left:20px; margin:6px 0}
  .card{background:#131c2e; border:1px solid #293a58; border-radius:14px; padding:18px 18px 8px}
  a{color:#7dd3fc}
  .back{display:inline-flex; align-items:center; min-height:42px; padding:0 14px; border-radius:10px; background:#1c92e6; color:#03182b; font-weight:800; text-decoration:none; margin-top:22px}
  .fine{font-size:12px; color:#93a4c4}
</style>
</head>
<body>
<div class="wrap">
  <div class="top"><span class="dot"></span><h1>개인정보처리방침</h1></div>
  <div class="card">
    <p>포켓몬 카드 도감(이하 “서비스”)은 회원가입·로그인 없이 누구나 이용할 수 있는 공개 웹앱입니다. 서비스는 이용자의 개인정보를 수집하지 않습니다.</p>

    <h2>1. 수집하는 개인정보 — 없음</h2>
    <p>이름, 이메일, 전화번호, 주소, 위치, 기기 식별자 등 개인을 식별할 수 있는 정보를 일체 수집하지 않습니다. 광고·분석 도구(예: Google Analytics)나 추적 쿠키도 사용하지 않습니다.</p>

    <h2>2. 쿠키 (px_uid)</h2>
    <p>방문자마다 ‘내 도감’과 ‘하루 3회 정식 팩’ 횟수를 분리하기 위해, 무작위로 생성한 UUID를 담은 <b>px_uid</b> 쿠키를 브라우저에 저장합니다. 이 값은 개인정보가 아니며 방문자를 구분하는 용도로만 쓰입니다(최대 2년 보관, HttpOnly). 브라우저에서 쿠키를 삭제하면 새 방문자로 처리되어 이전 도감 기록을 이어서 볼 수 없습니다.</p>

    <h2>3. 브라우저 로컬 저장소(localStorage)</h2>
    <p>선택한 모드·팩, 마지막 팩 열기 기록, 기기에서 임시로 보여주는 도감 기록 등 화면 설정값을 이용자의 브라우저에만 저장합니다. 이 값들은 서버로 전송되지 않으며, 브라우저의 사이트 데이터 삭제로 언제든 지울 수 있습니다.</p>

    <h2>4. 서버에 저장되는 기록</h2>
    <p>팩 열기 기록(날짜·팩 종류·모드·뽑은 카드 목록)과 보유 카드 수량을 서버의 데이터베이스(SQLite)에 무작위 방문자 ID와 연결해 저장합니다. 개인정보와는 연결되지 않으며, 서비스 운영·도감 기능 제공 목적으로만 사용합니다.</p>

    <h2>5. 외부 서비스 연결</h2>
    <p>시세 검색을 실행하면 입력한 검색어만 포켓몬코리아 공식 카드 도감, SNKRDUNK, 번개장터(글로벌 번개장터)로 전달되어 결과를 조회합니다. 검색어에 개인정보를 입력하지 마세요. 화면의 링크를 눌러 이동하는 외부 사이트(번개장터·KREAM·SNKRDUNK·메루카리·포켓몬코리아·OpenStreetMap 등)에는 각 사업자의 개인정보처리방침이 적용됩니다.</p>

    <h2>6. 이용자의 권리</h2>
    <p>쿠키와 브라우저 저장소를 삭제해 기기에 저장된 데이터를 언제든 지울 수 있습니다. 서비스에는 계정이 없으므로 별도의 회원 탈퇴 절차가 없습니다.</p>

    <p class="fine">본 방침은 2026년 12월 20일부터 적용됩니다. 서비스 내용이 바뀌면 이 페이지를 통해 안내합니다.</p>
  </div>
  <a class="back" href="/">← 포켓몬 카드 도감으로 돌아가기</a>
</div>
</body>
</html>
"""


@app.get("/privacy")
def privacy():
    return Response(PRIVACY_HTML, mimetype="text/html")


# ---------------------------------------------------------------- page
@app.get("/")
def index():
    resp = send_from_directory(BASE_DIR, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/assets/<path:filename>")
def assets(filename):
    return send_from_directory(os.path.join(BASE_DIR, "assets"), filename)


if __name__ == "__main__":
    # 로컬 실행: python app.py  (PORT 환경변수가 있으면 그 포트, 없으면 5057)
    port = int(os.environ.get("PORT", "5057"))
    host = os.environ.get("HOST", "127.0.0.1")
    app.run(host=host, port=port, debug=False)
