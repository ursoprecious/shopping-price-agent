"""LLM 연결 — 엔진 4가지를 같은 모양(LangChain 채팅 모델)으로 돌려줍니다.

    엔진 'ollama' : 이 PC 의 Ollama (키 없음 · 무료 · 기본값)         ChatOpenAI + base_url=127.0.0.1:11434/v1
    엔진 'openai' : OpenAI API (강의 노트북과 같은 gpt-4o-mini)         ChatOpenAI          ← OPENAI_API_KEY
    엔진 'gemini' : Google Gemini API                                  ChatOpenAI + Gemini 의 OpenAI 호환 주소  ← GEMINI_API_KEY
    엔진 'claude' : Anthropic Claude API                               공식 anthropic SDK  ← ANTHROPIC_API_KEY

체인 코드(`prompt | llm`, `llm.with_structured_output(스키마, method="json_schema")`)는 엔진이 달라도 한 줄도 다르지 않습니다.
키는 각 폴더의 `.env` 에 넣습니다 (`.env.example` 참고). 코드에 키를 적지 않습니다.

이 파일은 10개 프로젝트에 똑같이 들어 있습니다. 원본은 `포트폴리오\\공통\\llm.py` 이고 `포트폴리오\\공통\\나눠주기.py` 가 복사합니다.

⚠ Ollama 의 /v1 은 입력이 약 2,500 토큰을 넘으면 앞부분을 말없이 버립니다 (4주차 실측, 2026-10-30).
   그래서 문맥만 16K 로 늘린 파생 모델(gemma3:4b-ctx16k)을 처음 한 번 만들어 씁니다. 가중치는 공유합니다.
⚠ Claude 는 temperature 를 받지 않습니다 (지금 모델은 보내면 400 오류). 그래서 Claude 에는 보내지 않고,
   생각의 깊이는 effort 로 정합니다 (CLAUDE_EFFORT, 기본 medium).
"""
import json
import os
import re
import time
import urllib.request

from langchain_openai import ChatOpenAI

# ───────────────────────── 회복 층 (2026-12-02 · 37강 '실패-극복') ─────────────────────────
# 엔진 호출이 시간 초과 · 연결 끊김 · 429 · 5xx 로 실패하면 기록을 남기고 **같은 엔진으로** 다시 합니다 (기본 2번 더, 1초 → 2초 뒤).
# 다른 엔진으로 몰래 바꾸지 않습니다 — 고른 엔진의 답만 나옴 (사용자 결정 2026-12-02: 로컬로 대체하지 않음).
# 일부러 내는 오류: arm_fault() 또는 화면 '엔진 기록' 의 [연습] 버튼 → 다음 호출의 첫 시도만 제한 시간을 아주 짧게(0.01초) 줄여
#   진짜 시간 초과가 나게 합니다 (가짜 예외를 던지지 않음). LLM_FAULT_NEXT=1 로 켜자마자 걸어 둘 수도 있습니다.
# 기록은 attach_events(app) 를 부른 Flask 앱의 /api/llm_events 와 화면 왼쪽 아래 '엔진 기록' 상자에 나옵니다.
import collections
import threading

RETRIES = int(os.getenv("LLM_RETRIES", "2"))
FAULT_TIMEOUT = 0.01   # 짧은 답은 0.3초 안에 끝나 버려 시간 초과가 안 날 때가 있음 (2026-12-02 시험)
EVENTS = collections.deque(maxlen=80)
_EV = {"id": 0, "call": 0, "fault": int(os.getenv("LLM_FAULT_NEXT", "0") or 0)}
_EV_LOCK = threading.Lock()


def _event(kind, engine, model, msg="", sec=None, call=None):
    """엔진 기록 상자에 한 줄 남기기 (시작 · 성공 · 실패 · 다시 시도, 걸린 초)"""
    with _EV_LOCK:
        _EV["id"] += 1
        EVENTS.append({"id": _EV["id"], "t": time.strftime("%H:%M:%S"), "kind": kind, "engine": engine, "model": str(model),
                       "msg": msg, "sec": None if sec is None else round(sec, 1), "call": call})


