"""Backend: YouTube Music (ytmusicapi) + audio en streaming (yt-dlp)."""
import os, re, json, time, threading, requests
from urllib.parse import urlparse
import tempfile, shutil
from urllib.parse import unquote, parse_qs
from flask import Flask, Response, jsonify, request, send_from_directory, send_file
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

def D(o): return o if isinstance(o, dict) else {}
def L(o): return o if isinstance(o, list) else []
def rlist(o): return L(o) if isinstance(o, list) else L(D(o).get("results") or D(o).get("items"))
def artist_list(arts):
    out = []
    for a in L(arts):
        if isinstance(a, str) and a: out.append({"name": a, "id": None})
        elif isinstance(a, dict) and a.get("name"): out.append({"name": a["name"], "id": a.get("id") or a.get("browseId")})
    return out
def names(arts): return ", ".join(a["name"] for a in artist_list(arts))
def albname(al): return al if isinstance(al, str) else D(al).get("name", "")

_cache = {}
def cached(key, ttl, fn):
    c = _cache.get(key)
    if c and time.time() - c[0] < ttl: return c[1]
    v = fn(); _cache[key] = (time.time(), v)
    if len(_cache) > 400: _cache.pop(next(iter(_cache)))
    return v

def ysearch(q, flt, limit):
    """Búsqueda tolerante: si el filtro falla, busca sin filtro y filtra a mano."""
    try: return L(yt.search(q, filter=flt, limit=limit))
    except Exception:
        rt = {"songs": "song", "artists": "artist", "albums": "album"}[flt]
        try: return [r for r in L(yt.search(q, limit=limit)) if D(r).get("resultType") == rt]
        except Exception: return []

