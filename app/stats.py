"""Catalogue d'indicateurs du tableau de bord (onglets Téléphonie et Transferts).

Chaque carte = {id, onglet, titre, aide, type, ok, manque, donnees}. Une carte dont la condition
n'est pas remplie a ok=False et un message `manque` qui dit ce qu'il faut pour l'afficher.
Les onglets Conversationnel et Multilingue se nourrissent des synthèses d'appels (audio.py) :
sujets, issue et langues, comptés ici en SQL/Python, jamais par l'IA.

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
def libelle_instant(d) -> str:
    return f"{d:%d/%m/%Y} {d.hour} h" + (f"{d:%M}" if d.minute else "")


def bornes(periode: str, fuseau: str, du: str = "", au: str = ""):
    maintenant = datetime.now(ZoneInfo(fuseau or "Europe/Paris")).replace(tzinfo=None, microsecond=0)
    if du and au and ("T" in du or "T" in au):     # période personnalisée avec les heures (12/12 8 h → 14/12 18 h)
        debut, fin = datetime.fromisoformat(du), datetime.fromisoformat(au)
        if fin <= debut:
            debut, fin = fin, debut
        libelle = f"du {libelle_instant(debut)} au {libelle_instant(fin)}"
    elif du and au:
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
    # un numéro classé (chambres, équipe, partenaire, relais) n'est pas un client identifiable
    appels = c.execute("""select id, debut, type, did, statut_final, duree_s, attente_s, traitement_s,
                                 case when categorie is null then origine_empreinte end origine_empreinte, categorie
                          from appels where hotel_id = %s and debut >= %s and debut < %s and type = any(%s)
                          order by debut""", (hotel_id, debut, fin, types)).fetchall()
    etapes = defaultdict(list)
    if appels:
        for e in c.execute("""select e.appel_id, e.numero, e.heure, e.vers_numero, e.statut, e.conversation_s, e.sonnerie_s,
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
    h = c.execute("select fuseau, objectif_decroche, jour_debut, jour_fin, transcription from hotels where id = %s",
                  (hotel_id,)).fetchone()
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
    syn = syntheses(c, [a["id"] for a in A + B])
    cartes = (telephonie(A, B, tous, debut, fin, r) + transferts_onglet(A, B, debut, fin, r)
              + conversationnel(A, B, syn, debut, fin, r) + multilingue(A, syn, debut, fin, r))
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
        res.append(absente("tel-numeros", o, "Par numéro appelé", "barres", "Il faut au moins 2 numéros de l'organisation appelés."))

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


# ----------------------------------------------------------------- onglets 3 et 4 (synthèses d'appels)
TRANCHES = [("Nuit (0-7h)", 0, 7), ("Matin (7-11h)", 7, 11), ("Midi (11-14h)", 11, 14),
            ("Après-midi (14-18h)", 14, 18), ("Soirée (18-22h)", 18, 22), ("Fin de soirée (22-24h)", 22, 24)]
NOMS_LANGUES = {
    "fr": "Français", "en": "Anglais", "es": "Espagnol", "de": "Allemand", "it": "Italien", "pt": "Portugais",
    "nl": "Néerlandais", "ar": "Arabe", "zh": "Chinois", "ja": "Japonais", "ko": "Coréen", "ru": "Russe",
    "uk": "Ukrainien", "pl": "Polonais", "tr": "Turc", "he": "Hébreu", "el": "Grec", "sv": "Suédois",
    "da": "Danois", "no": "Norvégien", "fi": "Finnois", "cs": "Tchèque", "ro": "Roumain", "hu": "Hongrois",
    "hi": "Hindi", "th": "Thaï", "vi": "Vietnamien", "id": "Indonésien", "ca": "Catalan", "eu": "Basque",
}


def langue(code):
    return NOMS_LANGUES.get(code or "", (code or "?").upper()) if code else "Non détectée"


def tranche(d):
    return next(n for n, lo, hi in TRANCHES if lo <= d.hour < hi)


