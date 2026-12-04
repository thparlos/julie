"""Catalogue d'indicateurs du tableau de bord (onglets Téléphonie et Transferts).

Chaque carte = {id, onglet, titre, aide, type, ok, manque, donnees}. Une carte dont la condition
n'est pas remplie a ok=False et un message `manque` qui dit ce qu'il faut pour l'afficher.
Les onglets Conversationnel et Multilingue sont déclarés ici aussi : leurs cartes restent
indisponibles tant que les synthèses d'appels n'existent pas.

Définitions (modèle de données v1) :
- décroché : au moins une étape décrochée par une personne (conversation > 0, hors messagerie) ;
- issue d'un appel : celle de sa dernière étape ;
- transfert : étape vers un autre service, après un décroché d'un autre service.
"""
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

PERIODES = {"jour": "Aujourd'hui", "7j": "7 derniers jours", "30j": "30 derniers jours", "90j": "3 derniers mois"}
TYPES = {"entrants": ["Inbound"], "sortants": ["Outbound"], "internes": ["Internal"], "tous": ["Inbound", "Outbound", "Internal"]}
JOURS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
ISSUES = ["Répondu", "Messagerie", "Abandonné", "Sans réponse"]


# ----------------------------------------------------------------- lecture
def bornes(periode: str, fuseau: str, du: str = "", au: str = ""):
    maintenant = datetime.now(ZoneInfo(fuseau or "Europe/Paris")).replace(tzinfo=None, microsecond=0)
    if du and au:
        debut = datetime.fromisoformat(du)
        fin = datetime.fromisoformat(au) + timedelta(days=1)
        libelle = f"du {debut:%d/%m/%Y} au {(fin - timedelta(days=1)):%d/%m/%Y}"
    elif periode == "jour":
        debut, fin, libelle = maintenant.replace(hour=0, minute=0, second=0), maintenant, PERIODES["jour"]
    else:
        jours = {"7j": 7, "30j": 30, "90j": 90}.get(periode, 7)
        debut, fin, libelle = maintenant - timedelta(days=jours), maintenant, PERIODES.get(periode, PERIODES["7j"])
    duree = fin - debut
    return debut, fin, debut - duree, debut, libelle


def charger(c, hotel_id, debut, fin, types, service=None, poste=None, did=None):
    appels = c.execute("""select id, debut, type, did, statut_final, duree_s, attente_s, traitement_s, origine_empreinte
                          from appels where hotel_id = %s and debut >= %s and debut < %s and type = any(%s)
                          order by debut""", (hotel_id, debut, fin, types)).fetchall()
    etapes = defaultdict(list)
    if appels:
        for e in c.execute("""select e.appel_id, e.numero, e.vers_numero, e.statut, e.conversation_s, e.sonnerie_s,
                                     e.attente_s, e.messagerie, e.decroche_humain, s.nom service
                              from etapes e left join services s on s.id = e.service_id
                              where e.appel_id = any(%s) order by e.appel_id, e.numero""", ([a["id"] for a in appels],)):
            etapes[e["appel_id"]].append(e)
    res = []
    for a in appels:
        legs = etapes[a["id"]]
        if did and a["did"] != did:
            continue
        if service and not any(e["service"] == service for e in legs):
            continue
        if poste and not any(e["vers_numero"] == poste for e in legs):
            continue
        res.append({**a, "legs": legs})
    return res


def reglages(c, hotel_id):
    h = c.execute("select fuseau, objectif_decroche, jour_debut, jour_fin from hotels where id = %s", (hotel_id,)).fetchone()
    objectifs = {r["nom"]: r["objectif_decroche"] for r in c.execute(
        "select nom, objectif_decroche from services where hotel_id = %s", (hotel_id,))}
    entrants = c.execute("select exists (select 1 from appels where hotel_id = %s and type = 'Inbound') e",
                         (hotel_id,)).fetchone()["e"]
    return {**h, "objectifs": objectifs, "test": not entrants}


