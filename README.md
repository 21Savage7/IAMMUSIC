# Música · YouTube Music + Spotify

Reproductor web (estilo móvil) con backend Flask. Busca en YouTube Music (`ytmusicapi`) y Spotify,
y reproduce con el reproductor de YouTube.

## Local
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    export SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=...   # opcional
    python app.py   # http://localhost:5000

## Subir a GitHub
    git init && git add . && git commit -m "Reproductor de música"
    git branch -M main
    git remote add origin https://github.com/TU_USUARIO/musica.git
    git push -u origin main

## Desplegar en Render
1. En Render: **New → Blueprint** y elige tu repositorio (lee `render.yaml`).
   Alternativa manual: **New → Web Service**, Build `pip install -r requirements.txt`,
   Start `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`.
2. Añade `SPOTIFY_CLIENT_ID` y `SPOTIFY_CLIENT_SECRET` en *Environment* (opcional).
3. Abre la URL `https://musica.onrender.com`.

Notas: el plan gratuito se duerme tras 15 min sin uso (la primera carga tarda ~30 s).
Nunca subas credenciales: usa variables de entorno.
