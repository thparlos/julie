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
                                  a.origine_empreinte, y.resume, y.langue, y.issue, y.ressenti, y.a_rappeler, y.suivi,
                                  y.suivi_service, y.contexte,
                                  (select statut from traitements_audio t where t.appel_id = a.id) analyse
                           from appels a left join syntheses y on y.appel_id = a.id
                           where a.hotel_id = %s and {where}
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


LIEN_JOURS = 90          # au-delà, les appels d'un même numéro ne sont plus reliés entre eux

COULEUR_ISSUE = {"Réservation prise": "ok", "Réservation probable": "ok", "Renseigné": "ok", "Problème résolu": "ok",
                 "Demande transmise": "info", "Rappel nécessaire": "att", "Non résolu": "ko"}
COULEUR_RESSENTI = {"Satisfait": "ok", "Neutre": "neutre", "Impatient": "att", "Mécontent": "ko"}
FILTRES = {"rappeler": "À rappeler", "reservations": "Réservations", "transferts": "Transférés",
           "rappels": "Clients qui rappellent", "mecontents": "Mécontents"}


def _il_y_a(jours: int) -> str:
    if jours <= 1:
        return "hier"
    if jours < 14:
        return f"il y a {jours} jours"
    if jours < 60:
        return f"il y a {round(jours / 7)} semaines"
    return f"il y a {round(jours / 30)} mois"


def contexte_appelant(a, avant: list) -> list[dict]:
    """Pastilles sur l'appelant, calculées sans IA : n-ième appel du jour, appel précédent, rappel par l'organisation.
    `avant` : les appels précédents du même numéro (debut, type), du plus ancien au plus récent."""
    if not a["origine_empreinte"] or not a["debut"]:
        return []
    jour = a["debut"].date()
    du_jour = [d for d, _ in avant if d.date() == jour]
    anciens = [d for d, _ in avant if d.date() < jour]
    res = []
    if du_jour:
        res.append({"texte": f"↻ {len(du_jour) + 1}e appel de la journée", "classe": "info"})
    if anciens:
        res.append({"texte": "Déjà en contact " + _il_y_a((jour - anciens[-1].date()).days)
                    + (f" ({len(anciens)} fois en {LIEN_JOURS} jours)" if len(anciens) > 1 else ""), "classe": "neutre"})
    if a["type"] != "Outbound" and any(t == "Outbound" for _, t in avant):
        res.append({"texte": "Déjà rappelé par l'hôtel", "classe": "neutre"})
    if not avant and a["type"] == "Inbound":
        res.append({"texte": "Premier appel", "classe": "neutre"})
    return res


def etapes_parcours(legs) -> list[dict]:
    """Le parcours en étapes lisibles : service ou poste, et s'il a décroché."""
    res = []
    for e in legs:
        nom = _groupe(e)
        if not nom:
            continue
        etat = "repond" if e["decroche_humain"] else ("messagerie" if e["messagerie"] else "rate")
        if res and res[-1]["nom"] == nom:
            if etat == "repond" or res[-1]["etat"] != "repond":
                res[-1]["etat"] = etat
            continue
        res.append({"nom": nom, "etat": etat})
    return res


def appels(uid, hotel_id, limite: int = 50, debut=None, fin=None) -> list[dict]:
    """Appels les plus récents ; `debut`/`fin` (heure locale) limitent à une période."""
    where, args = ("a.debut >= %s and a.debut < %s", (debut, fin)) if debut and fin else ("true", ())
    with db.web(uid) as c:
        rows, etapes = _lire(c, hotel_id, where, args, limite)
        empreintes = defaultdict(list)
        cles = list({a["origine_empreinte"] for a in rows if a["origine_empreinte"]})
        if cles:
            for r in c.execute("select origine_empreinte, debut, type from appels where hotel_id = %s "
                               "and origine_empreinte = any(%s) and debut is not null order by debut", (hotel_id, cles)):
                empreintes[r["origine_empreinte"]].append((r["debut"], r["type"]))
    res = []
    for a in rows:
        legs = etapes[a["id"]]
        parcours = []
        for e in legs:
            nom = _groupe(e)
            if nom and (not parcours or parcours[-1] != nom):
                parcours.append(nom)
        avant = [(d, t) for d, t in empreintes.get(a["origine_empreinte"], [])
                 if a["debut"] and d < a["debut"] and (a["debut"] - d).days < LIEN_JOURS]
        precedents = [d for d, _ in avant if (a["debut"] - d).days < 7]
        res.append({**a, "statut": _issue(a, legs), "parcours": " → ".join(parcours) or "—",
                    "etapes": etapes_parcours(legs), "transfere": len(parcours) > 1,
                    "appelant": (a["origine_empreinte"] or "")[:4], "rappels": len(precedents),
                    "nb_precedents": len(avant), "contexte_appelant": contexte_appelant(a, avant),
                    "couleur_issue": COULEUR_ISSUE.get(a["issue"], "neutre"),
                    "couleur_ressenti": COULEUR_RESSENTI.get(a["ressenti"], "neutre")})
    return res


