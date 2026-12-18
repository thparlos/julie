"""Page « Demandes à suivre » et fiche (app/templates/demandes.html, en trois colonnes) : liste par état, fiche expliquée
(critères figés, historique, attribution), numéro seulement tant que la fiche est ouverte, réponses de l'équipe,
retour en deux champs, droits. Base de test : PostgreSQL local sur le port 5499, toutes les migrations."""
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
EMAILS = ("dem-consult@hotel.test", "dem-integ@hotel.test")
with db.proprio() as c:
    for e in EMAILS:
        c.execute("delete from utilisateurs where email = %s", (e,))
    c.execute("delete from hotels where nom in ('Hôtel Fiches', 'Hôtel Voisin')")
    u = {e: c.execute("insert into utilisateurs (email, nom, email_verifie_le) values (%s, %s, now()) returning id",
                      (e, e.split("@")[0])).fetchone()["id"] for e in EMAILS}
    hid = str(c.execute("insert into hotels (nom, numeros_mode) values ('Hôtel Fiches', 'rappel') returning id").fetchone()["id"])
    voisin = str(c.execute("insert into hotels (nom) values ('Hôtel Voisin') returning id").fetchone()["id"])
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


E = securite.empreinte_numero("0611000101")
SAMEDI = MAINTENANT.date() + timedelta(days=5)
with db.proprio() as c:
    A = appel(c, T0, E, etapes=((True, "Réception"), (False, "Réservation")), numero="+33611000101")
    xa = extraction(c, A, objet="nouvelle_reservation", prestation="hebergement", chambres=2, date_arrivee=SAMEDI)
    # Devis promis par e-mail pour hier : à vérifier (R3).
    B = appel(c, T0 - timedelta(days=3), securite.empreinte_numero("0611000102"), etapes=((True, "Réservation"),))
    extraction(c, B, objet="devis", prestation="seminaire", participants=40, conclusion="action_convenue",
               actions=[{"qui": "hotel", "quoi": "envoyer_devis", "canal": "email",
                         "echeance": MAINTENANT.date() - timedelta(days=2)}])
    # Une demande d'une autre organisation.
    V = appel(c, T0, E, h=voisin)
    extraction(c, V, h=voisin, objet="devis", conclusion="action_convenue", actions=[{"qui": "hotel", "quoi": "rappeler"}])
passage(T0 + timedelta(minutes=15))
passage(MAINTENANT, h=voisin)
dA, dB, dV = demande_de(A), demande_de(B), demande_de(V)
ok(etat(dA)["regle"] == "R1" and etat(dB)["regle"] == "R3", "données : R1 pour la demande interrompue, R3 pour le devis")


def client(email):
    t = TestClient(main.app)
    t.cookies.set(securite.COOKIE, securite.creer_session(u[email]))
    return t


