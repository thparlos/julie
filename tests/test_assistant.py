"""Assistant (bulle en bas à droite) : compréhension des demandes, propositions signées, confirmation, droits,
appels d'outils du modèle (simulé). Base de test : PostgreSQL local sur le port 5499 (schéma 0001 à 0023)."""
import json, os, sys, types
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import httpx
import emails
mails = []
emails.envoyer = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces))
emails.envoyer_suivi = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces)) or None
from fastapi.testclient import TestClient
import assistant, config, db, main, securite

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ lecteur simple (sans IA)
a = assistant.comprendre_envoi("j'ai besoin d'un cr envoyé par mail tout les lundi pour avoir les conversations etc")
ok(a and a["frequence"] == "hebdo" and a["jour_semaine"] == "lundi" and a["couverture"] == "semaine", "« un cr par mail tous les lundis » compris")
a = assistant.comprendre_envoi("envoie un rapport chaque mois à compta@hotel.test et dg@hotel.test à 9h30")
ok(a["frequence"] == "mensuel" and a["heure"] == "09:30" and a["destinataires"] == ["compta@hotel.test", "dg@hotel.test"], "mensuel, heure et adresses")
ok(assistant.comprendre_envoi("je voudrais recevoir le bilan tous les jours")["frequence"] == "quotidien", "quotidien")
ok(assistant.comprendre_envoi("inviter un collègue") is None, "pas une demande d'envoi")

# ------------------------------------------------------------------ données
db.ouvrir()
with db.proprio() as c:
    for e in ("asst-admin@hotel.test", "asst-integ@hotel.test", "asst-autre@hotel.test"):
        c.execute("delete from utilisateurs where email = %s", (e,))
    c.execute("delete from hotels where nom in ('Hôtel Assistant', 'Autre Hôtel')")
    u = {e: c.execute("insert into utilisateurs (email, nom, email_verifie_le) values (%s, %s, now()) returning id",
                      (e, e.split("@")[0])).fetchone()["id"]
         for e in ("asst-admin@hotel.test", "asst-integ@hotel.test", "asst-autre@hotel.test")}
    hid = str(c.execute("insert into hotels (nom) values ('Hôtel Assistant') returning id").fetchone()["id"])
    autre = str(c.execute("insert into hotels (nom) values ('Autre Hôtel') returning id").fetchone()["id"])
    for e, h, r in (("asst-admin@hotel.test", hid, "{administration,consultation}"),
                    ("asst-integ@hotel.test", hid, "{integration}"), ("asst-autre@hotel.test", autre, "{administration,consultation}")):
        c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, %s)", (h, u[e], r))


def client(email):
    t = TestClient(main.app)
    t.cookies.set(securite.COOKIE, securite.creer_session(u[email]))
    return t


def nb_programmes():
    with db.proprio() as c:
        return c.execute("select count(*) n from comptes_rendus_programmes where hotel_id = %s", (hid,)).fetchone()["n"]


