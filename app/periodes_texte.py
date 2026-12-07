"""Période écrite en toutes lettres dans une demande d'analyse : « du 1er juillet au 5 décembre », « entre le 01/07
et le 05/12/2026 », « depuis le 1er septembre », « en juillet 2026 », « pendant les vacances de la Toussaint »…

La période trouvée remplace le raccourci du formulaire (7 derniers jours par défaut) : CallPlot calcule alors les
chiffres exactement sur ces dates, puis l'IA les commente. Les fautes de frappe courantes sur les mois sont
tolérées (« décemebnre »). Sans année, on prend la période la plus récente qui n'est pas dans le futur.
"""
import difflib
import re
from datetime import date, datetime, timedelta

MOIS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
        "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12}
ABREGES = {"janv": 1, "fev": 2, "fevr": 2, "avr": 4, "juil": 7, "sept": 9, "oct": 10, "nov": 11, "dec": 12}
MAX_JOURS = 400

_ACCENTS = str.maketrans("éèêëàâäîïôöûüùç", "eeeeaaaiioouuuc")
_DATE = r"(?:(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+)?(\d{1,2})(?:er|ER|e)?\s*(?:([a-z]{3,12})\.?|/(\d{1,2}))(?:\s*/?\s*(\d{4}|\d{2}))?"
_PLAGE = re.compile(r"\b(?:du|entre\s+le|entre|de)\s+" + _DATE + r"\s+(?:au|et\s+le|et|a|jusqu'au|jusqu au)\s+" + _DATE)
_PLAGE_COURTE = re.compile(r"\b(?:du|entre\s+le|entre)\s+(\d{1,2})\s+(?:au|et\s+le|et)\s+" + _DATE)
_DEPUIS = re.compile(r"\b(?:depuis\s+le|depuis|a\s+partir\s+du|a\s+partir\s+de)\s+" + _DATE)
_MOIS_SEUL = re.compile(r"\b(?:en|sur|pour|mois\s+de|mois\s+d)\s+([a-z]{3,12})(?:\s+(\d{4}))?\b")


def _norm(texte: str) -> str:
    t = (texte or "").lower().translate(_ACCENTS)
    t = t.replace("’", "'").replace("1er", "1 ").replace("premier", "1")
    return re.sub(r"(\d)([a-z])", r"\1 \2", re.sub(r"\s+", " ", t))


def mois(mot: str | None) -> int | None:
    if not mot:
        return None
    m = mot.strip(".").lower()
    if m in MOIS:
        return MOIS[m]
    if m in ABREGES:
        return ABREGES[m]
    proche = difflib.get_close_matches(m, list(MOIS), n=1, cutoff=0.72)
    return MOIS[proche[0]] if proche and len(m) >= 4 else None


def _annee(a: str | None) -> int | None:
    if not a:
        return None
    a = int(a)
    return a + 2000 if a < 100 else a


def _date(j, mot, num, an) -> tuple[int, int, int | None] | None:
    m = mois(mot) if mot else (int(num) if num else None)
    if not m or not 1 <= m <= 12 or not 1 <= int(j) <= 31:
        return None
    return int(j), m, _annee(an)


def _construire(j, m, a) -> date | None:
    try:
        return date(a, m, j)
    except ValueError:
        return None


