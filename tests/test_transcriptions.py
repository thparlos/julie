"""Analyse des conversations avec un faux PBX et une fausse API IA : enregistrements, transcription,
synthèse anonymisée, sujets, langues, plafond, réglages et onglets Conversationnel / Multilingue.
Base de test : la même que test_parcours.py (PostgreSQL local sur le port 5499, schéma 0001 à 0004)."""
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
import ia, audio, collecte, config, db, securite, stats, yeastar

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ 1. fonctions pures
t = ia.anonymiser("Mme Durand, 06 12 34 56 78, jean.dupont@mail.fr, résa AB12CD34, chambre 1204, carte 4970 1012 3456 7890, "
                  "arrivée le 12/03/2027 pour 2 nuits à 120 € en 2027")
ok("[masqué]" in t and "06 12" not in t and "@" not in t and "AB12CD34" not in t and "1204" not in t and "4970" not in t,
   "anonymisation : téléphone, e-mail, code, chambre et carte masqués")
ok("12/03/2027" in t and "2 nuits" in t and "120 €" in t and "en 2027" in t, "anonymisation : dates, nuits, prix et années gardés")
ok(ia.code_langue("english") == "en" and ia.code_langue("fr-FR") == "fr" and ia.code_langue("??") is None, "codes de langue")
v = ia.valider({"resume": "Appel au 0612345678.", "issue": "Inventé", "langue": "EN", "langues": ["fr", "en", "en"],
                "sujets": [{"code": "nouveau", "libelle": "Horaires du spa", "service": "Spa", "reformulation": "x",
                            "repondu": "oui"}] * 2})
ok(v["issue"] == "Autre" and v["langue"] == "en" and v["langues"] == ["en", "fr"] and len(v["sujets"]) == 1
   and v["sujets"][0]["repondu"] is None and "0612345678" not in v["resume"], "validation de la synthèse")
ok(ia._extraire_json('```json\n{"a": 1}\n```') == {"a": 1} and ia._extraire_json('Voici : {"a": 2} fin') == {"a": 2},
   "lecture d'un JSON entouré de texte")
ok(abs(ia.cout(120, 2000, 400) - (0.006 + 0.0003 + 0.00014)) < 1e-6, "coût estimé d'un appel de 2 min")

# ------------------------------------------------------------------ 2. faux PBX et fausse IA
maintenant = datetime.now().replace(microsecond=0)
def uid(minutes): return (maintenant - timedelta(minutes=minutes)).strftime("%Y%m%d%H%M%S") + ".1"
U = {k: uid(m) for k, m in (("en", 50), ("fr", 40), ("sans", 30), ("manque", 20), ("deux", 10))}
WAV = lambda marque: b"RIFF\x00\x00\x00\x00WAVE" + marque.encode()
ENREG = {1: (U["en"], "en"), 2: (U["fr"], "fr"), 3: (U["deux"], "fr2"), 4: (U["deux"], "en2")}
telecharges = []

class FauxClient:
    hote, client_id = "test.yeastarcloud.com", "id"
    def enregistrements(self, page, page_size=100):
        return [{"id": i, "uid": u, "time": f"t{i}", "duration": 30} for i, (u, _) in ENREG.items()] if page == 1 else []
    def telecharger(self, rid):
        telecharges.append(rid); return WAV(ENREG[rid][1]), "audio/wav"
collecte.client = lambda cx: FauxClient()

TEXTES = {"en": ("Hello, what time does the spa open tomorrow? It opens at 9. Thank you, my name is John Smith.", "english"),
          "fr": ("Bonjour, je voudrais réserver une table ce soir et savoir si le parking est gratuit. Pour le parking je ne sais pas.", "french"),
          "fr2": ("Bonjour, je vous passe un collègue anglophone.", "french"),
          "en2": ("Hi, I would like to change my booking AB12CD34, call me back on 06 11 22 33 44.", "english")}
demandes = {"transcriptions": 0, "syntheses": 0, "schema": 0}

