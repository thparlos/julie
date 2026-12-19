"""Numéros fréquents et ventes (db/0038, app/correspondants.py, app/suivi.py moteur suivi-3).
Un numéro classé « chambres », « équipe » ou « partenaire » ne crée jamais de fiche, et ses fiches ouvertes sont closes ;
un « relais » garde ses appels mais ne les relie à aucun client ; un même appel qui parle du même séjour sous deux angles
ne donne qu'une fiche ; le numéro de chambre n'est gardé que pour les appels des chambres, 30 jours.
Base de test : PostgreSQL local sur le port 5499, toutes les migrations. Les extractions sont écrites directement."""
import os, sys
from datetime import datetime, date, time, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0", JULIE_IA_CLE="cle-de-test")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import db, ia, securite, suivi, audio, correspondants

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

db.ouvrir()
with db.proprio() as c:
    hid = c.execute("insert into hotels (nom, numeros_mode) values ('Hôtel Numéros', 'rappel') returning id").fetchone()["id"]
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


def extraction(c, appel_id, d, rang=1):
    c.execute("insert into extractions (appel_id, hotel_id, schema_version, moteur, statut) "
              "values (%s, %s, %s, 'test', 'demandes_extraites') on conflict do nothing", (appel_id, hid, ia.SCHEMA_DEMANDES))
    d = {"lien": "nouvelle", "lien_demande_id": None, "prestation": None, "date_arrivee": None, "date_depart": None,
         "chambres": None, "participants": None, "reference_empreinte": None, "conclusion": "issue_inconnue",
         "justification": "Reformulation de test.", "actions": [], **d}
    d = {k: v for k, v in d.items()}
    i = c.execute("""insert into demandes_extraites (appel_id, hotel_id, schema_version, rang, lien_type, lien_demande_id,
                         objet, prestation, date_arrivee, date_depart, chambres, participants, reference_empreinte,
                         conclusion, justification, sejour_reserve, a_vendre)
                     values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                  (appel_id, hid, ia.SCHEMA_DEMANDES, rang, d["lien"], d["lien_demande_id"], d["objet"], d["prestation"],
                   d["date_arrivee"], d["date_depart"], d["chambres"], d["participants"], d["reference_empreinte"],
                   d["conclusion"], d["justification"], d.get("sejour_reserve"), d.get("a_vendre"))).fetchone()["id"]
    for x in d["actions"]:
        c.execute("insert into actions_extraites (demande_extraite_id, qui, quoi, canal, echeance, echeance_heure) "
                  "values (%s, %s, %s, %s, %s, %s)", (i, x.get("qui"), x["quoi"], x.get("canal"), x.get("echeance"),
                                                      x.get("heure")))
    return i



def demandes_de(appel_id):
    with db.proprio() as c:
        return [r["id"] for r in c.execute("select id from demandes where appel_origine_id = %s order by id", (appel_id,))]


def integrer(appel_id):
    with db.proprio() as c:
        return suivi.integrer_appel(c, appel_id)


J = datetime(2027, 12, 10, 9, 0)
DEMANDE = {"objet": "nouvelle_reservation", "prestation": "hebergement", "chambres": 1, "date_arrivee": date(2027, 12, 20),
           "actions": [{"qui": "hotel", "quoi": "rappeler", "canal": "telephone"}]}

# ------------------------------------------------------------------ 1. classer un numéro : ses fiches se ferment
ch = securite.empreinte_numero("0499000001")
with db.proprio() as c:
    a1 = appel(c, J, ch)
    extraction(c, a1, DEMANDE)
ok(len(integrer(a1)) == 1, "avant classement : l'appel ouvre une fiche")
d1 = demandes_de(a1)[0]
with db.proprio() as c:
    r = correspondants.classer(c, hid, ch, "chambres")
    cat = c.execute("select categorie from appels where id = %s", (a1,)).fetchone()["categorie"]
    etat = c.execute("select etat from v_demandes_etat where demande_id = %s", (d1,)).fetchone()["etat"]
ok(r == {"appels": 1, "fiches_closes": 1}, f"classé « chambres » : 1 appel marqué, 1 fiche close ({r})")
ok(cat == "chambres", "l'appel porte la catégorie")
ok(etat == "close_sans_suite", f"la fiche est close comme « pas une demande » ({etat})")

# ------------------------------------------------------------------ 2. nouvel appel des chambres : jamais de fiche
with db.proprio() as c:
    a2 = appel(c, J + timedelta(hours=2), ch)
    c.execute("""update appels a set categorie = k.categorie from correspondants k
                  where a.id = %s and k.hotel_id = a.hotel_id and k.empreinte = a.origine_empreinte
                    and k.categorie <> 'client'""", (a2,))          # comme collecte.enregistrer_appel
    extraction(c, a2, DEMANDE)
ok(integrer(a2) == [] and demandes_de(a2) == [], "appel des chambres : aucune fiche")
with db.proprio() as c:
    L = suivi.liste(c, hid, J + timedelta(hours=3))
ok(not any(x["id"] == d1 for x in L["a_traiter"]), "la fiche close n'est plus dans « À traiter »")

# ------------------------------------------------------------------ 3. relais : une fiche, mais rattachée à personne
rel = securite.empreinte_numero("0499000002")
with db.proprio() as c:
    correspondants.classer(c, hid, rel, "relais")
    a3 = appel(c, J, rel)
    c.execute("update appels set categorie = 'relais' where id = %s", (a3,))
    extraction(c, a3, DEMANDE)
integrer(a3)
with db.proprio() as c:
    d3 = c.execute("select contact_empreinte from demandes where appel_origine_id = %s", (a3,)).fetchone()
ok(d3 and d3["contact_empreinte"] is None, "relais : fiche ouverte sans client rattaché")

# ------------------------------------------------------------------ 3 bis. relais : la ligne d'arrivée trie les appels
ia_ = securite.empreinte_numero("0185491212")
with db.proprio() as c:
    correspondants.classer(c, hid, ia_, "relais")
    def appel_relais(quand, did):
        a = appel(c, quand, ia_)
        c.execute("update appels set did = %s where id = %s", (did, a))
        c.execute(f"""update appels a set categorie = {correspondants.CATEGORIE_APPEL} from correspondants k
                       where a.id = %s and k.hotel_id = a.hotel_id and k.empreinte = a.origine_empreinte""", (a,))
        extraction(c, a, DEMANDE)
        return a
    sur_place = appel_relais(J, "0185490098")          # file IA Chambre
    exterieur = appel_relais(J, "+33185490095")        # file IA Réception
integrer(sur_place), integrer(exterieur)
ok(len(demandes_de(sur_place)) == 1 and len(demandes_de(exterieur)) == 1, "relais sans ligne réglée : deux fiches")
with db.proprio() as c:
    L = correspondants.lignes_appelees(c, hid, ia_, J + timedelta(days=1))
    r = correspondants.regler_lignes(c, hid, ia_, ["01 85 49 00 98"])
    cats = {x["id"]: x["categorie"] for x in c.execute("select id, categorie from appels where id = any(%s)",
                                                         ([sur_place, exterieur],))}
    etats = {x["appel_origine_id"]: x["etat"] for x in c.execute(
        "select d.appel_origine_id, v.etat from demandes d left join v_demandes_etat v on v.demande_id = d.id "
        "where d.appel_origine_id = any(%s)", ([sur_place, exterieur],))}
ok(sorted(x["suffixe"] for x in L) == ["185490095", "185490098"], "les deux lignes appelées par le relais sont listées")
ok(cats == {sur_place: "chambres", exterieur: "relais"}, f"arrivé par la file IA Chambre : appel des chambres ({cats})")
ok(r["fiches_closes"] == 1 and etats[sur_place] == "close_sans_suite" and etats[exterieur] != "close_sans_suite",
   "sa fiche est close, celle du client extérieur reste ouverte")
with db.proprio() as c:
    nouveau = appel_relais(J + timedelta(hours=1), "0185490098")
ok(integrer(nouveau) == [], "nouvel appel par la file IA Chambre : aucune fiche")

# ------------------------------------------------------------------ 4. un appel, un séjour, deux besoins : une fiche
cl = securite.empreinte_numero("0611000201")
with db.proprio() as c:
    a4 = appel(c, J, cl)
    extraction(c, a4, {"objet": "information", "prestation": "spa", "date_arrivee": date(2027, 12, 20),
                       "sejour_reserve": "non", "a_vendre": "spa",
                       "actions": [{"qui": "hotel", "quoi": "envoyer_information", "canal": "email"}]}, rang=1)
    extraction(c, a4, {**DEMANDE, "sejour_reserve": "non", "a_vendre": "hebergement"}, rang=2)
integrer(a4)
ds = demandes_de(a4)
with db.proprio() as c:
    d4 = c.execute("select a_vendre, (select count(*) from actions where demande_id = d.id) n from demandes d "
                   "where id = %s", (ds[0],)).fetchone() if ds else None
ok(len(ds) == 1, f"même appel, même séjour : une seule fiche ({len(ds)})")
ok(d4 and d4["a_vendre"] == "hebergement", "la fiche porte la vente la plus importante : l'hébergement")
ok(d4 and d4["n"] >= 2, "elle reçoit les actions des deux besoins")
cl2 = securite.empreinte_numero("0611000202")
with db.proprio() as c:
    a5 = appel(c, J, cl2)
    extraction(c, a5, {**DEMANDE, "a_vendre": "hebergement"}, rang=1)
    extraction(c, a5, {**DEMANDE, "prestation": "seminaire", "a_vendre": "seminaire", "participants": 20}, rang=2)
integrer(a5)
ok(len(demandes_de(a5)) == 2, "un séminaire reste une fiche à part")

# ------------------------------------------------------------------ 5. numéro de chambre : appels des chambres, 30 jours
s = {"langue": "fr", "langues": ["fr"], "resume": "Demande de serviettes.", "issue": "renseigne", "chambre": "153", "sujets": []}
with db.proprio() as c:
    audio.enregistrer(c, {"appel_id": a2, "hotel_id": hid}, s)
    audio.enregistrer(c, {"appel_id": a4, "hotel_id": hid}, s)
    y2 = c.execute("select chambre, chambre_expire_le from syntheses where appel_id = %s", (a2,)).fetchone()
    y4 = c.execute("select chambre from syntheses where appel_id = %s", (a4,)).fetchone()
ok(y2["chambre"] == "153" and y2["chambre_expire_le"] is not None, "appel des chambres : numéro de chambre gardé")
ok(y4["chambre"] is None, "appel d'un client extérieur : jamais de numéro de chambre")
with db.proprio() as c:
    c.execute("update syntheses set chambre_expire_le = now() - interval '1 minute' where appel_id = %s", (a2,))
audio.purger()
with db.proprio() as c:
    y2 = c.execute("select chambre from syntheses where appel_id = %s", (a2,)).fetchone()
ok(y2["chambre"] is None, "après 30 jours : numéro de chambre effacé")
ok("chambre [masqué]" in ia.anonymiser("Le client de la chambre 258 demande un taxi."),
   "le numéro de chambre est masqué dans le texte envoyé à l'IA")

# ------------------------------------------------------------------ 6. repérage des numéros suspects
r = {"lignes": 8, "n": 657, "jours": 40, "entrants": 650, "sortants": 7, "nuit": 300}
ok(len(correspondants.suspicions(r)) >= 3, f"#b413 type : signalé ({correspondants.suspicions(r)})")
ok(correspondants.suspicions({"lignes": 1, "n": 45, "jours": 6, "entrants": 40, "sortants": 5, "nuit": 2}) == [],
   "un client fidèle : pas signalé")
with db.proprio() as c:
    try:
        correspondants.classer(c, hid, cl, "inconnu")
        refuse = False
    except ValueError:
        refuse = True
ok(refuse, "catégorie inconnue : refusée")

db.fermer()
print("Tous les tests des numéros fréquents passent.")
