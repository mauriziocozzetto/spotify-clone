from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Optional
import httpx
import sqlite3
import os

app = FastAPI(title="Spotify Clone - Official SQLite Backend")

# Configurazione CORS (utile se sviluppi su porte diverse, ma gestita dai percorsi relativi)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATABASE = "spotify_clone.db"

# --- LOGICA DATABASE ---


def get_db_connection():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row  # Fondamentale per mappare i risultati in dizionari
    return conn


def inizializza_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Creazione Tabelle
    cursor.execute('''CREATE TABLE IF NOT EXISTS artisti (
        id TEXT PRIMARY KEY, nome TEXT, generi TEXT, foto_url TEXT, bio TEXT, is_band INTEGER, componenti_ids TEXT)''')

    cursor.execute('''CREATE TABLE IF NOT EXISTS album (
        id TEXT PRIMARY KEY, titolo TEXT, artista_id TEXT, anno INTEGER, generi TEXT, copertina_url TEXT)''')

    cursor.execute('''CREATE TABLE IF NOT EXISTS brani (
        id TEXT PRIMARY KEY, titolo TEXT, durata_minuti REAL, preview_url TEXT, album_id TEXT)''')

    # Inserimento dati iniziali (solo se il DB è vuoto)
    cursor.execute("SELECT COUNT(*) FROM artisti")
    if cursor.fetchone()[0] == 0:
        artisti = [
            ("art_1", "Pink Floyd", "Rock,Progressive", "",
             "Leggende rock psichedelico.", 1, "art_2,art_3"),
            ("art_2", "David Gilmour", "Rock,Blues",
             "", "Chitarrista iconico.", 0, ""),
            ("art_4", "Bad Bunny", "Trap,Latino", "",
             "Il leader della musica urbana.", 0, ""),
            ("art_5", "Sabrina Carpenter", "Pop",
             "", "La giovane stella del pop.", 0, "")
        ]
        cursor.executemany(
            "INSERT INTO artisti VALUES (?,?,?,?,?,?,?)", artisti)

        album = [
            ("alb_1", "The Dark Side of the Moon",
             "art_1", 1973, "Rock,Progressive", ""),
            ("alb_2", "About Face", "art_2", 1984, "Rock,Pop", ""),
            ("alb_3", "Un Verano Sin Ti", "art_4", 2022, "Trap,Latino", ""),
            ("alb_4", "Man's Best Friend", "art_5", 2018, "Pop", "")
        ]
        cursor.executemany("INSERT INTO album VALUES (?,?,?,?,?,?)", album)

        brani = [
            ("b_1", "Speak to Me", 1.05, "", "alb_1"),
            ("b_2", "Time", 6.53, "", "alb_1"),
            ("b_3", "Murder", 4.59, "", "alb_2"),
            ("b_4", "Tears", 3.45, "", "alb_4")
        ]
        cursor.executemany("INSERT INTO brani VALUES (?,?,?,?,?)", brani)

    conn.commit()
    conn.close()


# Eseguiamo l'inizializzazione all'avvio
inizializza_db()

# --- ROTTE API ---


@app.get("/api/search")
async def search(q: str = ""):
    """Ricerca album per titolo o genere con autocompletamento copertine."""
    conn = get_db_connection()
    query_str = f"%{q.lower()}%"

    # Cerchiamo nel titolo dell'album o nel campo generi per far funzionare i bottoni
    sql = "SELECT * FROM album WHERE lower(titolo) LIKE ? OR lower(generi) LIKE ?"
    rows = conn.execute(sql, (query_str, query_str)).fetchall()

    album_list = []
    async with httpx.AsyncClient() as client:
        for row in rows:
            a = dict(row)
            # Trasformiamo la stringa generi in lista per il frontend
            a["generi"] = a["generi"].split(",") if a["generi"] else []

            # Se la copertina manca, la recuperiamo al volo da Deezer
            if not a["copertina_url"]:
                art_row = conn.execute(
                    "SELECT nome FROM artisti WHERE id = ?", (a["artista_id"],)).fetchone()
                if art_row:
                    search_query = f"{art_row['nome']} {a['titolo']}"
                    try:
                        resp = await client.get(f"https://api.deezer.com/search/album?q={search_query}&limit=1")
                        data = resp.json()
                        if data.get("data"):
                            a["copertina_url"] = data["data"][0]["cover_medium"]
                            # Salvataggio persistente nel DB
                            conn.execute(
                                "UPDATE album SET copertina_url = ? WHERE id = ?", (a["copertina_url"], a["id"]))
                    except:
                        pass
            album_list.append(a)

    conn.commit()
    conn.close()
    return {"album": album_list}


@app.get("/api/generi")
async def get_all_genres():
    """Estrarre tutti i generi unici presenti negli album del database."""
    conn = get_db_connection()
    # Recuperiamo tutte le stringhe generi
    rows = conn.execute("SELECT DISTINCT generi FROM album").fetchall()
    conn.close()

    generi_set = set()
    for row in rows:
        if row['generi']:
            # Dividiamo la stringa "Rock,Pop" -> ["Rock", "Pop"]
            parti = [g.strip() for g in row['generi'].split(",")]
            for p in parti:
                if p:
                    generi_set.add(p)

    # Restituiamo la lista ordinata alfabeticamente
    return sorted(list(generi_set))


@app.get("/api/album/{album_id}")
async def get_single_album(album_id: str):
    """Restituisce i dettagli dell'album con JOIN sull'artista per evitare undefined."""
    conn = get_db_connection()
    # Recuperiamo l'album E il nome dell'artista in un'unica mossa
    query_album = '''
        SELECT a.*, art.nome as artista 
        FROM album a 
        JOIN artisti art ON a.artista_id = art.id 
        WHERE a.id = ?
    '''
    row = conn.execute(query_album, (album_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Album non trovato")

    album_dict = dict(row)
    album_dict["generi"] = album_dict["generi"].split(
        ",") if album_dict["generi"] else []

    # Recuperiamo i brani associati
    brani_rows = conn.execute(
        "SELECT * FROM brani WHERE album_id = ?", (album_id,)).fetchall()
    album_dict["brani"] = [dict(b) for b in brani_rows]

    conn.close()
    return album_dict


@app.get("/api/brani/{brano_id}")
async def get_brano_deezer(brano_id: str):
    """Cerca l'anteprima audio live su Deezer basandosi su artista e titolo."""
    conn = get_db_connection()
    query = '''
        SELECT b.titolo, art.nome as artista_nome 
        FROM brani b
        JOIN album alb ON b.album_id = alb.id
        JOIN artisti art ON alb.artista_id = art.id
        WHERE b.id = ?
    '''
    info = conn.execute(query, (brano_id,)).fetchone()
    conn.close()

    if not info:
        raise HTTPException(status_code=404, detail="Brano non trovato")

    search_q = f"{info['artista_nome']} {info['titolo']}"
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"https://api.deezer.com/search?q={search_q}&limit=1")
        data = resp.json()
        preview = data["data"][0]["preview"] if data.get("data") else None

    return {
        "id": brano_id,
        "titolo": info['titolo'],
        "preview_url": preview,
        "artista": info['artista_nome']
    }

# --- SERVIZIO FILE STATICI ---


@app.get("/")
async def read_index():
    return FileResponse("index.html")
