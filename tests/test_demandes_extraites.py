"""Extraction des demandes dans la même passe que la synthèse (contrat « demandes-1 », db/0031).
Base de test : la même que test_parcours.py (PostgreSQL local sur le port 5499, toutes les migrations)."""
import json, os, sys
from datetime import datetime, date, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_IA_CLE="cle-de-test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import httpx
import ia, audio, db, securite

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ 1. validation, sans base
an = date.today().year + 1
brut = [
    {"objet": "devis", "prestation": "seminaire", "service": "Réservation", "lien": "suite_de", "lien_demande_id": 999,
     "lien_raison": "même séminaire", "date_arrivee": f"{an}-03-12", "date_depart": f"{an}-03-10", "chambres": None,
     "nuits": "2", "participants": 40, "montant_annonce": 0, "montant_unite": "total", "reference": "DV-2027-0042",
     "conclusion": "action_convenue", "client_relance": "oui",
     "actions": [{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email", "echeance": f"{an}-01-13",
                  "echeance_heure": "9h30", "echeance_texte": "d'ici mercredi", "service": None},
                 {"qui": "personne", "quoi": "rappeler", "canal": "pigeon", "echeance": "mercredi", "echeance_heure": "25:00",
                  "echeance_texte": None, "service": None},
                 {"qui": "hotel", "quoi": "danser"}],
     "justification": "M. Martin (06 12 34 56 78) veut un devis pour 40 personnes le 12/03.", "etape": 2},
    {"objet": "inventé", "justification": "x"},
    {"objet": "information", "justification": "  "},
    {"objet": "nouvelle_reservation", "lien": "nouvelle", "lien_raison": "rien", "conclusion": "bizarre",
     "chambres": 2, "nuits": 1.5, "date_arrivee": "1999-01-01", "justification": "Deux chambres pour samedi.", "actions": "non"},
]
v = ia.valider_demandes(brut, candidats={412})
ok(len(v) == 2, "objet inconnu ou justification vide : demande écartée")
d0, d1 = v
ok(d0["lien"] == "incertain" and d0["lien_demande_id"] is None and d0["lien_raison"] == "même séminaire",
   "lien vers une demande qui n'était pas proposée : devient incertain")
ok(d0["date_arrivee"] == date(an, 3, 12) and d0["date_depart"] is None, "date de départ avant l'arrivée : inconnue")
ok(d0["nuits"] == 2 and d0["chambres"] is None and d0["participants"] == 40, "nombres lus, null gardé pour l'inconnu")
ok(d0["montant_annonce"] is None and d0["montant_unite"] is None, "montant nul : inconnu, et pas d'unité seule")
ok(d0["client_relance"] is False, "client_relance : seulement un vrai booléen")
ok(d0["reference"] == "DV20270042", "référence normalisée (gardée en mémoire seulement)")
ok("06 12" not in d0["justification"] and "[masqué]" in d0["justification"] and "40 personnes" in d0["justification"],
   "justification anonymisée, quantités gardées")
a0, a1 = d0["actions"]
ok(len(d0["actions"]) == 2 and a0["echeance"] == date(an, 1, 13) and a0["echeance_heure"] == "09:30" and a0["canal"] == "email",
   "action : échéance et heure lues, action inconnue écartée")
ok(a1["qui"] is None and a1["canal"] is None and a1["echeance"] is None and a1["echeance_heure"] is None,
   "action : qui, canal et échéance invalides deviennent inconnus")
ok(d1["conclusion"] == "issue_inconnue" and d1["lien_raison"] is None and d1["nuits"] is None
   and d1["date_arrivee"] is None and d1["actions"] == [], "conclusion inconnue, nuits non entières, date absurde : inconnues")
ok(ia.valider({"resume": "ok"})["demandes"] == [], "réponse sans demandes (ancien modèle) : liste vide, pas d'erreur")
ok(securite.empreinte_reference("h1", "dv-2027 0042") == securite.empreinte_reference("h1", "DV20270042")
   != securite.empreinte_reference("h2", "DV20270042"), "empreinte de référence : stable, propre à chaque organisation")

# ------------------------------------------------------------------ 2. de bout en bout avec la base et une fausse IA
db.ouvrir()
vus = []
REPONSES = {}

def ia_simulee(req: httpx.Request):
    corps = json.loads(req.content)
    donnees = json.loads(corps["messages"][1]["content"])
    vus.append(donnees)
    ok("demandes" in json.dumps(corps.get("response_format", {})) or corps.get("response_format") is None
       or corps["response_format"].get("type") == "json_object", "schéma de réponse avec les demandes")
    r = REPONSES[donnees["transcription"]](donnees)
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(r, ensure_ascii=False)}}],
                                     "usage": {"prompt_tokens": 2500, "completion_tokens": 500}})