def img(thumbs, size=544):
    """Elige la miniatura más grande y la pide a la resolución indicada."""
    if isinstance(thumbs, dict): thumbs = [thumbs]
    th = [t for t in L(thumbs) if isinstance(t, dict) and t.get("url")]
    if not th: return ""
    best = max(reversed(th), key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
    u = best["url"]
    if re.search(r"=[ws]\d+", u) and any(d in u for d in ("googleusercontent.com", "ggpht.com")):
        u = re.sub(r"=[ws]\d+[^/]*$", f"=w{size}-h{size}-l90-rj", u)
    return u

def song(t, fallback_art="", fb_artist=""):
    t = D(t)
    ars = artist_list(t.get("artists")) or ([{"name": fb_artist, "id": None}] if fb_artist else [])
    return {"id": t.get("videoId"), "title": t.get("title", ""),
            "artist": ", ".join(a["name"] for a in ars), "artists": ars,
            "album": albname(t.get("album")), "albumId": D(t.get("album")).get("id") if isinstance(t.get("album"), dict) else None,
            "cover": img(t.get("thumbnails") or t.get("thumbnail")) or fallback_art,
            "duration": t.get("duration") or t.get("length") or "", "sec": t.get("duration_seconds") or 0}

# ---------- Rutas ----------
@app.get("/")
def index(): return send_from_directory(WEB, "index.html")

@app.get("/api/search")
def search():
    q = request.args.get("q", "").strip()
    if not q: return jsonify(songs=[], artists=[], albums=[])
    def go():
        songs, artists, albums = [], [], []
        for s in ysearch(q, "songs", 20):
            try:
                x = song(s)
                if x["id"]: songs.append(x)
            except Exception: pass
        for a in ysearch(q, "artists", 6):
            a = D(a)
            if a.get("browseId"): artists.append({"id": a["browseId"], "name": a.get("artist") or a.get("title", ""), "cover": img(a.get("thumbnails"), 300)})
        for a in ysearch(q, "albums", 8):
            a = D(a)
            if a.get("browseId"): albums.append({"id": a["browseId"], "title": a.get("title", ""), "cover": img(a.get("thumbnails"), 400), "sub": names(a.get("artists")) or "Álbum"})
        return {"songs": songs, "artists": artists, "albums": albums}
    try: return jsonify(cached("s:" + q.lower(), 300, go))
    except Exception as e: return jsonify(error=str(e)), 500

def build_artist(bid):
    a = D(yt.get_artist(bid)); name = a.get("name", "")
    cover = img(a.get("thumbnails"), 1200); small = img(a.get("thumbnails"), 544)
    songs = [x for x in (song(s, small, name) for s in rlist(a.get("songs"))) if x["id"]]
    releases = []
    for k in ("albums", "singles"):
        for r in rlist(a.get(k)):
            r = D(r)
            if r.get("browseId"):
                releases.append({"id": r["browseId"], "title": r.get("title", ""), "year": str(r.get("year") or ""),
                                 "type": r.get("type") or ("Sencillo" if k == "singles" else "Álbum"), "cover": img(r.get("thumbnails"))})
    releases.sort(key=lambda r: r["year"], reverse=True)
    related = [{"id": r.get("browseId"), "title": r.get("title", ""), "cover": img(r.get("thumbnails"), 300), "sub": r.get("subscribers", "Artista")}
               for r in map(D, rlist(a.get("related"))) if r.get("browseId")]
    return dict(id=bid, name=name, cover=cover, subs=a.get("subscribers") or "",
                description=(a.get("description") or "")[:600], songs=songs, releases=releases, related=related)

@app.get("/api/artist")
def artist():
    """?id=browseId  o  ?q=nombre"""
    try:
        bid = request.args.get("id")
        if not bid:
            res = ysearch(request.args.get("q", ""), "artists", 1)
            if not res: return jsonify(error="Artista no encontrado"), 404
            bid = res[0]["browseId"]
        return jsonify(cached("ar:" + bid, 600, lambda: build_artist(bid)))
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/artistimg")
def artistimg():
    """Foto de perfil del artista (?id=browseId o ?q=nombre)."""
    bid, q = request.args.get("id", ""), request.args.get("q", "").strip()
    def go():
        b = bid
        if not b:
            res = ysearch(q, "artists", 1)
            if not res: return {"cover": ""}
            return {"cover": img(D(res[0]).get("thumbnails"), 200)}
        return {"cover": img(D(yt.get_artist(b)).get("thumbnails"), 200)}
    try: return jsonify(cached("ai:" + (bid or q.lower()), 86400, go))
    except Exception: return jsonify(cover="")

def build_album(bid):
    a = D(yt.get_album(bid))
    if not a.get("title"): raise ValueError("Álbum no disponible")
    cover = img(a.get("thumbnails"), 1200); small = img(a.get("thumbnails"), 544)
    ars = artist_list(a.get("artists")); art = ars[0] if ars else {"name": "", "id": None}
    raw = L(a.get("tracks"))
    if not raw and a.get("audioPlaylistId"):
        try: raw = L(D(yt.get_playlist(a["audioPlaylistId"], limit=100)).get("tracks"))
        except Exception: pass
    tracks = []
    for t in raw:
        x = song(t, small, art["name"])
        if x["id"]:
            x["cover"] = small; x["albumId"] = bid; x["album"] = x["album"] or a["title"]; tracks.append(x)
    return dict(title=a["title"], type=a.get("type") or "Album", year=str(a.get("year") or ""),
                artist=art["name"], artistId=art["id"], description=(a.get("description") or "")[:600],
                sub=" · ".join(p for p in (str(a.get("year") or ""), f"{len(tracks)} canciones", a.get("duration") or "") if p),
                cover=cover, tracks=tracks)

@app.get("/api/album")
def album():
    try:
        bid = request.args["id"]
        return jsonify(cached("al:" + bid, 900, lambda: build_album(bid)))
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/suggest")
def suggest():
    q = request.args.get("q", "").strip()
    if not q: return jsonify(items=[])
    try: return jsonify(items=cached("sg:" + q.lower(), 600, lambda: [x for x in L(yt.get_search_suggestions(q)) if isinstance(x, str)][:8]))
    except Exception: return jsonify(items=[])

UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"}

def find_key(o, key):
    if isinstance(o, dict):
        if key in o: return o[key]
        for v in o.values():
            r = find_key(v, key)
            if r is not None: return r
    elif isinstance(o, list):
        for v in o:
            r = find_key(v, key)
            if r is not None: return r

def sp_cover(ent):
    for k in ("coverArt", "visualIdentity"):
        src = D(ent.get(k)).get("sources") or D(ent.get(k)).get("image")
        if L(src) and D(src[-1]).get("url"): return src[-1]["url"]
    return ""

def imp_spotify_api(kind, pid):
    cid, sec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
    if not cid or not sec: return None
    tok = requests.post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"}, auth=(cid, sec), timeout=10).json()["access_token"]
    H = {"Authorization": "Bearer " + tok}
    meta = requests.get(f"https://api.spotify.com/v1/{kind}s/{pid}", headers=H, params={"fields": "name,images"} if kind == "playlist" else None, timeout=12).json()
    tracks, off = [], 0
    while off < 1000:
        if kind == "playlist":
            r = requests.get(f"https://api.spotify.com/v1/playlists/{pid}/tracks", headers=H, params={"limit": 100, "offset": off, "fields": "items(track(name,artists(name))),next"}, timeout=15).json()
            its = [D(i).get("track") for i in L(r.get("items"))]
        else:
            r = requests.get(f"https://api.spotify.com/v1/albums/{pid}/tracks", headers=H, params={"limit": 50, "offset": off}, timeout=15).json(); its = L(r.get("items"))
        tracks += [{"title": t["name"], "artist": ", ".join(x.get("name", "") for x in L(t.get("artists")))} for t in its if isinstance(t, dict) and t.get("name")]
        off += 100 if kind == "playlist" else 50
        if not r.get("next"): break
    if not tracks: return None
    ims = L(meta.get("images"))
    return {"name": meta.get("name") or "Playlist de Spotify", "cover": D(ims[0]).get("url", "") if ims else "", "tracks": tracks[:1000]}

def imp_spotify(url):
    m = re.search(r"/(playlist|album)/(\w+)", url)
    if not m: raise ValueError("Enlace de Spotify no válido")
    try:
        r = imp_spotify_api(m.group(1), m.group(2))
        if r: return r
    except Exception: pass
    r = requests.get(f"https://open.spotify.com/embed/{m.group(1)}/{m.group(2)}", headers=UA, timeout=15)
    mm = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not mm: raise ValueError("No pude leer esa lista de Spotify (¿es pública?)")
    ent = D(find_key(json.loads(mm.group(1)), "entity"))
    tracks = [{"title": D(t).get("title", ""), "artist": (D(t).get("subtitle") or "").replace("\xa0", " ")} for t in L(ent.get("trackList")) if D(t).get("title")]
    note = "Spotify solo deja leer 100 canciones sin su API; añade SPOTIFY_CLIENT_ID y SPOTIFY_CLIENT_SECRET en Render para importar más." if len(tracks) >= 100 else ""
    return {"name": ent.get("name") or ent.get("title") or "Playlist de Spotify", "cover": sp_cover(ent), "tracks": tracks, "note": note}

def imp_apple(url):
    html = requests.get(url, headers=UA, timeout=15).text
    name = (re.search(r'<meta property="og:title" content="([^"]+)"', html) or [None, "Playlist de Apple Music"])[1]
    cv = (re.search(r'<meta property="og:image" content="([^"]+)"', html) or [None, ""])[1]
    cv = cv.replace("{w}", "600").replace("{h}", "600").replace("{c}", "bb").replace("{f}", "jpg")
    tracks = []
    for blk in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        try: j = json.loads(blk)
        except Exception: continue
        for t in L(find_key(j, "track")):
            t = D(t); ba = t.get("byArtist")
            ar = ", ".join(D(x).get("name", "") for x in L(ba)) if isinstance(ba, list) else D(ba).get("name", "")
            if t.get("name"): tracks.append({"title": t["name"], "artist": ar})
    if not tracks: raise ValueError("No pude leer esa lista de Apple Music. Pégala como texto (Título - Artista).")
    return {"name": name, "cover": cv, "tracks": tracks[:1000]}

def imp_youtube(url):
    m = re.search(r"[?&]list=([\w-]+)", url)
    if not m: raise ValueError("Ese enlace de YouTube no contiene una playlist")
    pid = m.group(1)
    p = D(yt.get_playlist(pid[2:] if pid.startswith("VL") else pid, limit=1000))
    tracks = [x for x in (song(t) for t in L(p.get("tracks"))) if x["id"]]
    return {"name": p.get("title") or "Playlist de YouTube", "cover": img(p.get("thumbnails"), 600), "tracks": tracks[:1000]}

@app.get("/api/import")
def import_pl():
    u = request.args.get("url", "").strip()
    try:
        h = (urlparse(u).hostname or "").lower()
        if h == "spotify.link": u = requests.get(u, headers=UA, timeout=10).url; h = (urlparse(u).hostname or "").lower()
        if h.endswith("spotify.com"): return jsonify(imp_spotify(u))
        if h.endswith("music.apple.com"): return jsonify(imp_apple(u))
        if h.endswith("youtube.com") or h == "youtu.be": return jsonify(imp_youtube(u))
        return jsonify(error="Enlace no compatible. Usa Spotify, YouTube Music o Apple Music, o pega la lista como texto."), 400
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/resolve")
def resolve():
    """Busca una pista (título + artista) en YouTube Music y devuelve la canción."""
    try:
        q = (request.args.get("title", "") + " " + request.args.get("artist", "")).strip() or request.args.get("q", "")
        r = [x for x in ysearch(q, "songs", 3) if D(x).get("videoId")]
        if not r: return jsonify(error="No encontrada en YouTube Music"), 404
        return jsonify(song(r[0]))
    except Exception as e:
        return jsonify(error=str(e)), 500

_hc = {"t": 0, "v": None}
def card(kind, c):
    c = D(c); cover = img(c.get("thumbnails"), 400)
    if kind == "song":
        x = song(c); return {"kind": "song", **x, "sub": x["artist"]}
    if kind == "artist": return {"kind": kind, "id": c.get("browseId"), "title": c.get("title") or c.get("artist", ""), "cover": cover, "sub": c.get("subscribers", "Artista")}
    if kind == "album": return {"kind": kind, "id": c.get("browseId"), "title": c.get("title", ""), "cover": cover, "sub": names(c.get("artists")) or c.get("year") or "Álbum"}
    return {"kind": "playlist", "id": c.get("playlistId"), "title": c.get("title", ""), "cover": cover, "sub": (c.get("description") or "Lista")[:40]}

@app.get("/api/home")
def home():
    """Portada: secciones de YouTube Music (con respaldo de búsquedas)."""
    if _hc["v"] and time.time() - _hc["t"] < 600: return jsonify(sections=_hc["v"])
    out = []
    try:
        for sh in yt.get_home(limit=6):
            items = []
            for c in sh.get("contents") or []:
                if not isinstance(c, dict): continue
                bid = c.get("browseId") or ""
                if c.get("videoId"): items.append(card("song", c))
                elif bid.startswith("UC"): items.append(card("artist", c))
                elif bid.startswith("MPRE"): items.append(card("album", c))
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
AUD = os.path.join(tempfile.gettempdir(), "aud"); os.makedirs(AUD, exist_ok=True)
COOKIES = None
_cf = os.getenv("YTDLP_COOKIES") or os.path.join(BASE, "cookies.txt")
if os.path.exists(_cf):
    COOKIES = os.path.join(tempfile.gettempdir(), "yt_cookies.txt"); shutil.copy(_cf, COOKIES)

# Varios intentos con distintos "clientes" de YouTube: si uno falla, prueba el siguiente.
_ATTEMPTS = [
    {},
    {"extractor_args": {"youtube": {"player_client": ["tv", "web_safari"]}}},
    {"extractor_args": {"youtube": {"player_client": ["android_vr"]}}, "_nocookies": True},
    {"extractor_args": {"youtube": {"player_client": ["ios"]}}, "_nocookies": True},
]
_FMT = "bestaudio[ext=m4a]/best[ext=mp4]/bestaudio"  # m4a/mp4 primero (iOS lee bien su duración); webm solo como último recurso

def _extract(vid, extra):
    extra = dict(extra)
    nocookies = extra.pop("_nocookies", False)
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 15, "format": _FMT}
    if COOKIES and not nocookies: opts["cookiefile"] = COOKIES
    opts.update(extra)
    with yt_dlp.YoutubeDL(opts) as y:
        return y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)["url"]

