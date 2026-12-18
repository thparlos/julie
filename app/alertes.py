"""Alertes : CallPlot surveille les appels en continu et prévient quand quelque chose sort de l'ordinaire.

Toutes les 10 minutes (boucle de collecte), pour chaque organisation dont le standard reçoit des appels depuis
au moins deux semaines :
- chaque alerte active compare la situation du moment au même jour et aux mêmes heures des 8 semaines précédentes ;
- une alerte vue une fois devient « candidate » ; vue encore au passage suivant (10 minutes plus tard), elle est
  ouverte et notifiée (cloche, e-mail avec le PDF) : une seule mesure anormale ne dérange personne ;
- quand la situation revient à la normale deux passages de suite, l'alerte est résolue et on le dit.
Garde-fous : volume minimum avant de conclure, pas d'e-mail entre 21 h et 7 h (envoyé au réveil), au plus un e-mail
par alerte et par jour, adresses extérieures limitées aux alertes graves si on le souhaite.

Activées par défaut (décision du 15 décembre 2026) : standard muet, chute du décroché, appels perdus en hausse,
clients qui rappellent sans réponse ; sujet inhabituel et attente sont proposés éteints.
"""
import json
import logging
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import config
import db
import emails
import notifications as notif
import stats
import synthese

log = logging.getLogger("julie.alertes")

INTERVALLE = 600            # secondes entre deux vérifications
CONFIRMATION = timedelta(minutes=9)
SEMAINES = 8
MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
JOURS = synthese.JOURS

SENSIBILITES = {"sensible": "Sensible", "normale": "Normale", "gros_ecarts": "Seulement les gros écarts"}
TYPES = {   # nom, description, actif par défaut, e-mail par défaut, libellés de sensibilité particuliers
    "standard_muet": ("Le standard ne reçoit plus d'appels",
                      "Aucun appel alors qu'il y en a d'habitude : standard déconnecté, ligne coupée, renvoi cassé.",
                      True, True, {"sensible": "Dès 1 h sans appel", "normale": "Dès 2 h sans appel",
                                   "gros_ecarts": "Dès 3 h sans appel"}),
    "decroche": ("Un téléphone décroche beaucoup moins que d'habitude",
                 "Taux de décroché sous l'objectif et nettement sous sa fourchette habituelle depuis quelques heures.",
                 True, True, None),
    "perdus": ("Les appels perdus s'envolent", "Nettement plus d'appels perdus qu'un même jour habituel.", True, False, None),
    "rappels": ("Des clients rappellent sans avoir personne",
                "Plusieurs clients ont appelé 2 fois ou plus dans la journée sans être jamais décrochés.",
                True, False, {"sensible": "Dès 2 clients", "normale": "Dès 3 clients", "gros_ecarts": "Dès 5 clients"}),
    "sujet": ("Un sujet inhabituel apparaît dans les conversations",
              "Un sujet nouveau ou en forte hausse, ou une question qui reste sans réponse (analyse des conversations).",
              False, False, None),
    "attente": ("L'attente avant décroché s'allonge",
                "Vos clients attendent nettement plus longtemps que d'habitude avant qu'on leur réponde.", False, False, None),
}
ORDRE = list(TYPES)
INDICATEURS = {"decroche": "taux de décroché", "perdus": "appels perdus", "attente": "attente avant décroché",
               "volume": "appels reçus", "rappels": "clients qui rappellent sans réponse", "sujet": "sujet d'appel"}


def libelles_sensibilite(type_: str) -> dict:
    return (TYPES.get(type_, (None,) * 5)[4]) or SENSIBILITES


def libelle_jour(d) -> str:
    return f"{d.day} {MOIS[d.month - 1]}"


def _h(d) -> str:
    return f"{d.hour} h" + (f" {d.minute:02d}" if d.minute else "")


# ----------------------------------------------------------------- réglages et destinataires
def initialiser(c, hid) -> None:
    """Crée les réglages, les 6 alertes par défaut et rien d'autre ; sans effet si c'est déjà fait."""
    nouveau = c.execute("insert into alertes_reglages (hotel_id) values (%s) on conflict do nothing", (hid,)).rowcount
    for t, (_, _, actif, email, _) in TYPES.items():
        c.execute("insert into alertes_regles (hotel_id, type, actif, email) values (%s, %s, %s, %s) "
                  "on conflict (hotel_id, type) where type <> 'sur_mesure' do nothing", (hid, t, actif, email))
    if nouveau:
        log.info("Alertes activées par défaut pour %s", hid)


def reglages(c, hid) -> dict:
    initialiser(c, hid)
    return c.execute("select * from alertes_reglages where hotel_id = %s", (hid,)).fetchone()


def regles(c, hid) -> list[dict]:
    initialiser(c, hid)
    lignes = c.execute("select * from alertes_regles where hotel_id = %s order by cree_le, id", (hid,)).fetchall()
    return sorted(lignes, key=lambda r: (r["type"] == "sur_mesure", ORDRE.index(r["type"]) if r["type"] in ORDRE else 0, r["id"]))


