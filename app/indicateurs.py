"""Chiffres clés, tableau par service et liste des appels, lus avec la connexion web (soumise à la RLS).

Définitions reprises du connecteur v0.5 (« Modèle de données téléphonie v1 ») :
- décroché : au moins une étape décrochée par une personne (conversation > 0, hors messagerie) ;
- statut d'un appel : issue de sa DERNIÈRE étape (répondu, messagerie, abandonné, sans réponse) ;
- transfert reçu par un service : étape n°2 ou plus vers ce service, après un décroché d'un autre service.
"""
from collections import defaultdict

import db

PERIODES = {"jour": ("Aujourd'hui", "1 day"), "7j": ("7 derniers jours", "7 days"), "30j": ("30 derniers jours", "30 days")}


def _depuis(periode: str) -> str:
    return "date_trunc('day', localtimestamp)" if periode == "jour" else f"localtimestamp - interval '{PERIODES[periode][1]}'"


def _groupe(e) -> str | None:
    return e["service"] or (f"Poste {e['vers_numero']}" if e["vers_numero"] and e["vers_numero"] != "externe" else None)


def _lire(c, hotel_id, where: str, args: tuple, limite: int | None = None):
    appels = c.execute(f"""select a.id, a.debut, a.type, a.statut_final, a.duree_s, a.traitement_s,
                                  a.origine_empreinte, (select resume from syntheses y where y.appel_id = a.id) resume,
                                  (select langue from syntheses y where y.appel_id = a.id) langue,
                                  (select statut from traitements_audio t where t.appel_id = a.id) analyse
                           from appels a where a.hotel_id = %s and {where}
                           order by a.debut desc nulls last {'limit %s' if limite else ''}""",
                       (hotel_id, *args, *((limite,) if limite else ()))).fetchall()
    etapes = defaultdict(list)
    if appels:
        for e in c.execute("select e.appel_id, e.numero, e.vers_numero, e.statut, e.conversation_s, e.sonnerie_s, "
                           "e.messagerie, e.decroche_humain, s.nom service from etapes e "
                           "left join services s on s.id = e.service_id where e.appel_id = any(%s) "
                           "order by e.appel_id, e.numero", ([a["id"] for a in appels],)):
            etapes[e["appel_id"]].append(e)
    return appels, etapes


def _issue(a, legs) -> str:
    dernier = legs[-1] if legs else None
    if dernier and dernier["decroche_humain"]:
        return "Répondu"
    if dernier and dernier["messagerie"]:
        return "Messagerie"
    if str(a["statut_final"] or "").upper() == "ABANDONED" or (dernier and str(dernier["statut"] or "").upper() == "ABANDONED"):
        return "Abandonné"
    if not legs and str(a["statut_final"] or "").upper() == "ANSWERED":
        return "Répondu"
    return "Sans réponse"


def _types(c, hotel_id) -> tuple[list[str], bool]:
    """Appels entrants ; sur un PBX de test sans aucun appel entrant, on compte les appels internes."""
    entrants = c.execute("select exists (select 1 from appels where hotel_id = %s and type = 'Inbound') e",
                         (hotel_id,)).fetchone()["e"]
    return (["Inbound"], False) if entrants else (["Inbound", "Internal"], True)


def chiffres(uid, hotel_id, periode: str = "7j") -> dict:
    periode = periode if periode in PERIODES else "7j"
    with db.web(uid) as c:
        types, test = _types(c, hotel_id)
        appels, etapes = _lire(c, hotel_id, f"a.type = any(%s) and a.debut >= {_depuis(periode)}", (types,))
    decroches = [a for a in appels if any(e["decroche_humain"] for e in etapes[a["id"]])]
    conv = [sum(e["conversation_s"] or 0 for e in etapes[a["id"]] if e["decroche_humain"]) for a in decroches]

    g = defaultdict(lambda: {"appels": set(), "decroches": set(), "transferts": set(), "transferts_decroches": set(),
                             "messagerie": set(), "sonnerie": []})
    for a in appels:
        legs = etapes[a["id"]]
        for k, e in enumerate(legs):
            nom = _groupe(e)
            if not nom:
                continue
            s = g[nom]
            s["appels"].add(a["id"])
            if e["decroche_humain"]:
                s["decroches"].add(a["id"])
            if e["messagerie"]:
                s["messagerie"].add(a["id"])
            elif e["sonnerie_s"] is not None:
                s["sonnerie"].append(e["sonnerie_s"])
            if k > 0 and any(p["decroche_humain"] and _groupe(p) != nom for p in legs[:k]):
                s["transferts"].add(a["id"])
                if e["decroche_humain"]:
                    s["transferts_decroches"].add(a["id"])
    par_service = [{"nom": nom, "appels": len(s["appels"]), "decroches": len(s["decroches"]),
                    "transferts": len(s["transferts"]), "transferts_decroches": len(s["transferts_decroches"]),
                    "messagerie": len(s["messagerie"]),
                    "sonnerie": round(sum(s["sonnerie"]) / len(s["sonnerie"])) if s["sonnerie"] else None}
                   for nom, s in sorted(g.items())]
    return {"periode": periode, "libelle": PERIODES[periode][0], "test": test, "entrants": len(appels),
            "taux": round(100 * len(decroches) / len(appels)) if appels else None,
            "manques": len(appels) - len(decroches),
            "conv_moy": round(sum(conv) / len(conv)) if conv else None, "par_service": par_service}


def appels(uid, hotel_id, limite: int = 50, debut=None, fin=None) -> list[dict]:
    """Appels les plus récents ; `debut`/`fin` (heure locale) limitent à une période."""
    where, args = ("a.debut >= %s and a.debut < %s", (debut, fin)) if debut and fin else ("true", ())
    with db.web(uid) as c:
        rows, etapes = _lire(c, hotel_id, where, args, limite)
        empreintes = {}
        for r in c.execute("select origine_empreinte, debut from appels where hotel_id = %s "
                           "and origine_empreinte is not null order by debut", (hotel_id,)):
            empreintes.setdefault(r["origine_empreinte"], []).append(r["debut"])
    res = []
    for a in rows:
        legs = etapes[a["id"]]
        parcours = []
        for e in legs:
            nom = _groupe(e)
            if nom and (not parcours or parcours[-1] != nom):
                parcours.append(nom)
        precedents = [d for d in empreintes.get(a["origine_empreinte"], [])
                      if a["debut"] and d and d < a["debut"] and (a["debut"] - d).days < 7]
        res.append({**a, "statut": _issue(a, legs), "parcours": " → ".join(parcours) or "—",
                    "transfere": len(parcours) > 1, "appelant": (a["origine_empreinte"] or "")[:4],
                    "rappels": len(precedents)})
    return res


def duree(s) -> str:
    if s is None:
        return "—"
    s = int(s)
    return f"{s // 60} min {s % 60:02d}" if s >= 60 else f"{s} s"
