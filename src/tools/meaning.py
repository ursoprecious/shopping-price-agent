"""뜻 대조 — LLM 이 쓴 글이 근거의 '뜻'을 바꿨는지 코드로 찾습니다 (2026-11-10).

숫자 · 인용 대조만으로는 못 잡던 것을 봅니다. 전부 '틀렸다' 판정이 아니라 **사람이 확인할 곳** 표시입니다.

    ① 새 이름        글에는 있는데 근거에는 없는 고유명사 · 영문 낱말            (3주차 '디시인사이드')
    ② 숫자 둘레      숫자는 근거에 있는데 그 숫자가 가리키는 것이 다름 — 근거에서 그 숫자가 든 문장과 견줌
                       · 주어가 다름      '정부 3.0%' → '한국은행 3.0%', '초등학교 4,600원' → '중학교 4,600원'
                       · 옆 낱말이 다름    '전망 3.0%' → '목표 3.0%', '30분 줄이면' → '30분 운동하면' (4 · 13주차)
                       · 단위가 다름      '화재 3건' → '3명'
                       · 방향이 다름      '1.1% 증가' → '1.1% 감소', '900원 동결' → '900원 인상'
    ③ 뒤집힌 말      숫자가 없어도, 가장 가까운 근거 문장과 반대말 · 부정이 엇갈림   ('부족하다' → '충분하다', '환불' → '환불 안 함')
    ④ 근거 없는 문장  근거 어느 문장과도 뜻이 멀다 (임베딩)                        (5주차 숫자 없는 주장)

①②③은 형태소 분석(kiwipiepy)만 써서 결정적입니다. ④와, ②에서 '가격' ↔ '값' 같은 비슷한 말 봐주기는
이 PC 의 Ollama 임베딩 모델(bge-m3)을 씁니다. 임베딩 모델이 없거나 Ollama 가 꺼져 있으면 그 부분만 건너뛰고
`embed_ready()` 가 False 를 줍니다 (오류를 내지 않음).

이 파일은 10개 프로젝트에 똑같이 들어 있습니다. 원본은 `포트폴리오\\공통\\meaning.py`, 복사는 `나눠주기.py`.

한계 (잰 값은 `포트폴리오\\평가\\평가결과.md` — 규칙을 맞춘 세트와 처음 보는 세트를 따로 적었습니다):
  - 같은 뜻의 다른 낱말로 바꿔 말한 맞는 문장도 표시하는 일이 있습니다 (헛경보). 그래서 경고이지 차단이 아닙니다.
  - 반대말 · 방향 낱말은 목록(ANTONYMS · UP · DOWN · STAY)에 있는 것만 압니다.
  - ④의 기준값은 bge-m3 로 맞춘 값입니다. 임베딩 모델을 바꾸면 다시 맞춰야 합니다.
  - 관찰 결과를 인과로 단정한 문장('~의 원인으로 증명됐다')처럼 낱말은 다 근거에 있는 과장은 못 잡습니다.
"""
import json
import math
import os
import re
import urllib.request

OLLAMA = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")
UNSUPPORTED_BELOW = float(os.getenv("MEANING_SIM", "0.60"))   # ④ 이 밑이면 딴 얘기
SIM_MID = float(os.getenv("MEANING_SIM_MID", "0.78"))         # ④ 이 밑이고 근거에 없는 낱말이 둘 이상이면 표시
WORD_SIM = float(os.getenv("MEANING_WORD_SIM", "0.72"))       # ② 낱말끼리 이 이상 비슷하면 같은 말로 봐줌 ('가격' ↔ '값')
NEAR = 2                                                      # ② 숫자 앞뒤로 볼 낱말 수
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
YEAR = re.compile(r"^(19|20)\d\d$")
# 글쓰기 말투로 흔히 들어가는 낱말 — 근거에 없어도 뜻을 바꾸지 않음
FILLER = set("오늘 이번 최근 요즘 여러분 우리 정말 바로 함께 지금 내용 소식 이야기 관련 대해 통해 위해 경우 정도 "
             "부분 사실 생각 정리 소개 확인 참고 글 것 수 등 때 점 중 더 약 총 각 및 또 이 그 저 동안 사이 만 무려 "
             "때문 결과 대상 예상 전망치 하루 한 해 매년 올해 내년 작년".split())