def syntheses(c, ids):
    """{appel_id: {langue, langues, resume, issue, sujets: [{sujet, statut, service, extrait, repondu, cree_le}]}}"""
    res = {}
    if not ids:
        return res
    for y in c.execute("select appel_id, langue, langues, resume, issue from syntheses where appel_id = any(%s)", (ids,)):
        res[y["appel_id"]] = {**y, "sujets": []}
    if res:
        for s in c.execute("""select s.appel_id, k.libelle sujet, k.statut, k.cree_le, v.nom service, s.extrait, s.repondu
                              from sujets s join sujets_catalogue k on k.id = s.sujet_id
                              left join services v on v.id = s.service_id
                              where s.appel_id = any(%s) order by s.id""", (list(res),)):
            if s["appel_id"] in res:
                res[s["appel_id"]]["sujets"].append(s)
    return res


def _manque_synth(r, n_ok):
    if not r.get("transcription"):
        return "Activez l'analyse des conversations dans Réglages (enregistrement des appels activé dans Yeastar)."
    return "Aucun appel analysé sur cette période pour l'instant : l'analyse passe toutes les 5 minutes." if not n_ok \
        else "Pas encore assez d'appels analysés sur cette période."


def _conv(a):
    return sum(e["conversation_s"] or 0 for e in a["legs"] if e["decroche_humain"])


