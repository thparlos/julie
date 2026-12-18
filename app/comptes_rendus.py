"""Comptes rendus automatiques : calcul, PDF, envoi par e-mail et échéances.

Un compte rendu est calculé à partir des vrais appels de la période (mêmes définitions que le tableau de bord,
voir stats.py), comparé à la période précédente de même durée, puis rangé dans `documents` (genre
'compte_rendu') avec son contenu en JSON : on peut le revoir, le télécharger en PDF et le renvoyer plus tard.
"""
import json
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import analyste
import bilan
import config
import db
import ia
import emails
import notifications
import stats
import synthese

log = logging.getLogger("julie.comptes_rendus")

FREQUENCES = {"hebdo": "Chaque semaine", "mensuel": "Chaque mois", "quotidien": "Chaque jour", "unique": "Une seule fois"}
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
COUVERTURES = {"auto": "La période écoulée depuis l'envoi précédent", "hier": "La veille",
               "semaine": "La semaine dernière (lundi à dimanche)", "mois": "Le mois dernier",
               "7j": "Les 7 derniers jours", "30j": "Les 30 derniers jours"}
MODELES = {"complet": "Compte rendu complet (modèle prêt à l'emploi)",
           "personnalise": "Analyse personnalisée : décrivez ce que vous voulez recevoir"}
PERIODES_IMMEDIATES = {"semaine": "La semaine dernière (lundi à dimanche)", "mois": "Le mois dernier",
                       "7j": "Les 7 derniers jours", "30j": "Les 30 derniers jours"}
GRAPHIQUES = {"volume": "Appels reçus et décrochés dans le temps", "heures": "Appels reçus et manqués selon l'heure",
              "issues": "Issue des appels", "telephones": "Taux de décroché par téléphone",
              "transferts": "Principaux transferts", "sujets": "Sujets d'appel les plus fréquents",
              "langues": "Langues des appelants"}
HEURE_ENVOI = 7          # heure locale de l'envoi automatique
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]


# ----------------------------------------------------------------- périodes
def maintenant_local(fuseau):
    return datetime.now(ZoneInfo(fuseau or "Europe/Paris")).replace(tzinfo=None, microsecond=0)


def periode(genre: str, fuseau: str, ref: datetime | None = None):
    """(début, fin, libellé) en heure locale. `ref` : instant de l'envoi (par défaut maintenant)."""
    m = ref or maintenant_local(fuseau)
    minuit = m.replace(hour=0, minute=0, second=0)
    if genre in ("semaine", "hebdo"):
        fin = minuit - timedelta(days=minuit.weekday())
        debut = fin - timedelta(days=7)
        return debut, fin, f"semaine du {debut:%d/%m} au {(fin - timedelta(days=1)):%d/%m/%Y}"
    if genre == "hier":
        return minuit - timedelta(days=1), minuit, f"journée du {(minuit - timedelta(days=1)):%d/%m/%Y}"
    if genre in ("mois", "mensuel"):
        fin = minuit.replace(day=1)
        debut = (fin - timedelta(days=1)).replace(day=1)
        return debut, fin, f"{MOIS[debut.month - 1]} {debut.year}"
    jours = 30 if genre == "30j" else 7
    debut = minuit - timedelta(days=jours)
    return debut, minuit, f"du {debut:%d/%m} au {(minuit - timedelta(days=1)):%d/%m/%Y}"


def prochaine_echeance(frequence: str, fuseau: str, apres: datetime | None = None, jour: int | None = None,
                       heure: int = HEURE_ENVOI, minute: int = 0, date_unique: datetime | None = None) -> datetime:
    """Prochain envoi en heure locale. hebdo : `jour` 0 (lundi) à 6 ; mensuel : `jour` 1 à 28 ; unique : `date_unique`."""
    m = apres or maintenant_local(fuseau)
    base = m.replace(hour=heure, minute=minute, second=0)
    if frequence == "unique":
        return date_unique or m
    if frequence == "quotidien":
        return base if base > m else base + timedelta(days=1)
    if frequence == "hebdo":
        j = 0 if jour is None else int(jour) % 7
        d = base + timedelta(days=(j - m.weekday()) % 7)
        return d if d > m else d + timedelta(days=7)
    j = min(max(int(jour or 1), 1), 28)
    d = base.replace(day=j)
    if d > m:
        return d
    return (d.replace(day=1) + timedelta(days=32)).replace(day=j)


def periode_couverte(couverture: str, frequence: str, fuseau: str, ref: datetime | None = None):
    """Période analysée par un envoi programmé. « auto » : la veille, les 7 jours ou le mois écoulés."""
    if couverture in ("hier", "semaine", "mois", "7j", "30j"):
        return periode(couverture, fuseau, ref)
    return periode({"quotidien": "hier", "hebdo": "7j", "mensuel": "mois"}.get(frequence, "7j"), fuseau, ref)