# 방향을 말하는 낱말 (형태소 줄기 · 명사)
UP = {"늘", "늘어나", "늘리", "증가", "오르", "올리", "인상", "상승", "높아지", "높이", "확대", "추가", "급등", "뛰", "커지"}
DOWN = {"줄", "줄이", "줄어들", "감소", "내리", "인하", "하락", "낮아지", "낮추", "축소", "떨어지", "급락", "절감", "깎", "작아지"}
STAY = {"동결", "유지", "그대로", "제자리"}
# 서로 반대인 말 (한쪽이 글에, 다른 쪽이 근거 문장에 있으면 뒤집힌 것)
ANTONYMS = [({"충분", "넉넉"}, {"부족", "모자라"}), ({"환영", "찬성", "지지", "칭찬", "호평"}, {"비판", "반대", "반발", "우려", "혹평"}),
            ({"가능"}, {"불가", "불가능"}), ({"성공"}, {"실패"}), ({"허용"}, {"금지"}), ({"자발"}, {"명령", "강제", "지시"}),
            ({"무상", "무료"}, {"유상", "유료"}), ({"안전"}, {"위험"}), ({"합격"}, {"불합격", "탈락"}), ({"승인"}, {"거부", "반려"}),
            ({"흑자"}, {"적자"}), ({"찬성"}, {"반대"}), ({"개선"}, {"악화"}), ({"시작"}, {"종료", "중단"})]
NEG = {"않", "못", "안", "없", "아니", "말", "어렵", "못하"}
_cache, _kiwi, _ready = {}, None, None


# ── 낱말 ─────────────────────────────────────────────────────
def tokens(text):
    """[(낱말, 품사)] — kiwipiepy 가 없으면 None"""
    global _kiwi
    if _kiwi is None:
        try:
            from kiwipiepy import Kiwi
            _kiwi = Kiwi()
        except Exception:
            _kiwi = False
    if not _kiwi:
        return None
    return [(t.form, t.tag) for t in _kiwi.tokenize(text)]


def _kind(form, tag):
    """형태소 품사를 대조용 종류로: # 숫자 · P 고유명사 · N 명사 · V 동사/형용사 (하다 · 되다 같은 것은 뺌)"""
    if tag == "SN":
        return "#"
    if tag in ("NNP", "SL", "SH"):
        return "P"
    if tag in ("NNG", "NR", "XR"):
        return "N"
    if tag.startswith(("VV", "VA")) and form not in ("하", "되", "있", "없", "이", "아니"):
        return "V"
    return ""


def words(text):
    """[(낱말, 종류)] — 종류는 'N' 일반 낱말 · 'P' 고유명사/영문 · 'V' 용언 줄기 · '#' 숫자. 조사 · 어미는 버립니다."""
    toks = tokens(text)
    out = []
    if toks is None:  # kiwipiepy 가 없을 때: 글자 덩어리로 대충 (조사가 붙어 정확도가 떨어짐)
        for m in re.finditer(r"\d[\d,]*(?:\.\d+)?|[A-Za-z][A-Za-z0-9.+-]+|[가-힣]{2,}", text):
            w = m.group()
            out.append((w.replace(",", ""), "#") if w[0].isdigit() else (w, "P" if w[0].isascii() else "N"))
        return out
    for form, tag in toks:
        k = _kind(form, tag)
        if k:
            out.append((form.replace(",", "") if k == "#" else form, k))
    return out