def destinataires(c, hid) -> list[dict]:
    """Membres (Administration ou Consultation) avec leur choix, ou le choix par défaut : cloche pour tous, e-mail pour
    l'administration. Puis les adresses extérieures."""
    lignes = {r["utilisateur_id"]: r for r in c.execute(
        "select * from alertes_destinataires where hotel_id = %s and utilisateur_id is not null", (hid,))}
    res = []
    for m in c.execute("select u.id, u.nom, u.email, m.roles::text[] roles from membres_hotel m join utilisateurs u on u.id = m.user_id "
                       "where m.hotel_id = %s and m.roles::text[] && array['administration', 'consultation'] "
                       "order by 'administration' = any(m.roles::text[]) desc, u.nom, u.email", (hid,)):
        admin = "administration" in m["roles"]
        r = lignes.get(m["id"])
        res.append({"id": r["id"] if r else None, "utilisateur_id": m["id"], "nom": m["nom"] or m["email"], "email": m["email"],
                    "role": "Administration" if admin else "Consultation", "cloche": r["cloche"] if r else True,
                    "par_email": r["par_email"] if r else admin, "cibles": list(r["cibles"]) if r else [],
                    "graves_seulement": r["graves_seulement"] if r else False, "externe": False})
    for r in c.execute("select * from alertes_destinataires where hotel_id = %s and email is not null order by id", (hid,)):
        res.append({"id": r["id"], "utilisateur_id": None, "nom": r["email"], "email": r["email"], "role": "Extérieur",
                    "cloche": False, "par_email": r["par_email"], "cibles": list(r["cibles"]),
                    "graves_seulement": r["graves_seulement"], "externe": True})
    return res


def choix_membre(c, hid, uid, **v) -> None:
    c.execute("insert into alertes_destinataires (hotel_id, utilisateur_id, cloche, par_email, cibles, graves_seulement) "
              "values (%s, %s, %s, %s, %s, %s) on conflict (hotel_id, utilisateur_id) where utilisateur_id is not null "
              "do update set cloche = excluded.cloche, par_email = excluded.par_email, cibles = excluded.cibles, "
              "graves_seulement = excluded.graves_seulement",
              (hid, uid, v["cloche"], v["par_email"], v.get("cibles") or [], v.get("graves_seulement", False)))