http = httpx.Client(transport=httpx.MockTransport(ia_simulee))
base = {"issue": "Demande transmise", "ressenti": "Neutre", "a_rappeler": False, "suivi": None, "suivi_service": None,
        "contexte": None, "langue": "fr", "langues": ["fr"], "sujets": []}

with db.proprio() as c:
    hid = c.execute("insert into hotels (nom) values ('Hôtel Demandes') returning id").fetchone()["id"]
    autre = c.execute("insert into hotels (nom) values ('Autre hôtel') returning id").fetchone()["id"]
    E = securite.empreinte_numero("0611223344")
    lundi = datetime(an, 1, 11, 15, 10)
    def appel(uid, quand, empreinte=E, type_="Inbound", renvoye=False, h=None):
        return c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte, renvoye) "
                         "values (%s, %s, %s, %s, %s, %s) returning id",
                         (h or hid, uid, quand, type_, empreinte, renvoye)).fetchone()["id"]
    A1 = appel("d1", lundi)
    A2 = appel("d2", lundi + timedelta(days=4))
    A3 = appel("d3", lundi + timedelta(days=5), empreinte=None)               # numéro masqué
    A4 = appel("d4", lundi + timedelta(days=5), type_="Internal")
    A5 = appel("d5", lundi + timedelta(days=40))                              # plus de 30 jours après
    B1 = appel("e1", lundi + timedelta(days=4), h=autre)                       # même numéro, autre organisation

def analyser(appel_id, hotel_id, transcription):
    with db.proprio() as c:
        parcours, catalogue, avant, info, dem = audio._contexte(c, appel_id, hotel_id)
    s = ia.synthetiser(transcription, parcours, catalogue, "fr", http, avant, info, dem)
    with db.proprio() as c:
        audio.enregistrer(c, {"appel_id": appel_id, "hotel_id": hotel_id}, s)
    return s, vus[-1]

# Lundi : devis de séminaire promis par e-mail
REPONSES["seminaire"] = lambda d: {**base, "resume": "Le client demande un devis pour un séminaire de 40 personnes.",
    "demandes": [{"lien": "nouvelle", "lien_demande_id": None, "lien_raison": None, "objet": "devis",
                  "prestation": "seminaire", "service": "Réservation", "date_arrivee": f"{an}-03-12", "date_depart": None,
                  "chambres": None, "nuits": None, "participants": 40, "montant_annonce": None, "montant_unite": None,
                  "reference": "DV-0042", "conclusion": "action_convenue", "client_relance": False,
                  "actions": [{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email", "echeance": f"{an}-01-13",
                               "echeance_heure": None, "echeance_texte": "d'ici mercredi", "service": "Réservation"}],
                  "justification": "Devis pour une journée d'étude de 40 personnes le 12 mars, envoyé par e-mail d'ici mercredi.",
                  "etape": 1}]}
s, envoye = analyser(A1, hid, "seminaire")
ok(envoye["appel"]["date"] == f"{an}-01-11 15:10 (lundi)", "date et jour de l'appel transmis pour situer « mercredi »")
ok(envoye["demandes_precedentes"] == [], "premier appel du contact : aucune demande candidate")
with db.proprio() as c:
    ex = c.execute("select * from extractions where appel_id = %s", (A1,)).fetchone()
    dA = c.execute("select * from demandes_extraites where appel_id = %s", (A1,)).fetchone()
    act = c.execute("select * from actions_extraites where demande_extraite_id = %s", (dA["id"],)).fetchall()
ok(ex["statut"] == "demandes_extraites" and ex["schema_version"] == "demandes-1", "extraction enregistrée et versionnée")
ok(dA["objet"] == "devis" and dA["participants"] == 40 and dA["date_arrivee"] == date(an, 3, 12) and dA["nuits"] is None,
   "demande enregistrée : faits dits, inconnu laissé vide")
ok(dA["reference_empreinte"] == securite.empreinte_reference(hid, "DV0042") and "0042" not in json.dumps(dict(dA), default=str).replace(
   dA["reference_empreinte"], ""), "référence gardée seulement sous forme d'empreinte")
ok(len(act) == 1 and act[0]["qui"] == "hotel" and act[0]["canal"] == "email" and act[0]["echeance"] == date(an, 1, 13),
   "action enregistrée : qui, canal, échéance")

