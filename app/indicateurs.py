"""Chiffres clés, tableau par service et liste des appels, lus avec la connexion web (soumise à la RLS).

Définitions reprises du connecteur v0.5 (« Modèle de données téléphonie v1 ») :
- décroché : au moins une étape décrochée par une personne (conversation > 0, hors messagerie) ;
- statut d'un appel : issue de sa DERNIÈRE étape (répondu, messagerie, abandonné, sans réponse) ;
- transfert reçu par un service : étape n°2 ou plus vers ce service, après un décroché d'un autre service.
"""
import re
from collections import defaultdict

import db
import securite
import telephones

PERIODES = {"jour": ("Aujourd'hui", "1 day"), "7j": ("7 derniers jours", "7 days"), "30j": ("30 derniers jours", "30 days")}


def _depuis(periode: str) -> str:
    return "date_trunc('day', localtimestamp)" if periode == "jour" else f"localtimestamp - interval '{PERIODES[periode][1]}'"


def _groupe(e) -> str | None:
    return e["service"] or (f"Poste {e['vers_numero']}" if e["vers_numero"] and e["vers_numero"] != "externe" else None)


def _lire(c, hotel_id, where: str, args: tuple, limite: int | None = None):
    appels = c.execute(f"""select a.id, a.debut, a.type, a.statut_final, a.duree_s, a.traitement_s, a.attente_s, a.did, a.renvoye,
                                  case when a.categorie is null then a.origine_empreinte end origine_empreinte, a.categorie,
                                  y.chambre, y.resume, y.langue, y.issue, y.ressenti, y.a_rappeler, y.suivi,
                                  y.suivi_service, y.contexte,
                                  (select statut from traitements_audio t where t.appel_id = a.id) analyse
                           from appels a left join syntheses y on y.appel_id = a.id
                           where a.hotel_id = %s and {where}
                           order by a.debut desc nulls last {'limit %s' if limite else ''}""",
                       (hotel_id, *args, *((limite,) if limite else ()))).fetchall()
    etapes = defaultdict(list)
    if appels:
        for e in c.execute("select e.id, e.appel_id, e.numero, e.de, e.vers_numero, e.statut, e.conversation_s, e.sonnerie_s, "
                           "e.messagerie, e.decroche_humain, s.nom service, p.genre, p.membres, p.touches, p.nom_yeastar "
                           "from etapes e left join services s on s.id = e.service_id "
                           "left join postes p on p.id = e.poste_id where e.appel_id = any(%s) "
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


def chiffres(uid, hotel_id, periode: str = "7j", debut=None, fin=None, libelle: str | None = None) -> dict:
    """Chiffres clés sur un raccourci (jour, 7j, 30j) ou entre deux instants locaux [debut, fin[ (assistant)."""
    periode = periode if periode in PERIODES else "7j"
    with db.web(uid) as c:
        types, test = _types(c, hotel_id)
        if debut and fin:
            appels, etapes = _lire(c, hotel_id, "a.type = any(%s) and a.debut >= %s and a.debut < %s", (types, debut, fin))
        else:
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
    # appels manqués : où ils ont sonné (un même appel peut sonner sur plusieurs téléphones) et comment ils finissent
    manques = [a for a in appels if not any(e["decroche_humain"] for e in etapes[a["id"]])]
    sonne, sans_tel, issues = defaultdict(int), 0, defaultdict(int)
    for a in manques:
        noms = {n for n in (_groupe(e) for e in etapes[a["id"]]) if n}
        for n in noms:
            sonne[n] += 1
        sans_tel += not noms
        issues[_issue(a, etapes[a["id"]])] += 1
    for s in par_service:
        s["manques"] = sonne.get(s["nom"], 0)
    return {"periode": periode, "libelle": libelle or PERIODES[periode][0], "test": test, "entrants": len(appels),
            "manques_sans_telephone": sans_tel, "manques_par_issue": dict(issues),
            "taux": round(100 * len(decroches) / len(appels)) if appels else None,
            "manques": len(appels) - len(decroches),
            "conv_moy": round(sum(conv) / len(conv)) if conv else None, "par_service": par_service}


LIEN_JOURS = 90          # au-delà, les appels d'un même numéro ne sont plus reliés entre eux

COULEUR_ISSUE = {"Réservation prise": "ok", "Réservation probable": "ok", "Renseigné": "ok", "Problème résolu": "ok",
                 "Demande transmise": "info", "Rappel nécessaire": "att", "Non résolu": "ko"}
COULEUR_RESSENTI = {"Satisfait": "ok", "Neutre": "neutre", "Impatient": "att", "Mécontent": "ko"}
FILTRES = {"rappeler": "À rappeler", "reservations": "Réservations", "transferts": "Transférés",
           "rappels": "Clients qui rappellent", "mecontents": "Mécontents", "internes": "Échanges internes"}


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
        if e.get("genre") == "menu":
            etat = "auto"                                # voix automatique : ni décroché ni manqué
        else:
            etat = "repond" if e["decroche_humain"] else ("messagerie" if e["messagerie"] else "rate")
        if res and res[-1]["nom"] == nom:
            if etat == "repond" or res[-1]["etat"] != "repond":
                res[-1]["etat"] = etat
            continue
        res.append({"nom": nom, "etat": etat})
    return res


def numero_lisible(n) -> str:
    """« +33612345678 » → « 06 12 34 56 78 » ; les autres formats sont laissés tels quels."""
    d = re.sub(r"[^\d+]", "", str(n or ""))
    if d.startswith("+33"):
        d = "0" + d[3:]
    elif d.startswith("0033"):
        d = "0" + d[4:]
    return " ".join(d[i:i + 2] for i in range(0, 10, 2)) if re.fullmatch(r"0\d{9}", d) else d


def _transfere(legs) -> bool:
    """Vrai si l'appel passe d'un service à un autre après avoir été décroché. Le téléphone qui décroche pour sa
    file ou son groupe n'est pas un transfert, ni un menu vocal."""
    avant = None                                         # dernière étape décrochée
    for e in legs:
        g = _groupe(e)
        if avant is not None and g and e.get("genre") != "menu" and g != _groupe(avant) \
                and e["vers_numero"] not in (avant.get("membres") or []):
            return True
        if e["decroche_humain"]:
            avant = e
    return False


def _interlocuteurs(legs, noms) -> str:
    """Échange interne : « Réception → Réservation » (poste appelant → poste qui a répondu)."""
    de = legs[0]["de"] if legs else None
    qui = (noms.get(de) or {}).get("nom") or (f"Poste {de}" if de else "Poste")
    vers = [_groupe(e) for e in legs if e["decroche_humain"] and e.get("genre") not in ("file", "groupe", "menu")]
    vers = vers or [_groupe(e) for e in legs if e.get("genre") != "menu"]
    return f"{qui} → {vers[-1]}" if vers and vers[-1] and vers[-1] != qui else qui


def _a_rappeler(a, statut, apres) -> bool:
    """Un appel entrant manqué ou dont la synthèse demande un rappel, sans contact avec ce numéro depuis
    (appel de l'organisation, ou nouvel appel du client décroché)."""
    if a["type"] != "Inbound" or not a["origine_empreinte"]:
        return False
    if not (a.get("a_rappeler") or a.get("issue") == "Rappel nécessaire" or statut != "Répondu"):
        return False
    return not any(t == "Outbound" or dec for _, t, dec in apres)


def numeros_visibles(hotel_id, appels_) -> dict:
    """Numéros en clair, lus par le serveur seulement, selon le choix de l'organisation : ceux des appels à
    rappeler (« rappel »), ou de tous les appels avec l'extérieur (« tous »). `appels_` : appels enrichis."""
    if not appels_:
        return {}
    with db.proprio() as c:
        h = c.execute("select numeros_mode from hotels where id = %s", (hotel_id,)).fetchone()
        mode = (h or {}).get("numeros_mode") or "aucun"
        appel_ids = [a["id"] for a in appels_ if not a["interne"] and (mode == "tous" or a["rappel_en_attente"])]
        if mode == "aucun" or not appel_ids:
            return {}
        rows = c.execute("select appel_id, numero_chiffre from numeros_rappel where hotel_id = %s and appel_id = any(%s) "
                         "and expire_le > now()", (hotel_id, list(appel_ids))).fetchall()
    res = {}
    for r in rows:
        try:
            res[r["appel_id"]] = numero_lisible(securite.dechiffrer(r["numero_chiffre"]))
        except Exception:                                # noqa: BLE001 — clé changée : le numéro n'est plus lisible
            continue
    return res


def numeros_etapes(hotel_id, etape_ids) -> dict:
    """Numéros extérieurs des étapes (transfert vers un numéro qui n'est pas un poste), lus par le serveur seulement."""
    if not etape_ids:
        return {}
    with db.proprio() as c:
        rows = c.execute("select n.etape_id, n.numero_chiffre from numeros_etapes n join hotels h on h.id = n.hotel_id "
                         "where n.hotel_id = %s and n.etape_id = any(%s) and n.expire_le > now() "
                         "and h.numeros_mode <> 'aucun'", (hotel_id, list(etape_ids))).fetchall()
    res = {}
    for r in rows:
        try:
            res[r["etape_id"]] = numero_lisible(securite.dechiffrer(r["numero_chiffre"]))
        except Exception:                                # noqa: BLE001 — clé changée : le numéro n'est plus lisible
            continue
    return res


def _contacts(c, hotel_id, cles) -> dict:
    """Empreinte → [(début, type, décroché)] du plus ancien au plus récent, appels internes exclus."""
    res = defaultdict(list)
    if cles:
        for r in c.execute("select a.origine_empreinte, a.debut, a.type, exists (select 1 from etapes e where "
                           "e.appel_id = a.id and e.decroche_humain) dec from appels a where a.hotel_id = %s "
                           "and a.origine_empreinte = any(%s) and a.debut is not null and a.type <> 'Internal' and a.categorie is null "
                           "order by a.debut", (hotel_id, list(cles))):
            res[r["origine_empreinte"]].append((r["debut"], r["type"], r["dec"]))
    return res


CATEGORIES_APPELANT = {"chambres": "Chambre", "equipe": "Équipe", "partenaire": "Partenaire", "relais": "Relais"}


def _enrichir(a, legs, contacts, noms) -> dict:
    statut = _issue(a, legs)
    parcours = []
    for e in legs:
        nom = _groupe(e)
        if nom and (not parcours or parcours[-1] != nom):
            parcours.append(nom)
    tous = contacts.get(a["origine_empreinte"], []) if a["type"] != "Internal" else []
    avant = [(d, t) for d, t, _ in tous if a["debut"] and d < a["debut"] and (a["debut"] - d).days < LIEN_JOURS]
    apres = [x for x in tous if a["debut"] and x[0] > a["debut"]]
    precedents = [d for d, _ in avant if (a["debut"] - d).days < 7]
    interne = a["type"] == "Internal"
    return {**a, "statut": statut, "parcours": " → ".join(parcours) or "—",
            "etapes": etapes_parcours(legs), "transfere": _transfere(legs), "interne": interne,
            "interlocuteurs": _interlocuteurs(legs, noms) if interne else None,
            "appelant": None if interne else (a["origine_empreinte"] or "")[:4], "rappels": len(precedents),
            "categorie_txt": CATEGORIES_APPELANT.get(a.get("categorie")),
            "nb_precedents": len(avant), "contexte_appelant": [] if interne else contexte_appelant(a, avant),
            "rappel_en_attente": _a_rappeler(a, statut, apres), "numero": None,
            "couleur_issue": COULEUR_ISSUE.get(a["issue"], "neutre"),
            "couleur_ressenti": COULEUR_RESSENTI.get(a["ressenti"], "neutre")}


def appels(uid, hotel_id, limite: int = 50, debut=None, fin=None) -> list[dict]:
    """Appels les plus récents ; `debut`/`fin` (heure locale) limitent à une période."""
    where, args = ("a.debut >= %s and a.debut < %s", (debut, fin)) if debut and fin else ("true", ())
    with db.web(uid) as c:
        rows, etapes = _lire(c, hotel_id, where, args, limite)
        contacts = _contacts(c, hotel_id, {a["origine_empreinte"] for a in rows if a["origine_empreinte"]})
        noms = telephones.noms_postes(c, hotel_id)
    res = [_enrichir(a, etapes[a["id"]], contacts, noms) for a in rows]
    nums = numeros_visibles(hotel_id, res)
    for a in res:
        a["numero"] = nums.get(a["id"])
    return res


def filtrer(liste: list[dict], filtre: str = "", q: str = "") -> list[dict]:
    """Filtre du journal (tuiles et boutons) et recherche libre dans le résumé, le parcours, le client, le suivi."""
    # Les échanges entre collègues ont leur propre filtre ; ils restent visibles si le standard n'a rien d'autre.
    if filtre == "internes":
        liste = [a for a in liste if a["interne"]]
    elif not all(a["interne"] for a in liste):
        liste = [a for a in liste if not a["interne"]]
    tests = {"rappeler": lambda a: a["rappel_en_attente"],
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
                a.get("interlocuteurs"), a.get("numero"), (a.get("numero") or "").replace(" ", ""),
                a.get("ressenti"), a.get("suivi"), a.get("suivi_service"), a.get("contexte"), a.get("statut"))))
        liste = [a for a in liste if all(m in texte(a) for m in mots)]
    return liste


