"""Collecte complète du standard : files, groupes, menus vocaux, routes entrantes, poste exclu, rapports Yeastar des
files et du menu vocal, événements, vacances scolaires, bilan détaillé et période écrite en toutes lettres.
Base de test : PostgreSQL local sur le port 5499, sur une base neuve (schéma 0001 à 0021)."""
import json, os, sys
from datetime import date, datetime, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import httpx
import emails
mails = []
emails.envoyer = lambda to, sujet, texte, bouton=None, pieces=None: mails.append((to, sujet, texte))
import bilan, calendrier, collecte, comptes_rendus, db, historique, periodes_texte, rapports_yeastar, securite, structure, yeastar

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

# ------------------------------------------------------------------ 1. fonctions pures
A = date(2026, 12, 6)
p = periodes_texte.extraire("Bilan des appels du 1er juillet au 5décemebnre, par service", A)
ok(p and p["debut"] == datetime(2026, 7, 1) and p["fin"] == datetime(2026, 12, 6), "période écrite : « du 1er juillet au 5 décembre » (faute tolérée)")
p = periodes_texte.extraire("du 1er janvier au 6 décembre 2025 et sur la même période en 2026", A)
ok(p and p["debut"] == datetime(2026, 1, 1) and p["fin"] == datetime(2026, 12, 7), "deux années citées : la plus récente, l'autre en comparaison")
ok(periodes_texte.extraire("du 15 novembre au 10 janvier", A)["debut"] == datetime(2025, 11, 15), "période à cheval sur deux années")
ok(periodes_texte.extraire("entre le 01/07 et le 05/12/2026", A)["fin"] == datetime(2026, 12, 6), "dates en chiffres")
ok(periodes_texte.extraire("depuis le 1er septembre", A)["debut"] == datetime(2026, 9, 1), "« depuis le … »")
ok(periodes_texte.extraire("Quels créneaux manquent de personnel ?", A) is None, "pas de période écrite : rien n'est inventé")
ok(periodes_texte.extraire("du 1er janvier 2025 au 6 décembre 2026", A) is None, "période trop longue refusée (plus de 400 jours)")

ok(structure.correspond("_0493X.", "0493000010") and structure.correspond("0493000010", "+33493000010")
   and not structure.correspond("_0494X.", "0493000010") and structure.correspond("100-199", "150"), "motifs des routes entrantes")
ok(calendrier._jour("2025-10-17T22:00:00+00:00", True) == date(2025, 10, 18)
   and calendrier._jour("2025-11-02T23:00:00+00:00", False) == date(2025, 11, 3), "dates du calendrier scolaire (heure de Paris)")
ok(bilan.heure_etape("12/06/2026 10:15:30", datetime(2026, 12, 6, 10, 15)) == datetime(2026, 12, 6, 10, 15, 30),
   "heure d'une étape : jour et mois lus dans le bon ordre")

BRUT = {"postes": [{"id": 11, "numero": "1001", "nom": "Réception 1"}, {"id": 12, "numero": "1002", "nom": "Réception 2"},
                   {"id": 16, "numero": "1006", "nom": "Test"}, {"id": 21, "numero": "2001", "nom": "Résa Julie"},
                   {"id": 22, "numero": "2002", "nom": "Résa Marc"}],
        "files": [{"id": 1, "number": "6400", "name": "File Résa", "static_agent_list": [{"text": "2001", "text2": "Résa Julie", "value": "21"}],
                   "dynamic_agent_list": [{"text": "Résa Marc", "value": "22"}]}],
        "groupes": [{"id": 3, "number": "6300", "name": "Accueil", "member_list": [{"text": "1001"}, {"text": "1002"}]}],
        "menus": [{"id": 5, "number": "6200", "name": "Menu principal", "press1_dest": "ring_group", "press1_dest_value": "3",
                   "press2_dest": "queue", "press2_dest_value": "6400-File Résa", "press9_dest": "ivr", "press9_dest_value": "5"}],
        "routes": [{"id": 7, "name": "Principal", "did_pattern_list": [{"did_pattern": "0493000010"}], "def_dest": "ivr",
                    "def_dest_value": "6200-Menu principal"},
                   {"id": 8, "name": "Résa directe", "did_pattern_list": [{"did_pattern": "_049300002X"}], "def_dest": "queue",
                    "def_dest_value": "1", "enb_time_condition": 1, "business_hours_destination": "queue",
                    "business_hours_destination_value": "6400", "outside_business_hours_destination": "ext_vm",
                    "outside_business_hours_destination_value": "2001-Résa Julie"}]}
