"""Vacances scolaires (zones A, B, C, Corse) et jours fériés, pour comparer l'activité pendant et hors vacances.

Sources publiques, relues une fois par semaine par la collecte (rien n'est demandé au standard) :
  - calendrier scolaire officiel : data.education.gouv.fr, jeu « fr-en-calendrier-scolaire » ;
  - jours fériés de métropole : calendrier.api.gouv.fr.
Un jour de vacances va du premier jour sans classe au jour de la reprise exclu. Rien n'est à régler : la personne
écrit dans sa demande « pendant les vacances de la Toussaint » (et au besoin « zone A ») ; sans zone, un jour
compte comme vacances dès qu'au moins une zone de métropole est en vacances.
Les chiffres pendant / hors vacances sont calculés par CallPlot (bilan.py) ; l'IA ne fait que les commenter.
"""
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

import db

log = logging.getLogger("julie.calendrier")
URL_VACANCES = ("https://data.education.gouv.fr/api/explore/v2.1/catalog/datasets/fr-en-calendrier-scolaire/"
                "exports/json")
URL_FERIES = "https://calendrier.api.gouv.fr/jours-feries/metropole.json"
ZONES = {"toutes": "Toutes zones", "A": "Zone A", "B": "Zone B", "C": "Zone C", "Corse": "Corse"}
METROPOLE = ("A", "B", "C")
PARIS = ZoneInfo("Europe/Paris")
_transport = None                      # tests : transport httpx simulé


