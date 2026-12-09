#!/usr/bin/env python3
"""SahiNahi — Indian Cinema & OTT Review Aggregator (Sahi = Fresh, Nahi = Rotten).

Zero-dependency Python 3 + SQLite full-stack server.
Certified Sahi rule: Critic Sahi% >= 85% (with >= 5 critic reviews) AND Audience Sahi% >= 80%.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import secrets
import sqlite3
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from seed_data import SEED_TITLES

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DB = Path(os.environ.get("SAHINAHI_DB", str(BASE_DIR / "sahinahi.sqlite3")))
DB_LOCK = threading.Lock()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(password: str, salt: str | None = None) -> str:
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), 120_000)
    return f"{s}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if "$" not in stored:
        return False
    s, _ = stored.split("$", 1)
    return secrets.compare_digest(hash_password(password, s), stored)


def compute_scores(
    critic_sahi: int,
    critic_total: int,
    audience_sahi: int,
    audience_total: int,
) -> dict[str, Any]:
    critic_pct = round(100 * critic_sahi / critic_total) if critic_total > 0 else 0
    audience_pct = round(100 * audience_sahi / audience_total) if audience_total > 0 else 0
    certified_sahi = bool(critic_total >= 5 and critic_pct >= 85 and audience_total >= 5 and audience_pct >= 80)
    return {
        "critic_sahi_pct": critic_pct,
        "critic_verdict": "Sahi" if critic_pct >= 60 else "Nahi",
        "critic_count": critic_total,
        "audience_sahi_pct": audience_pct,
        "audience_verdict": "Sahi" if audience_pct >= 60 else "Nahi",
        "audience_count": audience_total,
        "certified_sahi": certified_sahi,
    }


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS titles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                year INTEGER NOT NULL,
                release_date TEXT NOT NULL,
                language TEXT NOT NULL,
                format TEXT NOT NULL,
                genres_json TEXT NOT NULL,
                director TEXT NOT NULL,
                cast_json TEXT NOT NULL,
                runtime TEXT NOT NULL,
                trending INTEGER NOT NULL DEFAULT 0,
                is_new INTEGER NOT NULL DEFAULT 0,
                palette_json TEXT NOT NULL,
                synopsis TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                author_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('critic', 'audience')),
                verdict TEXT NOT NULL CHECK(verdict IN ('sahi', 'nahi')),
                publication TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(title_id, user_id)
            );
            """
        )
        cur = conn.execute("SELECT COUNT(*) FROM titles")
        if cur.fetchone()[0] == 0:
            _seed_database(conn)


