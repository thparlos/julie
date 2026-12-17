"""Parcours complet avec un faux PBX Yeastar : inscription, invitation, intégration mutualisée, collecte, RLS."""
import os, re, sys
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import logging
mails = []
import emails
emails.envoyer = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces))
import yeastar, collecte, httpx
VraiClient = yeastar.Client

class FauxClient:
    def __init__(self, hote, cid, secret, timeout=15, **kw):
        self.hote, self.client_id = yeastar.normaliser_hote(hote), cid
        if secret != "bon": raise yeastar.ErreurYeastar("Connexion refusée par Yeastar (code 20004).", 20004)
    def fermer(self, revoquer=False): pass
    def jeton_valide(self): return "t"
    def verifier(self): return [{"nom": "Connexion à l'API", "ok": True, "detail": "ok", "aide": None}]
    def postes(self): return [{"numero": n, "nom": nom} for n, nom in [("201","Accueil"),("230","Spa"),("301","Dunes accueil")]]
    def numeros(self): return ["0493000010", "0494000020"]
    def requete(self, chemin, **p):
        if "cdr/list" in chemin:
            return {"data": [
                {"uid": "20261204101500.1", "call_from_number": "0611111111", "call_to_number": "201", "call_type": "Inbound", "dids": [{"number": "0493000010"}], "call_duration": 70},
                {"uid": "20261204101000.1", "call_from_number": "0622222222", "call_to_number": "301", "call_type": "Inbound", "dids": [{"number": "0494000020"}], "call_duration": 30},
                {"uid": "20261204100000.1", "call_from_number": "0611111111", "call_to_number": "230", "call_type": "Inbound", "dids": [{"number": "0499999999"}], "call_duration": 0},
            ]}
        if "cdr/detail" in chemin:
            to = {"20261204101500.1": "201", "20261204101000.1": "301", "20261204100000.1": "230"}[p["uid"]]
            ans = p["uid"] == "20261204101500.1"
            return {"data": {"timeline": [{"leg": 1, "call_from_number": "0611111111", "call_to": f"X<{to}>",
                     "status": "ANSWERED" if ans else "NO ANSWER", "talk_duration": 60 if ans else 0, "ring_duration": 5}]}}
yeastar.Client = FauxClient

from fastapi.testclient import TestClient
import main, db
ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