def arm_fault(n=1):
    """다음 n 번 호출의 첫 시도를 일부러 시간 초과시킴 (연습용)"""
    with _EV_LOCK:
        _EV["fault"] += n
    _event("연습", "-", "-", f"다음 호출의 첫 시도는 제한 시간을 {FAULT_TIMEOUT}초로 줄여 일부러 시간 초과를 냅니다")


def _take_fault():
    """'연습' 버튼으로 걸어 둔 일부러 낼 실패가 남아 있으면 하나 쓰고 True"""
    with _EV_LOCK:
        if _EV["fault"] > 0:
            _EV["fault"] -= 1
            return True
    return False


def _classify(e):
    """(다시 하면 될 수 있나, 사람이 읽을 이름)"""
    chain, x = [], e
    while x is not None and len(chain) < 6:
        chain.append(x)
        x = x.__cause__ or x.__context__
    names = " ".join(type(c).__name__ for c in chain)
    msg = " ".join(str(c) for c in chain).lower()
    code = next((getattr(c, "status_code", None) for c in chain if getattr(c, "status_code", None)), None)
    if "Timeout" in names or "timed out" in msg or "시간 초과" in msg:
        return True, "시간 초과"
    if code == 429 or "RateLimit" in names or "429" in msg:
        return True, "요청 한도(429)"
    if (code and 500 <= code < 600) or "InternalServer" in names or "ServiceUnavailable" in names:
        return True, f"서버 오류({code or '5xx'})"
    if "Connection" in names or "연결하지 못했" in msg or "connection" in msg:
        return True, "연결 끊김"
    return False, type(e).__name__


def run_resilient(engine, model, attempt):
    """attempt(fault: bool) 를 재시도 규칙대로 부름 (같은 엔진으로만)"""
    with _EV_LOCK:
        _EV["call"] += 1
        call = _EV["call"]
    last = None
    for i in range(RETRIES + 1):
        fault = i == 0 and _take_fault()
        t = time.time()
        try:
            r = attempt(fault)
            _event("성공", engine, model, "정상 응답" if i == 0 else f"{i + 1}번째 시도에서 정상 응답", time.time() - t, call)
            return r
        except Exception as e:  # noqa: BLE001 — 어떤 오류든 기록은 남기고, 다시 할지는 _classify 가 정함
            ok, label = _classify(e)
            why = f"{label} — 일부러 제한 시간을 {FAULT_TIMEOUT}초로 줄인 시도" if fault else f"{label}: {str(e)[:140]}"
            _event("실패", engine, model, why, time.time() - t, call)
            last = e
            if not ok:
                raise
            if i < RETRIES:
                wait = 1.0 * (i + 1)
                _event("재시도", engine, model, f"{wait:.0f}초 뒤 다시 합니다 ({i + 2}/{RETRIES + 1}번째 시도)", None, call)
                time.sleep(wait)
    _event("실패", engine, model, f"{RETRIES + 1}번 모두 실패 — 오류로 알립니다", None, call)
    raise last


class RChatOpenAI(ChatOpenAI):
    """ChatOpenAI 에 회복 층을 얹은 것 (Ollama · OpenAI · Gemini 가 씀)"""
    engine: str = "ollama"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        """OpenAI 호환 엔진 호출에 '시간 초과 · 연결 끊김이면 다시 시도' 를 씌움. 연습용 실패를 걸면 짧은 시간 제한으로 한 번 일부러 실패시킴"""
        parent = super()._generate

        def attempt(fault):
            """한 번 시도: 보통은 그대로 부르고, 연습용 실패일 때만 시간 제한을 아주 짧게 바꿔 부른 뒤 되돌림"""
            if not fault:
                return parent(messages, stop=stop, run_manager=run_manager, **kwargs)
            orig, orig_root = self.client, self.root_client   # 글은 client, 구조화 출력(parse)은 root_client 로 나감 — 둘 다
            short = orig_root.with_options(timeout=FAULT_TIMEOUT, max_retries=0)
            self.client, self.root_client = short.chat.completions, short
            try:
                return parent(messages, stop=stop, run_manager=run_manager, **kwargs)
            finally:
                self.client, self.root_client = orig, orig_root

        return run_resilient(self.engine, self.model_name, attempt)


