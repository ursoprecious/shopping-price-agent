"""대안 추천 · 가격 추세 — 9주차 3교시

추천: 콘텐츠 기반 필터링 (교안 24: 속성 추출 → 벡터화 → 코사인 유사도 → 대안 제안)
  강의는 OpenAI 임베딩(text-embedding-3-small, 키 필요)으로 벡터화합니다.
  여기서는 상품명 + 스펙 글자를 **TF-IDF(글자 2~4개 묶음)** 로 벡터화합니다 — 키 없이, 이 PC 안에서, 즉시.
  "M5 / 16GB / 14인치" 같은 스펙 문자열은 낱말 뜻보다 글자가 겹치는지가 중요해 이 방식이 잘 맞습니다.
  대안 = 기준보다 싸고, 유사도가 SIM_MIN 이상인 상품. 무엇이 다른지는 스펙 조각을 코드로 비교해 보여 줍니다.

추세: 강의의 predict_price_trend 와 같은 선형 회귀 기울기. 다만 기준을 '±1,000원'(강의) 대신
  **평균 가격의 ±0.3%/회** 로 바꿨습니다. 1,000원은 30만 원짜리 모니터엔 크고 700만 원짜리 노트북엔 너무 작습니다.
"""
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# 2026-10-30 실측 (기준: 맥북프로14 M5맥스): 같은 맥북프로14 의 다른 구성 0.63~0.99 /
# LG 그램 노트북 0.29~0.35 / 삼성 모니터 0.24~0.25 → 그 사이
SIM_MIN = 0.45


def _text(p):
    """TF-IDF 에 넣을 글: 상품명 + 스펙"""
    return f"{p['name']} {p.get('spec', '')}"


def alternatives(base, candidates, top_n=3):
    """base 보다 싸고 비슷한 상품 → [{…, similarity, saving, only_base, only_alt}]"""
    pool = [c for c in candidates if c.get("pcode") != base.get("pcode") and c["price"] < base["price"]]
    if not pool:
        return []
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), lowercase=True)
    m = vec.fit_transform([_text(base)] + [_text(c) for c in pool])
    sims = cosine_similarity(m[0], m[1:])[0]
    bspec = {s.strip() for s in base.get("spec", "").split("/") if s.strip()}
    out = []
    for c, s in sorted(zip(pool, sims), key=lambda x: -x[1]):
        if s < SIM_MIN:
            continue
        cspec = {x.strip() for x in c.get("spec", "").split("/") if x.strip()}
        out.append(c | {"similarity": round(float(s), 3), "saving": base["price"] - c["price"],
                        "only_base": sorted(bspec - cspec)[:6], "only_alt": sorted(cspec - bspec)[:6]})
        if len(out) >= top_n:
            break
    return out


def trend(prices):
    """prices: 과거 → 최신 가격 목록. 최근 10개로 기울기"""
    p = [x for x in prices if x][-10:]
    if len(p) < 3:
        return {"trend": "데이터 부족", "detail": f"기록 {len(p)}개 — 3번 이상 확인해야 계산합니다"}
    slope = float(np.polyfit(range(len(p)), p, 1)[0])
    rel = slope / float(np.mean(p)) * 100
    if rel < -0.3:
        t = "하락"
    elif rel > 0.3:
        t = "상승"
    else:
        t = "보합"
    return {"trend": t, "slope": round(slope), "pct_per_check": round(rel, 2),
            "detail": f"확인 한 번마다 {slope:+,.0f}원 ({rel:+.2f}%) · 최근 {len(p)}개 기준"}
