"""Backend: YouTube Music (ytmusicapi) + audio en streaming (yt-dlp)."""
import os, re, time, requests
from flask import Flask, Response, jsonify, request, send_from_directory
from ytmusicapi import YTMusic
try:
    import yt_dlp
except ImportError:
    yt_dlp = None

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

# ---------- Rutas ----------
@app.get("/")
def index(): return send_from_directory(WEB, "index.html")

@app.get("/api/search")
def search():
    q = request.args.get("q", "").strip()
    if not q: return jsonify(songs=[], artists=[])
    try:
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
                       description=(a.get("description") or "")[:600],
                       songs=songs, releases=releases)
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/album")
def album():
    try:
        a = yt.get_album(request.args["id"])
        cover = img(a.get("thumbnails"))
        tracks = [song(t, cover) | {"cover": cover} for t in a.get("tracks", []) if t.get("videoId")]
        art = (a.get("artists") or [{}])[0]
        return jsonify(title=a["title"], type=a.get("type", "Album"), year=a.get("year", ""),
                       artist=art.get("name", ""), artistId=art.get("id"),
                       description=(a.get("description") or "")[:600],
                       sub=f'{a.get("year","")} · {len(tracks)} canciones',
                       cover=img(a.get("thumbnails"), 800), tracks=tracks)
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

_au = {}
def audio_url(vid):
    c = _au.get(vid)
    if c and time.time() < c[1]: return c[0]
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "bestaudio[ext=m4a]/bestaudio"}
    with yt_dlp.YoutubeDL(opts) as y:
        u = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)["url"]
    _au[vid] = (u, time.time() + 5 * 3600)
    return u

_nc = {"t": 0, "v": None}
@app.get("/api/new")
def new_releases():
    if _nc["v"] and time.time() - _nc["t"] < 600: return jsonify(sections=_nc["v"])
    out = []
    try:
        for title, q in [("Álbumes nuevos", "new album 2026"), ("Sencillos y EP recientes", "new single 2026")]:
            items = [{"kind": "album", "id": a["browseId"], "title": a["title"], "cover": img(a.get("thumbnails"), 400),
                      "sub": ", ".join(x["name"] for x in a.get("artists") or [])}
                     for a in yt.search(q, filter="albums", limit=15) if a.get("browseId")]
            if items: out.append({"title": title, "items": items})
    except Exception as e:
        if not out: return jsonify(error=str(e)), 500
    try:
        ch = yt.get_charts("ZZ")
        songs = [card("song", x) for x in (ch.get("songs") or {}).get("items", []) if x.get("videoId")][:20]
        if songs: out.append({"title": "Éxitos del momento", "items": songs})
        arts = [card("artist", x) for x in (ch.get("artists") or {}).get("items", []) if str(x.get("browseId", "")).startswith("UC")][:15]
        if arts: out.append({"title": "Artistas en tendencia", "items": arts})
    except Exception:
        pass
    _nc.update(t=time.time(), v=out)
    return jsonify(sections=out)

@app.get("/api/radio")
def radio():
    try:
        r = yt.get_watch_playlist(videoId=request.args["id"], radio=True, limit=50)
        tracks = [{"id": t["videoId"], "title": t.get("title", ""), "artist": ", ".join(a["name"] for a in t.get("artists") or []),
                   "album": (t.get("album") or {}).get("name", ""), "cover": img(t.get("thumbnail") or t.get("thumbnails")),
                   "duration": t.get("length", "")} for t in r.get("tracks", []) if t.get("videoId")]
        return jsonify(tracks=tracks)
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/audio")
def audio():
    """Audio por el servidor (con Range): permite seguir sonando con la pantalla bloqueada."""
    vid = request.args.get("id", "")
    if not yt_dlp or not re.fullmatch(r"[\w-]{11}", vid): return "no disponible", 400
    try:
        r = requests.get(audio_url(vid), headers={"Range": request.headers.get("Range", "bytes=0-")}, stream=True, timeout=15)
        if r.status_code >= 400:
            _au.pop(vid, None); return "origen no disponible", 502
    except Exception as e:
        _au.pop(vid, None); return str(e), 502
    h = {k: r.headers[k] for k in ("Content-Type", "Content-Length", "Content-Range") if k in r.headers}
    h["Accept-Ranges"] = "bytes"
    return Response(r.iter_content(65536), status=r.status_code, headers=h)

@app.get("/manifest.json")
def manifest():
    return jsonify(name="Música", short_name="Música", start_url="/", display="standalone",
                   background_color="#262626", theme_color="#262626",
                   icons=[{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}])

@app.get("/icon.png")
def icon(): return send_from_directory(WEB, "icon.png")

@app.get("/healthz")
def healthz(): return "ok"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
