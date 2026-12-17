"""Lecture synthétique d'une période : verdict, repères habituels, problèmes à montrer et ce qui va bien.

Principe des comptes rendus (validé sur maquettes, décembre 2026) :
- un verdict en une phrase en haut : « Tout va bien », « N points à surveiller » ou « N points demandent votre
  attention » ;
- 4 chiffres au plus, chacun avec l'objectif et sa fourchette habituelle (les périodes précédentes de même durée,
  8 semaines pour un compte rendu hebdomadaire) et une mini-courbe ;
- un graphique seulement pour ce qui ne va pas, avec un titre qui dit la conclusion ;
- ce qui va bien tient dans une liste cochée ; un seul conseil.

Tout est calculé ici à partir des appels, jamais par l'IA : l'analyste rédige à partir de ce résultat.
"""
import statistics
from collections import Counter, defaultdict
from datetime import timedelta

import stats

MIN_HISTOIRE = 3        # périodes précédentes avec des appels nécessaires pour parler d'« habitude »
MIN_APPELS_TEL = 10     # en dessous, un téléphone n'est pas jugé sur son taux
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def nb_periodes(duree: timedelta) -> int:
    """Combien de périodes précédentes servent de repère : 8 semaines pour une semaine, 6 mois pour un mois."""
    if duree <= timedelta(days=8):
        return 8
    if duree <= timedelta(days=32):
        return 6
    return 4


def chiffres(L) -> dict:
    dec = [a for a in L if stats.decroche(a)]
    issues = Counter(stats.issue(a) for a in L)
    conv = [stats._conv(a) for a in dec]
    att = [x for x in (stats.attente_decroche(a) for a in dec) if x is not None]
    return {"recus": len(L), "decroches": len(dec), "taux": stats.pct(len(dec), len(L)),
            "manques": issues["Sans réponse"] + issues["Abandonné"], "messagerie": issues["Messagerie"],
            "conv_moy": sum(conv) / len(conv) if conv else None, "attente_moy": sum(att) / len(att) if att else None,
            "appelants": len({a["origine_empreinte"] for a in L if a["origine_empreinte"]})}


def premier_tel(a) -> str:
    return next((stats.groupe(e) for e in a["legs"] if stats.groupe(e)), None) or "Standard (non attribué)"


def decouper(H, debut, duree, n) -> list[list]:
    """Appels des n périodes précédentes [début - k·durée, début - (k-1)·durée[, de la plus ancienne à la plus récente."""
    seaux = [[] for _ in range(n)]
    for a in H:
        if not a["debut"]:
            continue
        k = int((debut - a["debut"]) / duree)          # 0 = période juste avant
        if 0 <= k < n:
            seaux[n - 1 - k].append(a)
    return seaux


def fourchette(valeurs) -> tuple | None:
    """Fourchette habituelle : du 2e plus bas au 2e plus haut (environ 80 % des périodes), arrondie."""
    v = sorted(x for x in valeurs if x is not None)
    if len(v) < MIN_HISTOIRE:
        return None
    if len(v) >= 5:
        v = v[1:-1]
    return (v[0], v[-1])


def _rond(x, n=0):
    return None if x is None else (round(x) if n == 0 else round(x, n))


def _duree(s):
    if s is None:
        return "—"
    s = round(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d}"


def nom_periode(duree: timedelta) -> tuple[str, str]:
    """(« cette semaine », « semaine ») selon la durée."""
    j = duree.total_seconds() / 86400
    if j <= 1.05:
        return "cette journée", "journée"
    if 6.5 <= j <= 7.5:
        return "cette semaine", "semaine"
    if 27 <= j <= 31.5:
        return "ce mois-ci", "mois"
    return "sur la période", "période"


def libelle_periode_courte(debut, duree) -> str:
    j = duree.total_seconds() / 86400
    if 27 <= j <= 31.5:
        return ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."][debut.month - 1]
    return f"{debut.day} {['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'][debut.month - 1]}"


