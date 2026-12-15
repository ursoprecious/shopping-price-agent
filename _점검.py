"""자동 점검.  python _점검.py          (금액 해석 · 거르기 · 감지 · 중복 방지 · 추천 · 추세 + 사이트 3곳 · 30초 안팎)
              python _점검.py --llm    (위 + Ollama 로 자연어 부탁 해석)
실제 감시 목록(data\\shop.db)은 건드리지 않습니다 — 임시 DB 를 쓰고, 알림은 보내지 않습니다.
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
TMP = Path(tempfile.mkdtemp())
os.environ["SHOP_DB"] = str(TMP / "t.db")
os.environ["SHOP_NO_NOTIFY"] = "1"
sys.path.insert(0, str(Path(__file__).parent / "src"))

import agent  # noqa: E402
from tools import alerts, recommend, sources  # noqa: E402
from tools.store import Store  # noqa: E402

ok = fail = 0


def check(name, cond, detail=""):
    """점검 한 항목의 통과 · 실패를 세고 ✔ / ✘ 로 출력"""
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print(("  ✔ " if cond else "  ✘ ") + name + (f"  — {detail}" if detail and not cond else ""))


print("[1] 금액 해석 (코드)")
cases = {"맥북프로14 M5, 250만원 아래로 떨어지면 알려줘": [(2500000, "아래")],  # 처음엔 2,500,005원으로 읽었음
         "2,500,000원 이하": [(2500000, "이하")], "39만 9천원 되면": [(399000, "되면")],
         "갤럭시 S25 울트라 5만원 내리면": [(50000, "내리")], "아이폰 17 프로 256GB": [], "1억 2천만원": [(120000000, "")]}
for t, want in cases.items():
    check(f"'{t}' → {want}", agent.parse_won(t) == want, str(agent.parse_won(t)))

print("[2] 후보 거르기 (오프라인)")
item = {"query": "맥북프로14 M5", "include": [], "exclude": agent.DEFAULT_EXCLUDE}
found = [{"pcode": "TH201_9718147466", "name": "ProElife 맥북호환 에어 프로 13.6 14 16 M5 먼지 방지 플러그", "price": 31640},
         {"pcode": "1", "name": "APPLE 맥북프로14 M5 10코어 실버", "price": 3014990},
         {"pcode": "2", "name": "APPLE 맥북프로14 M5프로 15코어", "price": 3880990},
         {"pcode": "3", "name": "APPLE 맥북프로14 M5 중고", "price": 2100000},
         {"pcode": "4", "name": "APPLE 맥북프로14 M5 전용 케이스", "price": 29000},
         {"pcode": "5", "name": "APPLE 맥북에어13 M5", "price": 1600000},
         {"pcode": "6", "name": "맥북프로14 M5 호환 충전기 세트", "price": 45000}]
names = [p["name"] for p in agent.filter_candidates(found, item)]
check("오픈마켓 액세서리(실제 사례 · TH201_…) 빠짐", not any("플러그" in n for n in names), str(names))
check("중고 · 케이스 빠짐", not any(w in " ".join(names) for w in ("중고", "케이스")))
check("검색어 낱말이 없는 맥북에어 빠짐", not any("에어13" in n for n in names))
check("중앙값보다 터무니없이 싼 충전기 빠짐", not any("충전기" in n for n in names), str(names))
check("진짜 맥북프로14 M5 두 개는 남음", len(names) == 2, str(names))
mon = {"query": "삼성 오디세이 G5 27인치", "include": ["G5", "27인치"], "exclude": []}
got = agent.filter_candidates([{"pcode": "1", "name": "삼성전자 오디세이 G5 G51C S27CG510", "price": 275990,
                                "spec": "모니터 / 68.4cm(27인치) / QHD"}], mon)
check("'27인치'처럼 스펙에만 있는 낱말도 찾음 (실제 사례)", len(got) == 1)
# 2026-12-15 실측: 'MX MASTER 4' 검색에 2S 가 스펙의 '4000DPI' · '4.0' 때문에 통과해 최저가 · 알림이 틀림
mx = {"query": "로지텍 MX MASTER 4", "include": ["정품"], "exclude": []}
got = [p["name"] for p in agent.filter_candidates([
    {"pcode": "8196979", "name": "로지텍 MX MASTER 2S (정품벌크)", "price": 141940,
     "spec": "마우스 / 무선 / 7버튼 / 4000DPI / 레이저 / 블루투스 / 4.0 / USB"},
    {"pcode": "98766233", "name": "로지텍 MX MASTER 4 For Mac (정품) (화이트실버)", "price": 169870,
     "spec": "마우스 / 무선 / 8버튼 / 8000DPI"},
    {"pcode": "98766185", "name": "로지텍 MX MASTER 4 (정품) (그래파이트)", "price": 179000,
     "spec": "마우스 / 무선 / 8버튼 / 8000DPI"}], mx)]
got27 = agent.filter_candidates([{"pcode": "1", "name": "삼성전자 오디세이 G5 G51C S27CG510", "price": 275990,
                                  "spec": "모니터 / 68.4cm(27인치) / QHD"}],
                                {"query": "삼성 오디세이 G5", "include": ["G5", "27"], "exclude": []})
check("LLM 이 포함 낱말에 숫자 '27'만 넣어도 스펙 '(27인치)'에서 찾음 (실제 사례)", len(got27) == 1)
check("모델 번호 '4'는 스펙의 4000DPI · 4.0 에 안 걸림 — 2S 빠짐 (실제 사례)",
      got == ["로지텍 MX MASTER 4 For Mac (정품) (화이트실버)", "로지텍 MX MASTER 4 (정품) (그래파이트)"], str(got))
# 2026-11-07 실측: 통신사 약정가가 최저가로 잡혀 목표가 알림이 잘못 나감
req = "갤럭시 S25 울트라 256GB 자급제 새 제품, 130만원 이하로 떨어지면 알려줘"
phone = {"query": "갤럭시 S25 울트라 256GB", "include": [x for x in agent.MUST_WORDS if x in req],
         "exclude": agent.default_exclude(req)}
pf = [{"pcode": "102126383", "name": "삼성전자 갤럭시S25 울트라 256GB, 자급제 (티타늄 그레이)", "price": 1446990},
      {"pcode": "74970140", "name": "삼성전자 갤럭시S25 울트라 256GB, SKT 번호이동 완납 (단말할인(공통지원))", "price": 408900},
      {"pcode": "74970053", "name": "삼성전자 갤럭시S25 울트라 256GB, SKT 기기변경 완납 (단말할인(공통지원))", "price": 603620},
      {"pcode": "76874390", "name": "삼성전자 갤럭시S25 울트라 256GB, 자급제 해외구매", "price": 1268400}]
got = [p["name"] for p in agent.filter_candidates(pf, phone)]
check("통신사 번호이동 · 기기변경 완납가 빠짐 (실제 사례)", not any("완납" in n for n in got), str(got))
check("'자급제'라고 부탁하면 자급제만 남음", len(got) == 2 and all("자급제" in n for n in got), str(got))
check("부탁에 '번호이동'이 있으면 빼지 않음", "번호이동" not in agent.default_exclude("갤럭시 S25 번호이동"))

print("[3] 감지 · 중복 방지 (가짜 가격 순서, 임시 DB)")
st = Store(TMP / "a.db")
agent.store = st  # decide() 가 쓰는 저장소를 임시 DB 로
iid = st.add_item(kind="search", query="x", label="시험", target_price=900, drop_abs=50, drop_pct=10,
                  include=[], exclude=[], request="")
it = st.item(iid)
log = []
for prev, price in [(None, 1000), (1000, 890), (890, 880), (880, 1010), (1010, 895)]:
    met = alerts.evaluate(it, prev, price)
    send = alerts.decide(st, it, met, price)
    for c, w in send:
        st.add_alert(iid, c, price, w, {})
    log.append((price, [c for c, _ in met], [c for c, _ in send]))
check("1000 → 알림 없음", log[0][2] == [])
check("890 → 목표가 · 금액(110원) · 비율(11%) 세 조건 알림", sorted(log[1][2]) == ["abs", "pct", "target"], str(log[1]))
check("880 → 아직 목표가 아래 · 플래그로 다시 안 보냄", log[2][1] == ["target"] and log[2][2] == [], str(log[2]))
check("1010 → 목표가 위로 (플래그 풀림)", log[3][2] == [] and not st.state(iid, "target"))
check("895 → 다시 목표가 아래지만 24시간 쿨다운이라 안 보냄", "target" in log[4][1] and log[4][2] == [], str(log[4]))
st.db.execute("UPDATE alert_history SET ts=?", ((datetime.now() - timedelta(hours=25)).isoformat(timespec="seconds"),))
st.db.commit()
send = alerts.decide(st, it, alerts.evaluate(it, 1010, 895), 895)
check("25시간 지나면 다시 보냄 (목표가 + 1010→895 하락 조건까지)",
      sorted(c for c, _ in send) == ["abs", "pct", "target"], str(send))
check("메시지에 가격 · 이유 · 주소", "895원" in alerts.message(it, 895, "상품", "http://x", send, 1010))

print("[4] 추천 · 추세 (오프라인)")
base = {"pcode": "9", "name": "APPLE 맥북프로14 M5맥스 18코어 CPU 32코어 GPU (램36GB, SSD 2TB)", "price": 6000000,
        "spec": "14.2인치 / 1.62kg / M5 Max / 36GB / 2TB"}
cands = [base, {"pcode": "8", "name": "APPLE 맥북프로14 M5프로 15코어 CPU 16코어 GPU (램24GB, SSD 1TB)", "price": 3880000,
                "spec": "14.2인치 / 1.55kg / M5 Pro / 24GB / 1TB"},
         {"pcode": "7", "name": "삼성전자 오디세이 G5 S27CG510", "price": 275990, "spec": "모니터 / 68.4cm(27인치) / QHD"}]
alts = recommend.alternatives(base, cands)
check("같은 제품군의 싼 모델은 추천", [a["pcode"] for a in alts] == ["8"], str([(a["pcode"], a["similarity"]) for a in alts]))
check("값만 싼 다른 제품(모니터)은 추천 안 함", all(a["pcode"] != "7" for a in alts))
check("무엇이 다른지 스펙 비교", alts and "36GB" in alts[0]["only_base"] and "24GB" in alts[0]["only_alt"])
check("추세: 기록 2개는 데이터 부족", recommend.trend([100, 90])["trend"] == "데이터 부족")
check("추세: 3,000,000 → 2,850,000 하락", recommend.trend([3000000, 2950000, 2900000, 2850000])["trend"] == "하락")
check("추세: 30만 원대 ±500원은 보합", recommend.trend([300000, 300500, 299800, 300200])["trend"] == "보합")

print("[5] 사이트 (인터넷)")
try:
    r = sources.danawa_search("삼성 오디세이 G5 27")
    check(f"다나와 검색 ({len(r)}개)", len(r) >= 5, "다나와 화면 구조가 바뀌었을 수 있습니다")
    check("다나와 검색 결과에 가격 · 주소", all(p["price"] > 0 and p["url"].startswith("https://prod.danawa.com") for p in r))
    p = sources.danawa_product(r[0]["url"]) if r and r[0]["pcode"].isdigit() else None
    check("다나와 상품 페이지 최저가 = 검색 결과 최저가", p and p["price"] == r[0]["price"],
          f"{p and p['price']} vs {r and r[0]['price']}")
except Exception as e:
    check("다나와", False, str(e)[:200])
try:
    a = sources.aladin_product("https://www.aladin.co.kr/shop/wproduct.aspx?ItemId=305574577")
    check(f"알라딘 상품 ({a['price']:,}원)", a["price"] > 0)
except Exception as e:
    check("알라딘", False, str(e)[:200])
try:
    sources.kind_of("https://www.yes24.com/Product/Goods/1")
    check("YES24 주소는 안내와 함께 거절", False)
except ValueError:
    check("YES24 주소는 안내와 함께 거절", True)

print("[5b] 가상 가격 시연 모드 (오프라인, 따로 띄운 파이썬 — 2026-12-02)")
_DEMO = r"""
import json, os, sys, tempfile
sys.path.insert(0, 'src')
from tools import demo_prices
demo_prices.STATE = __import__('pathlib').Path(tempfile.mkdtemp()) / 's.json'
import agent
from tools import sources
i, _ = agent.add('오로라 무선 마우스 A7', target=90000)
it = agent.store.item(i); rs = []
for _ in range(3):
    rs.append(agent.check(it, force=True)); __import__('time').sleep(1.1)
