"""화면(templates/index.html)이 인터넷에서 받던 파일을 static/vendor/ 에 받아 둡니다 (2026-11-06)

    python 오프라인파일_받기.py          # 없는 것만 받음
    python 오프라인파일_받기.py --다시    # 전부 새로 받음 (Tailwind 새 버전으로)

받는 것 — 받고 나면 화면은 인터넷 없이도 모양이 같습니다:
    tailwindcss.js     Tailwind Play CDN (화면에서 class 를 읽어 CSS 를 만듦)
    fonts.css + fonts/ Plus Jakarta Sans · Material Symbols Outlined (woff2)

가격 확인(다나와 · 알라딘)은 여전히 인터넷이 필요합니다 — 그 사이트에서 값을 읽어 옵니다.
Plus Jakarta Sans 는 굵기 200..800 만 있습니다. 시안대로 100..900 을 달라고 하면 Google 이 HTTP 400 을 줍니다 (2026-11-06 실측).
"""
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "static" / "vendor"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")  # 이 UA 여야 Google 이 woff2 를 줌

FILES = {
    "tailwindcss.js": "https://cdn.tailwindcss.com",
}
FONT_CSS = [
    "https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@200..800&display=swap",
    "https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&display=swap",
]


def get(url):
    """주소에서 파일 받기"""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def save(path, data):
    """받은 파일을 저장하고 크기를 출력"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    print(f"  ✔ {path.relative_to(ROOT)}  {len(data) / 1024:,.0f} KB")


def main():
    """화면에 쓰는 CSS · JS · 글꼴을 static/vendor 에 받아 둠 — 인터넷 없이도 화면이 같은 모양으로 나오게"""
    sys.stdout.reconfigure(encoding="utf-8")
    again = "--다시" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        p = OUT / name
        if p.exists() and not again:
            print(f"  · {p.relative_to(ROOT)} 이미 있음")
            continue
        save(p, get(url))

    css_path = OUT / "fonts.css"
    if css_path.exists() and not again:
        print(f"  · {css_path.relative_to(ROOT)} 이미 있음")
        return
    parts = []
    for url in FONT_CSS:
        css = get(url).decode("utf-8")

        def local(m):
            """CSS 안의 글꼴 주소를 받은 파일 경로로 바꿈"""
            src = m.group(1)
            name = "fonts/" + hashlib.sha1(src.encode()).hexdigest()[:12] + ".woff2"
            p = OUT / name
            if not p.exists() or again:
                p.parent.mkdir(exist_ok=True)
                p.write_bytes(get(src))
            return f"url({name})"

        parts.append(re.sub(r"url\((https://fonts\.gstatic\.com/[^)]+)\)", local, css))
    css_path.write_text("/* 오프라인파일_받기.py 가 Google Fonts 에서 받아 만든 것 — 손으로 고치지 마세요 */\n"
                        + "\n".join(parts), encoding="utf-8")
    fonts = list((OUT / "fonts").glob("*.woff2"))
    print(f"  ✔ {css_path.relative_to(ROOT)} · 글꼴 파일 {len(fonts)}개 "
          f"{sum(f.stat().st_size for f in fonts) / 1024:,.0f} KB")


if __name__ == "__main__":
    main()
