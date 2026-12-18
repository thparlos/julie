"""Horaires d'ouverture d'un service (Réservations, Spa, Restaurant…), réglés une fois par l'équipe.

Saisie libre et lisible : « lun-ven 9h-21h ; sam 9h-17h30 », « tous les jours 10h-20h », « 12h-14h, 19h-22h ».
Stocké en JSON : {"1": [["09:00", "21:00"]], …, "7": []} (1 = lundi). Pas d'horaires = inconnus : on ne suppose rien."""
import re
from datetime import datetime, timedelta, time

JOURS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
NOMS = {"lun": 1, "lundi": 1, "mar": 2, "mardi": 2, "mer": 3, "mercredi": 3, "jeu": 4, "jeudi": 4,
        "ven": 5, "vendredi": 5, "sam": 6, "samedi": 6, "dim": 7, "dimanche": 7}
_HEURE = r"(\d{1,2})\s*(?:h|:)\s*(\d{2})?"
_PLAGE = re.compile(_HEURE + r"\s*(?:-|à|a)\s*" + _HEURE)


class HorairesIllisibles(ValueError):
    pass


def _hm(h, m) -> str:
    h, m = int(h), int(m or 0)
    if h > 24 or m > 59 or (h == 24 and m):
        raise HorairesIllisibles(f"Heure impossible : {h} h {m:02d}.")
    return f"{h:02d}:{m:02d}"


def _jours(txt: str) -> list[int]:
    txt = txt.strip().lower().replace(".", "")
    if not txt or txt in ("tous les jours", "tlj", "7j/7", "7 jours sur 7", "chaque jour"):
        return list(range(1, 8))
    res = []
    for morceau in re.split(r"\s*(?:,|et)\s*", txt):
        m = re.fullmatch(r"([a-zé]+)\s*(?:-|à|au)\s*([a-zé]+)", morceau)
        if m and m[1] in NOMS and m[2] in NOMS:
            a, b = NOMS[m[1]], NOMS[m[2]]
            res += list(range(a, b + 1)) if a <= b else list(range(a, 8)) + list(range(1, b + 1))
        elif morceau in NOMS:
            res.append(NOMS[morceau])
        else:
            raise HorairesIllisibles(f"Jour non reconnu : « {morceau} ».")
    return res


def lire(texte: str | None) -> dict | None:
    """Texte libre → horaires. Vide → None (horaires inconnus)."""
    texte = (texte or "").strip()
    if not texte:
        return None
    res = {str(j): [] for j in range(1, 8)}
    for partie in re.split(r"\s*[;\n]\s*", texte):
        if not partie:
            continue
        m = _PLAGE.search(partie)
        if not m:
            if re.search(r"ferm", partie, re.I):
                jours = _jours(re.sub(r"\s*:?\s*ferm\w*", "", partie, flags=re.I))
                for j in jours:
                    res[str(j)] = []
                continue
            raise HorairesIllisibles(f"Aucune plage horaire dans « {partie} » (exemple : lun-ven 9h-21h).")
        jours = _jours(partie[:m.start()].rstrip(" :"))
        plages = [(_hm(p[0], p[1]), _hm(p[2], p[3])) for p in _PLAGE.findall(partie)]
        for a, b in plages:
            if a >= b:
                raise HorairesIllisibles(f"Plage {a}-{b} : la fin doit être après le début.")
        for j in jours:
            res[str(j)] = [list(p) for p in plages]
    return res


def ecrire(h: dict | None) -> str:
    """Horaires → texte lisible, jours consécutifs identiques regroupés."""
    if not h:
        return ""
    groupes = []
    for j in range(1, 8):
        p = h.get(str(j)) or []
        if groupes and groupes[-1][2] == p:
            groupes[-1][1] = j
        else:
            groupes.append([j, j, p])
    if len(groupes) == 1 and groupes[0][2]:
        return "tous les jours " + _plages(groupes[0][2])
    res = []
    for a, b, p in groupes:
        jours = JOURS[a - 1] if a == b else f"{JOURS[a - 1]}-{JOURS[b - 1]}"
        res.append(f"{jours} {_plages(p) if p else 'fermé'}")
    return " ; ".join(res)


def _court(hm: str) -> str:
    h, m = hm.split(":")
    return f"{int(h)}h" + (m if m != "00" else "")


def _plages(p) -> str:
    return ", ".join(f"{_court(a)}-{_court(b)}" for a, b in p)


def ouvert(h: dict | None, quand: datetime) -> bool | None:
    """Le service est-il ouvert à cette heure (heure locale de l'hôtel) ? None si horaires inconnus."""
    if not h:
        return None
    hm = quand.strftime("%H:%M")
    return any(a <= hm < b for a, b in h.get(str(quand.isoweekday())) or [])


def prochaine_ouverture(h: dict | None, apres: datetime) -> datetime | None:
    """Le prochain moment où le service ouvre, strictement après « apres » (8 jours au plus)."""
    if not h:
        return None
    for k in range(8):
        jour = (apres + timedelta(days=k)).date()
        for a, _ in sorted(h.get(str(jour.isoweekday())) or []):
            t = datetime.combine(jour, time(*map(int, a.split(":"))))
            if t > apres:
                return t
    return None
