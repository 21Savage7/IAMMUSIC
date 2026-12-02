"""Pulse – servidor local. Usa ytmusicapi (incluida en esta carpeta) para
buscar y navegar YouTube Music; el audio lo reproduce el reproductor oficial de YouTube en el navegador."""
import os, re, struct, sys, time, zlib
from functools import lru_cache
from flask import Flask, Response, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

pass
from ytmusicapi import YTMusic  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)
_yt = None
_cache = {}


def ytm():
    global _yt
    if _yt is None:
        _yt = YTMusic(language=os.environ.get("YTM_LANG", "es"), location=os.environ.get("YTM_LOC", ""))
    return _yt


def cached(key, ttl, fn):
    v = _cache.get(key)
    if v and time.time() - v[0] < ttl:
        return v[1]
    r = fn()
    _cache[key] = (time.time(), r)
    return r


def img(x, size=544):
    ts = (x.get("thumbnails") or x.get("thumbnail") or []) if isinstance(x, dict) else []
    if not ts:
        return ""
    u = ts[-1].get("url", "")
    if "googleusercontent" in u or "ggpht" in u:
        u = re.sub(r"=w\d+-h\d+.*$", f"=w{size}-h{size}-l90-rj", u)
    return u


def names(x):
    a = x.get("artists")
    if isinstance(a, list):
        return ", ".join(i.get("name", "") for i in a if isinstance(i, dict) and i.get("name"))
    for k in ("artists", "artist", "author"):
        if isinstance(x.get(k), str):
            return x[k]
    return ""


def track(x, fallback=""):
    vid = x.get("videoId")
    if not vid:
        return None
    return {"id": vid, "t": x.get("title") or "", "a": names(x), "img": img(x) or fallback,
            "d": x.get("duration") or x.get("length") or ""}


def card(x):
    if not isinstance(x, dict):
        return None
    if x.get("videoId"):
        t = track(x)
        return {"k": "t", **t} if t else None
    title = x.get("title") or x.get("artist") or x.get("name") or ""
    desc = x.get("description") if isinstance(x.get("description"), str) else ""
    sub = names(x) or desc or x.get("type") or ""
    b = x.get("browseId") or ""
    if b.startswith("MPRE"):
        return {"k": "a", "id": b, "t": title, "a": sub, "img": img(x)}
    if b.startswith("UC"):
        return {"k": "r", "id": b, "t": title, "a": x.get("subscribers") or "", "img": img(x)}
    pid = x.get("playlistId") or (b[2:] if b.startswith("VL") else "")
    if pid:
        return {"k": "p", "id": pid, "t": title, "a": sub, "img": img(x)}
    return None


def tracks_of(lst, fallback=""):
    return [t for t in (track(x, fallback) for x in (lst or [])) if t]


