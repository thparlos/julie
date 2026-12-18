"""Le fil d'une demande (app/recit.py) : paragraphe en phrases modèles, chronologie des appels avec des cases colorées,
et situation à la date d'observation. Le test des trois appels, dans les deux sens, et un transfert interrompu.
Base de test : PostgreSQL local sur le port 5499, toutes les migrations."""
import os, sys
from datetime import datetime, date, time
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_IA_CLE="cle-de-test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import db, ia, recit, securite, suivi

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

db.ouvrir()
with db.proprio() as c:
    hid = c.execute("insert into hotels (nom, numeros_mode) values ('Hôtel Récit', 'rappel') returning id").fetchone()["id"]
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



# ------------------------------------------------------------------ 1. l'hôtel s'engage
d1 = trois_appels(securite.empreinte_numero("0611000201"), "hotel")
with db.proprio() as c:
    suivi.passage_hotel(c, hid, DEC18.replace(hour=9, minute=30))
    f = recit.fil(c, d1, DEC18.replace(hour=9, minute=30))
print(f["paragraphe"]); print(f["situation"])
ok(f["paragraphe"].startswith("Le 15 déc., le client demande une réservation : hébergement, 4 chambres, 8 personnes, "
                              "du 19 au 21 déc."), "paragraphe : la demande d'origine, en phrase modèle")
ok("Le client rappelle à 16 h 25 sans obtenir de réponse." in f["paragraphe"], "paragraphe : le rappel sans réponse du même jour")
ok("Le 16 déc., le client reprend sa demande. Le service Réservations s'engage à rappeler le client avant 18 h." in f["paragraphe"],
   "paragraphe : qui s'est engagé, à quoi, pour quand")
ok(f["situation"] == "2 jours depuis le dernier échange · sam. 18 déc. 9 h 30. Aucun nouvel appel visible dans Yeastar. "
                     "Action proposée : rappeler le client.", "situation à la date d'observation")
print(f["bref"]); print(f["attendu"]); print(f["constat"])
ok(f["bref"][0] == "Le client a appelé 3 fois." and any("s'est engagé à rappeler le client avant 18 h" in p for p in f["bref"])
   and "ni l'hôtel ni le client n'ont rappelé" in f["bref"][-2] and f["bref"][-1] == "L'arrivée est prévue demain.", "résumé en phrases : appels, engagement, arrivée")
ok([(x["texte"], x["etat"]) for x in f["attendu"]] == [("L'hôtel appelle ce numéro", "pas_encore"),
                                                         ("Ce numéro rappelle l'hôtel", "pas_encore")]
   and f["constat"].startswith("Ni l'un ni l'autre ne s'est passé") and f["constat"].endswith("rappeler le client."),
   "prochaine étape attendue : ni l'hôtel ni le client depuis le dernier échange")
e = f["etapes"]
ok([x["titre"] for x in e] == ["Demande du client", "Le client rappelle sans réponse", "Nouvel échange sur la demande"],
   "trois appels dans l'ordre")
ok([x["ton"] for x in e[0]["cases"]] == ["ok", "engagement_hotel"] and e[1]["cases"][-1]["ton"] == "manque"
   and e[2]["cases"][-1] == {"texte": "Rappel promis par l'hôtel avant 18 h", "ton": "engagement_hotel"},
   "cases : décroché en vert, sans réponse en rouge, engagement de l'hôtel en orange")
ok(e[1]["cases"][0]["texte"] == "Réservations · sans réponse · sonnerie 32 s", "parcours : sonnerie de l'appel manqué")
ok(e[0]["source"] == "Synthèse IA" and e[1]["source"] == "Journal Yeastar"
   and "motif de cette tentative reste inconnu" in e[1]["texte"], "chaque fait porte sa source ; motif inconnu dit tel quel")

# ------------------------------------------------------------------ 2. le client s'engage
d2 = trois_appels(securite.empreinte_numero("0611000202"), "client")
with db.proprio() as c:
    suivi.passage_hotel(c, hid, DEC18.replace(hour=9, minute=30))
    f = recit.fil(c, d2, DEC18.replace(hour=9, minute=30))
ok("Le client indique qu'il rappellera avant 18 h." in f["paragraphe"], "paragraphe : engagement du client")
ok(f["situation"].endswith("En attente du client : l'hôtel n'a pas d'engagement en cours."), f"situation : {f['situation']}")
ok(f["etapes"][2]["ton"] == "engagement_client", "l'appel porte le ton de l'engagement du client")

# ------------------------------------------------------------------ 3. transfert interrompu, puis l'hôtel rappelle
c3 = securite.empreinte_numero("0611000203")
with db.proprio() as c:
    n_uid[0] += 1
    a = c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte) values (%s, %s, %s, 'Inbound', %s) "
                  "returning id", (hid, f"r{n_uid[0]}", DEC18.replace(hour=9, minute=7), c3)).fetchone()["id"]
    for i, (s_, dec, conv, sonn) in enumerate((("Réception", True, 54, 5), ("Réservations", False, 0, 26)), 1):
        c.execute("insert into etapes (appel_id, numero, service_id, decroche_humain, sonnerie_s, conversation_s) "
                  "values (%s, %s, %s, %s, %s, %s)", (a, i, svc[s_], dec, sonn, conv))
    c.execute("insert into numeros_rappel (appel_id, hotel_id, numero_chiffre, expire_le) "
              "values (%s, %s, %s, now() + interval '400 days')", (a, hid, b"chiffre"))
    extraction(c, a, {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 2,
                      "date_arrivee": date(2027, 12, 19)})
passage(DEC18.replace(hour=9, minute=15))
d3 = demande_de(a)
with db.proprio() as c:
    sortant = c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte) values (%s, 'r-s', %s, "
                        "'Outbound', %s) returning id", (hid, DEC18.replace(hour=9, minute=40), c3)).fetchone()["id"]
    c.execute("insert into etapes (appel_id, numero, service_id, decroche_humain, sonnerie_s) values (%s, 1, %s, false, 30)",
              (sortant, svc["Réservations"]))
    suivi.passage_hotel(c, hid, DEC18.replace(hour=9, minute=45))
    f = recit.fil(c, d3, DEC18.replace(hour=9, minute=45))
print(f["paragraphe"])
ok([x["texte"] for x in f["etapes"][0]["cases"]] == ["Réception · décroché · 54 s", "Réservations · sans réponse · sonnerie 26 s",
                                                    "Fin de l'appel · sans reprise"], "transfert interrompu : fin sans reprise")
ok(f["etapes"][1]["sens"] == "sortant" and f["etapes"][1]["titre"] == "Rappel de l'hôtel sans réponse"
   and "L'hôtel rappelle à 9 h 40, sans réponse." in f["paragraphe"], "le rappel de l'hôtel apparaît dans le fil")

db.fermer()
print("Tous les tests du fil de la demande passent.")