def ia_simulee(req: httpx.Request):
    ok(req.headers.get("authorization") == "Bearer cle-de-test", "clé IA envoyée") if demandes["transcriptions"] == 0 else None
    if req.url.path.endswith("/audio/transcriptions"):
        demandes["transcriptions"] += 1
        corps = req.content
        marque = re.search(rb"WAVE(\w+)", corps).group(1).decode()
        texte, langue = TEXTES[marque]
        return httpx.Response(200, json={"text": texte, "language": langue, "duration": 31.6})
    if req.url.path.endswith("/chat/completions"):
        demandes["syntheses"] += 1
        corps = json.loads(req.content)
        if corps.get("response_format", {}).get("type") == "json_schema":
            demandes["schema"] += 1
        donnees = json.loads(corps["messages"][1]["content"])
        tr = donnees["transcription"]
        if "spa" in tr:
            ok(donnees["appels_precedents"] == [], "premier appel du numéro : aucun appel précédent transmis")
            r = {"resume": "Le client John Smith demande l'heure d'ouverture du spa ; réponse : 9 h.", "issue": "Renseigné",
                 "langue": "en", "langues": ["en"],
                 "sujets": [{"code": "nouveau", "libelle": "Horaires du spa", "service": "Réception",
                             "reformulation": "À quelle heure ouvre le spa ?", "repondu": True}]}
        elif "parking" in tr:
            codes = [c["code"] for c in donnees["catalogue"]]
            r = {"resume": "La cliente réserve une table au restaurant et demande si le parking est gratuit.",
                 "issue": "Réservation prise", "langue": "fr", "langues": ["fr"],
                 "sujets": [{"code": "nouveau", "libelle": "Réservation restaurant", "service": "Réception",
                             "reformulation": "Réserver une table ce soir", "repondu": True},
                            {"code": "nouveau", "libelle": "Parking", "service": None,
                             "reformulation": "Le parking est-il gratuit ?", "repondu": False}]}
            ok("horaires_du_spa" in codes, "le catalogue de l'hôtel est transmis au modèle")
        else:
            ok("[Partie 2]" in tr, "deux enregistrements d'un même appel transcrits à la suite")
            av = donnees["appels_precedents"]
            ok(len(av) == 4 and any(p["resume"] and "spa" in p["resume"] for p in av) and any(not p["decroche"] for p in av)
               and "0611" not in json.dumps(av), "appels précédents du même numéro transmis (synthèses, appel manqué), sans le numéro")
            r = {"resume": "Le client veut modifier la réservation AB12CD34, rappel au 06 11 22 33 44.",
                 "issue": "Rappel nécessaire", "ressenti": "Impatient", "a_rappeler": True,
                 "suivi": "Rappeler le client au 06 11 22 33 44 pour modifier sa réservation.", "suivi_service": "Réception",
                 "contexte": "Rappelle après un appel manqué, déjà venu pour les horaires du spa.",
                 "langue": "en", "langues": ["fr", "en"],
                 "sujets": [{"code": "nouveau", "libelle": "Modification de réservation", "service": "Réception",
                             "reformulation": "Modifier la réservation AB12CD34", "repondu": False}]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(r, ensure_ascii=False)}}],
                                         "usage": {"prompt_tokens": 2000, "completion_tokens": 300}})
    return httpx.Response(404)
audio._transport = httpx.MockTransport(ia_simulee)