cfg = structure.interpreter(BRUT)
o = {x["numero"]: x for x in cfg["objets"]}
ok(o["6400"]["genre"] == "file" and o["6400"]["membres"] == ["2001", "2002"], "file d'attente : membres lus (numéro ou identifiant)")
ok(o["6300"]["genre"] == "groupe" and o["6300"]["membres"] == ["1001", "1002"], "groupe d'appel : membres lus")
ok(o["6200"]["touches"]["1"]["libelle"] == "Groupe d'appel 6300" and o["6200"]["touches"]["2"]["libelle"] == "File d'attente 6400"
   and o["6200"]["touches"]["9"]["numero"] == "6200", "menu vocal : touches traduites en destinations")
ok(o["6200"]["numeros_entrants"] == ["0493000010"] and o["6400"]["numeros_entrants"] == ["_049300002X"]
   and o["2001"]["numeros_entrants"] == ["_049300002X"], "numéros entrants : principal → menu, résa → file (et messagerie hors horaires)")
ok(structure.route_du_numero(cfg["routes"], "0493000025")["destination"]["libelle"] == "File d'attente 6400", "numéro → destination")

# ------------------------------------------------------------------ 2. organisation de test et faux standard
maintenant = datetime.now().replace(microsecond=0, second=0) - timedelta(hours=1)
U = lambda m: (maintenant - timedelta(minutes=m)).strftime("%Y%m%d%H%M%S") + ".1"
T = lambda d: d.strftime("%d/%m/%Y %H:%M:%S")
debut = lambda u: datetime.strptime(u[:14], "%Y%m%d%H%M%S")
CLIENT = "0611111111"
APPELS = {
    # réception décroche puis transfère vers la file des réservations, décroché par 2001
    U(50): ("0493000010", [("1001", "ANSWERED", 8, 40, 0), ("6400", "ANSWERED", 25, 120, 60)]),
    # appel direct aux réservations
    U(40): ("0493000021", [("6400", "ANSWERED", 15, 90, 0)]),
    # abandon à la réception, puis le même client rappelle
    U(30): ("0493000010", [("1001", "ABANDONED", 45, 0, 0)]),
    U(20): ("0493000010", [("1002", "ANSWERED", 5, 60, 0)]),
    # poste de test seul : ignoré
    U(10): ("0493000010", [("1006", "ANSWERED", 3, 30, 0)]),
}
RAPPORTS = []

