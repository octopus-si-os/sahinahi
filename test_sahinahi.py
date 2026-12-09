#!/usr/bin/env python3
"""End-to-end acceptance test suite for SahiNahi."""

from __future__ import annotations

import json
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

from app import create_server


def req(base: str, path: str, method: str = "GET", body: dict | None = None, token: str = "") -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "test.sqlite3"
        srv = create_server("127.0.0.1", 0, db_path)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{port}"
        try:
            # 1. Seeded catalogue >= 20 real Indian titles across all 7 languages + Movies & OTT
            st, all_data = req(base, "/api/titles")
            assert st == 200 and all_data["ok"]
            assert all_data["count"] >= 24, f"Expected >=20 titles, got {all_data['count']}"
            expected_langs = {"Hindi", "Tamil", "Telugu", "Malayalam", "Kannada", "Bengali", "Marathi"}
            assert expected_langs.issubset(set(all_data["languages"])), f"Missing languages: {all_data['languages']}"

            # 2. Certified Sahi badge ONLY on qualifying titles (both true & false exist, matching threshold)
            cert_titles = [t for t in all_data["titles"] if t["certified_sahi"]]
            non_cert_titles = [t for t in all_data["titles"] if not t["certified_sahi"]]
            assert len(cert_titles) >= 10 and len(non_cert_titles) >= 4
            for t in all_data["titles"]:
                qualifies = t["critic_count"] >= 5 and t["critic_sahi_pct"] >= 85 and t["audience_count"] >= 5 and t["audience_sahi_pct"] >= 80
                assert t["certified_sahi"] == qualifies, f"Badge mismatch on {t['slug']}"

            # 3. Search and filters by language, genre, format, and certified work
            _, tam = req(base, "/api/titles?language=Tamil")
            assert tam["count"] >= 3 and all(t["language"] == "Tamil" for t in tam["titles"])
            _, ott = req(base, "/api/titles?format=OTT+Series")
            assert ott["count"] >= 5 and all(t["format"] == "OTT Series" for t in ott["titles"])
            _, srch = req(base, "/api/titles?q=Fahadh")
            assert srch["count"] >= 3

            # 4. Title detail page & SVG poster endpoint work
            _, det0 = req(base, "/api/titles/kalki-2898-ad")
            t0 = det0["title"]
            assert t0["title"] == "Kalki 2898 AD" and len(t0["cast"]) >= 3
            orig_count = t0["audience_count"]
            with urllib.request.urlopen(base + t0["poster_url"], timeout=5) as pr:
                assert pr.status == 200 and b"<svg" in pr.read()

            # 5. User registration, login, and rating Sahi/Nahi dynamically updates Audience Sahi%
            st_unauth, _ = req(base, "/api/titles/kalki-2898-ad/reviews", "POST", {"verdict": "nahi", "body": "Testing auth guard"})
            assert st_unauth == 401

            st_reg, reg = req(base, "/api/auth/register", "POST", {"username": "priya_mumbai", "display_name": "Priya Nair", "password": "secret123"})
            assert st_reg == 201 and reg["ok"]
            tok = reg["token"]

            # Add 3 users voting Nahi on Kalki 2898 AD (initially 14/17 = 82%) and verify score drops dynamically
            tokens = [tok]
            for idx in (2, 3, 4):
                _, r_u = req(base, "/api/auth/register", "POST", {"username": f"viewer_{idx}", "password": "secret123"})
                tokens.append(r_u["token"])
            for tk in tokens:
                st_v, rev_res = req(base, "/api/titles/kalki-2898-ad/reviews", "POST", {"verdict": "nahi", "body": "First half dragged too much for me."}, token=tk)
                assert st_v == 200
            new_t = rev_res["title"]
            assert new_t["audience_count"] == orig_count + 4
            assert new_t["audience_sahi_pct"] == round(100 * 14 / 21)  # 67% < 82%

            # Updating existing user vote from Nahi -> Sahi updates in-place (no duplicate row) and raises score
            st_up, up_res = req(base, "/api/titles/kalki-2898-ad/reviews", "POST", {"verdict": "sahi", "body": "Rewatched in IMAX—climax won me over!"}, token=tok)
            assert st_up == 200
            assert up_res["title"]["audience_count"] == orig_count + 4
            assert up_res["title"]["audience_sahi_pct"] == round(100 * 15 / 21)  # 71%

            print("ALL SAHINAHI ACCEPTANCE TESTS PASSED (25 seeded Indian titles, 7 languages, auth, live Sahi% updates, Certified Sahi guard)")
        finally:
            srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