with TestClient(main.app):
    cons, integ = client(EMAILS[0]), client(EMAILS[1])
    r = cons.get(f"/h/{hid}/demandes")
    ok(r.status_code == 200 and "Demandes à suivre" in r.text, "page « Demandes à suivre »")
    ok(f'href="/h/{hid}/demandes"' in r.text, "entrée dans le menu")
    t = r.text[r.text.index("<body"):]          # le titre de l'onglet porte la fiche ouverte par défaut
    ok(t.index('id="a-traiter"') < t.index("Réservation hébergement, 2 chambres") < t.index('id="a-verifier"')
       < t.index("Devis séminaire, 40 personnes"), "à traiter puis à vérifier, chaque demande dans son bloc")
    ok("Rappeler le client" in t and "Le devis promis par e-mail pour le" in t and "En retard" in t,
       "action suggérée, question posée, échéance dépassée signalée")
    ok("0611000101" not in t and "06 11 00 01 01" not in t, "aucun numéro dans la liste")
    r = integ.get(f"/h/{hid}/demandes", follow_redirects=False)
    ok(r.status_code in (302, 303, 307) and "/integration" in r.headers["location"], "rôle Intégration seul : pas d'accès")
    ok(cons.get(f"/h/{hid}/demandes/{dV}").status_code == 404, "demande d'une autre organisation : introuvable")

    # Fiche à 10 h 15 (R1)
    r = cons.get(f"/h/{hid}/demandes/{dA}")
    t = r.text
    ok(r.status_code == 200 and "Réservation hébergement, 2 chambres" in t and "Action proposée : rappeler le client." in t,
       "fiche : demande et action proposée")
    ok("Proposer un rappel lorsqu&#39;une demande de réservation explicite est interrompue" in t and "R1, version 1" in t,
       "fiche : phrase de la règle et sa version")
    ok("Réception décroche, puis transfert vers Réservation sans réponse (25 s), puis fin de l&#39;appel sans reprise" in t,
       "fiche : ce qui s'est passé")
    ok("Observé dans Yeastar" in t and "Extrait de la conversation" in t and "Vérifié par CallPlot" in t
       and "Une réservation en ligne reste possible." in t, "fiche : provenance et limite de chaque critère")
    ok("Voir le numéro" in t and "06 11 00 01 01" in t, "fiche ouverte : numéro à rappeler disponible")
    ok("Le client voudrait deux chambres pour samedi." in t, "fiche : ce que voulait le client (reformulation)")
    ok("Prochaine étape attendue" in t and "L&#39;hôtel appelle ce numéro" in t and "Ce numéro rappelle l&#39;hôtel" in t,
       "fiche : prochaine étape attendue des deux côtés")
    ok('class="frise"' in t and "Voir l'appel" in t and 'data-appel=' in t, "frise des appels, chacun ouvrable")
    ok("Clore la fiche" in t and "Réservé pendant le rappel" not in t, "boutons remplacés par les notes et « Clore la fiche »")
    r = cons.post(f"/h/{hid}/demandes/{dA}/note", data={"texte": "Cliente vue sur Booking."}, follow_redirects=False)
    ok(r.status_code in (302, 303) and "Cliente vue sur Booking." in cons.get(f"/h/{hid}/demandes/{dA}").text,
       "note libre enregistrée et affichée sur la fiche")
    ok(cons.post(f"/h/{hid}/demandes/{dV}/note", data={"texte": "x"}, follow_redirects=False).status_code == 404,
       "note sur la demande d'une autre organisation : refusée")

    # horaires d'ouverture par service, réglés sur la page Téléphones
    r = integ.get(f"/h/{hid}/telephones")
    ok(r.status_code == 200 and "Horaires d'ouverture des services" in r.text, "page Téléphones : horaires des services")
    with db.proprio() as c:
        sid = c.execute("select id from services where hotel_id = %s order by nom limit 1", (hid,)).fetchone()["id"]
    r = integ.post(f"/h/{hid}/horaires", data={f"horaires_{sid}": "lun-ven 9h-21h ; sam 9h-17h30"})
    ok("Horaires enregistrés." in r.text and "lun-ven 9h-21h ; sam 9h-17h30 ; dim fermé" in r.text,
       "horaires enregistrés et relus")
    r = integ.post(f"/h/{hid}/horaires", data={f"horaires_{sid}": "le matin"})
    ok("Aucune plage horaire" in r.text, "horaires illisibles : message clair, rien d'enregistré")
    ok(cons.post(f"/h/{hid}/horaires", data={f"horaires_{sid}": "lun 9h-10h"},
                 follow_redirects=False).status_code in (302, 303, 403), "rôle Consultation : ne peut pas régler les horaires")

    # numéros fréquents : les téléphones des chambres derrière une passerelle sont signalés, puis classés
    chambres = securite.empreinte_numero("0185491212")
    with db.proprio() as c:
        for i in range(45):
            c.execute("insert into appels (hotel_id, uid, debut, type, origine_empreinte, did) "
                      "values (%s, %s, %s, 'Inbound', %s, %s)",
                      (hid, f"ch{i}", MAINTENANT - timedelta(hours=7 * i + 1), chambres, f"01854902{70 + i % 4}"))
    r = cons.get(f"/h/{hid}/demandes")
    ok("1 numéro fréquent" in r.text and "Numéros fréquents" in r.text, "numéro suspect : bandeau sur les demandes")
    r = cons.get(f"/h/{hid}/numeros-frequents")
    ok(r.status_code == 200 and f"#{chambres[:4]}" in r.text and "Ne ressemble pas à un client" in r.text
       and "appelle 4 lignes" in r.text, "page Numéros fréquents : le numéro est signalé avec ses raisons")
    r = cons.post(f"/h/{hid}/numeros-frequents", data={"code": chambres[:4], "categorie": "chambres"})
    ok("45 appel(s) mis à jour" in r.text and "Téléphones des chambres" in r.text, "classé « Téléphones des chambres »")
    ok("numéro fréquent" not in cons.get(f"/h/{hid}/demandes").text, "classé : plus de bandeau")
    r = cons.post(f"/h/{hid}/numeros-frequents", data={"code": chambres[:4], "categorie": "relais"})
    ok("Par quelle ligne arrivent les clients déjà sur place" in r.text and "0185490270" in r.text,
       "relais : ses lignes d'arrivée sont proposées")
    r = cons.post(f"/h/{hid}/numeros-frequents/lignes", data={"code": chambres[:4], "ligne_185490270": "1"})
    with db.proprio() as c:
        n = c.execute("select count(*) filter (where categorie = 'chambres') ch, count(*) filter (where categorie = 'relais') re "
                      "from appels where origine_empreinte = %s", (chambres,)).fetchone()
    ok("1 ligne(s)" in r.text and n["ch"] > 0 and n["re"] > 0, f"ligne cochée : ses appels comptent comme les chambres ({n})")
    ok(cons.post(f"/h/{voisin}/numeros-frequents", data={"code": chambres[:4], "categorie": "chambres"},
                 follow_redirects=False).status_code in (302, 303, 403, 404), "autre organisation : refusé")
    r = cons.post(f"/h/{hid}/demandes/{dA}/repondre", data={"choix": "tentative"}, follow_redirects=False)
    with db.proprio() as c:
        ret = c.execute("select * from retours where demande_id = %s order by id desc limit 1", (dA,)).fetchone()
    ok(r.status_code in (302, 303) and ret["suite"] == "tentative" and etat(dA)["regle"] == "R1",
       "« Sans réponse » : la suite est notée, la fiche reste à traiter")
    with db.proprio() as c:
        c.execute("delete from retours where demande_id = %s", (dA,))
    t0 = cons.get(f"/h/{hid}/demandes").text
    ok("Voir le numéro" not in t0, "page de liste : la fiche ouverte par défaut n'affiche pas le numéro")

    # 11 h : le client rappelle et réserve.
    with db.proprio() as c:
        C = appel(c, T0 + timedelta(minutes=45), E)
        extraction(c, C, objet="nouvelle_reservation", prestation="hebergement", chambres=2, date_arrivee=SAMEDI,
                   lien="suite_de", lien_demande_id=xa, conclusion="commande_confirmee")
    passage(T0 + timedelta(minutes=45))
    r = cons.get(f"/h/{hid}/demandes/{dA}")
    t = r.text
    h1, h2 = suivi.heure(T0 + timedelta(minutes=15)), suivi.heure(T0 + timedelta(minutes=45))
    ok("Pourquoi CallPlot a proposé cette fiche" in t and "R1, version 1" in t
       and f"Aucune résolution rattachée à {h1}" in t, "après clôture : le tableau de la proposition reste celui d'alors")
    ok("Où en est la demande : close, réservée" in t and "C1, version 1" in t, "après clôture : pourquoi elle est close")
    ok(f"Réservation confirmée sans rappel de l&#39;hôtel : aucun appel sortant de l&#39;hôtel vers ce contact entre {h1} et {h2}." in t,
       "après clôture : pourquoi ce n'est pas une vente après rappel")
    ok(f"{h1} : rappel proposé (R1 v1)" in t and f"{h2} : demande résolue lors d&#39;un nouvel appel du client" in t,
       "historique de la demande")
    ok("06 11 00 01 01" not in t, "demande close : le numéro n'est plus affiché")
    r = cons.post(f"/h/{hid}/demandes/{dA}/retour", data={"pertinence": "oui", "suite": "reservee_par_le_client"},
                  follow_redirects=False)
    with db.proprio() as c:
        ret = c.execute("select r.*, d.regle from retours r join decisions d on d.id = r.decision_id "
                        "where r.demande_id = %s", (dA,)).fetchone()
    ok(r.status_code in (302, 303) and ret["regle"] == "R1" and ret["pertinence"] == "oui"
       and ret["suite"] == "reservee_par_le_client" and ret["utilisateur_id"] == u[EMAILS[0]],
       "retour : rattaché à la décision de 10 h 15, pas à la clôture")
    ok("Retour enregistré : pertinence « oui »" in cons.get(f"/h/{hid}/demandes/{dA}").text, "retour affiché sur la fiche")
    cons.post(f"/h/{hid}/demandes/{dA}/retour", data={"pertinence": "peut-etre", "correction": "nimporte"})
    with db.proprio() as c:
        der = c.execute("select * from retours where demande_id = %s order by id desc limit 1", (dA,)).fetchone()
    ok(der["pertinence"] is None and der["correction"] is None, "valeurs inconnues du retour : ignorées")

    # R3 : « Oui, envoyé ».
    t = cons.get(f"/h/{hid}/demandes/{dB}").text
    ok("Oui, envoyé" in t and "Pas encore" in t and "Sans objet" in t, "R3 : trois réponses en un clic")
    ok("Où en est cette demande" in t and "mini-parcours" in t and "Synthèse IA" in t, "fiche : la frise de la demande, ses cases et la source")
    ok('class="dem-liste"' in t and 'class="dem-centre"' in t and 'class="dem-contact"' in t,
       "écran en trois colonnes : liste, fiche, contact")
    ok("Fiche du client" in t and "dem-fil-client" in t and "lié à cette demande" in t, "fiche du client : ses appels, ceux de la demande repérés")
    with db.proprio() as c:
        act = c.execute("select id from actions where demande_id = %s", (dB,)).fetchone()["id"]
    r = cons.post(f"/h/{hid}/demandes/{dB}/repondre", data={"choix": "pas_encore", "action_id": act}, follow_redirects=False)
    ok(r.status_code in (302, 303) and etat(dB)["regle"] == "R8" and etat(dB)["etat"] == "a_traiter",
       "« Pas encore » : l'équipe confirme que l'envoi reste à faire, la fiche passe à traiter (R8)")
    with db.proprio() as c:
        p = c.execute("select priorite from decisions where demande_id = %s order by id desc limit 1", (dB,)).fetchone()
    ok(p["priorite"] in ("haute", "suivre"), f"priorité figée avec la décision ({p['priorite']})")
    cons.post(f"/h/{hid}/demandes/{dB}/repondre", data={"choix": "fait", "action_id": act})
    ok(etat(dB)["etat"] == "en_attente_client", "« Oui, envoyé » : en attente du client, état recalculé tout de suite")
    ok(cons.post(f"/h/{hid}/demandes/{dB}/repondre", data={"choix": "fait", "action_id": 999999}).status_code == 400,
       "action d'une autre demande : refusée")
    ok(cons.post(f"/h/{hid}/demandes/{dB}/repondre", data={"choix": "inventé"}).status_code == 400, "réponse inconnue : refusée")
    cons.post(f"/h/{hid}/demandes/{dB}/repondre", data={"choix": "reservee", "montant": "4 800,50"})
    with db.proprio() as c:
        mont = c.execute("select montant_confirme from demandes where id = %s", (dB,)).fetchone()["montant_confirme"]
    ok(etat(dB)["etat"] == "close_reservee" and etat(dB)["regle"] == "C2" and float(mont) == 4800.5,
       "issue déclarée : close réservée (C2) avec le montant")

    # R4 : deux demandes, une confirmation ambiguë.
    E3 = securite.empreinte_numero("0611000103")
    with db.proprio() as c:
        G1 = appel(c, T0 - timedelta(days=2), E3, etapes=((True, "Réservation"),), numero="+33611000103")
        extraction(c, G1, objet="devis", prestation="groupe", participants=20, conclusion="action_convenue",
                   actions=[{"qui": "client", "quoi": "autre"}])
        G2 = appel(c, T0 - timedelta(days=1), E3, etapes=((True, "Réservation"),), numero="+33611000103")
        extraction(c, G2, objet="devis", prestation="groupe", participants=12, conclusion="action_convenue",
                   actions=[{"qui": "client", "quoi": "autre"}])
        G3 = appel(c, T0, E3)
        extraction(c, G3, objet="nouvelle_reservation", lien="incertain", conclusion="commande_confirmee")
    passage(T0 + timedelta(minutes=5))
    d1, d2 = demande_de(G1), demande_de(G2)
    t = cons.get(f"/h/{hid}/demandes/{d1}").text
    ok(etat(d1)["regle"] == "R4" and "Oui, c'est cette demande" in t, "R4 : question de rattachement sur la fiche")
    cons.post(f"/h/{hid}/demandes/{d1}/repondre", data={"choix": "lien_oui", "appel_id": G3})
    cons.post(f"/h/{hid}/demandes/{d2}/repondre", data={"choix": "lien_non", "appel_id": G3})
    ok(etat(d1)["etat"] == "close_reservee" and etat(d2)["etat"] == "en_attente_client",
       "l'équipe tranche : la bonne demande est close, l'autre reprend son cours")
    ok(cons.post(f"/h/{hid}/demandes/{d1}/repondre", data={"choix": "lien_oui", "appel_id": A}).status_code == 400,
       "appel sans lien avec la demande : refusé")

    cons.post(f"/h/{hid}/demandes/{d2}/repondre", data={"choix": "deja_traitee"})
    with db.proprio() as c:
        ret = c.execute("select * from retours where demande_id = %s order by id desc limit 1", (d2,)).fetchone()
    ok(etat(d2)["etat"] == "close_sans_suite" and ret["correction"] == "deja_traitee" and ret["pertinence"] == "non",
       "« Déjà traité » : fiche close, correction notée dans le retour")

    r = cons.get(f"/h/{hid}/demandes")
    ok("Closes ces 7 derniers jours" in r.text and "Close, réservée" in r.text, "demandes closes : repliées en bas de page")

db.ouvrir()                     # la fin du client de test ferme les connexions
with db.proprio() as c:
    c.execute("delete from hotels where id in (%s, %s)", (hid, voisin))
    for e in EMAILS:
        c.execute("delete from utilisateurs where email = %s", (e,))
db.fermer()
print("Tous les tests de la page « Demandes à suivre » passent.")