def filtrer(liste: list[dict], filtre: str = "", q: str = "") -> list[dict]:
    """Filtre du journal (tuiles et boutons) et recherche libre dans le résumé, le parcours, le client, le suivi."""
    tests = {"rappeler": lambda a: a.get("a_rappeler") or a.get("issue") == "Rappel nécessaire",
             "reservations": lambda a: a.get("issue") in ("Réservation prise", "Réservation probable"),
             "transferts": lambda a: a["transfere"],
             "rappels": lambda a: a["nb_precedents"] > 0,
             "mecontents": lambda a: a.get("ressenti") in ("Mécontent", "Impatient")}
    if filtre in tests:
        liste = [a for a in liste if tests[filtre](a)]
    mots = [m for m in _sans_accents(q).split() if m]
    if mots:
        def texte(a):
            return _sans_accents(" ".join(str(x or "") for x in (
                a.get("resume"), a.get("parcours"), f"client #{a['appelant']}" if a["appelant"] else "", a.get("issue"),
                a.get("ressenti"), a.get("suivi"), a.get("suivi_service"), a.get("contexte"), a.get("statut"))))
        liste = [a for a in liste if all(m in texte(a) for m in mots)]
    return liste


def tuiles(liste: list[dict]) -> dict:
    """Chiffres des tuiles du journal, sur les appels de la période affichée."""
    entrants = [a for a in liste if a["type"] == "Inbound"]
    rappeler = [a for a in liste if a.get("a_rappeler") or a.get("issue") == "Rappel nécessaire"]
    return {"entrants": len(entrants), "repondus": sum(1 for a in entrants if a["statut"] == "Répondu"),
            "reservations": sum(1 for a in liste if a.get("issue") in ("Réservation prise", "Réservation probable")),
            "reservations_faites": sum(1 for a in liste if a.get("issue") == "Réservation prise"),
            "rappeler": len(rappeler), "rappeler_relances": sum(1 for a in rappeler if a["nb_precedents"]),
            "mecontents": sum(1 for a in liste if a.get("ressenti") in ("Mécontent", "Impatient")),
            "analyses": sum(1 for a in liste if a.get("resume"))}


def fil_client(uid, hotel_id, appel_id: int) -> dict | None:
    """Tous les appels du même numéro que `appel_id`, sur 90 jours autour de lui, du plus ancien au plus récent."""
    with db.web(uid) as c:
        a = c.execute("select origine_empreinte, debut from appels where id = %s and hotel_id = %s",
                      (appel_id, hotel_id)).fetchone()
        if not a or not a["origine_empreinte"]:
            return None
        rows, etapes = _lire(c, hotel_id, f"a.origine_empreinte = %s and a.debut >= %s - interval '{LIEN_JOURS} days'",
                             (a["origine_empreinte"], a["debut"]))
    rows.reverse()
    appels_ = [{**r, "statut": _issue(r, etapes[r["id"]]), "etapes": etapes_parcours(etapes[r["id"]]),
                "couleur_issue": COULEUR_ISSUE.get(r["issue"], "neutre")} for r in rows]
    dernier_ctx = next((r["contexte"] for r in reversed(appels_) if r.get("contexte")), None)
    return {"appelant": a["origine_empreinte"][:4], "appels": appels_, "courant": appel_id, "contexte": dernier_ctx}


def _sans_accents(t: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(ch) != "Mn")


def duree(s) -> str:
    if s is None:
        return "—"
    s = int(s)
    return f"{s // 60} min {s % 60:02d}" if s >= 60 else f"{s} s"
