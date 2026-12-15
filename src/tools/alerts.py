"""가격 하락 알림 — 9주차 2교시

교안 23 의 4단계: ① 임계값 설정 → ② 조건 평가 → ③ 메시지 생성 → ④ 채널 전송
조건 세 가지 (교안 12쪽 '감지 방식'):
  target : 목표가 이하            ("500만원 이하로 떨어지면 알림")
  abs    : 직전보다 N원 이상 하락   ("50,000원 이상 하락하면 알림")
  pct    : 직전보다 N% 이상 하락    ("10% 이상 하락하면 알림")
중복 방지 (교안 15~16쪽):
  - alert_history 에 (상품, 조건, 시각) 기록
  - 같은 상품 · 같은 조건은 COOLDOWN_H(24시간) 안에 다시 안 보냄
  - 조건 상태 플래그: target 은 '이미 목표가 아래라고 알린 상태'면 다시 안 보냄. 목표가 위로 올라가면 플래그를 풀어
    다음에 또 내려올 때 다시 알림 (같은 하락에 매번 알리는 '알림 스팸' 방지)

채널 (교안 22~23 의 SMTP · Slack 은 .env 에 직접 넣었을 때만):
  toast : Windows 알림 (기본, 이 PC 안에서만)
  slack : SLACK_WEBHOOK_URL
  email : SMTP_USER · SMTP_APP_PASSWORD · ALERT_TO (Gmail 은 앱 비밀번호)
"""
import os
import smtplib
import subprocess
import tempfile
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from pathlib import Path

import requests

COOLDOWN_H = 24


def won(n):
    """숫자를 '1,234,000원' 모양으로"""
    return f"{int(n):,}원"


def evaluate(item, prev_price, price):
    """→ [(조건, 사람이 읽을 설명)] 충족된 것만"""
    met = []
    if item.get("target_price") and price <= item["target_price"]:
        met.append(("target", f"목표가 {won(item['target_price'])} 이하"))
    if prev_price and price < prev_price:
        diff = prev_price - price
        if item.get("drop_abs") and diff >= item["drop_abs"]:
            met.append(("abs", f"직전보다 {won(diff)} 하락 (기준 {won(item['drop_abs'])})"))
        if item.get("drop_pct") and diff / prev_price * 100 >= item["drop_pct"]:
            met.append(("pct", f"직전보다 {diff / prev_price * 100:.1f}% 하락 (기준 {item['drop_pct']:g}%)"))
    return met


def decide(store, item, met, price):
    """중복 방지를 거쳐 실제로 보낼 조건만 돌려줌 + 조건 상태 갱신"""
    met_keys = {c for c, _ in met}
    if "target" not in met_keys:
        store.set_state(item["id"], "target", False)  # 목표가 위로 올라감 → 다음 하락 때 다시 알릴 수 있게
    send = []
    for cond, why in met:
        last = store.last_alert(item["id"], cond)
        recent = last and datetime.fromisoformat(last["ts"]) > datetime.now() - timedelta(hours=COOLDOWN_H)
        already = cond == "target" and store.state(item["id"], "target")
        if recent or already:
            continue
        send.append((cond, why))
        if cond == "target":
            store.set_state(item["id"], "target", True)
    return send


def message(item, price, name, url, reasons, prev_price=None, price_ship=None):
    """알림 글 만들기: 상품 · 지금 최저가(직전 값) · 배송비 포함가 · 알린 이유 · 상품명 · 주소"""
    lines = [f"[가격 알림] {item['label']}", f"지금 최저가 {won(price)}" + (f" (직전 {won(prev_price)})" if prev_price else ""),
             f"배송비 포함 {won(price_ship)}" if price_ship and price_ship != price else "",
             *[f"· {why}" for _, why in reasons], name, url]
    return "\n".join(x for x in lines if x)


def channels_status():
    """알림 채널별로 켜졌는지 — Windows 알림은 늘 켜짐, Slack · 메일은 .env 에 값이 있을 때만"""
    return {"toast": True, "slack": bool(os.getenv("SLACK_WEBHOOK_URL")),
            "email": all(os.getenv(k) for k in ("SMTP_USER", "SMTP_APP_PASSWORD", "ALERT_TO"))}


def toast(title, body):
    """Windows 알림. PowerShell 7 은 WinRT 를 못 불러 5.1(powershell.exe)로 띄움 — 히브리어 6_공통.ps1 과 같은 방식"""
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "''")  # noqa: E731
    code = f"""$ErrorActionPreference='Stop'
[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom,ContentType=WindowsRuntime]
$appId='{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
$doc=New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml('<toast><visual><binding template="ToastGeneric"><text>{esc(title)}</text><text>{esc(body)}</text></binding></visual></toast>')
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show((New-Object Windows.UI.Notifications.ToastNotification $doc))
"""
    f = Path(tempfile.gettempdir()) / "shop_toast.ps1"
    f.write_text(code, encoding="utf-8-sig")  # 5.1 은 BOM 이 있어야 한글을 UTF-8 로 읽음
    p = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(f)],
                       capture_output=True, text=True, timeout=30)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[:200])


def slack(text):
    """Slack 웹훅으로 보내기 (.env 의 SLACK_WEBHOOK_URL)"""
    requests.post(os.environ["SLACK_WEBHOOK_URL"], json={"text": text, "mrkdwn": True}, timeout=10).raise_for_status()


def email(subject, text):
    """메일로 보내기 (.env 의 SMTP 계정 · 앱 비밀번호 · 받는 주소)"""
    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subject, os.environ["SMTP_USER"], os.environ["ALERT_TO"]
    with smtplib.SMTP(os.getenv("SMTP_HOST", "smtp.gmail.com"), int(os.getenv("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_APP_PASSWORD"])
        s.send_message(msg)


def send(text, title="가격 알림"):
    """설정된 채널마다 보내고 결과를 돌려줌 {채널: 'ok' | '실패: …'}"""
    if os.getenv("SHOP_NO_NOTIFY"):  # _점검.py 가 씀 — 시험하다 진짜 알림이 나가지 않게
        return {"시험": "보내지 않음"}
    st, out = channels_status(), {}
    if os.getenv("SHOP_PRICE_DEMO") == "1":  # 가상 가격 시연 모드 — 더미 알림이 Slack · 메일로 나가지 않게
        st = st | {"slack": False, "email": False}
    body = text.split("\n", 1)[1] if "\n" in text else text
    for ch, fn in (("toast", lambda: toast(title, body[:250])), ("slack", lambda: slack(text)),
                   ("email", lambda: email(title, text))):
        if not st[ch]:
            continue
        try:
            fn()
            out[ch] = "ok"
        except Exception as e:  # 한 채널이 실패해도 나머지는 보냄
            out[ch] = f"실패: {str(e)[:120]}"
    return out
