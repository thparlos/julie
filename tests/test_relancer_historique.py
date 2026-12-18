"""Script de relance de l'historique (app/relancer_historique.py) : choix des appels, ordre des jours, mise en file,
attente, essai à blanc. Base de test : PostgreSQL local sur le port 5499, toutes les migrations."""
import contextlib, io, os, sys
from datetime import timedelta
from cryptography.fernet import Fernet
os.environ.update(JULIE_DB_PROPRIO="postgresql://julie_admin:a@/julie?host=/tmp&port=5499",
                  JULIE_DB_WEB="postgresql://julie_web:w@/julie?host=/tmp&port=5499",
                  JULIE_SECRET="s"*32, JULIE_CHIFFREMENT=Fernet.generate_key().decode(), JULIE_HMAC="h"*32,
                  JULIE_COLLECTE="0")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app"))
import db, ia, relancer_historique as rh, suivi

ok = lambda cond, msg: print(("OK   " if cond else "ÉCHEC ") + msg) or (cond or sys.exit(1))

db.ouvrir()
with db.proprio() as c:
    c.execute("delete from hotels where nom in ('Hôtel Historique', 'Hôtel Sans Analyse')")
    hid = c.execute("insert into hotels (nom, transcription) values ('Hôtel Historique', true) returning id").fetchone()["id"]
    sans = c.execute("insert into hotels (nom) values ('Hôtel Sans Analyse') returning id").fetchone()["id"]
    M = suivi.maintenant_local(c, hid).replace(hour=12, minute=0, second=0, microsecond=0)
    n = [0]

    def appel(jours, decroche=True, type_="Inbound", conv=120):
        n[0] += 1
        a = c.execute("insert into appels (hotel_id, uid, debut, type, duree_s) values (%s, %s, %s, %s, %s) returning id",
                      (hid, f"h{n[0]}", M - timedelta(days=jours), type_, conv)).fetchone()["id"]
        c.execute("insert into etapes (appel_id, numero, decroche_humain, conversation_s) values (%s, 1, %s, %s)",
                  (a, decroche, conv if decroche else 0))
        return a

    a3, a1, a1b = appel(3), appel(1), appel(1, conv=60)
    manque = appel(2, decroche=False)
    interne = appel(2, type_="Internal")
    vieux = appel(9)
    deja = appel(2)
    c.execute("insert into extractions (appel_id, hotel_id, schema_version, statut) values (%s, %s, %s, 'synthese_sans_demande')",
              (deja, hid, ia.SCHEMA_DEMANDES))
    file_ = appel(2)
    c.execute("insert into traitements_audio (hotel_id, appel_id, statut) values (%s, %s, 'en_cours')", (hid, file_))
    traite = appel(2)
    c.execute("insert into traitements_audio (hotel_id, appel_id, statut) values (%s, %s, 'traite')", (hid, traite))

    pj = rh.a_relancer(c, hid, 7)
jours = sorted(pj)
ok([[i for i, _ in pj[j]] for j in jours] == [[a3], [traite], [a1, a1b]],
   "décrochés des 7 derniers jours, sans extraction ni file en cours, groupés par jour du plus ancien au plus récent")
ok(all(x not in [i for v in pj.values() for i, _ in v] for x in (manque, interne, vieux, deja, file_)),
   "écartés : manqué, interne, trop ancien, déjà extrait, déjà en file")

with db.proprio() as c:
    ok(rh.mettre_en_file(c, hid, [traite, a3]) == 2, "mise en file, y compris un appel déjà analysé autrefois")
    st = {r["appel_id"]: r for r in c.execute("select * from traitements_audio where appel_id = any(%s)", ([traite, a3],))}
    ok(all(r["statut"] == "attendu" and r["essais"] == 0 for r in st.values()), "statut « attendu », essais remis à zéro")
    ok(rh.restants(c, [traite, a3]) == 2, "deux appels en cours")
    c.execute("update traitements_audio set statut = 'traite' where appel_id = %s", (traite,))
    c.execute("update traitements_audio set statut = 'erreur', essais = 3 where appel_id = %s", (a3,))
    ok(rh.restants(c, [traite, a3]) == 0, "fini quand chaque appel est traité, absent ou en erreur définitive")

out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = rh.main(["Hôtel Historique", "7"])
t = out.getvalue()
ok(code == 0 and "4 conversation(s) à relancer" in t and "Essai à blanc" in t, f"essai à blanc : rien n'est lancé\n{t}")
with db.proprio() as c:
    ok(c.execute("select count(*) n from traitements_audio where appel_id = %s", (a1,)).fetchone()["n"] == 0,
       "essai à blanc : aucun appel mis en file")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    ok(rh.main(["Hôtel Sans Analyse"]) == 1 and "pas activée" in out.getvalue(), "analyse non activée : refus")
    ok(rh.main(["Inconnu"]) == 1, "organisation inconnue : refus")
with db.proprio() as c:
    double = c.execute("insert into hotels (nom) values ('hôtel historique') returning id").fetchone()["id"]
out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = rh.main(["Hôtel Historique"])
t = out.getvalue()
ok(code == 1 and str(hid) in t and str(double) in t and "8 appel(s) ces 7 jours" in t.split(str(hid))[1].split("\n")[0],
   f"nom ambigu : liste des organisations avec identifiant et appels\n{t}")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    ok(rh.main([str(hid)]) == 0 and "Essai à blanc" in out.getvalue(), "par identifiant : accepté")
with db.proprio() as c:
    c.execute("delete from hotels where id = %s", (double,))

with db.proprio() as c:
    c.execute("delete from hotels where id in (%s, %s)", (hid, sans))
db.fermer()
print("Tous les tests du script de relance passent.")