# ----------------------------------------------------------------- définitions
def groupe(e):
    return e["service"] or (f"Poste {e['vers_numero']}" if e["vers_numero"] and e["vers_numero"] != "externe" else None)


def decroche(a):
    return any(e["decroche_humain"] for e in a["legs"])


def issue(a):
    d = a["legs"][-1] if a["legs"] else None
    if d and d["decroche_humain"]:
        return "Répondu"
    if d and d["messagerie"]:
        return "Messagerie"
    if str(a["statut_final"] or "").upper() == "ABANDONED" or (d and str(d["statut"] or "").upper() == "ABANDONED"):
        return "Abandonné"
    if not a["legs"] and str(a["statut_final"] or "").upper() == "ANSWERED":
        return "Répondu"
    return "Sans réponse"


def attente_decroche(a):
    """Sonnerie de la première étape décrochée par une personne."""
    for e in a["legs"]:
        if e["decroche_humain"]:
            return e["sonnerie_s"]
    return None


def transferts(a):
    """[(source, destination, décroché)] pour chaque transfert de l'appel."""
    res, legs = [], a["legs"]
    for k, e in enumerate(legs):
        dest = groupe(e)
        if k == 0 or not dest:
            continue
        avant = [p for p in legs[:k] if p["decroche_humain"] and groupe(p) and groupe(p) != dest]
        if avant:
            res.append((groupe(avant[-1]), dest, bool(e["decroche_humain"])))
    return res


def pct(n, d):
    return round(100 * n / d) if d else None


def ecart(v, ref):
    if v is None or ref in (None, 0):
        return None
    return round(100 * (v - ref) / ref)


# ----------------------------------------------------------------- outils de mise en forme
def carte(id_, onglet, titre, type_, aide="", ok=True, manque="", **donnees):
    return {"id": id_, "onglet": onglet, "titre": titre, "aide": aide, "type": type_, "ok": ok,
            "manque": manque if not ok else "", "donnees": donnees if ok else {}}


def absente(id_, onglet, titre, type_, manque, aide=""):
    return carte(id_, onglet, titre, type_, aide, ok=False, manque=manque)


def pas_de_temps(debut, fin):
    jours = (fin - debut).total_seconds() / 86400
    return "heure" if jours <= 1.01 else ("jour" if jours <= 31 else "semaine")


def cle_temps(d, pas):
    if pas == "heure":
        return d.strftime("%Hh")
    if pas == "jour":
        return d.strftime("%d/%m")
    lundi = d - timedelta(days=d.weekday())
    return "sem. " + lundi.strftime("%d/%m")


def axe_temps(debut, fin, pas):
    cles, d = [], debut
    pas_td = {"heure": timedelta(hours=1), "jour": timedelta(days=1), "semaine": timedelta(days=1)}[pas]
    while d < fin:
        k = cle_temps(d, pas)
        if k not in cles:
            cles.append(k)
        d += pas_td
    return cles


def nuit(h, r):
    return not (r["jour_debut"] <= h < r["jour_fin"])


# ----------------------------------------------------------------- calcul
def calculer(c, hotel_id, periode="7j", comparer="precedente", type_="", service="", poste="", did="", du="", au=""):
    r = reglages(c, hotel_id)
    types = TYPES.get(type_) or (TYPES["tous"][:1] + (["Internal"] if r["test"] else []))
    debut, fin, cdebut, cfin, libelle = bornes(periode, r["fuseau"], du, au)
    A = charger(c, hotel_id, debut, fin, types, service or None, poste or None, did or None)
    B = charger(c, hotel_id, cdebut, cfin, types, service or None, poste or None, did or None) if comparer == "precedente" else []
    tous = charger(c, hotel_id, debut, fin, TYPES["tous"], service or None, poste or None, did or None)
    contexte = {"periode": libelle, "comparaison": "période précédente" if comparer == "precedente" else None,
                "test": r["test"] and not type_, "jour_debut": r["jour_debut"], "jour_fin": r["jour_fin"],
                "objectif": r["objectif_decroche"], "appels": len(A),
                "services": sorted({groupe(e) for a in tous for e in a["legs"] if e["service"]}),
                "numeros": sorted({a["did"] for a in tous if a["did"]})}
    cartes = telephonie(A, B, tous, debut, fin, r) + transferts_onglet(A, B, debut, fin, r) + conversationnel() + multilingue()
    return {"contexte": contexte, "cartes": cartes, "calcule_le": datetime.now(ZoneInfo(r["fuseau"])).strftime("%d/%m à %H:%M")}