def _etat_taux(v, objectif, f):
    if v is None:
        return "ok"
    if v < objectif - 10 or (f is not None and v < f[0] - 10):
        return "ko"
    if v < objectif or (f is not None and v < f[0] - 2):
        return "att"
    return "ok"


def _hausse(v, f, marge_abs, marge_rel=1.25):
    """« ko » si v dépasse nettement le haut de la fourchette, « att » s'il le dépasse un peu."""
    if v is None or f is None:
        return "ok"
    if v > f[1] * marge_rel and v - f[1] >= marge_abs:
        return "ko"
    if v > f[1] and v - f[1] >= max(1, marge_abs / 2):
        return "att"
    return "ok"


def analyser(A, H, debut, fin, r, cr: dict, cibles=None, alertes=None) -> dict:
    """A : appels de la période ; H : appels des périodes précédentes (nb_periodes(durée) fois la durée).
    r : stats.reglages ; cr : compte rendu déjà calculé (téléphones, créneaux, conversations, transferts)."""
    duree = fin - debut
    n = nb_periodes(duree)
    seaux = decouper(H, debut, duree, n)
    hist = [chiffres(s) for s in seaux]
    avec = [h for h in hist if h["recus"]]
    ca = chiffres(A)
    objectif = r["objectif_decroche"]
    cette, nom = nom_periode(duree)
    labels = [libelle_periode_courte(debut - (n - i) * duree, duree) for i in range(n)] + [libelle_periode_courte(debut, duree)]

    def serie(cle):
        return [_rond(h[cle], 1 if cle == "attente_moy" else 0) if h["recus"] else None for h in hist] + \
               [_rond(ca[cle], 1 if cle == "attente_moy" else 0)]

    f_taux = fourchette([h["taux"] for h in avec])
    f_recus = fourchette([h["recus"] for h in avec])
    f_perdus = fourchette([h["manques"] for h in avec])
    f_att = fourchette([h["attente_moy"] for h in avec if h["attente_moy"] is not None])
    histoire = len(avec) >= MIN_HISTOIRE

    e_taux = _etat_taux(ca["taux"], objectif, f_taux)
    e_perdus = _hausse(ca["manques"], f_perdus, 5)
    e_att = _hausse(ca["attente_moy"], f_att, 4, 1.3)
    e_recus = "ok"
    if f_recus and ca["recus"] < f_recus[0] * 0.6 and f_recus[0] >= 10:
        e_recus = "ko"
    elif f_recus and not (f_recus[0] <= ca["recus"] <= f_recus[1]):
        e_recus = "info"

    def hab_txt(f, fmt=lambda x: str(round(x)), unite=""):
        if not f:
            return "pas encore d'historique"
        return f"habituel : {fmt(f[0])} à {fmt(f[1])}{unite}"

    indicateurs = [
        {"cle": "taux", "nom": "Décroché", "texte": f"{ca['taux']} %" if ca["taux"] is not None else "—", "etat": e_taux,
         "habituel": (f"obj. {objectif} % · habituel {f_taux[0]}-{f_taux[1]} %" if f_taux else f"objectif {objectif} %")
         if e_taux != "ok" else hab_txt(f_taux, unite=" %"),
         "pastille": {"ok": "objectif", "att": "objectif", "ko": "objectif"}[e_taux] if ca["taux"] is not None else "",
         "serie": serie("taux"), "bande": f_taux},
        {"cle": "recus", "nom": "Appels reçus", "texte": str(ca["recus"]), "etat": e_recus,
         "habituel": hab_txt(f_recus), "pastille": "", "serie": serie("recus"), "bande": f_recus},
        {"cle": "perdus", "nom": "Appels perdus", "texte": str(ca["manques"]), "etat": e_perdus,
         "habituel": hab_txt(f_perdus), "pastille": "hausse" if e_perdus != "ok" else "", "serie": serie("manques"),
         "bande": f_perdus},
        {"cle": "attente", "nom": "Attente moyenne", "texte": _duree(ca["attente_moy"]), "etat": e_att,
         "habituel": hab_txt(f_att, lambda x: str(round(x)), " s") if f_att else "pas encore d'historique",
         "pastille": "hausse" if e_att != "ok" else "", "serie": serie("attente_moy"), "bande": f_att},
    ]

    problemes, verifie = [], []

    # --- Téléphones sous l'objectif (avec leur historique)
    par_tel_hist = defaultdict(lambda: [None] * n)
    for i, s in enumerate(seaux):
        c_ = defaultdict(lambda: [0, 0])
        for a in s:
            k = premier_tel(a)
            c_[k][0] += 1
            c_[k][1] += stats.decroche(a)
        for k, (rec, dec) in c_.items():
            par_tel_hist[k][i] = stats.pct(dec, rec) if rec >= 3 else None
    sous = [t for t in cr["telephones"] if t.get("sous_objectif") and t["recus"] >= MIN_APPELS_TEL]
    sous.sort(key=lambda t: (t["taux"] or 0) - (t["objectif"] or 0))
    for t in sous[:2]:
        h = par_tel_hist[t["nom"]]
        f = fourchette(h)
        suite = 0
        for v in reversed(h):
            if v is not None and v < t["objectif"]:
                suite += 1
            else:
                break
        valeurs = h + [t["taux"]]
        connus = [v for v in h if v is not None]
        baisse = len(connus) >= 3 and connus[-1] < connus[-3] and t["taux"] < connus[-1]
        if suite >= 2:
            titre = f"{t['nom']} reste sous l'objectif depuis {suite + 1} {nom}s"
        elif baisse:
            titre = f"{t['nom']} décroche de moins en moins depuis 3 {nom}s"
        else:
            titre = f"{t['nom']} passe sous l'objectif"
        avant = next((v for v in reversed(connus[:-2] or connus) if v is not None), None)
        texte = f"{t['taux']} % d'appels décrochés {cette} pour un objectif de {t['objectif']} %"
        if f:
            texte += f" (habituellement {f[0]} à {f[1]} %)"
        if avant is not None and baisse:
            texte += f", contre {avant} % il y a quelques {nom}s"
        texte += f". {t['recus']} appels reçus, {t['recus'] - t['decroches']} non décrochés."
        niveau = "ko" if (t["taux"] or 0) < t["objectif"] - 10 else "att"
        problemes.append({"cle": f"tel:{t['nom']}", "niveau": niveau, "titre": titre, "texte": texte, "telephone": t["nom"],
                          "graphique": {"type": "periodes", "labels": labels, "valeurs": valeurs, "bande": f,
                                        "objectif": t["objectif"], "unite": "%"}})

    # --- Taux global (si aucun téléphone ne l'explique déjà)
    if e_taux != "ok" and not problemes and ca["taux"] is not None:
        texte = f"{ca['taux']} % d'appels décrochés {cette}, pour un objectif de {objectif} %"
        texte += f" (habituellement {f_taux[0]} à {f_taux[1]} %)." if f_taux else "."
        problemes.append({"cle": "taux", "niveau": e_taux, "texte": texte,
                          "titre": "Le taux de décroché passe sous l'objectif" if ca["taux"] < objectif
                          else "Le taux de décroché baisse par rapport à l'habitude",
                          "graphique": {"type": "periodes", "labels": labels, "valeurs": serie("taux"), "bande": f_taux,
                                        "objectif": objectif, "unite": "%"}})

    # --- Appels perdus : heure par heure contre l'habitude
    heures_hab = [0.0] * 24
    if avec:
        for s in seaux:
            for a in s:
                if a["debut"] and not stats.decroche(a):
                    heures_hab[a["debut"].hour] += 1 / len(avec)
    heures = [0] * 24
    for a in A:
        if a["debut"] and not stats.decroche(a):
            heures[a["debut"].hour] += 1
    if e_perdus != "ok":
        actifs = [h for h in range(24) if heures[h] or heures_hab[h] >= 0.5]
        h0, h1 = (min(actifs), max(actifs)) if actifs else (8, 19)
        plage = list(range(h0, h1 + 1))
        surligne = [i for i, h in enumerate(plage) if heures[h] >= max(2, heures_hab[h] * 1.5) and heures[h] - heures_hab[h] >= 2]
        cren = cr.get("creneaux") or []
        moy = round(statistics.mean([h["manques"] for h in avec])) if avec else None
        texte = f"{ca['manques']} appels perdus {cette}" + (f", contre {moy} en moyenne d'habitude" if moy is not None else "")
        if cren:
            texte += f". Le créneau le plus touché : {cren[0]['libelle']} ({cren[0]['n']} appels)."
        else:
            texte += "."
        if surligne and len(surligne) <= 3:
            hs = [plage[i] for i in surligne]
            texte += f" Les pertes se concentrent entre {hs[0]} h et {hs[-1] + 1} h."
        elif len(surligne) > 3:
            texte += " Les pertes sont réparties sur toute la journée."
        problemes.append({"cle": "perdus", "niveau": e_perdus,
                          "titre": f"Les appels perdus augmentent : {ca['manques']} contre {f_perdus[1]} au plus d'habitude",
                          "texte": texte,
                          "graphique": {"type": "heures", "labels": [f"{h}h" for h in plage], "valeurs": [heures[h] for h in plage],
                                        "habitude": [round(heures_hab[h], 1) for h in plage], "surligne": surligne}})

    # --- Attente
    if e_att != "ok":
        problemes.append({"cle": "attente", "niveau": e_att,
                          "titre": f"Vos clients attendent plus longtemps : {_duree(ca['attente_moy'])} avant qu'on décroche",
                          "texte": f"D'habitude, l'attente moyenne est de {round(f_att[0])} à {round(f_att[1])} secondes.",
                          "graphique": {"type": "periodes", "labels": labels, "valeurs": serie("attente_moy"), "bande": f_att,
                                        "objectif": None, "unite": "s"}})

    # --- Volume effondré : le standard est peut-être mal connecté
    if e_recus == "ko":
        problemes.append({"cle": "volume", "niveau": "ko",
                          "titre": f"Beaucoup moins d'appels que d'habitude : {ca['recus']} au lieu de {f_recus[0]} à {f_recus[1]}",
                          "texte": "Une baisse aussi forte vient souvent d'un renvoi ou d'une ligne qui ne passe plus par le "
                                   "standard. Vérifiez que les appels arrivent bien.",
                          "graphique": {"type": "periodes", "labels": labels, "valeurs": serie("recus"), "bande": f_recus,
                                        "objectif": None, "unite": ""}})

    ordre = {"ko": 0, "att": 1}
    problemes.sort(key=lambda p: ordre.get(p["niveau"], 2))
    problemes = problemes[:3]
    cles = {p["cle"] for p in problemes}

    # --- Ce qui a été vérifié
    tels = [t for t in cr["telephones"] if t["recus"] >= 3 and t["taux"] is not None][:5]
    if tels and not any(k.startswith("tel:") for k in cles):
        if all(not t.get("sous_objectif") for t in tels):
            verifie.append({"etat": "ok", "texte": "Chaque téléphone atteint son objectif",
                            "detail": " · ".join(f"{t['nom']} {t['taux']} %" for t in tels[:4])})
        else:
            petits = [t for t in tels if t.get("sous_objectif")]
            verifie.append({"etat": "att", "texte": "Un téléphone peu appelé reste sous l'objectif",
                            "detail": " · ".join(f"{t['nom']} {t['taux']} % ({t['recus']} appels)" for t in petits[:2])})
    elif tels:
        bons = [t for t in tels if not t.get("sous_objectif")]
        if bons:
            verifie.append({"etat": "ok", "texte": ", ".join(t["nom"] for t in bons[:3]),
                            "detail": " · ".join(f"{t['taux']} % décrochés" for t in bons[:1]) + f" · objectif {bons[0]['objectif']} %"})
    if "perdus" not in cles:
        pire = max(Counter((a["debut"].weekday(), a["debut"].hour) for a in A
                           if a["debut"] and not stats.decroche(a)).values(), default=0)
        verifie.append({"etat": "ok", "texte": "Aucun créneau ne concentre les appels perdus",
                        "detail": f"au plus {pire} sur une heure"} if pire < 5 else
                       {"etat": "att", "texte": "Un créneau concentre des appels perdus",
                        "detail": f"{cr['creneaux'][0]['libelle']} : {cr['creneaux'][0]['n']} appels" if cr.get("creneaux") else ""})
    if "attente" not in cles and ca["attente_moy"] is not None:
        verifie.append({"etat": "ok", "texte": "Attente avant décroché", "detail": f"{_duree(ca['attente_moy'])} · stable"})
    tr = cr.get("transferts") or {}
    if tr.get("total"):
        ok_tr = (tr.get("aboutis") or 0) >= 80
        verifie.append({"etat": "ok" if ok_tr else "att", "texte": "Les transferts aboutissent" if ok_tr
                        else "Des transferts n'aboutissent pas", "detail": f"{tr['aboutis']} % arrivent à une personne"})
    cv = cr.get("conversations") or {}
    if cv.get("active") and cv.get("analyses"):
        tous = sum(s["n"] for s in cv.get("sujets") or [])
        sr = cv.get("sans_reponse") or []
        if sr and sr[0]["n"] >= 3:
            verifie.append({"etat": "att", "texte": f"Une question revient sans réponse : {sr[0]['sujet'].lower()}",
                            "detail": f"{sr[0]['n']} appels"})
        else:
            nsr = sum(s["n"] for s in sr)
            verifie.append({"etat": "ok", "texte": "Les questions des clients trouvent une réponse",
                            "detail": f"{stats.pct(tous - nsr, tous) if tous else 100} % des sujets traités"})
        nouveaux = [s for s in cv.get("sujets") or [] if s["ev"] is None and s["n"] >= 5]
        if not nouveaux:
            verifie.append({"etat": "ok", "texte": "Aucun sujet inhabituel n'est apparu", "detail": "pas de hausse marquée"})
    if alertes:
        resolues = sum(1 for a in alertes if a.get("resolue"))
        verifie.append({"etat": "ok" if resolues == len(alertes) else "att",
                        "texte": f"{len(alertes)} alerte{'s' if len(alertes) > 1 else ''} {cette}",
                        "detail": "toutes revenues à la normale" if resolues == len(alertes)
                        else f"{len(alertes) - resolues} encore en cours"})

    # --- Bon à savoir : une tendance qui n'est pas un problème
    bon = None
    nouveaux = [s for s in cv.get("sujets") or [] if s["ev"] is None and s["n"] >= 5]
    montee = [s for s in cv.get("sujets") or [] if s["ev"] is not None and s["ev"] >= 50 and s["n"] >= 8]
    if e_recus == "info" and f_recus and ca["recus"] > f_recus[1] * 1.1:
        bon = (f"Vous avez reçu plus d'appels que d'habitude ({ca['recus']} contre {f_recus[0]} à {f_recus[1]}), "
               f"et le décroché a suivi.") if e_taux == "ok" else None
    if not bon and nouveaux:
        bon = f"Un nouveau sujet apparaît dans les appels : « {nouveaux[0]['sujet']} » ({nouveaux[0]['n']} fois)."
    if not bon and montee:
        bon = f"Les appels sur « {montee[0]['sujet']} » augmentent nettement ({montee[0]['n']}, +{montee[0]['ev']} %)."

    # --- Verdict
    nb = len(problemes)
    graves = sum(1 for p in problemes if p["niveau"] == "ko")
    if not nb:
        niveau = "ok"
        titre = f"Tout va bien {cette}."
        morceaux = []
        if not any(v["etat"] == "att" for v in verifie if v["texte"].startswith(("Un téléphone", "Chaque"))):
            morceaux.append("aucun téléphone sous l'objectif")
        if "perdus" not in cles:
            morceaux.append("aucun créneau en difficulté")
        texte = f"{ca['recus']} appels reçus, {ca['taux'] if ca['taux'] is not None else '—'} % décrochés pour un objectif de {objectif} %."
        if morceaux:
            texte += " " + ", ".join(morceaux).capitalize() + "."
        if ca["recus"] == 0:
            titre, texte = f"Aucun appel reçu {cette}.", "Si c'est inhabituel, vérifiez que le standard est bien connecté."
            niveau = "att"
    else:
        niveau = "ko" if graves else "att"
        if graves:
            titre = f"{nb} point{'s' if nb > 1 else ''} demande{'nt' if nb > 1 else ''} votre attention {cette}."
        else:
            titre = f"Bonne {nom}, mais {nb} point{'s' if nb > 1 else ''} à surveiller." if nom in ("semaine", "journée", "période") \
                else f"Bon mois, mais {nb} point{'s' if nb > 1 else ''} à surveiller."
        ev = ""
        if f_recus and avec:
            m = statistics.mean(h["recus"] for h in avec)
            ecart = stats.ecart(ca["recus"], m)
            if ecart:
                ev = f" ({'+' if ecart > 0 else ''}{ecart} % sur l'habitude)"
        texte = (f"{ca['recus']} appels{ev}, {ca['taux'] if ca['taux'] is not None else '—'} % décrochés pour un objectif de "
                 f"{objectif} %. " + " ".join(p["titre"].split(" : ")[0] + "." for p in problemes[:2]))
    if not histoire:
        texte += " Les repères habituels s'affineront avec quelques semaines d'historique."

    # --- Un seul conseil
    conseil = None
    if problemes:
        p = problemes[0]
        cren = (cr.get("creneaux") or [{}])[0].get("libelle")
        if p["cle"].startswith("tel:"):
            conseil = (f"Prévoir du renfort pour {p['telephone']}" + (f" le {cren}" if cren else "") +
                       ", ou renvoyer vers un autre poste après 20 secondes sans réponse. Nous vous dirons la prochaine fois si cela a fonctionné.")
        elif p["cle"] == "perdus":
            conseil = ("Renforcer l'accueil téléphonique" + (f" le {cren}" if cren else " aux heures les plus touchées") +
                       ", ou activer un renvoi après 20 secondes sans réponse.")
        elif p["cle"] == "attente":
            conseil = "Vérifier la sonnerie et le renvoi des postes : un appel non décroché en 20 secondes devrait basculer vers un autre poste."
        elif p["cle"] == "volume":
            conseil = "Appelez votre propre numéro pour vérifier que les appels arrivent bien, puis regardez la page Intégrations."
        else:
            conseil = "Regarder les créneaux les plus chargés et prévoir une personne de plus si possible."

    top = [{"sujet": s["sujet"], "n": s["n"]} for s in (cv.get("sujets") or [])[:4]]
    return {"verdict": {"niveau": niveau, "titre": titre, "texte": texte}, "indicateurs": indicateurs,
            "problemes": problemes, "verifie": verifie[:6], "conseil": conseil, "bon_a_savoir": bon, "sujets": top,
            "histoire": len(avec), "comparaison": f"repères : les {n} {'mois' if nom == 'mois' else nom + 's'} "
                                                  f"précédent{'s' if nom == 'mois' else 'es'}"}
