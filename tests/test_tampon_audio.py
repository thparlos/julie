"""Tampon des enregistrements : récupération sans plafond, chiffrement, analyse différée, suppression (analysé,
abandonné après JULIE_TAMPON_HEURES, analyse désactivée), fichier tronqué, tampon plein, remplissage du standard
et alerte. Base de test : PostgreSQL local sur le port 5499, sur une base neuve (schéma 0001 à 0024)."""
import json, os, re, sys
from datetime import datetime, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_IA_CLE="cle-de-test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import httpx
import emails
emails.envoyer = lambda *a, **k: None
import audio, collecte, config, db, securite, surveillance, yeastar

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ chiffrement
c1 = securite.chiffrer_audio(b"RIFF....WAVEbonjour", "tampon:1:9")
ok(b"bonjour" not in c1 and securite.dechiffrer_audio(c1, "tampon:1:9") == b"RIFF....WAVEbonjour", "audio chiffré puis déchiffré")
try:
    securite.dechiffrer_audio(c1, "tampon:2:9"); ok(False, "refus attendu")
except Exception:
    ok(True, "contenu recopié sur une autre ligne : indéchiffrable")

# ------------------------------------------------------------------ faux PBX et fausse IA
maintenant = datetime.now().replace(microsecond=0)
def uid(minutes): return (maintenant - timedelta(minutes=minutes)).strftime("%Y%m%d%H%M%S") + ".1"
U = {k: uid(m) for k, m in (("a", 50), ("b", 40), ("c", 30), ("tronque", 20))}
WAV = lambda marque: b"RIFF\x00\x00\x00\x00WAVE" + marque.encode()
ENREG = {1: (U["a"], "a"), 2: (U["b"], "b"), 3: (U["c"], "c"), 4: (U["tronque"], "t")}
telecharges = []

class FauxClient:
    hote, client_id = "test.yeastarcloud.com", "id"
    def enregistrements(self, page, page_size=100):
        return [{"id": i, "uid": u, "time": f"t{i}", "duration": 120} for i, (u, _) in ENREG.items()] if page == 1 else []
    def telecharger(self, rid):
        telecharges.append(rid)
        if ENREG[rid][1] == "t":                      # RIFF annonce 100 000 octets, 20 reçus : coupé en route
            return b"RIFF" + (100000).to_bytes(4, "little") + b"WAVEcoupe", "audio/wav"
        return WAV(ENREG[rid][1]), "audio/wav"
collecte.client = lambda cx: FauxClient()

transcrits = []
def ia_simulee(req: httpx.Request):
    if req.url.path.endswith("/audio/transcriptions"):
        m = re.search(rb"WAVE(\w+)", req.content).group(1).decode()
        transcrits.append(m)
        return httpx.Response(200, json={"text": f"Bonjour, je voudrais des renseignements sur le parking ({m}).",
                                         "language": "french", "duration": 120})
    if req.url.path.endswith("/chat/completions"):
        r = {"resume": "Question sur le parking.", "issue": "Renseigné", "langue": "fr", "langues": ["fr"], "sujets": []}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(r)}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
    return httpx.Response(404)
audio._transport = httpx.MockTransport(ia_simulee)

def statuts():
    with db.proprio() as c:
        return {r["uid"]: r for r in c.execute("select a.uid, t.* from traitements_audio t join appels a on a.id = t.appel_id")}
def nb_tampon():
    with db.proprio() as c:
        return c.execute("select count(*) n from tampon_audio").fetchone()["n"]