def _seed_database(conn: sqlite3.Connection) -> None:
    critic_outlets = [
        "Film Companion", "The Hindu Cinema", "Scroll.in", "Indian Express",
        "Rediff Movies", "Mint Lounge", "Cinema Express", "Baradwaj Rangan Blog",
        "Mid-Day", "NewsMinute Culture", "Telegraph Calcutta", "Maharashtra Times",
    ]
    now = utc_now()
    for item in SEED_TITLES:
        cur = conn.execute(
            """
            INSERT INTO titles (
                slug, title, year, release_date, language, format,
                genres_json, director, cast_json, runtime, trending, is_new,
                palette_json, synopsis
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["slug"],
                item["title"],
                int(item["year"]),
                item["release_date"],
                item["language"],
                item["format"],
                json.dumps(item["genres"]),
                item["director"],
                json.dumps(item["cast"]),
                item["runtime"],
                1 if item["trending"] else 0,
                1 if item["is_new"] else 0,
                json.dumps(item["palette"]),
                item["synopsis"],
            ),
        )
        tid = cur.lastrowid
        c_author, c_verdict, c_quote = item["sample_critic"]
        conn.execute(
            "INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at) VALUES (?, NULL, ?, 'critic', ?, ?, ?, ?)",
            (tid, c_author, c_verdict, critic_outlets[0], c_quote, now),
        )
        rem_c_sahi = max(0, int(item["critic_sahi"]) - (1 if c_verdict == "sahi" else 0))
        rem_c_nahi = max(0, int(item["critic_nahi"]) - (1 if c_verdict == "nahi" else 0))
        idx = 1
        for _ in range(rem_c_sahi):
            outlet = critic_outlets[idx % len(critic_outlets)]
            conn.execute(
                "INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at) VALUES (?, NULL, ?, 'critic', 'sahi', ?, ?, ?)",
                (tid, f"{outlet} Desk", outlet, f"Sharp direction by {item['director']} and memorable performances across the ensemble.", now),
            )
            idx += 1
        for _ in range(rem_c_nahi):
            outlet = critic_outlets[idx % len(critic_outlets)]
            conn.execute(
                "INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at) VALUES (?, NULL, ?, 'critic', 'nahi', ?, ?, ?)",
                (tid, f"{outlet} Critic", outlet, "Pacing stretches thin in the second half despite ambitious staging.", now),
            )
            idx += 1

        a_author, a_verdict, a_quote = item["sample_audience"]
        conn.execute(
            "INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at) VALUES (?, NULL, ?, 'audience', ?, 'Verified Viewer', ?, ?)",
            (tid, a_author, a_verdict, a_quote, now),
        )
        rem_a_sahi = max(0, int(item["audience_sahi"]) - (1 if a_verdict == "sahi" else 0))
        rem_a_nahi = max(0, int(item["audience_nahi"]) - (1 if a_verdict == "nahi" else 0))
        for j in range(rem_a_sahi):
            conn.execute(
                "INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at) VALUES (?, NULL, ?, 'audience', 'sahi', 'Audience Member', ?, ?)",
                (tid, f"Cinephile_{j+1}", f"Paisa vasool {item['language']} gem — full Sahi from our theatre row!", now),
            )
        for j in range(rem_a_nahi):
            conn.execute(
                "INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at) VALUES (?, NULL, ?, 'audience', 'nahi', 'Audience Member', ?, ?)",
                (tid, f"Viewer_{j+1}", "Expected tighter writing given the cast; felt uneven.", now),
            )


def render_poster_svg(row: sqlite3.Row) -> str:
    pal = json.loads(row["palette_json"])
    c1, c2 = pal[0], pal[1]
    genres = json.loads(row["genres_json"])
    title = html.escape(row["title"])
    lang = html.escape(row["language"].upper())
    fmt = html.escape(row["format"].upper())
    yr = html.escape(str(row["year"]))
    director = html.escape(row["director"])
    g_str = html.escape(" • ".join(genres[:2]))
    # Split long title into up to 3 balanced lines
    words = row["title"].split()
    lines: list[str] = []
    cur = ""
    for w in words:
        if len(cur) + len(w) + 1 <= 16 or not cur:
            cur = f"{cur} {w}".strip()
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:3]
    tspans = "".join(
        f'<tspan x="32" dy="{0 if i == 0 else 40}">{html.escape(ln)}</tspan>'
        for i, ln in enumerate(lines)
    )
    y_start = 310 - 34 * (len(lines) - 1)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 520" width="360" height="520">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{c1}"/>
      <stop offset="100%" stop-color="#0B090A"/>
    </linearGradient>
    <radialGradient id="glow" cx="80%" cy="22%" r="65%">
      <stop offset="0%" stop-color="{c2}" stop-opacity="0.42"/>
      <stop offset="100%" stop-color="{c2}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="360" height="520" rx="18" fill="url(#bg)"/>
  <rect width="360" height="520" rx="18" fill="url(#glow)"/>
  <rect x="14" y="14" width="332" height="492" rx="12" fill="none" stroke="{c2}" stroke-opacity="0.35" stroke-width="1.5"/>
  <circle cx="275" cy="118" r="68" fill="none" stroke="{c2}" stroke-opacity="0.24" stroke-width="2" stroke-dasharray="6 6"/>
  <circle cx="275" cy="118" r="42" fill="{c2}" fill-opacity="0.16"/>
  <rect x="32" y="34" width="96" height="26" rx="13" fill="#000000" fill-opacity="0.45"/>
  <text x="80" y="51" text-anchor="middle" fill="{c2}" font-family="system-ui,-apple-system,sans-serif" font-size="11" font-weight="700" letter-spacing="1.4">{lang}</text>
  <text x="326" y="51" text-anchor="end" fill="#F8FAFC" fill-opacity="0.78" font-family="system-ui,-apple-system,sans-serif" font-size="11" font-weight="600" letter-spacing="1">{fmt} · {yr}</text>
  <text x="32" y="{y_start}" fill="#FFFFFF" font-family="Georgia,'Times New Roman',serif" font-size="33" font-weight="800">{tspans}</text>
  <line x1="32" y1="422" x2="128" y2="422" stroke="{c2}" stroke-width="3"/>
  <text x="32" y="448" fill="#E2E8F0" font-family="system-ui,-apple-system,sans-serif" font-size="13" font-weight="600">{g_str}</text>
  <text x="32" y="474" fill="#CBD5E1" fill-opacity="0.82" font-family="system-ui,-apple-system,sans-serif" font-size="12">Dir. {director}</text>
</svg>"""


def _serialize_title(conn: sqlite3.Connection, row: sqlite3.Row, include_reviews: bool = False, viewer_id: int | None = None) -> dict[str, Any]:
    agg = conn.execute(
        """
        SELECT role, verdict, COUNT(*) AS cnt
        FROM reviews WHERE title_id = ?
        GROUP BY role, verdict
        """,
        (row["id"],),
    ).fetchall()
    counts = {("critic", "sahi"): 0, ("critic", "nahi"): 0, ("audience", "sahi"): 0, ("audience", "nahi"): 0}
    for r in agg:
        counts[(r["role"], r["verdict"])] = int(r["cnt"])
    sc = compute_scores(
        counts[("critic", "sahi")],
        counts[("critic", "sahi")] + counts[("critic", "nahi")],
        counts[("audience", "sahi")],
        counts[("audience", "sahi")] + counts[("audience", "nahi")],
    )
    obj: dict[str, Any] = {
        "slug": row["slug"],
        "title": row["title"],
        "year": row["year"],
        "release_date": row["release_date"],
        "language": row["language"],
        "format": row["format"],
        "genres": json.loads(row["genres_json"]),
        "director": row["director"],
        "cast": json.loads(row["cast_json"]),
        "runtime": row["runtime"],
        "trending": bool(row["trending"]),
        "is_new": bool(row["is_new"]),
        "poster_url": f"/poster/{row['slug']}.svg",
        "synopsis": row["synopsis"],
        **sc,
    }
    if include_reviews:
        revs = conn.execute(
            """
            SELECT id, user_id, author_name, role, verdict, publication, body, created_at
            FROM reviews WHERE title_id = ?
            ORDER BY (user_id IS NOT NULL) DESC, id DESC
            LIMIT 40
            """,
            (row["id"],),
        ).fetchall()
        obj["critic_reviews"] = [
            {
                "id": r["id"],
                "author": r["author_name"],
                "publication": r["publication"],
                "verdict": "Sahi" if r["verdict"] == "sahi" else "Nahi",
                "body": r["body"],
                "created_at": r["created_at"],
            }
            for r in revs if r["role"] == "critic"
        ][:12]
        obj["audience_reviews"] = [
            {
                "id": r["id"],
                "author": r["author_name"],
                "verdict": "Sahi" if r["verdict"] == "sahi" else "Nahi",
                "body": r["body"],
                "created_at": r["created_at"],
                "is_mine": bool(viewer_id and r["user_id"] == viewer_id),
            }
            for r in revs if r["role"] == "audience"
        ][:20]
        my_rev = None
        if viewer_id:
            mr = conn.execute(
                "SELECT verdict, body FROM reviews WHERE title_id = ? AND user_id = ?",
                (row["id"], viewer_id),
            ).fetchone()
            if mr:
                my_rev = {"verdict": mr["verdict"], "body": mr["body"]}
        obj["my_review"] = my_rev
    return obj


def make_handler(db_path: Path):
    class SahiNahiHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _conn(self) -> sqlite3.Connection:
            c = sqlite3.connect(db_path)
            c.row_factory = sqlite3.Row
            return c

        def _current_user(self, conn: sqlite3.Connection) -> dict[str, Any] | None:
            token = ""
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
            if not token and self.headers.get("Cookie"):
                ck = SimpleCookie()
                ck.load(self.headers["Cookie"])
                if "sn_session" in ck:
                    token = ck["sn_session"].value
            if not token:
                return None
            row = conn.execute(
                """
                SELECT u.id, u.username, u.display_name
                FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            return dict(row) if row else None

        def _send_json(self, status: int, payload: Any, extra_headers: list[tuple[str, str]] | None = None) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or []):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, status: int, content_type: str, raw: bytes, cache: str = "public, max-age=300") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 32768:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/health":
                with self._conn() as conn:
                    cnt = conn.execute("SELECT COUNT(*) FROM titles").fetchone()[0]
                return self._send_json(200, {"ok": True, "service": "SahiNahi", "titles_seeded": cnt})

            if path == "/api/auth/me":
                with self._conn() as conn:
                    u = self._current_user(conn)
                return self._send_json(200, {"ok": True, "user": u})

            if path == "/api/titles":
                q = (qs.get("q", [""])[0] or "").strip().lower()
                lang = (qs.get("language", [""])[0] or "").strip()
                genre = (qs.get("genre", [""])[0] or "").strip()
                fmt = (qs.get("format", [""])[0] or "").strip()
                cert_only = (qs.get("certified", [""])[0] or "").lower() in ("1", "true", "yes")
                with self._conn() as conn:
                    rows = conn.execute("SELECT * FROM titles ORDER BY release_date DESC, id ASC").fetchall()
                    items = [_serialize_title(conn, r, include_reviews=False) for r in rows]
                all_langs = sorted({it["language"] for it in items})
                all_genres = sorted({g for it in items for g in it["genres"]})
                filtered = []
                for it in items:
                    if lang and lang.lower() != "all" and it["language"].lower() != lang.lower():
                        continue
                    if fmt and fmt.lower() != "all" and it["format"].lower() != fmt.lower():
                        continue
                    if genre and genre.lower() != "all" and not any(g.lower() == genre.lower() for g in it["genres"]):
                        continue
                    if cert_only and not it["certified_sahi"]:
                        continue
                    if q:
                        hay = " ".join([it["title"], it["director"], it["language"], " ".join(it["cast"]), " ".join(it["genres"])]).lower()
                        if q not in hay:
                            continue
                    filtered.append(it)
                return self._send_json(200, {
                    "ok": True,
                    "count": len(filtered),
                    "languages": all_langs,
                    "genres": all_genres,
                    "titles": filtered,
                })

            m_title = re.fullmatch(r"/api/titles/([a-z0-9\-]+)", path)
            if m_title:
                slug = m_title.group(1)
                with self._conn() as conn:
                    u = self._current_user(conn)
                    row = conn.execute("SELECT * FROM titles WHERE slug = ?", (slug,)).fetchone()
                    if not row:
                        return self._send_json(404, {"ok": False, "error": "Title not found"})
                    data = _serialize_title(conn, row, include_reviews=True, viewer_id=u["id"] if u else None)
                return self._send_json(200, {"ok": True, "title": data})

            m_poster = re.fullmatch(r"/poster/([a-z0-9\-]+)\.svg", path)
            if m_poster:
                slug = m_poster.group(1)
                with self._conn() as conn:
                    row = conn.execute("SELECT * FROM titles WHERE slug = ?", (slug,)).fetchone()
                    if not row:
                        return self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found", "no-store")
                    svg = render_poster_svg(row).encode("utf-8")
                return self._send_bytes(200, "image/svg+xml; charset=utf-8", svg, "public, max-age=3600")

            if path == "/" or path.startswith("/title/"):
                idx_file = STATIC_DIR / "index.html"
                return self._send_bytes(200, "text/html; charset=utf-8", idx_file.read_bytes(), "no-cache")

            return self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except Exception:
                return self._send_json(400, {"ok": False, "error": "Invalid JSON body"})

            if path == "/api/auth/register":
                username = str(body.get("username") or "").strip()
                password = str(body.get("password") or "")
                display_name = str(body.get("display_name") or username).strip()[:40]
                if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username):
                    return self._send_json(400, {"ok": False, "error": "Username must be 3–24 letters, digits, or underscores."})
                if len(password) < 6:
                    return self._send_json(400, {"ok": False, "error": "Password must be at least 6 characters."})
                pw_hash = hash_password(password)
                token = secrets.token_urlsafe(32)
                now = utc_now()
                with DB_LOCK, self._conn() as conn:
                    try:
                        cur = conn.execute(
                            "INSERT INTO users (username, display_name, password_hash, created_at) VALUES (?, ?, ?, ?)",
                            (username, display_name or username, pw_hash, now),
                        )
                        uid = cur.lastrowid
                    except sqlite3.IntegrityError:
                        return self._send_json(409, {"ok": False, "error": "Username is already taken."})
                    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, uid, now))
                cookie = f"sn_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"
                return self._send_json(
                    201,
                    {"ok": True, "token": token, "user": {"id": uid, "username": username, "display_name": display_name or username}},
                    [("Set-Cookie", cookie)],
                )

            if path == "/api/auth/login":
                username = str(body.get("username") or "").strip()
                password = str(body.get("password") or "")
                with DB_LOCK, self._conn() as conn:
                    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
                    if not row or not verify_password(password, row["password_hash"]):
                        return self._send_json(401, {"ok": False, "error": "Invalid username or password."})
                    token = secrets.token_urlsafe(32)
                    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, row["id"], utc_now()))
                cookie = f"sn_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"
                return self._send_json(
                    200,
                    {"ok": True, "token": token, "user": {"id": row["id"], "username": row["username"], "display_name": row["display_name"]}},
                    [("Set-Cookie", cookie)],
                )

            if path == "/api/auth/logout":
                auth = self.headers.get("Authorization") or ""
                token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
                if not token and self.headers.get("Cookie"):
                    ck = SimpleCookie()
                    ck.load(self.headers["Cookie"])
                    if "sn_session" in ck:
                        token = ck["sn_session"].value
                if token:
                    with DB_LOCK, self._conn() as conn:
                        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                cookie = "sn_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
                return self._send_json(200, {"ok": True}, [("Set-Cookie", cookie)])

            m_rev = re.fullmatch(r"/api/titles/([a-z0-9\-]+)/reviews", path)
            if m_rev:
                slug = m_rev.group(1)
                verdict = str(body.get("verdict") or "").strip().lower()
                text = str(body.get("body") or "").strip()
                if verdict not in ("sahi", "nahi"):
                    return self._send_json(400, {"ok": False, "error": "Choose either Sahi (Fresh) or Nahi (Rotten)."})
                if len(text) < 4 or len(text) > 500:
                    return self._send_json(400, {"ok": False, "error": "Short review must be between 4 and 500 characters."})
                with DB_LOCK, self._conn() as conn:
                    u = self._current_user(conn)
                    if not u:
                        return self._send_json(401, {"ok": False, "error": "Please sign in to submit a Sahi or Nahi rating."})
                    trow = conn.execute("SELECT * FROM titles WHERE slug = ?", (slug,)).fetchone()
                    if not trow:
                        return self._send_json(404, {"ok": False, "error": "Title not found."})
                    now = utc_now()
                    conn.execute(
                        """
                        INSERT INTO reviews (title_id, user_id, author_name, role, verdict, publication, body, created_at)
                        VALUES (?, ?, ?, 'audience', ?, 'Registered Member', ?, ?)
                        ON CONFLICT(title_id, user_id) DO UPDATE SET
                            verdict = excluded.verdict,
                            body = excluded.body,
                            created_at = excluded.created_at
                        """,
                        (trow["id"], u["id"], u["display_name"], verdict, text, now),
                    )
                    updated = _serialize_title(conn, trow, include_reviews=True, viewer_id=u["id"])
                return self._send_json(200, {"ok": True, "title": updated})

            return self._send_json(404, {"ok": False, "error": "Not found"})

    return SahiNahiHandler


def create_server(host: str, port: int, db_path: Path = DEFAULT_DB) -> ThreadingHTTPServer:
    init_db(db_path)
    return ThreadingHTTPServer((host, port), make_handler(db_path))


def main() -> int:
    ap = argparse.ArgumentParser(description="SahiNahi Web Server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8096)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()
    srv = create_server(args.host, args.port, Path(args.db))
    print(f"SahiNahi listening on http://{args.host}:{args.port} (db={args.db})", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