def _jour(valeur, debut: bool) -> date | None:
    """Date ISO du calendrier → premier jour de vacances (début) ou jour de reprise (fin), heure de Paris.
    Le début est souvent « vendredi soir après la classe » : il compte à partir du lendemain."""
    if not valeur:
        return None
    try:
        d = datetime.fromisoformat(str(valeur).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo:
        d = d.astimezone(PARIS)
    if debut and (d.hour, d.minute) >= (12, 0):
        return d.date() + timedelta(days=1)
    return d.date()


def _zone(texte) -> str | None:
    t = str(texte or "").strip()
    if t.lower().startswith("zone "):
        z = t[5:].strip().upper()
        return z if z in METROPOLE else None
    return "Corse" if t.lower() == "corse" else None


def mettre_a_jour(http: httpx.Client | None = None, force: bool = False) -> dict:
    """Recharge les deux calendriers s'ils ont plus de 7 jours. Renvoie {"vacances", "feries", "erreur"}."""
    res = {"vacances": 0, "feries": 0, "erreur": None}
    with db.proprio() as c:
        etat = {r["nom"]: r for r in c.execute("select nom, maj_le from calendriers")}
    frais = lambda nom: etat.get(nom) and etat[nom]["maj_le"] and \
        datetime.now(etat[nom]["maj_le"].tzinfo) - etat[nom]["maj_le"] < timedelta(days=7)
    client = http or httpx.Client(timeout=30, transport=_transport, headers={"User-Agent": "CallPlot calendrier"})
    try:
        if force or not frais("vacances"):
            try:
                r = client.get(URL_VACANCES, params={"select": "description,population,start_date,end_date,zones,annee_scolaire",
                                                     "where": "start_date >= '2018-01-01'"})
                r.raise_for_status()
                lignes = r.json()
                if isinstance(lignes, dict):
                    lignes = lignes.get("results") or []
                periodes = {}
                for l in lignes:
                    z = _zone(l.get("zones"))
                    if not z or str(l.get("population") or "-").lower().startswith("enseignant"):
                        continue
                    d, f = _jour(l.get("start_date"), True), _jour(l.get("end_date"), False)
                    if d and f and f > d:
                        periodes[(z, str(l.get("description") or "Vacances").strip(), d)] = (f, l.get("annee_scolaire"))
                with db.proprio() as c:
                    for (z, desc, d), (f, annee) in periodes.items():
                        c.execute("insert into vacances_scolaires (zone, description, annee_scolaire, debut, fin) "
                                  "values (%s, %s, %s, %s, %s) on conflict (zone, description, debut) do update "
                                  "set fin = excluded.fin, annee_scolaire = excluded.annee_scolaire", (z, desc, annee, d, f))
                    c.execute("insert into calendriers (nom, maj_le, erreur) values ('vacances', now(), null) "
                              "on conflict (nom) do update set maj_le = now(), erreur = null")
                res["vacances"] = len(periodes)
            except (httpx.HTTPError, ValueError, TypeError) as e:
                res["erreur"] = f"Calendrier scolaire indisponible ({type(e).__name__})."
                with db.proprio() as c:
                    c.execute("insert into calendriers (nom, erreur) values ('vacances', %s) "
                              "on conflict (nom) do update set erreur = excluded.erreur", (res["erreur"],))
        if force or not frais("feries"):
            try:
                r = client.get(URL_FERIES)
                r.raise_for_status()
                jours = r.json()
                with db.proprio() as c:
                    for j, nom in (jours or {}).items():
                        c.execute("insert into jours_feries (jour, nom) values (%s, %s) on conflict (jour) do update "
                                  "set nom = excluded.nom", (date.fromisoformat(j), str(nom)[:80]))
                    c.execute("insert into calendriers (nom, maj_le, erreur) values ('feries', now(), null) "
                              "on conflict (nom) do update set maj_le = now(), erreur = null")
                res["feries"] = len(jours or {})
            except (httpx.HTTPError, ValueError, TypeError, AttributeError) as e:
                res["erreur"] = (res["erreur"] or "") + f" Jours fériés indisponibles ({type(e).__name__})."
    finally:
        if http is None:
            client.close()
    return res


def periodes(c, zone: str, debut: date, fin: date) -> list[dict]:
    """Périodes de vacances qui touchent [debut, fin[ pour la zone : [{nom, debut, fin}] (fin exclue).
    « toutes » : union des zones A, B et C (une période par description, de la première zone à partir
    à la dernière à rentrer)."""
    if zone == "aucune":
        return []
    zones = list(METROPOLE) if zone == "toutes" else [zone]
    lignes = c.execute("select zone, description, annee_scolaire, debut, fin from vacances_scolaires "
                       "where zone = any(%s) and fin > %s and debut < %s order by debut", (zones, debut, fin)).fetchall()
    groupes = {}
    for l in lignes:
        cle = (l["description"], l["annee_scolaire"])
        g = groupes.setdefault(cle, {"nom": l["description"], "annee": l["annee_scolaire"], "debut": l["debut"],
                                     "fin": l["fin"], "zones": []})
        g["debut"], g["fin"] = min(g["debut"], l["debut"]), max(g["fin"], l["fin"])
        g["zones"].append(l["zone"])
    return sorted(groupes.values(), key=lambda g: g["debut"])


def jours_de_vacances(c, zone: str, debut: date, fin: date) -> dict[date, str]:
    """{jour: nom des vacances} pour chaque jour de vacances de [debut, fin[ (au moins une zone si « toutes »)."""
    if zone == "aucune":
        return {}
    zones = list(METROPOLE) if zone == "toutes" else [zone]
    res = {}
    for l in c.execute("select description, debut, fin from vacances_scolaires where zone = any(%s) "
                       "and fin > %s and debut < %s", (zones, debut, fin)):
        j = max(l["debut"], debut)
        while j < min(l["fin"], fin):
            res.setdefault(j, l["description"])
            j += timedelta(days=1)
    return res


def feries(c, debut: date, fin: date) -> dict[date, str]:
    return {r["jour"]: r["nom"] for r in c.execute("select jour, nom from jours_feries where jour >= %s and jour < %s",
                                                    (debut, fin))}


def disponible(c) -> bool:
    return bool(c.execute("select exists (select 1 from vacances_scolaires) e").fetchone()["e"])


def periode_nommee(c, cle: str, zone: str = "toutes", annee: int | None = None, aujourd_hui: date | None = None) -> dict | None:
    """« toussaint » → les dernières vacances de la Toussaint déjà commencées (ou celles de l'année citée), toutes zones
    réunies si zone = « toutes ». {"debut", "fin" (datetimes, fin exclue), "libelle", "nom"} ou None."""
    import periodes_texte
    auj = aujourd_hui or date.today()
    candidates = [p for p in periodes(c, zone, date(2000, 1, 1), date(2100, 1, 1))
                  if periodes_texte.cle_vacances(p["nom"]) == cle and p["debut"] <= auj]
    if annee:
        candidates = [p for p in candidates if p["debut"].year == annee] or \
                     [p for p in candidates if (p["fin"] - timedelta(days=1)).year == annee]
    if not candidates:
        return None
    p = max(candidates, key=lambda x: x["debut"])
    fin = min(p["fin"], auj + timedelta(days=1))
    zones = "toutes zones" if zone == "toutes" else ZONES.get(zone, zone).lower()
    return {"debut": datetime.combine(p["debut"], datetime.min.time()), "fin": datetime.combine(fin, datetime.min.time()),
            "nom": p["nom"], "libelle": f"{p['nom'].lower()} {p['debut'].year} ({zones}) : du {p['debut']:%d/%m/%Y} au "
                                         f"{fin - timedelta(days=1):%d/%m/%Y}"}


def periode_de_la_demande(c, texte: str, aujourd_hui: date) -> dict | None:
    """Période écrite dans une demande : vacances nommées (« pendant les vacances de la Toussaint », « zone A »,
    « 2025 ») ou dates (« du 1er juillet au 5 décembre », « en juillet »). None si rien de clair."""
    import periodes_texte
    v = periodes_texte.vacances(texte)
    if v and v["cle"]:
        if not disponible(c):
            try:
                mettre_a_jour(force=True)
            except Exception:                            # noqa: BLE001 — sans calendrier, on passe aux dates
                log.exception("Chargement du calendrier scolaire")
        p = periode_nommee(c, v["cle"], v["zone"], v["annee"], aujourd_hui)
        if p:
            return p
    return periodes_texte.extraire(texte, aujourd_hui)
