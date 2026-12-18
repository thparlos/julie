"""Import de l'historique du journal des appels Yeastar, à la demande (30 jours, 3, 6, 12 ou 24 mois).

La collecte habituelle ne lit que les nouveaux appels (et les 30 derniers jours au premier passage).
Pour remonter plus loin, une ligne imports_historique est créée ; la boucle de collecte la fait avancer
par lots (quelques pages de 100 appels par tour, avec la même connexion Yeastar, donc le même jeton),
jusqu'à la date voulue ou jusqu'au plus ancien appel que le standard a gardé.
Pour un standard mutualisé, seuls les appels des numéros et postes de l'organisation sont importés.
Les anciens appels servent aux statistiques ; ils ne sont jamais transcrits sans une demande explicite.
"""
import logging
import time
from datetime import datetime, timedelta

import collecte
import config
import db

log = logging.getLogger("julie.historique")
CHOIX = {30: "30 derniers jours", 90: "3 derniers mois", 180: "6 derniers mois", 365: "12 derniers mois",
         730: "24 derniers mois"}
PAGE = 100


def limite_uid(jours: int, depuis: datetime | None = None) -> str:
    """Les uid Yeastar commencent par la date de l'appel (AAAAMMJJHHMMSS) : on compare les chaînes."""
    return ((depuis or datetime.now()) - timedelta(days=jours)).strftime("%Y%m%d%H%M%S")


def demander(c, hid, cx_id, jours, uid=None):
    """Nouvel import (ou approfondissement). Un import en cours pour la même organisation est remplacé."""
    jours = jours if jours in CHOIX else 30
    c.execute("update imports_historique set termine_le = now(), erreur = 'Remplacé par un nouvel import' "
              "where hotel_id = %s and termine_le is null", (hid,))
    return c.execute("insert into imports_historique (hotel_id, connexion_id, jours, demande_par) values (%s, %s, %s, %s) "
                     "returning id", (hid, cx_id, jours, uid)).fetchone()["id"]


def etat(c, hid):
    """Dernier import de l'organisation, avec sa progression (en jours couverts)."""
    i = c.execute("select * from imports_historique where hotel_id = %s order by id desc limit 1", (hid,)).fetchone()
    if not i:
        return None
    couverts = 0
    if i["plus_ancien"]:
        m = collecte.debut_depuis_uid(i["plus_ancien"])
        if m:
            couverts = max(0, (i["demande_le"].replace(tzinfo=None) - datetime.fromisoformat(m)).days)
    pct = 100 if i["termine_le"] else min(99, round(100 * couverts / i["jours"]))
    jusqu = collecte.debut_depuis_uid(i["plus_ancien"]) if i["plus_ancien"] else None
    return {**i, "pct": pct, "libelle": CHOIX.get(i["jours"], f"{i['jours']} jours"),
            "jusqu": datetime.fromisoformat(jusqu) if jusqu else None, "en_cours": i["termine_le"] is None,
            "incomplet": bool(i["termine_le"] and not i["erreur"] and couverts < i["jours"] - 1)}


def _lot(i, cx, pages):
    """Lit quelques pages du journal et importe les appels de l'organisation. Renvoie True si l'import est fini."""
    c = collecte.client(cx)
    limite = limite_uid(i["jours"], i["demande_le"].replace(tzinfo=None))
    with db.proprio() as conn:
        numeros, postes = collecte._tables(conn, cx)
        numeros_gardes = conn.execute("select numeros_mode <> 'aucun' n from hotels where id = %s",
                                      (i["hotel_id"],)).fetchone()["n"]
    page = i["page"]
    for _ in range(pages):
        corps = c.requete("/openapi/v2.0/cdr/list", page=page, page_size=PAGE, sort_by="time", order_by="desc")
        rows = [r for r in corps.get("data", []) if r.get("uid")]
        uids = [r["uid"] for r in rows]
        with db.proprio() as conn:
            connus = {r["uid"] for r in conn.execute(
                "select uid from appels where connexion_id = %s and uid = any(%s)", (cx["id"], uids))}
        vus = importes = 0
        fini = len(rows) < PAGE
        plus_ancien = None
        for row in rows:
            if row["uid"] < limite:
                fini = True
                break
            vus += 1
            plus_ancien = row["uid"]
            if row["uid"] in connus:
                if numeros_gardes:                     # réglage des numéros activé après l'import : on complète
                    with db.proprio() as conn:
                        collecte.completer_numero(conn, cx, i["hotel_id"], row)
                        manque = collecte.etapes_sans_numero(conn, cx, i["hotel_id"], row["uid"])
                    if manque:                         # transfert vers un numéro extérieur : on le retrouve
                        detail = c.requete("/openapi/v2.0/cdr/detail", uid=row["uid"]).get("data")
                        with db.proprio() as conn:
                            collecte.completer_etapes(conn, cx, i["hotel_id"], row, detail)
                continue
            h = collecte.hotel_de_l_appel(cx, row, None, numeros, postes)
            detail = None
            if h is None and not cx["hotel_id"]:       # standard mutualisé : les postes de l'appel peuvent suffire
                detail = c.requete("/openapi/v2.0/cdr/detail", uid=row["uid"]).get("data")
                h = collecte.hotel_de_l_appel(cx, row, detail, numeros, postes)
            if str(h) != str(i["hotel_id"]):
                continue
            if detail is None:
                detail = c.requete("/openapi/v2.0/cdr/detail", uid=row["uid"]).get("data")
            with db.proprio() as conn:
                if collecte.tout_exclu(conn, cx, i["hotel_id"], row, detail):
                    continue
                collecte.enregistrer_appel(conn, cx, i["hotel_id"], row, detail)
            importes += 1
        page += 1
        with db.proprio() as conn:
            conn.execute("update imports_historique set page = %s, vus = vus + %s, importes = importes + %s, "
                         "plus_ancien = coalesce(%s, plus_ancien), maj_le = now(), erreur = null, "
                         "termine_le = case when %s then now() end where id = %s",
                         (page, vus, importes, plus_ancien, fini, i["id"]))
        if fini:
            return True
        time.sleep(config.IMPORT_PAUSE_S)
    return False