def audio_url(vid):
    c = _au.get(vid)
    if c and time.time() < c[1]: return c[0]
    errs = []
    for i, extra in enumerate(_ATTEMPTS):
        try:
            u = _extract(vid, extra)
            _au[vid] = (u, time.time() + 5 * 3600)
            if i: app.logger.info("audio %s: ok con intento %d", vid, i + 1)
            return u
        except Exception as e:
            errs.append(f"intento {i + 1}: {str(e)[:160]}")
    raise RuntimeError(" | ".join(errs))

@app.get("/api/diag")
def diag():
    """Abre /api/diag?id=VIDEOID en el navegador para ver qué intento funciona y por qué fallan los demás."""
    vid = request.args.get("id", "OMOGaugKpzs")
    if not yt_dlp or not re.fullmatch(r"[\w-]{11}", vid): return "yt-dlp no instalado o id no válido", 400
    out = [f"yt-dlp {yt_dlp.version.__version__} | cookies: {'si' if COOKIES else 'no'}"]
    for i, extra in enumerate(_ATTEMPTS):
        try: _extract(vid, extra); out.append(f"intento {i + 1}: OK")
        except Exception as e: out.append(f"intento {i + 1}: {str(e)[:300]}")
    return Response("\n\n".join(out), mimetype="text/plain")

