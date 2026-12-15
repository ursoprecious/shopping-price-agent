"""가격 비교 및 쇼핑 에이전트 — 9주차 (교안 22~24 · 실습\\09\\Agent09.ipynb)

    부탁("맥북프로14 M5, 250만원 아래로 떨어지면 알려줘")
      └▶ ① 해석 (LLM: 검색어 · 목표가 · 포함/제외 낱말  ※ 금액은 코드가 다시 계산해 대조)
           └▶ ② 수집 (다나와 검색 / 다나와 · 알라딘 상품 페이지) ─▶ ③ 걸러 최저가 ─▶ 기록(SQLite)
                └▶ ④ 감지 (목표가 · 금액 · 비율) ─▶ ⑤ 중복 방지 ─▶ ⑥ 알림 (Windows · Slack · 메일)
                └▶ ⑦ 대안 추천 (TF-IDF 코사인 유사도) · 추세 (기울기)

명령줄:
    python src/agent.py add "맥북프로14 M5, 250만원 아래로 떨어지면 알려줘"
    python src/agent.py add "https://prod.danawa.com/info/?pcode=18633203" --target 260000
    python src/agent.py check            # 지켜보는 상품 모두 지금 확인 (작업 스케줄러로 매일 돌리기 좋음)
    python src/agent.py list
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from langchain_core.prompts import PromptTemplate
from pydantic import BaseModel, Field

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
load_dotenv(ROOT / ".env")

from tools import alerts, recommend, sources  # noqa: E402
from tools import llm as llm_tool  # noqa: E402
from tools.store import Store  # noqa: E402

DB = Path(os.getenv("SHOP_DB") or ROOT / "data" / "shop.db")  # SHOP_DB: 시험할 때 따로 쓰는 DB
MIN_INTERVAL = timedelta(hours=1)  # 같은 상품은 1시간 안에 다시 긁지 않음 (교안 22 '스크래핑 시 주의사항')
REQUEST_GAP = 2.0                  # 상품 여러 개를 확인할 때 요청 사이 쉼 (초)
DEFAULT_EXCLUDE = ["중고", "리퍼", "전시", "반품", "케이스", "필름", "파우치",
                   # 통신사 약정가 — 기계값이 아니라 요금제 가입 조건 가격입니다. 2026-11-07 실측:
                   # '갤럭시 S25 울트라 256GB 자급제 … 130만원 이하' 를 등록하자 'SKT 번호이동 완납 408,900원'이
                   # 최저가로 잡혀 목표가 알림이 잘못 나감. 부탁 문장에 이 낱말이 있으면 빼지 않습니다.
                   "번호이동", "기기변경", "완납", "약정"]
MUST_WORDS = ["자급제", "해외구매", "정품"]  # 부탁 문장에 있으면 상품명에도 꼭 있어야 함 (LLM 이 include 에 안 넣은 적 있음)


def default_exclude(text):
    """기본 제외 낱말(파우치 · 리퍼 · 약정 등) 가운데, 부탁 문장에 직접 나온 낱말은 빼고 돌려줌"""
    return [x for x in DEFAULT_EXCLUDE if x not in text]
store = Store(DB)


class WatchRequest(BaseModel):
    """LLM 이 부탁 문장에서 뽑아야 할 칸 (LangChain 구조화 출력의 틀). 금액은 뒤에서 코드가 다시 계산해 대조함"""
    query: str = Field(description="검색어 (모델명 위주)")
    label: str = Field(description="목록에 보일 짧은 이름")
    target_price: Optional[int] = Field(default=None, description="목표가 (원). 없으면 null")
    drop_pct: Optional[float] = Field(default=None, description="N% 떨어지면 알림. 없으면 null")
    drop_abs: Optional[int] = Field(default=None, description="N원 떨어지면 알림. 없으면 null")
    include: List[str] = Field(default_factory=list, description="상품명에 꼭 있어야 할 낱말")
    exclude: List[str] = Field(default_factory=list, description="빼야 할 낱말")


UNIT = {"억": 100_000_000, "천만": 10_000_000, "백만": 1_000_000, "만": 10_000, "천": 1_000}
_N = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"  # 쉼표는 세 자리 구분일 때만 (처음엔 'M5, 250만'을 2,500,005원으로 읽었음)
_U = r"(?:억|천만|백만|만|천)"
MONEY = re.compile(rf"(?<![A-Za-z\d.,])((?:{_N}\s*{_U}\s*)*{_N}\s*{_U}?)\s*(원)?\s*(이하|아래|미만|되면|떨어|내리|하락)?")
TARGET_WORDS, DROP_WORDS = {"이하", "아래", "미만", "되면"}, {"떨어", "내리", "하락"}


def parse_won(text):
    """'250만원' '2,500,000원' '1억 2천만원' '39만 9천원' → [(원, 뒷말)]
    LLM 은 한국어 단위 계산을 틀릴 수 있어 코드가 다시 계산해 대조합니다.
    단위도 '원'도 없는 맨 숫자('17', '256')와 영문자 뒤 숫자('M5', 'S25')는 금액으로 보지 않습니다."""
    out = []
    for m in MONEY.finditer(text):
        parts = re.findall(rf"({_N})\s*({_U})?", m.group(1))
        if not any(u for _, u in parts) and not m.group(2):
            continue
        total = sum(float(n.replace(",", "")) * UNIT.get(u, 1) for n, u in parts)
        if total >= 1000:
            out.append((int(total), m.group(3) or ""))
    return out


def interpret(request, engine=None, model=None):
    """자연어 부탁 → WatchRequest. 금액은 parse_won 결과와 대조해 다르면 코드 값을 씀"""
    llm = llm_tool.make_llm(engine, model, temperature=0)
    tpl = PromptTemplate.from_template((HERE / "prompts" / "parse.txt").read_text(encoding="utf-8"))
    w = (tpl | llm.with_structured_output(WatchRequest, method="json_schema")).invoke({"request": request})
    notes = []
    money = parse_won(request)
    drops = [a for a, tail in money if tail in DROP_WORDS]       # "5만원 내리면" → 하락폭
    targets = [a for a, tail in money if tail not in DROP_WORDS]  # "250만원 아래로" → 목표가
    if drops and w.drop_abs != drops[0]:
        notes.append(f"하락폭: LLM {w.drop_abs} → 코드 계산 {drops[0]:,}원")
        w.drop_abs = drops[0]
    if w.target_price in drops:  # 하락폭을 목표가로 잘못 넣은 경우
        w.target_price = None
    if not targets and w.target_price:  # 글에 금액이 없는데 목표가를 만들어 냄 ('15% 떨어지면' → 목표가 15원, 실측)
        notes.append(f"글에 금액이 없어 LLM 이 만든 목표가 {w.target_price} 를 버림")
        w.target_price = None
    if not drops and w.drop_abs:
        w.drop_abs = None
    if targets and w.target_price != targets[0]:
        notes.append(f"목표가: LLM {w.target_price} → 코드 계산 {targets[0]:,}원")
        w.target_price = targets[0]
    pct = re.search(r"(\d+(?:\.\d+)?)\s*%", request)
    if pct and w.drop_pct != float(pct.group(1)):
        w.drop_pct = float(pct.group(1))
    w.exclude = list(dict.fromkeys(w.exclude + default_exclude(request)))
    w.include = list(dict.fromkeys(w.include + [x for x in MUST_WORDS if x in request]))
    return w, notes


def add(text, target=None, drop_pct=None, drop_abs=None, engine=None, model=None):
    """감시 등록: 문장 부탁이면 LLM 으로 해석하고, 상품 이름 · 주소 + 숫자 칸이면 LLM 없이 그대로 저장. (상품 번호, 해석 메모) 를 돌려줌"""
    kind = sources.kind_of(text)
    notes = []
    if kind == "search" and not (target or drop_pct or drop_abs) and len(text.split()) > 2:
        w, notes = interpret(text, engine, model)  # 문장으로 부탁한 경우만 LLM
        f = w.model_dump() | {"request": text}
    else:
        f = {"query": text.strip(), "label": text.strip()[:40], "target_price": target, "drop_pct": drop_pct,
             "drop_abs": drop_abs, "include": [], "exclude": default_exclude(text) if kind == "search" else [],
             "request": text}
    f["drop_pct"] = f.get("drop_pct") or 10       # 교안 예시 기본값: 10% 이상 하락
    f["drop_abs"] = f.get("drop_abs") or 50_000    # 교안 예시 기본값: 50,000원 이상 하락
    item_id = store.add_item(kind=kind, **f)
    return item_id, notes


def _norm(s):
    """비교용으로 띄어쓰기를 없애고 소문자로"""
    return re.sub(r"\s+", "", s).lower()


def _has(word, name, spec):
    """숫자만인 낱말('4')은 상품명 · 스펙에서 따로 선 숫자로만 찾음. 2026-12-15 실측: 'MX MASTER 4' 에 'MX MASTER 2S' 가
    스펙 '4000DPI' · '4.0' 의 4 때문에 통과해 141,940원이 최저가로 잡히고 목표가 알림이 잘못 나감.
    스펙도 보는 이유: 같은 날 LLM 이 포함 낱말에 '27' 을 넣었는데 이름은 'S27CG510' 이고 '27' 은 스펙 '(27인치)' 에만 따로 섬.
    나머지 낱말은 상품명 + 스펙에서 글자 조각으로 찾음 ('27인치'는 스펙 '68.4cm(27인치)'에만 있음 — 실측)"""
    if word.isdigit():
        return re.search(rf"(?<![\d.]){word}(?![\d.A-Za-z])", name + " / " + spec) is not None
    return _norm(word) in _norm(name) + _norm(spec)


def matches(name, include, exclude, spec=""):
    """포함 낱말은 _has 로 찾고, 제외 낱말은 상품명에서만 찾음"""
    n = _norm(name)
    return all(_has(w, name, spec) for w in include) and not any(_norm(w) in n for w in exclude)


OUTLIER = 0.3  # 후보 가격 중앙값의 30% 미만은 액세서리로 봄


def filter_candidates(found, item):
    """검색 결과 → 진짜 그 상품들만. 처음엔 최저가가 '맥북 먼지 방지 플러그 31,640원'으로 잡혀
    목표가(250만 원) 알림이 잘못 나갔습니다 (2026-10-30). 세 겹으로 거릅니다:
      1) 다나와 가격비교 카탈로그 상품만 (pcode 가 숫자). 'TH201_…' 같은 오픈마켓 단독 상품은 뺌
      2) 검색어의 낱말이 상품명에 모두 있어야 함 (+ 사용자가 콕 집은 포함 낱말) · 제외 낱말이 없어야 함
      3) 남은 것의 가격 중앙값보다 크게(OUTLIER 미만) 싼 것은 뺌"""
    words = [w for w in item["query"].split() if len(w) >= 2 or re.search(r"\d", w)]
    cands = [p for p in found if p["pcode"].isdigit()
             and matches(p["name"], words + item["include"], item["exclude"], p.get("spec", ""))]
    if len(cands) >= 3:
        med = sorted(p["price"] for p in cands)[len(cands) // 2]
        cands = [p for p in cands if p["price"] >= med * OUTLIER]
    return cands


class SourceBroken(RuntimeError):
    """사이트에서 상품을 하나도 못 읽음 (화면 구조가 바뀌었을 가능성)"""


HEALTH = DB.parent / "source_health.json"  # 사이트별 마지막 성공 · 실패 (화면의 경고 띠가 읽음)


def source_of(item):
    """이 상품의 가격을 어디서 읽는지 (다나와 · 알라딘 · 가상 가격)"""
    if sources.DEMO:
        return "가상 가격"
    return "알라딘" if item["kind"] == "aladin" else "다나와"


def note_health(source, ok, msg=""):
    """사이트별 성공 · 연속 실패 횟수를 기록 — 사이트가 바뀌거나 막히면 화면에서 바로 보이게"""
    try:
        h = json.loads(HEALTH.read_text(encoding="utf-8")) if HEALTH.exists() else {}
    except (OSError, ValueError):
        h = {}
    s = h.setdefault(source, {"fail_streak": 0})
    ts = datetime.now().isoformat(timespec="seconds")
    if ok:
        s.update(last_ok=ts, fail_streak=0)
    else:
        s.update(last_fail=ts, fail_streak=s.get("fail_streak", 0) + 1, msg=msg[:200])
    HEALTH.parent.mkdir(parents=True, exist_ok=True)
    HEALTH.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")


def source_health():
    """사이트별 성공 · 실패 기록 읽기"""
    try:
        return json.loads(HEALTH.read_text(encoding="utf-8")) if HEALTH.exists() else {}
    except (OSError, ValueError):
        return {}


def fetch(item):
    """→ (대표 상품 dict, 후보 목록). 검색은 걸러 낸 뒤 최저가"""
    if item["kind"] == "danawa_product":
        p = sources.danawa_product(item["query"])
        return p, [p]
    if item["kind"] == "aladin":
        p = sources.aladin_product(item["query"])
        return p, [p]
    found = sources.danawa_search(item["query"])
    if not found and sources.DEMO:
        raise ValueError(f"가상 가격 목록에 '{item['query']}' 에 맞는 상품이 없습니다. 시연용 더미 목록에는 "
                         "'오로라 무선 마우스' · '하늘 G27 게이밍 모니터' 만 있습니다.")
    if not found:  # 2026-11-10: '조건에 맞는 상품 없음'과 '사이트에서 아무것도 못 읽음'을 가릅니다
        raise SourceBroken(f"다나와 검색 결과가 0개입니다 ('{item['query']}'). 검색어가 틀렸거나 다나와가 화면을 "
                           "바꿨을 수 있습니다 — 진단 화면의 '점검 돌리기'로 확인하세요.")
    cands = filter_candidates(found, item)
    if not cands:
        raise ValueError(f"'{item['query']}' 검색 결과 {len(found)}개 중 조건(검색어 낱말 모두 포함 · 포함 "
                         f"{item['include']} · 제외 {item['exclude']})에 맞는 상품이 없습니다. 검색어를 줄여 보세요.")
    return min(cands, key=lambda p: p["price"]), cands


def check(item, force=False, notify=True):
    """한 상품 확인 → {price, prev, reasons, sent, skipped …}"""
    hist = store.history(item["id"], 2)
    if hist and not force and datetime.fromisoformat(hist[-1]["ts"]) > datetime.now() - MIN_INTERVAL:
        return {"item": item["id"], "skipped": f"마지막 확인이 1시간 안이라 건너뜀 ({hist[-1]['ts'][11:16]})",
                "price": hist[-1]["price"]}
    try:
        best, cands = fetch(item)
    except ValueError:
        raise  # 사이트는 읽었는데 조건에 맞는 상품이 없음 — 수집 고장이 아님
    except Exception as e:  # 0개 · 접속 실패 · 화면 구조 바뀜 → 수집 상태에 남김
        note_health(source_of(item), False, str(e))
        raise
    note_health(source_of(item), True)
    if item["label"].startswith("http"):  # 주소로 넣은 상품은 처음 확인할 때 상품 이름으로
        item["label"] = best["name"][:40]
        store.update_item(item["id"], label=item["label"])
    prev = hist[-1]["price"] if hist else None
    store.add_price(item["id"], best["price"], best["name"], best["url"], best.get("shops"), cands[:30],
                    best.get("price_ship"))
    met = alerts.evaluate(item, prev, best["price"])
    send = alerts.decide(store, item, met, best["price"])
    out = {"item": item["id"], "price": best["price"], "prev": prev, "name": best["name"], "url": best["url"],
           "price_ship": best.get("price_ship"),
           "met": [w for _, w in met], "sent": []}
    if send and notify:
        text = alerts.message(item, best["price"], best["name"], best["url"], send, prev, best.get("price_ship"))
        if sources.DEMO:
            text = "[가상 가격 · 더미] " + text
        result = alerts.send(text, f"가격 알림 · {item['label']}")
        for cond, _ in send:
            store.add_alert(item["id"], cond, best["price"], text, result)
        out["sent"] = [w for _, w in send]
        out["channels"] = result
    out["held"] = [w for c, w in met if c not in {s for s, _ in send}]  # 조건은 맞지만 중복이라 안 보낸 것
    return out


def check_all(force=False, on_item=None):
    """감시 중인 상품을 모두 확인. 한 상품이 실패해도 나머지는 계속하고, 실패는 결과에 error 로 남김"""
    results = []
    for i, item in enumerate(store.items()):
        if on_item:
            on_item(i + 1, item)
        try:
            results.append(check(item, force))
        except Exception as e:  # 한 상품이 실패해도 나머지는 계속
            results.append({"item": item["id"], "error": str(e)[:300]})
        time.sleep(REQUEST_GAP)
    return results


def overview(item):
    """화면 카드 한 장에 쓸 값: 가격 기록 · 최근값 · 지금까지 최저가 · 추세 · 목표가 아래인지"""
    hist = store.history(item["id"])
    last = hist[-1] if hist else None
    return item | {"history": [{"ts": h["ts"], "price": h["price"]} for h in hist], "last": last and
                   {k: last.get(k) for k in ("ts", "price", "name", "url", "shops", "price_ship")},
                   "lowest": min((h["price"] for h in hist), default=None),
                   "trend": recommend.trend([h["price"] for h in hist]),
                   "below_target": bool(last and item["target_price"] and last["price"] <= item["target_price"])}


def alternatives_for(item, base_pcode=None, top_n=3):
    """기준 상품보다 싸고 비슷한 대안. 후보는 마지막 확인 때 모은 상품들.
    기준: base_pcode 로 고른 상품 → 없으면 상품 주소로 추적 중인 그 상품 → 없으면 가장 비싼 상품 (강의 예시와 같음).
    상품 하나만 추적 중이면 그 이름 앞 세 낱말로 다나와를 검색해 후보를 만듦"""
    hist = store.history(item["id"], 1)
    if not hist:
        raise ValueError("먼저 한 번 확인해야 합니다")
    cands = json.loads(hist[-1]["candidates"] or "[]")
    if item["kind"] != "search":
        own = cands[0] if cands else {"name": hist[-1]["name"], "price": hist[-1]["price"], "url": hist[-1]["url"]}
        query = " ".join(own["name"].split()[:3])
        found = [c for c in sources.danawa_search(query) if c["pcode"].isdigit() and matches(c["name"], [], DEFAULT_EXCLUDE)]
        base = next((c for c in found if c["url"] == own["url"]), own | {"spec": own.get("spec", "")})
        cands = found
    else:
        base = next((c for c in cands if c["pcode"] == base_pcode), None) or max(cands, key=lambda c: c["price"])
    return {"base": base, "alternatives": recommend.alternatives(base, cands, top_n), "pool": len(cands)}


def main():
    """명령줄 입구: add(등록) · check(모두 확인, 예약 작업이 부름) · list(목록) · alt(대안)"""
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="가격 비교 및 쇼핑 에이전트 (9주차)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("text")
    a.add_argument("--target", type=int)
    a.add_argument("--pct", type=float)
    a.add_argument("--abs", type=int)
    c = sub.add_parser("check")
    c.add_argument("--force", action="store_true", help="1시간 간격 제한 무시")
    sub.add_parser("list")
    a = ap.parse_args()
    if a.cmd == "add":
        item_id, notes = add(a.text, a.target, a.pct, a.abs)
        for n in notes:
            print("  ※", n)
        item = store.item(item_id)
        print(f"추가 #{item_id}: {item['label']} · 검색어 '{item['query']}' · 목표가 {item['target_price']} · "
              f"포함 {item['include']} · 제외 {item['exclude']}")
        print(json.dumps(check(item, force=True), ensure_ascii=False, indent=1))
    elif a.cmd == "check":
        # 감시 상품이 없어도 '돌았다'는 흔적은 남김 (빈 check.log 로는 안 돈 것과 구별이 안 됨)
        print(f"── {datetime.now():%Y-%m-%d %H:%M} 확인 시작 · 감시 중 {sum(1 for i in store.items() if i['active'])}개", flush=True)
        for r in check_all(a.force, on_item=lambda i, it: print(f"[{i}] {it['label']}")):
            print("  ", json.dumps(r, ensure_ascii=False))
    else:
        for it in store.items():
            o = overview(it)
            print(f"#{it['id']} {it['label']} · 지금 {o['last']['price'] if o['last'] else '-'} · "
                  f"목표 {it['target_price']} · {o['trend']['trend']}")


if __name__ == "__main__":
    main()