def prevenir_fin(import_id: int) -> None:
    """Import terminé : un e-mail à la personne qui l'a demandé et aux administrateurs, et une notification."""
    import emails
    import notifications
    with db.proprio() as conn:
        i = conn.execute("select i.*, h.nom from imports_historique i join hotels h on h.id = i.hotel_id where i.id = %s",
                         (import_id,)).fetchone()
        if not i or i["erreur"]:
            return
        e = etat(conn, i["hotel_id"])
        jusqu = f" jusqu'au {e['jusqu']:%d/%m/%Y}" if e and e.get("jusqu") else ""
        incomplet = " Le standard n'avait pas gardé d'appels plus anciens." if e and e.get("incomplet") else ""
        texte = (f"{i['importes']} appel(s) importé(s){jusqu}.{incomplet} Les statistiques, analyses et comptes rendus "
                 f"de ces périodes sont maintenant disponibles.")
        notifications.pour_organisation(conn, i["hotel_id"], "Historique des appels récupéré", texte,
                                        f"/h/{i['hotel_id']}/standard#historique", cle=f"historique-fin-{import_id}",
                                        roles=("administration", "integration"))
        adresses = {r["email"] for r in conn.execute(
            "select u.email from membres_hotel m join utilisateurs u on u.id = m.user_id "
            "where m.hotel_id = %s and 'administration' = any(m.roles::text[])", (i["hotel_id"],))}
        if i["demande_par"]:
            r = conn.execute("select email from utilisateurs where id = %s", (i["demande_par"],)).fetchone()
            if r:
                adresses.add(r["email"])
    for a in sorted(adresses):
        try:
            emails.notifier(a, f"L'historique des appels de {i['nom']} est récupéré",
                            f"Bonjour,\n\nL'import de l'historique ({CHOIX.get(i['jours'], str(i['jours']) + ' jours')}) est "
                            f"terminé : {texte}\n\n{config.URL}/h/{i['hotel_id']}", bouton="Voir les statistiques")
        except Exception:                                # noqa: BLE001 — l'import reste terminé
            log.exception("E-mail de fin d'import (organisation %s)", i["hotel_id"])


def avancer(budget_s: float | None = None) -> int:
    """Fait avancer les imports en cours pendant au plus budget_s secondes. Renvoie le nombre d'imports terminés."""
    budget_s = config.IMPORT_SECONDES if budget_s is None else budget_s
    fin = time.monotonic() + budget_s
    termines = 0
    with db.proprio() as conn:
        imports = conn.execute("select i.* from imports_historique i join pbx_connexions cx on cx.id = i.connexion_id "
                               "where i.termine_le is null and cx.archive_le is null and cx.secret_chiffre is not null "
                               "order by i.demande_le").fetchall()
    for i in imports:
        with db.proprio() as conn:
            cx = conn.execute("select * from pbx_connexions where id = %s", (i["connexion_id"],)).fetchone()
        try:
            while time.monotonic() < fin:
                if _lot(i, cx, 3):
                    termines += 1
                    log.info("Import de l'historique terminé (organisation %s)", i["hotel_id"])
                    prevenir_fin(i["id"])
                    break
                with db.proprio() as conn:
                    i = conn.execute("select * from imports_historique where id = %s", (i["id"],)).fetchone()
                if i["termine_le"]:
                    break
        except Exception as e:                           # noqa: BLE001 — réessayé au tour suivant
            log.warning("Import de l'historique (organisation %s) : %s", i["hotel_id"], e)
            with db.proprio() as conn:
                conn.execute("update imports_historique set erreur = %s, maj_le = now() where id = %s",
                             (str(e)[:300], i["id"]))
        if time.monotonic() >= fin:
            break
    return termines