def libelle_programme(p) -> str:
    h = f"{p['heure']} h{p['minute']:02d}" if p.get("minute") else f"{p['heure']} h"
    if p["frequence"] == "quotidien":
        return f"Chaque jour à {h}"
    if p["frequence"] == "hebdo":
        return f"Chaque {JOURS[(p.get('jour') or 0) % 7]} à {h}"
    if p["frequence"] == "mensuel":
        return f"Le {p.get('jour') or 1} de chaque mois à {h}"
    if not p.get("prochain"):
        return "Une seule fois"
    d = p["prochain"].astimezone(ZoneInfo("Europe/Paris")) if p["prochain"].tzinfo else p["prochain"]
    return f"Une seule fois, le {d:%d/%m/%Y} à {d.hour} h" + (f"{d:%M}" if d.minute else "")


def adresses(texte: str) -> list[str]:
    vus = []
    for a in re.split(r"[\s,;]+", texte or ""):
        a = a.strip().lower()
        if a and EMAIL_RE.match(a) and a not in vus:
            vus.append(a)
    return vus[:10]


def creer_programme(c, hotel_id, cree_par, fuseau, *, frequence, destinataires, modele="complet", demande=None,
                    nom="", jour=None, heure=HEURE_ENVOI, minute=0, couverture="auto", cibles=None, date_unique=None):
    """Enregistre un envoi automatique (formulaire Analyses automatiques ou assistant) et renvoie la ligne créée.
    Les valeurs sont supposées déjà vérifiées : fréquence connue, au moins une adresse valide."""
    fuseau = fuseau or "Europe/Paris"
    if frequence == "hebdo":
        jour = int(jour or 0) % 7
    elif frequence == "mensuel":
        jour = min(max(int(jour or 1), 1), 28)
    else:
        jour = None
    if frequence == "unique" and date_unique:
        heure, minute = date_unique.hour, date_unique.minute
    heure, minute = int(heure) % 24, int(minute) % 60
    couverture = couverture if couverture in COUVERTURES else "auto"
    nom = (nom or "").strip()[:80] or ("Compte rendu complet" if modele == "complet" else "Analyse personnalisée")
    prochain = prochaine_echeance(frequence, fuseau, None, jour, heure, minute, date_unique).replace(tzinfo=ZoneInfo(fuseau))
    return c.execute("insert into comptes_rendus_programmes (hotel_id, nom, frequence, destinataires, cree_par, prochain, "
                     "modele, demande, jour, heure, minute, couverture, cibles) "
                     "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *",
                     (hotel_id, nom, frequence, destinataires, cree_par, prochain, modele,
                      demande if modele == "personnalise" else None, jour, heure, minute, couverture,
                      list(cibles or []))).fetchone()


def libelle_prochain(d) -> str:
    return f"{d:%d/%m/%Y} à {d.hour} h" + (f"{d:%M}" if d.minute else "")


# ----------------------------------------------------------------- calcul
def _taux(n, d):
    return round(100 * n / d) if d else None


def _ev(v, ref):
    return stats.ecart(v, ref)