class GeminiChat(RChatOpenAI):
    """Gemini 의 OpenAI 호환 주소 + 한도 기다리기.
    무료 한도는 모델마다 **1분에 5번**입니다 (2026-10-31 실측: 3번째 연속 호출에서 429, "retry in 35s").
    리서치 · 업무 비서처럼 한 번에 여러 번 부르는 에이전트는 걸리기 쉬워, 429 · 503 이면 서버가 알려 준 만큼
    (최대 65초) 기다렸다 두 번까지 다시 합니다. 하루 한도가 끝난 경우는 기다려도 안 되니 그대로 오류로 알립니다."""

    def _generate(self, *args, **kwargs):
        """Gemini 무료 한도(429 · 503)에 걸리면 잠깐 기다렸다 두 번까지 다시 시도. 하루 한도(PerDay)는 기다려도 소용없어 바로 오류"""
        for attempt in range(3):
            try:
                return super()._generate(*args, **kwargs)
            except Exception as e:
                msg = str(e)
                busy = "429" in msg or "503" in msg or "RESOURCE_EXHAUSTED" in msg or "UNAVAILABLE" in msg
                if not busy or attempt == 2 or "PerDay" in msg:
                    if "PerDay" in msg:
                        raise RuntimeError("Gemini 무료 한도(하루)를 다 썼습니다. 내일 다시 하거나 다른 엔진을 고르세요") from e
                    raise
                m = re.search(r"retry in ([\d.]+)s|retryDelay['\"]?:\s*['\"](\d+)s", msg)
                wait = float(m.group(1) or m.group(2)) if m else 20 * (attempt + 1)
                time.sleep(min(wait + 1, 65))

OLLAMA = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma3:4b")
NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "16384"))
CTX_SUFFIX = f"-ctx{NUM_CTX // 1024}k"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"

# 화면에 보여 줄 모델 (맨 앞이 기본값). 목록에 없는 모델은 .env 의 *_MODEL 로 기본값을 바꾸면 됩니다.
API_MODELS = {
    "openai": [os.getenv("OPENAI_MODEL", "gpt-4o-mini"), "gpt-4o"],
    "gemini": [os.getenv("GEMINI_MODEL", "gemini-3.6-flash"), "gemini-3.7-flash", "gemini-3.1-pro-preview"],
    "claude": [os.getenv("CLAUDE_MODEL", "claude-opus-5-5"), "claude-sonnet-5-5", "claude-haiku-5-5"],
}
OPENAI_MODEL = API_MODELS["openai"][0]  # 예전 화면 코드(3~8주차 /api/state)가 읽는 이름
KEY_ENV = {"openai": ["OPENAI_API_KEY"], "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"], "claude": ["ANTHROPIC_API_KEY"]}
NAMES = {"ollama": "로컬 Ollama (무료 · 이 PC 안에서)", "openai": "OpenAI API (과금)",
         "gemini": "Google Gemini API (Flash 는 무료 한도 있음)", "claude": "Anthropic Claude API (과금)"}
NOTES = {
    "ollama": "글이 이 PC 밖으로 나가지 않습니다.",
    "openai": "입력한 글이 OpenAI 로 보내집니다.",
    "gemini": "입력한 글이 Google 로 보내집니다. 무료 한도로 쓰면 입력이 모델 개선에 쓰일 수 있습니다.",
    "claude": "입력한 글이 Anthropic 으로 보내집니다.",
}


def api_key(engine):
    """엔진의 API 키를 .env(환경 변수)에서 찾기. 없으면 빈 글자"""
    return next((os.getenv(k, "").strip() for k in KEY_ENV.get(engine, []) if os.getenv(k, "").strip()), "")


def has_openai_key():  # 예전 화면 코드와 맞추려고 남김
    """OpenAI 키가 있는지 (예전 화면 코드와 맞추려고 남긴 함수)"""
    return bool(api_key("openai"))


def ollama_models():
    """설치된 Ollama 모델 이름 목록. 꺼져 있으면 None"""
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=2) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except OSError:
        return None


def base_models():
    """화면에 고를 수 있게 보여 줄 Ollama 모델 (파생 모델 · 임베딩 모델은 뺌)"""
    return [m for m in (ollama_models() or []) if "-ctx" not in m and "embed" not in m]


