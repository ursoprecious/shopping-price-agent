"""저장소 — SQLite 한 파일 (data\\shop.db)

items         : 지켜볼 상품 (검색어 또는 주소 · 목표가 · 하락 기준 · 포함/제외 낱말)
prices        : 확인할 때마다 한 줄 (가격 기록 — 추세 계산에 씀)
alert_history : 보낸 알림 (교안 23 '중복 방지 구현 방법' 1번: 상품 ID · 알림 조건 · 발송 시간)
alert_state   : 조건 상태 (같은 교안 3번: '이미 알림을 보낸 조건'인지 표시하는 플래그)
"""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY, kind TEXT, query TEXT, label TEXT, target_price INTEGER, drop_abs INTEGER,
  drop_pct REAL, include TEXT, exclude TEXT, request TEXT, created TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS prices (
  item_id INTEGER, ts TEXT, price INTEGER, name TEXT, url TEXT, shops INTEGER, candidates TEXT);
CREATE TABLE IF NOT EXISTS alert_history (
  item_id INTEGER, condition TEXT, price INTEGER, ts TEXT, message TEXT, channels TEXT);
CREATE TABLE IF NOT EXISTS alert_state (
  item_id INTEGER, condition TEXT, met INTEGER, PRIMARY KEY (item_id, condition));
"""


def now():
    """지금 시각 (초까지, ISO 형식)"""
    return datetime.now().isoformat(timespec="seconds")


class Store:
    """SQLite 저장소: 감시 상품(items) · 가격 기록(prices) · 보낸 알림(alert_history) · 목표가 상태(alert_state)"""
    def __init__(self, path):
        """DB 를 열고 표를 만듦. 예전 DB 에 없는 열(price_ship)은 그 자리에서 추가"""
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(prices)")]
        if "price_ship" not in cols:  # 2026-11-10 배송비 포함 최저가 (예전 DB 에는 없는 열)
            self.db.execute("ALTER TABLE prices ADD COLUMN price_ship INTEGER")
            self.db.commit()

    def q(self, sql, *args):
        """SQL 을 실행해 결과를 dict 목록으로"""
        return [dict(r) for r in self.db.execute(sql, args)]

    def add_item(self, **f):
        """감시 상품 한 줄 추가 (포함 · 제외 낱말은 JSON 글자로 저장). 새 번호를 돌려줌"""
        f = f | {"include": json.dumps(f.get("include") or [], ensure_ascii=False),
                 "exclude": json.dumps(f.get("exclude") or [], ensure_ascii=False), "created": now()}
        cols = ",".join(f)
        cur = self.db.execute(f"INSERT INTO items ({cols}) VALUES ({','.join('?' * len(f))})", list(f.values()))
        self.db.commit()
        return cur.lastrowid

    def items(self, active=True):
        """감시 상품 목록 (active=True 면 켜진 것만), 포함 · 제외 낱말은 목록으로 되돌려 줌"""
        rows = self.q("SELECT * FROM items" + (" WHERE active=1" if active else "") + " ORDER BY id DESC")
        for r in rows:
            r["include"], r["exclude"] = json.loads(r["include"] or "[]"), json.loads(r["exclude"] or "[]")
        return rows

    def item(self, item_id):
        """번호로 상품 하나 찾기. 없으면 None"""
        rows = [r for r in self.items(active=False) if r["id"] == item_id]
        return rows[0] if rows else None

    def update_item(self, item_id, **f):
        """상품의 칸 몇 개 고치기 (목표가 · 켜고 끄기 등)"""
        self.db.execute(f"UPDATE items SET {','.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), item_id])
        self.db.commit()

    def add_price(self, item_id, price, name, url, shops=None, candidates=None, price_ship=None):
        """확인한 가격 한 줄 기록 (최저가 · 상품명 · 주소 · 판매처 수 · 후보 목록 · 배송비 포함가)"""
        self.db.execute("INSERT INTO prices (item_id, ts, price, name, url, shops, candidates, price_ship) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (item_id, now(), price, name, url, shops,
                         json.dumps(candidates or [], ensure_ascii=False), price_ship))
        self.db.commit()

    def history(self, item_id, n=60):
        """가격 기록 최근 n 개를 오래된 것 → 최신 순서로"""
        rows = self.q("SELECT * FROM prices WHERE item_id=? ORDER BY ts DESC LIMIT ?", item_id, n)
        return rows[::-1]  # 과거 → 최신

    def last_alert(self, item_id, condition):
        """이 상품 · 이 조건으로 마지막에 보낸 알림 (24시간 중복 방지에 씀)"""
        r = self.q("SELECT * FROM alert_history WHERE item_id=? AND condition=? ORDER BY ts DESC LIMIT 1",
                   item_id, condition)
        return r[0] if r else None

    def add_alert(self, item_id, condition, price, message, channels):
        """보낸 알림 기록 (조건 · 가격 · 글 · 채널별 결과)"""
        self.db.execute("INSERT INTO alert_history VALUES (?,?,?,?,?,?)",
                        (item_id, condition, price, now(), message, json.dumps(channels, ensure_ascii=False)))
        self.db.commit()

    def alerts(self, n=50):
        """최근 보낸 알림 목록 (상품 이름을 붙여서)"""
        return self.q("SELECT a.*, i.label FROM alert_history a LEFT JOIN items i ON i.id=a.item_id "
                      "ORDER BY a.ts DESC LIMIT ?", n)

    def state(self, item_id, condition):
        """목표가 조건이 지금 '닿은 상태' 인지 — 닿아 있는 동안은 다시 알리지 않음"""
        r = self.q("SELECT met FROM alert_state WHERE item_id=? AND condition=?", item_id, condition)
        return bool(r and r[0]["met"])

    def set_state(self, item_id, condition, met):
        """목표가 조건 상태 저장 (값이 다시 목표가 위로 올라가면 풀림)"""
        self.db.execute("INSERT INTO alert_state VALUES (?,?,?) ON CONFLICT(item_id, condition) DO UPDATE SET met=?",
                        (item_id, condition, int(met), int(met)))
        self.db.commit()