class FauxClient:
    hote, client_id = "test.yeastarcloud.com", "id"
    def fermer(self, revoquer=False): pass
    def postes_details(self): return BRUT["postes"]
    def postes(self): return [{"numero": x["numero"], "nom": x["nom"]} for x in BRUT["postes"]]
    def files(self): return BRUT["files"]
    def groupes(self): return BRUT["groupes"]
    def menus(self): return BRUT["menus"]
    def routes(self): return BRUT["routes"]
    def numeros(self): return ["0493000010", "0493000021"]
    def rapport(self, type_, jour, fmt=None, **params):
        RAPPORTS.append((type_, jour, params))
        if fmt is None and len(RAPPORTS) == 1:
            pass
        if type_ == "queueperformance" and jour == maintenant.date():
            u1, u2 = U(50), U(40)
            return [{"id": 1, "time": (debut(u1) + timedelta(seconds=50)).strftime("%Y/%m/%d %H:%M:%S"), "call_from": f"Client<{CLIENT}>",
                     "queue_num": "6400", "agent_num": "2001", "status": "ANSWERED", "ring_duration": 25, "talk_duration": 120},
                    {"id": 2, "time": debut(u2).strftime("%Y/%m/%d %H:%M:%S"), "call_from": "0622222222", "queue_num": "6400",
                     "agent_num": "2001", "status": "ANSWERED", "ring_duration": 15, "talk_duration": 90},
                    {"id": 3, "time": debut(u2).strftime("%Y/%m/%d %H:%M:%S"), "call_from": "0633333333", "queue_num": "6400",
                     "status": "ABANDONED", "ring_duration": 70}], "%Y/%m/%d"
        if type_ == "ivr" and jour == maintenant.date():
            return [{"id": 9, "time": debut(U(50)).strftime("%Y/%m/%d %H:%M:%S"), "call_from": CLIENT, "press": "2",
                     "destination": "File Résa", "ivr_num": "6200", "opr_duration": 6}], "%Y/%m/%d"
        return [], "%Y/%m/%d"
    def requete(self, chemin, **p):
        if "cdr/list" in chemin:
            if p.get("page", 1) > 1:
                return {"data": []}
            return {"data": [{"uid": u, "call_from_number": "0699999999" if u == U(40) else CLIENT, "call_to_number": legs[0][0],
                              "call_type": "Inbound", "dids": [{"number": did}], "call_duration": sum(x[2] + x[3] for x in legs),
                              "routing_duration": legs[-1][2] + (6 if u == U(50) else 0) if legs[-1][1] == "ANSWERED" else None,
                              "last_status": legs[-1][1], "ivr_duration": 6}
                             for u, (did, legs) in sorted(APPELS.items(), reverse=True)]}
        if "cdr/detail" in chemin:
            did, legs = APPELS[p["uid"]]
            d0, t, tl = debut(p["uid"]), 0, []
            for k, (vers, statut, ring, talk, attente) in enumerate(legs, start=1):
                tl.append({"leg": k, "time": T(d0 + timedelta(seconds=t)), "call_from_number": CLIENT, "call_to": f"X<{vers}>",
                           "status": statut, "ring_duration": ring, "talk_duration": talk, "hold_duration": attente,
                           "event_list": [{"event_name": "Transfert", "event_type": "transfer", "event_time": t,
                                           "event_content": f"vers {vers} depuis +33 6 11 11 11 11"}] if k > 1 else []})
                t += ring + (talk if k < len(legs) else 0)
            return {"data": {"basic": {"ivr_duration": 6, "disconnected_by": "External"}, "timeline": tl}}
        raise AssertionError(chemin)

collecte.client = lambda cx: FauxClient()
db.ouvrir()

with db.proprio() as c:
    uid_ = c.execute("insert into utilisateurs (email, nom, email_verifie_le) values ('dir@hotel.test', 'Dir', now()) returning id").fetchone()["id"]
    hid = str(c.execute("insert into hotels (nom, cree_par) values ('Hôtel Bilan', %s) returning id", (uid_,)).fetchone()["id"])
    c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, '{administration,consultation,integration}')", (hid, uid_))
    cx = c.execute("insert into pbx_connexions (hotel_id, hote, client_id, secret_chiffre, connecte_le, frontiere) "
                   "values (%s, 'test.yeastarcloud.com', 'id', %s, now(), null) returning *", (hid, securite.chiffrer("x"))).fetchone()
    import telephones as tel
    for num, nom, service in (("1001", "Réception 1", "Réception"), ("1002", "Réception 2", "Réception"),
                              ("1006", "Test", "Test"), ("2001", "Résa Julie", "Réservations"), ("2002", "Résa Marc", "Réservations")):
        c.execute("insert into postes (connexion_id, hotel_id, numero, nom_yeastar, service_id, exclu) values (%s, %s, %s, %s, %s, %s)",
                  (cx["id"], hid, num, nom, tel.service_pour(c, hid, service), num == "1006"))

# ------------------------------------------------------------------ 3. organisation du standard
with db.proprio() as c:      # numéro court ajouté à tort par une ancienne collecte (code, numéro abrégé)
    c.execute("insert into postes (connexion_id, hotel_id, numero, detecte_le) values (%s, %s, '34', now())", (cx["id"], hid))
    ok(collecte._poste(c, cx, hid, "42", None) == (None, None, None), "standard pas encore lu : aucun numéro inconnu ajouté")