def _duree(s):
    if s is None:
        return "—"
    s = int(round(s))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def construire(c, hotel_id, debut, fin, libelle, cibles=None, demande=None) -> dict:
    """Le contenu complet d'un compte rendu (JSON) pour la période [début, fin[ en heure locale."""
    h = c.execute("select nom from hotels where id = %s", (hotel_id,)).fetchone()
    r = stats.reglages(c, hotel_id)
    types = ["Inbound"] + (["Internal"] if r["test"] else [])
    duree = fin - debut
    A = stats.charger(c, hotel_id, debut, fin, types)
    # Périodes précédentes de même durée (8 semaines pour une semaine) : repères habituels du compte rendu
    H = stats.charger(c, hotel_id, debut - synthese.nb_periodes(duree) * duree, debut, types)
    S = stats.charger(c, hotel_id, debut, fin, ["Outbound"])
    if cibles:      # téléphones ou groupes ciblés : les appels qui sont passés par l'un d'eux
        garde = lambda L: [a for a in L if any(stats.groupe(e) in cibles for e in a["legs"])]
        A, H, S = garde(A), garde(H), garde(S)
    B = [a for a in H if a["debut"] and a["debut"] >= debut - duree]
    sortants = len(S)
    chiffres = synthese.chiffres

    ca, cb = chiffres(A), chiffres(B)
    tuiles = [
        {"nom": "Appels reçus", "valeur": ca["recus"], "texte": str(ca["recus"]), "ev": _ev(ca["recus"], cb["recus"])},
        {"nom": "Taux de décroché", "valeur": ca["taux"], "texte": f"{ca['taux']} %" if ca["taux"] is not None else "—",
         "ev": (ca["taux"] - cb["taux"]) if ca["taux"] is not None and cb["taux"] is not None else None, "points": True},
        {"nom": "Appels manqués", "valeur": ca["manques"], "texte": str(ca["manques"]), "ev": _ev(ca["manques"], cb["manques"]),
         "inverse": True},
        {"nom": "Messagerie", "valeur": ca["messagerie"], "texte": str(ca["messagerie"]), "ev": _ev(ca["messagerie"], cb["messagerie"]),
         "inverse": True},
        {"nom": "Durée moyenne de conversation", "valeur": ca["conv_moy"], "texte": _duree(ca["conv_moy"]),
         "ev": _ev(ca["conv_moy"], cb["conv_moy"])},
        {"nom": "Attente moyenne avant décroché", "valeur": ca["attente_moy"], "texte": _duree(ca["attente_moy"]),
         "ev": _ev(ca["attente_moy"], cb["attente_moy"]), "inverse": True},
        {"nom": "Appelants différents", "valeur": ca["appelants"], "texte": str(ca["appelants"]),
         "ev": _ev(ca["appelants"], cb["appelants"])},
        {"nom": "Appels émis", "valeur": sortants, "texte": str(sortants), "ev": None},
    ]

    # Par téléphone (ou groupe) : premier téléphone qui a sonné
    par_tel = defaultdict(lambda: {"recus": 0, "decroches": 0})
    for a in A:
        g = next((stats.groupe(e) for e in a["legs"] if stats.groupe(e)), None) or "Standard (non attribué)"
        par_tel[g]["recus"] += 1
        par_tel[g]["decroches"] += stats.decroche(a)
    telephones = []
    for nom, v in sorted(par_tel.items(), key=lambda x: -x[1]["recus"]):
        obj = r["objectifs"].get(nom) or r["objectif_decroche"]
        t = _taux(v["decroches"], v["recus"])
        telephones.append({"nom": nom, **v, "taux": t, "objectif": obj, "sous_objectif": t is not None and obj and t < obj})

    # Séries des graphiques (dessinés par le code à partir des vraies données, jamais par une IA)
    issues = Counter(stats.issue(a) for a in A)
    heures = [{"h": h, "recus": 0, "manques": 0} for h in range(24)]
    for a in A:
        if a["debut"]:
            heures[a["debut"].hour]["recus"] += 1
            heures[a["debut"].hour]["manques"] += not stats.decroche(a)
    pas = stats.pas_de_temps(debut, fin)
    axe = stats.axe_temps(debut, fin, pas)
    vol = {k: {"label": k, "recus": 0, "decroches": 0} for k in axe}
    for a in A:
        k = stats.cle_temps(a["debut"], pas) if a["debut"] else None
        if k in vol:
            vol[k]["recus"] += 1
            vol[k]["decroches"] += stats.decroche(a)
    series = {"volume": list(vol.values()), "pas": pas, "heures": heures,
              "issues": [{"issue": k, "n": issues.get(k, 0)} for k in stats.ISSUES]}

    # Transferts
    tr = [t for a in A for t in stats.transferts(a)]
    paires = Counter((s, d) for s, d, _ in tr)
    transferts = {"total": len(tr), "aboutis": _taux(sum(1 for *_, ok in tr if ok), len(tr)),
                  "principaux": [{"de": s, "vers": d, "n": n} for (s, d), n in paires.most_common(5)]}

    # Créneaux : jour et heure où l'on manque le plus d'appels
    manques_h = Counter((a["debut"].weekday(), a["debut"].hour) for a in A if not stats.decroche(a) and a["debut"])
    creneaux = [{"libelle": f"{['lundi','mardi','mercredi','jeudi','vendredi','samedi','dimanche'][j]} {hh} h-{hh + 1} h", "n": n}
                for (j, hh), n in manques_h.most_common(3)]

    # Conversations analysées : sujets, questions sans réponse, langues
    syn = stats.syntheses(c, [a["id"] for a in A + B])
    sa = [syn[a["id"]] for a in A if a["id"] in syn]
    sb = [syn[a["id"]] for a in B if a["id"] in syn]
    cpt = Counter(s["sujet"] for y in sa for s in y["sujets"])
    cpt_b = Counter(s["sujet"] for y in sb for s in y["sujets"])
    sujets = [{"sujet": k, "n": n, "ev": _ev(n, cpt_b.get(k))} for k, n in cpt.most_common(8)]
    sans_rep = Counter(s["sujet"] for y in sa for s in y["sujets"] if s["repondu"] is False)
    langues = Counter(stats.langue(y["langue"]) for y in sa)
    conversations = {"active": bool(r["transcription"]), "analyses": len(sa), "sujets": sujets,
                     "sans_reponse": [{"sujet": k, "n": n} for k, n in sans_rep.most_common(5)],
                     "langues": [{"langue": k, "n": n, "part": _taux(n, len(sa))} for k, n in langues.most_common(5)]}

    # Points d'attention, en phrases
    pts = []
    if ca["recus"] == 0:
        pts.append("Aucun appel reçu sur la période : vérifiez que le standard est bien connecté.")
    if ca["taux"] is not None and ca["taux"] < r["objectif_decroche"]:
        pts.append(f"Taux de décroché de {ca['taux']} %, sous l'objectif de {r['objectif_decroche']} %.")
    for t in telephones:
        if t["sous_objectif"] and t["recus"] >= 5:
            pts.append(f"{t['nom']} : {t['taux']} % d'appels décrochés pour un objectif de {t['objectif']} %.")
    if creneaux and creneaux[0]["n"] >= 3:
        pts.append(f"Le créneau le plus difficile : {creneaux[0]['libelle']} ({creneaux[0]['n']} appels manqués).")
    if cb["manques"] and ca["manques"] > cb["manques"] * 1.2 and ca["manques"] - cb["manques"] >= 3:
        pts.append(f"Les appels manqués augmentent : {ca['manques']} contre {cb['manques']} sur la période précédente.")
    for s in conversations["sans_reponse"][:2]:
        pts.append(f"Question souvent restée sans réponse : « {s['sujet']} » ({s['n']} fois).")
    if not r["transcription"]:
        pts.append("L'analyse des conversations est désactivée : les sujets d'appel et les langues ne sont pas inclus.")
    if not pts:
        pts.append("Rien d'inquiétant sur la période : les indicateurs sont dans vos objectifs.")

    synth = [{"date": a["debut"].strftime("%d/%m %H:%M") if a["debut"] else None,
              "telephones": " → ".join(dict.fromkeys(g for g in (stats.groupe(e) for e in a["legs"]) if g)) or None,
              "resume": syn[a["id"]]["resume"], "issue": syn[a["id"]]["issue"], "langue": syn[a["id"]]["langue"],
              "sujets": [{"sujet": x["sujet"], "repondu": x["repondu"]} for x in syn[a["id"]]["sujets"]]}
             for a in A if a["id"] in syn]
    detail = bilan.construire(c, hotel_id, A, debut, fin, syn, types, demande)
    partiel = {"telephones": telephones, "creneaux": creneaux, "conversations": conversations, "transferts": transferts}
    lecture = synthese.analyser(A, H, debut, fin, r, partiel, cibles, alertes_de_la_periode(c, hotel_id, debut, fin, cibles))
    return {"synthese": lecture,"organisation": h["nom"], "periode": libelle, "cibles": list(cibles or []), "_syntheses": synth, "debut": debut.isoformat(), "fin": fin.isoformat(),
            "bilan": detail,
            "genere_le": maintenant_local(r["fuseau"]).strftime("%d/%m/%Y à %H:%M"), "objectif": r["objectif_decroche"],
            "test": r["test"], "tuiles": tuiles, "telephones": telephones, "transferts": transferts,
            "creneaux": creneaux, "conversations": conversations, "points": pts, "series": series}