with TestClient(main.app):
    adm, integ, autre_c = client("asst-admin@hotel.test"), client("asst-integ@hotel.test"), client("asst-autre@hotel.test")
    page = adm.get(f"/h/{hid}").text
    ok('id="assistant"' in page and "/static/assistant.js" in page and "Recevoir un compte rendu" in page, "bulle présente sur les pages de l'organisation")
    ok('id="assistant"' not in integ.get(f"/h/{hid}/integration").text, "rôle Intégration seul (prestataire invité pour le standard) : pas de bulle")

    dire = lambda cl, texte, h=hid: cl.post(f"/h/{h}/assistant", json={"messages": [{"role": "user", "content": texte}]})
    config.IA_ACTIVE = False
    r = dire(adm, "j'ai besoin d'un cr envoyé par mail tout les lundi pour avoir les conversations etc")
    rep = r.json()
    ok(r.status_code == 200 and len(rep["propositions"]) == 1, "sans IA : envoi programmé proposé")
    p = rep["propositions"][0]
    det = {d["nom"]: d["valeur"] for d in p["details"]}
    ok(det["Quand"] == "Chaque lundi à 8 h" and det["Destinataires"] == "asst-admin@hotel.test" and "conversations" in det["Contenu"],
       "proposition : chaque lundi à 8 h, à l'adresse de la personne, compte rendu complet avec conversations")
    ok(nb_programmes() == 0, "rien n'est enregistré avant la confirmation")
    ok(autre_c.post(f"/h/{autre}/assistant/confirmer", json={"jeton": p["jeton"]}).status_code == 400, "jeton refusé pour une autre personne")
    ok(integ.post(f"/h/{hid}/assistant/confirmer", json={"jeton": p["jeton"]}).status_code == 403, "rôle Intégration seul : confirmation refusée")
    ok(adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": p["jeton"][:-3] + "abc"}).status_code == 400, "jeton modifié refusé")
    r = adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": p["jeton"]})
    ok(r.status_code == 200 and r.json()["ok"] and "Premier envoi le" in r.json()["texte"] and r.json()["lien"]["url"].endswith("/rapports/automatiques"), "confirmation : envoi programmé")
    with db.proprio() as c:
        prog = c.execute("select * from comptes_rendus_programmes where hotel_id = %s", (hid,)).fetchone()
    ok(prog["frequence"] == "hebdo" and prog["jour"] == 0 and prog["heure"] == 8 and list(prog["destinataires"]) == ["asst-admin@hotel.test"]
       and prog["modele"] == "complet" and prog["couverture"] == "semaine" and str(prog["cree_par"]) == str(u["asst-admin@hotel.test"]), "programme enregistré comme depuis le formulaire")
    ok("Chaque lundi à 8 h" in adm.get(f"/h/{hid}/rapports/automatiques").text, "visible dans Analyses automatiques")
    ok(adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": p["jeton"]}).status_code == 400 and nb_programmes() == 1, "pas de double confirmation")

    rep = dire(adm, "comment inviter un collègue ?").json()
    ok(rep["liens"] and rep["liens"][0]["url"] == f"/h/{hid}/membres" and not rep["propositions"], "navigation : Équipe et accès")
    ok(dire(integ, "je veux un compte rendu par mail tous les lundis").status_code == 403, "rôle Intégration seul : assistant refusé")
    ok(adm.post(f"/h/{hid}/assistant", data={"messages": "x"}).status_code == 422, "JSON obligatoire (pas de formulaire d'un autre site)")
    ok(TestClient(main.app).post(f"/h/{hid}/assistant", json={"messages": []}).status_code == 401, "non connecté : refusé")
    ok(autre_c.post(f"/h/{hid}/assistant", json={"messages": [{"role": "user", "content": "x"}]}).status_code == 403, "autre organisation : refusé")

    # ------------------------------------------------------------------ modèle simulé avec appels d'outils
    vus = []
    reponses = []

    def ia_sim(req):
        corps = json.loads(req.content)
        vus.append(corps)
        return httpx.Response(200, json={"choices": [{"message": reponses.pop(0)}], "usage": {"prompt_tokens": 900, "completion_tokens": 60}})

    def outil(nom, **args):
        return {"role": "assistant", "content": "", "tool_calls": [{"id": f"t{len(vus)}", "type": "function",
                "function": {"name": nom, "arguments": json.dumps(args)}}]}

    assistant.httpx = types.SimpleNamespace(Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(ia_sim)), HTTPError=httpx.HTTPError)
    config.IA_ACTIVE = True
    try:
        reponses[:] = [outil("programmer_envoi", frequence="hebdo", jour_semaine="vendredi", heure="17:30", modele="personnalise",
                             demande="Les appels manqués de la semaine et leurs créneaux.", destinataires=["dg@hotel.test", "pas une adresse"],
                             telephones=["Inconnu"]),
                       {"role": "assistant", "content": "Vérifiez et confirmez ci-dessous."}]
        rep = adm.post(f"/h/{hid}/assistant", json={"messages": [{"role": "user", "content": "Envoie au DG chaque vendredi soir les appels manqués"}]}).json()
        ok(vus[0]["tools"] and any(t["function"]["name"] == "programmer_envoi" for t in vus[0]["tools"])
           and "asst-admin@hotel.test" in vus[0]["messages"][0]["content"] and "Hôtel Assistant" in vus[0]["messages"][0]["content"], "le modèle reçoit les outils et le contexte")
        ok(vus[1]["messages"][-1]["role"] == "tool" and "proposition_affichee" in vus[1]["messages"][-1]["content"], "résultat de l'outil renvoyé au modèle")
        det = {d["nom"]: d["valeur"] for d in rep["propositions"][0]["details"]}
        ok(rep["texte"] == "Vérifiez et confirmez ci-dessous." and det["Quand"] == "Chaque vendredi à 17 h30" and det["Destinataires"] == "dg@hotel.test"
           and "Téléphones" not in det and "appels manqués" in det["Contenu"], "proposition du modèle validée (adresse invalide et téléphone inconnu écartés)")
        r = adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": rep["propositions"][0]["jeton"]}).json()
        with db.proprio() as c:
            p2 = c.execute("select * from comptes_rendus_programmes where hotel_id = %s and modele = 'personnalise'", (hid,)).fetchone()
        ok(r["ok"] and p2 and p2["jour"] == 4 and (p2["heure"], p2["minute"]) == (17, 30) and p2["demande"].startswith("Les appels manqués"), "analyse personnalisée programmée")

        # lister puis supprimer
        vus.clear()
        reponses[:] = [outil("lister_envois"), outil("modifier_envoi", id=p2["id"], action="supprimer"),
                       {"role": "assistant", "content": "Confirmez la suppression ci-dessous."}]
        rep = adm.post(f"/h/{hid}/assistant", json={"messages": [{"role": "user", "content": "supprime l'envoi du vendredi"}]}).json()
        ok(str(p2["id"]) in vus[1]["messages"][-1]["content"] and rep["propositions"][0]["danger"], "le modèle liste les envois, la suppression est signalée comme risquée")
        r = adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": rep["propositions"][0]["jeton"]}).json()
        ok(r["ok"] and nb_programmes() == 1, "envoi supprimé après confirmation")

        # chiffres et navigation
        vus.clear()
        reponses[:] = [outil("chiffres_cles", periode="7j"), outil("ouvrir_page", page="nouvelle_analyse", question="Pourquoi des appels manqués ?"),
                       {"role": "assistant", "content": "Aucun appel reçu ces 7 derniers jours, appelez le 0612345678."}]
        rep = adm.post(f"/h/{hid}/assistant", json={"messages": [{"role": "user", "content": "combien d'appels manqués ?"}]}).json()
        ok('"appels_recus": 0' in vus[1]["messages"][-1]["content"], "chiffres clés lus pour le modèle")
        ok(rep["liens"][0]["url"].startswith(f"/h/{hid}/rapports/analyse?q=Pourquoi") and "0612345678" not in rep["texte"], "bouton vers Nouvelle analyse pré-remplie, numéro masqué")

        # appels de la semaine : 1 décroché, 3 manqués (iPhone seul, Accueil puis iPhone, raccroché à l'accueil vocal)
        from datetime import datetime as _dt, timedelta as _td
        import comptes_rendus as _cr
        quand = _cr.maintenant_local("Europe/Paris") - _td(minutes=30)
        with db.proprio() as c:
            sv = {n: c.execute("insert into services (hotel_id, nom) values (%s, %s) returning id", (hid, n)).fetchone()["id"]
                  for n in ("iPhone réception", "Accueil")}
            for k, legs in enumerate([[("Accueil", True)], [("iPhone réception", False)],
                                      [("Accueil", False), ("iPhone réception", False)], []]):
                aid = c.execute("insert into appels (hotel_id, uid, debut, type, statut_final, duree_s) values (%s, %s, %s, 'Inbound', %s, 0) returning id",
                                (hid, f"asst-{k}", quand, "ANSWERED" if k == 0 else "NO ANSWER")).fetchone()["id"]
                for i, (nom_s, dec) in enumerate(legs):
                    c.execute("insert into etapes (appel_id, numero, heure, vers_numero, statut, conversation_s, sonnerie_s, messagerie, decroche_humain, service_id) "
                              "values (%s, %s, %s, '201', %s, %s, 20, false, %s, %s)",
                              (aid, i + 1, quand, "ANSWERED" if dec else "NO ANSWER", 60 if dec else 0, dec, sv[nom_s]))

        d, f, lib = assistant.bornes_chiffres({"periode": "semaine"}, "Europe/Paris")
        ok(d.weekday() == 0 and d.hour == 0 and lib.startswith("Cette semaine"), "« cette semaine » = depuis lundi")
        d, f, lib = assistant.bornes_chiffres({"jours": 10}, "Europe/Paris")
        ok(round((f - d).total_seconds() / 86400) == 10 and lib == "10 derniers jours", "« les 10 derniers jours »")
        d, f, lib = assistant.bornes_chiffres({"du": "2026-12-01", "au": "2026-12-05"}, "Europe/Paris")
        ok((d, f) == (_dt(2026, 12, 1), _dt(2026, 12, 6)), "dates du/au, dernier jour inclus")

        # 1er message : chiffres de la semaine, la réponse rapporte les données lues
        vus.clear()
        reponses[:] = [outil("chiffres_cles", periode="semaine"),
                       {"role": "assistant", "content": "3 appels manqués cette semaine, dont 2 ont sonné sur l'iPhone réception."}]
        h = [{"role": "user", "content": "Combien d'appels manqués cette semaine ?"}]
        rep = adm.post(f"/h/{hid}/assistant", json={"messages": h}).json()
        lu = json.loads(vus[1]["messages"][-1]["content"])
        tel = {x["nom"]: x for x in lu["par_telephone"]}
        ok(lu["appels_manques"] == 3 and tel["iPhone réception"]["appels_manques_qui_y_ont_sonne"] == 2
           and tel["Accueil"]["appels_manques_qui_y_ont_sonne"] == 1 and lu["appels_manques_sans_sonner_sur_un_telephone"] == 1,
           "manqués par téléphone et manqués qui n'ont sonné nulle part")
        ok(lu["periode"].startswith("Cette semaine"), "période nommée dans les chiffres")
        ok(rep["memo"] and rep["memo"][0]["outil"] == "chiffres_cles" and rep["memo"][0]["resultat"]["appels_manques"] == 3,
           "la réponse rapporte les chiffres lus (gardés par le navigateur)")

        # 2e message « et le dernier ? » : le modèle retrouve les chiffres de sa réponse précédente
        vus.clear()
        reponses[:] = [{"role": "assistant", "content": "Le 3e appel manqué a raccroché avant de sonner sur un téléphone."}]
        h += [{"role": "assistant", "content": rep["texte"], "memo": rep["memo"]}, {"role": "user", "content": "et le dernier ?"}]
        rep2 = adm.post(f"/h/{hid}/assistant", json={"messages": h}).json()
        systeme = vus[0]["messages"][0]["content"]
        ok("Données déjà lues" in systeme and '"appels_manques_sans_sonner_sur_un_telephone": 1' in systeme
           and "réponse n°1" in systeme, "au message suivant, le modèle a les chiffres de sa réponse précédente")
        ok("« et les 10 ? »" in systeme and "pas une durée" in systeme, "consigne : suivre la conversation")
        ok(rep2["memo"] == [], "pas de nouvelles données lues, pas de memo")
        # données trafiquées ou inconnues écartées
        mauvais = [{"outil": "programmer_envoi", "args": {}, "resultat": {"x": 1}}, {"outil": "chiffres_cles", "resultat": "texte"},
                   {"outil": "chiffres_cles", "args": {}, "resultat": {"y": "z" * 9900}}]
        ok(assistant.nettoyer_memo(mauvais) == [] and assistant.nettoyer_memo("x") == [], "données renvoyées par le navigateur filtrées")

        # service IA en panne : le lecteur simple prend le relais
        assistant.httpx = types.SimpleNamespace(Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))), HTTPError=httpx.HTTPError)
        rep = dire(adm, "un compte rendu par mail chaque mardi à 7h").json()
        ok(rep["propositions"] and {d["nom"]: d["valeur"] for d in rep["propositions"][0]["details"]}["Quand"] == "Chaque mardi à 7 h", "IA indisponible : lecteur simple")
    finally:
        config.IA_ACTIVE = False
        assistant.httpx = httpx

    # envoi immédiat
    with db.proprio() as c:
        moi = c.execute("select id, email, nom from utilisateurs where email = 'asst-admin@hotel.test'").fetchone()
    env = main._env_assistant(moi, {"roles": ["administration", "consultation"], "h": main.hotel(hid)}, hid)
    p = assistant.preparer("envoyer_compte_rendu", {"periode": "7j", "destinataires": ["dg@hotel.test"]}, env)
    n = len(mails)
    r = adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": p["jeton"]}).json()
    ok(r["ok"] and mails[n][0] == "dg@hotel.test" and mails[n][3][0][1][:4] == b"%PDF" and "/documents/" in r["lien"]["url"], "compte rendu généré et envoyé tout de suite")

print("Tous les tests de l'assistant sont passés.")