# ----------------------------------------------------------------- alertes sur mesure
def _sans_accents(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")


def comprendre(texte: str, telephones: list[str]) -> dict | None:
    """« Préviens-moi si les Réservations passent sous 80 % de décroché » → {indicateur, comparaison, seuil, mot,
    fenetre, cibles}. None si la phrase n'est pas comprise."""
    s = _sans_accents(texte.lower())
    cibles = [t for t in telephones if _sans_accents(t.lower()) in s or _sans_accents(t.lower()).rstrip("s") in s]
    nombre = re.search(r"(\d+(?:[.,]\d+)?)\s*(%|pour ?cent|s\b|sec|secondes?|min|minutes?)?", s)
    seuil = float(nombre.group(1).replace(",", ".")) if nombre else None
    unite = (nombre.group(2) or "") if nombre else ""
    if unite.startswith("min"):
        seuil, unite = (seuil or 0) * 60, "s"
    fenetre = "4h" if re.search(r"matin|apres.midi|soir|en une heure|dans l.heure|d.affilee", s) else "jour"
    sous = bool(re.search(r"\bsous\b|moins de|en dessous|inferieur|descend|tombe|baisse", s))
    regle = None
    m_sujet = re.search(r"(?:appelle|appellent|appel|parle|parlent|demande|demandent|question)s? (?:pour|de|d'|sur|a propos d[eu']?|au sujet d[eu']?)\s*(?:une?|la|le|les|des|du|l')?\s*(.+)$", s)
    if re.search(r"decroch|repond|taux", s) and seuil is not None:
        regle = {"indicateur": "decroche", "comparaison": "sous" if sous or "%" in unite else "dessus", "seuil": seuil}
        if not re.search(r"dessus|plus de|superieur", s):
            regle["comparaison"] = "sous"
    elif re.search(r"rappel", s):
        regle = {"indicateur": "rappels", "comparaison": "dessus", "seuil": seuil or 3}
    elif re.search(r"attente|attend", s) and seuil is not None:
        regle = {"indicateur": "attente", "comparaison": "dessus", "seuil": seuil}
    elif re.search(r"rate|manque|perdu|perd|sans reponse|loupe", s) and seuil is not None:
        regle = {"indicateur": "perdus", "comparaison": "dessus", "seuil": seuil}
    elif m_sujet and len(m_sujet.group(1).strip()) >= 3:
        mot = re.sub(r"[^\w' -]", "", m_sujet.group(1)).strip()[:60]
        regle = {"indicateur": "sujet", "comparaison": "dessus", "seuil": seuil or 1, "mot": mot}
    elif re.search(r"appels?|volume", s) and seuil is not None:
        regle = {"indicateur": "volume", "comparaison": "sous" if sous else "dessus", "seuil": seuil}
    if not regle:
        return None
    if regle["indicateur"] in ("decroche",) and not (0 < regle["seuil"] <= 100):
        return None
    regle["seuil"] = round(regle["seuil"])
    regle["fenetre"] = fenetre
    regle["cibles"] = cibles[:5]
    return regle


def decrire(regle: dict, cibles=()) -> str:
    """Phrase qui dit ce que l'alerte surveille (pour la confirmation et la page)."""
    ou = f" ({', '.join(cibles)})" if cibles else ""
    quand = "sur 4 heures" if regle.get("fenetre") == "4h" else "dans la journée"
    i, v = regle["indicateur"], regle["seuil"]
    if i == "decroche":
        return f"Taux de décroché {'sous' if regle['comparaison'] == 'sous' else 'au-dessus de'} {v} %{ou}, {quand}"
    if i == "perdus":
        return f"Plus de {v} appels perdus{ou} {quand}"
    if i == "attente":
        return f"Attente avant décroché au-delà de {v} s en moyenne{ou}, {quand}"
    if i == "rappels":
        return f"{v} clients ou plus qui rappellent sans avoir personne{ou}, {quand}"
    if i == "volume":
        return f"{'Moins' if regle['comparaison'] == 'sous' else 'Plus'} de {v} appels reçus{ou} {quand}"
    return f"Un appel parle de « {regle.get('mot')} »{ou}, {quand}" if v <= 1 else \
        f"{v} appels ou plus parlent de « {regle.get('mot')} »{ou}, {quand}"


# ----------------------------------------------------------------- mesures
def _garde(L, cible):
    return L if not cible else [a for a in L if any(stats.groupe(e) == cible for e in a["legs"])]


def _dans(L, debut, fin):
    return [a for a in L if a["debut"] and debut <= a["debut"] < fin]


def _perdus(L):
    return [a for a in L if not stats.decroche(a) and stats.issue(a) != "Messagerie"]


def _rappels(L):
    """Empreintes qui ont appelé 2 fois ou plus sans jamais être décrochées."""
    par = defaultdict(list)
    for a in L:
        if a["origine_empreinte"]:
            par[a["origine_empreinte"]].append(a)
    return [k for k, v in par.items() if len(v) >= 2 and not any(stats.decroche(a) for a in v)]


def _attente(L):
    v = [x for x in (stats.attente_decroche(a) for a in L if stats.decroche(a)) if x is not None]
    return (sum(v) / len(v), len(v)) if v else (None, 0)


class Fenetres:
    """Les appels du jour et des 8 mêmes jours précédents, jusqu'à la même heure (heure locale)."""

    def __init__(self, c, hid, maintenant, types):
        self.maintenant = maintenant
        self.minuit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
        debut = min(self.minuit, maintenant - timedelta(hours=6))
        self.jours = []          # [(décalage, appels)] ; 0 = aujourd'hui
        for k in range(SEMAINES + 1):
            d = timedelta(weeks=k)
            self.jours.append(stats.charger(c, hid, debut - d, maintenant - d, types))

    def periode(self, k, debut, fin, cible=None):
        d = timedelta(weeks=k)
        return _garde(_dans(self.jours[k], debut - d, fin - d), cible)

    def histoire(self, debut, fin, cible=None):
        return [self.periode(k, debut, fin, cible) for k in range(1, SEMAINES + 1)]


def _serie_semaines(F, debut, fin, mesure, cible=None):
    """Valeur de la mesure sur la même fenêtre des 8 semaines précédentes puis aujourd'hui, avec les dates."""
    vals, labels = [], []
    for k in range(SEMAINES, -1, -1):
        L = F.periode(k, debut, fin, cible)
        vals.append(mesure(L))
        labels.append(libelle_jour(debut - timedelta(weeks=k)))
    return labels, vals


def _par_heure(F, debut, fin, cible, filtre):
    debut = min(debut, fin - timedelta(hours=1))
    h0, h1 = debut.hour, max(fin.hour, debut.hour)
    plage = list(range(h0, h1 + 1))
    maint = Counter(a["debut"].hour for a in filtre(F.periode(0, debut, fin, cible)))
    hab = Counter()
    hist = F.histoire(debut, fin, cible)
    for L in hist:
        for a in filtre(L):
            hab[a["debut"].hour] += 1 / len(hist)
    vals = [maint.get(h, 0) for h in plage]
    habs = [round(hab.get(h, 0), 1) for h in plage]
    surl = [i for i, h in enumerate(plage) if vals[i] >= 2 and vals[i] - habs[i] >= 1.5]
    return {"type": "heures", "labels": [f"{h}h" for h in plage], "valeurs": vals, "habitude": habs, "surligne": surl}


def _titre_heures(g):
    s = g["surligne"]
    if len(s) >= 4:
        return "Toute la journée, pas seulement aux heures de pointe"
    if s:
        h = [int(g["labels"][i][:-1]) for i in s]
        return f"Surtout entre {min(h)} h et {max(h) + 1} h"
    return "Heure par heure"


def _seuils(sens, sensible, normale, gros):
    return {"sensible": sensible, "normale": normale, "gros_ecarts": gros}.get(sens, normale)


# ----------------------------------------------------------------- évaluation des alertes
def evaluer(c, h, regle, F, telephones, objectifs) -> list[dict]:
    """Constats de cette alerte pour l'organisation : [{cle, telephone, grave, titre, texte, contenu}]."""
    t, sens = regle["type"], regle["sensibilite"]
    m = F.maintenant
    jour = JOURS[m.weekday()]
    res = []
    cibles = list(regle["cibles"] or [])

    if t == "standard_muet":
        heures = _seuils(sens, 1, 2, 3)
        debut = m - timedelta(hours=heures)
        for cible in (cibles or [None]):
            if F.periode(0, debut, m, cible):
                continue
            hist = [len(L) for L in F.histoire(debut, m, cible)]
            if sum(1 for x in hist if x) >= 6 and statistics.mean(hist) >= 3:
                quoi = f"{cible} ne reçoit" if cible else "Le standard ne reçoit"
                res.append({"cle": cible or "", "telephone": cible, "grave": True,
                            "titre": f"{quoi} plus d'appels depuis {heures} h",
                            "texte": f"Aucun appel depuis {_h(debut)}, alors qu'un {jour} vous en recevez d'habitude "
                                     f"{round(statistics.mean(hist))} sur ce créneau.",
                            "a_retenir": "Appelez votre propre numéro pour vérifier que les appels arrivent, puis regardez la "
                                         "page Intégrations : un standard déconnecté, une ligne coupée ou un renvoi vers un "
                                         "portable fait disparaître les appels.",
                            "tuiles": [{"nom": "Appels reçus", "texte": "0", "etat": "ko",
                                        "habituel": f"habituel : {min(hist)} à {max(hist)} sur ce créneau"}],
                            "graphiques": [{"type": "periodes", "titre": "Par rapport aux semaines précédentes",
                                            "texte": f"Appels reçus le {jour} de {_h(debut)} à {_h(m)}, sur les 8 dernières semaines.",
                                            "labels": [libelle_jour(m - timedelta(weeks=k)) for k in range(SEMAINES, -1, -1)],
                                            "valeurs": hist[::-1] + [0], "bande": synthese.fourchette(hist),
                                            "objectif": None, "unite": ""}]})
        return res

    if t == "decroche":
        heures = _seuils(sens, 3, 6, 8)
        mini, marge = _seuils(sens, 6, 8, 12), _seuils(sens, 3, 8, 15)
        debut = max((m - timedelta(hours=heures)).replace(minute=0), F.minuit)
        if (m - debut) < timedelta(hours=2):
            return res
        for cible in (cibles or telephones):
            L = F.periode(0, debut, m, cible)
            if len(L) < mini:
                continue
            taux = stats.pct(sum(stats.decroche(a) for a in L), len(L))
            hist = [stats.pct(sum(stats.decroche(a) for a in x), len(x)) if len(x) >= 3 else None
                    for x in F.histoire(debut, m, cible)]
            f = synthese.fourchette(hist)
            obj = objectifs.get(cible) or h["objectif_decroche"]
            if not f or taux >= obj or taux >= f[0] - marge:
                continue
            perdus = len([a for a in L if not stats.decroche(a)])
            hab_perdus = round(statistics.mean([len([a for a in x if not stats.decroche(a)]) for x in F.histoire(debut, m, cible)]))
            if taux <= 55:
                quoi = "ne décroche plus qu'un appel sur deux"
            elif taux < 75:
                quoi = f"ne décroche plus que {taux} % des appels"
            else:
                quoi = f"décroche moins que d'habitude ({taux} %)"
            g1 = {"type": "periodes", "titre": "Par rapport aux semaines précédentes",
                  "texte": f"Taux de décroché de {cible}, le {jour} de {_h(debut)} à {_h(m)}, sur les 8 dernières semaines.",
                  "objectif": obj, "unite": "%", "bande": f}
            g1["labels"], g1["valeurs"] = _serie_semaines(
                F, debut, m, lambda x: stats.pct(sum(stats.decroche(a) for a in x), len(x)) if len(x) >= 3 else None, cible)
            g2 = _par_heure(F, F.minuit + timedelta(hours=max(h.get("jour_debut") or 7, 0)), m, cible,
                            lambda x: [a for a in x if not stats.decroche(a)])
            g2.update(titre=_titre_heures(g2), texte=f"Appels perdus aux {cible} depuis ce matin, heure par heure ; "
                                                      f"le trait noir montre un {jour} habituel." if cible else "")
            rappels = len(_rappels(F.periode(0, F.minuit, m, cible)))
            volume_hab = statistics.mean([len(x) for x in F.histoire(debut, m, cible)])
            if len(L) > volume_hab * 1.3 and len(L) - volume_hab >= 5:
                retenir = (f"Il y a plus d'appels que d'habitude ({len(L)} contre {round(volume_hab)}) : c'est un afflux. "
                           f"Si possible, ajoutez une personne sur {cible} ou renvoyez vers un autre poste après 20 secondes.")
            elif len(g2["surligne"]) >= 4:
                retenir = (f"Les pertes sont réparties sur toute la journée et touchent {cible} sans afflux d'appels : cela "
                           "ressemble davantage à un poste absent ou à un renvoi qui ne fonctionne plus. Vérifiez qui tient "
                           "le poste et que le renvoi est actif.")
            else:
                retenir = f"Les pertes se concentrent sur quelques heures : prévoyez une personne de plus sur ce créneau pour {cible}."
            res.append({"cle": cible, "telephone": cible, "grave": taux < f[0] - 20 or taux < 60,
                        "titre": f"{cible} {quoi} depuis {_h(debut)}",
                        "texte": f"{taux} % des appels décrochés depuis {_h(debut)}, alors qu'ils sont habituellement entre "
                                 f"{f[0]} et {f[1]} % le {jour} à cette heure-là. {perdus} appels non décrochés, contre "
                                 f"{hab_perdus} d'habitude sur la même durée.",
                        "a_retenir": retenir,
                        "tuiles": [{"nom": f"Décroché · {cible}"[:34], "texte": f"{taux} %", "etat": "ko", "pastille": "",
                                    "habituel": f"habituel : {f[0]} à {f[1]} %"},
                                   {"nom": "Appels non décrochés", "texte": str(perdus), "etat": "ko",
                                    "habituel": f"habituel : {hab_perdus} sur la même durée"},
                                   {"nom": "Clients qui ont rappelé", "texte": str(rappels), "etat": "att" if rappels else "ok",
                                    "habituel": "sans avoir eu personne, aujourd'hui"}],
                        "graphiques": [g1, g2]})
        return res

    if t == "perdus":
        fact, ecart = _seuils(sens, 1.5, 2, 3), _seuils(sens, 3, 5, 10)
        if (m - F.minuit) < timedelta(hours=2):
            return res
        for cible in (cibles or [None]):
            L = F.periode(0, F.minuit, m, cible)
            n = len(_perdus(L))
            hist = [len(_perdus(x)) for x in F.histoire(F.minuit, m, cible)]
            f = synthese.fourchette(hist)
            if not f:
                continue
            moy = statistics.mean(hist)
            if n < max(moy * fact, 3) or n - f[1] < ecart:
                continue
            g = _par_heure(F, F.minuit + timedelta(hours=max(h.get("jour_debut") or 7, 0)), m, cible, _perdus)
            g.update(titre=_titre_heures(g), texte=f"Appels perdus aujourd'hui, heure par heure ; le trait noir montre un {jour} habituel.")
            g1 = {"type": "periodes", "titre": "Par rapport aux semaines précédentes", "objectif": None, "unite": "",
                  "texte": f"Appels perdus le {jour} jusqu'à {_h(m)}, sur les 8 dernières semaines.", "bande": f}
            g1["labels"], g1["valeurs"] = _serie_semaines(F, F.minuit, m, lambda x: len(_perdus(x)), cible)
            qui = f" aux {cible}" if cible else ""
            res.append({"cle": cible or "", "telephone": cible, "grave": n >= moy * 3 and n - moy >= 10,
                        "titre": f"{n} appels perdus{qui} aujourd'hui, contre {round(moy)} d'habitude",
                        "texte": f"Depuis ce matin, {n} appels{qui} n'ont été ni décrochés ni pris par la messagerie. Un {jour} "
                                 f"habituel, à la même heure, on en compte {f[0]} à {f[1]}.",
                        "a_retenir": "Regardez les heures en rouge : c'est là qu'il manque quelqu'un. Un renvoi vers un autre "
                                     "poste après 20 secondes sans réponse limite les pertes.",
                        "tuiles": [{"nom": "Appels perdus", "texte": str(n), "etat": "ko", "habituel": f"habituel : {f[0]} à {f[1]}"},
                                   {"nom": "Appels reçus", "texte": str(len(L)), "etat": "ok",
                                    "habituel": f"habituel : {round(statistics.mean(len(x) for x in F.histoire(F.minuit, m, cible)))}"}],
                        "graphiques": [g1, g]})
        return res

    if t == "rappels":
        seuil = _seuils(sens, 2, 3, 5)
        for cible in (cibles or [None]):
            n = len(_rappels(F.periode(0, F.minuit, m, cible)))
            hist = [len(_rappels(x)) for x in F.histoire(F.minuit, m, cible)]
            if n < seuil or n <= max(hist + [0]):
                continue
            qui = f" ({cible})" if cible else ""
            g1 = {"type": "periodes", "titre": "Par rapport aux semaines précédentes", "objectif": None, "unite": "",
                  "texte": f"Clients qui ont rappelé sans avoir personne, le {jour} jusqu'à {_h(m)}.",
                  "bande": synthese.fourchette(hist)}
            g1["labels"], g1["valeurs"] = _serie_semaines(F, F.minuit, m, lambda x: len(_rappels(x)), cible)
            res.append({"cle": cible or "", "telephone": cible, "grave": n >= 2 * seuil + 2,
                        "titre": f"{n} clients ont rappelé sans avoir personne aujourd'hui{qui}",
                        "texte": f"{n} appelants ont essayé au moins deux fois depuis ce matin sans jamais être décrochés. "
                                 f"D'habitude, un {jour}, c'est au plus {max(hist + [0])}.",
                        "a_retenir": "Ces clients insistent : ils ont sans doute une demande importante. Rappelez-les dès que "
                                     "possible depuis le journal d'appels (filtre « non décrochés »).",
                        "tuiles": [{"nom": "Clients qui ont rappelé", "texte": str(n), "etat": "ko",
                                    "habituel": f"habituel : au plus {max(hist + [0])}"}],
                        "graphiques": [g1]})
        return res

    if t == "attente":
        mult, ecart = _seuils(sens, 1.3, 1.5, 2), _seuils(sens, 5, 10, 20)
        debut = max(m - timedelta(hours=4), F.minuit)
        for cible in (cibles or [None]):
            moy, n = _attente(F.periode(0, debut, m, cible))
            if moy is None or n < 8:
                continue
            hist = [_attente(x)[0] for x in F.histoire(debut, m, cible)]
            f = synthese.fourchette(hist)
            if not f or moy < f[1] * mult or moy - f[1] < ecart:
                continue
            g1 = {"type": "periodes", "titre": "Par rapport aux semaines précédentes", "objectif": None, "unite": "s",
                  "texte": f"Attente moyenne avant décroché, le {jour} de {_h(debut)} à {_h(m)}.",
                  "bande": (round(f[0]), round(f[1]))}
            g1["labels"], g1["valeurs"] = _serie_semaines(
                F, debut, m, lambda x: round(_attente(x)[0]) if _attente(x)[0] is not None else None, cible)
            res.append({"cle": cible or "", "telephone": cible, "grave": False,
                        "titre": f"Vos clients attendent {round(moy)} secondes avant qu'on décroche",
                        "texte": f"Depuis {_h(debut)}, l'attente moyenne avant décroché est de {round(moy)} s, contre "
                                 f"{round(f[0])} à {round(f[1])} s d'habitude.",
                        "a_retenir": "Une attente longue précède souvent les appels perdus : vérifiez la sonnerie des postes "
                                     "et qu'un renvoi bascule après 20 secondes.",
                        "tuiles": [{"nom": "Attente moyenne", "texte": f"{round(moy)} s", "etat": "ko",
                                    "habituel": f"habituel : {round(f[0])} à {round(f[1])} s"}],
                        "graphiques": [g1]})
        return res

    if t == "sujet":
        L = F.periode(0, F.minuit, m)
        syn = stats.syntheses(c, [a["id"] for a in L])
        if not syn:
            return res
        cpt = Counter(s["sujet"] for y in syn.values() for s in y["sujets"])
        sans = Counter(s["sujet"] for y in syn.values() for s in y["sujets"] if s["repondu"] is False)
        hist_ids = [a["id"] for x in F.histoire(F.minuit, m) for a in x]
        syn_h = stats.syntheses(c, hist_ids) if hist_ids else {}
        cpt_h = Counter(s["sujet"] for y in syn_h.values() for s in y["sujets"])
        seuil_nouveau, fact = _seuils(sens, 2, 3, 5), _seuils(sens, 2, 3, 4)
        for sujet, n in cpt.most_common(5):
            hab = cpt_h.get(sujet, 0) / SEMAINES
            nouveau = cpt_h.get(sujet, 0) == 0 and n >= seuil_nouveau
            hausse = n >= max(hab * fact, seuil_nouveau + 1) and n - hab >= 3
            sr = sans.get(sujet, 0)
            if not (nouveau or hausse or sr >= seuil_nouveau + 1):
                continue
            exemples = [y["resume"] for y in syn.values() if any(s["sujet"] == sujet for s in y["sujets"])][:3]
            titre = (f"Nouveau sujet aujourd'hui : « {sujet} » ({n} appels)" if nouveau else
                     f"« {sujet} » revient {n} fois aujourd'hui" + (f", dont {sr} sans réponse" if sr else ""))
            res.append({"cle": sujet[:80], "telephone": None, "grave": False, "titre": titre,
                        "texte": (f"Ce sujet n'apparaissait dans aucun appel des 8 dernières semaines." if nouveau else
                                  f"D'habitude, un {jour}, il revient {round(hab, 1)} fois.")
                                 + (f" {sr} de ces appels n'ont pas eu de réponse." if sr else ""),
                        "a_retenir": "Si c'est un incident (panne, fermeture, erreur de facturation), préparez une réponse "
                                     "commune pour l'équipe et, si possible, un message d'accueil ou un e-mail aux clients.",
                        "tuiles": [{"nom": sujet[:34], "texte": str(n), "etat": "att",
                                    "habituel": f"habituel : {round(hab, 1)} par {jour}"}],
                        "exemples": exemples, "graphiques": []})
            break
        return res

    if t == "sur_mesure":
        r = regle["regle"] if isinstance(regle["regle"], dict) else json.loads(regle["regle"] or "{}")
        i, v = r.get("indicateur"), r.get("seuil") or 0
        debut = max(m - timedelta(hours=4), F.minuit) if r.get("fenetre") == "4h" else F.minuit
        for cible in (cibles or [None]):
            L = F.periode(0, debut, m, cible)
            valeur, ok, texte_v = None, False, ""
            if i == "decroche" and len(L) >= 5:
                valeur = stats.pct(sum(stats.decroche(a) for a in L), len(L))
                ok = valeur < v if r.get("comparaison") == "sous" else valeur > v
                texte_v = f"{valeur} % des appels décrochés"
            elif i == "perdus":
                valeur = len(_perdus(L))
                ok, texte_v = valeur > v, f"{valeur} appels perdus"
            elif i == "attente":
                valeur, n = _attente(L)
                ok, texte_v = n >= 5 and valeur is not None and valeur > v, f"attente moyenne de {round(valeur or 0)} s"
            elif i == "rappels":
                valeur = len(_rappels(L))
                ok, texte_v = valeur >= v, f"{valeur} clients ont rappelé sans avoir personne"
            elif i == "volume" and (m - debut) >= timedelta(hours=3):
                valeur = len(L)
                ok = valeur < v if r.get("comparaison") == "sous" else valeur > v
                texte_v = f"{valeur} appels reçus"
            elif i == "sujet" and r.get("mot"):
                syn = stats.syntheses(c, [a["id"] for a in L])
                mot = _sans_accents(r["mot"].lower())
                trouves = [y for y in syn.values() if mot in _sans_accents((y["resume"] or "").lower())
                           or any(mot in _sans_accents(s["sujet"].lower()) for s in y["sujets"])]
                valeur = len(trouves)
                ok, texte_v = valeur >= max(v, 1), f"{valeur} appel{'s' if valeur > 1 else ''} sur « {r['mot']} »"
                if ok:
                    r["exemples"] = [y["resume"] for y in trouves[:3]]
            if not ok:
                continue
            res.append({"cle": cible or "", "telephone": cible, "grave": False,
                        "titre": f"{regle['nom'] or decrire(r, cibles)}",
                        "texte": f"Votre alerte sur mesure : {decrire(r, cibles).lower()}. Constaté : {texte_v}"
                                 f"{' aux ' + cible if cible else ''} depuis {_h(debut)}.",
                        "a_retenir": None, "exemples": r.get("exemples") or [],
                        "tuiles": [{"nom": INDICATEURS.get(i, "Mesure").capitalize()[:34], "texte": texte_v.split(" ")[0] if texte_v else "—",
                                    "etat": "att", "habituel": f"seuil choisi : {v}"}], "graphiques": []})
        return res
    return res


# ----------------------------------------------------------------- passage
def _local(h) -> datetime:
    return datetime.now(ZoneInfo(h.get("fuseau") or "Europe/Paris")).replace(tzinfo=None, microsecond=0)


def _nuit(m: datetime) -> bool:
    return m.hour >= 21 or m.hour < 7


def surveillable(c, hid) -> bool:
    """Standard connecté et au moins deux semaines d'appels entrants : sinon pas d'habitude à comparer."""
    r = c.execute("select min(debut) d from appels where hotel_id = %s and type = 'Inbound'", (hid,)).fetchone()
    return bool(r and r["d"] and r["d"] < datetime.now() - timedelta(days=14))


def verifier(c, h, maintenant: datetime | None = None) -> dict:
    """Une vérification pour une organisation. Renvoie {ouvertes, resolues}."""
    hid = h["id"]
    res = {"ouvertes": 0, "resolues": 0}
    if not surveillable(c, hid):
        return res
    reg = reglages(c, hid)
    m = maintenant or _local(h)
    r = stats.reglages(c, hid)
    types = ["Inbound"] + (["Internal"] if r["test"] else [])
    F = Fenetres(c, hid, m, types)
    telephones = [x["nom"] for x in c.execute("select nom from services where hotel_id = %s order by nom", (hid,))]
    objectifs = r["objectifs"]
    actives = [x for x in regles(c, hid) if x["actif"]]
    vus = set()
    instant = datetime.now(ZoneInfo("UTC"))
    for regle in actives:
        try:
            constats = evaluer(c, h, regle, F, telephones, objectifs)
        except Exception:                                # noqa: BLE001 — une alerte en échec n'arrête pas les autres
            log.exception("Alerte %s (%s) en échec", regle["id"], regle["type"])
            continue
        for k in constats:
            vus.add((regle["id"], k["cle"]))
            contenu = {**{x: k.get(x) for x in ("tuiles", "graphiques", "a_retenir", "exemples")},
                       "organisation": h["nom"], "telephone": k["telephone"], "type": regle["type"],
                       "detectee_le": f"{m:%d/%m/%Y} à {_h(m)}", "comparaison": "repères : mêmes jours des 8 semaines précédentes",
                       "pourquoi": _pourquoi(regle)}
            ev = c.execute("select * from alertes_evenements where hotel_id = %s and regle_id = %s and contenu->>'cle' = %s "
                           "and statut in ('candidat', 'ouvert') order by id desc limit 1", (hid, regle["id"], k["cle"])).fetchone()
            if not ev:
                c.execute("insert into alertes_evenements (hotel_id, regle_id, type, telephone, grave, titre, texte, contenu) "
                          "values (%s, %s, %s, %s, %s, %s, %s, %s)",
                          (hid, regle["id"], regle["type"], k["telephone"], k["grave"], k["titre"], k["texte"],
                           json.dumps({**contenu, "cle": k["cle"]}, default=str)))
                continue
            c.execute("update alertes_evenements set titre = %s, texte = %s, grave = grave or %s, contenu = %s, "
                      "normal_depuis = null where id = %s",
                      (k["titre"], k["texte"], k["grave"], json.dumps({**contenu, "cle": k["cle"]}, default=str), ev["id"]))
            if ev["statut"] == "candidat" and instant - ev["vu_le"] >= CONFIRMATION:
                ev = c.execute("update alertes_evenements set statut = 'ouvert', ouverte_le = now(), debut_local = %s "
                               "where id = %s returning *", (m, ev["id"])).fetchone()
                ouvrir(c, h, regle, ev, reg, m)
                res["ouvertes"] += 1
    # Ce qui n'est plus constaté : candidat oublié, alerte ouverte revenue à la normale (confirmé au passage suivant)
    for ev in c.execute("select * from alertes_evenements where hotel_id = %s and statut in ('candidat', 'ouvert')",
                        (hid,)).fetchall():
        cle = (ev["contenu"] or {}).get("cle", ev["telephone"] or "")
        if (ev["regle_id"], cle) in vus:
            continue
        if ev["statut"] == "candidat":
            c.execute("delete from alertes_evenements where id = %s", (ev["id"],))
        elif ev["normal_depuis"] is None:
            c.execute("update alertes_evenements set normal_depuis = now() where id = %s", (ev["id"],))
        elif instant - ev["normal_depuis"] >= CONFIRMATION:
            c.execute("update alertes_evenements set statut = 'resolu', resolue_le = now() where id = %s", (ev["id"],))
            if reg["retour_normale"]:
                retour(c, h, ev, m)
            res["resolues"] += 1
    if not _nuit(m):          # e-mails retenus pendant la nuit
        for ev in c.execute("select * from alertes_evenements where hotel_id = %s and emails_dus", (hid,)).fetchall():
            c.execute("update alertes_evenements set emails_dus = false where id = %s", (ev["id"],))
            if ev["statut"] == "ouvert":
                regle = c.execute("select * from alertes_regles where id = %s", (ev["regle_id"],)).fetchone()
                if regle:
                    envoyer_emails(c, h, regle, ev, reg)
    c.execute("update alertes_reglages set derniere_verif = now() where hotel_id = %s", (hid,))
    return res


def _pourquoi(regle) -> str:
    if regle["type"] == "sur_mesure":
        return f"Vous recevez cette alerte parce que votre équipe a demandé : « {regle['nom']} »."
    nom = TYPES[regle["type"]][0]
    return (f"Vous recevez cette alerte parce que « {nom} » est activée dans CallPlot (sensibilité : "
            f"{libelles_sensibilite(regle['type'])[regle['sensibilite']].lower()}). Nous revérifions toutes les 10 minutes "
            "et vous écrirons quand la situation sera revenue à la normale.")


def lien(hid, ev_id=None) -> str:
    return f"/h/{hid}/alertes" + (f"#alerte-{ev_id}" if ev_id else "")


def _concerne(d, ev) -> bool:
    if d["graves_seulement"] and not ev["grave"]:
        return False
    return not d["cibles"] or not ev["telephone"] or ev["telephone"] in d["cibles"]


def ouvrir(c, h, regle, ev, reg, m) -> None:
    """Range l'alerte dans les documents, prévient dans la cloche et par e-mail (sauf la nuit)."""
    hid = h["id"]
    contenu = {**(ev["contenu"] or {}), "titre": ev["titre"], "texte": ev["texte"], "grave": ev["grave"],
               "lien": lien(hid, ev["id"]), "alerte": True, "tuiles": (ev["contenu"] or {}).get("tuiles") or []}
    doc = c.execute("insert into documents (hotel_id, genre, titre, debut, fin, contenu) values (%s, 'alerte', %s, %s, %s, %s) "
                    "returning id", (hid, f"Alerte · {ev['titre']}"[:200], m, m, json.dumps(contenu, default=str))).fetchone()
    c.execute("update alertes_evenements set document_id = %s where id = %s", (doc["id"], ev["id"]))
    ev = {**ev, "document_id": doc["id"]}
    if regle["cloche"]:
        for d in destinataires(c, hid):
            if d["utilisateur_id"] and d["cloche"] and _concerne(d, ev):
                notif.creer(c, d["utilisateur_id"], f"Alerte : {ev['titre']}", ev["texte"], lien(hid, ev["id"]), hid,
                            f"alerte-{ev['id']}")
    if regle["email"]:
        if reg["nuit_calme"] and _nuit(m):
            c.execute("update alertes_evenements set emails_dus = true where id = %s", (ev["id"],))
        else:
            envoyer_emails(c, h, regle, ev, reg)


def envoyer_emails(c, h, regle, ev, reg) -> int:
    hid = h["id"]
    if reg["un_par_jour"]:
        deja = c.execute("select 1 from alertes_evenements where hotel_id = %s and regle_id = %s and coalesce(telephone, '') = %s "
                         "and id <> %s and email_le > now() - interval '24 hours'",
                         (hid, ev["regle_id"], ev["telephone"] or "", ev["id"])).fetchone()
        if deja:
            return 0
    contenu = {**(ev["contenu"] or {}), "titre": ev["titre"], "texte": ev["texte"], "grave": ev["grave"], "lien": lien(hid, ev["id"])}
    try:
        import pdf_synthese
        piece = [(f"alerte-callplot-{ev['id']}.pdf", pdf_synthese.construire_alerte(contenu, config.URL), "application/pdf")]
    except Exception:                                    # noqa: BLE001
        log.exception("PDF de l'alerte %s impossible", ev["id"])
        piece = None
    n = 0
    for d in destinataires(c, hid):
        if d["par_email"] and _concerne(d, ev):
            n += emails.notifier(d["email"], f"Alerte CallPlot · {ev['titre']}",
                                 f"Bonjour,\n\n{ev['titre']}\n\n{ev['texte']}\n\n"
                                 + (f"À retenir : {contenu['a_retenir']}\n\n" if contenu.get("a_retenir") else "")
                                 + f"Le détail est joint en PDF. Vous pouvez aussi le voir dans CallPlot :\n{config.URL}{lien(hid, ev['id'])}\n\n"
                                 "Nous vous écrirons quand la situation sera revenue à la normale.\n",
                                 bouton="Voir l'alerte", pieces=piece, c=c)
    if n:
        c.execute("update alertes_evenements set email_le = now() where id = %s", (ev["id"],))
    return n


def retour(c, h, ev, m) -> None:
    hid = h["id"]
    titre = f"Revenu à la normale : {ev['titre']}"
    texte = f"La situation est revenue à la normale à {_h(m)}. L'alerte avait été ouverte le {ev['contenu'].get('detectee_le', '')}."
    for d in destinataires(c, hid):
        if not _concerne(d, ev):
            continue
        if d["utilisateur_id"] and d["cloche"]:
            notif.creer(c, d["utilisateur_id"], titre, texte, lien(hid, ev["id"]), hid, f"alerte-fin-{ev['id']}")
        if d["par_email"] and ev["email_le"]:
            emails.notifier(d["email"], f"CallPlot · {titre}", f"Bonjour,\n\n{texte}\n\n{config.URL}{lien(hid, ev['id'])}\n",
                            bouton="Voir dans CallPlot", c=c)


def passage(force: bool = False) -> dict:
    """Toutes les organisations actives dont le standard est connecté."""
    import abonnement
    res = {"organisations": 0, "ouvertes": 0, "resolues": 0}
    with db.proprio() as c:
        hotels = c.execute("select h.* from hotels h where h.donnees_supprimees_le is null and h.suspendu_le is null "
                           "and h.abonnement <> 'termine' and exists (select 1 from pbx_connexions x where x.hotel_id = h.id "
                           "and x.archive_le is null and x.connecte_le is not null)").fetchall()
    for h in hotels:
        try:
            with db.proprio() as c:
                if abonnement.etat(h, 0)["bloque"]:
                    continue
                r = verifier(c, h)
            res["organisations"] += 1
            res["ouvertes"] += r["ouvertes"]
            res["resolues"] += r["resolues"]
        except Exception:                                # noqa: BLE001
            log.exception("Alertes de l'organisation %s en échec", h["id"])
    return res


def historique(c, hid, n=20) -> list[dict]:
    return c.execute("select e.*, r.nom regle_nom from alertes_evenements e left join alertes_regles r on r.id = e.regle_id "
                     "where e.hotel_id = %s and e.statut in ('ouvert', 'resolu') order by e.ouverte_le desc limit %s",
                     (hid, n)).fetchall()