def sentences(text):
    """글을 문장으로 나누기 (목록 기호 · 제목 표시는 지우고, 8글자 미만은 버림)"""
    text = re.sub(r"(?m)^\s*(#+|[-*•]|\d+[.)])\s+", "", text or "")
    parts = re.split(r"(?<=[.!?。])\s+|(?<=다\.)\s*|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) >= 8]


def _flat(s):
    """비교용으로 띄어쓰기 · 쉼표를 없애고 소문자로"""
    return re.sub(r"[\s,]+", "", s or "").lower()


def _has(word, flat_text):
    """낱말이 글에 있나 — 조사 · 합성어를 넘으려고 앞 두 글자로 봅니다 ('주차장' ↔ '주차')"""
    w = _flat(word)
    return w in flat_text or (len(w) >= 2 and w[:2] in flat_text)


def _nouns(sent):
    """문장에서 두 글자 이상 명사 · 고유명사만 (뜻 없는 낱말은 뺌)"""
    return [w for w, k in words(sent) if k in ("N", "P") and len(w) >= 2 and w not in FILLER]


def _similar_word(word, pool):
    """임베딩으로 본 비슷한 말 ('가격' ↔ '값'). 임베딩이 없으면 False"""
    pool = [p for p in dict.fromkeys(pool) if p]
    if not pool or not embed_ready():
        return False
    try:
        v = embed([word] + pool)
        return max(cos(v[0], x) for x in v[1:]) >= WORD_SIM
    except Exception:
        return False


# ── ① 새 이름 ─────────────────────────────────────────────────
def new_names(text, source, allow=()):
    """글에는 있는데 근거에 없는 고유명사 · 영문 낱말 (두 글자 이상)"""
    src = _flat(source)
    ok = {_flat(a) for a in allow}
    seen, out = set(), []
    for w, kind in words(text):
        k = _flat(w)
        if kind != "P" or len(k) < 2 or k in seen or k in ok or w in FILLER:
            continue
        seen.add(k)
        if k not in src:
            out.append(w)
    return out


# ── ② 숫자 둘레 ──────────────────────────────────────────────
def _direction(toks):
    """문장이 말하는 방향 — 오름 · 내림 · 그대로 중 어느 낱말이 있는지"""
    forms = {f for f, t in toks if _kind(f, t) in ("N", "V") or t in ("MAG", "NNG")}
    return {name for name, group in (("오름", UP), ("내림", DOWN), ("그대로", STAY)) if forms & group}


def _units(toks, number):
    """그 숫자 바로 뒤의 단위 낱말들 ('3건' 의 건, '2.4%' 의 %)"""
    out = set()
    for i, (f, t) in enumerate(toks):
        if t == "SN" and f.replace(",", "") == number and i + 1 < len(toks):
            nf, nt = toks[i + 1]
            if nt in ("NNB", "SW", "NNG", "NR") or nf in ("%", "％"):
                out.add(nf)
    return out


def _subject(toks, upto=None):
    """주어 명사구 — 첫 '이/가' · '은/는' 앞에 이어진 명사들. (꾸미는 말들, 머리 명사)"""
    for i, (f, t) in enumerate(toks[:upto] if upto else toks):
        if t in ("JKS", "JX") and f in ("이", "가", "은", "는", "께서"):
            np = []
            j = i - 1
            while j >= 0 and (toks[j][1] in ("NNG", "NNP", "SL", "XSN", "NNB", "XPN") or toks[j][0] in ("·",)):
                if toks[j][1] in ("NNG", "NNP", "SL") and len(toks[j][0]) >= 2 and toks[j][0] not in FILLER:
                    np.insert(0, toks[j][0])
                j -= 1
            if np:
                return np[:-1], np[-1]
    return [], None


def number_context(text, source):
    """[{sentence, number, missing:[까닭], source_sentence}] — 숫자는 근거에 있는데 가리키는 것이 다른 곳"""
    src_sents = sentences(source) or [source]
    flat_src = [_flat(s) for s in src_sents]
    src_toks = [tokens(s) or [] for s in src_sents]
    out = []
    for sent in sentences(text):
        toks = tokens(sent)
        if toks is None:
            return []
        ws = [(f.replace(",", "") if t == "SN" else f, _kind(f, t)) for f, t in toks]
        mods, head = _subject(toks)
        subj_at = next((k for k, (f, tg) in enumerate(toks) if tg in ("JKS", "JX") and f in ("이", "가", "은", "는", "께서")), None)
        subj_num = None  # 주어 뒤, 쉼표 앞의 첫 숫자 자리
        if head is not None and subj_at is not None:
            for k in range(subj_at + 1, len(toks)):
                if toks[k][1] == "SP":
                    break
                if toks[k][1] == "SN":
                    subj_num = k
                    break
        seen = set()
        for i, (w, kind) in enumerate(ws):
            if kind != "#" or YEAR.match(w) or len(w) > 12 or w in seen:
                continue
            seen.add(w)
            cands = [j for j, f in enumerate(flat_src) if re.search(rf"(?<![\d.]){re.escape(w)}(?![\d])", f)]
            if not cands:
                continue  # 근거에 없는 숫자는 각 프로젝트의 숫자 대조가 이미 잡습니다
            content = [x for x, k in ws[:i][::-1] if k in ("N", "P") and len(x) >= 2 and x not in FILLER][:NEAR] + \
                      [x for x, k in ws[i + 1:] if k in ("N", "P") and len(x) >= 2 and x not in FILLER][:NEAR]
            best = None
            for j in cands:  # 그 숫자가 든 근거 문장마다 견줘, 다른 점이 가장 적은 문장으로 판정
                same = flat_src[j]
                around = "".join(flat_src[max(0, j - 1):j + 2])
                src_nouns = _nouns(src_sents[j])
                why = []
                # 주어는 그 주어 바로 뒤 첫 숫자에만 댑니다 (쉼표를 넘지 않음). '성장률은 2.2%, 수출 1200억' 에서
                # '성장률'을 1200 의 주어로 본 헛경보가 있었습니다 (2026-11-11, 3주차 _점검.py 가 잡음)
                if i == subj_num:
                    if head and not _has(head, same) and not _similar_word(head, src_nouns):
                        why.append(f"주어 '{head}'")
                    why += [f"주어 '{m}'" for m in mods if not _has(m, around)]
                near = [x for x in content if x != head and x not in mods]
                gone = [x for x in near if not _has(x, around) and not _similar_word(x, src_nouns)]
                if gone and len(gone) * 2 >= len(near):
                    why += [f"'{x}'" for x in gone]
                cu, su = _units(toks, w), _units(src_toks[j], w)
                if cu and su and not cu & su:
                    why.append(f"단위 {'/'.join(sorted(cu))} ↔ 근거 {'/'.join(sorted(su))}")
                cd, sd = _direction(toks), _direction(src_toks[j])
                if cd and sd and not cd & sd:
                    why.append(f"방향 {'/'.join(sorted(cd))} ↔ 근거 {'/'.join(sorted(sd))}")
                if best is None or len(why) < len(best[1]):
                    best = (j, why)
            if best and best[1]:
                out.append({"sentence": sent, "number": w, "missing": list(dict.fromkeys(best[1])),
                            "source_sentence": src_sents[best[0]]})
    return out


# ── ③ 뒤집힌 말 ──────────────────────────────────────────────
def _nearest(sent, src_sents):
    """낱말이 가장 많이 겹치는 근거 문장 (겹친 낱말 수, 번호). 둘 이상 겹쳐야 '같은 얘기'로 봅니다"""
    ns = _nouns(sent)
    best = (0, None)
    for j, s in enumerate(src_sents):
        f = _flat(s)
        n = sum(_has(w, f) for w in ns)
        if n > best[0]:
            best = (n, j)
    return best


def flips(text, source):
    """[{sentence, why, source_sentence}] — 가장 가까운 근거 문장과 반대말 · 부정 · 방향이 엇갈리는 문장"""
    src_sents = sentences(source) or [source]
    out = []
    for sent in sentences(text):
        toks = tokens(sent)
        if toks is None:
            return []
        n, j = _nearest(sent, src_sents)
        if j is None or n < 2:
            continue
        st = tokens(src_sents[j]) or []
        cf, sf = {f for f, _ in toks}, {f for f, _ in st}
        c_flat, s_flat = _flat(sent), _flat(src_sents[j])
        why = []
        for a, b in ANTONYMS:
            for mine, theirs in ((a, b), (b, a)):
                hit = [x for x in mine if x in c_flat]
                opp = [x for x in theirs if x in s_flat]
                # '불가능' 안의 '가능' 처럼 반대말이 서로를 품는 경우를 가르려고 긴 쪽을 먼저 봄
                hit = [x for x in hit if not any(x in y and y in c_flat for y in theirs)]
                opp = [x for x in opp if not any(x in y and y in s_flat for y in mine)]
                if hit and opp and not any(x in s_flat for x in hit):
                    why.append(f"'{hit[0]}' ↔ 근거 '{opp[0]}'")
        cneg = bool({f for f, t in toks if t in ("VX", "MAG", "VA", "VCN", "VV")} & NEG & cf)
        sneg = bool({f for f, t in st if t in ("VX", "MAG", "VA", "VCN", "VV")} & NEG & sf)
        if cneg != sneg and n >= 2 and not why:
            why.append("부정이 한쪽에만 있음")
        cd, sd = _direction(toks), _direction(st)
        if cd and sd and not cd & sd and not NUM.search(sent):  # 숫자 문장의 방향은 ②가 봄
            why.append(f"방향 {'/'.join(sorted(cd))} ↔ 근거 {'/'.join(sorted(sd))}")
        if why:
            out.append({"sentence": sent, "why": list(dict.fromkeys(why)), "source_sentence": src_sents[j]})
    return out


# ── ④ 근거 없는 문장 (임베딩) ────────────────────────────────
def embed_ready():
    """Ollama 에 임베딩 모델이 깔려 있는지 한 번만 확인해 기억"""
    global _ready
    if _ready is None:
        try:
            with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=4) as r:
                names = [m["name"] for m in json.load(r).get("models", [])]
            _ready = any(n.split(":")[0] == EMBED_MODEL.split(":")[0] for n in names)
        except OSError:
            _ready = False
    return _ready


