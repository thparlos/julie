"""E-mails de notification des prestataires : coupés par défaut, réactivés depuis le back office ; la surveillance
n'écrit plus au prestataire quand c'est coupé ; les codes de connexion partent toujours.
Base de test : PostgreSQL local sur le port 5499, toutes les migrations."""
import os, sys
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_ADMINS="ep-callplot@callplot.test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import emails
mails = []
emails.envoyer = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet))
emails.envoyer_suivi = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet)) or None
from fastapi.testclient import TestClient
import db, main, securite, surveillance

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

db.ouvrir()
PRESTA, HOTEL, ADMIN = "ep-presta@presta.test", "ep-directrice@hotel.test", "ep-callplot@callplot.test"
with db.proprio() as c:
    c.execute("delete from prestataires where nom = 'Presta Essai'")
    c.execute("delete from hotels where nom = 'Hôtel Essai Presta'")
    c.execute("delete from journal_admin where par_email like 'ep-%%'")
    c.execute("delete from utilisateurs where email like 'ep-%%'")
    u = {e: c.execute("insert into utilisateurs (email, nom, email_verifie_le) values (%s, %s, now()) returning id",
                      (e, e.split("@")[0])).fetchone()["id"] for e in (PRESTA, HOTEL, ADMIN)}
    pid = c.execute("insert into prestataires (nom, cree_par) values ('Presta Essai', %s) returning id, notifications_email",
                    (u[PRESTA],)).fetchone()
    ok(pid["notifications_email"] is False, "nouveau prestataire : e-mails de notification coupés par défaut")
    pid = pid["id"]
    c.execute("insert into membres_prestataire (prestataire_id, user_id, admin) values (%s, %s, true)", (pid, u[PRESTA]))
    hid = c.execute("insert into hotels (nom) values ('Hôtel Essai Presta') returning id").fetchone()["id"]
    c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{administration}')", (hid, u[HOTEL]))
    c.execute("insert into acces_prestataire (hotel_id, prestataire_id, roles, statut) values (%s, %s, '{integration}', 'actif')",
              (hid, pid))

# ------------------------------------------------------------------ notifier() : coupé pour le prestataire seulement
ok(emails.muets([PRESTA.upper(), HOTEL]) == {PRESTA}, "seule l'adresse du prestataire est coupée (casse ignorée)")
mails.clear()
ok(emails.notifier(PRESTA, "Alerte", "x") is False and not mails, "notification au prestataire : rien ne part")
ok(emails.notifier(HOTEL, "Alerte", "x") is True and mails == [(HOTEL, "Alerte")], "notification à l'hôtel : part")
mails.clear()
r = emails.notifier_suivi(PRESTA, "Compte rendu", "x")
ok(r and "coupés" in r and not mails, "compte rendu au prestataire : non envoyé, raison gardée dans l'historique")

# ------------------------------------------------------------------ surveillance : hôtel prévenu, prestataire non
with db.proprio() as c:
    h = c.execute("select * from hotels where id = %s", (hid,)).fetchone()
    mails.clear()
    n = surveillance.signaler(c, h, {"niveau": "desactive", "absents": 10, "traites": 0, "echecs": 0, "decroches": 10})
    dest = {m[0] for m in mails}
    ok(HOTEL in dest and PRESTA not in dest, "surveillance : e-mail à l'hôtel, pas au prestataire")
    ok(n == 2, "surveillance : la cloche du prestataire reste prévenue")

# ------------------------------------------------------------------ back office
adm = TestClient(main.app)
adm.cookies.set(securite.COOKIE, securite.creer_session(u[ADMIN]))
r = adm.get("/admin/prestataires")
ok(r.status_code == 200 and "Presta Essai" in r.text and "Coupés" in r.text and "Réactiver" in r.text,
   "back office : prestataire affiché avec ses e-mails coupés")
r = adm.post(f"/admin/prestataires/{pid}/emails", data={"actif": "oui"}, follow_redirects=False)
ok(r.status_code in (302, 303), "back office : réactivation")
r = adm.get(r.headers["location"])
ok("reçoivent de nouveau" in r.text and "Envoyés" in r.text, "back office : message et état « Envoyés »")
mails.clear()
ok(emails.notifier(PRESTA, "Alerte", "x") is True and mails, "réactivé : le prestataire reçoit de nouveau")
adm.post(f"/admin/prestataires/{pid}/emails", data={"actif": "non"})
ok(emails.muets([PRESTA]) == {PRESTA}, "back office : coupé de nouveau")
with db.proprio() as c:
    j = c.execute("select count(*) n from journal_admin where action = 'emails_prestataire' and cible_id = %s",
                  (str(pid),)).fetchone()["n"]
ok(j == 2, "chaque changement entre dans le journal du back office")
autre = TestClient(main.app)
autre.cookies.set(securite.COOKIE, securite.creer_session(u[PRESTA]))
ok(autre.post(f"/admin/prestataires/{pid}/emails", data={"actif": "oui"}).status_code == 404,
   "seuls les administrateurs CallPlot peuvent changer l'option")
ok(emails.muets([PRESTA]) == {PRESTA}, "l'option n'a pas bougé")

# ------------------------------------------------------------------ codes de connexion : toujours envoyés
mails.clear()
TestClient(main.app).post("/lien-magique", data={"email": PRESTA}, follow_redirects=False)
ok(any(m[0] == PRESTA for m in mails), "code de connexion : envoyé au prestataire même coupé")
print("Tous les tests sont passés.")
db.fermer()