with TestClient(main.app) as app:
    dir_ = TestClient(main.app); pre = TestClient(main.app)
    # 1. La directrice crée son compte hôtel
    r = dir_.post("/inscription", data={"nom": "Claire", "email": "claire@hotel.test", "mot_de_passe": "motdepasse1",
                                        "type_espace": "hotel", "nom_espace": "Ki Space", "siret": "73282932000074"}, follow_redirects=False)
    ok(r.status_code == 303 and r.headers["location"] == "/verifier-email", "inscription hôtel → page « Vérifiez votre e-mail »")
    with db.proprio() as c: hid = str(c.execute("select id from hotels where nom='Ki Space'").fetchone()["id"])
    # 1b. Vérification de l'adresse obligatoire : tout est bloqué tant que le code à 8 chiffres n'est pas saisi
    code_de = lambda m: re.search(r"^(\d{8})$", m[2], re.M).group(1)
    def vieillir(email):   # code envoyé il y a 2 minutes : un nouveau renvoi est permis
        with db.proprio() as c:
            c.execute("update codes_verification v set cree_le = now() - interval '2 minutes' from utilisateurs u where u.id = v.utilisateur_id and u.email = %s", (email,))
    m1 = mails[-1]; ok(m1[0] == "claire@hotel.test" and "1 heure" in m1[2] and "/lien/" not in m1[2] and code_de(m1) in m1[1] and "essai gratuit de 14 jours commencera" in m1[2], "e-mail de vérification : code à 8 chiffres, sans lien (1 h, essai)")
    r = dir_.get("/verifier-email"); ok("claire@hotel.test" in r.text and "Recevoir un nouveau code" in r.text and 'name="code"' in r.text and "Changer d'adresse" in r.text and "Se déconnecter" in r.text, "page Vérifiez votre e-mail : saisie du code")
    for u in ("/", f"/h/{hid}", f"/h/{hid}/integration", "/compte", "/notifications", "/support/demandes", "/espaces"):
        ok(dir_.get(u, follow_redirects=False).headers.get("location") == "/verifier-email", f"bloqué avant vérification : {u}")
    n = len(mails); r = dir_.post(f"/h/{hid}/inviter-prestataire", data={"email": "x@y.test"}, follow_redirects=False)
    ok(r.headers["location"] == "/verifier-email" and len(mails) == n, "invitation impossible avant vérification")
    ok("Confirmez d'abord votre adresse" in dir_.get("/support").text, "support : formulaire remplacé par l'aide à la confirmation")
    r = dir_.post("/verifier-email/renvoyer"); ok("e-mail vient déjà de partir" in r.text and len(mails) == n, "renvoi limité : une minute d'attente")
    vieillir("claire@hotel.test")
    with db.proprio() as c:
        c.execute("update hotels set essai_fin = now() + interval '3 days' where id = %s", (hid,))   # inscription ancienne : l'essai doit repartir à la vérification
    r = dir_.post("/verifier-email/renvoyer"); ok("Un nouveau code" in r.text and len(mails) == n + 1, "code renvoyé")
    r = dir_.post("/verifier-email/code", data={"code": code_de(m1)}); ok("Code incorrect" in r.text and "4 essais" in r.text, "l'ancien code ne sert plus après un renvoi")
    vieillir("claire@hotel.test")
    ok("est déjà l" in dir_.post("/verifier-email/changer", data={"email": "claire@hotel.test"}).text, "changer d'adresse : même adresse refusée")
    r = dir_.post("/verifier-email/changer", data={"email": "claire.typo@hotel.test"})
    ok("claire.typo@hotel.test" in r.text and mails[-1][0] == "claire.typo@hotel.test", "changer d'adresse : code envoyé à la nouvelle adresse")
    vieillir("claire.typo@hotel.test")
    dir_.post("/verifier-email/changer", data={"email": "claire@hotel.test"})
    cv = code_de(mails[-1]); ok(mails[-1][0] == "claire@hotel.test", "retour à la bonne adresse")
    faux = f"{(int(cv) + 1) % 10**8:08d}"
    r = dir_.post("/verifier-email/code", data={"code": faux}); ok("Il vous reste 4 essais" in r.text, "code faux : essais restants affichés")
    with db.proprio() as c:
        c.execute("update codes_verification set expire_le = now() - interval '1 minute' where utilisateur_id = (select id from utilisateurs where email = 'claire@hotel.test')")
    r = dir_.post("/verifier-email/code", data={"code": cv}); ok("expiré" in r.text and "Recevoir un nouveau code" in r.text, "code expiré : renvoi proposé")
    with db.proprio() as c:
        c.execute("update codes_verification set expire_le = now() + interval '1 hour', tentatives = 4 where utilisateur_id = (select id from utilisateurs where email = 'claire@hotel.test')")
    r = dir_.post("/verifier-email/code", data={"code": faux}); ok("ne fonctionne plus" in r.text, "5e essai faux : code bloqué")
    r = dir_.post("/verifier-email/code", data={"code": cv}); ok("Trop d" in r.text, "code bon refusé après 5 essais faux")
    vieillir("claire@hotel.test"); dir_.post("/verifier-email/renvoyer"); cv = code_de(mails[-1])
    r = dir_.post("/verifier-email/code", data={"code": f" {cv[:4]} {cv[4:]} "}); ok(str(r.url).endswith(f"/h/{hid}") and "pas encore connecté" in r.text, "bon code (espaces tolérés) → tableau de bord de l'organisation")
    with db.proprio() as c:
        ok(not c.execute("select 1 from codes_verification v join utilisateurs u on u.id = v.utilisateur_id where u.email = 'claire@hotel.test'").fetchone(), "code effacé après confirmation")
    with db.proprio() as c:
        h0 = c.execute("select essai_fin > now() + interval '13 days' ok from hotels where id = %s", (hid,)).fetchone()
        ok(h0["ok"], "l'essai de 14 jours démarre à la vérification")
    ok(dir_.get("/verifier-email", follow_redirects=False).headers.get("location") == "/", "page de vérification inutile une fois vérifié")
    r = dir_.get(f"/h/{hid}"); ok("pas encore connecté" in r.text, "tableau de bord vide")
    # 2. Elle invite son prestataire
    r = dir_.post(f"/h/{hid}/inviter-prestataire", data={"email": "marc@presta.test"}, follow_redirects=False)
    lien = re.search(r"/invitation/\S+", mails[-1][2]).group(0); ok("marc@presta.test" == mails[-1][0], "e-mail d'invitation")
    # 3. Le prestataire crée son compte via l'invitation, puis accepte en créant son entreprise
    r = pre.post("/inscription", data={"nom": "Marc", "email": "marc@presta.test", "mot_de_passe": "motdepasse2",
                                       "type_espace": "invite", "suite": lien}, follow_redirects=False)
    ok(r.headers["location"] == lien, "inscription prestataire depuis l'invitation")
    with db.proprio() as c:
        ok(c.execute("select email_verifie_le from utilisateurs where email = 'marc@presta.test'").fetchone()["email_verifie_le"] is not None, "invitation reçue par e-mail : adresse vérifiée d'office")
    r = pre.get(lien); ok("Intégration" in r.text, "page d'invitation")
    r = pre.post(lien + "/accepter", data={"nouvelle_entreprise": "Presta SAS"}, follow_redirects=False)
    ok(r.headers["location"] == f"/h/{hid}/integration", "acceptation → intégration")
    ok(pre.get(f"/h/{hid}").status_code == 200 and "Connecter le standard" in pre.get(f"/h/{hid}").text, "rôle Intégration seul : redirigé vers l'intégration")
    # 4. Mauvais secret puis PBX mutualisé
    with db.proprio() as c: pid = c.execute("select id from prestataires").fetchone()["id"]
    r = pre.post(f"/h/{hid}/integration/autorisation", data={"mode": "mutualise", "hote": "pbx-sud.yeastarcloud.com",
                 "client_id": "x", "secret": "mauvais", "prestataire_id": str(pid), "nom": "PBX Sud"}, follow_redirects=False)
    ok("erreur=" in r.headers["location"], "mauvais secret refusé")
    r = pre.post(f"/h/{hid}/integration/autorisation", data={"mode": "mutualise", "hote": "pbx-sud.yeastarcloud.com",
                 "client_id": "x", "secret": "bon", "prestataire_id": str(pid), "nom": "PBX Sud"}, follow_redirects=False)
    cx = r.headers["location"].split("cx=")[1]; ok("etape=3" in r.headers["location"], "connexion mutualisée créée")
    with db.proprio() as c:
        sec = c.execute("select secret_chiffre from pbx_connexions where id=%s", (cx,)).fetchone()["secret_chiffre"]
    ok(b"bon" not in bytes(sec), "secret chiffré en base")
    r = pre.get(f"/h/{hid}/integration?etape=4&cx={cx}"); ok("Choisissez les numéros" in r.text, "étape 4 mutualisée")
    r = pre.post(f"/h/{hid}/integration/postes", data={"cx": cx, "poste_201": "on", "poste_230": "on",
                 "service_201": "Réception", "service_230": "Spa", "numero_0493000010": "on"})
    ok("Standard connecté" in r.text and "Retour à mes clients" in r.text and "Réception" in r.text and any("est connecté" in m[1] for m in mails), "intégration terminée : récapitulatif des associations, directrice prévenue")
    m = next(m for m in reversed(mails) if "est connecté" in m[1])
    ok("Poste 201 → Réception" in m[2] and "Poste 230 → Spa" in m[2] and f"/h/{hid}/telephones" in m[2] and "à renommer" not in m[2], "e-mail au client : liste poste → nom et lien pour corriger")
    ok("Réception" in dir_.get(f"/h/{hid}/telephones").text, "le client voit les noms saisis par le prestataire")
    r = pre.post(f"/h/{hid}/integration/postes", data={"cx": cx, "poste_201": "on", "poste_230": "on",
                 "service_201": "Réception", "service_230": "230/SIP", "numero_0493000010": "on"})
    ok("1 téléphone(s) ont encore un nom technique" in r.text and "le client sache" in r.text, "prestataire alerté d'un nom technique")
    m = next(m for m in reversed(mails) if "est connecté" in m[1])
    ok("Poste 230 → 230/SIP  (à renommer)" in m[2], "e-mail : nom technique signalé au client")
    # Gros standard : plus de 1000 champs (5 par téléphone), dont des postes « Ne pas importer » (bug « Too many fields »)
    gros = {"cx": cx, "poste_201": "on", "poste_230": "on", "service_201": "Réception", "service_230": "Spa",
            "numero_0493000010": "on"}
    for i in range(300):
        n = str(5000 + i)
        gros.update({f"nom_{n}": f"Chambre {n}", f"genre_{n}": "poste", f"service_{n}": n, f"exclu_{n}": "1"})
    r = pre.post(f"/h/{hid}/integration/postes", data=gros)
    ok(len(gros) > 1000 and r.status_code == 200 and "Standard connecté" in r.text and "Too many fields" not in r.text,
       "formulaire des téléphones de plus de 1000 champs accepté")
    pre.post(f"/h/{hid}/integration/postes", data={"cx": cx, "poste_201": "on", "poste_230": "on",
             "service_201": "Réception", "service_230": "Spa", "numero_0493000010": "on"})
    with db.proprio() as c:
        claire = c.execute("select id from utilisateurs where email='claire@hotel.test'").fetchone()["id"]
        ns = c.execute("select * from notifications where utilisateur_id = %s order by id", (claire,)).fetchall()
    ok(any("connecté votre standard" in n["titre"] for n in ns) and any("nom technique" in (n["texte"] or "") for n in ns), "notification : standard connecté par le prestataire, noms techniques signalés")
    r = dir_.get(f"/h/{hid}/telephones"); ok('class="pastille"' in r.text and "Tout marquer comme lu" in r.text, "cloche avec pastille de notifications non lues")
    ok('class="pastille-menu"' in r.text and 'href="/notifications"' in r.text, "onglet Notifications dans le menu latéral, avec la pastille")
    r = dir_.get(f"/notifications/{ns[0]['id']}", follow_redirects=False)
    ok(r.status_code == 303 and r.headers["location"] == f"/h/{hid}/telephones", "ouvrir une notification mène à la page concernée")
    with db.proprio() as c: ok(c.execute("select lu_le from notifications where id = %s", (ns[0]["id"],)).fetchone()["lu_le"] is not None, "notification ouverte : marquée comme lue")
    with db.proprio() as c: pt = c.execute("select id from postes where hotel_id = %s and numero = '230' and valable_au is null", (hid,)).fetchone()["id"]
    pre.post(f"/h/{hid}/telephones", data={f"nom_{pt}": "Spa et bien-être"})
    pre.post(f"/h/{hid}/telephones", data={f"nom_{pt}": "Spa"})
    r = dir_.get("/notifications"); ok("a renommé 1 téléphone(s)" in r.text, "notification : le prestataire a renommé un téléphone")
    ok(dir_.get(f"/notifications/999999", follow_redirects=False).headers["location"] == "/notifications", "notification d'un autre : sans effet")
    dir_.post("/notifications/tout-lu")
    with db.proprio() as c: ok(c.execute("select count(*) n from notifications where utilisateur_id = %s and lu_le is null", (claire,)).fetchone()["n"] == 0, "tout marquer comme lu")
    ok('class="pastille"' not in dir_.get(f"/h/{hid}/telephones").text, "plus de pastille une fois tout lu")
    # 5. Collecte : seuls les appels de l'hôtel sont importés
    with db.proprio() as c: cxrow = c.execute("select * from pbx_connexions where id=%s", (cx,)).fetchone()
    res = collecte.collecter(cxrow); ok(res["nouveaux"] == 2 and res["ignores"] == 1, f"collecte filtrée {res}")
    with db.proprio() as c:
        a = c.execute("select count(*) n, bool_and(origine_empreinte is not null) e from appels").fetchone()
        brut = c.execute("select count(*) n from appels where origine_empreinte like '%%0611%%'").fetchone()["n"]
    ok(a["n"] == 2 and a["e"] and brut == 0, "numéro appelant jamais stocké en clair")
    vrai_client = collecte.client
    def en_panne(cx): raise RuntimeError("PBX injoignable")
    collecte.client = en_panne
    try:
        collecte.collecter(cxrow); collecte.collecter(cxrow)
    finally:
        collecte.client = vrai_client
    with db.proprio() as c:
        pn = c.execute("select count(*) n from notifications where hotel_id = %s and titre = 'La connexion au standard ne répond plus' and utilisateur_id = %s", (hid, claire)).fetchone()["n"]
    ok(pn == 1, "notification : standard en erreur, une seule fois tant que ça dure")
    collecte.collecter(cxrow)
    with db.proprio() as c:
        ok(c.execute("select count(*) n from notifications where hotel_id = %s and titre like '%%fonctionne de nouveau'", (hid,)).fetchone()["n"] >= 1, "notification : standard rétabli")
    # 6. La directrice voit ses appels, le prestataire non
    r = dir_.get(f"/h/{hid}"); ok("Client #" in r.text and "rappel" in r.text and "Réception" in r.text, "directrice : appels, rappel détecté, service")
    ok(main.indicateurs.chiffres(db.role and None, hid)["entrants"] == 0, "sans utilisateur : 0 appel visible (RLS)")
    with db.proprio() as c: marc = c.execute("select id from utilisateurs where email='marc@presta.test'").fetchone()["id"]
    ok(main.indicateurs.appels(marc, hid) == [], "prestataire Intégration seul : 0 appel visible (RLS)")
    ok(dir_.get(f"/p/{pid}").status_code == 403, "directrice n'accède pas à l'espace prestataire")
    r = dir_.get(f"/h/{hid}/telephones"); ok("Nom affiché dans CallPlot" in r.text and "nom_" in r.text and "tel qu'il est dans votre standard" in r.text, "page Téléphones : nom du standard par défaut")
    with db.proprio() as c:
        pz = {x["numero"]: x["id"] for x in c.execute("select id, numero from postes where hotel_id = %s and valable_au is null", (hid,))}
    p201 = pz["201"]; autre = next(v for k, v in pz.items() if k != "201")
    dir_.post(f"/h/{hid}/telephones", data={f"nom_{p201}": "Accueil principal", f"nom_{autre}": "Accueil principal"})
    with db.proprio() as c:
        g = c.execute("select count(distinct service_id) n, min(s.nom) nom from postes p join services s on s.id = p.service_id where p.id = any(%s)", ([p201, autre],)).fetchone()
        orph = c.execute("select count(*) n from services s where hotel_id = %s and not exists (select 1 from postes where service_id = s.id) and not exists (select 1 from etapes where service_id = s.id)", (hid,)).fetchone()["n"]
    ok(g["n"] == 1 and g["nom"] == "Accueil principal", "deux téléphones regroupés sous un même nom")
    ok(orph == 0, "les noms qui ne servent plus disparaissent")
    dir_.post(f"/h/{hid}/telephones", data={f"nom_{p201}": "", f"nom_{autre}": "Accueil principal"})
    with db.proprio() as c:
        n = c.execute("select s.nom, p.nom_yeastar, p.numero from postes p join services s on s.id = p.service_id where p.id = %s", (p201,)).fetchone()
    ok(n["nom"] == main.tel.nom_par_defaut(n["numero"], n["nom_yeastar"]), f"champ vide : retour au nom du standard ({n['nom']})")
    ok(pre.get(f"/h/{hid}/telephones").status_code == 200, "le prestataire (Intégration) gère aussi les téléphones")
    r = dir_.get("/support"); ok("Aide et support" in r.text and "Vue d&#39;ensemble" in r.text, "page Support avec le menu latéral")
    ok("Aide et support" in TestClient(main.app).get("/support").text, "page Support publique")
    r = dir_.get(f"/h/{hid}/integration?etape=4")
    ok("Vérifiez le nom de chaque téléphone" in r.text and "poste_201" in r.text and "poste_301" not in r.text, "client : associe ses propres téléphones du PBX mutualisé, sans voir ceux des autres")
    r = dir_.post(f"/h/{hid}/integration/postes", data={"cx": cx, "poste_201": "1", "poste_230": "1", "poste_301": "1", "service_201": "Réception", "service_230": "Restaurant", "service_301": "Spa"})
    with db.proprio() as c:
        att = {x["numero"]: x["nom"] for x in c.execute("select p.numero, s.nom from postes p left join services s on s.id = p.service_id where p.hotel_id = %s", (hid,))}
    ok(att == {"201": "Réception", "230": "Restaurant"} and "Voir le tableau de bord" in r.text, f"client : associations modifiées, poste d'un autre client refusé {att}")
    dir_.post(f"/h/{hid}/integration/postes", data={"cx": cx, "poste_201": "1", "poste_230": "1", "service_201": "Réception", "service_230": "Spa"})
    # 7. Cas 1 : le prestataire propose Julie à un autre hôtel → bloqué jusqu'à l'accord
    r = pre.post(f"/p/{pid}/proposer", data={"nom_hotel": "Hôtel des Dunes", "email": "dir@dunes.test", "consultation": "1"}, follow_redirects=False)
    with db.proprio() as c: hd = c.execute("select id from hotels where nom='Hôtel des Dunes'").fetchone()["id"]
    ok(pre.get(f"/h/{hd}/integration").status_code == 403, "intégration bloquée avant l'accord de l'hôtel")
    lien2 = re.search(r"/invitation/\S+", mails[-1][2]).group(0)
    d2 = TestClient(main.app)
    d2.post("/inscription", data={"nom": "Dir", "email": "dir@dunes.test", "mot_de_passe": "motdepasse3", "type_espace": "invite", "suite": lien2})
    r = d2.post(lien2 + "/accepter", follow_redirects=False); ok(r.headers["location"] == f"/h/{hd}", "la direction accepte")
    ok(pre.get(f"/h/{hd}/integration").status_code == 200, "intégration ouverte après l'accord")
    ok("Consulter" in pre.get(f"/p/{pid}").text, "vue multi-hôtels du prestataire")
    # 7a. Choix du système téléphonique : Yeastar P-Series disponible, les autres « Bientôt » avec « Être prévenu »
    r = pre.get(f"/h/{hid}/integration?etape=1")
    ok(all(x in r.text for x in ("Yeastar P-Series", "Yeastar S-Series", "3CX", "Cisco Webex Calling", "Microsoft Teams Phone", "Bientôt", "Être prévenu", "ras.yeastar.com")), "intégration : tuiles des systèmes téléphoniques")
    r = pre.post(f"/h/{hid}/integrations/prevenir", data={"systeme": "3cx", "retour": f"/h/{hid}/integration"})
    ok("nous vous préviendrons" in r.text and "Vous serez prévenu" in r.text, "être prévenu pour 3CX")
    ok(pre.post(f"/h/{hid}/integrations/prevenir", data={"systeme": "yeastar-p"}).status_code == 404, "Yeastar P-Series : déjà disponible, pas de demande")
    with db.proprio() as c: ok(c.execute("select count(*) n from interets_integration where hotel_id = %s and systeme = '3cx'", (hid,)).fetchone()["n"] == 1, "intérêt de l'organisation enregistré")
    ok(main.yeastar.normaliser_hote("https://Hotel.ras.yeastar.com/") == "hotel.ras.yeastar.com", "Appliance et Software Edition : FQDN Yeastar accepté")
    try:
        main.yeastar.normaliser_hote("evil.example.com"); ok(False, "adresse hors Yeastar refusée")
    except main.yeastar.ErreurYeastar:
        ok(True, "adresse hors Yeastar refusée")
    # 7b. Espace prestataire : menu latéral, clients, invitations, retirer, « déjà fait »
    r = pre.get(f"/p/{pid}")
    ok(all(x in r.text for x in ("Mes clients", "Invitations", "Mon entreprise", "Notifications", "Retirer ce client", "Téléphones et services", "Hôtel des Dunes", "Ki Space")), "espace prestataire : menu latéral et liste des clients avec actions")
    ok("Standards mutualisés" in pre.get(f"/p/{pid}/entreprise").text, "Mon entreprise : membres et standards mutualisés")
    ok("Mes clients" in pre.get("/compte").text and "Mes clients" in pre.get("/notifications").text and "Mes clients" in pre.get("/support").text, "profil, notifications et support dans le cadre prestataire")
    ok("← Mes clients" in pre.get(f"/h/{hid}/integration").text, "retour à Mes clients depuis l'intégration d'un client")
    ok("Acceptée" in pre.get(f"/p/{pid}/invitations").text, "Invitations : statut de la proposition acceptée")
    pre.post(f"/p/{pid}/proposer", data={"nom_hotel": "Hôtel des Pins", "email": "dir@pins.test"})
    lien_pins = re.search(r"/invitation/\S+", mails[-1][2]).group(0)
    with db.proprio() as c: ipins = c.execute("select i.id from invitations i join hotels h on h.id = i.hotel_id where h.nom = 'Hôtel des Pins'").fetchone()["id"]
    n0 = len(mails); pre.post(f"/p/{pid}/invitations/{ipins}/relancer")
    lien_pins2 = re.search(r"/invitation/\S+", mails[-1][2]).group(0)
    ok(len(mails) == n0 + 1 and mails[-1][0] == "dir@pins.test" and lien_pins2 != lien_pins and TestClient(main.app).get(lien_pins).status_code == 404, "relancer : nouveau lien envoyé, l'ancien ne marche plus")
    r = pre.post(f"/p/{pid}/invitations/{ipins}/annuler"); ok("Annulée" in r.text and "Hôtel des Pins" not in pre.get(f"/p/{pid}").text, "annuler une proposition")
    ok(TestClient(main.app).get(lien_pins2).status_code == 410, "lien d'une invitation annulée refusé")
    # « Déjà fait » : le client invite un prestataire puis connecte son standard lui-même
    d2.post(f"/h/{hd}/inviter-prestataire", data={"email": "marc@presta.test"})
    lien_deja = re.search(r"/invitation/\S+", mails[-1][2]).group(0)
    with db.proprio() as c:
        c.execute("insert into pbx_connexions (hotel_id, nom, hote, client_id, connecte_le) values (%s, 'PBX Dunes', 'dunes.ras.yeastar.com', 'x', now())", (hd,))
        dirdunes = c.execute("select * from utilisateurs where email = 'dir@dunes.test'").fetchone()
        main.invitations_devenues_inutiles(c, hd, dirdunes)
        nd = c.execute("select count(*) n from notifications where utilisateur_id = %s and titre like 'Plus besoin%%'", (marc,)).fetchone()["n"]
    ok(nd == 1 and "Devenue inutile" in pre.get(f"/p/{pid}/invitations").text and "Accepter quand même" in pre.get(f"/p/{pid}/invitations").text, "invitation devenue inutile, prestataire prévenu")
    r = pre.get(lien_deja); ok("Déjà fait" in r.text and "a connecté son standard le" in r.text and "Fermer, rien à faire" in r.text and "Accepter quand même" in r.text, "écran d'arrivée : déjà fait")
    ok("C&#39;est noté" in pre.post(lien_deja + "/fermer").text or "C'est noté" in pre.post(lien_deja + "/fermer").text, "fermer l'invitation devenue inutile")
    # Retirer un client servi par le standard mutualisé : ses téléphones y sont détachés (essai annulé ensuite)
    class _Annule(Exception): pass
    marc_u = {"id": marc, "nom": "Marc", "email": "marc@presta.test"}
    try:
        with db.proprio() as c:
            n = main.fin_acces_prestataire(c, hid, pid, marc_u, par_client=False)
            reste = c.execute("select count(*) n from postes p join pbx_connexions cx on cx.id = p.connexion_id where p.hotel_id = %s and cx.prestataire_id = %s and p.valable_au is null", (hid, pid)).fetchone()["n"]
            appels_gardes = c.execute("select count(*) n from appels where hotel_id = %s", (hid,)).fetchone()["n"]
            ok(n >= 1 and reste == 0 and appels_gardes >= 1, "retirer un client servi par le standard mutualisé : téléphones détachés, appels gardés")
            raise _Annule
    except _Annule:
        pass
    ok("votre standard mutualisé" in pre.get(f"/p/{pid}").text and "CallPlot ne récupérera plus ses appels" in pre.get(f"/p/{pid}").text, "avertissement avant de retirer un client servi par le standard mutualisé")
    r = pre.post(f"/p/{pid}/clients/{hd}/retirer", data={}, follow_redirects=False); ok("erreur=" in r.headers["location"], "retirer sans confirmation refusé")
    r = pre.post(f"/p/{pid}/clients/{hd}/retirer", data={"confirmer": "1"})
    ok("retiré de vos clients" in r.text and "Hôtel des Dunes" not in r.text.split("retiré de vos clients")[1] and pre.get(f"/h/{hd}/integration").status_code == 403, "retirer un client : accès terminé")
    with db.proprio() as c:
        ok(c.execute("select count(*) n from hotels where id = %s", (hd,)).fetchone()["n"] == 1 and c.execute("select count(*) n from notifications where utilisateur_id = %s and titre like '%%a mis fin à son accès%%'", (dirdunes["id"],)).fetchone()["n"] == 1, "l'organisation du client reste, le client est prévenu")
    r = dir_.post(f"/h/{hid}/acces/{pid}/retirer", data={}, follow_redirects=False); ok("erreur=" in r.headers["location"], "client : retirer sans confirmation refusé")
    r = dir_.post(f"/h/{hid}/acces/{pid}/retirer", data={"confirmer": "1"})
    with db.proprio() as c:
        nm = c.execute("select count(*) n from notifications where utilisateur_id = %s and titre like '%%a mis fin à votre accès%%'", (marc,)).fetchone()["n"]
        tels_gardes = c.execute("select count(*) n from postes where hotel_id = %s and valable_au is null", (hid,)).fetchone()["n"]
    ok("n&#39;a plus accès" in r.text and pre.get(f"/h/{hid}/integration").status_code == 403 and nm == 1 and tels_gardes >= 1, "client : retirer son prestataire, ses appels continuent d'être récupérés")
    # 8. Membres, lien magique, mauvais compte
    ok("Presta SAS" in dir_.get(f"/h/{hid}/membres").text, "membres : entreprise listée")
    dir_.post(f"/h/{hid}/acces/{pid}", data={})
    ok(pre.get(f"/h/{hid}/integration").status_code == 403, "accès retiré par la directrice")
    t = TestClient(main.app); r = t.post("/lien-magique", data={"email": "Claire@hotel.test", "suite": f"/h/{hid}"})
    cm = code_de(mails[-1]); ok("Saisissez votre code" in r.text and "/lien/" not in mails[-1][2] and cm in mails[-1][1] and "15 minutes" in mails[-1][2], "connexion sans mot de passe : code à 8 chiffres, sans lien")
    r = t.post("/lien-magique", data={"email": "claire@hotel.test"}); ok("Patientez une minute" in r.text and code_de(mails[-1]) == cm, "code de connexion : un envoi par minute")
    r = t.post("/connexion/code", data={"email": "claire@hotel.test", "code": f"{(int(cm) + 1) % 10**8:08d}"}); ok("Il vous reste 4 essais" in r.text, "code de connexion faux refusé")
    with db.proprio() as c:
        ok(not main.securite.code_correct(c.execute("select id from utilisateurs where email = 'claire@hotel.test'").fetchone()["id"], cm,
                                          main.securite.empreinte_code("x", cm, "connexion")), "empreinte liée au compte")
    r = t.post("/connexion/code", data={"email": "claire@hotel.test", "code": cm, "suite": f"/h/{hid}"}, follow_redirects=False)
    ok(r.status_code == 303 and r.headers["location"] == f"/h/{hid}" and t.get("/compte").status_code == 200, "bon code de connexion → connecté")
    ok("Aucun code en cours" in TestClient(main.app).post("/connexion/code", data={"email": "claire@hotel.test", "code": cm}).text, "code de connexion à usage unique")
    # 8b. Mot de passe oublié : lien à usage unique, refusé par /lien, l'ancien mot de passe ne marche plus
    n = len(mails); TestClient(main.app).post("/mot-de-passe-oublie", data={"email": "inconnu@nulle.part"})
    ok(len(mails) == n, "mot de passe oublié : rien n'est envoyé à une adresse inconnue")
    r = TestClient(main.app).post("/mot-de-passe-oublie", data={"email": "Claire@Hotel.test"})
    ok("Vérifiez votre boîte mail" in r.text and mails[-1][0] == "claire@hotel.test", "mot de passe oublié : e-mail envoyé")
    rl = re.search(r"/reinitialiser/\S+", mails[-1][2]).group(0); t = TestClient(main.app)
    ok(t.get(rl.replace("/reinitialiser/", "/lien/"), follow_redirects=False).status_code == 400, "jeton de réinitialisation refusé par /lien")
    ok("claire@hotel.test" in t.get(rl).text, "page nouveau mot de passe")
    ok("10 caractères" in t.post(rl, data={"mot_de_passe": "court"}).text, "mot de passe trop court refusé")
    r = t.post(rl, data={"mot_de_passe": "nouveaumotdepasse"}, follow_redirects=False)
    ok(r.status_code == 303 and t.get("/compte").status_code == 200, "nouveau mot de passe enregistré, connecté")
    ok(t.get(rl).status_code == 400, "lien de réinitialisation à usage unique")
    c2 = TestClient(main.app)
    ok("incorrect" in c2.post("/connexion", data={"email": "claire@hotel.test", "mot_de_passe": "motdepasse1"}).text, "ancien mot de passe refusé")
    ok(c2.post("/connexion", data={"email": "claire@hotel.test", "mot_de_passe": "nouveaumotdepasse"}, follow_redirects=False).status_code == 303, "nouveau mot de passe accepté")
    ok("Mot de passe oublié" in TestClient(main.app).get("/connexion").text and TestClient(main.app).get("/mot-de-passe-oublie").status_code == 200, "lien « mot de passe oublié » sur la connexion")
    # 8c. Mise en forme des e-mails (texte + HTML avec bouton)
    m = emails.composer("a@b.test", "Sujet", f"Bonjour <toi>,\n\nCliquez :\n{main.config.URL}/lien/abc\n\nMerci.", "Me connecter")
    corps = m.get_body(("html",)).get_content(); texte = m.get_body(("plain",)).get_content()
    ok("Me connecter" in corps and f'href="{main.config.URL}/lien/abc"' in corps and "&lt;toi&gt;" in corps, "e-mail HTML : bouton et texte échappé")
    ok("/lien/abc" in texte and m["Message-ID"] and m["Date"], "e-mail texte, Date et Message-ID")
    pages = ["/", f"/h/{hid}", f"/h/{hid}/standard", f"/h/{hid}/membres", f"/h/{hid}/integration", "/compte", f"/h/{hid}?periode=jour",
             f"/h/{hid}/tableau/telephonie", f"/h/{hid}/tableau/conversations", f"/h/{hid}/tableau/transferts", f"/h/{hid}/tableau/multilingue",
             f"/h/{hid}/journal", f"/h/{hid}/rapports", f"/h/{hid}/rapports/historique", f"/h/{hid}/rapports/documents",
             f"/h/{hid}/reglages", f"/h/{hid}/abonnement", f"/h/{hid}/abonnement?vue=formules", f"/h/{hid}/abonnement?vue=factures",
             f"/h/{hid}/export", "/support", "/mentions"]
    for p in pages:
        r = dir_.get(p); ok(r.status_code == 200 and "Julie" not in r.text, f"page {p}")
    r = dir_.get("/compte"); ok("Mes accès" in r.text and "Ki Space" in r.text and "Vue d&#39;ensemble" in r.text and "Administration, Consultation" in r.text, "Mon profil dans le cadre de l'organisation")
    dir_.post("/compte/nom", data={"nom": "Claire Dupont"}); ok("Claire Dupont" in dir_.get("/compte").text, "nom modifié depuis Mon profil")
    ok(dir_.get("/").url.path == f"/h/{hid}", "connexion : arrivée directe sur le tableau de bord de l'organisation")
    ok(pre.get("/").url.path == f"/p/{pid}", "prestataire : arrivée sur son espace prestataire")
    ok("Espace prestataire" not in dir_.get(f"/h/{hid}").text and "Invitation à traiter" not in dir_.get(f"/h/{hid}").text, "client : ni espace prestataire ni invitations dans le menu")
    ok(dir_.get("/espaces").status_code == 200, "liste des espaces toujours accessible")
    r = dir_.get(f"/h/{hid}"); ok("Vos organisations" not in r.text and "style.css?v=" in r.text, "une seule organisation : pas de sélecteur, CSS versionné")
    ok(dir_.get(f"/h/{hid}?onglet=transferts").url.path == f"/h/{hid}/tableau/transferts", "anciennes adresses d'onglet redirigées")
    ok(dir_.get(f"/h/{hid}/tableau/inconnu").status_code == 404, "page de tableau inconnue : 404")
    # 8d. CallPlot : accueil public, inscription avec SIRET, essai gratuit, accès suspendu, paiement simulé, export
    anonyme = TestClient(main.app)
    ok("Essayer gratuitement" in anonyme.get("/").text and "CallPlot" in anonyme.get("/").text, "page d'accueil publique")
    ok("Essayer CallPlot" in anonyme.get("/inscription").text and "SIRET" in anonyme.get("/inscription").text, "page d'inscription")
    r = anonyme.post("/inscription", data={"nom": "Léa", "email": "lea@cabinet.test", "mot_de_passe": "motdepasse9", "type_espace": "organisation",
                                           "nom_espace": "Cabinet Martin", "type_activite": "comptabilite", "siret": "12345678900000"})
    ok("SIRET" in r.text and "alerte ko" in r.text, "SIRET invalide refusé")
    r = anonyme.post("/inscription", data={"nom": "Léa", "email": "lea@cabinet.test", "mot_de_passe": "motdepasse9", "type_espace": "organisation",
                                           "nom_espace": "Cabinet Martin", "type_activite": "comptabilite", "siret": "443 061 841 00047"}, follow_redirects=False)
    ok(r.status_code == 303 and r.headers["location"] == "/verifier-email", "inscription d'un cabinet comptable")
    ok("essai gratuit de 14 jours" in mails[-1][2] and "CallPlot" in mails[-1][1], "e-mail de bienvenue CallPlot avec l'essai")
    r = anonyme.post("/verifier-email/code", data={"code": code_de(mails[-1])}, follow_redirects=False)
    hc = r.headers["location"].split("/")[2]; ok(r.headers["location"].startswith("/h/"), "cabinet : adresse vérifiée")
    r = anonyme.get(f"/h/{hc}"); ok("Essai gratuit · J-14" in r.text and "pas encore connecté" in r.text, "badge d'essai dans l'en-tête")
    with db.proprio() as c:
        ok(main.services_hotel(c, hc) == [], "aucun service pré-rempli : l'activité est une simple information")
    anonyme.post(f"/h/{hc}/organisation", data={"nom": "Cabinet Martin & Associés", "type_activite": "comptabilite", "siret": "44306184100047", "adresse": "1 rue de la Paix"})
    ok(main.hotel(hc)["nom"] == "Cabinet Martin & Associés" and main.hotel(hc)["adresse"] == "1 rue de la Paix", "fiche organisation enregistrée")
    anonyme.post(f"/h/{hc}/abonnement/test", data={"action": "essai_j3"})
    ok("se termine dans 3 jour" in anonyme.get(f"/h/{hc}").text, "alerte de fin d'essai à J-3")
    anonyme.get(f"/h/{hc}")
    with db.proprio() as c:
        nn = c.execute("select count(*) n from notifications n join utilisateurs u on u.id = n.utilisateur_id where u.email = 'lea@cabinet.test' and n.titre like 'Votre essai gratuit se termine%%'").fetchone()["n"]
    ok(nn == 1, "notification de fin d'essai, une seule fois")
    anonyme.post(f"/h/{hc}/abonnement/test", data={"action": "fin_essai"})
    r = anonyme.get(f"/h/{hc}/journal", follow_redirects=False)
    ok(r.status_code == 303 and r.headers["location"] == f"/h/{hc}/abonnement", "essai terminé : pages fermées, renvoi vers le paiement")
    r = anonyme.get(f"/h/{hc}/abonnement"); ok("Essai terminé" in r.text and "Accès suspendu" in r.text and "Exporter mes données" in r.text, "page de paiement ouverte, menu réduit")
    ok(anonyme.get(f"/h/{hc}/export").status_code == 200 and anonyme.get(f"/h/{hc}/journal.csv").status_code == 200, "export toujours possible")
    r = anonyme.post(f"/h/{hc}/abonnement/souscrire", data={"formule": "essentiel"})
    ok("Paiement confirmé" in r.text and "Essentiel" in r.text, "paiement simulé : formule active")
    ok(anonyme.get(f"/h/{hc}/journal").status_code == 200, "paiement : tout l'espace est rouvert")
    ok("58,80 €" in anonyme.get(f"/h/{hc}/abonnement?vue=factures").text, "paiement simulé listé (TTC)")
    anonyme.post(f"/h/{hc}/abonnement/plafond", data={"plafond": "80", "depassement": "1"})
    ok(main.hotel(hc)["plafond_euros"] == 80, "plafond de dépassement enregistré")
    with db.proprio() as c:
        e = main.abonnement.etat({**main.hotel(hc), "transcription": True}, 31.0)
    ok(e["hors_forfait"] == 1.0 and abs(e["cout_hors_forfait"] - 0.60) < 1e-9 and not e["pause"], "dépassement Essentiel : 0,60 € l'heure")
    ok(main.abonnement.etat(main.hotel(hc), 30 + 80 / 0.6)["pause"], "plafond atteint : analyse en pause")
    anonyme.post(f"/h/{hc}/abonnement/test", data={"action": "fin_abonnement"})
    ok(anonyme.get(f"/h/{hc}/tableau/telephonie", follow_redirects=False).status_code == 303, "abonnement terminé : accès suspendu")
    ok(dir_.get(f"/h/{hc}/abonnement").status_code == 403, "abonnement d'une autre organisation refusé")
    r = dir_.get(f"/h/{hid}/journal.csv"); ok(r.status_code == 200 and "Client #" not in r.text and "Parcours" in r.text and "0611" not in r.text, "export CSV du journal")
    # 9. Transferts (reprise de la recette du labo) : Réception décroche puis transfère au Spa
    with db.proprio() as c:
        hp = c.execute("insert into hotels (nom) values ('Labo') returning id").fetchone()["id"]
        c.execute("insert into membres_hotel values (%s, %s, '{administration,consultation,integration}')", (hp, marc))
        cxp = c.execute("insert into pbx_connexions (hotel_id, hote, client_id) values (%s,'lab.yeastarcloud.com','x') returning *", (hp,)).fetchone()
        sr = c.execute("insert into services (hotel_id, nom) values (%s,'Réception') returning id", (hp,)).fetchone()["id"]
        ss = c.execute("insert into services (hotel_id, nom) values (%s,'Spa') returning id", (hp,)).fetchone()["id"]
        c.execute("insert into postes (connexion_id, hotel_id, numero, service_id) values (%s,%s,'1001',%s),(%s,%s,'1002',%s)", (cxp["id"], hp, sr, cxp["id"], hp, ss))
        leg = lambda n, to, st, talk, vm=False: {"leg": n, "call_from": "1000", "call_to": ("Voicemail<1002>" if vm else f"X<{to}>"), "status": st, "talk_duration": talk, "ring_duration": 4}
        cas = [("20261203220900.1", [leg(1,"1001","ANSWERED",8), leg(2,"1002","ANSWERED",9)], "ANSWERED"),
               ("20261203221300.1", [leg(1,"1001","ANSWERED",6), leg(2,"1002","VOICEMAIL",0,True)], "VOICEMAIL"),
               ("20261203220100.1", [leg(1,"1002","VOICEMAIL",0,True)], "VOICEMAIL"),
               ("20261203223524.1", [leg(1,"1001","ANSWERED",5), leg(2,"1002","NO ANSWER",0)], "ABANDONED")]
        for uid, legs, fin in cas:
            collecte.enregistrer_appel(c, cxp, hp, {"uid": uid, "call_type": "Internal", "call_from_number": "1000", "last_status": fin}, {"timeline": legs})
    ap = {a["parcours"] + " " + a["statut"] for a in main.indicateurs.appels(marc, hp)}
    ok(ap == {"Réception → Spa Répondu", "Réception → Spa Messagerie", "Spa Messagerie", "Réception → Spa Abandonné"}, f"parcours et statut final {ap}")
    ch = main.indicateurs.chiffres(marc, hp, "30j"); spa = [s for s in ch["par_service"] if s["nom"] == "Spa"][0]
    ok(ch["test"] and spa["transferts"] == 3 and spa["transferts_decroches"] == 1 and spa["messagerie"] == 2, f"Spa : transferts et messagerie {spa}")
    # 10. Tableau de bord : 400 appels entrants simulés sur 35 jours, onglets, cache, réglages
    import random, json, stats
    from datetime import datetime as _dt, timedelta as _td
    from zoneinfo import ZoneInfo
    random.seed(1)
    maint = _dt.now(ZoneInfo("Europe/Paris")).replace(tzinfo=None)
    with db.proprio() as c:
        for i in range(400):
            d = maint - _td(days=random.uniform(0, 35))
            d = d.replace(hour=random.choice([2, 8, 9, 10, 11, 14, 15, 17, 18, 21]))
            if d > maint: d -= _td(days=1)
            aid = c.execute("insert into appels (hotel_id, connexion_id, uid, debut, type, origine_empreinte, did, statut_final, duree_s, traitement_s) "
                            "values (%s,%s,%s,%s,'Inbound',%s,%s,'ANSWERED',%s,%s) returning id",
                            (hp, cxp["id"], f"sim{i}", d, f"emp{random.randint(1, 150)}", random.choice(["0493000010", "0494000020"]),
                             random.randint(5, 600), random.randint(5, 600))).fetchone()["id"]
            r1 = random.random() < 0.8; tr = r1 and random.random() < 0.3
            c.execute("insert into etapes (appel_id, numero, vers_numero, service_id, statut, sonnerie_s, conversation_s, attente_s, messagerie, decroche_humain) "
                      "values (%s,1,'1001',%s,%s,%s,%s,%s,false,%s)", (aid, sr, "ANSWERED" if r1 else "NO ANSWER", random.randint(2, 50), 60 if r1 else 0, random.choice([0, 0, 20]), r1))
            if tr:
                r2 = random.random() < 0.5
                c.execute("insert into etapes (appel_id, numero, vers_numero, service_id, statut, sonnerie_s, conversation_s, messagerie, decroche_humain) "
                          "values (%s,2,'1002',%s,%s,8,%s,%s,%s)", (aid, ss, "ANSWERED" if r2 else "VOICEMAIL", 40 if r2 else 0, not r2, r2))
    res = TestClient(main.app); res.cookies = pre.cookies
    for onglet in ("telephonie", "transferts", "conversationnel", "multilingue"):
        ok(pre.get(f"/h/{hp}?onglet={onglet}").status_code == 200, f"onglet {onglet}")
    st = pre.get(f"/h/{hp}/stats.json?periode=30j").json()
    cartes = {c["id"]: c for c in st["cartes"]}
    manquent = [i for i, c in cartes.items() if not c["ok"] and i[:2] in ("te", "tr")]
    ok(not manquent, f"toutes les cartes Téléphonie et Transferts disponibles (manquent : {manquent})")
    ok(all(not c["ok"] for i, c in cartes.items() if i[:2] in ("cv", "ml")), "Conversationnel et Multilingue : en attente des synthèses")
    trs = cartes["tr-services"]["donnees"]
    ok(trs["objectifs"] == [90, 90], f"objectif par défaut 90 % {trs['objectifs']}")
    prof = cartes["tel-profil"]["donnees"]
    ok(prof["nuit"][2] and not prof["nuit"][9] and prof["nuit"][22], "heures de nuit repérées (2h et 22h nuit, 9h journée)")
    ok(st["contexte"]["services"] == ["Réception", "Spa"] and len(st["contexte"]["numeros"]) == 2, "listes des filtres")
    f = pre.get(f"/h/{hp}/stats.json?periode=30j&service=Spa&type=tous&comparer=non").json()
    ok(f["contexte"]["appels"] < st["contexte"]["appels"] and f["contexte"]["comparaison"] is None, "filtre service et sans comparaison")
    ok(pre.get(f"/h/{hp}/stats.json?du=2026-11-01&au=2026-11-30").status_code == 200, "dates précises")
    ok(pre.get(f"/h/{hp}/stats.json?du=x&au=y").status_code == 400, "dates invalides refusées")
    ok(dir_.get(f"/h/{hp}/stats.json").status_code == 403, "stats d'un autre hôtel refusées")
    # réglages : objectif Spa 70 %, journée 8h-20h
    with db.proprio() as c: sid = c.execute("select id from services where hotel_id=%s and nom='Spa'", (hp,)).fetchone()["id"]
    ok(pre.get(f"/h/{hp}/reglages").status_code == 200, "page réglages")
    r = pre.post(f"/h/{hp}/reglages", data={"objectif_decroche": "85", "jour_debut": "8", "jour_fin": "20", f"service_{sid}": "70"}, follow_redirects=False)
    ok(r.status_code == 303 and "enregistre=1" in r.headers["location"], "réglages enregistrés")
    ok("erreur" in pre.post(f"/h/{hp}/reglages", data={"objectif_decroche": "85", "jour_debut": "20", "jour_fin": "8"}, follow_redirects=False).headers["location"], "réglages incohérents refusés")
    st = pre.get(f"/h/{hp}/stats.json?periode=30j").json(); cartes = {c["id"]: c for c in st["cartes"]}
    ok(cartes["tr-services"]["donnees"]["objectifs"] == [85, 70], f"objectifs global et Spa {cartes['tr-services']['donnees']['objectifs']}")
    ok(cartes["tel-profil"]["donnees"]["nuit"][21] and not cartes["tel-profil"]["donnees"]["nuit"][8], "nouvelles heures de journée")
    # pré-calcul toutes les 10 minutes
    collecte.precalculer()
    with db.proprio() as c:
        nb = c.execute("select count(*) n from stats_cache where hotel_id = %s", (hp,)).fetchone()["n"]
    ok(nb == 4, f"pré-calcul des 4 périodes ({nb})")
    ok(pre.get(f"/h/{hp}/stats.json?periode=7j").json()["contexte"]["periode"] == "7 derniers jours", "lecture depuis le cache")
    with db.web(None) as c:
        ok(c.execute("select count(*) n from stats_cache").fetchone()["n"] == 0, "cache invisible sans compte (RLS)")
    json.dumps(st)
    # 11. Santé de la connexion et changement de standard
    r = dir_.get(f"/h/{hid}/standard?test=1")
    ok("Tout fonctionne" in r.text and "Appels récupérés" in r.text and "Connexion à l&#39;API" in r.text and "Changer de standard" in r.text, "Intégrations : état de la connexion et test")
    with db.proprio() as c: avant = c.execute("select count(*) n from appels where hotel_id = %s", (hid,)).fetchone()["n"]
    r = dir_.post(f"/h/{hid}/integration/autorisation", data={"mode": "propre", "hote": "nouveau.yeastarcloud.com", "client_id": "x", "secret": "bon"}, follow_redirects=False)
    cx2 = r.headers["location"].split("cx=")[1]; ok(cx2 != str(cx), "autre standard : nouvelle connexion, l'ancienne n'est pas écrasée")
    with db.proprio() as c: ok(main.connexion_de_l_hotel(c, hid)["id"] == int(cx), "l'ancien standard reste actif tant que le nouveau n'est pas associé")
    r = dir_.post(f"/h/{hid}/integration/postes", data={"cx": cx2, "poste_201": "1", "poste_230": "1", "service_201": "Réception", "service_230": "Spa"})
    ok("ancien standard est archivé" in r.text, "changement de standard confirmé")
    with db.proprio() as c:
        ok(main.connexion_de_l_hotel(c, hid)["id"] == int(cx2), "le nouveau standard devient la connexion de l'organisation")
        ok(c.execute("select count(*) n from postes where connexion_id = %s and hotel_id = %s and valable_au is null", (cx, hid)).fetchone()["n"] == 0, "téléphones de l'ancien standard clos")
        ok(c.execute("select archive_le from pbx_connexions where id = %s", (cx,)).fetchone()["archive_le"] is None, "PBX mutualisé non archivé : il sert d'autres clients")
        cx2row = c.execute("select * from pbx_connexions where id = %s", (cx2,)).fetchone(); cxrow = c.execute("select * from pbx_connexions where id = %s", (cx,)).fetchone()
    res2 = collecte.collecter(cx2row); res1 = collecte.collecter(cxrow)
    with db.proprio() as c: apres = c.execute("select count(*) n from appels where hotel_id = %s", (hid,)).fetchone()["n"]
    ok(apres == avant and res2["nouveaux"] == 0, f"pas de doublon d'appels après le changement ({avant} → {apres})")
    r = dir_.post(f"/h/{hid}/integration/autorisation", data={"mode": "propre", "hote": "nouveau.yeastarcloud.com", "client_id": "y", "secret": "bon"}, follow_redirects=False)
    ok(r.headers["location"].endswith(f"cx={cx2}"), "même standard, nouvelles clés : la connexion continue")
    r = dir_.post(f"/h/{hid}/integration/autorisation", data={"mode": "propre", "hote": "troisieme.yeastarcloud.com", "client_id": "x", "secret": "bon"}, follow_redirects=False)
    cx3 = r.headers["location"].split("cx=")[1]
    dir_.post(f"/h/{hid}/integration/postes", data={"cx": cx3, "poste_201": "1", "service_201": "Réception"})
    with db.proprio() as c:
        a2 = c.execute("select archive_le, secret_chiffre from pbx_connexions where id = %s", (cx2,)).fetchone()
    ok(a2["archive_le"] is not None and a2["secret_chiffre"] is None, "ancien standard propre archivé, clés effacées")
    ok("ancien(s) standard(s) archivé(s)" in dir_.get(f"/h/{hid}/standard").text, "standards archivés signalés")
    # Période personnalisée (dates et heures) : statistiques, journal, export
    r = dir_.get(f"/h/{hid}/stats.json", params={"du": "2026-12-04T10:00", "au": "2026-12-04T10:12"})
    ok(r.status_code == 200 and r.json()["contexte"]["periode"] == "du 04/12/2026 10 h au 04/12/2026 10 h12", f"statistiques sur une période avec heures ({r.json()['contexte']['periode']})")
    tous = dir_.get(f"/h/{hid}/stats.json", params={"du": "2026-12-04", "au": "2026-12-04"}).json()["contexte"]["appels"]
    ok(r.json()["contexte"]["appels"] < tous, "les heures restreignent bien la période")
    ok(dir_.get(f"/h/{hid}/stats.json", params={"du": "2026-12-04T10:00x", "au": "2026-12-04"}).status_code == 400, "date invalide refusée")
    ok("Personnalisée (dates et heures)" in dir_.get(f"/h/{hid}/tableau/telephonie").text, "choix Personnalisée sur les pages de statistiques")
    r = dir_.get(f"/h/{hid}/journal", params={"periode": "dates", "du": "2026-12-04T10:14", "au": "2026-12-04T10:16"})
    ok("du 04/12/2026 10 h14 au 04/12/2026 10 h16" in r.text and "journal.csv?du=2026-12-04T10%3A14" in r.text, "journal filtré par dates et heures, export CSV de la même période")
    csv_ = dir_.get(f"/h/{hid}/journal.csv", params={"du": "2026-12-04T10:14", "au": "2026-12-04T10:16"})
    ok(csv_.text.count("\n") == 2 and "20261204-1014" in csv_.headers["content-disposition"], "export CSV limité à la période")
    ok(dir_.get(f"/h/{hid}/journal", params={"periode": "7j", "du": "2026-12-04T10:14", "au": "2026-12-04T10:16"}).text.count("7 derniers jours") >= 1, "raccourci choisi : les dates laissées dans le formulaire sont ignorées")
    ok("Personnalisée (dates et heures)" in dir_.get(f"/h/{hid}/export").text, "export : choix de la période")
    # Comptes rendus automatiques
    import comptes_rendus as cr
    from datetime import datetime as _dt
    d, f, lib = cr.periode("semaine", "Europe/Paris", _dt(2026, 12, 9, 10, 0))
    ok((d, f) == (_dt(2026, 11, 30), _dt(2026, 12, 7)), f"semaine précédente : du lundi au lundi ({lib})")
    d, f, lib = cr.periode("mois", "Europe/Paris", _dt(2026, 12, 1, 7, 0))
    ok((d, f, lib) == (_dt(2026, 11, 1), _dt(2026, 12, 1), "novembre 2026"), "mois précédent")
    ok(cr.prochaine_echeance("hebdo", "Europe/Paris", _dt(2026, 12, 9, 10)) == _dt(2026, 12, 14, 7), "prochain envoi hebdo : lundi 7 h")
    ok(cr.prochaine_echeance("mensuel", "Europe/Paris", _dt(2026, 12, 1, 6)) == _dt(2026, 12, 1, 7), "prochain envoi mensuel : le 1er à 7 h")
    ok("Analyses automatiques" in dir_.get(f"/h/{hid}/rapports/automatiques").text, "page Analyses automatiques")
    dir_.post(f"/h/{hid}/comptes-rendus/programmes", data={"nom": "Point hebdo", "modele": "complet", "frequence": "hebdo", "jour_semaine": "0", "heure": "07:00", "destinataires": "direction@hotel.test, pas-une-adresse"})
    with db.proprio() as c: prog = c.execute("select * from comptes_rendus_programmes where hotel_id = %s", (hid,)).fetchone()
    ok(prog and list(prog["destinataires"]) == ["direction@hotel.test"] and prog["actif"], "envoi hebdo programmé, adresses invalides écartées")
    n0 = len(mails)
    r = dir_.post(f"/h/{hid}/comptes-rendus/maintenant", data={"modele": "complet", "periode": "perso", "du": "2026-12-04T00:00", "au": "2026-12-05T00:00", "destinataires": "claire@hotel.test"}, follow_redirects=False)
    ok(r.status_code == 303 and "/documents/" in r.headers["location"], "compte rendu ponctuel sur une période personnalisée")
    doc_url = r.headers["location"].split("?")[0]
    envoi = mails[n0:]
    ok(len(envoi) == 1 and envoi[0][3] and envoi[0][3][0][1][:4] == b"%PDF" and "Compte rendu" in envoi[0][1], "compte rendu envoyé par e-mail avec le PDF en pièce jointe")
    r = dir_.get(doc_url); ok("Graphiques" in r.text and "Chiffres clés" in r.text and "Appels reçus" in r.text and "Points d'attention" in r.text and "du 04/12/2026 0 h au 05/12/2026 0 h" in r.text, "compte rendu consultable en ligne")
    with db.proprio() as c: contenu = c.execute("select contenu from documents where id = %s", (int(doc_url.rsplit("/", 1)[1]),)).fetchone()["contenu"]
    ok(contenu["tuiles"][0]["valeur"] >= 1, f"compte rendu calculé sur les vrais appels ({contenu['tuiles'][0]['valeur']} reçus)")
    r = dir_.get(doc_url + "/pdf"); ok(r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF", "téléchargement en PDF")
    dir_.post(doc_url + "/envoyer", data={"destinataires": "associe@hotel.test"})
    ok(mails[-1][0] == "associe@hotel.test" and mails[-1][3], "bouton Envoyer par e-mail")
    r = dir_.get(f"/h/{hid}/rapports/automatiques")
    ok("Historique des analyses automatiques" in r.text and "Renvoyer par e-mail" in r.text and "Serveur d&#39;e-mail non configuré" in r.text, "historique des comptes rendus sous les envois automatiques, avec le résultat de l'envoi")
    r = dir_.get(f"/h/{hid}/rapports/generes", follow_redirects=False); ok(r.status_code == 303 and "/rapports/automatiques" in r.headers["location"], "ancien onglet redirigé vers l'historique")
    r = dir_.get(f"/h/{hid}/rapports/documents"); ok("Compte rendu" in r.text and "Type" in r.text and "PDF" in r.text, "Documents générés : tous les documents, avec filtres")
    ok("Aucun document avec ces filtres" in dir_.get(f"/h/{hid}/rapports/documents", params={"genre": "document"}).text, "filtre par type")
    ok("Compte rendu ·" in dir_.get(f"/h/{hid}/rapports/documents", params={"du": "2020-01-01", "au": "2099-01-01"}).text, "filtre par date")
    ok("Aucune analyse pour l&#39;instant" in dir_.get(f"/h/{hid}/rapports/historique").text or "Aucune analyse pour l'instant" in dir_.get(f"/h/{hid}/rapports/historique").text, "historique des analyses")
    with db.proprio() as c: ok(c.execute("select envois->-1->'statuts' s from documents where hotel_id = %s order by id limit 1", (hid,)).fetchone()["s"] is not None, "résultat de chaque envoi gardé")
    ok(pre.get(doc_url, follow_redirects=False).status_code in (303, 403), "le prestataire Intégration n'accède pas aux comptes rendus")
    with db.proprio() as c: c.execute("update comptes_rendus_programmes set prochain = now() - interval '1 minute' where id = %s", (prog["id"],))
    n0 = len(mails)
    ok(cr.echeances() == 1 and mails[n0][0] == "direction@hotel.test", "envoi automatique à l'échéance")
    with db.proprio() as c:
        p2 = c.execute("select prochain from comptes_rendus_programmes where id = %s", (prog["id"],)).fetchone()["prochain"]
        nb = c.execute("select count(*) n from documents where programme_id = %s", (prog["id"],)).fetchone()["n"]
        nt = c.execute("select count(*) n from notifications where hotel_id = %s and titre like 'Analyse automatique %%envoyée :%%'", (hid,)).fetchone()["n"]
    ok(nb == 1 and nt >= 1 and p2 > __import__("datetime").datetime.now(__import__("datetime").timezone.utc), "compte rendu rangé, notification, prochaine échéance planifiée")
    ok(cr.echeances() == 0, "pas de double envoi")
    # Analyses automatiques : demande écrite, jour et heure, téléphones ciblés, générateur IA
    ok(cr.prochaine_echeance("hebdo", "Europe/Paris", _dt(2026, 12, 9, 10), jour=1, heure=8) == _dt(2026, 12, 15, 8), "chaque mardi à 8 h")
    ok(cr.prochaine_echeance("quotidien", "Europe/Paris", _dt(2026, 12, 9, 10), heure=8, minute=30) == _dt(2026, 12, 10, 8, 30), "chaque jour à 8 h 30")
    ok(cr.prochaine_echeance("mensuel", "Europe/Paris", _dt(2026, 12, 20, 10), jour=15, heure=9) == _dt(2027, 1, 15, 9), "le 15 de chaque mois")
    r = dir_.post(f"/h/{hid}/comptes-rendus/programmes", data={"modele": "personnalise", "demande": "court"}, follow_redirects=False)
    ok("erreur=" in r.headers["location"], "analyse personnalisée sans demande refusée")
    dir_.post(f"/h/{hid}/comptes-rendus/programmes", data={"nom": "Manqués accueil", "modele": "personnalise", "demande": "Analyse les appels manqués de la réception et propose des solutions.",
              "frequence": "hebdo", "jour_semaine": "1", "heure": "08:00", "couverture": "7j", "cibles": ["Réception", "Inconnu"], "destinataires": "direction@hotel.test"})
    with db.proprio() as c: pa = c.execute("select * from comptes_rendus_programmes where nom = 'Manqués accueil'").fetchone()
    ok(pa and pa["modele"] == "personnalise" and list(pa["cibles"]) == ["Réception"] and pa["jour"] == 1 and pa["heure"] == 8 and pa["prochain"].astimezone(__import__("zoneinfo").ZoneInfo("Europe/Paris")).weekday() == 1, "analyse personnalisée programmée chaque mardi à 8 h, téléphone ciblé")
    r = dir_.get(f"/h/{hid}/rapports/automatiques"); ok("Chaque mardi à 8 h" in r.text and "Analyse les appels manqués" in r.text, "analyse programmée affichée")
    # IA absente : le compte rendu complet part quand même, avec la raison
    r = dir_.post(f"/h/{hid}/comptes-rendus/maintenant", data={"modele": "personnalise", "demande": "Quels créneaux manquent de personnel ?", "periode": "perso", "du": "2026-12-04T00:00", "au": "2026-12-05T00:00"}, follow_redirects=False)
    ok("pas+pu+%C3%AAtre+r%C3%A9dig%C3%A9e" in r.headers["location"] or "pas%20pu" in r.headers["location"], "sans clé IA : compte rendu complet à la place, raison affichée")
    # Générateur IA simulé
    import analyste, json as _json
    vu = {}
    def ia_sim(req):
        vu["corps"] = _json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": _json.dumps({"titre": "Appels manqués à l'accueil",
            "resume": "La réception a manqué 1 appel sur 1, rappeler le 0612345678.", "sections": [{"titre": "Quand", "texte": "Le vendredi matin.", "points": ["10 h-11 h"]}],
            "recommandations": ["Renforcer l'accueil le vendredi matin."],
            "graphiques": [{"cle": "issues", "commentaire": "Rappeler le 0612345678 : un appel sur un manqué."}, {"cle": "inventé", "commentaire": "x"}]})}}], "usage": {"prompt_tokens": 4000, "completion_tokens": 600}})
    import config as _config
    _config.IA_ACTIVE = True
    try:
        with db.proprio() as c:
            d_ia = cr.generer(c, hid, _dt(2026, 12, 4), _dt(2026, 12, 5), "le 04/12", modele="personnalise",
                              demande="Analyse les appels manqués.", cibles=["Spa"], http=httpx.Client(transport=httpx.MockTransport(ia_sim)))
    finally:
        _config.IA_ACTIVE = False
    envoye = _json.dumps(vu["corps"], ensure_ascii=False)
    ok(d_ia["contenu"]["analyse"]["titre"] == "Appels manqués à l'accueil" and "0612345678" not in _json.dumps(d_ia["contenu"]), "analyse rédigée par l'IA, numéros retirés")
    interne = _json.loads(vu["corps"]["messages"][1]["content"])
    ok(interne["demande"] == "Analyse les appels manqués." and "origine_empreinte" not in envoye and "0611111111" not in envoye and interne["donnees"]["telephones_cibles"] == ["Spa"], "l'IA reçoit la demande et des données anonymisées, ciblées")
    ok(d_ia["contenu"]["tuiles"][0]["valeur"] == 1, "téléphone ciblé : seuls ses appels sont comptés")
    ok(float(d_ia["cout_euros"]) > 0 and main.audio.consommation(hid)["cout_analyses"] > 0, "coût IA de l'analyse compté dans le suivi des coûts")
    r = dir_.get(f"/h/{hid}/documents/{d_ia['id']}"); ok("Recommandations" in r.text and "Votre demande" in r.text, "analyse consultable en ligne")
    pdf_ia = dir_.get(f"/h/{hid}/documents/{d_ia['id']}/pdf").content
    pages_ia = len(re.findall(rb"/Type /Page\b(?!s)", pdf_ia))
    ok(pdf_ia[:4] == b"%PDF" and 1 <= pages_ia <= 3, f"analyse en PDF synthétique ({pages_ia} page(s) : verdict, réponse, points, conseil)")
    s_ia = d_ia["contenu"]["synthese"]
    ok(s_ia["verdict"]["niveau"] in ("ok", "att", "ko") and s_ia["verdict"]["titre"] and len(s_ia["indicateurs"]) == 4
       and all("habituel" in i for i in s_ia["indicateurs"]), "lecture synthétique : verdict et 4 chiffres avec leur repère habituel")
    ok(interne["donnees"]["lecture_calculee"]["verdict"]["titre"] == s_ia["verdict"]["titre"], "l'analyste reçoit le verdict calculé")
    figs = cr.graphiques_du_document(d_ia["contenu"])
    ok([f["cle"] for f in figs] == ["issues"] and "0612345678" not in figs[0]["commentaire"], "graphiques choisis par l'analyste parmi la liste prévue, commentaires anonymisés")
    ok("Issue des appels" in r.text and 'class="empile"' in r.text, "mêmes graphiques sur la page en ligne")
    import pdf_rapport
    ok(pdf_rapport.construire_pdf({k: v for k, v in contenu.items() if k != "series"}, cr.graphiques_du_document({k: v for k, v in contenu.items() if k != "series"}), "https://x")[:4] == b"%PDF", "anciens comptes rendus (sans séries) toujours imprimables")
    # Nouvelle analyse : question, période, téléphones, conversation, PDF, historique
    r = dir_.get(f"/h/{hid}/rapports/analyse", params={"periode": "dates", "du": "2026-12-04T00:00", "au": "2026-12-05T00:00", "cible": "Réception"})
    ok('value="2026-12-04T00:00"' in r.text and 'value="Réception" checked' in r.text and "Lancer l" in r.text and "exemple simulé" not in r.text, "« Approfondir cette période » pré-remplit la période et le téléphone")
    ok('id="approfondir"' in dir_.get(f"/h/{hid}").text, "bouton Approfondir cette période sur la vue d'ensemble")
    r = dir_.post(f"/h/{hid}/analyses", data={"q": "court", "periode": "7j"}, follow_redirects=False)
    ok("erreur=" in r.headers["location"], "question trop courte refusée")
    r = dir_.post(f"/h/{hid}/analyses", data={"q": "Quels créneaux manquent de personnel ?", "periode": "dates", "du": "2026-12-05T00:00", "au": "2026-12-04T00:00"}, follow_redirects=False)
    ok("P%C3%A9riode%20invalide" in r.headers["location"] or "Période" in __import__("urllib.parse").parse.unquote(r.headers["location"]), "période à l'envers refusée")
    r = dir_.post(f"/h/{hid}/analyses", data={"q": "Quels créneaux manquent de personnel ?", "periode": "dates", "du": "2026-12-04T00:00", "au": "2026-12-05T00:00"}, follow_redirects=False)
    ok(r.status_code == 303 and "/documents/" in r.headers["location"] and "erreur=" in r.headers["location"], "sans clé IA : l'analyse est gardée avec les chiffres, raison affichée")
    import types as _types
    analyste.httpx = _types.SimpleNamespace(Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(ia_sim)), HTTPError=httpx.HTTPError)
    _config.IA_ACTIVE = True
    try:
        r = dir_.post(f"/h/{hid}/analyses", data={"q": "Quels créneaux manquent de personnel ?", "periode": "dates", "du": "2026-12-04T00:00", "au": "2026-12-05T00:00", "cibles": ["Réception"]}, follow_redirects=False)
        did = int(r.headers["location"].split("/documents/")[1].split("#")[0].split("?")[0])
        ok("erreur=" not in r.headers["location"] and r.headers["location"].endswith("#conversation"), "analyse lancée, réponse de l'assistant")
        with db.proprio() as c: d1 = c.execute("select * from documents where id = %s", (did,)).fetchone()
        ok(d1["genre"] == "document" and len(d1["contenu"]["echanges"]) == 2 and d1["contenu"]["cibles"] == ["Réception"] and d1["contenu"]["analyse"]["titre"], "analyse enregistrée avec la question, la réponse et le téléphone choisi")
        r = dir_.post(f"/h/{hid}/documents/{did}/preciser", data={"q": "Concentre-toi sur le matin."}, follow_redirects=False)
        ok(r.status_code == 303 and "erreur=" not in r.headers["location"], "précision envoyée dans la conversation")
        interne = _json.loads(vu["corps"]["messages"][1]["content"])
        ok(interne["demande"] == "Concentre-toi sur le matin." and interne["echanges_precedents"][0]["demande"] == "Quels créneaux manquent de personnel ?", "l'assistant reçoit les échanges précédents")
    finally:
        _config.IA_ACTIVE = False
        analyste.httpx = httpx
    with db.proprio() as c: d2 = c.execute("select * from documents where id = %s", (did,)).fetchone()
    ok(len(d2["contenu"]["echanges"]) == 4 and d2["contenu"]["precisions"] == ["Concentre-toi sur le matin."] and float(d2["cout_euros"]) > float(d1["cout_euros"]) and d2["maj_le"] > d1["maj_le"], "conversation gardée, coût IA cumulé")
    r = dir_.get(f"/h/{hid}/documents/{did}")
    ok("Conversation avec l" in r.text and "Concentre-toi sur le matin." in r.text and "Générer le PDF" in r.text and "Issue des appels" in r.text, "conversation, graphiques et PDF sur la page de l'analyse")
    ok(dir_.get(f"/h/{hid}/documents/{did}/pdf").content[:4] == b"%PDF", "PDF de l'analyse")
    dir_.post(f"/h/{hid}/documents/{did}/envoyer", data={"destinataires": "direction@hotel.test"}); ok(mails[-1][0] == "direction@hotel.test" and mails[-1][3], "analyse envoyée par e-mail")
    r = dir_.get(f"/h/{hid}/rapports/historique"); ok("Quels créneaux manquent de personnel" in r.text and "Reprendre" in r.text and "2 échanges" in r.text, "historique des analyses : question, échanges, reprendre")
    ok("Analyse manuelle" in dir_.get(f"/h/{hid}/rapports/documents", params={"genre": "document"}).text, "analyse rangée dans Documents générés")
    ok(dir_.post(doc_url + "/preciser", data={"q": "encore"}, follow_redirects=False).status_code == 404, "un compte rendu automatique ne se poursuit pas en conversation")
    _etat = main.abonnement.etat
    main.abonnement.etat = lambda h, u=0.0: {**_etat(h, u), "pause": True}
    try:
        r = dir_.post(f"/h/{hid}/analyses", data={"q": "Quels créneaux manquent de personnel ?", "periode": "7j"}, follow_redirects=False)
        ok("forfait" in __import__("urllib.parse").parse.unquote(r.headers["location"]), "forfait atteint : nouvelle analyse refusée")
        ok("forfait d&#39;analyse de ce mois est atteint" in dir_.get(f"/h/{hid}/rapports/analyse").text or "forfait d'analyse de ce mois est atteint" in dir_.get(f"/h/{hid}/rapports/analyse").text, "forfait atteint affiché")
    finally:
        main.abonnement.etat = _etat
    # Envoi unique : part une fois puis s'arrête
    dir_.post(f"/h/{hid}/comptes-rendus/programmes", data={"nom": "Une fois", "modele": "complet", "frequence": "unique", "date_unique": "2026-12-01T08:00", "destinataires": "direction@hotel.test"})
    with db.proprio() as c: c.execute("update comptes_rendus_programmes set actif = false where nom = 'Manqués accueil'")
    ok(cr.echeances() == 1, "envoi unique à son heure")
    with db.proprio() as c: ok(c.execute("select actif from comptes_rendus_programmes where nom = 'Une fois'").fetchone()["actif"] is False, "envoi unique terminé ensuite")
    dir_.post(f"/h/{hid}/comptes-rendus/programmes/{prog['id']}/supprimer")
    with db.proprio() as c: ok(c.execute("select count(*) n from documents where programme_id is null and hotel_id = %s", (hid,)).fetchone()["n"] >= 2, "envoi supprimé, comptes rendus gardés")
    r = pre.get("/"); ok(r.url.path == f"/h/{hp}" and "Espace prestataire" not in r.text, "prestataire qui est aussi client : agit comme un client")
    # Support : formulaire, demande suivie, réponses de l'administration CallPlot, notifications
    import support as _support, conservation, urllib.parse as _up
    main.config.EMAIL_SUPPORT = "support@callplot.test"
    ok("Envoyer ma demande" in dir_.get("/support").text, "page Support : formulaire")
    r = dir_.post("/support/demandes", data={"objet": "x", "description": "court"}, follow_redirects=False); ok("erreur=" in r.headers["location"], "demande incomplète refusée")
    n0 = len(mails)
    r = dir_.post("/support/demandes", data={"categorie": "probleme", "objet": "Le journal est vide", "description": "Depuis ce matin, le journal n'affiche plus les appels d'hier."}, follow_redirects=False)
    did_s = int(r.headers["location"].split("/support/demandes/")[1].split("?")[0])
    ok({m[0] for m in mails[n0:]} == {"support@callplot.test", "claire@hotel.test"} and any(f"S-{did_s:05d}" in m[1] for m in mails[n0:]), "demande envoyée : e-mail au support et accusé de réception avec la référence")
    r = dir_.get("/support/demandes"); ok("Le journal est vide" in r.text and "En attente" in r.text and f"S-{did_s:05d}" in r.text, "Mes demandes : référence, synthèse, statut")
    ok("Aucune demande avec ce statut" in dir_.get("/support/demandes?statut=resolue").text, "filtre par statut")
    ok(pre.get(f"/support/demandes/{did_s}").status_code == 404, "la demande d'un autre n'est pas visible")
    ok(pre.get("/admin/support").status_code == 404, "administration du support réservée")
    main.config.ADMINS = {"marc@presta.test"}
    ok("Le journal est vide" in pre.get("/admin/support").text, "administration : demandes à traiter")
    n0 = len(mails); pre.post(f"/admin/support/{did_s}", data={"texte": "Nous regardons, la collecte a repris.", "statut": "en_cours"})
    with db.proprio() as c:
        nt = c.execute("select count(*) n from notifications where utilisateur_id = %s and titre like %s", (claire, f"Demande S-{did_s:05d} : en cours")).fetchone()["n"]
    ok(nt == 1 and mails[-1][0] == "claire@hotel.test" and "la collecte a repris" in mails[-1][2], "réponse et changement de statut : notification et e-mail")
    ok("Nous regardons" in dir_.get(f"/support/demandes/{did_s}").text and "En cours" in dir_.get(f"/support/demandes/{did_s}").text, "la réponse apparaît dans la demande")
    pre.post(f"/admin/support/{did_s}", data={"statut": "resolue"})
    dir_.post(f"/support/demandes/{did_s}/message", data={"texte": "C'est revenu, merci, mais une question encore."})
    with db.proprio() as c: st = c.execute("select statut, jsonb_array_length(echanges) n from demandes_support where id = %s", (did_s,)).fetchone()
    ok(st["statut"] == "en_attente" and st["n"] == 3 and mails[-1][0] == "support@callplot.test", "message du client sur une demande résolue : rouverte, support prévenu")
    main.config.ADMINS = set(); main.config.EMAIL_SUPPORT = ""
    # Conservation : rappels J-30 et J-7, puis suppression 90 jours après la fin (simulation d'abord), factures gardées
    from datetime import datetime as _d, timedelta as _td, timezone as _tz
    def _fin(jours):
        with db.proprio() as c: c.execute("update hotels set abonnement = 'termine', termine_le = %s where id = %s", (_d.now(_tz.utc) - _td(days=jours), hd))
    with db.proprio() as c:
        c.execute("insert into paiements_simules (hotel_id, formule, montant) values (%s, 'essentiel', 58.80)", (hd,))
        c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{administration}') on conflict do nothing", (hd, dirdunes["id"]))
    _fin(30); ok(conservation.passage()["rappels_j30"] == [], "rien avant J-30")
    _fin(61)
    ok("Hôtel des Dunes" in conservation.passage(simulation=True)["rappels_j30"], "simulation : rappel J-30 prévu")
    with db.proprio() as c: ok(c.execute("select rappel_j30_le from hotels where id = %s", (hd,)).fetchone()["rappel_j30_le"] is None, "simulation : rien n'est envoyé")
    n0 = len(mails); r = conservation.passage()
    with db.proprio() as c: nr = c.execute("select count(*) n from notifications where utilisateur_id = %s and titre like 'Données de Hôtel des Dunes supprimées dans 30 jours'", (dirdunes["id"],)).fetchone()["n"]
    ok("Hôtel des Dunes" in r["rappels_j30"] and nr == 1 and any(m[0] == "dir@dunes.test" and "/export" in m[2] for m in mails[n0:]), "rappel J-30 : notification et e-mail avec l'export")
    ok("Hôtel des Dunes" not in conservation.passage()["rappels_j30"], "rappel J-30 envoyé une seule fois")
    _fin(84); ok("Hôtel des Dunes" in conservation.passage()["rappels_j7"], "rappel J-7")
    _fin(91)
    with db.proprio() as c:
        c.execute("insert into documents (hotel_id, genre, titre, contenu) values (%s, 'compte_rendu', 'test', '{}')", (hd,))
    r = conservation.passage(simulation=True)
    with db.proprio() as c:
        encore = c.execute("select count(*) n from documents where hotel_id = %s", (hd,)).fetchone()["n"]
        js = c.execute("select count(*) n from suppressions_donnees where hotel_id = %s and simulation", (hd,)).fetchone()["n"]
    ok(r["suppressions"] and r["suppressions"][0]["details"]["documents"] == 1 and encore == 1 and js == 1, "simulation de suppression : comptée et journalisée, rien supprimé")
    n0 = len(mails); r = conservation.passage()
    with db.proprio() as c:
        reste = {t: c.execute(f"select count(*) n from {t} where hotel_id = %s", (hd,)).fetchone()["n"] for t in ("documents", "membres_hotel", "pbx_connexions", "acces_prestataire")}
        h_ = c.execute("select donnees_supprimees_le, nom from hotels where id = %s", (hd,)).fetchone()
        fact = c.execute("select count(*) n from paiements_simules where hotel_id = %s", (hd,)).fetchone()["n"]
        jr = c.execute("select details from suppressions_donnees where hotel_id = %s and not simulation", (hd,)).fetchone()
    ok(r["suppressions"] and not any(reste.values()) and h_["donnees_supprimees_le"] and fact == 1 and jr["details"]["factures_gardees"] == 1, f"suppression à J+90 : données supprimées, factures gardées, journalisée {reste}")
    ok(any(m[0] == "dir@dunes.test" and "supprimées" in m[1] for m in mails[n0:]), "e-mail de confirmation de suppression")
    ok(conservation.passage()["suppressions"] == [], "une seule suppression")
    # Back office : réservé aux administrateurs CallPlot, vues d'ensemble, actions confirmées et journalisées
    ok(pre.get("/admin").status_code == 404 and dir_.get("/admin/organisations").status_code == 404, "back office réservé")
    main.config.ADMINS = {"marc@presta.test"}
    ok("Back office CallPlot" in pre.get("/support").text and "Back office CallPlot" not in dir_.get("/support").text, "lien Back office dans le menu, pour l'admin seulement")
    r = pre.get("/admin"); ok(r.status_code == 200 and all(x in r.text for x in ("Comptes payants", "Essais en cours", "Coût IA du mois", "Impayés", "Dernières organisations")), "back office : tableau de bord")
    r = pre.get("/admin/organisations?q=Ki"); ok("Ki Space" in r.text and "Cabinet Martin" not in r.text, "organisations : recherche")
    r = pre.get(f"/admin/organisations/{hid}"); ok(r.status_code == 200 and "claire@hotel.test" in r.text and "Standard" in r.text and "Presta SAS" in r.text, "fiche organisation : membres, standard, prestataire")
    ok(pre.get("/admin/organisations/inconnue").status_code == 404, "fiche inconnue : 404")
    ok("Presta SAS" in pre.get("/admin/prestataires").text, "prestataires et leurs clients")
    ok(pre.get("/admin/standards").status_code == 200 and "Erreurs 24 h" in pre.get("/admin/standards").text, "standards : état et synchronisation")
    ok(pre.get("/admin/integrations").status_code == 200, "intégrations demandées")
    with db.proprio() as c: c.execute("update hotels set abonnement = 'essai', essai_fin = now() - interval '1 day', suspendu_le = null where id = %s", (hc,))
    ok(anonyme.get(f"/h/{hc}", follow_redirects=False).status_code == 303, "essai terminé : accès fermé")
    r = pre.post(f"/admin/organisations/{hc}/action", data={"action": "prolonger_essai", "jours": "7"}); ok("Cochez la case" in r.text, "action sans confirmation refusée")
    r = pre.post(f"/admin/organisations/{hc}/action", data={"action": "prolonger_essai", "jours": "7", "confirmer": "oui"})
    with db.proprio() as c: fin = c.execute("select essai_fin > now() + interval '6 days' ok from hotels where id = %s", (hc,)).fetchone()["ok"]
    ok("Essai prolongé de 7 jour" in r.text and fin and anonyme.get(f"/h/{hc}", follow_redirects=False).status_code == 200, "essai prolongé : accès rouvert")
    pre.post(f"/admin/organisations/{hc}/action", data={"action": "formule", "formule": "essentiel", "motif": "virement reçu", "confirmer": "oui"})
    ok(main.hotel(hc)["abonnement"] == "actif" and main.hotel(hc)["formule"] == "essentiel", "formule activée à la main")
    r = pre.post(f"/admin/organisations/{hc}/action", data={"action": "suspendre", "confirmer": "oui"}); ok("motif" in r.text, "suspension sans motif refusée")
    pre.post(f"/admin/organisations/{hc}/action", data={"action": "suspendre", "motif": "Usage abusif", "confirmer": "oui"})
    r = anonyme.get(f"/h/{hc}"); ok(r.url.path == f"/h/{hc}/abonnement" and "Compte suspendu" in r.text, "compte suspendu : seule la page abonnement s'ouvre")
    ok(anonyme.post(f"/h/{hc}/abonnement/souscrire", data={"formule": "pro"}).status_code == 403, "compte suspendu : pas de réouverture par souscription")
    ok(anonyme.get(f"/h/{hc}/export").status_code == 200, "compte suspendu : export possible")
    pre.post(f"/admin/organisations/{hc}/action", data={"action": "reactiver", "confirmer": "oui"})
    ok(anonyme.get(f"/h/{hc}", follow_redirects=False).status_code == 200, "compte réactivé")
    r = TestClient(main.app).post("/lien-magique", data={"email": "nouveau@inscrit.test"}); ok("Saisissez votre code" in r.text, "code de connexion pour une adresse sans compte")
    with db.proprio() as c: nid = c.execute("select id from utilisateurs where email = 'nouveau@inscrit.test'").fetchone()["id"]
    ok("nouveau@inscrit.test" in pre.get("/admin").text, "tableau de bord : comptes non vérifiés")
    n0 = len(mails); r = pre.post(f"/admin/utilisateurs/{nid}/verification", data={"retour": "/admin"})
    ok("renvoyé à nouveau@inscrit.test" in r.text and mails[-1][0] == "nouveau@inscrit.test" and code_de(mails[-1]), "renvoi de l'e-mail de vérification")
    r = pre.get("/admin/journal")
    ok(all(x in r.text for x in ("Essai prolongé", "Formule activée", "Compte suspendu", "Compte réactivé", "E-mail de vérification renvoyé", "Données supprimées (90 jours)", "Usage abusif")), "journal : actions et suppressions automatiques")
    with db.proprio() as c: nj = c.execute("select count(*) n from journal_admin where par_email = 'marc@presta.test'").fetchone()["n"]
    ok(nj == 5, "chaque action est journalisée")
    ok("Usage abusif" in pre.get(f"/admin/organisations/{hc}").text, "journal sur la fiche de l'organisation")
    main.config.ADMINS = set()
    # Historique : import au choix en arrière-plan, anciens appels jamais transcrits sans demande, aides
    import historique, audio as _audio
    from datetime import datetime as _dt, timedelta as _tdl
    vieux_uid = (_dt.now() - _tdl(days=60)).strftime("%Y%m%d%H%M%S") + ".9"
    tres_vieux = (_dt.now() - _tdl(days=500)).strftime("%Y%m%d%H%M%S") + ".9"
    _req = FauxClient.requete
    def _req_hist(self, chemin, **p):
        if "cdr/list" in chemin:
            return {"data": [{"uid": vieux_uid, "call_from_number": "0633333333", "call_to_number": "201", "call_type": "Inbound", "dids": [{"number": "0493000010"}], "call_duration": 90},
                             {"uid": tres_vieux, "call_from_number": "0633333333", "call_to_number": "201", "call_type": "Inbound", "dids": [{"number": "0493000010"}], "call_duration": 90}]}
        if "cdr/detail" in chemin and p.get("uid") in (vieux_uid, tres_vieux):
            return {"data": {"timeline": [{"leg": 1, "call_from_number": "0633333333", "call_to": "X<201>", "status": "ANSWERED", "talk_duration": 80, "ring_duration": 4}]}}
        return _req(self, chemin, **p)
    FauxClient.requete = _req_hist
    with db.proprio() as c:
        c.execute("update hotels set transcription = true, transcription_depuis = now() where id = %s", (hid,))
        cxh = main.connexion_de_l_hotel(c, hid)
    r = dir_.get(f"/h/{hid}/standard"); ok("Historique des appels" in r.text and "Périmètre d'enregistrement" in r.text and "Analyser les conversations des appels passés" in r.text, "Intégrations : historique, analyse du passé et guide d'enregistrement Yeastar")
    r = dir_.post(f"/h/{hid}/historique", data={"jours": "180"}); ok("historique lancé (6 derniers mois)" in r.text and "Import en cours" in r.text, "import de l'historique lancé, progression affichée")
    ok(dir_.get(f"/h/{hid}/historique.json").json()["en_cours"] is True, "progression en JSON")
    historique.avancer(5)
    with db.proprio() as c:
        imp = c.execute("select * from imports_historique where hotel_id = %s order by id desc limit 1", (hid,)).fetchone()
        a_vieux = c.execute("select id from appels where uid = %s", (vieux_uid,)).fetchone()
        a_tres = c.execute("select id from appels where uid = %s", (tres_vieux,)).fetchone()
    ok(imp["termine_le"] and imp["importes"] == 1 and a_vieux and not a_tres, "historique de 6 mois importé, rien au-delà")
    ok(dir_.get(f"/h/{hid}/historique.json").json()["en_cours"] is False, "import terminé")
    _audio.preparer()
    with db.proprio() as c:
        ok(not c.execute("select 1 from traitements_audio where appel_id = %s", (a_vieux["id"],)).fetchone(), "un appel ancien n'est pas transcrit automatiquement")
        pass
    FauxClient.enregistrements = lambda self, page, page_size=100: [
        {"id": 901, "uid": vieux_uid, "duration": 80, "time": "x"}, {"id": 902, "uid": "20260101000000.7", "duration": 30}] if page == 1 else []
    r = dir_.get(f"/h/{hid}/reglages"); ok("Rechercher sur le standard" not in r.text and "standard#passe" in r.text, "Organisation : renvoi vers Intégrations pour le passé")
    r = dir_.get(f"/h/{hid}/standard"); ok("Rechercher sur le standard" in r.text, "Intégrations : recherche des enregistrements sur le standard")
    r = dir_.post(f"/h/{hid}/integrations/rechercher-enregistrements", data={"jours": "90"})
    ok("Ce que le standard a gardé sur les 90 derniers jours" in r.text and 'role="progressbar"' in r.text and "décroché(s)</strong> ont un enregistrement" in r.text
       and "Inclus dans votre essai" in r.text and "Analyser ces 1 appel(s)" in r.text, "recherche : jauge, heures et coût avant import")
    with db.proprio() as c:
        rr = c.execute("select * from recherches_enregistrements where hotel_id = %s order by id desc limit 1", (hid,)).fetchone()
    ok(rr["trouves"] == 1 and rr["decroches"] >= 1, "jauge : appels décrochés et appels avec enregistrement comptés")
    rid = int(re.search(r'name="recherche" value="(\d+)"', r.text).group(1))
    ok(dir_.get(f"/h/{hid}/reglages?recherche={rid}").url.path.endswith("/standard"), "ancien lien de Réglages redirigé")
    r = dir_.post(f"/h/{hid}/integrations/analyser-passe", data={"recherche": str(rid)}); ok("Cochez la case" in r.text, "analyse du passé : confirmation obligatoire")
    r = dir_.post(f"/h/{hid}/integrations/analyser-passe", data={"recherche": str(rid), "confirmer": "oui"})
    with db.proprio() as c:
        ok(c.execute("select statut from traitements_audio where appel_id = %s", (a_vieux["id"],)).fetchone()["statut"] == "attendu" and "mis en analyse" in r.text, "analyse lancée sur exactement les appels trouvés")
    r = dir_.post(f"/h/{hid}/integrations/analyser-passe", data={"recherche": str(rid), "confirmer": "oui"}); ok("déjà été lancée" in r.text, "une recherche ne se lance qu'une fois")
    FauxClient.enregistrements = lambda self, page, page_size=100: []
    r = dir_.post(f"/h/{hid}/integrations/rechercher-enregistrements", data={"jours": "7"})
    ok("Aucun enregistrement trouvé sur cette période" in r.text and "Vérifiez avec votre prestataire" in r.text, "recherche vide : vérifier avec le prestataire")
    del FauxClient.enregistrements
    FauxClient.requete = _req
    # Enregistrements non transmis : alerte et notification (une par semaine)
    with db.proprio() as c:
        ids = [c.execute("insert into appels (hotel_id, connexion_id, uid, debut) values (%s, %s, %s, now()) returning id", (hid, cxh["id"], f"20991231000{k}.1")).fetchone()["id"] for k in range(3)]
        for i_, aid in enumerate(ids):
            c.execute("insert into traitements_audio (hotel_id, appel_id, statut, erreur, maj_le) values (%s, %s, 'absent', 'Aucun enregistrement sur le PBX pour cet appel.', now())", (hid, aid))
        c.execute("update traitements_audio set statut = 'absent', erreur = 'Aucun enregistrement sur le PBX pour cet appel.' where appel_id = %s", (a_vieux["id"],))
    r = dir_.get(f"/h/{hid}"); ok(len(ids) >= 2 and "Aucun enregistrement d" in r.text and "Voir le guide" in r.text, "alerte : enregistrements non transmis")
    import surveillance
    with db.proprio() as c:
        ok(surveillance.etat(c, c.execute("select * from hotels where id = %s", (hid,)).fetchone())["niveau"] == "aucun", "surveillance : flux continu sans enregistrement")
        presta_ok = c.execute("select count(*) n from acces_prestataire where hotel_id = %s and statut = 'actif' and 'integration' = any(roles::text[])", (hid,)).fetchone()["n"]
    n0 = len(mails); res = surveillance.passage(); res2 = surveillance.passage()
    with db.proprio() as c:
        nn = c.execute("select count(*) n from notifications where utilisateur_id = %s and titre like 'Aucun enregistrement d%%'", (claire,)).fetchone()["n"]
    ok(nn == 1 and res["personnes"] >= 1 and res2["personnes"] == 0, "notification enregistrements non transmis, une seule fois")
    ok(any(m[0] == "claire@hotel.test" and "Aucun enregistrement" in m[1] for m in mails[n0:]), "e-mail envoyé avec la notification")
    # Analyse non activée alors que le standard est connecté et reçoit des appels décrochés
    with db.proprio() as c:
        for aid in ids:
            c.execute("insert into etapes (appel_id, numero, conversation_s, decroche_humain) values (%s, 1, 60, true) on conflict do nothing", (aid,))
        c.execute("update hotels set transcription = false where id = %s", (hid,))
    with db.proprio() as c:
        e_ = surveillance.etat(c, c.execute("select * from hotels where id = %s", (hid,)).fetchone())
    ok(e_ and e_["niveau"] == "desactive" and e_["decroches"] >= 3, "surveillance : analyse non activée détectée")
    n0 = len(mails); surveillance.passage(); surveillance.passage()
    with db.proprio() as c:
        ok(c.execute("select count(*) n from notifications where utilisateur_id = %s and cle like 'surveillance-desactive-%%' and lien like '%%reglages#analyse'", (claire,)).fetchone()["n"] == 1
           and any("pas activée" in m[1] for m in mails[n0:]), "notification et e-mail : case d'analyse non cochée, une seule fois")
    # Transcription en échec sur des enregistrements bien présents
    with db.proprio() as c:
        c.execute("update hotels set transcription = true where id = %s", (hid,))
        c.execute("update traitements_audio set statut = 'erreur', essais = 3, erreur = 'Transcription refusée (HTTP 400).' where appel_id = any(%s)", (ids,))
    with db.proprio() as c:
        ok(surveillance.etat(c, c.execute("select * from hotels where id = %s", (hid,)).fetchone())["niveau"] == "echec", "surveillance : transcriptions en échec")
        c.execute("update traitements_audio set statut = 'absent', erreur = 'Aucun enregistrement sur le PBX pour cet appel.' where appel_id = any(%s)", (ids,))
    # Étape « Analyse des conversations » de l'intégration et mise en route
    r = dir_.post(f"/h/{hid}/integration/analyse", data={"activer": "0"}); ok("Analyse des conversations désactivée" in r.text and not main.hotel(hid)["transcription"], "intégration : analyse désactivable")
    r = dir_.post(f"/h/{hid}/integration/analyse", data={"activer": "1"}); ok("Analyse des conversations activée" in r.text and main.hotel(hid)["transcription"] and "Périmètre d'enregistrement" in r.text, "intégration : analyse activée avec le guide Yeastar")
    r = dir_.get(f"/h/{hid}"); ok("Mise en route" in r.text and "première conversation analysée" in r.text, "vue d'ensemble : mise en route")
