"""Écran de suivi de la qualité (app/templates/suivi_demandes.html) : cinq décomptes bruts avec leurs cas,
relecture d'un échantillon d'appels sans fiche, rejeu d'une nouvelle version de règle sur les fiches jugées.
Base de test : PostgreSQL local sur le port 5499, toutes les migrations."""
import os, sys
from datetime import timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
from fastapi.testclient import TestClient
import db, ia, main, securite, suivi

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

db.ouvrir()
EMAILS = ("qual-consult@hotel.test", "qual-integ@hotel.test")
with db.proprio() as c:
    for e in EMAILS:
        c.execute("delete from utilisateurs where email = %s", (e,))
    c.execute("delete from hotels where nom in ('Hôtel Qualité', 'Hôtel Voisin Q')")
    u = {e: c.execute("insert into utilisateurs (email, nom, email_verifie_le) values (%s, %s, now()) returning id",
                      (e, e.split("@")[0])).fetchone()["id"] for e in EMAILS}
    hid = str(c.execute("insert into hotels (nom, numeros_mode) values ('Hôtel Qualité', 'rappel') returning id").fetchone()["id"])
    voisin = str(c.execute("insert into hotels (nom) values ('Hôtel Voisin Q') returning id").fetchone()["id"])
    c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{consultation}')", (hid, u[EMAILS[0]]))
    c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{integration}')", (hid, u[EMAILS[1]]))
    svc = {n: c.execute("insert into services (hotel_id, nom) values (%s, %s) returning id", (hid, n)).fetchone()["id"]
           for n in ("Réception", "Réservation")}
    MAINTENANT = suivi.maintenant_local(c, hid).replace(second=0, microsecond=0)
T0 = MAINTENANT - timedelta(hours=3)
n_uid = [0]


def appel(c, quand, contact, type_="Inbound", etapes=((True, "Réception"),), numero=None, h=None):
    n_uid[0] += 1
    a = c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte) values (%s, %s, %s, %s, %s) "
                  "returning id", (h or hid, f"p{n_uid[0]}", quand, type_, contact)).fetchone()["id"]
    for i, (dec, service) in enumerate(etapes, 1):
        c.execute("insert into etapes (appel_id, numero, service_id, decroche_humain, sonnerie_s) values (%s, %s, %s, %s, 25)",
                  (a, i, svc.get(service), dec))
    if numero:
        c.execute("insert into numeros_rappel (appel_id, hotel_id, numero_chiffre, expire_le) "
                  "values (%s, %s, %s, now() + interval '30 days')", (a, h or hid, securite.chiffrer(numero)))
    return a


