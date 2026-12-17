"""Noms affichés des téléphones dans les statistiques et les comptes rendus.

Par défaut, chaque téléphone apparaît sous le nom qu'il porte dans le standard (Yeastar). L'organisation
peut le renommer ; donner le même nom à plusieurs téléphones les regroupe (par exemple deux postes
« Réception »). Techniquement, ce nom est un « service » : les statistiques existantes regroupent par service.
"""
import re
from collections import defaultdict


def nom_par_defaut(numero, nom_yeastar) -> str:
    nom = re.sub(r"\s*<[^>]*>\s*$", "", nom_yeastar or "").strip()   # « Accueil<201> » → « Accueil »
    return nom[:60] or f"Poste {numero}"


def noms_postes(c, hotel_id) -> dict[str, dict]:
    """Numéro court → {nom affiché, genre} pour tous les téléphones de l'organisation, exclus compris (chambres,
    postes non suivis) : le nom choisi par l'organisation, sinon celui du standard, sinon « Poste N »."""
    return {r["numero"]: {"nom": r["service"] or nom_par_defaut(r["numero"], r["nom_yeastar"]), "genre": r["genre"] or "poste"}
            for r in c.execute("select p.numero, p.nom_yeastar, p.genre, s.nom service from postes p "
                               "left join services s on s.id = p.service_id where p.hotel_id = %s and p.valable_au is null "
                               "order by p.valable_du nulls first", (hotel_id,))}


def nom_technique(nom, numero=None) -> bool:
    """Vrai si le nom ne parle pas à un humain : « Poste 1001 », « 1001 », « 1001/SIP », « PJSIP-1001 », « ext 12 »…"""
    n = (nom or "").strip().lower()
    if not n or (numero and n in (str(numero).lower(), f"poste {str(numero).lower()}")):
        return True
    if re.fullmatch(r"(poste|ext(ension)?|tel|tél)?[\s._-]*\d+", n):
        return True
    return bool(re.search(r"\b(pj)?sip\b|\biax\d?\b|\btrunk\b", n.replace("/", " ").replace("_", " ")))


def service_pour(c, hotel_id, nom) -> int:
    """Le service qui porte ce nom dans l'organisation, créé s'il n'existe pas."""
    c.execute("insert into services (hotel_id, nom) values (%s, %s) on conflict (hotel_id, nom) do nothing",
              (hotel_id, nom))
    return c.execute("select id from services where hotel_id = %s and nom = %s", (hotel_id, nom)).fetchone()["id"]


def appliquer_noms(c, hotel_id, noms: dict) -> None:
    """noms : {id du poste: nom affiché}. Un téléphone seul à porter son nom garde son service (renommé),
    pour que son historique suive ; les noms partagés regroupent les téléphones."""
    actuels = {r["id"]: r["service_id"] for r in c.execute(
        "select id, service_id from postes where hotel_id = %s and valable_au is null", (hotel_id,))}
    groupes = defaultdict(list)
    for pid, nom in noms.items():
        if pid in actuels and nom:
            groupes[nom.strip()[:60]].append(pid)
    for nom, pids in groupes.items():
        existant = c.execute("select id from services where hotel_id = %s and nom = %s", (hotel_id, nom)).fetchone()
        sid = existant["id"] if existant else None
        if sid is None:
            anciens = {actuels[p] for p in pids if actuels[p]}
            if len(anciens) == 1:
                s0 = anciens.pop()
                if not any(sv == s0 and p not in pids for p, sv in actuels.items()):
                    c.execute("update services set nom = %s where id = %s", (nom, s0))
                    sid = s0
        if sid is None:
            sid = service_pour(c, hotel_id, nom)
        c.execute("update postes set service_id = %s where id = any(%s) and hotel_id = %s", (sid, pids, hotel_id))
        for p in pids:
            actuels[p] = sid
    nettoyer(c, hotel_id)


def nettoyer(c, hotel_id) -> None:
    """Les étapes déjà importées suivent les noms ; un nom qui ne sert plus à rien disparaît."""
    c.execute("update etapes e set service_id = p.service_id from postes p, appels a "
              "where a.id = e.appel_id and a.hotel_id = %s and e.poste_id = p.id and p.valable_au is null",
              (hotel_id,))
    c.execute("delete from services s where s.hotel_id = %s "
              "and not exists (select 1 from postes p where p.service_id = s.id) "
              "and not exists (select 1 from etapes e where e.service_id = s.id)", (hotel_id,))
    c.execute("delete from stats_cache where hotel_id = %s", (hotel_id,))