# Vendredi : le même contact confirme ; le modèle reçoit la demande de lundi et propose le rapprochement
def confirmation(d):
    cand = d["demandes_precedentes"]
    ok(len(cand) == 1 and cand[0]["id"] == dA["id"] and cand[0]["participants"] == 40
       and "envoyer_devis" in (cand[0]["actions"] or ""), "même contact : la demande de lundi est proposée au modèle")
    return {**base, "issue": "Réservation prise", "resume": "Le client confirme le séminaire.",
            "demandes": [{"lien": "suite_de", "lien_demande_id": cand[0]["id"], "lien_raison": "même séminaire, 40 personnes, 12 mars",
                          "objet": "devis", "prestation": "seminaire", "service": None, "date_arrivee": f"{an}-03-12",
                          "date_depart": None, "chambres": None, "nuits": None, "participants": 40, "montant_annonce": 4800,
                          "montant_unite": "total", "reference": "dv 0042", "conclusion": "commande_confirmee",
                          "client_relance": False, "actions": [], "justification": "Le client confirme le séminaire de 40 personnes.",
                          "etape": None}]}
REPONSES["confirme"] = confirmation
analyser(A2, hid, "confirme")
with db.proprio() as c:
    dB = c.execute("select * from demandes_extraites where appel_id = %s", (A2,)).fetchone()
ok(dB["lien_type"] == "suite_de" and dB["lien_demande_id"] == dA["id"] and dB["conclusion"] == "commande_confirmee"
   and dB["montant_annonce"] == 4800 and dB["montant_unite"] == "total", "rapprochement proposé enregistré (proposition, pas décision)")
ok(dB["reference_empreinte"] == dA["reference_empreinte"], "même référence citée : même empreinte")

# Sans empreinte exploitable, appel interne, plus de 30 jours, autre organisation : aucun candidat
REPONSES["rien"] = lambda d: {**base, "resume": "Question sur le parking, réponse donnée.", "demandes": []}
for aid, h, msg in ((A3, hid, "numéro masqué"), (A4, hid, "appel interne"), (A5, hid, "plus de 30 jours après"),
                    (B1, autre, "même numéro dans une autre organisation")):
    _, envoye = analyser(aid, h, "rien")
    ok(envoye["demandes_precedentes"] == [], f"{msg} : aucune demande candidate")
with db.proprio() as c:
    ok(c.execute("select statut from extractions where appel_id = %s", (A3,)).fetchone()["statut"] == "synthese_sans_demande",
       "synthèse sans demande : statut distinct de « rien à lire »")

# Un lien inventé (id d'une demande d'un autre contact) devient incertain
REPONSES["invente"] = lambda d: {**base, "resume": "Le client dit que c'est réservé.",
    "demandes": [{**confirmation({"demandes_precedentes": [{"id": dA["id"], "participants": 40, "actions": "envoyer_devis"}]})["demandes"][0],
                  "lien_demande_id": dB["id"] + 1000}]}
analyser(A5, hid, "invente")
with db.proprio() as c:
    ok(c.execute("select lien_type, lien_demande_id from demandes_extraites where appel_id = %s", (A5,)).fetchone()
       == {"lien_type": "incertain", "lien_demande_id": None}, "lien vers une demande non proposée : incertain")

# Nouvelle analyse du même appel : remplace, ne duplique pas
analyser(A1, hid, "seminaire")
with db.proprio() as c:
    n = c.execute("select count(*) n from demandes_extraites where appel_id = %s", (A1,)).fetchone()["n"]
    m = c.execute("select count(*) n from extractions where appel_id = %s", (A1,)).fetchone()["n"]
ok(n == 1 and m == 1, "nouvelle analyse du même appel : l'extraction est remplacée, pas dupliquée")

# Conversation inaudible : statut « pas de conversation »
with db.proprio() as c:
    audio.enregistrer(c, {"appel_id": A4, "hotel_id": hid},
                      {**base, "resume": "Conversation inaudible ou trop courte.", "issue": "Autre", "demandes": [],
                       "statut_extraction": "pas_de_conversation"})
    ok(c.execute("select statut from extractions where appel_id = %s", (A4,)).fetchone()["statut"] == "pas_de_conversation",
       "conversation inaudible : statut « pas de conversation »")
    ok(c.execute("select count(*) n from demandes_extraites where appel_id = %s", (A4,)).fetchone()["n"] == 0,
       "conversation inaudible : l'ancienne extraction est effacée")

with db.proprio() as c:
    c.execute("delete from hotels where id in (%s, %s)", (hid, autre))
print("Tous les tests de l'extraction des demandes passent.")