r = structure.synchroniser(db.proprio, cx, FauxClient())
with db.proprio() as c:
    ok(r["retires"] == 1 and not c.execute("select 1 from postes where numero = '34'").fetchone(),
       "numéro absent du standard : retiré des téléphones")
    ok(collecte._poste(c, cx, hid, "44", None) == (None, None, None), "numéro absent du standard : jamais ajouté")
    c.execute("delete from postes where numero = '2002' and hotel_id = %s", (hid,))
    ok(collecte._poste(c, cx, hid, "2002", "Résa Marc")[0] is not None, "nouveau poste du standard : ajouté")
    c.execute("update postes set yeastar_id = 22 where numero = '2002' and hotel_id = %s", (hid,))
with db.proprio() as c:
    P = {x["numero"]: x for x in c.execute("select p.*, s.nom service from postes p left join services s on s.id = p.service_id "
                                            "where p.hotel_id = %s", (hid,))}
    routes = c.execute("select * from routes_entrantes where connexion_id = %s order by yeastar_id", (cx["id"],)).fetchall()
ok(r["ajoutes"] == 3 and P["6400"]["genre"] == "file" and P["6300"]["genre"] == "groupe" and P["6200"]["genre"] == "menu",
   "standard propre : file, groupe et menu suivis tout seuls")
ok(P["6400"]["service"] == "Réservations" and P["6300"]["service"] == "Réception", "file et groupe rattachés au service de leurs membres")
ok(P["6200"]["service"] == "Menu principal", "menu vocal : garde son nom (pas de membres)")
ok(P["2001"]["numeros_entrants"] == ["_049300002X"] and len(routes) == 2 and routes[1]["destination"]["numero"] == "6400",
   "routes entrantes enregistrées, numéros associés aux téléphones")
with db.proprio() as c:
    sid = tel.service_pour(c, hid, "Accueil groupé")
    c.execute("update postes set service_id = %s where numero = '6300' and hotel_id = %s", (sid, hid))
    structure.rattacher_services(c, hid)
    ok(c.execute("select s.nom from postes p join services s on s.id = p.service_id where p.numero = '6300' and p.hotel_id = %s",
                 (hid,)).fetchone()["nom"] == "Accueil groupé", "nom choisi par l'organisation : jamais écrasé")

# ------------------------------------------------------------------ 4. collecte : poste exclu, événements, menu vocal
res = collecte.collecter(cx)
with db.proprio() as c:
    appels = {a["uid"]: a for a in c.execute("select * from appels where hotel_id = %s", (hid,))}
    ev = c.execute("select v.* from evenements v join etapes e on e.id = v.etape_id join appels a on a.id = e.appel_id "
                   "where a.uid = %s", (U(50),)).fetchall()
ok(res["nouveaux"] == 4 and U(10) not in appels and res["ignores"] == 1, "appel du seul poste de test ignoré, les autres importés")
ok(appels[U(50)]["menu_s"] == 6 and appels[U(50)]["raccroche_par"] == "External", "temps dans le menu vocal et qui a raccroché")
ok(len(ev) == 1 and ev[0]["type"] == "transfer" and "externe" in ev[0]["contenu"] and "11 11" not in ev[0]["contenu"],
   "événement de transfert gardé, sans le numéro du client")

# Poste exclu après coup : ses appels déjà importés sont retirés
import main
with db.proprio() as c:
    c.execute("update postes set exclu = true where numero = '1002' and hotel_id = %s", (hid,))
    n = main.purger_exclus(c, hid)
    c.execute("update postes set exclu = false where numero = '1002' and hotel_id = %s", (hid,))
ok(n == 1, "exclure un poste retire ses appels déjà importés (et seulement les siens)")
with db.proprio() as c:
    c.execute("update pbx_connexions set frontiere = null where id = %s", (cx["id"],))
    c.execute("delete from collectes")
