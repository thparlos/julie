"""Alertes et comptes rendus synthétiques : alertes par défaut, détection confirmée, cloche, e-mail avec PDF, nuit,
un e-mail par jour, retour à la normale, destinataires, alertes sur mesure (page et assistant), verdict des comptes
rendus. Base de test : PostgreSQL local sur le port 5499 (schéma 0001 à 0025), sur une base neuve."""
import json, os, random, sys
from datetime import datetime, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import emails
mails = []
emails.envoyer = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces))
emails.envoyer_suivi = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces)) or None
from fastapi.testclient import TestClient
import alertes, assistant, comptes_rendus as cr, db, main, securite

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ phrases des alertes sur mesure
tels = ["Réception", "Réservations", "Restaurant"]
r = alertes.comprendre("Préviens-moi si les Réservations passent sous 80 % de décroché", tels)
ok(r and r["indicateur"] == "decroche" and r["comparaison"] == "sous" and r["seuil"] == 80 and r["cibles"] == ["Réservations"], "« Réservations sous 80 % de décroché » compris")
r = alertes.comprendre("si la réception rate plus de 10 appels dans la matinée", tels)
ok(r and r["indicateur"] == "perdus" and r["seuil"] == 10 and r["fenetre"] == "4h" and r["cibles"] == ["Réception"], "« la réception rate plus de 10 appels dans la matinée » compris")
r = alertes.comprendre("Préviens-moi si quelqu'un appelle pour une annulation de groupe", tels)
ok(r and r["indicateur"] == "sujet" and "annulation de groupe" in r["mot"], "sujet repéré dans les conversations")
r = alertes.comprendre("si l'attente dépasse 1 minute", tels)
ok(r and r["indicateur"] == "attente" and r["seuil"] == 60, "attente en minutes ramenée en secondes")
ok(alertes.comprendre("préviens-moi quand ça ne va pas", tels) is None, "phrase vague : pas d'alerte sur mesure (les alertes par défaut suffisent)")

# ------------------------------------------------------------------ données : 10 semaines d'appels
db.ouvrir()
M = (datetime.now() - timedelta(days=1)).replace(hour=16, minute=10, second=0, microsecond=0)   # « maintenant » de l'essai


def semer(c, nom, panne):
    """Un hôtel, 4 téléphones, des appels réguliers ; panne=True : les Réservations décrochent 1 appel sur 3 le jour M."""
    random.seed(nom)
    c.execute("delete from hotels where nom = %s", (nom,))
    hid = c.execute("insert into hotels (nom, objectif_decroche) values (%s, 85) returning id", (nom,)).fetchone()["id"]
    c.execute("insert into pbx_connexions (hotel_id, hote, client_id, connecte_le) values (%s, 'x.yeastarcloud.com', 'c', now())", (hid,))
    svc = {s: c.execute("insert into services (hotel_id, nom, objectif_decroche) values (%s, %s, 85) returning id",
                        (hid, s)).fetchone()["id"] for s in ("Réception", "Réservations", "Restaurant", "Direction")}
    jour, n = (M - timedelta(weeks=10)).replace(hour=0, minute=10), 0
    lignes_a, lignes_e = [], []
    while jour <= M:
        for h in range(8, 20):
            for _ in range(random.randint(4, 6)):
                t = jour.replace(hour=h, minute=random.randint(0, 59))
                if t >= M:
                    continue
                s = random.choices(list(svc), weights=[45, 35, 13, 7])[0]
                dec = random.random() < (0.34 if panne and s == "Réservations" and t.date() == M.date() else 0.93)
                n += 1
                lignes_a.append((hid, f"{nom}-{n}", t, "ANSWERED" if dec else "NO ANSWER", 90 if dec else 0, f"e{random.randint(1, 3000)}"))
                lignes_e.append((t, s, dec))
        jour += timedelta(days=1)
    ids = [x["id"] for x in c.execute("insert into appels (hotel_id, uid, debut, type, statut_final, duree_s, origine_empreinte) "
                                      "select * from unnest(%s::uuid[], %s::text[], %s::timestamp[], array_fill('Inbound'::text, array[%s]), "
                                      "%s::text[], %s::int[], %s::text[]) returning id",
                                      ([a[0] for a in lignes_a], [a[1] for a in lignes_a], [a[2] for a in lignes_a], len(lignes_a),
                                       [a[3] for a in lignes_a], [a[4] for a in lignes_a], [a[5] for a in lignes_a])).fetchall()]
    c.execute("insert into etapes (appel_id, numero, heure, vers_numero, statut, conversation_s, sonnerie_s, messagerie, decroche_humain, service_id) "
              "select * from unnest(%s::bigint[], array_fill(1, array[%s]), %s::timestamp[], array_fill('201'::text, array[%s]), %s::text[], "
              "%s::int[], %s::int[], array_fill(false, array[%s]), %s::bool[], %s::bigint[])",
              (ids, len(ids), [e[0] for e in lignes_e], len(ids), ["ANSWERED" if e[2] else "NO ANSWER" for e in lignes_e],
               [90 if e[2] else 0 for e in lignes_e], [10 if e[2] else 30 for e in lignes_e], len(ids), [e[2] for e in lignes_e],
               [svc[e[1]] for e in lignes_e]))
    return str(hid)


