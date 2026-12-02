"""Backend: YouTube Music (ytmusicapi) + Spotify (metadata) -> reproduce vía YouTube."""
import os, time, requests
from flask import Flask, jsonify, request, send_from_directory
from ytmusicapi import YTMusic

BASE = os.path.dirname(os.path.abspath(__file__))
# Funciona con index.html en la raíz o dentro de static/
WEB = BASE if os.path.exists(os.path.join(BASE, "index.html")) else os.path.join(BASE, "static")
app = Flask(__name__, static_folder=None)
yt = YTMusic()  # sin autenticación: búsqueda, artistas y álbumes públicos

def img(thumbs, size=544):
    """Mejor miniatura, reescalada si es de googleusercontent."""
    if not thumbs: return ""
    u = thumbs[-1]["url"]
    if "=w" in u: u = u.split("=w")[0] + f"=w{size}-h{size}-l90-rj"
    return u

def song(t, fallback_art=""):
    return {"id": t.get("videoId"), "title": t.get("title", ""),
            "artist": ", ".join(a["name"] for a in t.get("artists") or []),
            "album": (t.get("album") or {}).get("name", ""),
            "cover": img(t.get("thumbnails")) or fallback_art,
            "duration": t.get("duration", "")}

# ---------- Spotify (client credentials) ----------
_tok = {"v": None, "exp": 0}
def spotify_token():
    cid, sec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
    if not cid or not sec: return None
    if _tok["v"] and time.time() < _tok["exp"] - 30: return _tok["v"]
    r = requests.post("https://accounts.spotify.com/api/token",
                      data={"grant_type": "client_credentials"}, auth=(cid, sec), timeout=10)
    r.raise_for_status(); d = r.json()
    _tok.update(v=d["access_token"], exp=time.time() + d["expires_in"])
    return _tok["v"]

def spotify_search(q):
    tok = spotify_token()
    if not tok: return None
    r = requests.get("https://api.spotify.com/v1/search", timeout=10,
                     headers={"Authorization": f"Bearer {tok}"},
                     params={"q": q, "type": "track", "limit": 20})
    r.raise_for_status()
    return [{"id": None, "title": t["name"],
             "artist": ", ".join(a["name"] for a in t["artists"]),
             "album": t["album"]["name"],
             "cover": (t["album"]["images"] or [{}])[0].get("url", ""),
             "duration": "", "spotify": True} for t in r.json()["tracks"]["items"]]

# ---------- Rutas ----------
@app.get("/")
def index(): return send_from_directory(WEB, "index.html")

@app.get("/api/search")
def search():
    q, source = request.args.get("q", "").strip(), request.args.get("source", "ytm")
    if not q: return jsonify(songs=[], artists=[])
    try:
        if source == "spotify":
            songs = spotify_search(q)
            if songs is None:
                return jsonify(error="Falta SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET"), 400
            return jsonify(songs=songs, artists=[])
        songs = [song(s) for s in yt.search(q, filter="songs", limit=20) if s.get("videoId")]
        artists = [{"id": a["browseId"], "name": a["artist"], "cover": img(a.get("thumbnails"), 200)}
                   for a in yt.search(q, filter="artists", limit=5)]
        return jsonify(songs=songs, artists=artists)
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/artist")
def artist():
    """?id=browseId  o  ?q=nombre"""
    try:
        bid = request.args.get("id")
        if not bid:
            res = yt.search(request.args.get("q", ""), filter="artists", limit=1)
            if not res: return jsonify(error="Artista no encontrado"), 404
            bid = res[0]["browseId"]
        a = yt.get_artist(bid)
        cover = img(a.get("thumbnails"), 1200)
        songs = [song(s, cover) for s in (a.get("songs") or {}).get("results", []) if s.get("videoId")]
        releases = []
        for k in ("albums", "singles"):
            for r in (a.get(k) or {}).get("results", []):
                releases.append({"id": r.get("browseId"), "title": r["title"],
                                 "year": r.get("year", ""), "type": r.get("type", "Álbum"),
                                 "cover": img(r.get("thumbnails"))})
        releases.sort(key=lambda r: r["year"], reverse=True)
        return jsonify(id=bid, name=a["name"], cover=cover, subs=a.get("subscribers", ""),
                       description=(a.get("description") or "")[:240],
                       songs=songs, releases=releases)
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/album")
def album():
    try:
        a = yt.get_album(request.args["id"])
        cover = img(a.get("thumbnails"))
        tracks = [song(t, cover) | {"cover": cover} for t in a.get("tracks", []) if t.get("videoId")]
        return jsonify(title=a["title"], sub=f'{a.get("year","")} · {len(tracks)} canciones', cover=img(a.get("thumbnails"), 800), tracks=tracks,
                       count=a.get("trackCount", len(tracks)))
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/resolve")
def resolve():
    """Convierte una pista de Spotify en un videoId de YouTube Music."""
    try:
        r = yt.search(f'{request.args.get("title","")} {request.args.get("artist","")}', filter="songs", limit=1)
        if not r: return jsonify(error="No encontrada en YouTube Music"), 404
        return jsonify(id=r[0]["videoId"])
    except Exception as e:
        return jsonify(error=str(e)), 500

_hc = {"t": 0, "v": None}
def card(kind, c):
    cover = img(c.get("thumbnails"), 400)
    if kind == "song": return {"kind": "song", **song(c), "sub": ", ".join(a["name"] for a in c.get("artists") or [])}
    if kind == "artist": return {"kind": kind, "id": c["browseId"], "title": c.get("title", ""), "cover": cover, "sub": c.get("subscribers", "Artista")}
    if kind == "album": return {"kind": kind, "id": c["browseId"], "title": c.get("title", ""), "cover": cover, "sub": ", ".join(a["name"] for a in c.get("artists") or []) or "Álbum"}
    return {"kind": "playlist", "id": c["playlistId"], "title": c.get("title", ""), "cover": cover, "sub": (c.get("description") or "Lista")[:40]}

@app.get("/api/home")
def home():
    """Portada: secciones de YouTube Music (con respaldo de búsquedas)."""
    if _hc["v"] and time.time() - _hc["t"] < 600: return jsonify(sections=_hc["v"])
    out = []
    try:
        for sh in yt.get_home(limit=6):
            items = []
            for c in sh.get("contents") or []:
                if not c: continue
                bid = c.get("browseId") or ""
                if c.get("videoId"): items.append(card("song", c))
                elif bid.startswith("UC"): items.append(card("artist", c))
                elif bid: items.append(card("album", c))
                elif c.get("playlistId"): items.append(card("playlist", c))
            if items: out.append({"title": sh.get("title", ""), "items": items})
    except Exception:
        pass
    if not out:
        try:
            for title, q in [("Éxitos del momento", "top hits 2026"), ("Pop latino", "pop latino"), ("Rock esencial", "rock classics")]:
                out.append({"title": title, "items": [card("song", s) for s in yt.search(q, filter="songs", limit=12) if s.get("videoId")]})
        except Exception as e:
            return jsonify(error=str(e)), 500
    _hc.update(t=time.time(), v=out)
    return jsonify(sections=out)

@app.get("/api/playlist")
def playlist():
    try:
        p = yt.get_playlist(request.args["id"], limit=60)
        cover = img(p.get("thumbnails"), 800)
        tracks = [song(t, cover) for t in p.get("tracks", []) if t.get("videoId")]
        return jsonify(title=p["title"], sub=f"{len(tracks)} canciones", cover=cover, tracks=tracks)
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/healthz")
def healthz(): return "ok"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