cx = dict(cx, frontiere=None)
collecte.collecter(cx)

# ------------------------------------------------------------------ 5. rapports des files et du menu vocal
r = rapports_yeastar.passage(pause_s=0)
with db.proprio() as c:
    pf = c.execute("select * from passages_files where hotel_id = %s order by cle", (hid,)).fetchall()
    cm = c.execute("select * from choix_menus where hotel_id = %s", (hid,)).fetchall()
    jours = c.execute("select * from rapports_jours where connexion_id = %s", (cx["id"],)).fetchall()
    cxr = c.execute("select rapports_format, rapports_erreur from pbx_connexions where id = %s", (cx["id"],)).fetchone()
ok(len(pf) == 3 and pf[0]["appel_id"] == appels[U(50)]["id"] and pf[2]["statut"] == "abandoned" and pf[2]["attente_s"] == 70,
   "rapport des files : passages enregistrés et reliés à l'appel du journal")
ok(len(cm) == 1 and cm[0]["touche"] == "2" and cm[0]["appel_id"] == appels[U(50)]["id"], "rapport du menu vocal : touche pressée reliée à l'appel")
ok(all(x["genre"] in ("file", "menu") for x in jours) and cxr["rapports_format"] == "%Y/%m/%d" and not cxr["rapports_erreur"],
   "jours de rapport notés (seulement files et menus)")
avant = len(RAPPORTS)
rapports_yeastar.passage(pause_s=0)
ok(len(RAPPORTS) == avant, "jours déjà lus : pas relus au passage suivant")

# ------------------------------------------------------------------ 6. vacances scolaires (sources publiques simulées)
annee = maintenant.year
VAC = [{"description": "Vacances de Test", "population": "-", "zones": "Zone A", "annee_scolaire": f"{annee}-{annee + 1}",
        "start_date": (maintenant - timedelta(days=3)).strftime("%Y-%m-%dT22:00:00+00:00"),
        "end_date": (maintenant + timedelta(days=5)).strftime("%Y-%m-%dT23:00:00+00:00")},
       {"description": "Vacances de la Toussaint", "population": "-", "zones": "Zone A", "annee_scolaire": "2025-2026",
        "start_date": "2025-10-17T22:00:00+00:00", "end_date": "2025-11-02T23:00:00+00:00"},
       {"description": "Vacances de la Toussaint", "population": "élèves", "zones": "Zone C", "annee_scolaire": "2025-2026",
        "start_date": "2025-10-18T22:00:00+00:00", "end_date": "2025-11-03T23:00:00+00:00"},
       {"description": "Vacances de la Toussaint", "population": "-", "zones": "Zone B", "annee_scolaire": "2026-2027",
        "start_date": "2026-10-16T22:00:00+00:00", "end_date": "2026-11-01T23:00:00+00:00"},
       {"description": "Vacances de Test", "population": "Enseignants", "zones": "Zone B", "annee_scolaire": f"{annee}-{annee + 1}",
        "start_date": "2026-01-01T00:00:00+00:00", "end_date": "2026-01-10T00:00:00+00:00"}]
def publique(req):
    if "calendrier-scolaire" in str(req.url):
        return httpx.Response(200, json=VAC)
    return httpx.Response(200, json={f"{annee}-01-01": "1er janvier"})