def tuiles(liste: list[dict]) -> dict:
    """Chiffres des tuiles du journal, sur les appels de la période affichée."""
    entrants = [a for a in liste if a["type"] == "Inbound"]
    rappeler = [a for a in liste if a["rappel_en_attente"]]
    return {"entrants": len(entrants), "repondus": sum(1 for a in entrants if a["statut"] == "Répondu"),
            "reservations": sum(1 for a in liste if a.get("issue") in ("Réservation prise", "Réservation probable")),
            "reservations_faites": sum(1 for a in liste if a.get("issue") == "Réservation prise"),
            "rappeler": len(rappeler), "rappeler_relances": sum(1 for a in rappeler if a["nb_precedents"]),
            "mecontents": sum(1 for a in liste if a.get("ressenti") in ("Mécontent", "Impatient")),
            "analyses": sum(1 for a in liste if a.get("resume"))}


def fil_client(uid, hotel_id, appel_id: int) -> dict | None:
    """Fiche du client de l'appel : tous les appels du même numéro sur 90 jours, du plus ancien au plus récent,
    avec l'appel affiché repéré. Aucune fiche pour un échange interne."""
    with db.web(uid) as c:
        a = c.execute("select case when categorie is null then origine_empreinte end origine_empreinte, debut, type "
                      "from appels where id = %s and hotel_id = %s",
                      (appel_id, hotel_id)).fetchone()
        if not a or not a["origine_empreinte"] or a["type"] == "Internal":
            return None
        rows, etapes = _lire(c, hotel_id, f"a.origine_empreinte = %s and a.type <> 'Internal' "
                             f"and a.debut >= %s - interval '{LIEN_JOURS} days'", (a["origine_empreinte"], a["debut"]))
        contacts = _contacts(c, hotel_id, {a["origine_empreinte"]})
        noms = telephones.noms_postes(c, hotel_id)
    rows.reverse()
    appels_ = [_enrichir(r, etapes[r["id"]], contacts, noms) for r in rows]
    nums = numeros_visibles(hotel_id, appels_)
    for x in appels_:
        x["numero"] = nums.get(x["id"])
    dernier_ctx = next((r["contexte"] for r in reversed(appels_) if r.get("contexte")), None)
    return {"appelant": a["origine_empreinte"][:4], "appels": appels_, "courant": appel_id, "contexte": dernier_ctx,
            "numero": next((nums[x["id"]] for x in reversed(appels_) if x["id"] in nums), None),
            "numero_a_rappeler": next((nums[x["id"]] for x in reversed(appels_) if x["id"] in nums
                                       and x["rappel_en_attente"]), None),
            "a_rappeler": any(x["rappel_en_attente"] for x in appels_),
            "premier": appels_[0]["debut"] if appels_ else None,
            "sans_reponse": sum(1 for x in appels_ if x["type"] == "Inbound" and x["statut"] != "Répondu")}