def alertes_de_la_periode(c, hotel_id, debut, fin, cibles=None) -> list[dict]:
    """Alertes ouvertes pendant la période (rappelées dans le compte rendu)."""
    try:
        with c.transaction():
            lignes = c.execute("select titre, telephone, resolue_le from alertes_evenements where hotel_id = %s "
                               "and statut in ('ouvert', 'resolu') and debut_local >= %s and debut_local < %s "
                               "order by debut_local", (hotel_id, debut, fin)).fetchall()
    except Exception:                                    # noqa: BLE001 — base sans la table des alertes
        return []
    return [{"titre": x["titre"], "telephone": x["telephone"], "resolue": x["resolue_le"] is not None}
            for x in lignes if not cibles or not x["telephone"] or x["telephone"] in cibles]


def graphiques_disponibles(cr: dict) -> list[str]:
    """Les graphiques qui ont des données pour ce document, dans l'ordre de lecture du compte rendu complet."""
    se = cr.get("series") or {}
    cv = cr.get("conversations") or {}
    ok = {"volume": any(v["recus"] for v in se.get("volume", [])) and len(se.get("volume", [])) > 1,
          "heures": any(h["recus"] for h in se.get("heures", [])),
          "issues": any(i["n"] for i in se.get("issues", [])),
          "telephones": len(cr.get("telephones") or []) >= 1,
          "transferts": bool((cr.get("transferts") or {}).get("principaux")),
          "sujets": bool(cv.get("sujets")), "langues": len(cv.get("langues") or []) >= 1}
    return [k for k in GRAPHIQUES if ok.get(k)]


def graphiques_du_document(cr: dict) -> list[dict]:
    """[{cle, titre, commentaire}] : ceux choisis par l'analyste, sinon tous ceux qui ont des données."""
    dispo = graphiques_disponibles(cr)
    choisis = [g for g in ((cr.get("analyse") or {}).get("graphiques") or []) if g.get("cle") in dispo]
    if cr.get("analyse") and choisis:
        return [{"cle": g["cle"], "titre": GRAPHIQUES[g["cle"]], "commentaire": g.get("commentaire") or ""} for g in choisis]
    return [{"cle": k, "titre": GRAPHIQUES[k], "commentaire": ""} for k in dispo]


# ----------------------------------------------------------------- PDF
_REMPLACE = {"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-", "…": "...", "→": "->", "€": "EUR",
             " ": " ", " ": " ", "•": "-", "≥": ">=", "≤": "<="}


def _latin(t) -> str:
    t = str(t)
    for a, b in _REMPLACE.items():
        t = t.replace(a, b)
    return t.encode("latin-1", "replace").decode("latin-1")


def _ev_txt(t):
    if t.get("ev") is None:
        return ""
    v = t["ev"]
    return f"{'+' if v > 0 else ''}{v}{' pts' if t.get('points') else ' %'} vs période précédente"


def pdf(cr: dict) -> bytes:
    if cr.get("alerte"):
        import pdf_synthese
        return pdf_synthese.construire_alerte(cr, config.URL)
    try:
        import pdf_rapport
        return pdf_rapport.construire_pdf(cr, graphiques_du_document(cr), config.URL)
    except Exception:
        log.exception("PDF illustré impossible, version simple")
        return pdf_simple(cr)