def cached_path(vid):
    for ext in ("m4a", "webm"):
        p = os.path.join(AUD, f"{vid}.{ext}")
        if os.path.exists(p): return p

def _download(u, tmp):
    """Descarga por trozos (YouTube frena las descargas largas de golpe); si falla, descarga normal."""
    def whole():
        with requests.get(u, stream=True, timeout=(10, 20)) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for ch in r.iter_content(262144): f.write(ch)
    try:
        CH, pos, total = 4 * 1024 * 1024, 0, None
        with open(tmp, "wb") as f:
            while total is None or pos < total:
                n = 0
                with requests.get(u, headers={"Range": f"bytes={pos}-{pos + CH - 1}"}, stream=True, timeout=(10, 20)) as r:
                    if r.status_code != 206: raise ValueError("sin rangos")
                    total = int(r.headers["Content-Range"].split("/")[-1])
                    for ch in r.iter_content(262144): f.write(ch); n += len(ch)
                if n == 0: raise ValueError("trozo vacío")
                pos += n
        if pos < total: raise ValueError("incompleto")
    except Exception:
        whole()

_dl, _dll = {}, threading.Lock()
def audio_file(vid):
    """Descarga la canción entera al disco (una vez) y se sirve desde ahí: sin cortes ni timeouts."""
    p = cached_path(vid)
    if p: os.utime(p); return p
    with _dll: lock = _dl.setdefault(vid, threading.Lock())
    with lock:
        p = cached_path(vid)
        if p: return p
        for attempt in (0, 1):
            try:
                u = audio_url(vid)
                mime = unquote(parse_qs(urlparse(u).query).get("mime", ["audio/mp4"])[0])
                p = os.path.join(AUD, vid + (".webm" if "webm" in mime else ".m4a")); tmp = p + ".part"
                _download(u, tmp)
                os.replace(tmp, p)
                break
            except Exception:
                _au.pop(vid, None)  # la URL caducó o falló: pide una nueva
                if attempt: raise
        fs = sorted((os.path.join(AUD, x) for x in os.listdir(AUD) if x.endswith((".m4a", ".webm"))), key=os.path.getmtime)
        for old in fs[:-25]:
            try: os.remove(old)
            except OSError: pass
        return p

