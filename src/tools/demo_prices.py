"""가상 가격 시연 모드 — 2026-12-02 사용자 결정 ("가상 가격 더미로 채워")

⚠ 여기 있는 상품 이름 · 사양 · 가격은 **전부 지어낸 더미 값**입니다. 실제 회사 · 상품 · 쇼핑몰과 관계없고,
   출처도 없습니다. 공모전 시연 영상을 찍을 때 다나와 검색이 403 으로 막혀(2026-12-02 세 번 확인) 대신 씁니다.

켜는 법: 환경 변수 SHOP_PRICE_DEMO=1 (공모전 v2 녹화 시나리오가 넣음). 끄면 원래대로 다나와 · 알라딘에서 읽습니다.
켜져 있으면:
  · 다나와 · 알라딘에 요청하지 않습니다 (sources.py 가 이 모듈로 돌림)
  · 화면 맨 위 띠와 오른쪽 아래 표시가 '가상 가격 (더미)' 를 계속 보여 줍니다 (templates/index.html)
  · 알림은 Windows 알림만 (Slack · 메일로는 보내지 않음), 알림 글 앞에 [가상 가격]
  · 상품 이름 끝에 '(가상)' 이 붙습니다
실제 코드 그대로인 것: 부탁 해석(LLM) · 금액 대조 · 거르기 세 겹 · 목표가/하락 감지 · 24시간 중복 방지 · TF-IDF 대안 · 추세.

가격이 움직이는 방법: 같은 상품을 확인할 때마다 아래 목록의 다음 값을 씁니다 (끝에 닿으면 마지막 값 유지).
몇 번째인지는 data/가상가격_단계.json 에 남습니다 — 지우면 처음 값부터 다시.
"""
import json
import re
from pathlib import Path

STATE = Path(__file__).resolve().parents[2] / "data" / "가상가격_단계.json"
NOTE = "가상 가격 (더미) — 지어낸 상품 · 가격입니다. 실제 쇼핑몰에 요청하지 않습니다."

# (pcode, 이름, 제조사, 사양, 확인할 때마다의 가격) — 모두 지어낸 값
_MOUSE_SPEC = "무선 2.4GHz / 블루투스 / 8000DPI / 충전식 / 버튼 7개"
CATALOG = [
    ("900101", "오로라 무선 마우스 A7 블랙", "오로라(가상)", _MOUSE_SPEC + " / 블랙", [99_000, 97_000, 84_000]),
    ("900102", "오로라 무선 마우스 A7 화이트", "오로라(가상)", _MOUSE_SPEC + " / 화이트", [104_000, 101_000, 96_000]),
    ("900103", "오로라 무선 마우스 A7 저소음", "오로라(가상)", _MOUSE_SPEC + " / 저소음 클릭 / 그래파이트", [109_000, 109_000, 105_000]),
    ("900104", "오로라 무선 마우스 A7 전용 파우치", "오로라(가상)", "파우치 / 네오프렌", [12_000]),
    ("900105", "오로라 무선 마우스 A7 블랙 (리퍼)", "오로라(가상)", _MOUSE_SPEC + " / 리퍼", [61_000]),
    ("900106", "오로라 무선 마우스 A5", "오로라(가상)", "무선 2.4GHz / 4000DPI / AA 건전지 / 버튼 5개", [59_000, 57_000, 57_000]),
    ("900201", "하늘 G27 게이밍 모니터 27인치 QHD 165Hz", "하늘(가상)", "68.6cm(27인치) / QHD / 165Hz / IPS / 1ms", [389_000, 389_000, 379_000]),
    ("900202", "하늘 G27 게이밍 모니터 27인치 QHD 165Hz 화이트", "하늘(가상)", "68.6cm(27인치) / QHD / 165Hz / IPS / 1ms / 화이트", [398_000, 396_000, 396_000]),
    ("900203", "하늘 G27 게이밍 모니터 27인치 QHD 180Hz", "하늘(가상)", "68.6cm(27인치) / QHD / 180Hz / IPS / 1ms", [429_000, 425_000, 419_000]),
    ("900204", "하늘 G27 게이밍 모니터 전용 받침대", "하늘(가상)", "높이 조절 / 피벗", [29_000]),
]


def _norm(s):
    """비교용으로 띄어쓰기를 없애고 소문자로"""
    return re.sub(r"\s+", "", s).lower()


def _load():
    """가상 가격 상태 파일 읽기. 없거나 깨졌으면 빈 값"""
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def search(query, limit=40):
    """danawa_search 와 같은 모양. 검색어 낱말(2글자 이상 · 숫자 든 것) 중 하나라도 이름에 있으면 내줌 — 거르기는 agent.py 가 함"""
    words = [_norm(w) for w in query.split() if len(w) >= 2 or re.search(r"\d", w)]
    step = _load()
    out = []
    for pcode, name, maker, spec, prices in CATALOG:
        n = _norm(name)
        if not any(w in n for w in words):
            continue
        k = step.get(pcode, 0)
        out.append({"pcode": pcode, "name": f"{name} (가상)", "price": prices[min(k, len(prices) - 1)],
                    "price_ship": None, "shops": None, "maker": maker, "spec": spec,
                    "url": f"#가상상품-{pcode}", "demo": True})
        step[pcode] = k + 1
        if len(out) >= limit:
            break
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(step, ensure_ascii=False), encoding="utf-8")
    return out
