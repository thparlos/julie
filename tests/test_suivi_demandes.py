"""Suivi des demandes (db/0032, app/suivi.py) : rapprochement avec indice positif, règles R1–R9, C0–C2, A1,
décisions figées, rejeu, attribution, et les trois scénarios de la spécification plus le cas d'acceptation
(rappel proposé à 10 h 15, le client rappelle de lui-même à 11 h et réserve).
Base de test : PostgreSQL local sur le port 5499, toutes les migrations. Les extractions sont écrites directement
(pas d'IA) : ce sont les faits que le modèle aurait relevés."""
import os, sys
from datetime import datetime, date, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_IA_CLE="cle-de-test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import audio, db, ia, securite, suivi

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ 1. sans base
D = {"date_arrivee": date(2027, 4, 5), "date_depart": date(2027, 4, 7), "participants": 20, "prestation": "groupe",
     "chambres": None, "reference_empreinte": None}
ok(suivi.rapprocher(D, {**D, "date_depart": None})[0] == "certain", "mêmes dates et même taille : lien certain")
ok(suivi.rapprocher(D, {"date_arrivee": None, "participants": None, "prestation": None, "chambres": None,
                        "reference_empreinte": None})[0] == "propose", "aucun indice : jamais certain, même contact")
ok(suivi.rapprocher(D, {**D, "participants": 12})[0] == "propose", "taille différente : contradiction, pas de certitude")
ok(suivi.rapprocher(D, {**D, "participants": None, "date_arrivee": None, "prestation": None})[0] == "propose",
   "même taille sans dates : pas assez distinctif")
ok(suivi.rapprocher({**D, "reference_empreinte": "r1"}, {"reference_empreinte": "r1", "date_arrivee": None,
                    "participants": None, "prestation": None, "chambres": None})[0] == "certain", "même référence : certain")
ok(suivi.heure(datetime(2027, 1, 1, 11, 0)) == "11 h" and suivi.heure(datetime(2027, 1, 1, 10, 15)) == "10 h 15",
   "heures écrites à la française")
ok(audio.a_rappeler_selon_demandes({"demandes": [{"objet": "devis", "conclusion": "action_convenue",
                                                   "actions": [{"qui": "hotel", "quoi": "rappeler"}]}]})
   and audio.a_rappeler_selon_demandes({"demandes": [{"objet": "nouvelle_reservation", "conclusion": "issue_inconnue",
                                                      "actions": []}]})
   and not audio.a_rappeler_selon_demandes({"demandes": [{"objet": "information", "conclusion": "reponse_apportee",
                                                          "actions": []}]}),
   "numéro gardé pour un rappel promis ou une demande sans issue, pas pour une information répondue")

# ------------------------------------------------------------------ 2. avec la base
db.ouvrir()
with db.proprio() as c:
    hid = c.execute("insert into hotels (nom, numeros_mode) values ('Hôtel Suivi', 'rappel') returning id").fetchone()["id"]
    svc = {n: c.execute("insert into services (hotel_id, nom) values (%s, %s) returning id", (hid, n)).fetchone()["id"]
           for n in ("Réception", "Réservation")}

LUNDI = datetime(2027, 1, 11)
n_uid = [0]


def appel(c, quand, contact, type_="Inbound", etapes=((True, "Réception"),), numero=False):
    n_uid[0] += 1
    a = c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte) values (%s, %s, %s, %s, %s) "
                  "returning id", (hid, f"s{n_uid[0]}", quand, type_, contact)).fetchone()["id"]
    for i, (dec, service) in enumerate(etapes, 1):
        c.execute("insert into etapes (appel_id, numero, service_id, decroche_humain, sonnerie_s, conversation_s) "
                  "values (%s, %s, %s, %s, %s, %s)", (a, i, svc.get(service), dec, 25, 60 if dec else 0))
    if numero:
        c.execute("insert into numeros_rappel (appel_id, hotel_id, numero_chiffre, expire_le) "
                  "values (%s, %s, %s, now() + interval '400 days')", (a, hid, b"chiffre"))
    return a


