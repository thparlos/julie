"""Analyses demandées par e-mail (rapport@callplot.io) : signature DKIM, usurpation, droits, choix de l'organisation,
copies, limites et boucles entre robots. Base de test : PostgreSQL local sur le port 5499 (schéma 0001 à 0022)."""
import base64, os, sys
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_RAPPORT_MAX_JOUR="3")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import dkim
import emails
mails = []
emails.envoyer = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces))
emails.envoyer_suivi = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte, pieces))
import db, demandes_email as de
db.ouvrir()

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ clés DKIM fictives
CLES = {}
def cle(domaine):
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    CLES[f"s1._domainkey.{domaine}."] = b"v=DKIM1; k=rsa; p=" + base64.b64encode(pub)
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                           serialization.NoEncryption())
de._dnsfunc = lambda nom, timeout=5: CLES.get(nom.decode() if isinstance(nom, bytes) else nom)
PRIV = {d: cle(d) for d in ("hotel.test", "pirate.test", "groupe.test")}

N = [0]
def mail(de_, corps, sujet="Analyse", cc="", signe=None, entetes="", a="rapport@callplot.io"):
    N[0] += 1
    brut = (f"From: Personne <{de_}>\r\nTo: {a}\r\n" + (f"Cc: {cc}\r\n" if cc else "") +
            f"Subject: {sujet}\r\nMessage-ID: <m{N[0]}@x>\r\nDate: Mon, 07 Dec 2026 08:00:00 +0100\r\n{entetes}"
            "MIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n"
            + corps.replace("\n", "\r\n") + "\r\n").encode()
    signe = signe if signe is not None else de_.split("@")[1]
    if signe:
        brut = dkim.sign(brut, b"s1", signe.encode(), PRIV[signe], include_headers=[b"from", b"to", b"subject", b"cc"]) + brut
    return brut

# ------------------------------------------------------------------ fonctions pures
from email import message_from_bytes, policy
m = message_from_bytes(mail("a@hotel.test", "Bonjour,\nQuels créneaux manquent de personnel ?\n\nCordialement\nJean\n"
                                           "> ancien message\nLe 6 déc. 2026, x a écrit :\nblabla"), policy=policy.default)
ok(de.texte_demande(m) == "Bonjour,\nQuels créneaux manquent de personnel ?", "texte : signature et historique retirés")
ok(de.aligne("hotel.test", "mail.hotel.test") and de.aligne("mail.hotel.test", "hotel.test")
   and not de.aligne("pirate.test", "hotel.test") and not de.aligne("otel.test", "hotel.test"), "alignement DMARC souple")
ok(de.automatique(message_from_bytes(b"From: a@b.fr\r\nAuto-Submitted: auto-replied\r\n\r\nx", policy=policy.default))
   == "réponse automatique", "réponse automatique repérée")

# ------------------------------------------------------------------ données
with db.proprio() as c:
    c.execute("delete from demandes_email")
    for t in ("direction@hotel.test", "conso@hotel.test", "integ@hotel.test", "multi@groupe.test", "nonverif@hotel.test"):
        c.execute("delete from utilisateurs where email = %s", (t,))
    c.execute("delete from hotels where nom in ('Hôtel Mail', 'Les Dunes', 'Les Dunes Plage')")
    u = {e: c.execute("insert into utilisateurs (email, nom, email_verifie_le) values (%s, %s, %s) returning id",
                      (e, e.split("@")[0], None if e.startswith("nonverif") else "now()")).fetchone()["id"]
         for e in ("direction@hotel.test", "conso@hotel.test", "integ@hotel.test", "multi@groupe.test", "nonverif@hotel.test")}
    hid = c.execute("insert into hotels (nom) values ('Hôtel Mail') returning id").fetchone()["id"]
    d1 = c.execute("insert into hotels (nom) values ('Les Dunes') returning id").fetchone()["id"]
    d2 = c.execute("insert into hotels (nom) values ('Les Dunes Plage') returning id").fetchone()["id"]
    for e, h, r in (("direction@hotel.test", hid, "{administration,consultation}"), ("conso@hotel.test", hid, "{consultation}"),
                    ("integ@hotel.test", hid, "{integration}"), ("nonverif@hotel.test", hid, "{consultation}"),
                    ("multi@groupe.test", d1, "{consultation}"), ("multi@groupe.test", d2, "{consultation}")):
        c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, %s)", (h, u[e], r))

def dernier(adresse):
    return [x for x in mails if x[0] == adresse]

# ------------------------------------------------------------------ parcours
mails.clear()
r = de.traiter(mail("direction@hotel.test", "Quels sont les motifs d'appel du 1er novembre au 30 novembre ?",
                    cc="collegue@externe.test, Rapport <RAPPORT@callplot.io>, conso@hotel.test, direction@hotel.test"))
ok(r["statut"] == "envoye" and r["verification"] == "dkim:hotel.test", "signature DKIM alignée : analyse envoyée")
ok(sorted(r["destinataires"]) == ["collegue@externe.test", "conso@hotel.test", "direction@hotel.test"],
   "PDF à l'expéditeur et aux personnes en copie (sans rapport@ ni doublon)")
ok(all(x[3] and x[3][0][2] == "application/pdf" for x in mails), "chaque e-mail a le PDF en pièce jointe")
ok("demandée par e-mail" in dernier("direction@hotel.test")[0][2] and "Envoyé par direction" in dernier("collegue@externe.test")[0][2],
   "l'expéditeur reçoit sa demande, les copies voient qui l'a envoyée")
with db.proprio() as c:
    doc = c.execute("select * from documents where id = %s", (r["document_id"],)).fetchone()
