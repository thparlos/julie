"""Priorité des demandes et relances du client (db/0035, app/suivi.py, moteur suivi-2).
Le test décisif : trois appels (demande, appel sans réponse, promesse) puis deux jours de silence. Si c'est l'hôtel
qui s'est engagé à rappeler, la fiche est à traiter en priorité haute ; si c'est le client, elle est en attente du
client. Aussi : l'appel sans réponse apparaît comme relance, une échéance qui passe fait monter la priorité, un appel
du client resté sans réponse rend la main à l'hôtel (R10), et la confirmation « reste à faire » d'un devis promis par
e-mail le fait passer de « à vérifier » à « à traiter ».
Base de test : PostgreSQL local sur le port 5499, toutes les migrations. Les extractions sont écrites directement."""
import os, sys
from datetime import datetime, date, time, timedelta
from cryptography.fernet import Fernet
from psycopg.types.json import Jsonb
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_IA_CLE="cle-de-test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import db, ia, securite, suivi

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

db.ouvrir()
with db.proprio() as c:
    hid = c.execute("insert into hotels (nom, numeros_mode) values ('Hôtel Priorité', 'rappel') returning id").fetchone()["id"]
    svc = {n: c.execute("insert into services (hotel_id, nom) values (%s, %s) returning id", (hid, n)).fetchone()["id"]
           for n in ("Réception", "Réservations", "Spa", "Groupes")}
n_uid = [0]


def appel(c, quand, contact, decroche=True, service="Réservations", numero=True):
    n_uid[0] += 1
    a = c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte) values (%s, %s, %s, 'Inbound', %s) "
                  "returning id", (hid, f"p{n_uid[0]}", quand, contact)).fetchone()["id"]
    c.execute("insert into etapes (appel_id, numero, service_id, decroche_humain, sonnerie_s, conversation_s) "
              "values (%s, 1, %s, %s, %s, %s)", (a, svc[service], decroche, 32 if not decroche else 6, 90 if decroche else 0))
    if numero:
        c.execute("insert into numeros_rappel (appel_id, hotel_id, numero_chiffre, expire_le) "
                  "values (%s, %s, %s, now() + interval '400 days')", (a, hid, b"chiffre"))
    return a