def tuile(nom, valeur, ref, unite="", format_=None, inverse=False, objectif=None):
    return {"nom": nom, "valeur": valeur, "unite": unite, "format": format_, "ecart": ecart(valeur, ref),
            "inverse": inverse, "objectif": objectif}


# ----------------------------------------------------------------- onglet 1
def telephonie(A, B, tous, debut, fin, r):
    o, res = "telephonie", []
    conv = lambda L: sum(e["conversation_s"] or 0 for a in L for e in a["legs"] if e["decroche_humain"])
    distincts = lambda L: len({a["origine_empreinte"] for a in L if a["origine_empreinte"]})

    def part_rappels(L):
        vus, n = defaultdict(list), 0
        for a in L:
            if a["origine_empreinte"]:
                vus[a["origine_empreinte"]].append(a["debut"])
        for ds in vus.values():
            n += sum(1 for i, d in enumerate(ds) if i and (d - ds[i - 1]).days < 7)
        return pct(n, len(L))

    emis = [a for a in tous if a["type"] == "Outbound"]
    res.append(carte("tel-tuiles", o, "En bref", "tuiles", tuiles=[
        tuile("Appels" + (" (entrants et internes)" if r["test"] else " reçus"), len(A), len(B) if B else None),
        tuile("Appels émis", len(emis), None),
        tuile("Conversation totale", conv(A), conv(B) if B else None, format_="duree"),
        tuile("Appelants distincts", distincts(A), distincts(B) if B else None),
        tuile("Part de rappels sous 7 jours", part_rappels(A), part_rappels(B) if B else None, unite=" %", inverse=True)]))

    if not A:
        manque = "Aucun appel sur cette période avec ces filtres."
        for id_, titre, t in (("tel-volume", "Volume dans le temps", "ligne"), ("tel-profil", "Profil de la journée", "heures"),
                              ("tel-chaleur", "Jour × heure", "chaleur"), ("tel-semaines", "Semaine contre semaine", "barres"),
                              ("tel-types", "Répartition par type", "empile"), ("tel-numeros", "Par numéro appelé", "barres"),
                              ("tel-services", "Par service", "barres"), ("tel-durees", "Durées d'appel", "barres"),
                              ("tel-fideles", "Appelants qui rappellent", "barres")):
            res.append(absente(id_, o, titre, t, manque))
        return res

    pas = pas_de_temps(debut, fin)
    axe = axe_temps(debut, fin, pas)
    cA = Counter(cle_temps(a["debut"], pas) for a in A)
    series = [{"nom": "Période", "valeurs": [cA.get(k, 0) for k in axe]}]
    if B:
        cB = Counter(cle_temps(a["debut"] + (fin - debut), pas) for a in B)
        series.append({"nom": "Période précédente", "valeurs": [cB.get(k, 0) for k in axe], "comparaison": True})
    res.append(carte("tel-volume", o, "Volume dans le temps", "ligne",
                     aide=f"Nombre d'appels par {pas}.", axe=axe, series=series, unite="appels"))

    jours = {a["debut"].date() for a in A}
    if len(jours) >= 2:
        par_h = Counter(a["debut"].hour for a in A)
        par_hB = Counter(a["debut"].hour for a in B)
        joursB = {a["debut"].date() for a in B} or {0}
        res.append(carte("tel-profil", o, "Profil de la journée", "heures",
                         aide="Moyenne d'appels par heure sur les jours de la période. Bleu foncé : nuit.",
                         valeurs=[round(par_h.get(h, 0) / len(jours), 1) for h in range(24)],
                         comparaison=[round(par_hB.get(h, 0) / len(joursB), 1) for h in range(24)] if B else None,
                         nuit=[nuit(h, r) for h in range(24)], unite="appels / jour"))
    else:
        res.append(absente("tel-profil", o, "Profil de la journée", "heures", "Il faut des appels sur au moins 2 jours."))

    if (max(a["debut"] for a in A) - min(a["debut"] for a in A)).days >= 6:
        grille = Counter((a["debut"].weekday(), a["debut"].hour) for a in A)
        res.append(carte("tel-chaleur", o, "Jour × heure", "chaleur", aide="Nombre d'appels par jour de la semaine et par heure.",
                         jours=JOURS, valeurs=[[h, j, grille.get((j, h), 0)] for j in range(7) for h in range(24)],
                         max=max(grille.values())))
    else:
        res.append(absente("tel-chaleur", o, "Jour × heure", "chaleur", "Il faut au moins 7 jours d'appels."))

    semaines = sorted({a["debut"].date() - timedelta(days=a["debut"].weekday()) for a in A})
    if len(semaines) >= 2:
        sem = semaines[-6:]
        g = Counter((a["debut"].date() - timedelta(days=a["debut"].weekday()), a["debut"].weekday()) for a in A)
        res.append(carte("tel-semaines", o, "Semaine contre semaine", "barres", aide="Appels par jour, une couleur par semaine (la plus récente en foncé).",
                         categories=JOURS, series=[{"nom": f"sem. du {s:%d/%m}", "valeurs": [g.get((s, j), 0) for j in range(7)]} for s in sem],
                         ordonnees=True))
    else:
        res.append(absente("tel-semaines", o, "Semaine contre semaine", "barres", "Il faut des appels sur au moins 2 semaines."))

    noms = {"Inbound": "Entrants", "Outbound": "Sortants", "Internal": "Internes"}
    ct = Counter(noms.get(a["type"], a["type"] or "Inconnu") for a in tous)
    if len(ct) >= 2:
        res.append(carte("tel-types", o, "Répartition par type", "empile", aide="Tous les appels de la période, quel que soit le filtre de type.",
                         parts=[{"nom": k, "valeur": v} for k, v in ct.most_common()]))
    else:
        res.append(absente("tel-types", o, "Répartition par type", "empile", "Un seul type d'appel sur la période."))

    cd = Counter(a["did"] for a in A if a["did"])
    if len(cd) >= 2:
        res.append(carte("tel-numeros", o, "Par numéro appelé", "barres", horizontal=True,
                         categories=[k for k, _ in cd.most_common(12)], series=[{"nom": "Appels", "valeurs": [v for _, v in cd.most_common(12)]}]))
    else:
        res.append(absente("tel-numeros", o, "Par numéro appelé", "barres", "Il faut au moins 2 numéros de l'hôtel appelés."))

    cs = Counter(g for a in A for g in {groupe(e) for e in a["legs"] if groupe(e)})
    if cs:
        res.append(carte("tel-services", o, "Par service", "barres", horizontal=True, aide="Appels qui sont passés par chaque service ou poste.",
                         categories=[k for k, _ in cs.most_common(12)], series=[{"nom": "Appels", "valeurs": [v for _, v in cs.most_common(12)]}]))
    else:
        res.append(absente("tel-services", o, "Par service", "barres", "Associez les postes à des services dans l'intégration."))

    tranches = [("< 30 s", 0, 30), ("30 s – 2 min", 30, 120), ("2 – 5 min", 120, 300), ("> 5 min", 300, 10 ** 9)]
    if len(A) >= 20:
        d = Counter(next(n for n, lo, hi in tranches if lo <= (a["traitement_s"] or a["duree_s"] or 0) < hi) for a in A)
        res.append(carte("tel-durees", o, "Durées d'appel", "barres", categories=[n for n, *_ in tranches],
                         series=[{"nom": "Appels", "valeurs": [d.get(n, 0) for n, *_ in tranches]}]))
    else:
        res.append(absente("tel-durees", o, "Durées d'appel", "barres", f"Il faut au moins 20 appels ({len(A)} pour l'instant)."))

    entrants = [a for a in A if a["type"] == "Inbound"]
    if len(entrants) >= 20:
        nb = Counter(a["origine_empreinte"] for a in entrants if a["origine_empreinte"])
        rep = Counter(min(n, 4) for n in nb.values())
        res.append(carte("tel-fideles", o, "Appelants qui rappellent", "barres", aide="Nombre d'appelants selon leur nombre d'appels sur la période.",
                         categories=["1 appel", "2 appels", "3 appels", "4 et plus"],
                         series=[{"nom": "Appelants", "valeurs": [rep.get(i, 0) for i in (1, 2, 3, 4)]}]))
    else:
        res.append(absente("tel-fideles", o, "Appelants qui rappellent", "barres", "Il faut au moins 20 appels entrants."))
    return res