def pdf_simple(cr: dict) -> bytes:
    from fpdf import FPDF

    vert, gris = (15, 107, 102), (100, 110, 108)
    p = FPDF(format="A4")
    p.set_auto_page_break(True, margin=16)
    p.set_margins(16, 16, 16)
    p.add_page()
    W = p.w - 32

    def titre(t):
        p.ln(4)
        p.set_font("Helvetica", "B", 13)
        p.set_text_color(*vert)
        p.cell(W, 8, _latin(t), new_x="LMARGIN", new_y="NEXT")
        p.set_text_color(17, 24, 39)

    def texte(t, taille=10, style=""):
        p.set_font("Helvetica", style, taille)
        p.multi_cell(W, 5.5, _latin(t), new_x="LMARGIN", new_y="NEXT")

    def tableau(entetes, lignes, largeurs):
        p.set_font("Helvetica", "B", 9)
        p.set_fill_color(238, 244, 243)
        for e, w in zip(entetes, largeurs):
            p.cell(w, 7, _latin(e), border=0, fill=True)
        p.ln()
        p.set_font("Helvetica", "", 9)
        for ligne in lignes:
            for v, w in zip(ligne, largeurs):
                p.cell(w, 6.5, _latin(v))
            p.ln()

    p.set_font("Helvetica", "B", 20)
    p.set_text_color(*vert)
    p.cell(W, 10, "CallPlot", new_x="LMARGIN", new_y="NEXT")
    p.set_text_color(17, 24, 39)
    p.set_font("Helvetica", "B", 15)
    p.multi_cell(W, 8, _latin(f"{'Analyse' if cr.get('analyse') else 'Compte rendu'} · {cr['organisation']}"),
                 new_x="LMARGIN", new_y="NEXT")
    p.set_font("Helvetica", "", 10)
    p.set_text_color(*gris)
    p.cell(W, 6, _latin(f"Période : {cr['periode']} · généré le {cr['genere_le']}"
                        + (f" · téléphones : {', '.join(cr['cibles'])}" if cr.get("cibles") and not cr.get("analyse") else "")),
           new_x="LMARGIN", new_y="NEXT")
    p.set_text_color(17, 24, 39)

    an = cr.get("analyse")
    if an:
        p.set_font("Helvetica", "I", 9)
        p.set_text_color(*gris)
        p.multi_cell(W, 5, _latin(f"Votre demande : « {cr.get('demande', '')} »"
                                  + (f" · téléphones : {', '.join(cr['cibles'])}" if cr.get("cibles") else "")),
                     new_x="LMARGIN", new_y="NEXT")
        p.set_text_color(17, 24, 39)
        titre(an["titre"])
        texte(an["resume"], style="B")
        for sct in an["sections"]:
            p.ln(1)
            p.set_font("Helvetica", "B", 11)
            p.multi_cell(W, 6, _latin(sct["titre"]), new_x="LMARGIN", new_y="NEXT")
            if sct["texte"]:
                texte(sct["texte"])
            for pt in sct["points"]:
                texte(f"- {pt}")
        if an["recommandations"]:
            p.ln(1)
            p.set_font("Helvetica", "B", 11)
            p.cell(W, 6, "Recommandations", new_x="LMARGIN", new_y="NEXT")
            for r_ in an["recommandations"]:
                texte(f"- {r_}")
        p.ln(3)
        p.set_font("Helvetica", "B", 14)
        p.set_text_color(*vert)
        p.cell(W, 8, _latin("Chiffres de la période"), new_x="LMARGIN", new_y="NEXT")
        p.set_text_color(17, 24, 39)
    elif cr.get("demande"):
        texte(f"L'analyse demandée n'a pas pu être rédigée ({cr.get('analyse_erreur')}). Voici le compte rendu complet.", style="I")
    titre("Points d'attention")
    for pt in cr["points"]:
        texte(f"- {pt}")

    titre("Chiffres clés")
    col = W / 2
    for i, t in enumerate(cr["tuiles"]):
        if i % 2 == 0 and i:
            p.ln(13)
        x, y = p.l_margin + (i % 2) * col, p.get_y()
        p.set_xy(x, y)
        p.set_font("Helvetica", "", 9)
        p.set_text_color(*gris)
        p.cell(col, 4.5, _latin(t["nom"]))
        p.set_xy(x, y + 4.5)
        p.set_font("Helvetica", "B", 13)
        p.set_text_color(17, 24, 39)
        p.cell(col * 0.45, 7, _latin(t["texte"]))
        p.set_font("Helvetica", "", 8)
        p.set_text_color(*gris)
        p.cell(col * 0.55, 7, _latin(_ev_txt(t)))
        p.set_xy(x, y)
    p.ln(14)
    p.set_text_color(17, 24, 39)

    if cr["telephones"]:
        titre("Par téléphone")
        tableau(["Téléphone ou groupe", "Reçus", "Décrochés", "Taux", "Objectif"],
                [[t["nom"][:45], t["recus"], t["decroches"], f"{t['taux']} %" if t["taux"] is not None else "-",
                  f"{t['objectif']} %"] for t in cr["telephones"]], [W * .44, W * .14, W * .14, W * .14, W * .14])

    titre("Transferts")
    tr = cr["transferts"]
    if tr["total"]:
        texte(f"{tr['total']} transfert(s), dont {tr['aboutis']} % ont abouti à une personne.")
        if tr["principaux"]:
            tableau(["De", "Vers", "Nombre"], [[x["de"][:35], x["vers"][:35], x["n"]] for x in tr["principaux"]],
                    [W * .42, W * .42, W * .16])
    else:
        texte("Aucun transfert sur la période.")

    if cr["creneaux"]:
        titre("Créneaux avec le plus d'appels manqués")
        for x in cr["creneaux"]:
            texte(f"- {x['libelle']} : {x['n']} appel(s) manqué(s)")

    titre("Sujets d'appel et langues")
    cv = cr["conversations"]
    if not cv["active"]:
        texte("L'analyse des conversations est désactivée (Réglages) : cette partie sera remplie une fois activée.")
    elif not cv["analyses"]:
        texte("Aucune conversation analysée sur la période.")
    else:
        texte(f"{cv['analyses']} conversation(s) analysée(s).")
        if cv["sujets"]:
            tableau(["Sujet", "Appels", "Évolution"],
                    [[s["sujet"][:60], s["n"], (f"{'+' if s['ev'] > 0 else ''}{s['ev']} %" if s["ev"] is not None else "nouveau")]
                     for s in cv["sujets"]], [W * .64, W * .16, W * .2])
        if cv["sans_reponse"]:
            p.ln(2)
            texte("Questions restées sans réponse :", style="B")
            for s in cv["sans_reponse"]:
                texte(f"- {s['sujet']} ({s['n']})")
        if cv["langues"]:
            p.ln(2)
            texte("Langues : " + ", ".join(f"{x['langue']} {x['part']} %" for x in cv["langues"]))

    p.ln(6)
    p.set_font("Helvetica", "", 8)
    p.set_text_color(*gris)
    texte(f"Compte rendu automatique CallPlot · {config.URL}", taille=8)
    return bytes(p.output())


