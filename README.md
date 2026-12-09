# SahiNahi — Indian Cinema & OTT Review Aggregator

**Live Deployment:** [https://sahinahi.octopus-si.top](https://sahinahi.octopus-si.top)

**SahiNahi** (*Sahi* = Fresh / Positive, *Nahi* = Rotten / Negative) is a responsive web application aggregating critic and audience reviews across Indian movies and OTT series spanning **Hindi (Bollywood), Tamil, Telugu, Malayalam, Kannada, Bengali, and Marathi**.

## Features

- **25 Real Seeded Indian Movies & OTT Originals** across all 7 languages (*12th Fail*, *Laapataa Ladies*, *Maharaja*, *Manjummel Boys*, *Aavesham*, *Kalki 2898 AD*, *Panchayat*, *The Family Man*, *Sacred Games*, *Kohrra*, *Tumbbad*, *Vikram*, *Super Deluxe*, *Suzhal: The Vortex*, *RRR*, *C/o Kancharapalem*, *Kumbalangi Nights*, *Kantara*, *Garuda Gamana Vrishabha Vahana*, *Pather Panchali*, *Feluda Pherot*, *Sairat*, *Court*, *Bade Miyan Chote Miyan*, *Indian 2*).
- **Dual Sahi% Meters:** Every review is marked **Sahi** or **Nahi**; each title dynamically computes **Critic Sahi%** and **Audience Sahi%** from SQLite review rows.
- **Conditional `★ Certified Sahi` Badge:** Awarded strictly when a title achieves **Critic Sahi% >= 85%** (with >= 5 critic reviews) **AND Audience Sahi% >= 80%** (with >= 5 audience ratings).
- **Trending, New Releases, Search & Multi-Facet Filters:** Filter instantaneously by language, genre, format (`Movie` / `OTT Series`), `Certified Sahi`, or free-text search across title, cast, and director.
- **User Accounts & Live Audience Rating Updates:** PBKDF2-salted user registration/sign-in (`POST /api/auth/register`, `POST /api/auth/login`) allowing members to rate any title **Sahi** or **Nahi** with a short review (`POST /api/titles/<slug>/reviews`), immediately updating the persisted **Audience Sahi%**.
- **Responsive Mobile & Desktop UI** with custom dynamically rendered SVG theatrical posters (`/poster/<slug>.svg`).

## Run Locally (Zero External Dependencies — Python 3.10+ Stdlib & SQLite)

```bash
python3 test_sahinahi.py   # Run end-to-end acceptance test suite
python3 app.py --port 8096 # Start server on http://127.0.0.1:8096
```
