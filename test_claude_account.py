"""Gira su una HOME finta: non tocca i login veri. Avvio: python3 test_claude_account.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error

class AccountTests(unittest.TestCase):
    def test_account_operations_in_an_isolated_home(self):
        subprocess.run([sys.executable, __file__, "--scenario"], check=True)


def run_scenario():
    import claude_account as ca

    FUTURE = ca.now_ms() + 3_600_000


    def tok(name, expires=FUTURE):
        return {"accessToken": name, "refreshToken": "r-" + name, "expiresAt": expires, "scopes": ["user:profile"]}


    def acct(uuid):
        return {"accountUuid": uuid, "emailAddress": uuid + "@x.it"}


    def login(uuid, tokens):
        ca.write_json(ca.CRED, {"claudeAiOauth": tokens, "mcpOAuth": {"keep": 1}})
        ca.write_json(ca.CONFIG, {"oauthAccount": acct(uuid), "other": "keep"})


    owner = {}
    ca.api = lambda url, token=None, body=None: {"account": {"uuid": owner[token]}}

    # il primo sync salva l'account attivo
    owner["a1"] = "A"
    login("A", tok("a1"))
    assert ca.sync() == "A" and ca.load("A")["tokens"]["accessToken"] == "a1"

    # un secondo login non cancella il primo
    owner["b1"] = "B"
    login("B", tok("b1"))
    assert ca.sync() == "B" and {a["uuid"] for a in ca.accounts()} == {"A", "B"}

    # lo scambio salva i token ruotati, e non tocca le altre chiavi
    owner["b2"] = "B"
    login("B", tok("b2"))
    ca.switch("A")
    cred, conf = ca.read_json(ca.CRED), ca.read_json(ca.CONFIG)
    assert cred["claudeAiOauth"]["accessToken"] == "a1" and cred["mcpOAuth"] == {"keep": 1}
    assert conf["oauthAccount"]["accountUuid"] == "A" and conf["other"] == "keep"
    assert ca.load("B")["tokens"]["accessToken"] == "b2"

    # una sessione vecchia riscrive i token di B mentre A risulta attivo: non devono finire in A
    owner["b3"] = "B"
    ca.write_json(ca.CRED, {"claudeAiOauth": tok("b3")})
    assert ca.sync() == "B"
    assert ca.load("B")["tokens"]["accessToken"] == "b3" and ca.load("A")["tokens"]["accessToken"] == "a1"
    assert ca.active_uuid() == "B"


    # senza rete lo scambio si ferma e non cambia nulla
    def offline(*a, **k):
        raise urllib.error.URLError("no")


    ca.write_json(ca.CRED, {"claudeAiOauth": tok("b4")})
    before = ca.read_json(ca.CRED)
    ca.api = offline
    try:
        ca.switch("A")
        raise SystemExit("doveva fermarsi")
    except OSError:
        pass
    assert ca.read_json(ca.CRED) == before
    assert ca.limits(ca.load("A"), "B") == "rete non disponibile"

    # un account non attivo scaduto viene rinnovato e salvato prima di leggere i limiti
    ca.save("A", tok("old", 0), acct("A"))
    seen = []


    def online(url, token=None, body=None):
        if body:
            return {"access_token": "new", "refresh_token": "r-new", "expires_in": 3600}
        seen.append(token)
        return {"five_hour": {"utilization": 1}}


    ca.api = online
    assert ca.limits(ca.load("A"), "B") == {"five_hour": {"utilization": 1}} and seen == ["new"]
    assert ca.load("A")["tokens"]["refreshToken"] == "r-new"

    # l'account attivo scaduto non viene mai rinnovato da qui
    ca.save("B", tok("b", 0), acct("B"))
    assert "scaduto" in ca.limits(ca.load("B"), "B") and len(seen) == 1

    # i file coi token restano privati
    assert oct(os.stat(ca.path_of("A")).st_mode)[-3:] == "600"
    print("ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--scenario"]:
        with tempfile.TemporaryDirectory() as home:
            os.environ["HOME"] = home
            run_scenario()
    else:
        unittest.main()