calendrier._transport = httpx.MockTransport(publique)
r = calendrier.mettre_a_jour()
with db.proprio() as c:
    ok(r["vacances"] == 4 and r["feries"] == 1 and calendrier.disponible(c), "calendrier chargé (enseignants seuls ignorés)")
    p = calendrier.periode_de_la_demande(c, "Comment se passent les appels pendant les vacances de la Toussaint ?", date(2026, 12, 6))
    ok(p and p["debut"] == datetime(2026, 10, 17) and p["fin"] == datetime(2026, 11, 2), "« vacances de la Toussaint » : les dernières, toutes zones")
    p = calendrier.periode_de_la_demande(c, "les vacances de la Toussaint 2025", date(2026, 12, 6))
    ok(p and p["debut"] == datetime(2025, 10, 18) and p["fin"] == datetime(2025, 11, 4), "« Toussaint 2025 » : zones A et C réunies")
    p = calendrier.periode_de_la_demande(c, "vacances de la Toussaint 2025 en zone A", date(2026, 12, 6))
    ok(p and p["fin"] == datetime(2025, 11, 3) and "zone a" in p["libelle"], "« zone A » : seulement cette zone")
    ok(calendrier.periode_de_la_demande(c, "du 1er juillet au 5 décembre", date(2026, 12, 6))["debut"] == datetime(2026, 7, 1),
       "sans vacances nommées : les dates écrites")
    ok(len(calendrier.jours_de_vacances(c, "A", maintenant.date() - timedelta(days=10), maintenant.date() + timedelta(days=1))) >= 3
       and calendrier.jours_de_vacances(c, "B", date(2026, 1, 1), date(2026, 2, 1)) == {}, "jours de vacances par zone")

# ------------------------------------------------------------------ 7. bilan détaillé dans un compte rendu
with db.proprio() as c:
    d0 = datetime.combine(maintenant.date() - timedelta(days=13), datetime.min.time())
    sans = comptes_rendus.construire(c, hid, d0, d0 + timedelta(days=14), "deux semaines")
    cr = comptes_rendus.construire(c, hid, d0, d0 + timedelta(days=14), "deux semaines",
                                   demande="Compare les appels par jour pendant et hors vacances en zone A")
ok("vacances_scolaires" not in sans["bilan"], "vacances : rien tant que la demande n'en parle pas")
b = cr["bilan"]
json.dumps(cr)
vol = {v["service"]: v for v in b["volumes_par_service"]}
ok(vol["Réception"]["appels"] == 3 and vol["Réception"]["perdus"] == 1 and vol["Réception"]["attente_moy_avant_abandon_s"] == 45,
   "volumes par service : appels, perdus, attente avant abandon")
tr = b["transferts_detail"][0]
ok(tr["de"] == "Réception" and tr["vers"] == "Réservations" and tr["aboutis_pct"] == 100 and tr["attente_apres_transfert_moy_s"] == 25,
   "transferts : part aboutie et attente après transfert")
ok(tr["temps_total_depuis_debut_appel_moy_s"] == 8 + 40 + 25 and tr["attente_appel_direct_moy_s"] == 15,
   "transferts : temps total depuis le début de l'appel, comparé à l'appel direct")
f = b["files_et_menu_vocal"]
ok(f["files"][0]["abandons"] == 1 and f["files"][0]["attente_avant_abandon_moy_s"] == 70
   and f["menus"][0]["choix"][0]["destination"] == "File d'attente 6400", "files et menu vocal dans le bilan")
v = b["vacances_scolaires"]
ok(v["zone"] == "Zone A" and v["pendant_vacances"]["jours"] >= 3 and v["hors_vacances"]["jours"] >= 1 and v["periodes"][0]["vacances"] == "Vacances de Test",
   "vacances : appels par jour pendant et hors vacances")
ok(b["meme_periode_annee_precedente"]["disponible"] is False and "24 mois" in b["meme_periode_annee_precedente"]["manque"],
   "année précédente absente : le bilan dit quoi faire")
import analyste
ok(analyste.donnees_pour_ia(cr, [])["bilan_detaille"] is b, "le bilan détaillé est transmis à l'analyste")

# ------------------------------------------------------------------ 8. historique : 24 mois et e-mail de fin
ok(730 in historique.CHOIX, "historique : 24 mois proposés")
with db.proprio() as c:
    i = historique.demander(c, hid, cx["id"], 730, uid_)
historique.avancer(30)
with db.proprio() as c:
    fini = c.execute("select * from imports_historique where id = %s", (i,)).fetchone()
ok(fini["termine_le"] is not None and fini["jours"] == 730, "import sur 24 mois accepté et terminé")
ok(any(m[0] == "dir@hotel.test" and "récupéré" in m[1] for m in mails), "e-mail envoyé quand l'import est terminé")

