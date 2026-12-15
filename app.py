"""가격 비교 및 쇼핑 에이전트 웹 화면 — http://127.0.0.1:8826

    python app.py              # 브라우저도 엽니다
    python app.py --no-browser # 도구모음에서 켤 때

'자동 확인'을 켜 두면 이 창이 열려 있는 동안 N시간마다 모든 상품을 확인합니다.
창을 닫아도 매일 확인하려면 README 의 '작업 스케줄러' 를 보세요.

화면: templates/index.html (2026-11-06 Stitch 시안 stitch_1_6). 예전 화면은 /classic.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
import agent  # noqa: E402  (.env 도 여기서 읽힙니다)
from tools import alerts, llm, recommend  # noqa: E402

PORT = 8826
SETTINGS = ROOT / "data" / "settings.json"
CHECK_LOG = ROOT / "_점검기록.json"   # 화면에서 돌린 마지막 자동 점검
DAILY_LOG = ROOT / "data" / "check.log"  # check_all.bat (작업 스케줄러) 의 기록
TASK = "ShopPriceCheck"               # README 의 작업 스케줄러 이름
app = Flask(__name__, template_folder=str(ROOT / "templates"))
app.json.ensure_ascii = False
app.json.sort_keys = False
app.config["TEMPLATES_AUTO_RELOAD"] = True
JOBS = {}
LOCK = threading.Lock()  # 사이트에 요청이 몰리지 않게 확인은 한 번에 하나씩
LAST_RUN = {}            # 이 서버가 켜진 뒤 마지막 '모두 확인' 결과 (화면 맨 위 띠)


def settings():
    """화면 설정(자동 확인 간격 · 마지막 자동 확인 시각)을 data 폴더의 JSON 에서 읽기. 없거나 깨졌으면 기본값"""
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"auto_hours": 0, "last_auto": None}


def save_settings(s):
    """화면 설정을 JSON 으로 저장"""
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def job(fn):
    """오래 걸리는 일(fn)을 뒤에서 돌리고 작업 번호를 돌려줌 — 화면은 /api/job/<번호> 로 진행 상황을 물어봄"""
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"done": False, "result": None, "error": None, "progress": ""}

    def work():
        """뒤에서 실제로 도는 부분: 한 번에 하나만(LOCK) 실행하고 결과 · 오류를 JOBS 에 적음"""
        with LOCK:
            try:
                JOBS[jid]["result"] = fn(JOBS[jid])
            except Exception as e:
                JOBS[jid]["error"] = str(e)[:800]
            JOBS[jid]["done"] = True
    threading.Thread(target=work, daemon=True).start()
    return jsonify(id=jid)


@app.get("/")
def index():
    # Jinja 를 거치지 않음 (JS 의 ${…} · {# 와 부딪히지 않게)
    """첫 화면(templates/index.html)을 그대로 보냄"""
    return send_file(ROOT / "templates" / "index.html")


@app.get("/classic")
def classic():
    """2026-11-06 이전 화면 (비교용으로 남김)"""
    return render_template("index_classic.html")


def _task():
    """작업 스케줄러에 ShopPriceCheck 가 있는지 (README 의 매일 확인). 있으면 다음 실행 시각"""
    try:
        p = subprocess.run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST"], capture_output=True, timeout=8,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode != 0:
            return {"exists": False}
        text = p.stdout.decode("cp949", "replace")
        nxt = re.search(r"(?:Next Run Time|다음 실행 시간):\s*(.+)", text)
        return {"exists": True, "next": nxt.group(1).strip() if nxt else ""}
    except Exception:
        return {"exists": None}


def _last_check():
    """마지막 자동 점검 기록(_점검기록.json)을 읽기. 없으면 None"""
    try:
        return json.loads(CHECK_LOG.read_text(encoding="utf-8")) if CHECK_LOG.exists() else None
    except (OSError, ValueError):
        return None


@app.get("/api/status")
def status():
    """화면 위쪽 상태 줄에 쓸 값: 엔진 · 알림 채널 · 설정 · 최근 확인 시각 · 오늘 보낸 알림 수 등"""
    q = agent.store.q
    day_ago = (datetime.now() - timedelta(hours=alerts.COOLDOWN_H)).isoformat(timespec="seconds")
    last_price = q("SELECT max(ts) t FROM prices")[0]["t"]
    s = settings()
    return jsonify(ollama=llm.ollama_models() is not None, openai=llm.has_openai_key(),
                   channels=alerts.channels_status(), settings=s, cooldown_h=alerts.COOLDOWN_H,
                   min_interval_h=agent.MIN_INTERVAL.total_seconds() / 3600,
                   # 아래는 2026-11-06 화면용 — 전부 shop.db · 코드 · 작업 스케줄러에서 읽은 값
                   db={"path": os.path.relpath(agent.DB, ROOT) if agent.DB.is_relative_to(ROOT) else str(agent.DB), "kb": round(agent.DB.stat().st_size / 1024) if agent.DB.exists() else 0,
                       "items": q("SELECT count(*) n FROM items WHERE active=1")[0]["n"],
                       "paused": q("SELECT count(*) n FROM items WHERE active=0")[0]["n"],
                       "prices": q("SELECT count(*) n FROM prices")[0]["n"],
                       "alerts": q("SELECT count(*) n FROM alert_history")[0]["n"],
                       "alerts_24h": q("SELECT count(*) n FROM alert_history WHERE ts>=?", day_ago)[0]["n"],
                       "last_price": last_price},
                   rules={"outlier": agent.OUTLIER, "default_exclude": agent.DEFAULT_EXCLUDE,
                          "request_gap": agent.REQUEST_GAP, "sim_min": recommend.SIM_MIN,
                          "default_pct": 10, "default_abs": 50_000},
                   next_auto=(s.get("last_auto") or 0) + (s.get("auto_hours") or 0) * 3600 if s.get("auto_hours") else None,
                   last_run=LAST_RUN or None, busy=LOCK.locked(), task=_task(),
                   source_health=agent.source_health(),
                   daily_log=DAILY_LOG.read_text(encoding="utf-8", errors="replace")[-1500:] if DAILY_LOG.exists() else None,
                   env_file=(ROOT / ".env").exists(), last_check=_last_check(),
                   demo=agent.sources.DEMO)   # 2026-12-02 가상 가격 시연 모드 (src/tools/demo_prices.py)


@app.get("/api/items")
def items():
    """감시 목록 전체 — 상품마다 가격 기록 · 최저가 · 추세 · 마지막 알림 · 후보 수를 붙여 돌려줌"""
    out = []
    for i in agent.store.items(active=False):
        o = agent.overview(i)
        la = agent.store.q("SELECT condition, ts FROM alert_history WHERE item_id=? ORDER BY ts DESC LIMIT 1", i["id"])
        o["last_alert"] = la[0] if la else None
        o["candidates_n"] = len(json.loads((agent.store.history(i["id"], 1) or [{}])[-1].get("candidates") or "[]"))
        out.append(o)
    return jsonify(items=out, alerts=agent.store.alerts(30))


@app.post("/api/add")
def add():
    """새 감시 등록: 부탁 문장(또는 상품 이름 · 주소)을 해석해 저장하고 바로 첫 가격 확인까지 뒤에서 실행"""
    d = request.get_json(force=True)
    text = (d.get("text") or "").strip()
    if not text:
        return jsonify(error="상품 이름 · 부탁 문장 · 상품 주소 중 하나를 넣어 주세요."), 400
    num = lambda k, t=int: t(d[k]) if str(d.get(k) or "").strip() else None  # noqa: E731

    def fn(j):
        """등록 작업 본체 — 해석 · 저장 → 첫 확인. 첫 확인이 실패해도 등록은 남김"""
        j["progress"] = "해석 · 첫 확인 중"
        item_id, notes = agent.add(text, num("target"), num("pct", float), num("abs"), d.get("engine"), d.get("model") or None)
        item = agent.store.item(item_id)
        try:
            first = agent.check(item, force=True)
        except Exception as e:
            first = {"error": str(e)[:300]}
        return {"item": agent.store.item(item_id), "notes": notes, "first": first}
    return job(fn)


@app.post("/api/check")
def check():
    """'지금 확인' 버튼: 상품 하나(id) 또는 전체를 뒤에서 확인"""
    d = request.get_json(force=True)

    def fn(j):
        """확인 작업 본체 — 전체 확인이면 진행 상황(몇 번째 상품)을 화면에 알리고, 결과 요약을 LAST_RUN 에 남김"""
        if d.get("id"):
            return [agent.check(agent.store.item(int(d["id"])), force=True)]
        rs = agent.check_all(force=True, on_item=lambda i, it: j.update(progress=f"{i}번째 · {it['label']}"))
        LAST_RUN.update(at=datetime.now().isoformat(timespec="seconds"), ok=sum("error" not in r for r in rs),
                        failed=sum("error" in r for r in rs), sent=sum(len(r.get("sent", [])) for r in rs))
        return rs
    return job(fn)


@app.get("/api/job/<jid>")
def get_job(jid):
    """뒤에서 도는 작업의 진행 상황 · 결과 (없는 번호면 404)"""
    return jsonify(JOBS.get(jid) or abort(404))


@app.post("/api/item/<int:item_id>")
def edit(item_id):
    """감시 조건 고치기: 목표가 · 하락률 · 하락 금액 · 켜고 끄기 (빈칸이면 그 조건을 지움)"""
    d = request.get_json(force=True)
    f = {}
    for k, t in (("target_price", int), ("drop_pct", float), ("drop_abs", int)):
        if k in d:
            f[k] = t(d[k]) if str(d[k]).strip() else None
    if "active" in d:
        f["active"] = int(bool(d["active"]))
    if f:
        agent.store.update_item(item_id, **f)
    return jsonify(ok=True)


@app.get("/api/alternatives/<int:item_id>")
def alternatives(item_id):
    """비슷하면서 더 싼 대안 찾기 (TF-IDF 유사도) — 실패하면 오류 글을 400 으로"""
    try:
        return jsonify(agent.alternatives_for(agent.store.item(item_id), request.args.get("base")))
    except Exception as e:
        return jsonify(error=str(e)[:300]), 400


@app.get("/api/candidates/<int:item_id>")
def candidates(item_id):
    """마지막 확인 때 거르기를 통과한 후보 상품 목록"""
    h = agent.store.history(item_id, 1)
    return jsonify(items=json.loads(h[-1]["candidates"]) if h else [])


@app.post("/api/settings")
def set_settings():
    """자동 확인 간격(시간) 저장"""
    s = settings() | {"auto_hours": float(request.get_json(force=True).get("auto_hours") or 0)}
    save_settings(s)
    return jsonify(s)


@app.post("/api/test-toast")
def test_toast():
    """Windows 알림이 실제로 뜨는지 시험 알림 한 번 보내기"""
    return jsonify(alerts.send("[시험] 가격 알림\n알림이 이렇게 뜹니다.", "가격 알림 시험"))


@app.post("/api/selfcheck")
def api_selfcheck():
    """_점검.py (임시 DB · 알림 안 보냄 · 사이트 확인은 인터넷, 20초 안팎) 를 돌려 항목별 결과를 남김"""
    if LOCK.locked():
        return jsonify(error="확인 중입니다. 끝난 뒤에 돌려 주세요."), 409
    try:
        p = subprocess.run([sys.executable, str(ROOT / "_점검.py")], cwd=ROOT, capture_output=True,
                           timeout=240, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return jsonify(error="4분 안에 끝나지 않았습니다"), 504
    text = (p.stdout + p.stderr).decode("utf-8", "replace")
    m = re.search(r"통과 (\d+) · 실패 (\d+)", text)
    items, group = [], ""
    for line in text.splitlines():
        g = re.match(r"\[\d+\]\s*(.+)", line.strip())
        if g:
            group = g.group(1)
            continue
        c = re.match(r"\s*([✔✘])\s+(.+?)(?:\s+—\s+(.*))?$", line)
        if c:
            items.append({"ok": c.group(1) == "✔", "name": c.group(2), "group": group, "detail": c.group(3) or ""})
    rec = dict(passed=int(m.group(1)) if m else None, failed=int(m.group(2)) if m else None,
               code=p.returncode, at=time.strftime("%Y-%m-%d %H:%M"), items=items, output=text[-6000:])
    CHECK_LOG.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return jsonify(**rec)


@app.get("/api/notes")
def notes():
    """'만들면서 고친 것' · '한계' — README 에서 그대로 읽음 (README 가 원본)"""
    text = (ROOT / "README.md").read_text(encoding="utf-8")

    def section(start):
        """README 에서 '## 제목' 하나의 내용만 잘라 오기 (화면의 '한계' 칸에 보여 줌)"""
        i = text.find(start)
        if i < 0:
            return ""
        j = text.find("\n## ", i + len(start))
        return text[i:j if j > 0 else None]

    fixes = []
    for line in section("만들면서 고친 것").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.strip().startswith("|") and len(cells) == 3 and cells[0] != "문제" and not set(cells[0]) <= set("-: "):
            fixes.append({"problem": cells[0], "cause": cells[1], "fix": cells[2]})
    limits = []
    for line in section("## 한계").splitlines():
        if line.startswith("- "):
            limits.append(line[2:].strip())
        elif line.startswith("  ") and limits:
            limits[-1] += " " + line.strip()
    return jsonify(fixes=fixes, limits=limits)


def auto_loop():
    """'자동 확인'이 켜져 있으면 N시간마다 모든 상품 확인 (이 창이 열려 있는 동안만)"""
    while True:
        time.sleep(60)
        s = settings()
        h = s.get("auto_hours") or 0
        if not h:
            continue
        last = s.get("last_auto") or 0
        if time.time() - last >= h * 3600 and not LOCK.locked():
            with LOCK:
                try:
                    agent.check_all()
                except Exception as e:
                    print("자동 확인 실패:", e)
            save_settings(settings() | {"last_auto": time.time()})


@app.post("/api/task")
def api_task():
    """작업 스케줄러에 매일 확인(ShopPriceCheck)을 등록 · 해제 (2026-11-10). 화면의 버튼을 눌렀을 때만 합니다.
    이 사용자의 예약 작업 하나를 만들 뿐이고 관리자 권한은 쓰지 않습니다."""
    d = request.get_json(force=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if d.get("on"):
        at = d.get("at") or "09:00"
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
            return jsonify(error="시각은 09:00 처럼 써 주세요."), 400
        if at[:2] == "06":
            return jsonify(error="06시대는 다른 예약 작업(묵상 · 영어)이 Ollama 를 쓰는 시간이라 피해 주세요."), 400
        cmd = ["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "DAILY", "/ST", at,
               "/TR", f'"{ROOT / "check_all.bat"}"']
    else:
        cmd = ["schtasks", "/Delete", "/F", "/TN", TASK]
    p = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=flags)
    if p.returncode != 0 and d.get("on"):
        return jsonify(error=(p.stderr or p.stdout).decode("cp949", "replace").strip()[:300]), 500
    return jsonify(task=_task())


@app.get("/api/engines")
def engines():
    """화면의 '엔진 · 모델' 고르기 (static/engine.js) — 로컬 Ollama · OpenAI · Gemini · Claude 와 키가 있는지"""
    return jsonify(llm.engines())


llm.attach_events(app)  # 2026-12-02 엔진 기록 화면 · 재시도 (37강 실패-극복, 포트폴리오\공통\llm.py)

if __name__ == "__main__":
    threading.Thread(target=auto_loop, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}")).start()
    print(f"가격 비교 · 쇼핑 에이전트: http://127.0.0.1:{PORT}  (이 창을 닫으면 꺼집니다)")
    import logging  # 요청마다 창에 찍히던 접속 기록("GET /api/... 200") 끄기 — 오류는 그대로 보임 (2026-12-04)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    app.run(host="127.0.0.1", port=PORT, debug=False, threaded=True)