_nc = {"t": 0, "v": None}
@app.get("/api/new")
def new_releases():
    if _nc["v"] and time.time() - _nc["t"] < 600: return jsonify(sections=_nc["v"])
    out = []
    try:
        for title, q in [("Álbumes nuevos", "new album 2026"), ("Sencillos y EP recientes", "new single 2026")]:
            items = [card("album", a) for a in ysearch(q, "albums", 15) if D(a).get("browseId")]
            if items: out.append({"title": title, "items": items})
    except Exception as e:
        if not out: return jsonify(error=str(e)), 500
    try:
        ch = yt.get_charts("ZZ")
        songs = [card("song", x) for x in rlist(D(ch).get("songs") or D(ch).get("videos")) if D(x).get("videoId")][:20]
        if songs: out.append({"title": "Éxitos del momento", "items": songs})
        arts = [card("artist", x) for x in rlist(D(ch).get("artists")) if str(D(x).get("browseId", "")).startswith("UC")][:15]
        if arts: out.append({"title": "Artistas en tendencia", "items": arts})
    except Exception:
        pass
    _nc.update(t=time.time(), v=out)
    return jsonify(sections=out)

@app.get("/api/radio")
def radio():
    try:
        r = yt.get_watch_playlist(videoId=request.args["id"], radio=True, limit=50)
        tracks = [{"id": t["videoId"], "title": t.get("title", ""), "artist": names(t.get("artists")),
                   "album": albname(t.get("album")), "cover": img(t.get("thumbnail") or t.get("thumbnails")),
                   "duration": t.get("length", "")} for t in r.get("tracks", []) if t.get("videoId")]
        return jsonify(tracks=tracks)
    except Exception as e:
        return jsonify(error=str(e)), 500

