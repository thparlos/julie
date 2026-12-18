"""Relance l'analyse des conversations des derniers jours, pour produire les demandes à suivre sur l'historique.

Les transcriptions ne sont pas gardées : l'enregistrement est redemandé au standard (seulement s'il l'a encore),
transcrit et synthétisé de nouveau, avec l'extraction des demandes. Cela consomme des heures d'analyse, dans la
limite du plafond journalier. Les jours sont traités du plus ancien au plus récent, un jour à la fois : un appel de
confirmation est ainsi lu après la demande qu'il confirme. Le service CallPlot fait le travail ; ce script met les
appels en file et attend que chaque jour soit fini avant de passer au suivant.

Sur le serveur (via serveur/relancer-historique.sh) :
    bash /opt/julie/relancer-historique.sh "Ki Space"              essai à blanc : ce qui serait relancé
    bash /opt/julie/relancer-historique.sh "Ki Space" 7 lancer     relance réellement, jour par jour
"""
import sys
import time

import audio
import config
import db
import ia
import suivi

EN_COURS = ("attendu", "en_cours", "recupere")
ATTENTE_S = 30
JOUR_MAX_S = 4 * 3600          # au-delà, on s'arrête : quelque chose bloque (plafond, standard injoignable…)


def organisation(c, nom_ou_id):
    """Par identifiant, ou par nom (sans tenir compte des majuscules). Plusieurs résultats : on les liste tous."""
    return c.execute("""select h.id, h.nom, h.transcription, h.fuseau,
                               (select count(*) from appels a where a.hotel_id = h.id
                                 and a.debut >= (now() at time zone h.fuseau) - interval '7 days') appels_7j
                          from hotels h where h.id::text = %s or h.nom ilike %s
                         order by appels_7j desc, h.nom""", (nom_ou_id, nom_ou_id)).fetchall()


def a_relancer(c, hotel_id, jours: int) -> dict:
    """Appels décrochés des N derniers jours, sans extraction des demandes, pas déjà en file : {jour: [(id, durée)]}."""
    rows = c.execute(
        """select a.id, a.debut, coalesce((select sum(e.conversation_s) from etapes e
                                            where e.appel_id = a.id and e.decroche_humain), 0) conv
             from appels a join hotels h on h.id = a.hotel_id
            where a.hotel_id = %s and a.debut >= (now() at time zone h.fuseau)::date - %s
              and a.type <> 'Internal'
              and exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain)
              and not exists (select 1 from extractions x where x.appel_id = a.id and x.schema_version = %s)
              and not exists (select 1 from traitements_audio t where t.appel_id = a.id and t.statut = any(%s))
            order by a.debut""", (hotel_id, jours, ia.SCHEMA_DEMANDES, list(EN_COURS))).fetchall()
    par_jour = {}
    for r in rows:
        par_jour.setdefault(r["debut"].date(), []).append((r["id"], r["conv"]))
    return par_jour


def mettre_en_file(c, hotel_id, appel_ids) -> int:
    return c.execute("""insert into traitements_audio (hotel_id, appel_id, duree_s, statut, maj_le)
                        select a.hotel_id, a.id, a.duree_s, 'attendu', now() from appels a
                         where a.id = any(%s) and a.hotel_id = %s
                        on conflict (appel_id) do update set statut = 'attendu', essais = 0, erreur = null,
                          cree_le = now(), maj_le = now()""", (list(appel_ids), hotel_id)).rowcount


def restants(c, appel_ids) -> int:
    """Appels de la liste encore en cours (ou en erreur qui sera retentée)."""
    return c.execute("""select count(*) n from traitements_audio where appel_id = any(%s)
                         and (statut = any(%s) or (statut = 'erreur' and essais < %s))""",
                     (list(appel_ids), list(EN_COURS), audio.ESSAIS)).fetchone()["n"]


def bilan(c, appel_ids) -> dict:
    rows = c.execute("select statut, count(*) n from traitements_audio where appel_id = any(%s) group by statut",
                     (list(appel_ids),)).fetchall()
    return {r["statut"]: r["n"] for r in rows}


def main(args):
    if not args:
        print(__doc__)
        return 1
    nom, jours = args[0], int(args[1]) if len(args) > 1 else 7
    lancer = len(args) > 2 and args[2] == "lancer"
    db.ouvrir()
    with db.proprio() as c:
        hs = organisation(c, nom)
        if not hs:
            print(f"Organisation « {nom} » : introuvable.")
            return 1
        if len(hs) > 1:
            print(f"Plusieurs organisations s'appellent « {nom} ». Relancez avec l'identifiant de la bonne :")
            for x in hs:
                print(f"  {x['id']}  {x['nom']}  · analyse {'activée' if x['transcription'] else 'désactivée'}"
                      f" · {x['appels_7j']} appel(s) ces 7 jours")
            return 1
        h = hs[0]
        if not h["transcription"]:
            print(f"L'analyse des conversations n'est pas activée pour {h['nom']} : rien à relancer.")
            return 1
        par_jour = a_relancer(c, h["id"], jours)
    total = sum(len(v) for v in par_jour.values())
    minutes = sum(d for v in par_jour.values() for _, d in v) / 60
    print(f"{h['nom']} : {total} conversation(s) à relancer sur {jours} jour(s), environ {minutes:.0f} minutes d'audio "
          f"(plafond de sécurité : {config.IA_MAX_MINUTES_JOUR} minutes par jour, tous hôtels).")
    for j, v in sorted(par_jour.items()):
        print(f"  {suivi.jour(j)} : {len(v)} appel(s), {sum(d for _, d in v) / 60:.0f} min")
    if not lancer:
        print("Essai à blanc. Pour relancer réellement, ajoutez : lancer")
        return 0
    for j, v in sorted(par_jour.items()):
        ids = [i for i, _ in v]
        with db.proprio() as c:
            mettre_en_file(c, h["id"], ids)
        print(f"{j:%d/%m} : {len(ids)} appel(s) en file…", flush=True)
        debut = time.monotonic()
        while True:
            time.sleep(ATTENTE_S)
            with db.proprio() as c:
                n = restants(c, ids)
                b = bilan(c, ids)
            if not n:
                print(f"{j:%d/%m} : fini ({', '.join(f'{k} {x}' for k, x in sorted(b.items()))}).", flush=True)
                break
            if time.monotonic() - debut > JOUR_MAX_S:
                print(f"{j:%d/%m} : toujours {n} appel(s) en cours après {JOUR_MAX_S // 3600} h. Arrêt : vérifiez le "
                      "plafond d'analyse et la connexion au standard, puis relancez (les appels déjà faits ne sont pas "
                      "refaits).")
                return 1
    print("Terminé. Les demandes apparaissent dans « Demandes à suivre » au prochain passage (10 minutes au plus).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