GENRE_LIBELLE = {"menu": "Menu vocal", "file": "File d'attente", "groupe": "Groupe d'appel"}


def _fleche(prec, e) -> str:
    """Ce qui fait passer l'appel d'une étape à la suivante, quand on le sait."""
    if prec is None:
        return ""
    if prec.get("genre") == "menu":
        for touche, d in (prec.get("touches") or {}).items():
            if isinstance(d, dict) and d.get("numero") and d["numero"] == e["vers_numero"]:
                return f"touche {touche}"
        return ""
    if prec.get("genre") in ("file", "groupe"):
        return "" if e["vers_numero"] in (prec.get("membres") or []) else "débordement"
    if prec["decroche_humain"]:
        return "transfert"
    if e["messagerie"] and e["vers_numero"] == prec["vers_numero"]:
        return ""
    return "renvoi"


def _boite(e, suivante, noms) -> dict:
    num = e["vers_numero"]
    if num == "externe":
        return {"t": "Numéro extérieur" + (f" · {e['numero_ext']}" if e.get("numero_ext") else ""), "s": "décroche · conversation " + duree(e["conversation_s"]) if e["decroche_humain"]
                else "renvoi vers l'extérieur", "cls": "repond" if e["decroche_humain"] else "rate"}
    nom = _groupe(e) or "Étape inconnue"
    genre = e.get("genre") or "poste"
    if e["messagerie"]:
        return {"t": f"Messagerie · {nom}", "cls": "messagerie",
                "s": f"message laissé · {duree(e['conversation_s'])}" if e["conversation_s"] else "messagerie, pas de message"}
    if genre == "menu":
        return {"t": nom, "s": "Menu vocal · voix automatique", "cls": "auto"}
    if genre in ("file", "groupe"):
        membres = e.get("membres") or []
        qui = suivante["vers_numero"] if suivante and suivante["decroche_humain"] and suivante["vers_numero"] in membres else None
        repond = bool(qui) or (e["decroche_humain"] and not suivante)
        attente = f" · attente {duree(e['sonnerie_s'])}" if e["sonnerie_s"] else ""
        return {"t": nom, "s": GENRE_LIBELLE[genre] + attente + ("" if repond else " · personne ne décroche"),
                "cls": "repond" if repond else "rate", "coin": "" if repond else "✗",
                "membres": [{"numero": m, "nom": (noms.get(m) or {}).get("nom"), "oui": m == qui} for m in membres[:12]]}
    titre = nom if num and num in nom else f"{nom} · poste {num}"
    if e["decroche_humain"]:
        return {"t": titre, "s": f"décroche · conversation {duree(e['conversation_s'])}", "cls": "repond", "coin": "✓"}
    return {"t": titre, "s": (f"sonne {duree(e['sonnerie_s'])} · " if e["sonnerie_s"] else "") + "pas de réponse",
            "cls": "rate", "coin": "✗"}