@app.get("/api/audio")
def audio():
    vid = request.args.get("id", "")
    if not yt_dlp or not re.fullmatch(r"[\w-]{11}", vid): return "no disponible", 400
    try: p = audio_file(vid)
    except Exception as e:
        _au.pop(vid, None); app.logger.warning("audio %s: %s", vid, e); return str(e), 502
    return send_file(p, mimetype="audio/webm" if p.endswith(".webm") else "audio/mp4", conditional=True, max_age=3600)

@app.get("/api/warm")
def warm():
    """Descarga de antemano la siguiente canción (pasa a la siguiente al instante, también en segundo plano)."""
    vid = request.args.get("id", "")
    if yt_dlp and re.fullmatch(r"[\w-]{11}", vid):
        def go():
            try: audio_file(vid)
            except Exception: pass
        threading.Thread(target=go, daemon=True).start()
    return "", 204

IMG_HOSTS = ("googleusercontent.com", "ytimg.com", "ggpht.com", "scdn.co", "mzstatic.com")
@app.get("/api/img")
def img_proxy():
    """Carátulas por el mismo origen: así el navegador puede leer sus colores."""
    u = request.args.get("u", ""); pu = urlparse(u); h = pu.hostname or ""
    if pu.scheme not in ("http", "https") or not any(h == d or h.endswith("." + d) for d in IMG_HOSTS):
        return "no permitido", 400
    try: r = requests.get(u, timeout=8)
    except Exception: return "error", 502
    return Response(r.content, status=r.status_code, headers={"Content-Type": r.headers.get("Content-Type", "image/jpeg"),
                    "Cache-Control": "public, max-age=604800"})

_ly = {}
def parse_lrc(s):
    return [[int(m.group(1)) * 60 + float(m.group(2)), m.group(3).strip()]
            for m in re.finditer(r"\[(\d+):(\d+(?:\.\d+)?)\]([^\n]*)", s or "")]

@app.get("/api/lyrics")
def lyrics():
    """Letra sincronizada desde LRCLIB (servicio público de letras)."""
    a = request.args; key = (a.get("title", ""), a.get("artist", ""))
    if key in _ly: return jsonify(_ly[key])
    res = {"synced": [], "plain": ""}
    try:
        r = requests.get("https://lrclib.net/api/search", timeout=8, headers={"User-Agent": "mi-reproductor/1.0"},
                         params={"track_name": key[0], "artist_name": key[1].split(",")[0]})
        items = [i for i in (r.json() if r.ok else []) if i.get("syncedLyrics") or i.get("plainLyrics")]
        dur = float(a.get("duration") or 0)
        items.sort(key=lambda i: (not i.get("syncedLyrics"), abs((i.get("duration") or 0) - dur) if dur else 0))
        if items: res = {"synced": parse_lrc(items[0].get("syncedLyrics")), "plain": items[0].get("plainLyrics") or ""}
    except Exception:
        pass
    _ly[key] = res
    return jsonify(res)

@app.get("/manifest.json")
def manifest():
    return jsonify(name="Música", short_name="Música", start_url="/", display="standalone",
                   background_color="#000000", theme_color="#000000",
                   icons=[{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}])

@app.get("/icon.png")
def icon(): return send_from_directory(WEB, "icon.png")

@app.get("/healthz")
def healthz(): return "ok"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