@app.errorhandler(Exception)
def on_error(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    app.logger.exception(e)
    return jsonify(error=str(e)[:240] or e.__class__.__name__), 500


@lru_cache(maxsize=None)
def icon_png(n):
    """Icono PNG degradado con triángulo de play, generado sin dependencias."""
    rows = []
    c, r = n / 2, n * 0.26
    x0, x1 = c - r * 0.55, c + r * 1.05
    for y in range(n):
        row = bytearray([0])
        for x in range(n):
            if x0 <= x <= x1 and abs(y - c) <= r * (x1 - x) / (x1 - x0):
                row += b"\xff\xff\xff"
            else:
                t = (x + y) / (2 * n)
                row += bytes((int(255 * (1 - t) + 106 * t), int(45 * (1 - t) + 61 * t), int(85 * (1 - t) + 240 * t)))
        rows.append(bytes(row))
    def chunk(tag, data):
        b = tag + data
        return struct.pack(">I", len(data)) + b + struct.pack(">I", zlib.crc32(b) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


@app.route("/icon-<int:n>.png")
def icon(n):
    return Response(icon_png(n if n in (192, 512) else 192), mimetype="image/png")


@app.route("/apple-touch-icon.png")
def apple_icon():
    return Response(icon_png(180), mimetype="image/png")


@app.route("/")
def index():
    return send_file(os.path.join(HERE, "index.html"))


@app.route("/manifest.webmanifest")
def manifest():
    return send_file(os.path.join(HERE, "manifest.webmanifest"), mimetype="application/manifest+json")


@app.route("/sw.js")
def sw():
    return send_file(os.path.join(HERE, "sw.js"), mimetype="text/javascript")


def build_home():
    shelves = []
    try:
        ex = ytm().get_explore()
        nr = [c for c in map(card, ex.get("new_releases") or []) if c]
        if nr:
            shelves.append({"title": "Novedades", "items": nr})
        for key, title in (("trending", "Tendencias"), ("top_songs", "Más escuchadas")):
            v = ex.get(key)
            items = (v.get("items") if isinstance(v, dict) else v) or []
            cs = [c for c in map(card, items) if c]
            if cs:
                shelves.append({"title": title, "items": cs})
    except Exception as e:
        app.logger.warning("explore: %s", e)
    try:
        for s in ytm().get_home(limit=6):
            cs = [c for c in map(card, s.get("contents") or []) if c]
            if cs:
                shelves.append({"title": s.get("title") or "", "items": cs})
    except Exception as e:
        app.logger.warning("home: %s", e)
    if not shelves:
        raise RuntimeError("YouTube Music no respondió. Revisa tu conexión a internet.")
    return shelves


@app.route("/api/home")
def home():
    return jsonify(shelves=cached("home", 600, build_home))


@app.route("/api/moods")
def moods():
    def build():
        out = []
        for sec, items in ytm().get_mood_categories().items():
            out += [{"t": i["title"], "p": i["params"], "s": sec} for i in items]
        return out
    return jsonify(items=cached("moods", 3600, build))


@app.route("/api/mood")
def mood():
    p = request.args.get("p", "")
    return jsonify(cards=[c for c in map(card, ytm().get_mood_playlists(p)) if c])


@app.route("/api/search")
def search():
    q, f = request.args.get("q", "").strip(), request.args.get("f", "songs")
    if f not in ("songs", "albums", "playlists", "artists"):
        f = "songs"
    if not q:
        return jsonify(items=[])
    res = ytm().search(q, filter=f, limit=25)
    items = tracks_of(res) if f == "songs" else [c for c in map(card, res) if c]
    return jsonify(items=items)


@app.route("/api/songs")
def songs():
    q = request.args.get("q", "").strip()
    return jsonify(t=q, a="Canciones", tracks=tracks_of(ytm().search(q, filter="songs", limit=25)) if q else [])


@app.route("/api/radio")
def radio():
    w = ytm().get_watch_playlist(videoId=request.args.get("id", ""), radio=True, limit=30)
    return jsonify(tracks=tracks_of(w.get("tracks")))


@app.route("/api/playlist")
def playlist():
    pid = request.args.get("id", "")
    if pid.startswith("RD"):  # mixes y radios: se leen como lista de reproducción de "watch"
        w = ytm().get_watch_playlist(playlistId=pid, limit=50)
        return jsonify(t="Mix", a="YouTube Music", img="", tracks=tracks_of(w.get("tracks")))
    p = ytm().get_playlist(pid, limit=100)
    au = p.get("author")
    au = au.get("name") if isinstance(au, dict) else (au or "")
    return jsonify(t=p.get("title") or "Playlist", a=au, img=img(p), tracks=tracks_of(p.get("tracks"), img(p)))


@app.route("/api/album")
def album():
    a = ytm().get_album(request.args.get("id", ""))
    return jsonify(t=a.get("title") or "Álbum", a=names(a), img=img(a), tracks=tracks_of(a.get("tracks"), img(a)))


@app.route("/api/artist")
def artist():
    a = ytm().get_artist(request.args.get("id", ""))
    tr = tracks_of((a.get("songs") or {}).get("results"), img(a))
    if not tr and a.get("name"):
        tr = tracks_of(ytm().search(a["name"], filter="songs", limit=20))
    return jsonify(t=a.get("name") or "Artista", a=a.get("subscribers") or "Artista", img=img(a), tracks=tr)


@app.route("/api/song")
def song():
    d = (ytm().get_song(request.args.get("id", "")) or {}).get("videoDetails", {})
    return jsonify(t=d.get("title") or "", a=d.get("author") or "")


@app.route("/api/lyrics")
def lyrics():
    w = ytm().get_watch_playlist(videoId=request.args.get("id", ""), limit=1)
    bid = w.get("lyrics")
    l = ytm().get_lyrics(bid) if bid else None
    return jsonify(lyrics=(l or {}).get("lyrics"), source=(l or {}).get("source"))


if __name__ == "__main__":
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))
    print(f"\n  Pulse listo → http://localhost:{port}\n")
    app.run(host=host, port=port, threaded=True)