def blocs_parcours(a, legs, noms) -> list[dict]:
    """Le parcours en schéma : départ, une boîte par étape avec la flèche qui y mène, puis la fin de l'appel."""
    heure = a["debut"].strftime("%H:%M") if a["debut"] else ""
    de = legs[0]["de"] if legs else None
    poste = (noms.get(de) or {}).get("nom") or (f"Poste {de}" if de and de != "externe" else "Un poste")
    if a["type"] == "Internal":
        blocs = [{"t": poste, "s": f"appelle un collègue · {heure}", "cls": "depart"}]
    elif a["type"] == "Outbound":
        blocs = [{"t": poste, "s": (f"appelle Client #{a['appelant']}" if a["appelant"] else
                                    "appelle un numéro de l'organisation" if a.get("renvoye") else "appelle un numéro extérieur")
                  + (f" au {a['numero']}" if a.get("numero") else "") + f" · {heure}", "cls": "depart"}]
    else:
        blocs = [{"t": (a["categorie_txt"] + (f" {a['chambre']}" if a.get("chambre") else "") if a.get("categorie_txt") else
                        f"Client #{a['appelant']}" if a["appelant"] else
                        "Appel renvoyé · numéro du client masqué" if a.get("renvoye") else "Appelant inconnu")
                  + (f" · {a['numero']}" if a.get("numero") else ""),
                  "s": (f"appelle le {numero_lisible(a['did'])}" if a.get("did") else "appelle") + f" · {heure}", "cls": "depart"}]
    prec = None
    for i, e in enumerate(legs):
        blocs.append({"fleche": _fleche(prec, e)})
        blocs.append(_boite(e, legs[i + 1] if i + 1 < len(legs) else None, noms))
        prec = e
    fin = [a["statut"]] + ([a["issue"]] if a.get("issue") else []) + (["à rappeler"] if a.get("rappel_en_attente") else [])
    blocs += [{"fleche": ""}, {"t": "Fin de l'échange" if a["type"] == "Internal" else "Fin de l'appel",
                               "s": " · ".join(fin), "cls": "fin-ok" if a["statut"] == "Répondu" else "fin-ko"}]
    return blocs


def detail_appel(uid, hotel_id, appel_id: int) -> dict | None:
    """Un appel avec son parcours en schéma, pour le volet central du journal."""
    with db.web(uid) as c:
        rows, etapes = _lire(c, hotel_id, "a.id = %s", (appel_id,))
        if not rows:
            return None
        contacts = _contacts(c, hotel_id, {rows[0]["origine_empreinte"]} - {None})
        noms = telephones.noms_postes(c, hotel_id)
    a = _enrichir(rows[0], etapes[appel_id], contacts, noms)
    a["numero"] = numeros_visibles(hotel_id, [a]).get(appel_id)
    ext = numeros_etapes(hotel_id, [e["id"] for e in etapes[appel_id] if e["vers_numero"] == "externe"])
    for e in etapes[appel_id]:
        e["numero_ext"] = ext.get(e["id"]) or (a["numero"] if a["type"] == "Outbound" else None)
    return {**a, "blocs": blocs_parcours(a, etapes[appel_id], noms)}


def _sans_accents(t: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(ch) != "Mn")


def duree(s) -> str:
    if s is None:
        return "—"
    s = int(s)
    return f"{s // 60} min {s % 60:02d}" if s >= 60 else f"{s} s"
