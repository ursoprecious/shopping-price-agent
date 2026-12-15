"""가격 수집 — 9주차 1교시 (requests + BeautifulSoup, 키 불필요)

다나와 검색      : 검색어 → 상품 목록(이름 · 최저가 · 판매처 수 · 스펙)
다나와 상품 페이지 : prod.danawa.com/info/?pcode=… → 그 상품 하나의 최저가
알라딘 상품 페이지 : og:price 메타 태그

⚠ 다나와는 화면을 새로 만들어 강의 노트북의 선택자(`ul.product_list > li.prod_item`, `p.price_sect a strong`)로는
   상품이 0개 나옵니다 (2026-10-30 확인). 지금은 페이지 안의 Next.js 데이터(self.__next_f)에 상품이 들어 있어
   거기서 productSeq · productName · minPriceNumber · mobileDesc 를 읽습니다. minPriceNumber 가 상세 페이지의
   '최저가 N원'과 같은 값인 것을 확인했습니다. 다나와가 또 바꾸면 깨집니다 — `_점검.py` [3] 이 먼저 알려 줍니다.
⚠ YES24 는 첫 요청에 가격 칸이 없는 화면을 주고, 다시 요청하면 응답하지 않았습니다 (봇 차단으로 보임). 지원하지 않습니다.

스크래핑 예절 (교안 22 '스크래핑 시 주의사항'): 같은 상품은 최소 1시간 간격, 요청 사이 2초 쉼 (agent.py · store.py)
"""
import json
import os
import re
from urllib.parse import parse_qs, quote, urlparse

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
H = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"}
# 2026-12-02 가상 가격 시연 모드 (demo_prices.py) — 켜지면 다나와 · 알라딘에 요청하지 않고 지어낸 더미 상품 · 가격을 씀
DEMO = os.getenv("SHOP_PRICE_DEMO") == "1"
DEMO_URL_MSG = "가상 가격 시연 모드에서는 상품 주소로 가격을 읽지 않습니다. 상품 이름이나 부탁 문장으로 넣어 주세요."


def _firecrawl_key():
    """Firecrawl 키 찾기: .env 의 FIRECRAWL_API_KEY, 없으면 홈 폴더의 .firecrawl_key 파일"""
    k = os.getenv("FIRECRAWL_API_KEY", "").strip()
    if not k:
        f = os.path.join(os.path.expanduser("~"), ".firecrawl_key")
        k = open(f, encoding="utf-8").read().strip() if os.path.exists(f) else ""
    return k


# 2026-12-15 다나와가 이 PC 의 직접 요청(requests · headless 크로미움)을 403 으로 막음 (12-02 부터).
# 사용자 요청으로, 다나와가 403 을 낼 때만 같은 페이지를 Firecrawl(사용자 무료 계정, ~/.firecrawl_key)로 받아 옴.
# 한 번에 1 크레딧. SHOP_FIRECRAWL=0 이면 끔. 남은 크레딧은 Firecrawl 대시보드에서.
FIRECRAWL_USED = []


def _via_firecrawl(url):
    """다나와가 직접 요청을 막을 때(403)만 Firecrawl 로 대신 받아 HTML 을 돌려줌. 키가 없거나 끄면 None"""
    key = _firecrawl_key()
    if not key or os.getenv("SHOP_FIRECRAWL") == "0":
        return None
    r = requests.post("https://api.firecrawl.dev/v2/scrape", timeout=90,
                      headers={"Authorization": f"Bearer {key}"},
                      json={"url": url, "formats": ["rawHtml"], "maxAge": 0, "onlyMainContent": False})
    r.raise_for_status()
    d = r.json().get("data") or {}
    code = (d.get("metadata") or {}).get("statusCode")
    if code and int(code) >= 400:
        raise requests.HTTPError(f"Firecrawl 로 받아도 {code}: {url}")
    FIRECRAWL_USED.append(url)
    return d.get("rawHtml") or ""


def _get(url, referer):
    """페이지 받기 — 다나와가 403 으로 막으면 Firecrawl 로 한 번 더 시도"""
    r = requests.get(url, headers=H | {"Referer": referer}, timeout=20)
    if r.status_code == 403 and "danawa.com" in url:
        html = _via_firecrawl(url)
        if html:
            return html
    r.raise_for_status()
    return r.text


def _flight(html):
    """Next.js 가 페이지에 심어 둔 데이터(self.__next_f.push([1,"…"]))를 이어 붙여 풂"""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html, re.S)
    return "".join(json.loads('"' + c + '"') for c in chunks)


def _field(seg, key, dec=json.JSONDecoder()):
    """Next.js 데이터 글자에서 "key": 뒤의 JSON 값 하나만 읽기"""
    m = re.search(rf'"{key}":', seg)
    if not m:
        return None
    try:
        return dec.raw_decode(seg, m.end())[0]
    except ValueError:
        return None


def _clean(s):
    """HTML 태그와 겹친 띄어쓰기를 지운 글자"""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(s or ""))).strip()