# Jeton Yeastar : un seul, réutilisé (même après redémarrage), libéré à la fin ; erreurs lisibles
import httpx
appels_y = {"get_token": 0, "del_token": 0, "liste": 0}
reponses = {"token": 0, "liste_10004": False}
def yeastar_simule(req):
    if req.url.path.endswith("/get_token"):
        appels_y["get_token"] += 1
        return httpx.Response(200, json={"errcode": reponses["token"], "access_token": f"jeton{appels_y['get_token']}", "access_token_expire_time": 1800})
    if req.url.path.endswith("/del_token"):
        appels_y["del_token"] += 1; return httpx.Response(200, json={"errcode": 0})
    appels_y["liste"] += 1
    if reponses["liste_10004"]:
        reponses["liste_10004"] = False; return httpx.Response(200, json={"errcode": 10004})
    return httpx.Response(200, json={"errcode": 0, "total_number": 1, "data": []})
def vrai(**kw):
    c = VraiClient("x.yeastarcloud.com", "id", "secret", **kw)
    c.http = httpx.Client(base_url="https://x.yeastarcloud.com/openapi/v1.0/", transport=httpx.MockTransport(yeastar_simule))
    return c
garde = {}
c1 = vrai(sauver=lambda j, e: garde.update(j=j, e=e))
c1.requete("extension/list"); c1.requete("/openapi/v2.0/cdr/list"); c1.verifier()
ok(appels_y["get_token"] == 1 and garde["j"] == "jeton1", "un seul jeton Yeastar pour plusieurs lectures et la vérification")
c2 = vrai(jeton=garde["j"], expire=garde["e"]); c2.requete("extension/list")
ok(appels_y["get_token"] == 1, "après un redémarrage, le jeton gardé est réutilisé (aucun nouveau jeton)")
reponses["liste_10004"] = True; c2.requete("extension/list")
ok(appels_y["get_token"] == 2, "jeton expiré côté Yeastar : un nouveau jeton, une seule fois")
c2.fermer(revoquer=True); ok(appels_y["del_token"] == 1 and c2.jeton is None, "jeton libéré auprès de Yeastar")
reponses["token"] = 60002
try:
    vrai().jeton_valide(); ok(False, "60002 aurait dû échouer")
except yeastar.ErreurYeastar as e:
    ok("code" not in str(e) and "30 minutes" in str(e) and "60002" in e.technique, "limite de 8 jetons : message lisible, code dans le détail")
ok("Rien à faire" in main._erreur_en_deux("Connexion refusée par Yeastar (code 60002). Consultez la liste des codes d'erreur Yeastar.")[0], "ancienne erreur enregistrée : traduite en message lisible")
print("Tous les tests sont passés.")