def extraction(c, appel_id, h=None, **d):
    c.execute("insert into extractions (appel_id, hotel_id, schema_version, moteur, statut) "
              "values (%s, %s, %s, 'test', 'demandes_extraites')", (appel_id, h or hid, ia.SCHEMA_DEMANDES))
    d = {"lien": "nouvelle", "lien_demande_id": None, "prestation": None, "date_arrivee": None, "chambres": None,
         "participants": None, "conclusion": "issue_inconnue", "actions": [], **d}
    i = c.execute("""insert into demandes_extraites (appel_id, hotel_id, schema_version, rang, lien_type, lien_demande_id,
                         objet, prestation, date_arrivee, chambres, participants, conclusion, justification)
                     values (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                  (appel_id, h or hid, ia.SCHEMA_DEMANDES, d["lien"], d["lien_demande_id"], d["objet"], d["prestation"],
                   d["date_arrivee"], d["chambres"], d["participants"], d["conclusion"],
                   "Le client voudrait deux chambres pour samedi.")).fetchone()["id"]
    for x in d["actions"]:
        c.execute("insert into actions_extraites (demande_extraite_id, qui, quoi, canal, echeance) values (%s, %s, %s, %s, %s)",
                  (i, x.get("qui"), x["quoi"], x.get("canal"), x.get("echeance")))
    return i


def passage(quand, h=None):
    with db.proprio() as c:
        return suivi.passage_hotel(c, h or hid, quand)


def demande_de(appel_id):
    with db.proprio() as c:
        return c.execute("select id from demandes where appel_origine_id = %s", (appel_id,)).fetchone()["id"]


def etat(did):
    with db.proprio() as c:
        return c.execute("select * from v_demandes_etat where demande_id = %s", (did,)).fetchone()




def retour(did, **kw):
    with db.proprio() as c:
        x = c.execute("select id from decisions where demande_id = %s and etat_apres in ('a_traiter', 'a_verifier') "
                      "order by id limit 1", (did,)).fetchone()
        suivi.enregistrer_retour(c, x["id"], u[EMAILS[0]], **kw)


def conversation(c, quand, secondes, resume, contact=None, avec_demande=False):
    a = appel(c, quand, contact or securite.empreinte_numero(f"07{secondes}{quand:%H%M}"))
    c.execute("update etapes set conversation_s = %s where appel_id = %s", (secondes, a))
    c.execute("insert into syntheses (appel_id, hotel_id, resume) values (%s, %s, %s)", (a, hid, resume))
    if avec_demande:
        extraction(c, a, objet="devis", conclusion="action_convenue", actions=[{"qui": "hotel", "quoi": "envoyer_devis"}])
    else:
        c.execute("insert into extractions (appel_id, hotel_id, schema_version, moteur, statut) "
                  "values (%s, %s, %s, 'test', 'synthese_sans_demande')", (a, hid, ia.SCHEMA_DEMANDES))
    return a


E = securite.empreinte_numero("0611000201")
E2 = securite.empreinte_numero("0611000202")
SAMEDI = MAINTENANT.date() + timedelta(days=5)
with db.proprio() as c:
    # Cas d'acceptation : R1 à T0 + 15 min, le client réserve seul à T0 + 45 min.
    A = appel(c, T0, E, etapes=((True, "Réception"), (False, "Réservation")), numero="+33611000201")
    xa = extraction(c, A, objet="nouvelle_reservation", chambres=2, date_arrivee=SAMEDI)
    # Rappel promis (R2), l'hôtel rappelle et parle au client, puis le client confirme.
    D = appel(c, T0, E2, etapes=((True, "Réservation"),), numero="+33611000202")
    xd = extraction(c, D, objet="nouvelle_reservation", chambres=1, date_arrivee=SAMEDI, conclusion="action_convenue",
                    actions=[{"qui": "hotel", "quoi": "rappeler", "canal": "telephone"}])
    # Devis par e-mail échu (R3), jugé non pertinent : il était déjà envoyé.
    B = appel(c, T0 - timedelta(days=3), securite.empreinte_numero("0611000203"), etapes=((True, "Réservation"),))
    extraction(c, B, objet="devis", prestation="seminaire", participants=40, conclusion="action_convenue",
               actions=[{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email",
                         "echeance": MAINTENANT.date() - timedelta(days=2)}])
passage(T0 + timedelta(minutes=15))
with db.proprio() as c:
    appel(c, T0 + timedelta(minutes=30), E2, type_="Outbound", etapes=((True, "Réservation"),))
    C = appel(c, T0 + timedelta(minutes=45), E)
    extraction(c, C, objet="nouvelle_reservation", chambres=2, date_arrivee=SAMEDI, lien="suite_de", lien_demande_id=xa,
               conclusion="commande_confirmee")
    F = appel(c, T0 + timedelta(minutes=50), E2)
    extraction(c, F, objet="nouvelle_reservation", chambres=1, date_arrivee=SAMEDI, lien="suite_de", lien_demande_id=xd,
               conclusion="commande_confirmee")
passage(T0 + timedelta(minutes=55))
dA, dD, dB = demande_de(A), demande_de(D), demande_de(B)
ok(etat(dA)["etat"] == etat(dD)["etat"] == "close_reservee" and etat(dB)["regle"] == "R3", "données : deux réservations, un devis à vérifier")
retour(dA, pertinence="oui", suite="reservee_par_le_client")
retour(dD, pertinence="oui", suite="reservee", montant=1200)
retour(dB, pertinence="non", critere="Action promise hors téléphone", correction="deja_traitee")

# Échantillon à relire : seulement les conversations de plus d'une minute, sans demande.
with db.proprio() as c:
    L1 = conversation(c, T0 - timedelta(hours=1), 120, "Le client demande les horaires du spa et souhaite être rappelé.")
    conversation(c, T0 - timedelta(hours=1, minutes=5), 30, "Appel très court.")
    conversation(c, T0 - timedelta(hours=1, minutes=10), 200, "Devis demandé.", avec_demande=True)
passage(T0 + timedelta(hours=1))
with db.proprio() as c:
    ech = suivi.echantillon(c, hid)
    ech_bis = suivi.echantillon(c, hid)
ok([a["id"] for a in ech] == [L1], "échantillon : conversation de plus d'une minute, sans demande, seule retenue")
ok(ech == ech_bis, "même tirage toute la journée")

with db.proprio() as c:
    n = suivi.decomptes(c, hid, MAINTENANT - timedelta(days=30), MAINTENANT + timedelta(minutes=1))
ok(n["proposees"]["total"] == 4 and {k: len(v) for k, v in n["proposees"]["par_regle"].items()} == {"R1": 1, "R2": 1, "R3": 1, "R8": 1},
   "1. fiches proposées, par règle (dont le devis de l'appel exclu de l'échantillon)")
ok(n["relues"]["total"] == 3 and len(n["relues"]["verdicts"]["oui"]) == 2 and len(n["relues"]["verdicts"]["non"]) == 1
   and not n["relues"]["pourcentages"], "2. fiches relues avec leur verdict, sans pourcentage avant 50 cas")
ok(n["erreurs"][0][0] == ("R3", "Action promise hors téléphone", "Demande déjà traitée"), "3. erreur rangée par règle et par critère")
ok(n["apres_rappel"]["nombre"] == 1 and n["apres_rappel"]["montant"] == 1200 and [r["id"] for r in n["sans_rappel"]] == [dA],
   "5. confirmée après rappel (1 200 € déclarés) ; le cas d'acceptation compte comme résolu sans rappel")

# Tester une nouvelle version de R1 avant de l'activer : qu'est-ce qui disparaîtrait ?
def r1_plus_strict(d, actions, evs, maintenant, joignable):
    r = suivi.evaluer(d, actions, evs, maintenant, joignable)
    if r["regle"] == "R1":
        return {**r, "etat": "en_attente_client", "regle": "R1", "version": 2}
    return r

with db.proprio() as c:
    cmp = suivi.comparer(c, hid, r1_plus_strict, MAINTENANT - timedelta(days=30), MAINTENANT + timedelta(minutes=1))
    rien = suivi.comparer(c, hid, suivi.evaluer, MAINTENANT - timedelta(days=30), MAINTENANT + timedelta(minutes=1))
    n_dec = c.execute("select count(*) n from decisions").fetchone()["n"]
ok([x["demande_id"] for x in cmp["retirees"]] == [dA] and cmp["retirees"][0]["pertinence"] == "oui" and not cmp["ajoutees"],
   "rejeu : la version stricte retirerait la fiche de 10 h 15, jugée pertinente")
ok(not rien["retirees"] and not rien["ajoutees"], "rejeu avec les règles actuelles : aucune différence")
with db.proprio() as c:
    ok(c.execute("select count(*) n from decisions").fetchone()["n"] == n_dec, "le rejeu n'écrit rien")


def client(email):
    t = TestClient(main.app)
    t.cookies.set(securite.COOKIE, securite.creer_session(u[email]))
    return t


with TestClient(main.app):
    cons, integ = client(EMAILS[0]), client(EMAILS[1])
    r = cons.get(f"/h/{hid}/suivi-demandes")
    t = r.text
    ok(r.status_code == 200 and "1. Fiches proposées : 4" in t and "2. Fiches relues : 3" in t
       and "3. Erreurs par règle et par critère : 1" in t and "5. Réservations confirmées après rappel : 1, 1 200 € déclarés" in t,
       "écran de suivi : les décomptes")
    ok(f'href="/h/{hid}/demandes/{dA}"' in t and "Le client demande les horaires du spa" in t and " %" not in t,
       "chaque chiffre ouvre ses cas ; l'appel à relire est proposé ; aucun pourcentage")
    ok(f'href="/h/{hid}/suivi-demandes"' in cons.get(f"/h/{hid}/demandes").text, "lien depuis la page des demandes")
    r = cons.post(f"/h/{hid}/suivi-demandes/relecture", data={"appel_id": L1, "reponse": "oui"}, follow_redirects=False)
    ok(r.status_code in (302, 303), "relecture enregistrée")
    t = cons.get(f"/h/{hid}/suivi-demandes").text
    ok("4. Demandes oubliées retrouvées en relisant : 1 sur 1 appel(s) relu(s)" in t and "Rien à relire aujourd" in t,
       "4. un oubli compté, plus rien à relire")
    with db.proprio() as c:
        V = appel(c, T0, E, h=voisin)
    ok(cons.post(f"/h/{hid}/suivi-demandes/relecture", data={"appel_id": V, "reponse": "oui"}).status_code == 400,
       "appel d'une autre organisation : refusé")
    ok(cons.post(f"/h/{hid}/suivi-demandes/relecture", data={"appel_id": L1, "reponse": "peut-être"}).status_code == 400,
       "réponse inconnue : refusée")
    r = integ.get(f"/h/{hid}/suivi-demandes", follow_redirects=False)
    ok(r.status_code in (302, 303, 307), "rôle Intégration seul : pas d'accès")

db.ouvrir()                     # la fin du client de test ferme les connexions
with db.proprio() as c:
    c.execute("delete from hotels where id in (%s, %s)", (hid, voisin))
    for e in EMAILS:
        c.execute("delete from utilisateurs where email = %s", (e,))
db.fermer()
print("Tous les tests du suivi de la qualité passent.")
