"""Journal par personne : menus vocaux non comptés comme décrochés, échanges internes sans client, parcours en
schéma (menu → touche → file → téléphone, débordement, messagerie), fiche du client et numéro à rappeler (chiffré,
désactivé par défaut). Base de test : PostgreSQL local sur le port 5499, comme test_parcours.py."""
import os, sys
from datetime import datetime, timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
from psycopg.types.json import Jsonb
import emails
emails.envoyer = lambda *a, **k: None
import audio, collecte, db, indicateurs, securite

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

ok(indicateurs.numero_lisible("+33612345678") == "06 12 34 56 78" and indicateurs.numero_lisible("0033185491212")
   == "01 85 49 12 12" and indicateurs.numero_lisible("+4420794600") == "+4420794600", "numéros remis en forme")

maintenant = datetime.now().replace(microsecond=0)
def uid(minutes): return (maintenant - timedelta(minutes=minutes)).strftime("%Y%m%d%H%M%S") + ".7"

from fastapi.testclient import TestClient
import main
with TestClient(main.app) as app:
    r = app.post("/inscription", data={"nom": "Léa", "email": "lea@hotel-parcours.test", "mot_de_passe": "motdepasse1",
                                       "type_espace": "hotel", "nom_espace": "Hôtel Parcours", "siret": "73282932000074"},
                 follow_redirects=False)
    with db.proprio() as c:
        c.execute("update utilisateurs set email_verifie_le = now() where email = 'lea@hotel-parcours.test'")
        hid = c.execute("select id from hotels where nom = 'Hôtel Parcours'").fetchone()["id"]
        cx = c.execute("insert into pbx_connexions (hotel_id, hote, client_id, secret_chiffre, connecte_le) "
                       "values (%s, 'parcours.yeastarcloud.com', 'id', %s, now()) returning *", (hid, securite.chiffrer("s"))).fetchone()
        sv = {n: c.execute("insert into services (hotel_id, nom) values (%s, %s) returning id", (hid, n)).fetchone()["id"]
              for n in ("Réception", "Réservation", "Menu vocal – français", "Menu vocal 1212", "Chambre 214")}
        def poste(num, service, genre="poste", membres=(), touches=None, exclu=False, nom=None):
            c.execute("insert into postes (connexion_id, hotel_id, numero, nom_yeastar, service_id, genre, membres, touches, exclu) "
                      "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                      (cx["id"], hid, num, nom, sv.get(service), genre, list(membres), Jsonb(touches) if touches else None, exclu))
        poste("803", "Menu vocal 1212", "menu", touches={"1": {"genre": "menu", "numero": "866", "libelle": "Menu vocal 866"}})
        poste("866", "Menu vocal – français", "menu", touches={"1": {"genre": "file", "numero": "801", "libelle": "File 801"},
                                                               "2": {"genre": "file", "numero": "804", "libelle": "File 804"}})
        poste("801", "Réception", "file", membres=("906", "915"))
        poste("804", "Réservation", "file", membres=("979", "980"))
        for n in ("906", "915", "1001"):
            poste(n, "Réception")
        for n in ("979", "980"):
            poste(n, "Réservation")
        poste("214", "Chambre 214", exclu=True)

    def leg(n, vers, statut="ANSWERED", talk=30, ring=5, de="0611111111"):
        return {"leg": n, "call_from_number": de, "call_to_number": vers, "status": statut, "talk_duration": talk,
                "ring_duration": ring}
    entree = lambda: [leg(1, "803", talk=8), leg(2, "866", talk=6)]
    U = {}
    def appel(cle, minutes, legs, typ="Inbound", de="0611111111", vers="0185491212"):
        U[cle] = uid(minutes)
        with db.proprio() as c:
            return collecte.enregistrer_appel(c, cx, hid, {"uid": U[cle], "call_from_number": de, "call_to_number": vers,
                                                          "call_type": typ, "call_duration": 90,
                                                           "dids": [{"number": vers}] if typ == "Inbound" else None},
                                              {"timeline": legs})

    # Paramètre désactivé : aucun numéro gardé
    appel("perdu_sans_reglage", 300, entree() + [leg(3, "801", "NO ANSWER", 0, 40)], de="0699999999")
    with db.proprio() as c:
        ok(c.execute("select count(*) n from numeros_rappel").fetchone()["n"] == 0, "numéro jamais gardé quand le réglage est désactivé")
    r = app.post(f"/h/{hid}/reglages", data={"objectif_decroche": "90", "jour_debut": "7", "jour_fin": "22",
                                             "numeros_mode": "rappel"}, follow_redirects=False)
    ok(r.status_code == 303, "réglage « numéro des personnes à rappeler » activé")
    ok('value="rappel" checked' in app.get(f"/h/{hid}/reglages").text, "réglage visible et coché")

    a_resa = appel("resa", 200, entree() + [leg(3, "804", talk=100, ring=8), leg(4, "980", talk=100)])
    a_perdu = appel("perdu", 120, entree() + [leg(3, "801", "NO ANSWER", 0, 45), leg(4, "1001", "NO ANSWER", 0, 20),
                                               {**leg(5, "1001", "VOICEMAIL", 22, 0)}], de="+33622222222")
    a_transf = appel("transf", 90, entree() + [leg(3, "801", talk=40, ring=14), leg(4, "915", talk=40),
                                                leg(5, "804", talk=70, ring=6), leg(6, "979", talk=70)], de="0633333333")
    a_interne = appel("interne", 60, [leg(1, "979", talk=54, de="906")], typ="Internal", de="906", vers="979")
    a_chambre = appel("chambre", 50, [leg(1, "906", talk=20, de="214")], typ="Internal", de="214", vers="906")
    a_rappele = appel("rappele", 40, entree() + [leg(3, "801", "NO ANSWER", 0, 40)], de="0644444444")
    appel("rappel_fait", 30, [leg(1, "0644444444", talk=60, de="915")], typ="Outbound", de="915", vers="0644444444")

    with db.proprio() as c:
        e = {r["vers_numero"]: r for r in c.execute("select * from etapes where appel_id = %s", (a_resa,))}
        ok(not e["803"]["decroche_humain"] and not e["866"]["decroche_humain"] and e["980"]["decroche_humain"],
           "menus vocaux : jamais comptés comme décrochés")
        emp = {r["uid"]: r["origine_empreinte"] for r in c.execute("select uid, origine_empreinte from appels")}
        ok(emp[U["interne"]] is None and emp[U["chambre"]] is None and emp[U["resa"]], "échange interne : pas de client (aucune empreinte)")
        nums = {r["appel_id"]: r for r in c.execute("select * from numeros_rappel")}
        ok(set(nums) == {a_perdu, a_rappele}, "numéros gardés pour les appels manqués seulement (pas d'analyse : rien pour les décrochés)")
        ok(securite.dechiffrer(nums[a_perdu]["numero_chiffre"]) == "+33622222222" and b"3362222" not in bytes(nums[a_perdu]["numero_chiffre"]),
           "numéro gardé chiffré")
        ok(timedelta(days=29) < nums[a_perdu]["expire_le"] - datetime.now().astimezone() < timedelta(days=31), "effacé 30 jours après l'appel")
        # Appel décroché avec analyse active : gardé 48 h en attendant la synthèse
        c.execute("update hotels set transcription = true where id = %s", (hid,))
    a_suivi = appel("suivi", 20, entree() + [leg(3, "804", talk=50), leg(4, "979", talk=50)], de="0655555555")
    a_rien = appel("rien", 15, entree() + [leg(3, "804", talk=50), leg(4, "979", talk=50)], de="0666666666")
    with db.proprio() as c:
        n = {r["appel_id"]: r for r in c.execute("select * from numeros_rappel")}
        ok(a_suivi in n and n[a_suivi]["expire_le"] - datetime.now().astimezone() < timedelta(hours=49),
           "appel décroché : numéro gardé 48 h au plus, le temps de la synthèse")
        base = {"langue": "fr", "langues": ["fr"], "issue": "Renseigné", "sujets": [], "suivi": None, "suivi_service": None,
                "contexte": None, "ressenti": None}
        audio.enregistrer(c, {"appel_id": a_suivi, "hotel_id": hid}, {**base, "resume": "Le client attend un devis.",
                                                                      "a_rappeler": True, "suivi": "Envoyer le devis.",
                                                                      "suivi_service": "Réservation", "issue": "Rappel nécessaire"})
        audio.enregistrer(c, {"appel_id": a_rien, "hotel_id": hid}, {**base, "resume": "Horaires du spa.", "a_rappeler": False})
        n = {r["appel_id"]: r for r in c.execute("select * from numeros_rappel")}
        ok(a_rien not in n and a_suivi in n and n[a_suivi]["expire_le"] - datetime.now().astimezone() > timedelta(days=29),
           "après la synthèse : 30 jours s'il faut rappeler, effacé sinon")
        c.execute("insert into numeros_rappel select %s, hotel_id, numero_chiffre, now() - interval '1 minute' "
                  "from numeros_rappel where appel_id = %s", (a_resa, a_perdu))
    audio.purger()
    with db.proprio() as c:
        ok(c.execute("select count(*) n from numeros_rappel where appel_id = %s", (a_resa,)).fetchone()["n"] == 0,
           "numéro arrivé à échéance : effacé")

    # ---------------------------------------------------------------- journal
    r = app.get(f"/h/{hid}/journal")
    ok(f'id="appel-{a_interne}"' not in r.text and f'id="appel-{a_resa}"' in r.text, "échanges internes masqués par défaut")
    ok("06 22 22 22 22" in r.text and "☎ À rappeler · message laissé" in r.text, "appel perdu : numéro affiché, à rappeler")
    ok("06 44 44 44 44" not in r.text, "client déjà rappelé par l'hôtel : plus de numéro affiché")
    ok("0699999999" not in r.text and "06 99 99 99 99" not in r.text, "appel d'avant l'activation : pas de numéro")
    ok('class="etape auto">Menu vocal 1212</span>' in r.text, "menu vocal affiché sans « pas décroché »")
    r = app.get(f"/h/{hid}/journal?filtre=internes")
    ok(f'id="appel-{a_interne}"' in r.text and "Réception → Réservation" in r.text and "Chambre 214 → Réception" in r.text
       and f'id="appel-{a_resa}"' not in r.text, "filtre « Échanges internes » : collègues et chambres, nommés")
    r = app.get(f"/h/{hid}/journal?filtre=rappeler")
    ok(f'id="appel-{a_perdu}"' in r.text and f'id="appel-{a_suivi}"' in r.text and f'id="appel-{a_rappele}"' not in r.text
       and f'id="appel-{a_resa}"' not in r.text, "filtre « À rappeler » : manqués et rappels demandés, sans ceux déjà rappelés")
    ok(app.get(f"/h/{hid}/journal?filtre=transferts").text.count('<article class="appel') == 1, "un seul appel transféré (file → téléphone n'est pas un transfert)")
    r = app.get(f"/h/{hid}/journal?q=0622222222")
    ok(f'id="appel-{a_perdu}"' in r.text, "recherche par numéro à rappeler")

    # ---------------------------------------------------------------- parcours en schéma
    r = app.get(f"/h/{hid}/journal/appel/{a_resa}")
    t = r.text
    ok("appelle le 01 85 49 12 12" in t and t.count('class="boite auto"') == 2 and "touche 1" in t and "touche 2" in t,
       "schéma : numéro appelé, deux menus vocaux, touches choisies")
    ok('<span class="m oui" title="Réservation">✓ 980</span>' in t and '<span class="m non"' in t, "schéma : file avec le téléphone qui a répondu")
    ok("Fin de l&#39;appel" in t and 'class="boite fin-ok"' in t, "schéma : fin de l'appel")
    t = app.get(f"/h/{hid}/journal/appel/{a_perdu}").text
    ok("débordement" in t and "Messagerie · Réception" in t and "message laissé · 22 s" in t and 'class="boite fin-ko"' in t
       and "personne ne décroche" in t, "schéma : file sans réponse, débordement, messagerie")
    ok("☎ À rappeler : <strong>06 22 22 22 22</strong>" in t, "fiche du client : numéro à rappeler")
    t = app.get(f"/h/{hid}/journal/appel/{a_transf}").text
    ok("transfert" in t and t.count('class="boite repond"') >= 4, "schéma : transfert de la réception vers la réservation")
    t = app.get(f"/h/{hid}/journal/appel/{a_interne}").text
    ok("appelle un collègue" in t and "pas de client, donc pas de fiche" in t and "Fin de l&#39;échange" in t,
       "échange interne : schéma sans fiche client")
    ok(app.get(f"/h/{hid}/journal/appel/999999").status_code == 404, "appel inconnu : 404")
    # Fiche : appels du même numéro, celui affiché repéré ; un autre appel de la fiche s'ouvre à son tour
    a_bis = appel("bis", 5, entree() + [leg(3, "801", talk=30), leg(4, "906", talk=30)], de="+33622222222")
    t = app.get(f"/h/{hid}/journal/appel/{a_bis}").text
    ok(t.count("<li") == 2 and f'data-appel="{a_perdu}"' in t and t.count('aria-current="true"') == 1, "fiche : deux appels, l'affiché repéré")
    ok("06 22 22 22 22" not in t and "Aucun rappel en attente" in t, "client rappelé et joint : rappel soldé, numéro masqué")

    # Transfert vers un numéro extérieur (le spa) : numéro gardé chiffré et affiché dans le parcours
    a_spa = appel("spa", 10, entree() + [leg(3, "906", talk=37), leg(4, "0144556677", talk=91, de="906")], de="0677777777")
    with db.proprio() as c:
        ne = c.execute("select n.* from numeros_etapes n join etapes e on e.id = n.etape_id where e.appel_id = %s", (a_spa,)).fetchall()
        ok(len(ne) == 1 and securite.dechiffrer(ne[0]["numero_chiffre"]) == "0144556677", "transfert extérieur : numéro gardé chiffré")
        ok(c.execute("select count(*) n from etapes where appel_id = %s and vers = '0144556677'", (a_spa,)).fetchone()["n"] == 0,
           "jamais en clair dans les étapes")
    t = app.get(f"/h/{hid}/journal/appel/{a_spa}").text
    ok("Numéro extérieur · 01 44 55 66 77" in t, "schéma : numéro extérieur du transfert affiché")
    ok("06 77 77 77 77" not in t, "réglage « à rappeler » : numéro du client (décroché, sans rappel) non affiché")
    # Appel renvoyé vers l'hôtel avec le numéro principal de l'hôtel : pas un client
    with db.proprio() as c:
        c.execute("insert into numeros (connexion_id, hotel_id, numero) values (%s, %s, '0185491212'), (%s, %s, '0185490095')",
                  (cx["id"], hid, cx["id"], hid))
    a_renv = appel("renvoi", 9, [leg(1, "906", talk=41, de="+33185491212")], de="+33185491212", vers="0185490095")
    with db.proprio() as c:
        r_ = c.execute("select renvoye, origine_empreinte from appels where id = %s", (a_renv,)).fetchone()
        ok(r_["renvoye"] and r_["origine_empreinte"] is None, "renvoi avec le numéro de l'hôtel : marqué, sans empreinte")
        # appel déjà importé avant la correction : repéré après coup
        c.execute("update appels set renvoye = false, origine_empreinte = %s where id = %s",
                  (securite.empreinte_numero("0185491212"), a_renv))
        ok(collecte.marquer_renvois(c, hid) == 1 and c.execute("select renvoye from appels where id = %s", (a_renv,)).fetchone()["renvoye"],
           "appels déjà importés : renvois repérés")
    t = app.get(f"/h/{hid}/journal/appel/{a_renv}").text
    ok("Appel renvoyé · numéro du client masqué" in t and "appelle le 01 85 49 00 95" in t and "fil-client" not in t,
       "schéma : appel renvoyé, sans fiche client")
    # Réglage « tous » : numéro de chaque appel extérieur, entrant et sortant ; couleurs par sens
    app.post(f"/h/{hid}/reglages", data={"objectif_decroche": "90", "jour_debut": "7", "jour_fin": "22", "numeros_mode": "tous"})
    a_tous = appel("tous", 8, entree() + [leg(3, "804", talk=50), leg(4, "979", talk=50)], de="0688888888")
    a_sort = appel("sortant", 7, [leg(1, "0612121212", talk=60, de="906")], typ="Outbound", de="906", vers="0612121212")
    r = app.get(f"/h/{hid}/journal").text
    ok("06 88 88 88 88" in r and "06 12 12 12 12" in r, "réglage « tous » : numéros des appels entrants et sortants")
    ok("sens-entrant" in r and "sens-sortant" in r, "journal : couleur par sens d'appel")
    ok("sens-interne" in app.get(f"/h/{hid}/journal?filtre=internes").text, "journal : couleur des échanges internes")
    t = app.get(f"/h/{hid}/journal/appel/{a_tous}").text
    ok("Client #" in t and "· 06 88 88 88 88" in t and "appelle le 01 85 49 12 12" in t, "schéma : client, son numéro et le numéro appelé")
    # Option de prototype : avec « tous », numéros gardés sans limite de durée, puis retour aux 30 jours
    def duree(appel_id):
        with db.proprio() as c:
            return c.execute("select expire_le = 'infinity' infini, expire_le::text e from numeros_rappel where appel_id = %s",
                             (appel_id,)).fetchone()
    reg = {"objectif_decroche": "90", "jour_debut": "7", "jour_fin": "22"}
    ok(not duree(a_tous)["infini"], "« tous » par défaut : 30 jours")
    app.post(f"/h/{hid}/reglages", data={**reg, "numeros_mode": "tous", "numeros_sans_limite": "1"})
    ok(duree(a_tous)["infini"] and duree(a_sort)["infini"], "prototype activé : les numéros déjà gardés le sont sans limite")
    a_proto = appel("proto", 9, entree(), de="0677777777")
    ok(duree(a_proto)["infini"], "prototype : un nouvel appel garde son numéro sans limite")
    ok('name="numeros_sans_limite" value="1" checked' in app.get(f"/h/{hid}/reglages").text, "réglage affiché comme activé")
    ok("06 77 77 77 77" in app.get(f"/h/{hid}/journal").text, "numéro sans limite affiché dans le journal")
    app.post(f"/h/{hid}/reglages", data={**reg, "numeros_mode": "tous"})
    with db.proprio() as c:
        h_ = c.execute("select numeros_sans_limite from hotels where id = %s", (hid,)).fetchone()
        attendu = c.execute("select ((a.debut at time zone h.fuseau) + interval '30 days')::text e from appels a "
                            "join hotels h on h.id = a.hotel_id where a.id = %s", (a_proto,)).fetchone()["e"]
    ok(not h_["numeros_sans_limite"] and not duree(a_proto)["infini"] and duree(a_proto)["e"] == attendu,
       "prototype désactivé : chaque numéro revient à 30 jours après son appel")
    app.post(f"/h/{hid}/reglages", data={**reg, "numeros_mode": "rappel", "numeros_sans_limite": "1"})
    with db.proprio() as c:
        ok(not c.execute("select numeros_sans_limite from hotels where id = %s", (hid,)).fetchone()["numeros_sans_limite"],
           "l'option ne vaut qu'avec « tous »")
    app.post(f"/h/{hid}/reglages", data={**reg, "numeros_mode": "tous"})
    t = app.get(f"/h/{hid}/journal/appel/{a_sort}").text
    ok("au 06 12 12 12 12" in t and "Numéro extérieur · 06 12 12 12 12" in t, "schéma sortant : numéro composé")
    # ---------------------------------------------------------------- contexte transmis à l'IA
    with db.proprio() as c:
        parcours, _, _, appel_ia, _ = audio._contexte(c, a_interne, hid)
        ok(appel_ia["type"] == "interne" and "Réception" in appel_ia["appelant"], "IA : échange interne et poste appelant connus")
        parcours, _, _, appel_ia, _ = audio._contexte(c, a_resa, hid)
        ok(appel_ia["type"] == "entrant" and parcours[0]["genre"].startswith("menu vocal") and parcours[2]["genre"] == "file d'attente",
           "IA : rôle de chaque étape (menu vocal, file d'attente)")

    # ---------------------------------------------------------------- désactivation
    app.post(f"/h/{hid}/reglages", data={"objectif_decroche": "90", "jour_debut": "7", "jour_fin": "22"})
    with db.proprio() as c:
        ok(c.execute("select count(*) n from numeros_rappel").fetchone()["n"] == 0
           and c.execute("select count(*) n from numeros_etapes").fetchone()["n"] == 0, "réglage désactivé : numéros effacés tout de suite")
    ok("06 22 22 22 22" not in app.get(f"/h/{hid}/journal").text, "plus aucun numéro affiché")
    ok("organisation choisit de n'afficher que les personnes à rappeler" in app.get("/mentions").text
       and "transféré" in app.get("/mentions").text,
       "mentions : numéro à rappeler expliqué")
print("Tous les tests sont passés.")