def extraire(texte: str, aujourd_hui: date | None = None) -> dict | None:
    """{"debut", "fin" (datetimes, fin exclue), "libelle"} ou None si aucune période claire n'est écrite."""
    auj = aujourd_hui or date.today()
    t = _norm(texte)
    trouve = None
    m = _PLAGE.search(t)
    courte = None if m else _PLAGE_COURTE.search(t)
    if courte:              # « du 3 au 9 novembre » : le premier jour prend le mois du second
        d2 = _date(*courte.groups()[1:])
        if d2 and 1 <= int(courte.group(1)) <= 31:
            fin_ = _construire(d2[0], d2[1], d2[2] or auj.year)
            if fin_ and d2[2] is None and fin_ > auj:
                d2 = (d2[0], d2[1], auj.year - 1)
            debut_ = _construire(int(courte.group(1)), d2[1], d2[2] or auj.year)
            fin_ = _construire(d2[0], d2[1], d2[2] or auj.year)
            if debut_ and fin_ and fin_ >= debut_:
                trouve = (debut_, fin_)
    if m:
        d1, d2 = _date(*m.groups()[:4]), _date(*m.groups()[4:])
        if d1 and d2:
            (j1, m1, a1), (j2, m2, a2) = d1, d2
            if a2 is None and a1 is None:
                a2 = auj.year
                fin = _construire(j2, m2, a2)
                if fin and fin > auj:
                    a2 -= 1
            a2 = a2 if a2 is not None else a1
            if a1 is None:
                a1 = a2 - 1 if (m1, j1) > (m2, j2) else a2
            elif d2[2] is None and (m2, j2) < (m1, j1):
                a2 = a1 + 1
            debut, fin = _construire(j1, m1, a1), _construire(j2, m2, a2)
            if debut and fin and fin >= debut:
                # « du 1er janvier au 6 décembre 2025 et la même période en 2026 » : la plus récente, l'autre sert
                # de comparaison (même période un an avant).
                autres = [int(x) for x in re.findall(r"\b(20\d\d)\b", t)]
                plus_recente = max([a for a in autres if a > fin.year] or [fin.year])
                ecart = plus_recente - fin.year
                if ecart:
                    d_, f_ = _construire(debut.day, debut.month, debut.year + ecart), _construire(fin.day, fin.month, fin.year + ecart)
                    if d_ and f_ and d_ <= auj:
                        debut, fin = d_, f_
                trouve = (debut, fin)
    if not trouve:
        m = _DEPUIS.search(t)
        if m:
            d1 = _date(*m.groups()[:4])
            if d1:
                j1, m1, a1 = d1
                if a1 is None:
                    a1 = auj.year if (m1, j1) <= (auj.month, auj.day) else auj.year - 1
                debut = _construire(j1, m1, a1)
                if debut and debut <= auj:
                    trouve = (debut, auj)
    if not trouve:
        for m in _MOIS_SEUL.finditer(t):
            n = mois(m.group(1)) if m.group(1) not in ("cours", "ce", "les", "la", "le", "une", "des") else None
            if n:
                a = _annee(m.group(2)) or (auj.year if n <= auj.month else auj.year - 1)
                debut = date(a, n, 1)
                fin = (date(a + (n == 12), n % 12 + 1, 1) - timedelta(days=1))
                if debut <= auj:
                    trouve = (debut, min(fin, auj))
                    break
    if not trouve:
        return None
    debut, fin = trouve
    if (fin - debut).days + 1 > MAX_JOURS:
        return None
    return {"debut": datetime.combine(debut, datetime.min.time()),
            "fin": datetime.combine(fin + timedelta(days=1), datetime.min.time()),
            "libelle": f"du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}"}


# ----------------------------------------------------------------- vacances scolaires écrites dans la demande
VACANCES = {"toussaint": ("toussaint",), "noel": ("noel", "fin d'annee", "fetes de fin"), "hiver": ("hiver", "fevrier", "ski"),
            "printemps": ("printemps", "paques", "avril"), "ete": ("ete", "grandes vacances", "estivales"),
            "ascension": ("ascension",)}
SANS_AMBIGUITE = {"toussaint", "noel", "paques", "grandes vacances", "ascension", "fetes de fin"}
LIBELLES_VACANCES = {"toussaint": "vacances de la Toussaint", "noel": "vacances de Noël", "hiver": "vacances d'hiver",
                     "printemps": "vacances de printemps", "ete": "vacances d'été", "ascension": "pont de l'Ascension"}


def cle_vacances(description: str) -> str | None:
    """« Vacances d'Été » (calendrier officiel) → « ete »."""
    d = _norm(description)
    for cle, mots in VACANCES.items():
        if any(m in d for m in mots[:1]):
            return cle
    return None


def vacances(texte: str) -> dict | None:
    """La demande parle-t-elle de vacances scolaires ? {"cle" (toussaint, noel… ou None), "zone", "annee", "libelle"}.
    « pendant les vacances de la Toussaint 2025 en zone A » → toussaint, A, 2025. Sans zone : toutes zones."""
    t = _norm(texte)
    if not re.search(r"\bvacances\b|\bconges scolaires\b|\bjours? feries?\b|\bpont de l'ascension\b", t):
        return None
    cle = None
    for k, mots in VACANCES.items():
        if any((m in SANS_AMBIGUITE and re.search(r"\b" + re.escape(m), t))
               or re.search(r"(vacances|conges|pont)[^.?!]{0,25}\b" + re.escape(m), t) for m in mots):
            cle = k
            break
    z = re.search(r"\bzone\s+([abc])\b", t)
    zone = z.group(1).upper() if z else ("Corse" if re.search(r"\bcorse\b", t) else "toutes")
    a = re.search(r"\b(?:vacances|conges|pont)[^.?!]{0,40}?\b(20\d\d)\b", t)
    return {"cle": cle, "zone": zone, "annee": int(a.group(1)) if a else None,
            "libelle": LIBELLES_VACANCES.get(cle) if cle else None}