def conversationnel(A, B, syn, debut, fin, r):
    o, res = "conversationnel", []
    SA = [(a, syn[a["id"]]) for a in A if a["id"] in syn]
    SB = [(a, syn[a["id"]]) for a in B if a["id"] in syn]
    titres = (("cv-tuiles", "En bref", "tuiles"), ("cv-sujets", "Sujets les plus fréquents", "barres"),
              ("cv-services", "Sujets par service", "empile_groupes"), ("cv-longs", "Sujets qui prennent le plus de temps", "barres"),
              ("cv-hausse", "Sujets en hausse", "liste"), ("cv-heures", "Sujets selon l'heure", "barres"),
              ("cv-issues", "Issue des appels", "empile"), ("cv-sans-reponse", "Questions sans réponse", "liste"),
              ("cv-nouveaux", "Nouveaux sujets", "liste"), ("cv-exemples", "Exemples de synthèses", "liste"))
    if not SA:
        return [absente(i, o, t, ty, _manque_synth(r, 0)) for i, t, ty in titres]

    decroches = [a for a in A if decroche(a)]
    sujets_appel = lambda L: Counter(x for _, y in L for x in {s["sujet"] for s in y["sujets"]})
    cA, cB = sujets_appel(SA), sujets_appel(SB)
    sans_rep = [(a, s) for a, y in SA for s in y["sujets"] if s["repondu"] is False]
    sans_repB = sum(1 for _, y in SB for s in y["sujets"] if s["repondu"] is False)
    rappel = lambda L: sum(1 for _, y in L if y["issue"] in ("Rappel nécessaire", "Non résolu"))
    res.append(carte("cv-tuiles", o, "En bref", "tuiles", tuiles=[
        tuile("Appels analysés", len(SA), len(SB) if B else None),
        tuile("Part des appels décrochés analysés", pct(len(SA), len(decroches)), None, unite=" %"),
        tuile("Sujets différents", len(cA), len(cB) if B else None),
        tuile("Questions sans réponse", len(sans_rep), sans_repB if B else None, inverse=True),
        tuile("À rappeler ou non résolus", rappel(SA), rappel(SB) if B else None, inverse=True)]))

    top = [k for k, _ in cA.most_common(12)]
    if top:
        series = [{"nom": "Appels", "valeurs": [cA[k] for k in top]}]
        if B:
            series.append({"nom": "Période précédente", "valeurs": [cB.get(k, 0) for k in top]})
        res.append(carte("cv-sujets", o, "Sujets les plus fréquents", "barres", horizontal=True,
                         aide="Nombre d'appels où chaque sujet a été abordé.", categories=top, series=series))
    else:
        res.append(absente("cv-sujets", o, "Sujets les plus fréquents", "barres", "Aucun sujet relevé sur cette période."))

    par_srv = defaultdict(Counter)
    for _, y in SA:
        for s in y["sujets"]:
            if s["service"]:
                par_srv[s["service"]][s["sujet"]] += 1
    if par_srv and top:
        srv = sorted(par_srv, key=lambda k: -sum(par_srv[k].values()))[:10]
        top6 = [k for k in top if any(par_srv[v][k] for v in srv)][:6]
        res.append(carte("cv-services", o, "Sujets par service", "empile_groupes",
                         aide="Questions traitées par chaque service, pour les sujets les plus fréquents.",
                         categories=srv, series=[{"nom": k, "valeurs": [par_srv[v][k] for v in srv]} for k in top6]))
    else:
        res.append(absente("cv-services", o, "Sujets par service", "empile_groupes",
                           "Associez les postes à des services dans l'intégration."))

    durees = defaultdict(list)
    for a, y in SA:
        for k in {s["sujet"] for s in y["sujets"]}:
            durees[k].append(_conv(a))
    longs = sorted(((k, statistics.mean(v)) for k, v in durees.items() if len(v) >= 3), key=lambda x: -x[1])[:10]
    if longs:
        res.append(carte("cv-longs", o, "Sujets qui prennent le plus de temps", "barres", horizontal=True, duree=True,
                         aide="Durée moyenne de conversation des appels où le sujet est abordé (au moins 3 appels).",
                         categories=[k for k, _ in longs], series=[{"nom": "Durée moyenne", "valeurs": [round(v) for _, v in longs]}]))
    else:
        res.append(absente("cv-longs", o, "Sujets qui prennent le plus de temps", "barres",
                           "Il faut au moins 3 appels analysés sur un même sujet."))

    if B and SB:
        hausses = sorted(((k, n, cB.get(k, 0)) for k, n in cA.items() if n >= 3 and n > cB.get(k, 0)),
                         key=lambda x: -(x[1] - x[2]))[:10]
        if hausses:
            res.append(carte("cv-hausse", o, "Sujets en hausse", "liste", aide="Sujets plus fréquents que sur la période précédente.",
                             colonnes=["Sujet", "Période", "Précédente", "Évolution"],
                             lignes=[[k, str(n), str(p), f"+{n - p}" + (f" (+{pct(n - p, p)} %)" if p else "")] for k, n, p in hausses],
                             total=len(hausses)))
        else:
            res.append(absente("cv-hausse", o, "Sujets en hausse", "liste", "Aucun sujet en nette hausse sur la période."))
    else:
        res.append(absente("cv-hausse", o, "Sujets en hausse", "liste", "Il faut des appels analysés sur la période précédente."))

    if len(SA) >= 10 and top:
        top5 = top[:5]
        g = Counter((tranche(a["debut"]), s["sujet"]) for a, y in SA for s in y["sujets"])
        res.append(carte("cv-heures", o, "Sujets selon l'heure", "barres", aide="Les 5 sujets les plus fréquents, par moment de la journée.",
                         categories=[n for n, *_ in TRANCHES], series=[{"nom": k, "valeurs": [g[(n, k)] for n, *_ in TRANCHES]} for k in top5]))
    else:
        res.append(absente("cv-heures", o, "Sujets selon l'heure", "barres", f"Il faut au moins 10 appels analysés ({len(SA)} pour l'instant)."))

    ci = Counter(y["issue"] or "Autre" for _, y in SA)
    res.append(carte("cv-issues", o, "Issue des appels", "empile", aide="Ce que le client a obtenu, d'après la conversation.",
                     parts=[{"nom": k, "valeur": v} for k, v in ci.most_common()]))

    if sans_rep:
        lignes = [[a["debut"].strftime("%d/%m %H:%M"), s["sujet"], s["service"] or "—", s["extrait"] or "—"]
                  for a, s in sorted(sans_rep, key=lambda x: x[0]["debut"], reverse=True)[:30]]
        res.append(carte("cv-sans-reponse", o, "Questions sans réponse", "liste", aide="Questions pour lesquelles le client n'a pas eu de réponse.",
                         colonnes=["Date", "Sujet", "Service", "Question"], lignes=lignes, total=len(sans_rep)))
    else:
        res.append(absente("cv-sans-reponse", o, "Questions sans réponse", "liste", "Toutes les questions ont reçu une réponse."))

    nouveaux = {}
    for a, y in SA:
        for s in y["sujets"]:
            if s["statut"] == "propose" and s["cree_le"] and s["cree_le"].replace(tzinfo=None) >= debut - timedelta(days=1):
                n = nouveaux.setdefault(s["sujet"], [0, a["debut"], s["extrait"]])
                n[0] += 1
    if nouveaux:
        lignes = [[k, str(v[0]), v[1].strftime("%d/%m"), v[2] or "—"] for k, v in sorted(nouveaux.items(), key=lambda x: -x[1][0])[:30]]
        res.append(carte("cv-nouveaux", o, "Nouveaux sujets", "liste", aide="Sujets apparus pour la première fois sur la période.",
                         colonnes=["Sujet", "Appels", "Vu le", "Exemple"], lignes=lignes, total=len(nouveaux)))
    else:
        res.append(absente("cv-nouveaux", o, "Nouveaux sujets", "liste", "Aucun nouveau sujet sur la période."))

    ex = sorted(SA, key=lambda x: x[0]["debut"], reverse=True)
    res.append(carte("cv-exemples", o, "Exemples de synthèses", "liste", aide="Synthèses anonymisées des derniers appels analysés.",
                     colonnes=["Date", "Langue", "Synthèse", "Issue"],
                     lignes=[[a["debut"].strftime("%d/%m %H:%M"), langue(y["langue"]), y["resume"], y["issue"] or "—"] for a, y in ex[:20]],
                     total=len(ex)))
    return res