def nom_fichier(doc) -> str:
    c_ = doc["contenu"]
    debut = "alerte" if c_.get("alerte") else "compte-rendu"
    base = re.sub(r"[^A-Za-z0-9]+", "-", _latin(f"{debut}-{c_['organisation']}-{c_.get('periode') or c_.get('detectee_le') or ''}")
                  .encode("ascii", "ignore").decode()).strip("-").lower()
    return (base or "compte-rendu") + ".pdf"


# ----------------------------------------------------------------- génération, envoi, échéances
def generer(c, hotel_id, debut, fin, libelle, cree_par=None, programme_id=None, modele="complet",
            demande=None, cibles=None, http=None) -> dict:
    """Calcule le document et le range. modele « personnalise » : l'analyste IA répond à `demande` à partir
    des chiffres calculés ; s'il est indisponible, le compte rendu complet part quand même, avec la raison."""
    cr = construire(c, hotel_id, debut, fin, libelle, cibles, demande if modele == "personnalise" else None)
    syntheses = cr.pop("_syntheses", [])
    cout, titre = 0.0, f"Compte rendu · {libelle}"
    if modele == "personnalise" and (demande or "").strip():
        cr["demande"] = demande.strip()[:2000]
        try:
            a = analyste.analyser(cr["demande"], analyste.donnees_pour_ia(cr, syntheses), http=http)
            cout = a.pop("cout", 0.0)
            cr["analyse"] = a
            titre = f"{a['titre']} · {libelle}"
        except ia.ErreurIA as e:
            cr["analyse_erreur"] = str(e)
            cr["points"].insert(0, f"L'analyse demandée n'a pas pu être rédigée ({e}). Voici le compte rendu complet.")
            titre = f"Analyse · {libelle}"
    return c.execute("insert into documents (hotel_id, genre, titre, debut, fin, contenu, programme_id, cree_par, "
                     "cout_euros) values (%s, 'compte_rendu', %s, %s, %s, %s, %s, %s, %s) returning *",
                     (hotel_id, titre[:200], debut, fin, json.dumps(cr), programme_id, cree_par, cout)).fetchone()