with db.proprio() as c:
    for e in ("al-admin@hotel.test", "al-consult@hotel.test"):
        c.execute("delete from utilisateurs where email = %s", (e,))
    u = {e: c.execute("insert into utilisateurs (email, nom, email_verifie_le) values (%s, %s, now()) returning id",
                      (e, e.split("@")[0])).fetchone()["id"] for e in ("al-admin@hotel.test", "al-consult@hotel.test")}
    hid = semer(c, "Hôtel Alerte", True)
    calme = semer(c, "Hôtel Calme", False)
    for h_ in (hid, calme):
        c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{administration,consultation}')", (h_, u["al-admin@hotel.test"]))
    c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{consultation}')", (hid, u["al-consult@hotel.test"]))


def client(email):
    t = TestClient(main.app)
    t.cookies.set(securite.COOKIE, securite.creer_session(u[email]))
    return t


def verifier(h_id, m=M):
    with db.proprio() as c:
        h = c.execute("select * from hotels where id = %s", (h_id,)).fetchone()
        return alertes.verifier(c, h, m)


def vieillir(h_id, champ="vu_le"):
    with db.proprio() as c:
        c.execute(f"update alertes_evenements set {champ} = {champ} - interval '15 minutes' where hotel_id = %s and {champ} is not null", (h_id,))