def extraction(c, appel_id, d):
    c.execute("insert into extractions (appel_id, hotel_id, schema_version, moteur, statut) "
              "values (%s, %s, %s, 'test', 'demandes_extraites')", (appel_id, hid, ia.SCHEMA_DEMANDES))
    d = {"lien": "nouvelle", "lien_demande_id": None, "prestation": None, "date_arrivee": None, "date_depart": None,
         "chambres": None, "participants": None, "reference_empreinte": None, "conclusion": "issue_inconnue",
         "justification": "Reformulation de test.", "actions": [], **d}
    i = c.execute("""insert into demandes_extraites (appel_id, hotel_id, schema_version, rang, lien_type, lien_demande_id,
                         objet, prestation, date_arrivee, date_depart, chambres, participants, reference_empreinte,
                         conclusion, justification)
                     values (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                  (appel_id, hid, ia.SCHEMA_DEMANDES, d["lien"], d["lien_demande_id"], d["objet"], d["prestation"],
                   d["date_arrivee"], d["date_depart"], d["chambres"], d["participants"], d["reference_empreinte"],
                   d["conclusion"], d["justification"])).fetchone()["id"]
    for x in d["actions"]:
        c.execute("insert into actions_extraites (demande_extraite_id, qui, quoi, canal, echeance, echeance_heure) "
                  "values (%s, %s, %s, %s, %s, %s)", (i, x.get("qui"), x["quoi"], x.get("canal"), x.get("echeance"),
                                                      x.get("heure")))
    return i


def passage(quand):
    with db.proprio() as c:
        return suivi.passage_hotel(c, hid, quand)


def derniere(demande_id):
    with db.proprio() as c:
        return c.execute("select * from decisions where demande_id = %s order by id desc limit 1", (demande_id,)).fetchone()


def demande_de(appel_id):
    with db.proprio() as c:
        return c.execute("select id from demandes where appel_origine_id = %s", (appel_id,)).fetchone()["id"]


def evs(demande_id, type_):
    with db.proprio() as c:
        return c.execute("select * from evenements_suivi where demande_id = %s and type = %s order by survenu_le",
                         (demande_id, type_)).fetchall()


DEC15, DEC16, DEC18 = datetime(2027, 12, 15), datetime(2027, 12, 16), datetime(2027, 12, 18)
SEJOUR = {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 4, "participants": 8,
          "date_arrivee": date(2027, 12, 19), "date_depart": date(2027, 12, 21)}


def trois_appels(contact, qui_au_troisieme):
    """15 déc. 9 h 40 : demande de 4 chambres, l'hôtel doit envoyer les disponibilités. 16 h 25 : rappel sans réponse.
    16 déc. 9 h 30 : la demande est reprise ; l'hôtel (ou le client) s'engage à rappeler avant 18 h."""
    with db.proprio() as c:
        a1 = appel(c, DEC15.replace(hour=9, minute=40), contact)
        x1 = extraction(c, a1, {**SEJOUR, "actions": [{"qui": "hotel", "quoi": "verifier_disponibilite"}]})
    passage(DEC15.replace(hour=10))
    with db.proprio() as c:
        appel(c, DEC15.replace(hour=16, minute=25), contact, decroche=False)
    passage(DEC15.replace(hour=16, minute=30))
    with db.proprio() as c:
        a3 = appel(c, DEC16.replace(hour=9, minute=30), contact)
        extraction(c, a3, {**SEJOUR, "lien": "suite_de", "lien_demande_id": x1,
                           "actions": [{"qui": qui_au_troisieme, "quoi": "rappeler", "canal": "telephone",
                                        "echeance": DEC16.date(), "heure": time(18, 0)}]})
    passage(DEC16.replace(hour=9, minute=40))
    return demande_de(a1)


# ------------------------------------------------------------------ 1. l'hôtel s'engage : rappeler, priorité haute
d1 = trois_appels(securite.empreinte_numero("0611000101"), "hotel")
rel = evs(d1, "relance_client")
ok(len(rel) == 1 and rel[0]["survenu_le"] == DEC15.replace(hour=16, minute=25) and rel[0]["detail"]["decroche"] is False,
   "l'appel sans réponse de 16 h 25 est rattaché comme relance du client")
x = derniere(d1)
ok(x["etat_apres"] == "a_traiter" and x["regle"] == "R2", f"16 déc. 9 h 40 : rappel promis par l'hôtel, R2 ({x['regle']})")
ok(x["priorite"] == "suivre" and "Rappel promis avant 18 h" in x["priorite_libelle"],
   f"avant 18 h : à suivre de près, « {x['priorite_libelle']} »")
passage(DEC18.replace(hour=9, minute=30))
x = derniere(d1)
ok(x["etat_apres"] == "a_traiter" and x["regle"] == "R2", "18 déc. 9 h 30 : toujours à rappeler")
ok(x["priorite"] == "haute", f"18 déc. : priorité haute ({x['priorite']})")
ok(x["priorite_libelle"] == "4 chambres · arrivée demain · rappel promis en retard",
   f"raison lisible : « {x['priorite_libelle']} »")
ok({f["fait"]: f["role"] for f in x["priorite_faits"]} == {"4 chambres": "contexte", "arrivée demain": "urgence",
                                                            "rappel promis en retard": "urgence"},
   "faits de la priorité figés avec leur rôle")
ok(x["moteur_version"] == suivi.MOTEUR, "version du moteur figée")
with db.proprio() as c:
    vl = c.execute("select * from v_demandes_suivi where demande_id = %s", (d1,)).fetchone()
    vo = c.execute("select * from v_demandes_etat where demande_id = %s", (d1,)).fetchone()
ok(vl["priorite"] == "haute" and vo["etat"] == "a_traiter", "vues : v_demandes_suivi (priorité) et v_demandes_etat inchangée")

# ------------------------------------------------------------------ 2. le client s'engage : attendre
d2 = trois_appels(securite.empreinte_numero("0611000102"), "client")
passage(DEC18.replace(hour=9, minute=30))
x = derniere(d2)
ok(x["etat_apres"] == "en_attente_client" and x["regle"] == "A1",
   f"mêmes deux jours de silence, le client doit rappeler : en attente du client ({x['regle']})")
ok(x["priorite"] == "courant" and x["priorite_libelle"] == "La prochaine étape revient au client",
   "suivi courant, avec sa raison")
ok(len(evs(d2, "relance_client")) == 1, "la tentative sans réponse du 15 apparaît aussi")

# ------------------------------------------------------------------ 3. le client rappelle sans réponse : R10
with db.proprio() as c:
    appel(c, DEC18.replace(hour=10), securite.empreinte_numero("0611000102"), decroche=False)
passage(DEC18.replace(hour=10, minute=5))
x = derniere(d2)
ok(x["etat_apres"] == "a_traiter" and x["regle"] == "R10", f"le client rappelle sans réponse : la main revient à l'hôtel ({x['regle']})")
ok(x["priorite"] == "haute" and "le client a rappelé" in x["priorite_libelle"],
   f"priorité haute : « {x['priorite_libelle']} »")
ok(suivi.ACTION_SUGGEREE["R10"] == "Rappeler le client", "action proposée : rappeler")

# ------------------------------------------------------------------ 4. appel décroché sans contenu : relance après 6 h
c3 = securite.empreinte_numero("0611000103")
with db.proprio() as c:
    a = appel(c, DEC15.replace(hour=9), c3)
    extraction(c, a, {**SEJOUR, "actions": [{"qui": "client", "quoi": "rappeler"}]})
    appel(c, DEC15.replace(hour=11), c3, decroche=True)            # décroché, jamais analysé
passage(DEC15.replace(hour=12))
d3 = demande_de(a)
ok(not evs(d3, "relance_client"), "décroché sans analyse : on attend la synthèse (6 h)")
passage(DEC15.replace(hour=17, minute=30))
r = evs(d3, "relance_client")
ok(len(r) == 1 and r[0]["detail"]["decroche"] is True, "6 h après, sans analyse : relance sans contenu")
ok(derniere(d3)["regle"] == "A1", "un appel décroché sans contenu ne rend pas la main à l'hôtel")
passage(DEC15.replace(hour=18))
ok(len(evs(d3, "relance_client")) == 1, "un second passage n'ajoute rien")

# ------------------------------------------------------------------ 5. le spa : vente annexe, jamais devant une réservation
c4 = securite.empreinte_numero("0611000104")
with db.proprio() as c:
    a = appel(c, DEC18.replace(hour=8, minute=43), c4, service="Spa")
    extraction(c, a, {"objet": "nouvelle_reservation", "prestation": "spa", "participants": 2,
                      "date_arrivee": date(2027, 12, 20),
                      "actions": [{"qui": "hotel", "quoi": "rappeler", "canal": "telephone", "echeance": DEC18.date(),
                                   "heure": time(11, 0)}]})
passage(DEC18.replace(hour=9))
d4 = demande_de(a)
x = derniere(d4)
ok(suivi.type_vente({"prestation": "spa", "objet": "nouvelle_reservation"}) == "annexe", "un soin au spa : vente annexe")
ok(x["priorite"] == "courant" and x["priorite_libelle"] == "Vente annexe · arrivée après-demain · Rappel promis avant 11 h",
   f"9 h : vente annexe, en gris, « {x['priorite_libelle']} »")
passage(DEC18.replace(hour=11, minute=15))
x = derniere(d4)
ok(x["priorite"] == "courant" and x["priorite_libelle"].startswith("Vente annexe"),
   f"11 h 15 : reste une vente annexe, « {x['priorite_libelle']} »")
with db.proprio() as c:
    L = suivi.liste(c, hid, DEC18.replace(hour=11, minute=15))
ok(any(r["id"] == d4 for r in L["annexe"]) and not any(r["id"] == d4 for r in L["a_traiter"]),
   "le spa est rangé dans « Ventes annexes », pas dans « À traiter »")
ok(suivi.type_vente({"a_vendre": "hebergement", "prestation": "spa"}) == "vente"
   and suivi.type_vente({"a_vendre": "rien"}) == "service"
   and suivi.type_vente({"sejour_reserve": "oui", "prestation": "restaurant"}) == "annexe"
   and suivi.type_vente({"objet": "reclamation"}) == "service",
   "type de vente : « ce qui reste à vendre » d'abord, sinon déduit")

# ------------------------------------------------------------------ 6. devis par e-mail : vérifier, puis « reste à faire »
c5 = securite.empreinte_numero("0611000105")
with db.proprio() as c:
    a = appel(c, datetime(2027, 12, 17, 10, 12), c5, service="Groupes")
    extraction(c, a, {"objet": "devis", "prestation": "seminaire", "participants": 18, "date_arrivee": date(2028, 1, 14),
                      "actions": [{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email",
                                   "echeance": date(2027, 12, 17), "heure": time(17, 0)}]})
passage(DEC18.replace(hour=9))
d5 = demande_de(a)
x = derniere(d5)
ok(x["regle"] == "R3" and x["priorite"] == "suivre", "devis promis par e-mail, échéance passée : à vérifier, jamais rouge seul")
with db.proprio() as c:
    act = c.execute("select id from actions where demande_id = %s", (d5,)).fetchone()["id"]
    suivi.confirmer_a_faire(c, d5, act, le=DEC18.replace(hour=9, minute=5))
    suivi.recalculer(c, d5, DEC18.replace(hour=9, minute=5))
x = derniere(d5)
ok(x["etat_apres"] == "a_traiter" and x["regle"] == "R8" and x["priorite"] == "haute",
   f"l'équipe confirme que le devis reste à envoyer : à traiter, priorité haute ({x['regle']}, {x['priorite']})")
ok("devis promis en retard" in x["priorite_libelle"], f"« {x['priorite_libelle']} »")

# ------------------------------------------------------------------ 6 bis. demande faite service fermé
import horaires
with db.proprio() as c:
    c.execute("update services set horaires = %s where id = %s",
              (Jsonb(horaires.lire("lun-ven 9h-21h ; sam 9h-17h30 ; dim fermé")), svc["Réservations"]))
c6 = securite.empreinte_numero("0611000106")
VEN = datetime(2027, 12, 17, 22, 5)                     # vendredi soir, Réservations fermées
with db.proprio() as c:
    a = appel(c, VEN, c6, service="Réception")
    extraction(c, a, {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 2,
                      "date_arrivee": date(2028, 1, 10), "actions": [{"qui": "client", "quoi": "rappeler"}]})
    suivi.integrer_appel(c, a)
    c.execute("update demandes set service = 'Réservations' where appel_origine_id = %s", (a,))
passage(VEN.replace(hour=23))
d6 = demande_de(a)
x = derniere(d6)
ok(x["etat_apres"] == "a_traiter" and x["regle"] == "R11",
   f"« rappelez demain » à 22 h, Réservations fermées : la main revient à l'hôtel ({x['regle']})")
ok(x["priorite"] == "suivre" and "dès l'ouverture, sam. 18 déc." in x["priorite_libelle"],
   f"avant l'ouverture : « {x['priorite_libelle']} »")
passage(datetime(2027, 12, 18, 9, 5))
x = derniere(d6)
ok(x["priorite"] == "haute" and "Réservations était fermé" in x["priorite_libelle"],
   f"à l'ouverture : priorité haute, « {x['priorite_libelle']} »")
c7 = securite.empreinte_numero("0611000107")
with db.proprio() as c:
    a = appel(c, VEN.replace(hour=15), c7, service="Réservations")
    extraction(c, a, {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 2,
                      "actions": [{"qui": "client", "quoi": "rappeler"}]})
    suivi.integrer_appel(c, a)
    c.execute("update demandes set service = 'Réservations' where appel_origine_id = %s", (a,))
passage(VEN.replace(hour=23))
ok(derniere(demande_de(a))["regle"] == "A1", "même demande pendant les horaires : en attente du client")
ok(horaires.ouvert(None, VEN) is None, "pas d'horaires réglés : on ne suppose rien")

# ------------------------------------------------------------------ 7. la liste trie par priorité
with db.proprio() as c:
    L = suivi.liste(c, hid, DEC18.replace(hour=11, minute=15))
rangs = [r["priorite"] for r in L["a_traiter"]]
ok(rangs == sorted(rangs, key=["haute", "suivre", "courant"].index) and rangs[0] == "haute",
   f"« À traiter » trié par priorité ({rangs})")
ok(all(r["priorite_libelle"] for r in L["a_traiter"]), "chaque ligne porte sa raison")

db.fermer()
print("Tous les tests de priorité et de relance passent.")
