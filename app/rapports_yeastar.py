"""Rapports Yeastar des files d'attente et du menu vocal (call_report/detail), lus jour par jour.

Le journal des appels (CDR) ne dit pas combien de temps un client a attendu dans une file, ni quelle touche il a
pressée dans le menu vocal (choix du service, de la langue). Ces rapports le disent. Yeastar ne les donne que pour
un objet (une file, un menu) et un jour à la fois : chaque passage de la collecte lit quelques jours manquants,
du plus récent au plus ancien, jusqu'au plus vieil appel importé de l'organisation. Aujourd'hui est relu toutes
les 30 minutes, un jour terminé une fois pour toutes.
Chaque ligne est reliée à l'appel du journal (même appelant à quelques minutes près). Le numéro de l'appelant
n'est jamais gardé : seulement son empreinte, comme pour les appels.
"""
import hashlib
import logging
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import collecte
import config
import db
import securite
import yeastar

log = logging.getLogger("julie.rapports")
MAX_DEMANDES = 120              # demandes par passage, toutes connexions confondues
PAUSE_S = 0.3
RELIRE_AUJOURDHUI = timedelta(minutes=30)
ATTENTE_APRES_ERREUR = timedelta(hours=6)
FORMATS_HEURE = ("%Y/%m/%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                 "%Y/%m/%d %I:%M:%S %p", "%d/%m/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M:%S %p")
TYPES = {"file": "queueperformance", "menu": "ivr"}


def _entier(v):
    return collecte.entier(v)


def heure_ligne(ligne: dict, jour: date, fuseau: str) -> datetime | None:
    """Heure locale d'une ligne de rapport : `timestamp` (secondes) si présent, sinon `time` au format du standard."""
    ts = _entier(ligne.get("timestamp"))
    if ts and ts > 10**9:
        if ts > 10**12:
            ts //= 1000
        return datetime.fromtimestamp(ts, ZoneInfo(fuseau)).replace(tzinfo=None)
    t = str(ligne.get("time") or "").strip()
    for f in FORMATS_HEURE:
        try:
            d = datetime.strptime(t, f)
        except ValueError:
            continue
        if d.date() == jour:
            return d
    return None


def _cle(genre, ligne, objet) -> str:
    if ligne.get("id") not in (None, ""):
        return f"{genre}:{objet}:{ligne['id']}"
    brut = "|".join(str(ligne.get(k) or "") for k in ("time", "timestamp", "call_from", "agent_num", "press", "status"))
    return f"{genre}:{objet}:" + hashlib.sha1(brut.encode()).hexdigest()[:20]


def _appel(conn, hotel_id, empreinte, quand) -> int | None:
    if not empreinte or not quand:
        return None
    r = conn.execute("select id from appels where hotel_id = %s and origine_empreinte = %s "
                     "and debut between %s and %s order by abs(extract(epoch from debut - %s)) limit 1",
                     (hotel_id, empreinte, quand - timedelta(minutes=3), quand + timedelta(minutes=3), quand)).fetchone()
    return r["id"] if r else None


def enregistrer(conn, cx, obj, jour, lignes, fuseau) -> int:
    n = 0
    for l in lignes:
        quand = heure_ligne(l, jour, fuseau)
        emp = securite.empreinte_numero(collecte.numero(l.get("call_from")))
        appel_id = _appel(conn, obj["hotel_id"], emp, quand)
        if obj["genre"] == "file":
            conn.execute(
                "insert into passages_files (hotel_id, connexion_id, cle, file_numero, agent_numero, debut, origine_empreinte, "
                "statut, attente_s, conversation_s, maintien_s, resultat, appel_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "on conflict (connexion_id, cle) do update set statut = excluded.statut, attente_s = excluded.attente_s, "
                "conversation_s = excluded.conversation_s, maintien_s = excluded.maintien_s, resultat = excluded.resultat, "
                "agent_numero = excluded.agent_numero, appel_id = coalesce(excluded.appel_id, passages_files.appel_id)",
                (obj["hotel_id"], cx["id"], _cle("file", l, obj["numero"]), obj["numero"],
                 collecte.numero(l.get("agent_num") or l.get("agent_name")) if (l.get("agent_num") or l.get("agent_name")) else None,
                 quand, emp, str(l.get("status") or "").lower() or None, _entier(l.get("ring_duration")),
                 _entier(l.get("talk_duration")), _entier(l.get("hold_duration")),
                 str(l.get("process_result") or l.get("reason") or "")[:120] or None, appel_id))
        else:
            conn.execute(
                "insert into choix_menus (hotel_id, connexion_id, cle, menu_numero, debut, origine_empreinte, touche, "
                "destination, destination_genre, duree_s, appel_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "on conflict (connexion_id, cle) do update set touche = excluded.touche, destination = excluded.destination, "
                "destination_genre = excluded.destination_genre, duree_s = excluded.duree_s, "
                "appel_id = coalesce(excluded.appel_id, choix_menus.appel_id)",
                (obj["hotel_id"], cx["id"], _cle("menu", l, obj["numero"]), obj["numero"], quand, emp,
                 str(l.get("press") or "")[:10] or None, collecte._anonyme(l.get("destination") or l.get("dst_num")),
                 str(l.get("destination_type") or "")[:40] or None, _entier(l.get("opr_duration")), appel_id))
        n += 1
    return n


def jours_a_lire(conn, cx, obj, aujourd_hui: date, maintenant: datetime) -> list[date]:
    """Jours manquants pour un objet, du plus récent au plus ancien, jusqu'au plus vieil appel importé."""
    r = conn.execute("select min(debut)::date d from appels where hotel_id = %s and connexion_id = %s",
                     (obj["hotel_id"], cx["id"])).fetchone()
    premier = r["d"] or aujourd_hui
    faits = {x["jour"]: x for x in conn.execute(
        "select jour, erreur, maj_le at time zone %s maj from rapports_jours "
        "where connexion_id = %s and genre = %s and objet = %s",
        (obj.get("fuseau") or "Europe/Paris", cx["id"], obj["genre"], obj["numero"]))}
    res, j = [], aujourd_hui
    while j >= premier:
        f = faits.get(j)
        maj = f["maj"] if f else None
        if f is None or f["erreur"]:
            res.append(j)
        elif j == aujourd_hui and maj and maintenant - maj >= RELIRE_AUJOURDHUI:
            res.append(j)
        elif j < aujourd_hui and maj and maj < datetime.combine(j + timedelta(days=1), datetime.min.time()):
            res.append(j)                # lu avant la fin de la journée : on relit une dernière fois
        j -= timedelta(days=1)
    return res


def passage(max_demandes: int = MAX_DEMANDES, pause_s: float = PAUSE_S) -> dict:
    res = {"demandes": 0, "lignes": 0, "erreurs": 0}
    with db.proprio() as conn:
        connexions = conn.execute("select * from pbx_connexions where connecte_le is not null and secret_chiffre is not null "
                                  "and archive_le is null").fetchall()
    for cx in connexions:
        if res["demandes"] >= max_demandes:
            break
        if cx.get("rapports_erreur") and cx.get("rapports_maj_le") and \
                datetime.now(cx["rapports_maj_le"].tzinfo) - cx["rapports_maj_le"] < ATTENTE_APRES_ERREUR:
            continue
        with db.proprio() as conn:
            objets = conn.execute("select p.hotel_id, p.numero, p.genre, p.yeastar_id, h.fuseau from postes p "
                                  "join hotels h on h.id = p.hotel_id where p.connexion_id = %s and p.valable_au is null "
                                  "and not p.exclu and p.genre in ('file', 'menu') order by p.genre, p.numero",
                                  (cx["id"],)).fetchall()
        if not objets:
            continue
        client = collecte.client(cx)
        fmt = cx.get("rapports_format")
        for obj in objets:
            fuseau = obj["fuseau"] or "Europe/Paris"
            maintenant = datetime.now(ZoneInfo(fuseau)).replace(tzinfo=None)
            with db.proprio() as conn:
                jours = jours_a_lire(conn, cx, obj, maintenant.date(), maintenant)
            for jour in jours:
                if res["demandes"] >= max_demandes:
                    break
                params = ({"queue_num": obj["numero"], "queue_id_list": obj["yeastar_id"] or ""} if obj["genre"] == "file"
                          else {"ivr_num": obj["numero"]})
                res["demandes"] += 1
                try:
                    lignes, fmt = client.rapport(TYPES[obj["genre"]], jour, fmt, **params)
                except yeastar.ErreurYeastar as e:
                    res["erreurs"] += 1
                    with db.proprio() as conn:
                        conn.execute("insert into rapports_jours (connexion_id, genre, objet, jour, erreur) values (%s,%s,%s,%s,%s) "
                                     "on conflict (connexion_id, genre, objet, jour) do update set erreur = excluded.erreur, maj_le = now()",
                                     (cx["id"], obj["genre"], obj["numero"], jour, str(e)[:300]))
                        conn.execute("update pbx_connexions set rapports_erreur = %s, rapports_maj_le = now() where id = %s",
                                     (f"{e} [détail : {getattr(e, 'technique', '')}]"[:500], cx["id"]))
                    log.warning("Rapports Yeastar (connexion %s, %s %s, %s) : %s", cx["id"], obj["genre"], obj["numero"], jour, e)
                    break                 # le standard refuse : on réessaiera plus tard
                with db.proprio() as conn:
                    n = enregistrer(conn, cx, obj, jour, lignes, fuseau)
                    conn.execute("insert into rapports_jours (connexion_id, genre, objet, jour, lignes) values (%s,%s,%s,%s,%s) "
                                 "on conflict (connexion_id, genre, objet, jour) do update set lignes = excluded.lignes, "
                                 "erreur = null, maj_le = now()", (cx["id"], obj["genre"], obj["numero"], jour, n))
                    conn.execute("update pbx_connexions set rapports_format = %s, rapports_erreur = null, rapports_maj_le = now() "
                                 "where id = %s", (fmt, cx["id"]))
                res["lignes"] += n
                if pause_s:
                    time.sleep(pause_s)
    return res


def etat(c, hotel_id) -> dict:
    """Pour la page Intégrations : files et menus suivis, jours lus, dernière erreur."""
    r = c.execute("select count(distinct (j.genre, j.objet)) objets, count(*) filter (where j.erreur is null) jours, "
                  "min(j.jour) filter (where j.erreur is null) depuis, max(cx.rapports_erreur) erreur "
                  "from postes p join pbx_connexions cx on cx.id = p.connexion_id "
                  "left join rapports_jours j on j.connexion_id = p.connexion_id and j.genre = p.genre and j.objet = p.numero "
                  "where p.hotel_id = %s and p.valable_au is null and not p.exclu and p.genre in ('file', 'menu') "
                  "and cx.archive_le is null", (hotel_id,)).fetchone()
    suivis = c.execute("select count(*) n from postes where hotel_id = %s and valable_au is null and not exclu "
                       "and genre in ('file', 'menu')", (hotel_id,)).fetchone()["n"]
    return {**r, "suivis": suivis}


def configuration_du_jour(max_connexions: int = 5) -> int:
    """Relit l'organisation du standard (files, groupes, menus, routes) une fois par jour et par connexion."""
    import structure
    n = 0
    with db.proprio() as conn:
        connexions = conn.execute("select * from pbx_connexions where connecte_le is not null and secret_chiffre is not null "
                                  "and archive_le is null and (config_maj_le is null or config_maj_le < now() - interval '1 day') "
                                  "order by config_maj_le nulls first limit %s", (max_connexions,)).fetchall()
    for cx in connexions:
        try:
            structure.synchroniser(db.proprio, cx, collecte.client(cx))
            n += 1
        except Exception as e:                           # noqa: BLE001 — réessayé le lendemain
            log.warning("Organisation du standard (connexion %s) : %s", cx["id"], e)
            with db.proprio() as conn:
                conn.execute("update pbx_connexions set config_maj_le = now(), config_erreur = %s where id = %s",
                             (str(e)[:500], cx["id"]))
    return n