def question(c, hotel_id, demande: str, debut=None, fin=None, libelle=None, cibles=None, cree_par=None,
             doc=None, http=None) -> dict:
    """Nouvelle analyse : une question sur une période, puis des précisions dans la même conversation.

    Sans `doc` : crée le document (genre 'document'). Avec `doc` : recalcule la même période et les mêmes
    téléphones, envoie à l'analyste les échanges précédents avec la nouvelle demande et met le document à jour.
    Si l'analyste est indisponible, la réponse précédente est gardée et la raison est notée dans la conversation."""
    demande = demande.strip()[:2000]
    ancien = (doc["contenu"] if isinstance(doc["contenu"], dict) else json.loads(doc["contenu"])) if doc else {}
    if doc:
        debut, fin, libelle, cibles = doc["debut"], doc["fin"], ancien["periode"], ancien.get("cibles") or []
    echanges = list(ancien.get("echanges") or [])
    textes = " ".join([e["texte"] for e in echanges if e.get("role") == "utilisateur"] + [demande])
    cr = construire(c, hotel_id, debut, fin, libelle, cibles, textes)
    syntheses = cr.pop("_syntheses", [])
    tours = [{"demande": echanges[i]["texte"], "reponse": echanges[i + 1].get("resume") or ""}
             for i in range(0, len(echanges) - 1, 2)
             if echanges[i]["role"] == "utilisateur" and echanges[i + 1]["role"] == "assistant" and not echanges[i + 1].get("erreur")]
    fuseau = c.execute("select fuseau from hotels where id = %s", (hotel_id,)).fetchone()["fuseau"] or "Europe/Paris"
    le = maintenant_local(fuseau).strftime("%d/%m/%Y à %H:%M")
    echanges.append({"role": "utilisateur", "texte": demande, "le": le})
    cr["demande"] = ancien.get("demande") or demande
    cr["precisions"] = [e["texte"] for e in echanges if e["role"] == "utilisateur"][1:]
    cout = 0.0
    try:
        a = analyste.analyser(demande, analyste.donnees_pour_ia(cr, syntheses), http=http, echanges=tours)
        cout = a.pop("cout", 0.0)
        cr["analyse"] = a
        echanges.append({"role": "assistant", "titre": a["titre"], "resume": a["resume"], "le": le})
    except ia.ErreurIA as e:
        if ancien.get("analyse"):
            cr["analyse"] = ancien["analyse"]
        else:
            cr["analyse_erreur"] = str(e)
        echanges.append({"role": "assistant", "erreur": str(e), "le": le})
    cr["echanges"] = echanges
    titre = (f"{cr['analyse']['titre']} · {libelle}" if cr.get("analyse") else f"Analyse · {libelle}")[:200]
    if doc:
        return c.execute("update documents set contenu = %s, titre = %s, cout_euros = cout_euros + %s, maj_le = now() "
                         "where id = %s and hotel_id = %s returning *",
                         (json.dumps(cr), titre, cout, doc["id"], hotel_id)).fetchone()
    return c.execute("insert into documents (hotel_id, genre, titre, debut, fin, contenu, cree_par, cout_euros) "
                     "values (%s, 'document', %s, %s, %s, %s, %s, %s) returning *",
                     (hotel_id, titre, debut, fin, json.dumps(cr), cree_par, cout)).fetchone()


def envoyer(c, doc, destinataires: list[str], par: str | None = None, entete: str | None = None) -> dict:
    """Envoie le document en PDF à chaque destinataire et garde la trace de l'envoi. `entete` : paragraphe d'ouverture."""
    cr = doc["contenu"] if isinstance(doc["contenu"], dict) else json.loads(doc["contenu"])
    doc = {**doc, "contenu": cr}
    fichier = (nom_fichier(doc), pdf(cr), "application/pdf")
    tuiles = {t["nom"]: t["texte"] for t in cr["tuiles"]}
    s = cr.get("synthese")
    if cr.get("alerte"):
        resume, points = f"{cr['titre']}\n{cr['texte']}" + (f"\n\nÀ retenir : {cr['a_retenir']}" if cr.get("a_retenir") else ""), ""
    elif s:          # verdict d'abord, puis ce qui ne va pas, et un seul conseil
        conseil = ((cr.get("analyse") or {}).get("recommandations") or [None])[0] or s.get("conseil")
        resume = (f"{s['verdict']['titre']}\n{s['verdict']['texte']}"
                  + ("\n\n" + "\n".join(f"{i}. {p['titre']}" for i, p in enumerate(s["problemes"], 1)) if s["problemes"] else "")
                  + (f"\n\nNotre conseil : {conseil}" if conseil else ""))
        points = ""
    else:
        resume = (f"Appels reçus : {tuiles.get('Appels reçus')} · décrochés : {tuiles.get('Taux de décroché')} · "
                  f"manqués : {tuiles.get('Appels manqués')}")
        points = "\n\nPoints d'attention :\n" + "\n".join(f"• {x}" for x in cr["points"][:4])
    statuts = {}
    for a in destinataires:
        statuts[a] = emails.notifier_suivi(
                       a, f"{doc['titre']} · {cr['organisation']}",
                       "Bonjour,\n\n" + (f"{entete}\n\n" if entete else "") + (f"Voici une alerte CallPlot de {cr['organisation']}, détectée le {cr.get('detectee_le')}."
                          if cr.get("alerte") else
                          f"Voici {'l’analyse' if cr.get('analyse') else 'le compte rendu'} CallPlot de "
                          f"{cr['organisation']} pour la période : {cr['periode']}.")
                       + (f"\n\n{cr['analyse']['titre']}\n{cr['analyse']['resume']}" if cr.get("analyse") else "")
                       + f"\n\n{resume}{points}" +
                       f"\n\nLe document complet est joint en PDF. Vous pouvez aussi le consulter en ligne :\n"
                       f"{config.URL}/h/{doc['hotel_id']}/documents/{doc['id']}\n"
                       + (f"\nEnvoyé par {par}.\n" if par else ""),
                       bouton="Voir le compte rendu", pieces=[fichier], c=c)
    c.execute("update documents set envois = envois || %s::jsonb where id = %s",
              (json.dumps([{"le": datetime.now(ZoneInfo("Europe/Paris")).strftime("%d/%m/%Y à %H:%M"),
                            "a": destinataires, "par": par, "statuts": statuts}]), doc["id"]))
    return statuts