def danawa_search(query, limit=40):
    """[{pcode, name, price, shops, spec, maker, url}] — 다나와가 보여 주는 순서 그대로, 같은 상품은 한 번"""
    if DEMO:
        from tools import demo_prices
        return demo_prices.search(query, limit)
    data = _flight(_get(f"https://search.danawa.com/dsearch.php?query={quote(query)}&tab=main",
                        "https://www.danawa.com/"))
    pos = [m.start() for m in re.finditer(r'"productSeq":', data)]
    out, seen = [], set()
    for i, p in enumerate(pos):
        seg = data[p:pos[i + 1] if i + 1 < len(pos) else p + 20000]
        seq, price, name = _field(seg, "productSeq"), _field(seg, "minPriceNumber"), _field(seg, "productName")
        if not (seq and name and str(price or "").isdigit() and int(price) > 0) or seq in seen:
            continue
        seen.add(seq)
        spec = _field(seg, "mobileDesc") or _field(seg, "desc") or []
        bundle = _clean(_field(seg, "bundleName"))
        # 2026-11-10 배송비 포함 최저가: 다나와 데이터의 postIncludedMinPriceHtml ('<strong>179,000</strong>원').
        # 2026-11-10 실측: MX MASTER 4 최저가 178,980 / 이 값 179,000, 맥북에어15 는 둘 다 2,389,990.
        # 칸 이름과 값(최저가 이상)으로 '배송비 포함'이라 읽은 것이고 다나와 문서로 확인한 것은 아닙니다.
        ship = re.sub(r"\D", "", _clean(_field(seg, "postIncludedMinPriceHtml")))
        ship = int(ship) if ship.isdigit() and int(price) <= int(ship) <= int(price) * 1.5 else None
        out.append({"pcode": str(seq), "name": _clean(name) + (f" ({bundle})" if bundle else ""), "price": int(price),
                    "price_ship": ship, "shops": int(_field(seg, "shopCount") or 0), "maker": _clean(_field(seg, "makerName")),
                    "spec": " / ".join(_clean(x) for x in spec if _clean(x)),
                    "url": f"https://prod.danawa.com/info/?pcode={seq}"})
        if len(out) >= limit:
            break
    return out


def danawa_product(url_or_pcode):
    """다나와 상품 주소(또는 pcode)로 그 상품의 최저가 · 이름 · 판매처 수 읽기"""
    if DEMO:
        raise ValueError(DEMO_URL_MSG)
    pcode = str(url_or_pcode)
    if not pcode.isdigit():
        pcode = parse_qs(urlparse(url_or_pcode).query).get("pcode", [""])[0]
    if not pcode.isdigit():
        raise ValueError("다나와 상품 주소에서 pcode 를 찾지 못했습니다")
    url = f"https://prod.danawa.com/info/?pcode={pcode}"
    s = BeautifulSoup(_get(url, "https://www.danawa.com/"), "lxml")
    desc = (s.select_one('meta[property="og:description"]') or {}).get("content", "")
    m = re.search(r"최저가\s*([\d,]+)\s*원", desc)
    if not m:
        raise ValueError("다나와 상품 페이지에서 최저가를 찾지 못했습니다 (판매 종료일 수 있음)")
    title = (s.select_one('meta[property="og:title"]') or {}).get("content", "").replace("[다나와]", "").strip()
    return {"pcode": pcode, "name": _clean(title), "price": int(m.group(1).replace(",", "")), "url": url,
            "shops": None, "spec": ""}


def aladin_product(url):
    """알라딘 상품 주소로 판매가 · 제목 읽기 (meta 태그, 없으면 강의 노트북의 선택자)"""
    if DEMO:
        raise ValueError(DEMO_URL_MSG)
    s = BeautifulSoup(_get(url, "https://www.aladin.co.kr/"), "lxml")
    price = (s.select_one('meta[property="og:price"]') or {}).get("content", "")
    if not str(price).isdigit():  # 강의 노트북의 선택자 (상단 큰 글씨 판매가)
        el = s.select_one(".info_list .Ere_fs24")
        price = re.sub(r"\D", "", el.text) if el else ""
    if not price:
        raise ValueError("알라딘 상품 페이지에서 가격을 찾지 못했습니다")
    title = (s.select_one('meta[property="og:title"]') or {}).get("content", "")
    return {"pcode": None, "name": _clean(title), "price": int(price), "url": url, "shops": None, "spec": ""}


def kind_of(text):
    """사용자가 넣은 것 → 'danawa_product' · 'aladin' · 'search'"""
    t = text.strip()
    if re.match(r"https?://prod\.danawa\.com/", t):
        return "danawa_product"
    if re.match(r"https?://(www\.)?aladin\.co\.kr/", t):
        return "aladin"
    if re.match(r"https?://(www\.)?yes24\.com/", t):
        raise ValueError("YES24 는 봇을 막아 지원하지 않습니다. 같은 책을 알라딘 주소로 넣어 주세요.")
    if t.startswith("http"):
        raise ValueError("지원하는 주소는 다나와 상품(prod.danawa.com) · 알라딘 상품 페이지입니다. 상품 이름으로 검색해 보세요.")
    return "search"