# ----------------------------------------------------------------- onglet 2
def transferts_onglet(A, B, debut, fin, r):
    o, res = "transferts", []
    obj = r["objectif_decroche"]
    taux = lambda L: pct(sum(1 for a in L if decroche(a)), len(L))
    att = lambda L: (round(statistics.mean(v)) if (v := [x for a in L if (x := attente_decroche(a)) is not None]) else None)
    sans = lambda L: sum(1 for a in L if issue(a) in ("Sans réponse", "Abandonné"))
    mess = lambda L: sum(1 for a in L if issue(a) == "Messagerie")

    def taux_tr(L):
        t = [x for a in L for x in transferts(a)]
        return pct(sum(1 for x in t if x[2]), len(t))

    res.append(carte("tr-tuiles", o, "En bref", "tuiles", tuiles=[
        tuile("Taux de décroché", taux(A), taux(B) if B else None, unite=" %", objectif=obj),
        tuile("Attente avant décroché", att(A), att(B) if B else None, format_="duree", inverse=True),
        tuile("Sans réponse ou abandonnés", sans(A), sans(B) if B else None, inverse=True),
        tuile("Finis en messagerie", mess(A), mess(B) if B else None, inverse=True),
        tuile("Décroché après transfert", taux_tr(A), taux_tr(B) if B else None, unite=" %")]))

    T = [(a, x) for a in A for x in transferts(a)]
    if len(A) >= 10:
        premier = sum(1 for a in A if a["legs"] and a["legs"][0]["decroche_humain"])
        transf = {id(a) for a, _ in T}
        transf_ok = {id(a) for a, x in T if x[2]}
        etapes = [("Appels reçus", len(A)), ("Décrochés au 1er poste", premier), ("Transférés", len(transf)),
                  ("Décrochés après transfert", len(transf_ok))]
        res.append(carte("tr-entonnoir", o, "Parcours d'un appel", "entonnoir", etapes=[{"nom": n, "valeur": v} for n, v in etapes],
                         fins=[{"nom": n, "valeur": sum(1 for a in A if issue(a) == n)} for n in ISSUES]))
    else:
        res.append(absente("tr-entonnoir", o, "Parcours d'un appel", "entonnoir", f"Il faut au moins 10 appels ({len(A)} pour l'instant)."))

    par_s = defaultdict(lambda: [0, 0])
    for a in A:
        for g in {groupe(e) for e in a["legs"] if groupe(e)}:
            par_s[g][0] += 1
            par_s[g][1] += any(e["decroche_humain"] for e in a["legs"] if groupe(e) == g)
    if par_s:
        noms = sorted(par_s, key=lambda g: -par_s[g][0])[:12]
        res.append(carte("tr-services", o, "Taux de décroché par service", "barres", horizontal=True, pourcent=True,
                         aide=f"Trait : objectif du service (global : {obj} %).",
                         categories=noms, series=[{"nom": "Décroché", "valeurs": [pct(par_s[g][1], par_s[g][0]) for g in noms]}],
                         objectifs=[r["objectifs"].get(g) or obj for g in noms],
                         effectifs=[par_s[g][0] for g in noms]))
    else:
        res.append(absente("tr-services", o, "Taux de décroché par service", "barres", "Associez les postes à des services dans l'intégration."))

    if len({a["debut"].date() for a in A}) >= 7:
        pas = "jour" if (fin - debut).days <= 31 else "semaine"
        axe = axe_temps(debut, fin, pas)
        g = defaultdict(lambda: [0, 0])
        for a in A:
            k = cle_temps(a["debut"], pas)
            g[k][0] += 1
            g[k][1] += decroche(a)
        res.append(carte("tr-temps", o, "Taux de décroché dans le temps", "ligne", pourcent=True, objectif=obj, axe=axe,
                         series=[{"nom": "Taux de décroché", "valeurs": [pct(g[k][1], g[k][0]) for k in axe]}], unite="%"))
    else:
        res.append(absente("tr-temps", o, "Taux de décroché dans le temps", "ligne", "Il faut des appels sur au moins 7 jours."))

    if len(A) >= 50:
        g = defaultdict(lambda: [0, 0])
        for a in A:
            g[a["debut"].hour][0] += 1
            g[a["debut"].hour][1] += decroche(a)
        res.append(carte("tr-heures", o, "Taux de décroché par heure", "heures", pourcent=True, objectif=obj,
                         aide="Bleu foncé : nuit. Les heures sans appel restent vides.",
                         valeurs=[pct(g[h][1], g[h][0]) for h in range(24)], nuit=[nuit(h, r) for h in range(24)], unite="%"))
        med = defaultdict(list)
        for a in A:
            v = attente_decroche(a)
            if v is not None:
                med[a["debut"].hour].append(v)
        res.append(carte("tr-attente-heure", o, "Attente avant décroché au fil de la journée", "heures",
                         aide="Sonnerie médiane avant décroché, par heure. Bleu foncé : nuit.",
                         valeurs=[round(statistics.median(med[h])) if med[h] else None for h in range(24)],
                         nuit=[nuit(h, r) for h in range(24)], unite="s"))
    else:
        manque = f"Il faut au moins 50 appels ({len(A)} pour l'instant)."
        res.append(absente("tr-heures", o, "Taux de décroché par heure", "heures", manque))
        res.append(absente("tr-attente-heure", o, "Attente avant décroché au fil de la journée", "heures", manque))

    attentes = [v for a in A if (v := attente_decroche(a)) is not None]
    tranches = [("< 10 s", 0, 10), ("10 – 20 s", 10, 20), ("20 – 40 s", 20, 40), ("> 40 s", 40, 10 ** 9)]
    if len(attentes) >= 20:
        d = Counter(next(n for n, lo, hi in tranches if lo <= v < hi) for v in attentes)
        res.append(carte("tr-attente", o, "Attente avant décroché", "barres", aide="Appels décrochés selon le temps de sonnerie.",
                         categories=[n for n, *_ in tranches], series=[{"nom": "Appels", "valeurs": [d.get(n, 0) for n, *_ in tranches]}]))
    else:
        res.append(absente("tr-attente", o, "Attente avant décroché", "barres", f"Il faut au moins 20 appels décrochés ({len(attentes)} pour l'instant)."))

    if len(T) >= 5:
        flux = Counter((x[0], x[1]) for _, x in T)
        ok = Counter((x[0], x[1]) for _, x in T if x[2])
        res.append(carte("tr-flux", o, "Qui transfère vers qui", "flux", aide="Épaisseur : nombre de transferts. Au survol : part décrochée.",
                         liens=[{"source": s, "cible": d, "valeur": n, "decroches": ok.get((s, d), 0)} for (s, d), n in flux.most_common(20)]))
        par_dest = defaultdict(Counter)
        for a, x in T:
            par_dest[x[1]][issue(a) if a["legs"] and groupe(a["legs"][-1]) == x[1] else ("Répondu" if x[2] else "Sans réponse")] += 1
        dests = sorted(par_dest, key=lambda d: -sum(par_dest[d].values()))
        res.append(carte("tr-issues", o, "Issue des transferts", "empile_groupes", aide="Pour chaque service destinataire, ce que deviennent les appels transférés.",
                         categories=dests, series=[{"nom": n, "valeurs": [par_dest[d].get(n, 0) for d in dests]} for n in ISSUES]))
    else:
        manque = f"Il faut au moins 5 transferts ({len(T)} pour l'instant)."
        res.append(absente("tr-flux", o, "Qui transfère vers qui", "flux", manque))
        res.append(absente("tr-issues", o, "Issue des transferts", "empile_groupes", manque))

    perdus = []
    par_corr = defaultdict(list)
    for a in A:
        if a["origine_empreinte"]:
            par_corr[a["origine_empreinte"]].append(a)
    for a in A:
        if a["type"] == "Inbound" and issue(a) in ("Sans réponse", "Abandonné", "Messagerie") and a["origine_empreinte"]:
            suite = [b for b in par_corr[a["origine_empreinte"]] if b["debut"] > a["debut"] and (b["debut"] - a["debut"]) <= timedelta(hours=1)]
            if not suite:
                perdus.append({"date": a["debut"].strftime("%d/%m %H:%M"), "appelant": "Client #" + a["origine_empreinte"][:4],
                               "issue": issue(a), "service": " → ".join(dict.fromkeys(g for e in a["legs"] if (g := groupe(e)))) or "—"})
    if perdus:
        res.append(carte("tr-perdus", o, "Appels perdus à rappeler", "liste",
                         aide="Appels entrants sans réponse, sans nouvel échange avec ce client dans l'heure.",
                         colonnes=["Date", "Appelant", "Parcours", "Issue"],
                         lignes=[[p["date"], p["appelant"], p["service"], p["issue"]] for p in reversed(perdus[-30:])], total=len(perdus)))
    else:
        res.append(absente("tr-perdus", o, "Appels perdus à rappeler", "liste", "Aucun appel entrant perdu sur la période."))

    hold = Counter()
    for a in A:
        for e in a["legs"]:
            if (e["attente_s"] or 0) > 0 and groupe(e):
                hold[groupe(e)] += e["attente_s"]
    if hold:
        res.append(carte("tr-attente-conv", o, "Mise en attente pendant l'appel", "barres", horizontal=True, duree=True,
                         categories=list(hold), series=[{"nom": "Mise en attente", "valeurs": list(hold.values())}]))
    else:
        res.append(absente("tr-attente-conv", o, "Mise en attente pendant l'appel", "barres", "Aucune mise en attente sur la période."))
    return res