def echeances() -> int:
    """Appelé à chaque tour de collecte : génère et envoie les comptes rendus arrivés à échéance."""
    n = 0
    with db.proprio() as c:
        dus = c.execute("select p.*, h.fuseau from comptes_rendus_programmes p join hotels h on h.id = p.hotel_id "
                        "where p.actif and p.prochain <= now() for update of p skip locked").fetchall()
        for p in dus:
            erreur = None
            try:
                ref = maintenant_local(p["fuseau"])
                debut, fin, libelle = periode_couverte(p["couverture"], p["frequence"], p["fuseau"], ref)
                doc = generer(c, p["hotel_id"], debut, fin, libelle, programme_id=p["id"], modele=p["modele"],
                              demande=p["demande"], cibles=list(p["cibles"] or []))
                statuts = envoyer(c, doc, list(p["destinataires"]))
                ko = [a for a, e in statuts.items() if e]
                notifications.pour_organisation(
                    c, p["hotel_id"], f"Analyse automatique {'non envoyée' if ko else 'envoyée'} : {libelle}",
                    (f"« {p['nom']} » : envoi en échec pour {', '.join(ko)}. Le PDF reste disponible dans l'historique."
                     if ko else f"« {p['nom']} » envoyé à {len(p['destinataires'])} destinataire(s)."),
                    f"/h/{p['hotel_id']}/documents/{doc['id']}")
                erreur = statuts[ko[0]] if ko else None
                n += 1
            except Exception as e:               # noqa: BLE001 — un compte rendu en échec n'arrête pas les autres
                log.exception("Compte rendu programmé %s en échec", p["id"])
                erreur = f"Compte rendu non généré : {e}"[:300]
            prochain = prochaine_echeance(p["frequence"], p["fuseau"], maintenant_local(p["fuseau"]), p["jour"],
                                          p["heure"], p["minute"])
            if p["frequence"] == "unique":      # on garde la date prévue, affichée dans la liste
                prochain = p["prochain"].astimezone(ZoneInfo(p["fuseau"] or "Europe/Paris")).replace(tzinfo=None)
            c.execute("update comptes_rendus_programmes set dernier_envoi = now(), prochain = %s, derniere_erreur = %s, "
                      "actif = actif and frequence <> 'unique' where id = %s",
                      (prochain.replace(tzinfo=ZoneInfo(p["fuseau"] or "Europe/Paris")), erreur, p["id"]))
    return n


def graphiques_web(cr: dict) -> list[dict]:
    """Mêmes figures que le PDF, prêtes pour un rendu HTML/CSS simple (colonnes, barres ou barre empilée)."""
    se, cv, out = cr.get("series") or {}, cr.get("conversations") or {}, []

    def pc(v, m):
        return round(100 * (v or 0) / m, 1) if m else 0

    for g in graphiques_du_document(cr):
        k, f = g["cle"], {**g, "points": []}
        if k in ("volume", "heures"):
            pts = se.get(k) or []
            if k == "heures":
                actifs = [p["h"] for p in pts if p["recus"]]
                pts = [p for p in pts if actifs and min(actifs) <= p["h"] <= max(actifs)]
            m = max([p["recus"] for p in pts] + [1])
            second = "decroches" if k == "volume" else "manques"
            f.update(type="colonnes", legende=("Reçus", "Décrochés" if k == "volume" else "Manqués"),
                     classe2="ok" if k == "volume" else "ko")
            f["points"] = [{"lib": p.get("label") or f"{p['h']} h", "v": p["recus"], "v2": p[second],
                           "pct": pc(p["recus"], m), "pct2": pc(p[second], m)} for p in pts]
        elif k == "issues":
            items = se.get("issues") or []
            tot = sum(i["n"] for i in items)
            f["type"] = "empile"
            f["points"] = [{"lib": i["issue"], "v": i["n"], "pct": pc(i["n"], tot),
                           "classe": {"Répondu": "ok", "Messagerie": "info", "Abandonné": "att"}.get(i["issue"], "ko")}
                          for i in items if i["n"]]
        else:
            if k == "telephones":
                brut = [(t["nom"], t["taux"] or 0, f"{t['taux']} %" if t["taux"] is not None else "—",
                         "ko" if t.get("sous_objectif") else "", t["objectif"]) for t in cr["telephones"][:10]]
                m = 100
            else:
                brut = {"transferts": [(f"{x['de']} → {x['vers']}", x["n"], str(x["n"]), "", None)
                                       for x in (cr.get("transferts") or {}).get("principaux") or []],
                        "sujets": [(s["sujet"], s["n"], str(s["n"]), "", None) for s in (cv.get("sujets") or [])[:8]],
                        "langues": [(x["langue"], x["part"] or 0, f"{x['part']} %", "", None)
                                    for x in cv.get("langues") or []]}[k]
                m = 100 if k == "langues" else max([b[1] for b in brut] + [1])
            f["type"] = "barres"
            f["points"] = [{"lib": a, "v": v, "texte": t, "pct": pc(v, m), "classe": cl,
                           "repere": pc(o, m) if o else None} for a, v, t, cl, o in brut]
        out.append(f)
    return out