def ensure_ctx_model(base):
    """base 의 문맥 길이만 늘린 파생 모델 이름을 돌려줍니다. 없으면 만듭니다 (몇 초)."""
    if "-ctx" in base:
        return base
    name = base + CTX_SUFFIX
    if name not in (ollama_models() or []):
        body = json.dumps({"model": name, "from": base, "parameters": {"num_ctx": NUM_CTX},
                           "stream": False}).encode()
        req = urllib.request.Request(OLLAMA + "/api/create", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            if json.load(r).get("status") != "success":
                raise RuntimeError(f"{name} 을 만들지 못했습니다")
    return name


def default_engine():
    """기본은 로컬. .env 에 LLM_ENGINE=claude 처럼 적으면 그 엔진이 기본값이 됩니다.
    (예전에는 OpenAI 키가 있으면 저절로 OpenAI 로 바뀌었는데, 키가 여럿일 수 있어 그렇게 하지 않습니다)"""
    e = os.getenv("LLM_ENGINE", "ollama").strip().lower()
    return e if e in NAMES else "ollama"



def engines():
    """화면용: 엔진마다 쓸 수 있는지 · 모델 목록 · 안내"""
    out = []
    om = ollama_models()
    out.append({"id": "ollama", "name": NAMES["ollama"], "ready": om is not None,
                "why": "" if om is not None else "Ollama 가 꺼져 있습니다 (시작 메뉴에서 켜세요)",
                "models": base_models(), "default": OLLAMA_MODEL, "note": NOTES["ollama"]})
    for e in ("openai", "gemini", "claude"):
        ok = bool(api_key(e))
        out.append({"id": e, "name": NAMES[e], "ready": ok,
                    "why": "" if ok else f".env 에 {KEY_ENV[e][0]} 가 없습니다",
                    "models": API_MODELS[e], "default": API_MODELS[e][0], "note": NOTES[e]})
    return {"engines": out, "default": default_engine()}


def model_label(llm):
    """LLM 객체에서 모델 이름 꺼내기 (결과 기록용)"""
    return getattr(llm, "model_name", None) or getattr(llm, "model", None) or "?"


def make_llm(engine=None, model=None, temperature=0.3, json_mode=False):
    """고른 엔진(Ollama · OpenAI · Gemini · Claude)과 모델로 LangChain 채팅 모델을 만들어 줌. 실패 시 다시 시도하는 층을 씌움"""
    engine = (engine or default_engine()).lower()
    if engine not in NAMES:
        raise ValueError(f"모르는 엔진: {engine} (ollama · openai · gemini · claude)")
    if engine != "ollama" and model and model not in API_MODELS[engine] and ":" in model:
        model = None  # 화면이 Ollama 모델 이름(gemma3:4b)을 그대로 보낸 경우 → 그 엔진의 기본 모델
    if engine == "ollama":
        if ollama_models() is None:
            raise RuntimeError("Ollama 가 꺼져 있습니다. 시작 메뉴에서 Ollama 를 켜세요.")
        extra = {"response_format": {"type": "json_object"}} if json_mode else {}
        return RChatOpenAI(engine="ollama", model=ensure_ctx_model(model or OLLAMA_MODEL), base_url=OLLAMA + "/v1",
                           api_key="ollama", temperature=temperature, timeout=900, model_kwargs=extra)
    key = api_key(engine)
    if not key:
        raise RuntimeError(f"{KEY_ENV[engine][0]} 가 없습니다. 이 폴더의 .env 에 넣거나 엔진을 '로컬 Ollama' 로 고르세요.")
    model = model or API_MODELS[engine][0]
    if engine == "openai":
        extra = {"response_format": {"type": "json_object"}} if json_mode else {}
        return RChatOpenAI(engine="openai", model=model, api_key=key, temperature=temperature, timeout=180, model_kwargs=extra)
    if engine == "gemini":  # Google 이 내주는 OpenAI 호환 주소 — 체인 코드를 그대로 씀
        extra = {"response_format": {"type": "json_object"}} if json_mode else {}
        return GeminiChat(engine="gemini", model=model, api_key=key, base_url=GEMINI_BASE, temperature=temperature, timeout=180,
                          max_retries=0, model_kwargs=extra)  # 다시 하기는 GeminiChat 이 (서버가 준 대기 시간대로)
    try:  # 공식 anthropic SDK 를 쓰는 LangChain 모델 (Claude 를 고를 때만 불러옴)
        from .claude_chat import ClaudeChat
    except ImportError:
        from claude_chat import ClaudeChat

    class RClaudeChat(ClaudeChat):
        """ClaudeChat 에 회복 층을 얹은 것 (2026-12-02)"""

        def _request(self, messages, output_format=None, timeout=None):
            """Claude 호출에도 같은 '다시 시도' 층을 씌움"""
            def attempt(fault):
                """Claude 한 번 시도 (연습용 실패면 짧은 시간 제한)"""
                return ClaudeChat._request(self, messages, output_format=output_format,
                                           timeout=FAULT_TIMEOUT if fault else timeout)
            return run_resilient("claude", self.claude_model, attempt)

    return RClaudeChat(claude_model=model, api_key=key, effort=os.getenv("CLAUDE_EFFORT", "medium"))


# ───────────────────────── 엔진 기록 화면 (2026-12-02) ─────────────────────────
_PANEL_CODE = r"""(() => {
  if (window.__llmlog) return; window.__llmlog = 1;
  const C = {'실패': '#dc2626', '재시도': '#d97706', '성공': '#16a34a', '연습': '#7c3aed'};
  let last = 0, open = false, rows = [], closeT = null;
  const box = document.createElement('div'); box.id = '__llmlog';
  box.style.cssText = 'position:fixed;left:14px;bottom:14px;z-index:2147483000;font:13px/1.45 "Malgun Gothic",system-ui,sans-serif;color:#0f172a';
  const pill = document.createElement('button');
  pill.style.cssText = 'display:none;border:1px solid #cbd5e1;background:#fff;border-radius:999px;padding:6px 12px;box-shadow:0 2px 8px rgba(0,0,0,.12);cursor:pointer;font:inherit';
  const pane = document.createElement('div');
  pane.style.cssText = 'display:none;width:460px;max-height:340px;overflow:auto;background:#fff;border:1px solid #cbd5e1;border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,.18);padding:10px 12px';
  box.append(pane, pill);
  const show = v => { open = v; pane.style.display = v ? 'block' : 'none'; pill.style.display = v ? 'none' : 'inline-block'; };   // 기록 0건이어도 알약은 보임 → 언제든 열어 [연습] 가능 (2026-12-02)
  pill.onclick = () => show(true);
  const draw = () => {
    pill.textContent = '엔진 기록 · ' + rows.length;
    // 머리줄은 상자가 아래로 스크롤돼도 보이게 고정 (× 가 안 보여 접지 못하던 것, 2026-12-02)
    const head = '<div style="display:flex;align-items:center;gap:8px;margin:-10px -12px 6px;padding:8px 12px;position:sticky;top:-10px;background:#fff;z-index:1;border-bottom:1px solid #e2e8f0"><b style="flex:1">엔진 기록 — 실패 · 재시도</b>' +
      '<button data-f style="border:1px solid #c4b5fd;background:#f5f3ff;color:#5b21b6;border-radius:8px;padding:3px 8px;cursor:pointer;font:inherit">연습: 다음 호출 시간 초과</button>' +
      '<button data-x style="border:0;background:none;cursor:pointer;font-size:16px">×</button></div>';
    pane.innerHTML = head + rows.slice(-14).map(e => '<div style="border-left:4px solid ' + (C[e.kind] || '#94a3b8') + ';padding:3px 8px;margin:4px 0;background:#f8fafc;border-radius:4px">' +
      '<span style="color:#64748b">' + e.t + '</span> <b style="color:' + (C[e.kind] || '#334155') + '">' + e.kind + '</b> ' +
      '<span style="color:#475569">' + e.engine + (e.model && e.model !== '-' ? ' · ' + e.model : '') + '</span>' + (e.sec != null ? ' <span style="color:#64748b">(' + e.sec + '초)</span>' : '') +
      '<div>' + String(e.msg).replace(/</g, '&lt;') + '</div></div>').join('');
    pane.querySelector('[data-x]').onclick = () => show(false);
    pane.querySelector('[data-f]').onclick = () => fetch('/api/llm_events/fault', {method: 'POST'}).then(tick);
    pane.scrollTop = pane.scrollHeight;
  };
  const tick = () => fetch('/api/llm_events?since=' + last).then(r => r.json()).then(j => {
    if (!j.events.length) return;
    last = j.events[j.events.length - 1].id; rows = rows.concat(j.events).slice(-60); draw();
    const bad = j.events.some(e => e.kind === '실패');   // '연습' 은 상자에서 누르는 것이라 다시 열지 않음 (접은 뒤 버튼을 가리지 않게, 2026-12-02)
    if (bad) { show(true); clearTimeout(closeT); }
    else if (open && j.events.some(e => e.kind === '성공') && rows.some(e => e.kind === '실패')) { clearTimeout(closeT); closeT = setTimeout(() => show(false), 20000); }
    else show(open);
  }).catch(() => {});
  const start = () => { document.body.appendChild(box); draw(); show(false); tick(); setInterval(tick, 1200); };   // draw(): 기록 0건이어도 [연습] · × 가 있게
  if (document.body) start(); else addEventListener('DOMContentLoaded', start);
})();"""
_PANEL_JS = '<script id="__llmlog_js">' + _PANEL_CODE + "</script>"


def _events_since(since):
    """since 번호 뒤의 엔진 기록만 (화면이 새 줄만 받아 가게)"""
    with _EV_LOCK:
        return {"events": [e for e in EVENTS if e["id"] > since], "fault_armed": _EV["fault"]}


def attach_events(app):
    """웹 앱에 엔진 기록 주소를 달고 '엔진 기록' 상자를 붙임. 두 번 불러도 한 번만 붙음.
    Flask: HTML 응답마다 상자를 자동으로 끼움.  FastAPI: /api/llm_events/panel.js 를 달아 둠 — 화면 HTML 에
    <script src="/api/llm_events/panel.js"></script> 한 줄을 넣어야 보임."""
    if getattr(app, "_llm_events_attached", False):
        return app
    app._llm_events_attached = True
    if hasattr(app, "add_api_route"):   # FastAPI
        from fastapi.responses import JSONResponse, Response

        def _fev(since: int = 0):
            """FastAPI: 엔진 기록 새 줄을 JSON 으로"""
            return JSONResponse(_events_since(since))

        def _ffault():
            """FastAPI: 다음 호출 한 번을 일부러 실패시키는 '연습' 걸기"""
            arm_fault(1)
            return JSONResponse({"ok": True, "fault_armed": _EV["fault"]})

        app.add_api_route("/api/llm_events", _fev, methods=["GET"], include_in_schema=False)
        app.add_api_route("/api/llm_events/fault", _ffault, methods=["POST"], include_in_schema=False)
        app.add_api_route("/api/llm_events/panel.js", lambda: Response(_PANEL_CODE, media_type="application/javascript"),
                          methods=["GET"], include_in_schema=False)
        return app
    from flask import jsonify, request

    def _events():
        """Flask: 엔진 기록 새 줄을 JSON 으로"""
        return jsonify(_events_since(int(request.args.get("since", 0) or 0)))

    def _fault():
        """Flask: 다음 호출 한 번을 일부러 실패시키는 '연습' 걸기"""
        arm_fault(1)
        return jsonify({"ok": True, "fault_armed": _EV["fault"]})

    app.add_url_rule("/api/llm_events", "_llm_events", _events, methods=["GET"])
    app.add_url_rule("/api/llm_events/fault", "_llm_events_fault", _fault, methods=["POST"])

    @app.after_request
    def _inject(resp):
        """웹 화면(HTML)을 보낼 때 </body> 앞에 엔진 기록 상자 스크립트를 끼워 넣음"""
        try:
            # send_file 로 보낸 화면은 direct_passthrough · is_streamed 가 둘 다 참 → 받아들임. 진짜 스트리밍(생성기)은 건너뜀 (2026-12-02: 03주차)
            if resp.mimetype == "text/html" and resp.status_code == 200 and (resp.direct_passthrough or not resp.is_streamed):
                resp.direct_passthrough = False
                html = resp.get_data(as_text=True)
                i = html.lower().rfind("</body>")
                if i > 0 and "__llmlog_js" not in html:
                    resp.set_data(html[:i] + _PANEL_JS + html[i:])
        except Exception:  # noqa: BLE001 — 기록 상자는 덤. 화면을 망가뜨리지 않음
            pass
        return resp
    return app