with TestClient(main.app):
    adm, cons = client("al-admin@hotel.test"), client("al-consult@hotel.test")
    # ------------------------------------------------------------------ alertes par défaut, page
    r = adm.get(f"/h/{hid}/alertes")
    ok(r.status_code == 200 and "Ce que CallPlot surveille" in r.text and "Qui reçoit les alertes" in r.text and "Vos alertes sur mesure" in r.text, "page Alertes")
    ok(f'href="/h/{hid}/alertes"' in r.text, "entrée Alertes dans le menu")
    with db.proprio() as c:
        regles = {x["type"]: x for x in alertes.regles(c, hid)}
        dest = alertes.destinataires(c, hid)
    ok(len(regles) == 6 and {t for t, x in regles.items() if x["actif"]} == {"standard_muet", "decroche", "perdus", "rappels"}, "activées par défaut : 4 alertes essentielles, 2 proposées éteintes")
    ok(regles["decroche"]["email"] and regles["standard_muet"]["email"] and not regles["perdus"]["email"], "e-mail par défaut pour les 2 alertes graves")
    ok({d["email"]: (d["cloche"], d["par_email"]) for d in dest} == {"al-admin@hotel.test": (True, True), "al-consult@hotel.test": (True, False)},
       "destinataires par défaut : cloche pour tous, e-mail pour l'administration")

    # ------------------------------------------------------------------ détection confirmée en deux passages
    n_mails = len(mails)
    ok(verifier(hid)["ouvertes"] == 0, "première détection : alerte candidate, personne n'est dérangé")
    with db.proprio() as c:
        cand = c.execute("select * from alertes_evenements where hotel_id = %s", (hid,)).fetchall()
    ok(any(e["statut"] == "candidat" and e["telephone"] == "Réservations" and e["type"] == "decroche" for e in cand) and len(mails) == n_mails,
       "chute du décroché des Réservations repérée")
    ok(verifier(hid)["ouvertes"] == 0, "deuxième passage trop tôt : toujours candidate")
    vieillir(hid)
    ok(verifier(hid)["ouvertes"] >= 1, "confirmée au passage suivant : alerte ouverte")
    with db.proprio() as c:
        ev = c.execute("select * from alertes_evenements where hotel_id = %s and type = 'decroche' and statut = 'ouvert'", (hid,)).fetchone()
        cloche = c.execute("select * from notifications where utilisateur_id = %s and cle = %s", (u["al-consult@hotel.test"], f"alerte-{ev['id']}")).fetchone()
        doc = c.execute("select * from documents where id = %s", (ev["document_id"],)).fetchone()
    ok("Réservations" in ev["titre"] and "%" in ev["texte"] and "habituellement" in ev["texte"], f"titre et texte clairs : « {ev['titre']} »")
    ok(cloche and cloche["lien"] == f"/h/{hid}/alertes#alerte-{ev['id']}", "cloche pour les membres")
    m_alerte = [m for m in mails[n_mails:] if ev["titre"] in m[1]]
    ok(len(m_alerte) == 1 and m_alerte[0][0] == "al-admin@hotel.test" and m_alerte[0][3][0][1][:4] == b"%PDF", "e-mail avec le PDF de l'alerte, à l'administration seulement")
    ok(doc and doc["genre"] == "alerte" and len(ev["contenu"]["graphiques"]) == 2 and ev["contenu"]["a_retenir"], "alerte rangée dans les documents, avec comparaison aux semaines précédentes et un point à retenir")
    p = adm.get(f"/h/{hid}/alertes/{ev['id']}/pdf")
    ok(p.headers["content-type"] == "application/pdf" and p.content.count(b"/Type /Page\n") + len(__import__("re").findall(rb"/Type /Page\b(?!s)", p.content)) >= 1, "PDF de l'alerte téléchargeable")
    ok(adm.get(f"/h/{hid}/documents/{doc['id']}/pdf").content[:4] == b"%PDF", "PDF aussi depuis Documents générés")
    ok("Alerte" in adm.get(f"/h/{hid}/rapports/documents", params={"genre": "alerte"}).text, "filtre Alertes dans Documents générés")
    r = adm.get(f"/h/{hid}/documents/{doc['id']}", follow_redirects=False)
    ok(r.status_code == 303 and f"#alerte-{ev['id']}" in r.headers["location"], "le document d'alerte ouvre la page Alertes")
    ok("alerte en cours" in adm.get(f"/h/{hid}/alertes").text, "alerte en cours affichée en haut de la page")
    n = len(mails)
    vieillir(hid)
    verifier(hid)
    ok(len(mails) == n, "toujours anormal : pas de nouvel e-mail")

    # ------------------------------------------------------------------ un e-mail par jour, nuit, destinataires
    with db.proprio() as c:
        h = c.execute("select * from hotels where id = %s", (hid,)).fetchone()
        reg = alertes.reglages(c, hid)
        regle = c.execute("select * from alertes_regles where id = %s", (ev["regle_id"],)).fetchone()
        ev2 = c.execute("insert into alertes_evenements (hotel_id, regle_id, type, telephone, statut, titre, texte, contenu, ouverte_le) "
                        "values (%s, %s, 'decroche', 'Réservations', 'ouvert', 'Deuxième fois', 'x', %s, now()) returning *",
                        (hid, regle["id"], json.dumps({"cle": "Réservations-bis", "tuiles": [], "graphiques": [], "organisation": "x", "detectee_le": "x"}))).fetchone()
        ok(alertes.envoyer_emails(c, h, regle, ev2, reg) == 0, "au plus un e-mail par alerte et par jour")
        c.execute("update alertes_evenements set email_le = now() - interval '2 days' where hotel_id = %s", (hid,))
        n = len(mails)
        alertes.ouvrir(c, h, regle, ev2, reg, M.replace(hour=23))
        ok(len(mails) == n and c.execute("select emails_dus from alertes_evenements where id = %s", (ev2["id"],)).fetchone()["emails_dus"],
           "la nuit : cloche tout de suite, e-mail retenu jusqu'au matin")
        c.execute("insert into alertes_destinataires (hotel_id, email, par_email, graves_seulement) values (%s, 'dg@groupe.test', true, true)", (hid,))
        c.execute("update alertes_evenements set grave = false where id = %s", (ev2["id"],))
    vieillir(hid)
    verifier(hid)
    dus = [m for m in mails[n:] if "Deuxième fois" in m[1]]
    ok([m[0] for m in dus] == ["al-admin@hotel.test"], "au réveil, l'e-mail retenu part ; l'adresse « graves seulement » ne reçoit pas une alerte normale")

    # ------------------------------------------------------------------ droits et réglages
    r = cons.post(f"/h/{hid}/alertes/regles/{regles['sujet']['id']}", data={"actif": "1", "sensibilite": "normale"}, follow_redirects=False)
    ok("erreur=" in r.headers["location"], "Consultation : ne change pas les alertes de l'équipe")
    cons.post(f"/h/{hid}/alertes/moi", data={"cloche": "1", "email": "1"})
    with db.proprio() as c:
        ok(next(d for d in alertes.destinataires(c, hid) if d["email"] == "al-consult@hotel.test")["par_email"], "chacun choisit de recevoir l'e-mail pour lui-même")
    adm.post(f"/h/{hid}/alertes/regles/{regles['sujet']['id']}", data={"actif": "1", "sensibilite": "sensible", "cloche": "1", "cibles": ["Réception", "Inconnu"]})
    with db.proprio() as c:
        x = c.execute("select * from alertes_regles where id = %s", (regles["sujet"]["id"],)).fetchone()
    ok(x["actif"] and x["sensibilite"] == "sensible" and x["cibles"] == ["Réception"] and not x["email"], "administration : active, sensibilité, téléphones, canaux")
    adm.post(f"/h/{hid}/alertes/destinataires", data={"cloche_" + str(u["al-admin@hotel.test"]): "1", "nuit_calme": "1", "retour_normale": "1"})
    with db.proprio() as c:
        rg = alertes.reglages(c, hid)
        d_adm = next(d for d in alertes.destinataires(c, hid) if d["email"] == "al-admin@hotel.test")
    ok(not rg["un_par_jour"] and rg["nuit_calme"] and not d_adm["par_email"] and d_adm["cloche"], "destinataires et réglages communs enregistrés")
    r = adm.post(f"/h/{hid}/alertes/destinataires/ajouter", data={"email": "pas une adresse"}, follow_redirects=False)
    ok("erreur=" in r.headers["location"], "adresse extérieure invalide refusée")

    # ------------------------------------------------------------------ retour à la normale
    vieillir(hid)
    verifier(hid, M - timedelta(days=7))      # même heure la semaine d'avant : tout est normal
    vieillir(hid, "normal_depuis")
    ok(verifier(hid, M - timedelta(days=7))["resolues"] >= 1, "situation normale deux passages de suite : alerte résolue")
    with db.proprio() as c:
        fin = c.execute("select * from notifications where utilisateur_id = %s and cle = %s", (u["al-admin@hotel.test"], f"alerte-fin-{ev['id']}")).fetchone()
    ok(fin and fin["titre"].startswith("Revenu à la normale"), "message de retour à la normale")
    ok("Revenue à la normale" in adm.get(f"/h/{hid}/alertes").text, "historique : alerte revenue à la normale")

    # ------------------------------------------------------------------ alertes sur mesure
    r = adm.post(f"/h/{hid}/alertes/sur-mesure", data={"phrase": "Préviens-moi si les Réservations passent sous 80 % de décroché"}, follow_redirects=False)
    ok("info=" in r.headers["location"], "alerte sur mesure créée depuis la page")
    r = adm.post(f"/h/{hid}/alertes/sur-mesure", data={"phrase": "fais quelque chose de bien"}, follow_redirects=False)
    ok("erreur=" in r.headers["location"], "phrase incomprise : message d'aide")
    with db.proprio() as c:
        sm = c.execute("select * from alertes_regles where hotel_id = %s and type = 'sur_mesure'", (hid,)).fetchone()
    ok(sm["nom"].startswith("Les Réservations passent sous 80") and sm["cibles"] == ["Réservations"] and sm["regle"]["seuil"] == 80, "nom lisible et règle enregistrée")
    vieillir(hid)
    verifier(hid)
    with db.proprio() as c:
        ok(c.execute("select 1 from alertes_evenements where regle_id = %s", (sm["id"],)).fetchone() is not None, "l'alerte sur mesure se déclenche")
    env = {"uid": u["al-admin@hotel.test"], "hid": hid, "email": "al-admin@hotel.test", "nom": "x", "roles": ["administration", "consultation"],
           "organisation": "Hôtel Alerte", "fuseau": "Europe/Paris", "telephones": ["Réception", "Réservations", "Restaurant", "Direction"],
           "programmes": [], "chiffres": None}
    rep = assistant.repondre_simple("préviens-moi si le restaurant rate plus de 5 appels dans la journée", env)
    ok(rep["propositions"] and rep["propositions"][0]["action"] == "creer_alerte", "assistant : « préviens-moi si… » → proposition d'alerte")
    r = adm.post(f"/h/{hid}/assistant/confirmer", json={"jeton": rep["propositions"][0]["jeton"]}).json()
    with db.proprio() as c:
        n_sm = c.execute("select count(*) n from alertes_regles where hotel_id = %s and type = 'sur_mesure'", (hid,)).fetchone()["n"]
    ok(r["ok"] and n_sm == 2 and "/alertes" in r["lien"]["url"], "assistant : alerte créée après confirmation")
    rep = assistant.repondre_simple("préviens-moi quand ça ne va pas", env)
    ok(not rep["propositions"] and any(l["titre"] == "Alertes" for l in rep["liens"]) and "déjà actives" in rep["texte"], "« préviens-moi quand ça ne va pas » : les alertes sont déjà actives")
    p = assistant.preparer("creer_alerte", {"phrase": "si l'attente dépasse 40 s", "indicateur": "attente", "seuil": 40}, env)
    ok(p["action"] == "creer_alerte" and "40 s" in p["details"][0]["valeur"], "outil creer_alerte du modèle")

    # ------------------------------------------------------------------ comptes rendus synthétiques
    with db.proprio() as c:
        debut = (M - timedelta(days=7)).replace(hour=0, minute=0)
        d_calme = cr.construire(c, calme, debut, debut + timedelta(days=7), "semaine d'essai")
        d_alerte = cr.construire(c, hid, M.replace(hour=0, minute=0), M.replace(hour=0, minute=0) + timedelta(days=1), "jour d'essai")
    s = d_calme["synthese"]
    ok(s["verdict"]["niveau"] == "ok" and s["verdict"]["titre"] == "Tout va bien cette semaine." and not s["problemes"], "semaine normale : « Tout va bien cette semaine. », aucun graphique de problème")
    ok(all(i["habituel"].startswith("habituel") for i in s["indicateurs"]) and len(s["indicateurs"][0]["serie"]) == 9, "4 chiffres avec la fourchette habituelle des 8 semaines précédentes")
    ok(any(v["texte"].startswith("Chaque téléphone atteint") for v in s["verifie"]), "ce qui va bien : liste cochée")
    s2 = d_alerte["synthese"]
    ok(s2["verdict"]["niveau"] in ("att", "ko") and any("Réservations" in p["titre"] for p in s2["problemes"])
       and s2["problemes"][0]["graphique"]["type"] == "periodes" and s2["conseil"], "jour en difficulté : verdict, point Réservations avec son graphique et un conseil")
    ok(any("alerte" in v["texte"] for v in s2["verifie"]), "les alertes de la période sont rappelées")
    pdf_calme = cr.pdf(d_calme)
    ok(pdf_calme[:4] == b"%PDF" and len(__import__("re").findall(rb"/Type /Page\b(?!s)", pdf_calme)) == 1, "« tout va bien » tient sur une page")
    doc = None
    with db.proprio() as c:
        doc = cr.generer(c, calme, debut, debut + timedelta(days=7), "semaine d'essai")
    n = len(mails)
    with db.proprio() as c:
        cr.envoyer(c, doc, ["dir@hotel.test"])
    ok("Tout va bien cette semaine." in mails[n][2] and "Points d'attention" not in mails[n][2], "e-mail du compte rendu : le verdict d'abord")
    r = adm.get(f"/h/{calme}/documents/{doc['id']}")
    ok('class="carte verdict v-ok"' in r.text and "Tout va bien cette semaine." in r.text, "verdict en tête du compte rendu en ligne")

print("Tous les tests sont passés.")