# ------------------------------------------------------------------ 9. pages
from fastapi.testclient import TestClient
with db.proprio() as c:
    c.execute("update utilisateurs set mot_de_passe_hash = %s where id = %s", (securite.hacher_mot_de_passe("motdepasse1"), uid_))
with TestClient(main.app) as app:
    r = app.post("/connexion", data={"email": "dir@hotel.test", "mot_de_passe": "motdepasse1"}, follow_redirects=False)
    ok(r.status_code == 303, "connexion")
    r = app.get(f"/h/{hid}/telephones")
    ok(r.status_code == 200 and "File d&#39;attente" in r.text and "Ne pas importer" in r.text and "_049300002X" in r.text
       and "Touches : 1 → Groupe d&#39;appel 6300" in r.text, "page Téléphones : types, numéros qui arrivent, touches, exclusion")
    with db.proprio() as c:
        ids = {x["numero"]: x["id"] for x in c.execute("select id, numero from postes where hotel_id = %s", (hid,))}
        avant = c.execute("select count(*) n from appels a join etapes e on e.appel_id = a.id join postes p on p.id = e.poste_id "
                          "where a.hotel_id = %s and p.numero = '1002'", (hid,)).fetchone()["n"]
    app.post(f"/h/{hid}/telephones", data={"exclusions": "1", f"exclu_{ids['1002']}": "1", f"nom_{ids['1002']}": "Réception"})
    with db.proprio() as c:
        x = c.execute("select exclu from postes where id = %s", (ids["1002"],)).fetchone()["exclu"]
        apres = c.execute("select count(*) n from appels a join etapes e on e.appel_id = a.id join postes p on p.id = e.poste_id "
                          "where a.hotel_id = %s and p.numero = '1002'", (hid,)).fetchone()["n"]
        x6 = c.execute("select exclu from postes where id = %s", (ids["1006"],)).fetchone()["exclu"]
    ok(x and avant == 1 and apres == 0 and not x6, "« Ne pas importer » depuis Téléphones : enregistré, appels retirés, les autres cases suivent le formulaire")
    r = app.get(f"/h/{hid}/integration?etape=4&cx={cx['id']}")
    ok(r.status_code == 200 and "Menu vocal" in r.text and 'name="exclu_1002" value="1" aria-label="Ne pas importer 1002" checked' in r.text
       and 'name="genre_6400" value="file"' in r.text, "intégration : files, menus et case « Ne pas importer » cochée")
    r = app.get(f"/h/{hid}/reglages")
    ok(r.status_code == 200 and "Vacances scolaires" not in r.text, "réglages : aucun paramètre de vacances à remplir")
    r = app.get(f"/h/{hid}/standard")
    ok("Files d'attente et menu vocal" in r.text, "page Intégrations : état des rapports des files et du menu vocal")
    app.post(f"/h/{hid}/analyses", data={"q": "Fais le bilan des appels du 1er juillet au 5 décembre par service", "periode": "7j"})
    with db.proprio() as c:
        d = c.execute("select debut, fin from documents where hotel_id = %s order by id desc limit 1", (hid,)).fetchone()
    aj = comptes_rendus.maintenant_local("Europe/Paris").date()
    attendu = periodes_texte.extraire("du 1er juillet au 5 décembre", aj)
    ok(d and d["debut"].replace(tzinfo=None) == attendu["debut"] and d["fin"].replace(tzinfo=None) == attendu["fin"],
       "nouvelle analyse : la période écrite dans la question remplace le raccourci")
    app.post(f"/h/{hid}/analyses", data={"q": "Comment se passent les appels pendant les vacances de la Toussaint ?", "periode": "7j"})
    with db.proprio() as c:
        d = c.execute("select debut, fin, contenu from documents where hotel_id = %s order by id desc limit 1", (hid,)).fetchone()
    ok(d["debut"].replace(tzinfo=None) == datetime(2026, 10, 17) and "vacances_scolaires" in d["contenu"]["bilan"],
       "nouvelle analyse : « pendant les vacances de la Toussaint » → les bonnes dates et les chiffres de vacances")
db.fermer()
print("Tous les tests sont passés.")