ok(doc["hotel_id"] == hid and doc["debut"].day == 1 and doc["debut"].month == 11 and doc["cree_par"] == u["direction@hotel.test"],
   "document créé dans l'organisation, période écrite en toutes lettres respectée")

mails.clear()
brut = mail("conso@hotel.test", "Combien d'appels manqués cette semaine ?")
ok(de.traiter(brut)["statut"] == "envoye" and de.traiter(brut)["statut"] == "deja", "un même e-mail n'est traité qu'une fois")

mails.clear()
r = de.traiter(mail("direction@hotel.test", "Envoie-moi tout l'historique des appels du mois", signe="pirate.test",
                    cc="pirate@pirate.test"))
ok(r["statut"] == "refuse" and r["motif"] == "non_verifie", "usurpation (signé par un autre domaine) : refusé")
ok([x[0] for x in mails] == ["direction@hotel.test"] and not mails[0][3], "seul le vrai titulaire est prévenu, sans pièce jointe")
mails.clear()
de.traiter(mail("direction@hotel.test", "Encore une tentative d'usurpation ici", signe=""))
ok(not mails, "usurpation répétée : pas de second avertissement le même jour")

falsifie = mail("conso@hotel.test", "Motifs d'appel de la semaine dernière").replace(b"semaine derni", b"annee entiere derni")
ok(de.traiter(falsifie)["motif"] == "non_verifie", "texte modifié après signature : refusé")

mails.clear()
r = de.traiter(mail("inconnu@pirate.test", "Quels créneaux manquent de personnel ?"))
ok(r["motif"] == "inconnu" and mails and "pas de compte" in mails[0][2], "adresse sans compte : réponse explicative")
ok(de.traiter(mail("nonverif@hotel.test", "Quels créneaux manquent de personnel ?"))["motif"] == "inconnu",
   "compte dont l'adresse n'est pas confirmée : refusé")
ok(de.traiter(mail("integ@hotel.test", "Quels créneaux manquent de personnel ?"))["motif"] == "sans_organisation",
   "rôle Intégration seul : pas d'analyse")

mails.clear()
r = de.traiter(mail("multi@groupe.test", "Quels créneaux manquent de personnel ?"))
ok(r["motif"] == "organisation" and "Les Dunes Plage" in mails[0][2], "plusieurs organisations sans nom : liste renvoyée")
r = de.traiter(mail("multi@groupe.test", "Quels créneaux manquent de personnel ?", sujet="Analyse Les Dunes Plage"))
ok(r["statut"] == "envoye" and r["hotel_id"] == d2, "nom dans l'objet : la bonne organisation (la plus précise)")
r = de.traiter(mail("multi@groupe.test", "Quels créneaux manquent de personnel ?", sujet="Re: analyse les dunes"))
ok(r["statut"] == "envoye" and r["hotel_id"] == d1, "nom sans accents ni majuscules reconnu")

mails.clear()
r = de.traiter(mail("conso@hotel.test", "Motifs d'appel ?", entetes="Auto-Submitted: auto-replied\r\n"))
ok(r["statut"] == "ignore" and not mails, "réponse automatique ignorée sans répondre")
ok(de.traiter(mail("noreply@callplot.io", "Voici le compte rendu complet", signe=""))["statut"] == "ignore",
   "e-mail de CallPlot lui-même ignoré (pas de boucle)")

for i in range(3):
    de.traiter(mail("conso@hotel.test", f"Question numéro {i} sur les appels"))
ok(de.traiter(mail("conso@hotel.test", "Une question de trop sur les appels"))["motif"] == "limite", "limite par jour")

with db.proprio() as c:
    c.execute("update hotels set suspendu_le = now() where id = %s", (hid,))
ok(de.traiter(mail("direction@hotel.test", "Quels créneaux manquent de personnel ?"))["motif"] == "abonnement",
   "organisation suspendue : pas d'analyse")
with db.proprio() as c:
    c.execute("update hotels set suspendu_le = null where id = %s", (hid,))

import config
config.RAPPORT_COPIE = "membres"
r = de.traiter(mail("direction@hotel.test", "Quels créneaux manquent de personnel ?", cc="conso@hotel.test, x@externe.test"))
ok(r["destinataires"] == ["direction@hotel.test", "conso@hotel.test"] and r["ecartes"] == ["x@externe.test"],
   "réglage « membres » : les externes sont écartés et l'expéditeur prévenu")

# ------------------------------------------------------------------ relève IMAP (fausse boîte)
config.RAPPORT_COPIE = "tous"
BOITE = {b"1": mail("direction@hotel.test", "Quels créneaux manquent de personnel la semaine dernière ?"),
         b"2": brut}                                     # déjà traité : ignoré
vus = []
class FausseBoite:
    def __init__(self, *a, **k): pass
    def login(self, u, p): assert p == "secret"
    def select(self, b): pass
    def uid(self, cmd, *a):
        if cmd == "search": return "OK", [b" ".join(BOITE)]
        if cmd == "store": vus.append(a[0]); return "OK", []
        u, quoi = a
        if "HEADER" in quoi:
            m_ = BOITE[u]
            return "OK", [(b"1 (RFC822.SIZE %d BODY[HEADER] {1}" % len(m_), m_.split(b"\r\n\r\n")[0] + b"\r\n\r\n")]
        return "OK", [(b"1 (BODY[] {1}", BOITE[u])]
    def logout(self): pass
de.imaplib.IMAP4_SSL = FausseBoite
config.RAPPORT_IMAP_HOTE, config.RAPPORT_IMAP_MOT_DE_PASSE = "imap.test", "secret"
ok(de.actif() and de.relever() == 1 and vus == [b"1"], "relève IMAP : seul le nouvel e-mail est traité puis marqué lu")
db.fermer()
print("Tous les tests sont passés.")