def multilingue(A, syn, debut, fin, r):
    o, res = "multilingue", []
    SA = [(a, syn[a["id"]]) for a in A if a["id"] in syn and syn[a["id"]]["langue"]]
    titres = (("ml-tuiles", "En bref", "tuiles"), ("ml-langues", "Répartition des langues", "barres"),
              ("ml-temps", "Langues dans le temps", "barres"), ("ml-heures", "Langues selon l'heure", "barres"),
              ("ml-services", "Langues par service", "empile_groupes"), ("ml-qualite", "Durée de conversation par langue", "barres"),
              ("ml-sujets", "Sujets par langue", "empile_groupes"), ("ml-bascule", "Appels passés d'une langue à l'autre", "liste"))
    if not SA:
        return [absente(i, o, t, ty, _manque_synth(r, 0)) for i, t, ty in titres]

    cl = Counter(langue(y["langue"]) for _, y in SA)
    etr = [x for x in SA if x[1]["langue"] != "fr"]
    autres = [(k, v) for k, v in cl.most_common() if k != "Français"]
    bascules = [(a, y) for a, y in SA if len(y["langues"] or []) > 1]
    res.append(carte("ml-tuiles", o, "En bref", "tuiles", tuiles=[
        tuile("Appels analysés", len(SA), None),
        tuile("Langues entendues", len(cl), None),
        tuile("Appels dans une autre langue que le français", pct(len(etr), len(SA)), None, unite=" %"),
        tuile("Appels passés d'une langue à l'autre", len(bascules), None)]))
    if autres:
        res[-1]["donnees"]["tuiles"].insert(3, {"nom": "Langue étrangère la plus fréquente", "valeur": None, "unite": "",
                                                "format": None, "ecart": None, "inverse": False, "objectif": None,
                                                "texte": f"{autres[0][0]} ({autres[0][1]})"})

    ordre = [k for k, _ in cl.most_common()]
    res.append(carte("ml-langues", o, "Répartition des langues", "barres", horizontal=True,
                     aide="Langue principale du client.", categories=ordre[:12],
                     series=[{"nom": "Appels", "valeurs": [cl[k] for k in ordre[:12]]}]))
    top = ordre[:5]

    jours = {a["debut"].date() for a, _ in SA}
    if len(jours) >= 2 and len(ordre) >= 2:
        pas = "jour" if (fin - debut).days <= 31 else "semaine"
        axe = axe_temps(debut, fin, pas)
        g = Counter((cle_temps(a["debut"], pas), langue(y["langue"])) for a, y in SA)
        res.append(carte("ml-temps", o, "Langues dans le temps", "barres", aide=f"Appels analysés par {pas} et par langue.",
                         categories=axe, series=[{"nom": k, "valeurs": [g[(t, k)] for t in axe]} for k in top]))
    else:
        res.append(absente("ml-temps", o, "Langues dans le temps", "barres", "Il faut au moins 2 langues sur au moins 2 jours."))

    if len(SA) >= 10 and len(ordre) >= 2:
        g = Counter((tranche(a["debut"]), langue(y["langue"])) for a, y in SA)
        res.append(carte("ml-heures", o, "Langues selon l'heure", "barres", aide="Appels analysés par moment de la journée.",
                         categories=[n for n, *_ in TRANCHES], series=[{"nom": k, "valeurs": [g[(n, k)] for n, *_ in TRANCHES]} for k in top]))
    else:
        res.append(absente("ml-heures", o, "Langues selon l'heure", "barres", "Il faut au moins 10 appels analysés et 2 langues."))

    par_srv = defaultdict(Counter)
    for a, y in SA:
        for gname in {groupe(e) for e in a["legs"] if groupe(e) and e["decroche_humain"]}:
            par_srv[gname][langue(y["langue"])] += 1
    if par_srv and len(ordre) >= 2:
        srv = sorted(par_srv, key=lambda k: -sum(par_srv[k].values()))[:10]
        res.append(carte("ml-services", o, "Langues par service", "empile_groupes", aide="Appels décrochés par chaque service, selon la langue du client.",
                         categories=srv, series=[{"nom": k, "valeurs": [par_srv[v][k] for v in srv]} for k in top]))
    else:
        res.append(absente("ml-services", o, "Langues par service", "empile_groupes",
                           "Il faut au moins 2 langues et des postes associés à des services."))

    dl = defaultdict(list)
    for a, y in SA:
        dl[langue(y["langue"])].append(_conv(a))
    qual = [k for k in ordre if len(dl[k]) >= 3]
    if len(qual) >= 2:
        res.append(carte("ml-qualite", o, "Durée de conversation par langue", "barres", horizontal=True, duree=True,
                         aide="Durée moyenne de conversation (langues avec au moins 3 appels).",
                         categories=qual, series=[{"nom": "Durée moyenne", "valeurs": [round(statistics.mean(dl[k])) for k in qual]}]))
    else:
        res.append(absente("ml-qualite", o, "Durée de conversation par langue", "barres", "Il faut au moins 3 appels dans 2 langues."))

    sl = defaultdict(Counter)
    for a, y in SA:
        for s in y["sujets"]:
            sl[langue(y["langue"])][s["sujet"]] += 1
    tops = [k for k, _ in sum(sl.values(), Counter()).most_common(5)]
    if len([k for k in ordre if sl[k]]) >= 2 and tops:
        lg = [k for k in ordre if sl[k]][:8]
        res.append(carte("ml-sujets", o, "Sujets par langue", "empile_groupes", aide="Les 5 sujets les plus fréquents, selon la langue du client.",
                         categories=lg, series=[{"nom": k, "valeurs": [sl[l][k] for l in lg]} for k in tops]))
    else:
        res.append(absente("ml-sujets", o, "Sujets par langue", "empile_groupes", "Il faut des sujets relevés dans au moins 2 langues."))

    if bascules:
        lignes = [[a["debut"].strftime("%d/%m %H:%M"), ", ".join(langue(x) for x in y["langues"]),
                   " → ".join(dict.fromkeys(g for e in a["legs"] if (g := groupe(e)))) or "—", y["resume"]]
                  for a, y in sorted(bascules, key=lambda x: x[0]["debut"], reverse=True)[:30]]
        res.append(carte("ml-bascule", o, "Appels passés d'une langue à l'autre", "liste",
                         aide="Appels où plusieurs langues ont été parlées (changement de langue, interlocuteur relayé…).",
                         colonnes=["Date", "Langues", "Parcours", "Synthèse"], lignes=lignes, total=len(bascules)))
    else:
        res.append(absente("ml-bascule", o, "Appels passés d'une langue à l'autre", "liste", "Aucun appel en plusieurs langues sur la période."))
    return res
