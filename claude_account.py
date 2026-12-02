#!/usr/bin/env python3
"""claude-account: aggiungi e scambia gli account di Claude Code, e vedi i limiti."""
import curses
import fcntl
import datetime
import glob
import json
import locale
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager

HOME = os.path.expanduser("~")
CRED = os.path.join(HOME, ".claude", ".credentials.json")
CONFIG = os.path.join(HOME, ".claude.json")
STORE = os.path.join(HOME, ".claude-accounts")

API = "https://api.anthropic.com/api/oauth/"
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"  # il client pubblico di Claude Code


@contextmanager
def account_lock():
    """Serialize CC account operations without blocking a second interface."""
    os.makedirs(STORE, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(STORE, ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another CC account operation is in progress.") from error
        yield
    finally:
        os.close(fd)


def now_ms():
    return int(time.time() * 1000)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    """Scrittura atomica e privata (0600): i file contengono token."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def api(url, token=None, body=None):
    headers = {"User-Agent": "claude-account", "Content-Type": "application/json"}
    if token:
        headers |= {"Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20"}
    data = json.dumps(body).encode() if body else None
    with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=10) as r:
        return json.load(r)


def path_of(uuid):
    return os.path.join(STORE, uuid + ".json")


def load(uuid):
    try:
        return read_json(path_of(uuid))
    except FileNotFoundError:
        return None


def save(uuid, tokens, account):
    write_json(path_of(uuid), {"uuid": uuid, "tokens": tokens, "account": account})


def accounts():
    found = [read_json(p) for p in glob.glob(os.path.join(STORE, "*.json"))]
    return sorted(found, key=lambda a: a["account"]["emailAddress"])


def active_uuid():
    try:
        return read_json(CONFIG)["oauthAccount"]["accountUuid"]
    except (FileNotFoundError, KeyError, TypeError):
        return None


def sync():
    """Salva i token dell'account attivo e ne restituisce l'uuid.

    Claude ruota i token da solo, quindi va fatto prima di ogni scambio: una copia
    vecchia non funzionerebbe più e costringerebbe a rifare il login.
    """
    uuid = active_uuid()
    try:
        tokens = read_json(CRED)["claudeAiOauth"]
    except (FileNotFoundError, KeyError):
        return None
    if not uuid:
        return None
    saved = load(uuid)
    if saved and saved["tokens"] == tokens:
        return uuid

    # Una sessione rimasta aperta può riscrivere i token del vecchio account dopo
    # uno scambio: senza questo controllo finirebbero nella scheda dell'altro.
    if tokens.get("expiresAt", 0) > now_ms():
        try:
            owner = api(API + "profile", tokens["accessToken"])["account"]["uuid"]
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
            owner = uuid
        if owner != uuid:
            real = load(owner)
            if not real:
                raise RuntimeError("Credenziali di un account sconosciuto: usa Aggiungi profilo.")
            save(owner, tokens, real["account"])
            config = read_json(CONFIG)
            config["oauthAccount"] = real["account"]
            write_json(CONFIG, config)
            return owner

    save(uuid, tokens, read_json(CONFIG)["oauthAccount"])
    return uuid


@account_lock()
def switch(uuid):
    sync()  # se fallisce non tocchiamo nulla: i token attuali andrebbero persi
    target = load(uuid)
    try:
        cred = read_json(CRED)
    except FileNotFoundError:
        cred = {}
    config = read_json(CONFIG)
    cred["claudeAiOauth"] = target["tokens"]  # le altre chiavi del file restano
    config["oauthAccount"] = target["account"]
    write_json(CRED, cred)
    write_json(CONFIG, config)


def refreshed(acc):
    """Token valido per un account NON attivo, rinnovato se scaduto."""
    t = acc["tokens"]
    if t.get("expiresAt", 0) > now_ms() + 60_000:
        return t
    r = api(TOKEN_URL, body={
        "grant_type": "refresh_token",
        "refresh_token": t["refreshToken"],
        "client_id": CLIENT_ID,
        "scope": " ".join(t.get("scopes", [])),
    })
    t = dict(t, accessToken=r["access_token"], refreshToken=r.get("refresh_token", t["refreshToken"]),
             expiresAt=now_ms() + r["expires_in"] * 1000)
    if "refresh_token_expires_in" in r:
        t["refreshTokenExpiresAt"] = now_ms() + r["refresh_token_expires_in"] * 1000
    save(acc["uuid"], t, acc["account"])  # subito: il vecchio refresh token non vale più
    return t


def limits(acc, active, *, refresh=True):
    """I limiti dell'account (dict), oppure un messaggio di errore (str)."""
    try:
        if refresh and acc["uuid"] != active:
            token = refreshed(acc)["accessToken"]
        elif acc["tokens"].get("expiresAt", 0) <= now_ms():
            # L'account attivo lo rinnova solo Claude: farlo qui invaliderebbe le sessioni aperte.
            return "token scaduto: apri claude per rinnovarlo, poi premi r"
        else:
            token = acc["tokens"]["accessToken"]
        return api(API + "usage", token)
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            return "login scaduto: dal menu scegli Aggiungi profilo e rientra con questo account"
        if e.code == 429:
            return "troppe richieste: riprova tra poco con r"
        return f"errore del server ({e.code})"
    except OSError:
        return "rete non disponibile"


def when(iso):
    t = datetime.datetime.fromisoformat(iso).astimezone()
    if t.date() == datetime.date.today():
        return t.strftime("si azzera alle %H:%M")
    return t.strftime("si azzera il %d/%m alle %H:%M")


# --- interfaccia ---

def put(scr, y, x, text, attr=0):
    try:
        scr.addnstr(y, x, text, max(scr.getmaxyx()[1] - x - 1, 0), attr)
    except curses.error:
        pass  # finestra troppo piccola: meglio una riga in meno che un crash


def fetch(scr):
    scr.erase()
    put(scr, 1, 2, "Carico i limiti...")
    scr.refresh()
    warning = ""
    try:
        with account_lock():
            try:
                active = sync()
            except (OSError, RuntimeError) as e:
                active, warning = active_uuid(), f"Account attivo non salvato: {e}"
            found = accounts()
            return active, found, {a["uuid"]: limits(a, active) for a in found}, warning
    except (OSError, RuntimeError) as e:
        return active_uuid(), accounts(), {}, str(e)


def draw(scr, active, found, usage, sel, msg):
    scr.erase()
    put(scr, 1, 2, "I miei profili", curses.A_BOLD)
    y = 3
    if not found:
        put(scr, y, 2, "Nessun profilo salvato: torna indietro e scegli Aggiungi profilo.")
        y += 2
    for i, acc in enumerate(found):
        title = f"{'>' if i == sel else ' '} {acc['account']['emailAddress']}  ({acc['tokens'].get('subscriptionType') or '?'})"
        if acc["uuid"] == active:
            title += "  * ATTIVO"
        put(scr, y, 2, title, curses.A_BOLD | (curses.A_REVERSE if i == sel else 0))
        y += 1
        u = usage.get(acc["uuid"])
        if isinstance(u, str):
            put(scr, y, 6, u)
            y += 1
        else:
            for label, key in (("5 ore", "five_hour"), ("settimana", "seven_day")):
                w = (u or {}).get(key)
                if not w or w.get("utilization") is None:
                    continue
                pct = w["utilization"]
                filled = round(min(pct, 100) / 5)
                color = curses.color_pair(1 if pct < 70 else 2 if pct < 90 else 3)
                put(scr, y, 6, f"{label:<10}")
                put(scr, y, 17, "█" * filled + "░" * (20 - filled), color)
                put(scr, y, 38, f"{pct:3.0f}%  " + (when(w["resets_at"]) if w.get("resets_at") else ""))
                y += 1
        y += 1
    put(scr, y, 2, "Su/Giù scegli   Invio seleziona   Sinistra indietro   r aggiorna limiti", curses.A_DIM)
    if msg:
        put(scr, y + 2, 2, msg, curses.A_BOLD)
    scr.refresh()


def ui(scr, msg):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    curses.use_default_colors()
    for pair, color in enumerate((curses.COLOR_GREEN, curses.COLOR_YELLOW, curses.COLOR_RED), 1):
        curses.init_pair(pair, color, -1)

    items = ("I miei profili", "Aggiungi profilo", "Esci")
    sel, data = 0, None
    while True:
        scr.erase()
        put(scr, 1, 2, "Profili Claude Code", curses.A_BOLD)
        for i, item in enumerate(items):
            put(scr, 3 + i, 2, f"{'>' if i == sel else ' '} {item}", curses.A_REVERSE if i == sel else 0)
        put(scr, 7, 2, "Su/Giù scegli   Invio conferma", curses.A_DIM)
        if msg:
            put(scr, 9, 2, msg, curses.A_BOLD)
        scr.refresh()
        key = scr.getch()
        if key in (ord("q"), ord("Q")):
            return None
        if key == curses.KEY_UP:
            sel = max(sel - 1, 0)
        elif key == curses.KEY_DOWN:
            sel = min(sel + 1, len(items) - 1)
        elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT):
            if sel == 1:
                return "add"
            if sel == 2:
                return None
            data, msg = profiles(scr, data), ""


def profiles(scr, data):
    """La schermata dei profili. Restituisce i dati, così tornando qui non si richiamano i server."""
    active, found, usage, msg = data or fetch(scr)
    sel = next((i for i, a in enumerate(found) if a["uuid"] == active), 0)
    while True:
        draw(scr, active, found, usage, sel, msg)
        key = scr.getch()
        if key in (ord("q"), ord("Q"), curses.KEY_LEFT):
            return active, found, usage, ""
        if key in (ord("r"), ord("R")):
            active, found, usage, msg = fetch(scr)
        elif key == curses.KEY_UP and sel > 0:
            sel, msg = sel - 1, ""
        elif key == curses.KEY_DOWN and sel < len(found) - 1:
            sel, msg = sel + 1, ""
        elif key in (10, 13, curses.KEY_ENTER) and found:
            target = found[sel]
            if target["uuid"] == active:
                msg = "Questo account è già attivo."
                continue
            try:
                switch(target["uuid"])
            except (OSError, RuntimeError) as e:
                msg = f"Scambio annullato, non ho cambiato nulla: {e}"
                continue
            active = target["uuid"]
            msg = f"Attivo: {target['account']['emailAddress']}. Riapri le sessioni di claude già aperte."


@account_lock()
def add_account():
    try:
        sync()  # il login sovrascrive i token attuali: prima vanno salvati
    except (OSError, RuntimeError) as e:
        return f"Login annullato, l'account attivo non è salvato: {e}"
    print("\nOra si apre il login di Claude.")
    print("Nel browser scegli l'account da AGGIUNGERE, non quello attuale.\n")
    try:
        if subprocess.run(["claude", "auth", "login"]).returncode != 0:
            return "Login non completato."
    except KeyboardInterrupt:
        return "Login annullato."
    try:
        uuid = sync()
    except (OSError, RuntimeError) as e:
        return f"Login fatto, ma non sono riuscito a salvarlo: {e}"
    return f"Account attivo ora: {load(uuid)['account']['emailAddress']}" if uuid else "Login non completato."


def main():
    locale.setlocale(locale.LC_ALL, "")
    msg = ""
    while curses.wrapper(ui, msg) == "add":
        try:
            msg = add_account()
        except (OSError, RuntimeError) as e:
            msg = str(e)


if __name__ == "__main__":
    main()