try:
    sources.danawa_product('https://prod.danawa.com/info/?pcode=1'); url_ok = False
except ValueError:
    url_ok = True
print(json.dumps({'prices': [r['price'] for r in rs], 'sent': rs[-1]['sent'], 'names': [r['name'] for r in rs],
                  'url_refused': url_ok, 'source': agent.source_of(it)}, ensure_ascii=False))
"""
import json, subprocess, tempfile
ROOT = Path(__file__).resolve().parent
_env = {**os.environ, "SHOP_PRICE_DEMO": "1", "SHOP_NO_NOTIFY": "1", "SHOP_DB": str(Path(tempfile.mkdtemp()) / "d.db"),
        "PYTHONIOENCODING": "utf-8"}
try:
    _o = subprocess.run([sys.executable, "-c", _DEMO], cwd=ROOT, env=_env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    d = json.loads(_o.stdout.strip().splitlines()[-1])
    check(f"가상 가격이 확인마다 움직임 {d['prices']}", d["prices"] == [99000, 97000, 84000])
    check("90,000원 아래로 내려가면 목표가 알림", any("목표가" in s for s in d["sent"]), str(d["sent"]))
    check("가상 상품 이름에 '(가상)' 표시 · 파우치 · 리퍼는 걸러짐", all(n.endswith("(가상)") and "파우치" not in n and "리퍼" not in n for n in d["names"]))
    check("가상 모드에서는 쇼핑몰 주소를 읽지 않음", d["url_refused"] and d["source"] == "가상 가격")
except Exception as e:
    check("가상 가격 시연 모드", False, (str(e) + " " + (_o.stderr[-300:] if "_o" in dir() else ""))[:400])

if "--llm" in sys.argv:
    print("[6] 자연어 부탁 해석 (Ollama)")
    w, notes = agent.interpret("갤럭시 S25 울트라 256GB 새 제품, 130만원 이하로 떨어지면 알려줘")
    check(f"검색어 '{w.query}'", "S25" in w.query.upper() and "울트라" in w.query)
    check(f"목표가 {w.target_price}", w.target_price == 1300000, str(notes))
    check(f"제외에 중고 ({w.exclude})", "중고" in w.exclude)
    w, notes = agent.interpret("에어팟 프로 3 지금보다 15% 떨어지면 알려줘")
    check(f"하락률 {w.drop_pct}", w.drop_pct == 15)
    check(f"목표가 없음 ({w.target_price})", w.target_price is None)

print(f"\n통과 {ok} · 실패 {fail}")
sys.exit(1 if fail else 0)