# ----------------------------------------------------------------- onglets 3 et 4 (à venir)
MANQUE_SYNTH = "Disponible dès que le traitement de l'audio (transcription, sujets, synthèse anonymisée) sera activé."


def conversationnel():
    o = "conversationnel"
    return [absente(i, o, t, ty, MANQUE_SYNTH) for i, t, ty in (
        ("cv-tuiles", "En bref", "tuiles"), ("cv-sujets", "Sujets les plus fréquents", "barres"),
        ("cv-services", "Sujets par service", "chaleur"), ("cv-longs", "Sujets qui prennent le plus de temps", "barres"),
        ("cv-hausse", "Sujets en hausse", "liste"), ("cv-heures", "Sujets selon l'heure", "barres"),
        ("cv-issues", "Issue des appels", "empile"), ("cv-sans-reponse", "Questions sans réponse", "liste"),
        ("cv-nouveaux", "Nouveaux sujets à valider", "liste"), ("cv-exemples", "Exemples de synthèses", "liste"))]


def multilingue():
    o = "multilingue"
    return [absente(i, o, t, ty, MANQUE_SYNTH) for i, t, ty in (
        ("ml-tuiles", "En bref", "tuiles"), ("ml-langues", "Répartition des langues", "barres"),
        ("ml-temps", "Langues dans le temps", "ligne"), ("ml-heures", "Langues selon l'heure", "barres"),
        ("ml-services", "Langues par service et par numéro", "chaleur"), ("ml-qualite", "Qualité de service par langue", "barres"),
        ("ml-sujets", "Sujets par langue", "barres"), ("ml-bascule", "Appels passés d'une langue à l'autre", "liste"))]
