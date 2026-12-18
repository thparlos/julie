"""Bilan détaillé d'une période, calculé par CallPlot (jamais par l'IA), pour les analyses et les comptes rendus.

Répond aux questions d'organisation des équipes :
  1. volumes et délais par service, selon le jour et l'heure ; créneaux d'attente longue et d'abandon ;
  2. transferts : part aboutie et attente après transfert, comparées aux appels directs du même créneau ;
     temps total depuis le début de l'appel du client ;
  3. sujets et langues par service, créneaux où une langue est sur-représentée ;
  4. demandes non résolues dès le premier échange : prises en charge par un autre service ou suivies d'un rappel
     du même client, avec des exemples anonymisés ;
  5. files d'attente et menu vocal (rapports Yeastar) ;
  6. vacances scolaires, seulement si la demande en parle : appels par jour pendant et hors vacances, vacances
     équivalentes de l'année précédente ; et même période un an avant.
Les listes sont courtes (les créneaux et sujets les plus marquants) pour rester lisibles par l'IA.
"""
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import calendrier
import stats

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
NON_ATTRIBUE = "Standard (non attribué)"
MIN_CRENEAU = 8                  # appels minimum pour classer un créneau
RAPPEL_JOURS = 7
FORMATS_ETAPE = ("%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                 "%d/%m/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M:%S %p", "%Y/%m/%d %I:%M:%S %p")


def _moy(v):
    v = [x for x in v if x is not None]
    return round(statistics.mean(v)) if v else None


def _pct(n, d):
    return round(100 * n / d) if d else None


def creneau(d: datetime) -> str:
    return f"{JOURS[d.weekday()]} {d.hour} h-{d.hour + 1} h"


def heure_etape(texte, ref: datetime | None) -> datetime | None:
    """Heure d'une étape (format d'affichage du standard). Jour/mois ambigu : on garde la lecture qui tombe le
    jour de l'appel."""
    t = str(texte or "").strip()
    if not t or not ref:
        return None
    for f in FORMATS_ETAPE:
        try:
            d = datetime.strptime(t, f)
        except ValueError:
            continue
        if abs((d - ref).total_seconds()) < 6 * 3600:
            return d
    return None


def service_entree(a) -> str:
    return next((stats.groupe(e) for e in a["legs"] if stats.groupe(e)), None) or NON_ATTRIBUE


def service_decroche(a) -> str | None:
    return next((stats.groupe(e) for e in a["legs"] if e["decroche_humain"] and stats.groupe(e)), None)


def attente_reponse(a) -> int | None:
    """Temps entre le début de l'appel et le décroché (menu vocal et file compris)."""
    if not stats.decroche(a):
        return None
    if a.get("attente_s") is not None:
        return a["attente_s"]
    return stats.attente_decroche(a)


def attente_abandon(a) -> int | None:
    """Temps avant que le client raccroche, pour un appel qui n'a jamais été décroché."""
    return a.get("duree_s") if stats.issue(a) in ("Abandonné", "Sans réponse") else None


def perdu(a) -> bool:
    return stats.issue(a) in ("Abandonné", "Sans réponse")


# ----------------------------------------------------------------- 1. volumes et délais
def volumes(A, nb_jours: int, max_services: int = 8) -> list[dict]:
    par = defaultdict(list)
    for a in A:
        if a["debut"]:
            par[service_entree(a)].append(a)
    res = []
    for s, L in sorted(par.items(), key=lambda x: -len(x[1]))[:max_services]:
        jours, heures = [0] * 7, [0] * 24
        cren = defaultdict(list)
        for a in L:
            jours[a["debut"].weekday()] += 1
            heures[a["debut"].hour] += 1
            cren[(a["debut"].weekday(), a["debut"].hour)].append(a)
        classes = []
        for (j, h), C in cren.items():
            if len(C) >= MIN_CRENEAU:
                classes.append({"creneau": f"{JOURS[j]} {h} h-{h + 1} h", "appels": len(C),
                                "attente_moy_s": _moy(attente_reponse(a) for a in C),
                                "perdus_pct": _pct(sum(perdu(a) for a in C), len(C))})
        dec = [a for a in L if stats.decroche(a)]
        res.append({
            "service": s, "appels": len(L), "par_jour_moyen": round(len(L) / nb_jours, 1) if nb_jours else None,
            "decroches_pct": _pct(len(dec), len(L)), "perdus": sum(perdu(a) for a in L),
            "attente_moy_avant_decroche_s": _moy(attente_reponse(a) for a in dec),
            "attente_mediane_avant_decroche_s": (round(statistics.median(v)) if (v := [x for x in (attente_reponse(a) for a in dec) if x is not None]) else None),
            "attente_moy_avant_abandon_s": _moy(attente_abandon(a) for a in L),
            "par_jour_semaine": dict(zip(JOURS, jours)), "par_heure": {f"{h} h": n for h, n in enumerate(heures) if n},
            "creneaux_attente_longue": sorted([c for c in classes if c["attente_moy_s"] is not None],
                                              key=lambda c: -c["attente_moy_s"])[:5],
            "creneaux_plus_d_abandons": sorted(classes, key=lambda c: -(c["perdus_pct"] or 0))[:5],
        })
    return res


# ----------------------------------------------------------------- 2. transferts
def _transferts_appel(a):
    """[(source, destination, étape destination)] : étape vers un autre service après un décroché."""
    res, legs = [], a["legs"]
    for k, e in enumerate(legs):
        dest = stats.groupe(e)
        if k == 0 or not dest:
            continue
        avant = [p for p in legs[:k] if p["decroche_humain"] and stats.groupe(p) and stats.groupe(p) != dest]
        if avant:
            res.append((stats.groupe(avant[-1]), dest, e))
    return res


def transferts(A, max_paires: int = 4) -> list[dict]:
    paires = defaultdict(list)
    for a in A:
        derniere = {}
        for src, dst, e in _transferts_appel(a):       # une fois par paire et par appel : la dernière tentative
            derniere[(src, dst)] = e
        for k, e in derniere.items():
            paires[k].append((a, e))
    directs = defaultdict(list)
    for a in A:
        if a["debut"]:
            directs[service_entree(a)].append(a)
    res = []
    for (s, d), T in sorted(paires.items(), key=lambda x: -len(x[1]))[:max_paires]:
        apres, total, ok = [], [], 0
        par_h = defaultdict(lambda: {"tr": 0, "tr_ok": 0, "tr_att": []})
        for a, e in T:
            ok += bool(e["decroche_humain"])
            att = e["sonnerie_s"] if e["decroche_humain"] else None
            apres.append(att)
            t = heure_etape(e.get("heure"), a["debut"])
            if t and e["decroche_humain"] and att is not None:
                total.append(max(0, int((t - a["debut"]).total_seconds())) + att)
            h = par_h[a["debut"].hour]
            h["tr"] += 1
            h["tr_ok"] += bool(e["decroche_humain"])
            if att is not None:
                h["tr_att"].append(att)
        D = directs.get(d, [])
        dh = defaultdict(list)
        for a in D:
            dh[a["debut"].hour].append(a)
        comparables = []
        for hh, v in sorted(par_h.items()):
            if v["tr"] >= 3 and len(dh.get(hh, [])) >= 3:
                Dd = dh[hh]
                comparables.append({"heure": f"{hh} h-{hh + 1} h", "transferts": v["tr"],
                                    "transferts_aboutis_pct": _pct(v["tr_ok"], v["tr"]),
                                    "attente_apres_transfert_moy_s": _moy(v["tr_att"]),
                                    "appels_directs": len(Dd), "directs_decroches_pct": _pct(sum(stats.decroche(a) for a in Dd), len(Dd)),
                                    "attente_appel_direct_moy_s": _moy(attente_reponse(a) for a in Dd)})
        res.append({"de": s, "vers": d, "transferts": len(T), "aboutis_pct": _pct(ok, len(T)),
                    "attente_apres_transfert_moy_s": _moy(apres),
                    "temps_total_depuis_debut_appel_moy_s": _moy(total) if total else None,
                    "temps_total_mesure_sur": len(total),
                    "appels_directs_vers_destination": len(D),
                    "directs_decroches_pct": _pct(sum(stats.decroche(a) for a in D), len(D)),
                    "attente_appel_direct_moy_s": _moy(attente_reponse(a) for a in D),
                    "a_creneau_comparable": comparables[:12]})
    return res


# ----------------------------------------------------------------- 3. sujets et langues
def sujets_langues(A, syn) -> dict:
    SA = [(a, syn[a["id"]]) for a in A if a["id"] in syn]
    if not SA:
        return {"appels_analyses": 0}
    par_service = defaultdict(lambda: {"sujets": Counter(), "langues": Counter(), "sujet_langue": defaultdict(Counter), "n": 0})
    total_langue = Counter()
    cren = defaultdict(Counter)
    for a, y in SA:
        s = service_decroche(a) or service_entree(a)
        lg = stats.langue(y["langue"])
        p = par_service[s]
        p["n"] += 1
        p["langues"][lg] += 1
        total_langue[lg] += 1
        for x in {z["sujet"] for z in y["sujets"]}:
            p["sujets"][x] += 1
            p["sujet_langue"][x][lg] += 1
        if a["debut"]:
            cren[(a["debut"].weekday(), a["debut"].hour // 2 * 2)][lg] += 1
    n = len(SA)
    dominante = total_langue.most_common(1)[0][0]
    surrep = []
    for lg, nl in total_langue.items():
        if lg == dominante or nl < 5:
            continue
        part_glob = nl / n
        for (j, h2), cnt in cren.items():
            tot = sum(cnt.values())
            if cnt[lg] >= 3 and tot >= 5 and cnt[lg] / tot >= 1.5 * part_glob:
                surrep.append({"langue": lg, "creneau": f"{JOURS[j]} {h2} h-{h2 + 2} h", "appels_dans_la_langue": cnt[lg],
                               "part_du_creneau_pct": _pct(cnt[lg], tot), "part_globale_pct": _pct(nl, n)})
    surrep.sort(key=lambda x: -x["appels_dans_la_langue"])
    return {"appels_analyses": n,
            "langues": [{"langue": k, "appels": v, "part_pct": _pct(v, n)} for k, v in total_langue.most_common(8)],
            "par_service": [{"service": s, "appels_analyses": p["n"],
                             "langues": [{"langue": k, "appels": v} for k, v in p["langues"].most_common(6)],
                             "sujets": [{"sujet": k, "appels": v,
                                         "langues": dict(p["sujet_langue"][k].most_common(4))}
                                        for k, v in p["sujets"].most_common(8)]}
                            for s, p in sorted(par_service.items(), key=lambda x: -x[1]["n"])[:8]],
            "creneaux_langue_surrepresentee": surrep[:12]}


# ----------------------------------------------------------------- 4. non résolu au premier échange
def non_resolus(A, syn, suivants: dict, max_exemples: int = 3) -> list[dict]:
    """Par service qui a décroché en premier et par sujet : demandes non résolues à ce premier échange, réparties
    entre « prise en charge par un autre service » (transfert décroché dans le même appel), « le client a rappelé »
    (même appelant dans les 7 jours) et « pas de suite visible ». suivants : {empreinte: [débuts]}."""
    par = defaultdict(lambda: defaultdict(lambda: {"total": 0, "non": 0, "autre_service": 0, "rappel": 0, "sans_suite": 0,
                                                   "exemples": []}))
    for a in A:
        y = syn.get(a["id"])
        s = service_decroche(a)
        if not y or not s:
            continue
        transfere_ok = any(src == s and e["decroche_humain"] for src, _, e in _transferts_appel(a))
        rappel = a["origine_empreinte"] and any(
            a["debut"] < d <= a["debut"] + timedelta(days=RAPPEL_JOURS) for d in suivants.get(a["origine_empreinte"], []))
        non_resolu_appel = y["issue"] in ("Non résolu", "Rappel nécessaire", "Demande transmise")
        for x in y["sujets"]:
            v = par[s][x["sujet"]]
            v["total"] += 1
            if x["repondu"] is False or (x["repondu"] is None and non_resolu_appel) or transfere_ok:
                v["non"] += 1
                if transfere_ok:
                    v["autre_service"] += 1
                elif rappel:
                    v["rappel"] += 1
                else:
                    v["sans_suite"] += 1
                if len(v["exemples"]) < max_exemples and (x.get("extrait") or y["resume"]):
                    v["exemples"].append({"date": a["debut"].strftime("%d/%m %H:%M"), "langue": stats.langue(y["langue"]),
                                          "demande": x.get("extrait") or None, "synthese": y["resume"][:400],
                                          "suite": "pris en charge par un autre service" if transfere_ok
                                          else ("le client a rappelé" if rappel else "pas de suite visible")})
    res = []
    for s, sujets in par.items():
        lignes = [{"sujet": k, "demandes": v["total"], "non_resolues_au_premier_echange": v["non"],
                   "non_resolues_pct": _pct(v["non"], v["total"]), "prises_en_charge_par_un_autre_service": v["autre_service"],
                   "client_a_rappele": v["rappel"], "pas_de_suite_visible": v["sans_suite"], "exemples": v["exemples"]}
                  for k, v in sujets.items() if v["non"]]
        lignes.sort(key=lambda l: (-l["non_resolues_pct"], -l["demandes"]))
        if lignes:
            res.append({"service": s, "sujets": [l for l in lignes if l["demandes"] >= 2][:8] or lignes[:5]})
    return res


# ----------------------------------------------------------------- 5. files et menu vocal
def files_et_menus(c, hotel_id, debut, fin) -> dict:
    files = []
    for f in c.execute("""select p.file_numero, coalesce(s.nom, 'File ' || p.file_numero) nom, count(*) passages,
                                 count(*) filter (where p.statut = 'abandoned') abandons,
                                 count(*) filter (where p.statut = 'answered') decroches,
                                 round(avg(p.attente_s) filter (where p.statut = 'answered'))::int attente_moy_s,
                                 round(avg(p.attente_s) filter (where p.statut = 'abandoned'))::int attente_avant_abandon_moy_s
                          from passages_files p
                          left join postes q on q.hotel_id = p.hotel_id and q.numero = p.file_numero and q.valable_au is null
                          left join services s on s.id = q.service_id
                          where p.hotel_id = %s and p.debut >= %s and p.debut < %s
                          group by 1, 2 order by 3 desc limit 10""", (hotel_id, debut, fin)):
        heures = c.execute("""select extract(hour from debut)::int h, count(*) n, count(*) filter (where statut = 'abandoned') ab
                              from passages_files where hotel_id = %s and file_numero = %s and debut >= %s and debut < %s
                              group by 1 having count(*) >= %s order by 3::float / count(*) desc limit 4""",
                           (hotel_id, f["file_numero"], debut, fin, MIN_CRENEAU)).fetchall()
        files.append({**f,
                      "abandons_pct": _pct(f["abandons"], f["passages"]),
                      "heures_plus_d_abandons": [{"heure": f"{x['h']} h-{x['h'] + 1} h", "passages": x["n"],
                                                  "abandons_pct": _pct(x["ab"], x["n"])} for x in heures]})
    menus = []
    for m in c.execute("""select m.menu_numero, coalesce(s.nom, 'Menu ' || m.menu_numero) nom, q.touches, count(*) n
                          from choix_menus m
                          left join postes q on q.hotel_id = m.hotel_id and q.numero = m.menu_numero and q.valable_au is null
                          left join services s on s.id = q.service_id
                          where m.hotel_id = %s and m.debut >= %s and m.debut < %s group by 1, 2, 3 order by 4 desc limit 5""",
                       (hotel_id, debut, fin)):
        choix = c.execute("""select coalesce(touche, '(aucune)') touche, max(destination) destination, count(*) n
                             from choix_menus where hotel_id = %s and menu_numero = %s and debut >= %s and debut < %s
                             group by 1 order by 3 desc limit 12""", (hotel_id, m["menu_numero"], debut, fin)).fetchall()
        touches = m["touches"] or {}
        menus.append({"menu": m["nom"], "appels": m["n"],
                      "choix": [{"touche": x["touche"], "destination": (touches.get(x["touche"]) or {}).get("libelle") or x["destination"],
                                 "appels": x["n"], "part_pct": _pct(x["n"], m["n"])} for x in choix]})
    return {"files": files, "menus": menus}


# ----------------------------------------------------------------- 6. vacances et année précédente
def _par_jour(A) -> dict:
    res = defaultdict(Counter)
    for a in A:
        if a["debut"]:
            res[a["debut"].date()][service_entree(a)] += 1
    return res


def _moyennes(jours_appels, jours: list[date], services) -> dict:
    n = len(jours)
    if not n:
        return {"jours": 0}
    tot = sum(sum(jours_appels.get(j, Counter()).values()) for j in jours)
    return {"jours": n, "appels_par_jour": round(tot / n, 1),
            "par_service": {s: round(sum(jours_appels.get(j, Counter())[s] for j in jours) / n, 1) for s in services}}


def vacances(c, zone, A, debut: datetime, fin: datetime, A_prec=None) -> dict:
    d0, d1 = debut.date(), fin.date() if fin.time() == datetime.min.time() else fin.date() + timedelta(days=1)
    if zone == "aucune":
        return {"zone": "aucune"}
    if not calendrier.disponible(c):
        return {"zone": zone, "indisponible": "Le calendrier des vacances scolaires n'est pas encore chargé."}
    services = [s for s, _ in Counter(service_entree(a) for a in A).most_common(6)]
    pj = _par_jour(A)
    tous = [d0 + timedelta(days=i) for i in range((d1 - d0).days)]
    vac = calendrier.jours_de_vacances(c, zone, d0, d1)
    fer = calendrier.feries(c, d0, d1)
    res = {"zone": calendrier.ZONES.get(zone, zone),
           "pendant_vacances": _moyennes(pj, [j for j in tous if j in vac], services),
           "hors_vacances": _moyennes(pj, [j for j in tous if j not in vac and j not in fer], services),
           "jours_feries": [{"jour": j.strftime("%d/%m/%Y"), "nom": n, "appels": sum(pj.get(j, Counter()).values())}
                            for j, n in sorted(fer.items())],
           "periodes": []}
    prec = _par_jour(A_prec) if A_prec is not None else None
    for p in calendrier.periodes(c, zone, d0, d1):
        jours = [j for j in tous if p["debut"] <= j < p["fin"]]
        ligne = {"vacances": p["nom"], "annee_scolaire": p["annee"], "du": p["debut"].strftime("%d/%m/%Y"),
                 "au": (p["fin"] - timedelta(days=1)).strftime("%d/%m/%Y"), "zones": p["zones"],
                 **_moyennes(pj, jours, services)}
        if prec is not None and p["annee"] and "-" in str(p["annee"]):
            a1, a2 = str(p["annee"]).split("-")[:2]
            annee_prec = f"{int(a1) - 1}-{int(a2) - 1}"
            eq = [q for q in calendrier.periodes(c, zone, p["debut"] - timedelta(days=430), p["debut"] - timedelta(days=200))
                  if q["nom"] == p["nom"] and q["annee"] == annee_prec]
            if eq:
                q = eq[0]
                jq = [q["debut"] + timedelta(days=i) for i in range((q["fin"] - q["debut"]).days)]
                ligne["memes_vacances_annee_precedente"] = {"du": q["debut"].strftime("%d/%m/%Y"),
                                                            "au": (q["fin"] - timedelta(days=1)).strftime("%d/%m/%Y"),
                                                            **_moyennes(prec, jq, services)}
        res["periodes"].append(ligne)
    return res


def annee_precedente(A, A_prec, debut, fin) -> dict:
    if not A_prec:
        return {"disponible": False,
                "manque": "Aucun appel importé sur la même période un an avant : importez l'historique (jusqu'à 24 mois) "
                          "dans Intégrations."}
    nb = max(1, (fin - debut).days)
    cnt, cntp = Counter(service_entree(a) for a in A), Counter(service_entree(a) for a in A_prec)
    mois = lambda L: Counter(a["debut"].strftime("%m") for a in L if a["debut"])
    m, mp = mois(A), mois(A_prec)
    return {"disponible": True, "periode": f"du {un_an_avant(debut):%d/%m/%Y} au {un_an_avant(fin) - timedelta(days=1):%d/%m/%Y}",
            "appels": len(A_prec), "appels_cette_annee": len(A), "evolution_pct": stats.ecart(len(A), len(A_prec)),
            "appels_par_jour": round(len(A_prec) / nb, 1), "appels_par_jour_cette_annee": round(len(A) / nb, 1),
            "par_service": [{"service": s, "annee_precedente": cntp.get(s, 0), "cette_annee": cnt.get(s, 0),
                             "evolution_pct": stats.ecart(cnt.get(s, 0), cntp.get(s, 0))}
                            for s in sorted(set(cnt) | set(cntp), key=lambda s: -(cnt.get(s, 0) + cntp.get(s, 0)))[:8]],
            "par_mois": [{"mois": k, "annee_precedente": mp.get(k, 0), "cette_annee": m.get(k, 0)} for k in sorted(set(m) | set(mp))]}


def un_an_avant(d: datetime) -> datetime:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:                    # 29 février
        return d.replace(year=d.year - 1, day=28)


# ----------------------------------------------------------------- assemblage
def construire(c, hotel_id, A, debut, fin, syn, types, demande: str | None = None) -> dict:
    """demande : texte de la question. Les vacances scolaires ne sont calculées que si elle en parle
    (« pendant et hors vacances », « vacances de la Toussaint en zone A »…)."""
    import periodes_texte
    vac = periodes_texte.vacances(demande or "")
    nb_jours = max(1, round((fin - debut).total_seconds() / 86400))
    d_prec, f_prec = un_an_avant(debut), un_an_avant(fin)
    A_prec = stats.charger(c, hotel_id, d_prec, f_prec, types)
    # rappels : appels du même client jusqu'à 7 jours après la fin de la période
    suivants = defaultdict(list)
    for r in c.execute("select origine_empreinte, debut from appels where hotel_id = %s and type = 'Inbound' "
                       "and debut >= %s and debut < %s and origine_empreinte is not null and categorie is null",
                       (hotel_id, debut, fin + timedelta(days=RAPPEL_JOURS))):
        suivants[r["origine_empreinte"]].append(r["debut"])
    return {
        "definitions": {
            "service": "le premier téléphone, groupe ou file du service qui a sonné (nom affiché dans CallPlot)",
            "attente_avant_decroche": "du début de l'appel au décroché, menu vocal et file d'attente compris",
            "attente_avant_abandon": "durée de l'appel quand le client a raccroché sans qu'on décroche",
            "perdus": "appels jamais décrochés (abandonnés ou sans réponse), hors messagerie",
            "transfert": "étape vers un autre service après un décroché ; attente après transfert = sonnerie chez le "
                         "service destinataire ; temps total = du début de l'appel au décroché après transfert",
            "non_resolu": "sujet sans réponse selon la synthèse, ou appel transféré par ce service ; rappel = même "
                          "appelant dans les 7 jours (numéro masqué non suivi)"},
        "nb_jours": nb_jours,
        "volumes_par_service": volumes(A, nb_jours),
        "transferts_detail": transferts(A),
        "sujets_et_langues": sujets_langues(A, syn),
        "non_resolus_premier_echange": non_resolus(A, syn, suivants),
        "files_et_menu_vocal": files_et_menus(c, hotel_id, debut, fin),
        **({"vacances_scolaires": vacances(c, vac["zone"], A, debut, fin, A_prec)} if vac else {}),
        "meme_periode_annee_precedente": annee_precedente(A, A_prec, debut, fin),
    }