def embed(texts):
    """문장 목록 → 길이 1 로 맞춘 벡터 목록. 같은 문장은 다시 계산하지 않습니다."""
    texts = [t[:1500] for t in texts]
    todo = [t for t in dict.fromkeys(texts) if t not in _cache]
    for i in range(0, len(todo), 32):
        chunk = todo[i:i + 32]
        # Ollama 가 알아서 올립니다 (이 PC 에서는 GPU — gemma3:4b 2.9GB + bge-m3 0.7GB 가 6GB 에 같이 올라감, 2026-11-11 실측).
        # GPU 를 다른 일(Stable Diffusion · MusicGen)에 다 써야 하면 .env 에 EMBED_CPU=1 (문장 수십 개에 1~2초).
        # ⚠ 2026-11-10 에 임베딩이 GPU 에서 0xc0000005 로 죽은 적이 있습니다. 모델 탓이 아니라 그날 오전 Ollama 자동
        #    업데이트가 중간에 멈춰 GPU 라이브러리(ggml-cuda.dll)만 옛 판으로 남아 있었기 때문이고, gemma 도 같이 죽었습니다.
        opts = {"num_gpu": 0} if os.getenv("EMBED_CPU") == "1" else {}
        body = json.dumps({"model": EMBED_MODEL, "input": chunk, "options": opts}).encode()
        req = urllib.request.Request(OLLAMA + "/api/embed", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            vecs = json.load(r)["embeddings"]
        for t, v in zip(chunk, vecs):
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            _cache[t] = [x / n for x in v]
    return [_cache[t] for t in texts]


def cos(a, b):
    """두 벡터의 내적 (길이 1 로 맞춘 벡터라 코사인 유사도와 같음)"""
    return sum(x * y for x, y in zip(a, b))


def best_match(claims, source_sents):
    """[(가장 비슷한 근거 문장, 코사인)] — claims 하나에 하나씩. 근거 문장은 이웃 둘씩도 묶어 봅니다."""
    pool = list(source_sents) + [" ".join(source_sents[i:i + 2]) for i in range(len(source_sents) - 1)]
    if not claims or not pool:
        return [("", 0.0)] * len(claims)
    cv, pv = embed(claims), embed(pool)
    out = []
    for c in cv:
        j = max(range(len(pool)), key=lambda k: cos(c, pv[k]))
        out.append((pool[j], round(cos(c, pv[j]), 3)))
    return out


SOFT = re.compile(r"\?\s*$|(세요|할까요|봅시다|보세요|주세요|드립니다|입니다만|같아요|싶어요|구독|좋아요|댓글|안녕)")


def unsupported(text, source, below=None, skip_soft=True):
    """[{sentence, sim, nearest, novel}] — 근거와 뜻이 먼 문장. 인사 · 권유 · 물음(SOFT)은 주장이 아니어서 뺍니다."""
    if not embed_ready():
        return []
    below = UNSUPPORTED_BELOW if below is None else below
    claims = [s for s in sentences(text) if len(s) >= 15 and not (skip_soft and SOFT.search(s))]
    try:
        matches = best_match(claims, sentences(source) or [source])
    except Exception:
        return []
    # 유사도만으로는 같은 주제 안의 지어내기를 못 가립니다 (2026-11-10 실측, 근거: 수면 기사 5문장):
    #   바꿔 말한 맞는 문장 0.73~0.86 · 주제는 같지만 근거에 없는 주장('면역력이 약해져 감기') 0.67~0.71 · 딴 얘기 0.50~0.53
    # 그래서 가운데 구간(SIM_MID 미만)은 '근거 전체에 없는 낱말이 둘 이상'일 때만 표시합니다.
    src_flat = _flat(source)
    out = []
    for s, (near, sim) in zip(claims, matches):
        novel = list(dict.fromkeys(w for w in _nouns(s) if _flat(w) not in src_flat))
        if sim < below or (sim < SIM_MID and len(novel) >= 2):
            out.append({"sentence": s, "sim": sim, "nearest": near, "novel": novel})
    return out


# ── 한 번에 ──────────────────────────────────────────────────
def check(text, source, allow=(), use_embed=True, below=None):
    """네 가지를 한 번에. {names, numbers, flips, unsupported, embed, warnings:[화면에 보일 문장]}"""
    names = new_names(text, source, allow)
    nums = number_context(text, source)
    flp = [f for f in flips(text, source) if f["sentence"] not in {n["sentence"] for n in nums}]
    uns = unsupported(text, source, below) if use_embed else []
    warnings = []
    if names:
        warnings.append("근거에 없는 이름: " + ", ".join(names[:8]))
    for n in nums[:5]:
        warnings.append(f"숫자 {n['number']} 이 가리키는 것이 근거와 다름 ({', '.join(n['missing'])}): “{n['sentence'][:60]}”"
                        f" ← 근거 “{n['source_sentence'][:60]}”")
    for f in flp[:5]:
        warnings.append(f"근거와 반대로 읽힘 ({', '.join(f['why'])}): “{f['sentence'][:60]}” ← 근거 “{f['source_sentence'][:60]}”")
    for u in uns[:5]:
        extra = f" · 근거에 없는 낱말 {', '.join(u['novel'][:4])}" if u.get("novel") else ""
        warnings.append(f"근거에서 비슷한 문장을 못 찾음 (유사도 {u['sim']:.2f}{extra}): “{u['sentence'][:70]}”")
    return {"names": names, "numbers": nums, "flips": flp, "unsupported": uns,
            "embed": bool(use_embed and embed_ready()), "warnings": warnings}


def same_story(a, b, at=0.92):
    """두 글이 같은 보도자료를 받아쓴 것인가 — 앞 600자의 임베딩 코사인. 임베딩이 없으면 글자 3-gram 겹침."""
    a, b = (a or "")[:600], (b or "")[:600]
    if len(a) < 80 or len(b) < 80:
        return False
    if embed_ready():
        try:
            va, vb = embed([a, b])
            return cos(va, vb) >= at
        except Exception:
            pass
    ga = {_flat(a)[i:i + 3] for i in range(len(_flat(a)) - 2)}
    gb = {_flat(b)[i:i + 3] for i in range(len(_flat(b)) - 2)}
    return len(ga & gb) / max(1, min(len(ga), len(gb))) >= 0.6