def extraction(c, appel_id, *demandes):
    """Écrit ce que le modèle aurait relevé ; renvoie les identifiants des demandes extraites."""
    c.execute("insert into extractions (appel_id, hotel_id, schema_version, moteur, statut) values (%s, %s, %s, 'test', %s)",
              (appel_id, hid, ia.SCHEMA_DEMANDES, "demandes_extraites" if demandes else "synthese_sans_demande"))
    ids = []
    for rang, d in enumerate(demandes, 1):
        d = {"lien": "nouvelle", "lien_demande_id": None, "prestation": None, "date_arrivee": None, "date_depart": None,
             "chambres": None, "participants": None, "reference_empreinte": None, "conclusion": "issue_inconnue",
             "justification": "Reformulation de test.", "actions": [], **d}
        i = c.execute("""insert into demandes_extraites (appel_id, hotel_id, schema_version, rang, lien_type, lien_demande_id,
                             objet, prestation, date_arrivee, date_depart, chambres, participants, reference_empreinte,
                             conclusion, justification)
                         values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                      (appel_id, hid, ia.SCHEMA_DEMANDES, rang, d["lien"], d["lien_demande_id"], d["objet"], d["prestation"],
                       d["date_arrivee"], d["date_depart"], d["chambres"], d["participants"], d["reference_empreinte"],
                       d["conclusion"], d["justification"])).fetchone()["id"]
        for x in d["actions"]:
            c.execute("insert into actions_extraites (demande_extraite_id, qui, quoi, canal, echeance) "
                      "values (%s, %s, %s, %s, %s)", (i, x.get("qui"), x["quoi"], x.get("canal"), x.get("echeance")))
        ids.append(i)
    return ids


def passage(quand):
    with db.proprio() as c:
        return suivi.passage_hotel(c, hid, quand)


def etat(demande_id):
    with db.proprio() as c:
        return c.execute("select * from v_demandes_etat where demande_id = %s", (demande_id,)).fetchone()


def demande_de(appel_id):
    with db.proprio() as c:
        r = c.execute("select id from demandes where appel_origine_id = %s order by id", (appel_id,)).fetchall()
    return [x["id"] for x in r]


def contact(nom):
    return securite.empreinte_numero(nom)


# ------------------------------------------------------------------ cas d'acceptation : 10 h 15 puis 11 h
E = contact("0611000001")
JEUDI = LUNDI + timedelta(days=3)
SAMEDI = date(2027, 1, 16)
with db.proprio() as c:
    A = appel(c, JEUDI.replace(hour=10), E, etapes=((True, "Réception"), (False, "Réservation")), numero=True)
    (xa,) = extraction(c, A, {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 2,
                              "date_arrivee": SAMEDI})
r = passage(JEUDI.replace(hour=10, minute=15))
(dA,) = demande_de(A)
e = etat(dA)
ok(e["etat"] == "a_traiter" and e["regle"] == "R1", f"10 h 15 : rappel proposé par R1 ({e['regle']})")
with db.proprio() as c:
    d1015 = c.execute("select * from decisions where demande_id = %s order by id", (dA,)).fetchall()[-1]
crit = {x["critere"]: x for x in d1015["criteres"]}
ok(crit["Demande du client"]["valeur"].startswith("Réservation hébergement, 2 chambres, 16 janv."),
   f"critère « demande » : {crit['Demande du client']['valeur']}")
ok("transfert vers Réservation sans réponse" in crit["Parcours"]["valeur"] and crit["Parcours"]["role"] == "déclencheur"
   and crit["Parcours"]["provenance"] == "yeastar", "critère « parcours » : observé dans Yeastar, déclencheur")
ok(crit["Suite connue"]["valeur"] == "Aucune résolution rattachée à 10 h 15" and crit["Suite connue"]["limite"],
   "critère « suite connue » avec sa limite")
ok(crit["Possibilité de rappeler"]["rempli"] and crit["Possibilité de rappeler"]["role"] == "condition nécessaire",
   "critère « joignable » : condition nécessaire remplie")
ok(crit["Valeur de la demande"]["valeur"] == "Inconnue" and crit["Valeur de la demande"]["role"] == "contexte",
   "valeur inconnue, sans effet sur la décision")
ok(d1015["phrase"].startswith("Proposer un rappel lorsqu'une demande de réservation explicite est interrompue"),
   "phrase de R1 enregistrée avec la décision")
ok(passage(JEUDI.replace(hour=10, minute=30))["decisions"] == 0, "second passage sans fait nouveau : aucune décision")

with db.proprio() as c:
    B = appel(c, JEUDI.replace(hour=11), E)
    extraction(c, B, {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 2, "date_arrivee": SAMEDI,
                      "lien": "suite_de", "lien_demande_id": xa, "conclusion": "commande_confirmee"})
passage(JEUDI.replace(hour=11))
e = etat(dA)
ok(e["etat"] == "close_reservee" and e["regle"] == "C1", "11 h : demande close par C1, réservation confirmée")
ok(demande_de(B) == [], "l'appel de 11 h ne crée pas une seconde demande")
with db.proprio() as c:
    h = suivi.historique(c, dA)
    lien = c.execute("select * from demande_appels where demande_id = %s and appel_id = %s", (dA, B)).fetchone()
    rejeu = suivi.rejouer(c, dA, JEUDI.replace(hour=10, minute=15))
    d1015_bis = c.execute("select criteres from decisions where id = %s", (d1015["id"],)).fetchone()
ok(h["lignes"] == ["10 h 15 : rappel proposé (R1 v1)",
                   "11 h : demande résolue lors d'un nouvel appel du client, réservation confirmée (C1 v1)"],
   f"historique de la fiche : {h['lignes']}")
ok(h["attribution"] == "Réservation confirmée sans rappel de l'hôtel : aucun appel sortant de l'hôtel vers ce contact "
                       "entre 10 h 15 et 11 h.", f"pourquoi ce n'est pas une vente après rappel : {h['attribution']}")
ok(h["decisions"][-1]["attribution"] == "resolue_sans_rappel", "attribution : résolue sans rappel")
ok(lien["certitude"] == "certain" and lien["role"] == "confirmation" and "2 chambres" in lien["justification"]
   and "dates" in lien["justification"], f"rapprochement certain et ses indices : {lien['justification']}")
c11 = {x["critere"]: x for x in h["decisions"][-1]["criteres"]}
ok("2 chambres" in c11["Rapprochement"]["valeur"], "la décision de 11 h montre les champs qui rendent le lien certain")
ok(rejeu["regle"] == "R1" and rejeu["etat"] == "a_traiter", "rejeu à 10 h 15 : R1, le rappel était justifié")
ok(d1015_bis["criteres"] == d1015["criteres"], "la décision de 10 h 15 reste figée après la clôture")
with db.proprio() as c:
    rid = suivi.enregistrer_retour(c, d1015["id"], pertinence="oui", suite="reservee_par_le_client")
    rr = c.execute("select * from retours where id = %s", (rid,)).fetchone()
ok(rr["pertinence"] == "oui" and rr["suite"] == "reservee_par_le_client" and rr["demande_id"] == dA,
   "retour : pertinent à 10 h 15, réservé par le client, rattaché à la décision de 10 h 15")

# Même cas, mais l'hôtel a rappelé et parlé au client à 10 h 40 : « confirmée après rappel ».
E_b = contact("0611000002")
with db.proprio() as c:
    A_b = appel(c, JEUDI.replace(hour=10), E_b, etapes=((True, "Réception"), (False, "Réservation")), numero=True)
    (xb,) = extraction(c, A_b, {"objet": "nouvelle_reservation", "chambres": 2, "date_arrivee": SAMEDI})
passage(JEUDI.replace(hour=10, minute=15))
with db.proprio() as c:
    appel(c, JEUDI.replace(hour=10, minute=40), E_b, type_="Outbound", etapes=((True, "Réservation"),))
    B_b = appel(c, JEUDI.replace(hour=11), E_b)
    extraction(c, B_b, {"objet": "nouvelle_reservation", "chambres": 2, "date_arrivee": SAMEDI, "lien": "suite_de",
                        "lien_demande_id": xb, "conclusion": "commande_confirmee"})
passage(JEUDI.replace(hour=11))
(dB,) = demande_de(A_b)
with db.proprio() as c:
    h = suivi.historique(c, dB)
ok(h["decisions"][-1]["attribution"] == "confirmee_apres_rappel" and h["attribution"].startswith("Réservation confirmée après rappel"),
   "contact sortant avant la confirmation : « confirmée après rappel »")

# ------------------------------------------------------------------ scénario 1 : transfert échoué puis reprise
E1 = contact("0611000011")
with db.proprio() as c:
    A1 = appel(c, LUNDI.replace(hour=10, minute=2), E1,
               etapes=((True, "Réception"), (False, "Réservation"), (True, "Réception")), numero=True)
    extraction(c, A1, {"objet": "nouvelle_reservation", "chambres": 2, "date_arrivee": date(2027, 2, 14),
                       "date_depart": date(2027, 2, 16), "conclusion": "commande_confirmee"})
passage(LUNDI.replace(hour=10, minute=15))
(d1,) = demande_de(A1)
e = etat(d1)
ok(e["etat"] == "close_reservee" and e["regle"] == "C0", "scénario 1 : réservation conclue au téléphone, demande déjà close")

# Variante : le client raccroche pendant le transfert ; l'hôtel rappelle à 15 h 20 sans réponse.
E1v = contact("0611000012")
with db.proprio() as c:
    A1v = appel(c, LUNDI.replace(hour=10, minute=2), E1v, etapes=((True, "Réception"), (False, "Réservation")), numero=True)
    extraction(c, A1v, {"objet": "nouvelle_reservation", "chambres": 2, "date_arrivee": date(2027, 2, 14)})
passage(LUNDI.replace(hour=10, minute=15))
(d1v,) = demande_de(A1v)
ok(etat(d1v)["regle"] == "R1", "variante : abandon pendant le transfert, rappel ajouté par règle (R1)")
with db.proprio() as c:
    acts = c.execute("select * from actions where demande_id = %s", (d1v,)).fetchall()
    appel(c, LUNDI.replace(hour=15, minute=20), E1v, type_="Outbound", etapes=((False, "Réservation"),))
ok(len(acts) == 1 and acts[0]["source"] == "regle" and acts[0]["qui"] == "hotel", "action « rappeler » : source règle, qui hôtel")
r = passage(LUNDI.replace(hour=16))
with db.proprio() as c:
    d, actions, evs = suivi.charger(c, d1v)
    ev = suivi.evaluer(d, actions, evs, LUNDI.replace(hour=16), True)
ok(r["sortants"] == 1 and etat(d1v)["regle"] == "R1", "tentative sans réponse : la fiche reste à traiter")
ok({x["critere"]: x for x in ev["criteres"]}["Tentatives"]["valeur"] == "1 tentative(s), la dernière lun. 11 janv. 15 h 20",
   "la fiche affiche la tentative")
ok(passage(LUNDI.replace(hour=16, minute=10))["sortants"] == 0, "un second passage n'ajoute pas la même tentative")

# Variante sans numéro conservé : R6.
E1n = contact("0611000013")
with db.proprio() as c:
    A1n = appel(c, LUNDI.replace(hour=10, minute=5), E1n, etapes=((True, "Réception"), (False, "Réservation")))
    extraction(c, A1n, {"objet": "nouvelle_reservation", "chambres": 1})
passage(LUNDI.replace(hour=10, minute=15))
e = etat(demande_de(A1n)[0])
ok(e["etat"] == "a_verifier" and e["regle"] == "R6" and "dans votre standard" in e["question"],
   "numéro non conservé : « retrouver l'appel dans votre standard » (R6)")

# Rappel décroché sans synthèse : issue inconnue (R5) après le délai laissé à la synthèse.
with db.proprio() as c:
    appel(c, LUNDI.replace(hour=17), E1v, type_="Outbound", etapes=((True, "Réservation"),))
passage(LUNDI.replace(hour=17, minute=10))
ok(etat(d1v)["etat"] == "en_attente_client" or etat(d1v)["regle"] != "R5", "rappel décroché : pas encore de question")
passage(LUNDI.replace(hour=23, minute=30))
e = etat(d1v)
ok(e["regle"] == "R5" and "issue du rappel" in e["question"], "6 h après un rappel décroché sans contenu : issue demandée (R5)")

# ------------------------------------------------------------------ scénario 2 : devis promis par e-mail
E2 = contact("0611000021")
with db.proprio() as c:
    B1 = appel(c, LUNDI.replace(hour=15, minute=10), E2, etapes=((True, "Réservation"),))
    (xb1,) = extraction(c, B1, {"objet": "devis", "prestation": "seminaire", "participants": 40,
                                "date_arrivee": date(2027, 3, 12), "conclusion": "action_convenue",
                                "actions": [{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email",
                                             "echeance": date(2027, 1, 13)}]})
passage(LUNDI.replace(hour=16))
(d2,) = demande_de(B1)
ok(etat(d2)["etat"] == "a_traiter" and etat(d2)["regle"] == "R8", "scénario 2, lundi : devis à envoyer, à traiter")
passage(LUNDI + timedelta(days=3, hours=8))
e = etat(d2)
ok(e["etat"] == "a_verifier" and e["regle"] == "R3" and e["question"] == "Le devis promis par e-mail pour le mer. 13 janv. a-t-il été fait ?",
   f"jeudi : échéance passée, CallPlot ne voit pas les e-mails (R3) : {e['question']}")
with db.proprio() as c:
    act = c.execute("select id from actions where demande_id = %s", (d2,)).fetchone()["id"]
    suivi.declarer_action_faite(c, d2, act, le=LUNDI + timedelta(days=3, hours=9))
passage(LUNDI + timedelta(days=3, hours=9, minutes=5))
ok(etat(d2)["etat"] == "en_attente_client", "« Oui, envoyé » : en attente du client, hors de la liste")
with db.proprio() as c:
    B2 = appel(c, LUNDI + timedelta(days=4, hours=11), E2)
    extraction(c, B2, {"objet": "devis", "prestation": "seminaire", "participants": 40, "date_arrivee": date(2027, 3, 12),
                       "lien": "suite_de", "lien_demande_id": xb1, "conclusion": "commande_confirmee"})
passage(LUNDI + timedelta(days=4, hours=11, minutes=10))
ok(etat(d2)["etat"] == "close_reservee" and etat(d2)["regle"] == "C1", "vendredi : même séminaire, même taille, close réservée")

# Sans nouvelles depuis 30 jours : R7.
E2b = contact("0611000022")
with db.proprio() as c:
    B3 = appel(c, LUNDI.replace(hour=15), E2b, etapes=((True, "Réservation"),))
    extraction(c, B3, {"objet": "devis", "conclusion": "action_convenue",
                       "actions": [{"qui": "client", "quoi": "autre", "canal": "telephone"}]})
passage(LUNDI.replace(hour=16))
(d2b,) = demande_de(B3)
ok(etat(d2b)["etat"] == "en_attente_client", "seul le client doit agir : en attente du client")
passage(LUNDI + timedelta(days=31))
ok(etat(d2b)["regle"] == "R7", "sans nouvelles depuis 30 jours : vérification (R7), aucune clôture automatique")

# ------------------------------------------------------------------ scénario 3 : deux demandes du même numéro
def agence(numero):
    """Lundi : groupe de 20 en avril (devis par e-mail). Mardi : groupe de 12 en mai (rappel promis jeudi)."""
    E3 = contact(numero)
    with db.proprio() as c:
        C1 = appel(c, LUNDI.replace(hour=9), E3, etapes=((True, "Réservation"),), numero=True)
        (xa,) = extraction(c, C1, {"objet": "devis", "prestation": "groupe", "participants": 20,
                                   "date_arrivee": date(2027, 4, 5), "date_depart": date(2027, 4, 7),
                                   "conclusion": "action_convenue",
                                   "actions": [{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email",
                                                "echeance": date(2027, 1, 13)}]})
        C2 = appel(c, LUNDI + timedelta(days=1, hours=9), E3, etapes=((True, "Réservation"),), numero=True)
        (xb,) = extraction(c, C2, {"objet": "devis", "prestation": "groupe", "participants": 12,
                                   "date_arrivee": date(2027, 5, 20), "conclusion": "action_convenue",
                                   "actions": [{"qui": "hotel", "quoi": "rappeler", "canal": "telephone",
                                                "echeance": date(2027, 1, 14)}]})
    passage(LUNDI + timedelta(days=1, hours=10))
    return E3, demande_de(C1)[0], demande_de(C2)[0], xa, xb

JEUDI_1140 = LUNDI + timedelta(days=3, hours=11, minutes=40)

# 3a : « l'agence confirme le groupe de 20 en avril ».
E3, dA_, dB_, xa, xb = agence("0611000031")
ok(etat(dB_)["regle"] == "R2", "mardi : rappel promis pour le groupe de mai (R2)")
with db.proprio() as c:
    C3 = appel(c, JEUDI_1140, E3)
    extraction(c, C3, {"objet": "nouvelle_reservation", "prestation": "groupe", "participants": 20,
                       "date_arrivee": date(2027, 4, 5), "lien": "suite_de", "lien_demande_id": xa,
                       "conclusion": "commande_confirmee"})
passage(JEUDI_1140 + timedelta(minutes=5))
ok(etat(dA_)["etat"] == "close_reservee", "3a : groupe d'avril confirmé, close réservée")
ok(etat(dB_)["regle"] == "R2" and etat(dB_)["etat"] == "a_traiter", "3a : groupe de mai non touché, rappel toujours à faire")

# 3b : « l'agence confirme le groupe », sans dire lequel.
E3, dA_, dB_, xa, xb = agence("0611000032")
with db.proprio() as c:
    C3 = appel(c, JEUDI_1140, E3)
    extraction(c, C3, {"objet": "nouvelle_reservation", "lien": "incertain", "conclusion": "commande_confirmee"})
passage(JEUDI_1140 + timedelta(minutes=5))
ea, eb = etat(dA_), etat(dB_)
ok(ea["regle"] == "R4" and eb["regle"] == "R4" and ea["question"] == eb["question"]
   and ea["question"] == "L'appel du jeu. 14 janv. 11 h 40 concerne-t-il cette demande ?",
   f"3b : les deux demandes à vérifier avec la même question, rien n'est clos ({ea['question']})")
ok(demande_de(C3) == [], "3b : pas de nouvelle demande créée pour une confirmation ambiguë")
with db.proprio() as c:
    suivi.trancher_lien(c, dA_, C3, True, le=JEUDI_1140 + timedelta(hours=1))
    suivi.trancher_lien(c, dB_, C3, False, le=JEUDI_1140 + timedelta(hours=1))
passage(JEUDI_1140 + timedelta(hours=1, minutes=5))
ok(etat(dA_)["etat"] == "close_reservee" and etat(dA_)["regle"] == "C1", "3b : l'équipe choisit le groupe d'avril, close")
ok(etat(dB_)["regle"] == "R2", "3b : le groupe de mai revient au rappel promis")

# 3c : une seule demande ouverte, « c'est réservé » sans date ni taille.
E3c = contact("0611000033")
with db.proprio() as c:
    C1 = appel(c, LUNDI.replace(hour=9), E3c, etapes=((True, "Réservation"),), numero=True)
    (xa,) = extraction(c, C1, {"objet": "devis", "prestation": "groupe", "participants": 20,
                               "date_arrivee": date(2027, 4, 5), "conclusion": "action_convenue",
                               "actions": [{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email",
                                            "echeance": date(2027, 1, 20)}]})
    C3 = appel(c, JEUDI_1140, E3c)
    extraction(c, C3, {"objet": "nouvelle_reservation", "lien": "suite_de", "lien_demande_id": xa,
                       "conclusion": "commande_confirmee"})
passage(JEUDI_1140 + timedelta(minutes=5))
(d3c,) = demande_de(C1)
e = etat(d3c)
with db.proprio() as c:
    lien = c.execute("select * from demande_appels where demande_id = %s and appel_id = %s", (d3c, C3)).fetchone()
ok(e["regle"] == "R4" and lien["certitude"] == "propose" and "Aucun indice" in lien["justification"],
   "3c : un seul candidat mais aucun indice positif : à vérifier, rien n'est clos")

# Contradiction : suite_de vers une demande dont la taille diffère.
E4 = contact("0611000041")
with db.proprio() as c:
    F1 = appel(c, LUNDI.replace(hour=9), E4, etapes=((True, "Réservation"),), numero=True)
    (xf,) = extraction(c, F1, {"objet": "nouvelle_reservation", "chambres": 2, "date_arrivee": date(2027, 2, 1),
                               "conclusion": "action_convenue", "actions": [{"qui": "hotel", "quoi": "rappeler"}]})
    F2 = appel(c, LUNDI.replace(hour=14), E4)
    extraction(c, F2, {"objet": "nouvelle_reservation", "chambres": 3, "date_arrivee": date(2027, 2, 1),
                       "lien": "suite_de", "lien_demande_id": xf, "conclusion": "commande_confirmee"})
passage(LUNDI.replace(hour=15))
e = etat(demande_de(F1)[0])
ok(e["regle"] == "R4", "champ contradictoire (2 chambres puis 3) : rapprochement à vérifier, pas de clôture")

# Une correction de l'équipe l'emporte toujours.
with db.proprio() as c:
    suivi.corriger(c, demande_de(F1)[0], "perdue", le=LUNDI.replace(hour=16))
passage(LUNDI.replace(hour=16, minute=5))
ok(etat(demande_de(F1)[0])["etat"] == "close_sans_suite" and etat(demande_de(F1)[0])["regle"] == "C2",
   "correction de l'équipe : close sans suite (C2)")

# Une nouvelle analyse d'un appel déjà suivi ne duplique rien.
with db.proprio() as c:
    n = c.execute("select count(*) n from demandes where hotel_id = %s", (hid,)).fetchone()["n"]
    ok(suivi.integrer_appel(c, A) == [], "appel déjà intégré : ignoré")
    ok(c.execute("select count(*) n from demandes where hotel_id = %s", (hid,)).fetchone()["n"] == n, "aucune demande en double")

# Une information bien répondue n'ouvre pas de demande.
with db.proprio() as c:
    I = appel(c, LUNDI.replace(hour=12), contact("0611000051"))
    extraction(c, I, {"objet": "information", "conclusion": "reponse_apportee"})
passage(LUNDI.replace(hour=12, minute=10))
ok(demande_de(I) == [], "information bien répondue : pas de demande")

with db.proprio() as c:
    c.execute("delete from hotels where id = %s", (hid,))
db.fermer()
print("Tous les tests du suivi des demandes passent.")