# ------------------------------------------------------------------ 3. hôtel, PBX, appels
from fastapi.testclient import TestClient
import main
with TestClient(main.app) as app:
    r = app.post("/inscription", data={"nom": "Inès", "email": "ines@hotel-ia.test", "mot_de_passe": "motdepasse1",
                                       "type_espace": "hotel", "nom_espace": "Hôtel IA", "siret": "73282932000074"}, follow_redirects=False)
    ok(r.headers["location"] == "/verifier-email", "inscription : e-mail à vérifier d'abord")
    with db.proprio() as c:      # (les e-mails ne partent pas dans ce test : on vérifie l'adresse directement)
        c.execute("update utilisateurs set email_verifie_le = now() where email = 'ines@hotel-ia.test'")
        hid = c.execute("select id from hotels where nom = 'Hôtel IA'").fetchone()["id"]
    with db.proprio() as c:
        cx = c.execute("insert into pbx_connexions (hotel_id, hote, client_id, secret_chiffre, connecte_le) "
                       "values (%s, 'test.yeastarcloud.com', 'id', %s, now()) returning *", (hid, securite.chiffrer("s"))).fetchone()
        srv = c.execute("insert into services (hotel_id, nom) values (%s, 'Réception') returning id", (hid,)).fetchone()["id"]
        c.execute("insert into postes (connexion_id, hotel_id, numero, service_id) values (%s, %s, '201', %s)", (cx["id"], hid, srv))
        for k, u in U.items():
            repondu = k != "manque"
            collecte.enregistrer_appel(c, cx, hid, {"uid": u, "call_from_number": "0611111111", "call_to_number": "201",
                                                    "call_type": "Inbound", "call_duration": 70},
                                       {"timeline": [{"leg": 1, "call_from_number": "0611111111", "call_to": "Réception<201>",
                                                      "status": "ANSWERED" if repondu else "NO ANSWER",
                                                      "talk_duration": 60 if repondu else 0, "ring_duration": 5}]})

    # Analyse désactivée par défaut : rien ne se passe
    audio.passage()
    with db.proprio() as c:
        ok(c.execute("select count(*) n from traitements_audio").fetchone()["n"] == 0, "analyse désactivée par défaut : aucun traitement")
    r = app.get(f"/h/{hid}/reglages"); ok("Analyser les conversations de cette organisation" in r.text, "réglage visible pour l'administration")
    r = app.post(f"/h/{hid}/reglages", data={"objectif_decroche": "90", "jour_debut": "7", "jour_fin": "22", "transcription": "1"},
                 follow_redirects=False)
    ok(r.status_code == 303, "analyse activée dans les réglages")

    # ------------------------------------------------------------------ 4. passage complet
    res = audio.passage()
    ok(res["traites"] == 3 and res["erreurs"] == 0, f"3 appels analysés ({res})")
    ok(sorted(telecharges) == [1, 2, 3, 4] and demandes["transcriptions"] == 4 and demandes["syntheses"] == 3,
       "4 enregistrements téléchargés et transcrits, 3 synthèses")
    ok(demandes["schema"] == 3, "sortie JSON structurée demandée au modèle")
    with db.proprio() as c:
        tr = {r["uid"]: r for r in c.execute("select a.uid, t.* from traitements_audio t join appels a on a.id = t.appel_id")}
        ok(U["manque"] not in tr, "appel non décroché : pas d'analyse")
        ok(tr[U["sans"]]["statut"] == "attendu", "appel sans enregistrement : encore en attente")
        ok(all(tr[U[k]]["statut"] == "traite" and tr[U[k]]["audio_supprime_le"] for k in ("en", "fr", "deux")),
           "appels traités avec preuve de suppression de l'audio")
        ok(tr[U["deux"]]["secondes_audio"] == 64 and tr[U["deux"]]["fichiers"] == 2, "durée audio cumulée sur 2 fichiers")
        ok(float(tr[U["en"]]["cout_euros"]) > 0, "coût estimé enregistré")
        syn = {r["uid"]: r for r in c.execute("select a.uid, y.* from syntheses y join appels a on a.id = y.appel_id")}
        ok(syn[U["en"]]["resume"] and syn[U["en"]]["issue"] == "Renseigné", "synthèse et issue enregistrées")
        ok("AB12CD34" not in syn[U["deux"]]["resume"] and "06 11" not in syn[U["deux"]]["resume"],
           "synthèse : numéro et code de réservation masqués par le filet de sécurité")
        ok(syn[U["deux"]]["langues"] == ["en", "fr"] and syn[U["en"]]["langue"] == "en", "langues enregistrées")
        cat = {r["libelle"]: r for r in c.execute("select * from sujets_catalogue where hotel_id = %s", (hid,))}
        ok(set(cat) == {"Horaires du spa", "Réservation restaurant", "Parking", "Modification de réservation"}
           and all(x["statut"] == "propose" for x in cat.values()), "nouveaux sujets ajoutés au catalogue (à valider)")
        sj = c.execute("select s.*, k.libelle from sujets s join sujets_catalogue k on k.id = s.sujet_id").fetchall()
        ok(any(s["libelle"] == "Parking" and s["repondu"] is False and s["service_id"] is None for s in sj)
           and any(s["libelle"] == "Horaires du spa" and s["service_id"] == srv for s in sj), "sujets reliés aux services")
        ok(all("AB12CD34" not in (s["extrait"] or "") for s in sj), "reformulations anonymisées")
        # Rien de l'audio ni de la transcription brute en base
        brut = json.dumps([dict(r) for r in c.execute("select * from syntheses")], default=str) + json.dumps(
            [dict(r) for r in c.execute("select * from sujets")], default=str)
        ok("tomorrow" not in brut and "Bonjour, je voudrais" not in brut, "aucune transcription brute en base")

    # Appel ancien remis en file (relance de l'historique), introuvable sur le PBX : « absent » tout de suite
    with db.proprio() as c:
        debut_sans = c.execute("select debut from appels where uid = %s", (U["sans"],)).fetchone()["debut"]
        c.execute("update appels set debut = debut - interval '3 days' where uid = %s", (U["sans"],))
    res = audio.passage()
    ok(res["absents"] == 1 and demandes["transcriptions"] == 4, "appel ancien remis en file sans enregistrement : absent aussitôt")

    # Appel récent sans enregistrement depuis plus de 6 h : passe en « absent »
    with db.proprio() as c:
        c.execute("update appels set debut = %s where uid = %s", (debut_sans, U["sans"]))
        c.execute("update traitements_audio set statut = 'attendu', erreur = null where appel_id = "
                  "(select id from appels where uid = %s)", (U["sans"],))
    res = audio.passage()
    ok(res["absents"] == 0, "appel récent sans enregistrement : encore en attente")
    with db.proprio() as c:
        c.execute("update traitements_audio set cree_le = now() - interval '7 hours' where statut = 'attendu'")
    res = audio.passage()
    ok(res["absents"] == 1 and demandes["transcriptions"] == 4, "appel sans enregistrement après 6 h : absent, rien de refacturé")

    # Erreur de l'IA : l'appel est retenté plus tard, sans bloquer
    with db.proprio() as c:
        c.execute("update traitements_audio set statut = 'attendu' where appel_id = (select id from appels where uid = %s)", (U["fr"],))
    audio._transport = httpx.MockTransport(lambda req: httpx.Response(401))
    res = audio.passage()
    with db.proprio() as c:
        t = c.execute("select t.* from traitements_audio t join appels a on a.id = t.appel_id where a.uid = %s", (U["fr"],)).fetchone()
    ok(res["erreurs"] == 1 and t["statut"] == "erreur" and t["essais"] == 1 and "Clé IA refusée" in t["erreur"],
       "clé refusée : erreur notée, appel retenté plus tard")
    with db.proprio() as c:
        c.execute("update traitements_audio set statut = 'traite' where id = %s", (t["id"],))
    audio._transport = httpx.MockTransport(ia_simulee)

    # Plafond journalier
    config.IA_MAX_MINUTES_JOUR = 0
    with db.proprio() as c:
        c.execute("update traitements_audio set statut = 'attendu' where appel_id = (select id from appels where uid = %s)", (U["en"],))
    n = demandes["transcriptions"]
    audio.passage()
    ok(demandes["transcriptions"] == n, "plafond journalier atteint : aucune transcription")
    config.IA_MAX_MINUTES_JOUR = 600
    audio.passage()
    ok(demandes["transcriptions"] == n + 1, "sous le plafond : l'analyse reprend")

    # Refus du service (HTTP 400) : motif gardé ; un fichier vide est sauté ; un fichier refusé n'empêche pas les autres
    refus = httpx.MockTransport(lambda req: httpx.Response(400, json={"error": {"message": "Audio file is too short. Minimum audio length is 0.1 seconds."}}))
    with httpx.Client(transport=refus) as h_:
        try:
            ia.transcrire(WAV("en"), "audio/wav", h_); ok(False, "refus attendu")
        except ia.ErreurIA as e:
            ok("HTTP 400" in str(e) and "too short" in str(e) and e.definitif, "refus 400 : motif du service gardé, pas de nouvel essai")
    import struct
    vide = b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", 1600) + b"\0" * 1600
    ok(audio.duree_audio(vide, "audio/wav", {}) < 1 and audio.duree_audio(WAV("en"), "audio/wav", {"duration": 30}) == 30, "durée lue dans l'en-tête WAV")
    class ClientMixte(FauxClient):
        def telecharger(self, rid):
            return (vide, "audio/wav") if rid == 98 else (WAV("refus") if rid == 99 else WAV("fr"), "audio/wav")
    def ia_mixte(req):
        if req.url.path.endswith("/audio/transcriptions") and b"WAVErefus" in req.content:
            return httpx.Response(400, json={"error": {"message": "Invalid file format."}})
        return ia_simulee(req)
    with httpx.Client(transport=httpx.MockTransport(ia_mixte)) as h_, db.proprio() as c:
        t_ = dict(c.execute("select t.id, t.appel_id, t.hotel_id from traitements_audio t join appels a on a.id = t.appel_id where a.uid = %s", (U["fr"],)).fetchone())
        n = demandes["transcriptions"]
        s_ = audio.analyser(ClientMixte(), t_, [{"id": 98}, {"id": 99}, {"id": 2}], h_)
        ok(demandes["transcriptions"] == n + 1 and "parking" in s_["resume"], "fichier vide sauté, fichier refusé ignoré, le reste analysé")
        try:
            audio.analyser(ClientMixte(), t_, [{"id": 99}], h_); ok(False, "refus attendu")
        except ia.ErreurIA as e:
            ok("Invalid file format" in str(e), "seul fichier refusé : l'appel passe en échec avec le motif")

    with db.proprio() as c:
        y = c.execute("select y.* from syntheses y join appels a on a.id = y.appel_id where a.uid = %s", (U["deux"],)).fetchone()
        y_fr = c.execute("select y.* from syntheses y join appels a on a.id = y.appel_id where a.uid = %s", (U["fr"],)).fetchone()
    ok(y["ressenti"] == "Impatient" and y["a_rappeler"] and y["suivi_service"] == "Réception" and "06 11" not in y["suivi"]
       and "appel manqué" in y["contexte"], "synthèse enrichie : ressenti, suivi anonymisé, lien avec les appels précédents")
    ok(y_fr["ressenti"] is None and y_fr["a_rappeler"] is False and y_fr["contexte"] is None,
       "réponse sans les nouveaux champs : valeurs vides, pas d'erreur")

    # ------------------------------------------------------------------ 5. pages et tableau de bord
    r = app.get(f"/h/{hid}/journal")
    ok("5e appel de la journée" in r.text and "Premier appel" in r.text, "journal : contexte de l'appelant (n-ième appel, premier appel)")
    ok("☎ À rappeler · Réception" in r.text and "Impatient" in r.text and "Rappelle après un appel manqué" in r.text
       and "Réservation prise" in r.text, "journal : résultat, ressenti, suivi et lien avec les appels précédents")
    ok('class="etape repond">Réception · répondu' in r.text and 'class="etape rate">Réception · pas décroché' in r.text,
       "journal : parcours en étapes (répondu, pas décroché)")
    ok('class="tuile sel"' in r.text and "filtre=rappeler" in r.text, "journal : tuiles et filtres")
    r = app.get(f"/h/{hid}/journal?filtre=rappeler")
    ok(r.text.count('<article class="appel') == 1 and "modifier la réservation" in r.text, "filtre « À rappeler » : un seul appel")
    r = app.get(f"/h/{hid}/journal?q=PARKING")
    ok(r.text.count('<article class="appel') == 1 and "parking" in r.text and "1 appel(s) sur 5" in r.text, "recherche dans le journal (casse ignorée)")
    r = app.get(f"/h/{hid}/journal?q=introuvable")
    ok("Aucun appel ne correspond" in r.text, "recherche sans résultat")
    with db.proprio() as c:
        id_deux = c.execute("select id from appels where uid = %s", (U["deux"],)).fetchone()["id"]
    r = app.get(f"/h/{hid}/journal/appel/{id_deux}")
    ok(r.status_code == 200 and "<b>5</b>appels" in r.text and r.text.count("<li") == 5 and "Sans réponse" in r.text
       and "Rappelle après un appel manqué" in r.text, "fiche du client : ses 5 appels et le résumé")
    ok(r.text.count('aria-current="true"') == 1 and "● affiché" in r.text, "fiche du client : l'appel affiché est repéré")
    ok('class="boite depart"' in r.text and 'class="boite repond"' in r.text and "Fin de l&#39;appel" in r.text
       and 'volet-schema' in r.text, "parcours de l'appel en schéma")
    r = app.get(f"/h/{hid}/journal?appel={id_deux}")
    ok('id="volet-detail">' in r.text and "Fiche du client" in r.text and "avec-detail" in r.text,
       "appel ouvert directement par l'adresse")
    ok('id="volet-detail">' in app.get(f"/h/{hid}/journal?fil={id_deux}").text, "ancien lien ?fil= : toujours valable")
    r = app.get(f"/h/{hid}/journal.csv")
    ok("Résultat;Ressenti;À rappeler;Suivi" in r.text and "Impatient;oui;Réception" in r.text, "export CSV avec les nouveaux champs")
    r = app.get(f"/h/{hid}")
    ok("Le client veut modifier la réservation" in r.text and "Pas d'enregistrement pour cet appel" in r.text, "synthèse affichée dans les derniers appels")
    r = app.get(f"/h/{hid}/reglages")
    ok("appel(s) analysé(s)" in r.text and "€ HT" in r.text, "consommation du mois affichée")
    s = app.get(f"/h/{hid}/stats.json?periode=7j&comparer=non&type=entrants").json()
    cartes = {c["id"]: c for c in s["cartes"]}
    ok(cartes["cv-tuiles"]["ok"] and cartes["cv-tuiles"]["donnees"]["tuiles"][0]["valeur"] == 3, "Conversationnel : 3 appels analysés")
    ok(cartes["cv-sujets"]["ok"] and len(cartes["cv-sujets"]["donnees"]["categories"]) == 4, "Conversationnel : sujets les plus fréquents")
    ok(cartes["cv-sans-reponse"]["ok"] and cartes["cv-sans-reponse"]["donnees"]["total"] == 2, "Conversationnel : questions sans réponse")
    ok(cartes["cv-issues"]["ok"] and cartes["cv-exemples"]["ok"] and cartes["cv-nouveaux"]["ok"], "Conversationnel : issues, exemples, nouveaux sujets")
    ok(cartes["ml-langues"]["ok"] and set(cartes["ml-langues"]["donnees"]["categories"]) == {"Anglais", "Français"},
       "Multilingue : répartition des langues")
    ok(cartes["ml-bascule"]["ok"] and cartes["ml-bascule"]["donnees"]["total"] == 1, "Multilingue : appel passé d'une langue à l'autre")
    ok(not cartes["cv-longs"]["ok"] and "3 appels" in cartes["cv-longs"]["manque"], "carte sans assez de données : explique ce qui manque")

    # Un autre compte ne voit rien (RLS) ; un hôtel sans analyse affiche l'invitation à l'activer
    with db.web(None) as c:
        ok(c.execute("select count(*) n from syntheses").fetchone()["n"] == 0, "synthèses invisibles sans compte (RLS)")
    autre = TestClient(main.app)
    r = autre.post("/inscription", data={"nom": "Paul", "email": "paul@autre.test", "mot_de_passe": "motdepasse1",
                                         "type_espace": "hotel", "nom_espace": "Autre", "siret": "73282932000074"}, follow_redirects=False)
    with db.proprio() as c:
        c.execute("update utilisateurs set email_verifie_le = now() where email = 'paul@autre.test'")
        hid2 = c.execute("select id from hotels where nom = 'Autre'").fetchone()["id"]
    ok(autre.get(f"/h/{hid}/stats.json").status_code == 403, "pas d'accès au tableau d'un autre hôtel")
    ok(autre.get(f"/h/{hid}/journal/fil/{id_deux}", follow_redirects=False).status_code in (303, 403, 404),
       "pas d'accès au fil d'un client d'un autre hôtel")
    with db.proprio() as c:
        s2 = stats.calculer(c, hid2, "7j")
    ok("Activez l'analyse" in next(c for c in s2["cartes"] if c["id"] == "cv-tuiles")["manque"], "hôtel sans analyse : invitation à l'activer")
print("Tous les tests sont passés.")