from fastapi.testclient import TestClient
import main
with TestClient(main.app) as app:
    app.post("/inscription", data={"nom": "Tom", "email": "tom@hotel-tampon.test", "mot_de_passe": "motdepasse1",
                                   "type_espace": "hotel", "nom_espace": "Hôtel Tampon", "siret": "73282932000074"})
    with db.proprio() as c:
        c.execute("update utilisateurs set email_verifie_le = now() where email = 'tom@hotel-tampon.test'")
        hid = c.execute("select id from hotels where nom = 'Hôtel Tampon'").fetchone()["id"]
        cx = c.execute("insert into pbx_connexions (hotel_id, hote, client_id, secret_chiffre, connecte_le) "
                       "values (%s, 'test.yeastarcloud.com', 'id', %s, now()) returning *", (hid, securite.chiffrer("s"))).fetchone()
        srv = c.execute("insert into services (hotel_id, nom) values (%s, 'Réception') returning id", (hid,)).fetchone()["id"]
        c.execute("insert into postes (connexion_id, hotel_id, numero, service_id) values (%s, %s, '201', %s)", (cx["id"], hid, srv))
        for k, u in U.items():
            collecte.enregistrer_appel(c, cx, hid, {"uid": u, "call_from_number": "0611111111", "call_to_number": "201",
                                                    "call_type": "Inbound", "call_duration": 130},
                                       {"timeline": [{"leg": 1, "call_from_number": "0611111111", "call_to": "Réception<201>",
                                                      "status": "ANSWERED", "talk_duration": 120, "ring_duration": 5}]})
    app.post(f"/h/{hid}/reglages", data={"objectif_decroche": "90", "jour_debut": "7", "jour_fin": "22", "transcription": "1"})

    # 1. Plafond atteint : tout est quand même récupéré, rien n'est transcrit
    config.IA_MAX_MINUTES_JOUR = 0
    res = audio.passage()
    st = statuts()
    ok(res["recuperes"] == 3 and res["traites"] == 0 and not transcrits, f"plafond atteint : 3 appels récupérés, aucun analysé ({res})")
    ok(all(st[U[k]]["statut"] == "recupere" and st[U[k]]["recupere_le"] for k in "abc"), "statut « recupere » avec date")
    ok(st[U["tronque"]]["statut"] == "erreur" and "incomplet" in st[U["tronque"]]["erreur"], "fichier tronqué : pas considéré comme récupéré")
    with db.proprio() as c:
        lignes = c.execute("select * from tampon_audio").fetchall()
    ok(len(lignes) == 3 and all(b"WAVE" not in bytes(l["contenu"]) for l in lignes), "3 fichiers dans le tampon, chiffrés")
    with db.web(None) as c:
        try:
            c.execute("select count(*) from tampon_audio").fetchone(); ok(False, "refus attendu")
        except Exception:
            ok(True, "tampon illisible par le site (julie_web)")
    n = len(telecharges)
    audio.passage()
    ok(len(telecharges) == n, "un appel déjà récupéré n'est pas retéléchargé")

    # 2. Plafond levé : analyse depuis le tampon, sans le standard, puis suppression de l'audio
    config.IA_MAX_MINUTES_JOUR = 600
    collecte.client = lambda cx: (_ for _ in ()).throw(yeastar.ErreurYeastar("standard injoignable"))
    res = audio.passage()
    st = statuts()
    ok(res["traites"] == 3 and sorted(transcrits) == ["a", "b", "c"], f"analyse depuis le tampon, standard injoignable ({res})")
    ok(all(st[U[k]]["statut"] == "traite" and st[U[k]]["audio_supprime_le"] for k in "abc") and nb_tampon() == 0,
       "appels analysés : audio supprimé du tampon, preuve gardée")
    collecte.client = lambda cx: FauxClient()

    # 3. Non analysé dans les 48 h : abandonné, audio supprimé
    with db.proprio() as c:
        c.execute("update traitements_audio set statut = 'attendu' where appel_id = (select id from appels where uid = %s)", (U["a"],))
    config.IA_MAX_MINUTES_JOUR = 0
    audio.passage()
    ok(statuts()[U["a"]]["statut"] == "recupere" and nb_tampon() == 1, "appel remis en attente : récupéré à nouveau")
    with db.proprio() as c:
        c.execute("update traitements_audio set recupere_le = now() - interval '49 hours' where statut = 'recupere'")
    res = audio.passage()
    st = statuts()
    ok(res["expires"] == 1 and st[U["a"]]["statut"] == "expire" and "48 h" in st[U["a"]]["erreur"] and nb_tampon() == 0,
       "non analysé après 48 h : « expire », audio supprimé")
    r = app.get(f"/h/{hid}/reglages")
    ok("non analysé(s) à temps" in r.text, "réglages : appels abandonnés signalés")

    # 4. Analyse désactivée : l'audio en attente est supprimé tout de suite
    with db.proprio() as c:
        c.execute("update traitements_audio set statut = 'attendu', recupere_le = null where appel_id = (select id from appels where uid = %s)", (U["b"],))
    audio.passage()
    ok(nb_tampon() == 1, "appel récupéré")
    with db.proprio() as c:
        c.execute("update hotels set transcription = false where id = %s", (hid,))
    audio.passage()
    with db.proprio() as c:
        c.execute("update hotels set transcription = true where id = %s", (hid,))
    st = statuts()
    ok(st[U["b"]]["statut"] == "expire" and "désactivée" in st[U["b"]]["erreur"] and nb_tampon() == 0,
       "analyse désactivée : audio supprimé sans attendre")

    # 5. Tampon plein : la récupération s'arrête (le serveur n'est pas saturé)
    with db.proprio() as c:
        c.execute("update traitements_audio set statut = 'attendu', recupere_le = null where appel_id = (select id from appels where uid = %s)", (U["c"],))
    config.TAMPON_MAX_MO = 0
    n = len(telecharges)
    audio.passage()
    ok(len(telecharges) == n and statuts()[U["c"]]["statut"] == "attendu", "tampon plein : récupération suspendue")
    config.TAMPON_MAX_MO = 5000
    config.IA_MAX_MINUTES_JOUR = 600

    # 6. Remplissage du standard et alerte
    m = audio.mesurer(FauxClient(), "UTC")   # uid à l'heure du conteneur de test
    ok(m["minutes"] == 8 and m["fichiers"] == 4 and 0.7 < m["couverture_h"] < 1.0, f"remplissage mesuré ({m})")
    ok(audio.mesurer_standards() == 1, "remplissage enregistré pour le standard")
    with db.proprio() as c:
        h = c.execute("select * from hotels where id = %s", (hid,)).fetchone()
        ok(surveillance.etat_remplissage(c, h) is None, "8 min sur 500 : pas d'alerte")
    r = app.post(f"/h/{hid}/integrations/capacite-enregistrement", data={"minutes": "8"}, follow_redirects=False)
    ok(r.status_code == 303, "capacité du standard modifiable par l'administration")
    with db.proprio() as c:
        e = surveillance.etat_remplissage(c, h)
        ok(e and e["niveau"] == "plein" and e["pct"] == 100, "standard plein à 100 % : alerte")
        titre, texte = surveillance.message("plein", e, h["nom"])
        ok("presque plein" in titre and "efface les plus anciens" in texte, "message de l'alerte")
        ok(surveillance.signaler(c, h, e) == 1 and surveillance.signaler(c, h, e) == 0, "alerte envoyée une fois par semaine")
    r = app.get(f"/h/{hid}/standard")
    ok("Enregistrements sur le standard" in r.text and "Presque plein" in r.text and "8 min gardées sur 8 min" in r.text,
       "page Intégrations : jauge du remplissage")
print("Tous les tests sont passés.")
