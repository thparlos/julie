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

import config
import db
import emails
import notifications
import stats

log = logging.getLogger("julie.comptes_rendus")

FREQUENCES = {"hebdo": "Chaque semaine (lundi 7 h)",
              "mensuel": "Chaque mois (le 1er à 7 h)"}
PERIODES_IMMEDIATES = {"semaine": "La semaine dernière (lundi à dimanche)", "mois": "Le mois dernier",
                       "7j": "Les 7 derniers jours", "30j": "Les 30 derniers jours"}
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
    if genre in ("mois", "mensuel"):
        fin = minuit.replace(day=1)
        debut = (fin - timedelta(days=1)).replace(day=1)
        return debut, fin, f"{MOIS[debut.month - 1]} {debut.year}"
    jours = 30 if genre == "30j" else 7
    debut = minuit - timedelta(days=jours)
    return debut, minuit, f"du {debut:%d/%m} au {(minuit - timedelta(days=1)):%d/%m/%Y}"


def prochaine_echeance(frequence: str, fuseau: str, apres: datetime | None = None) -> datetime:
    """Prochain envoi, en heure locale : lundi 7 h (hebdo) ou le 1er du mois 7 h (mensuel)."""
    m = apres or maintenant_local(fuseau)
    if frequence == "hebdo":
        d = (m - timedelta(days=m.weekday())).replace(hour=HEURE_ENVOI, minute=0, second=0)
        return d if d > m else d + timedelta(days=7)
    d = m.replace(day=1, hour=HEURE_ENVOI, minute=0, second=0)
    if d > m:
        return d
    return (d + timedelta(days=32)).replace(day=1)


def adresses(texte: str) -> list[str]:
    vus = []
    for a in re.split(r"[\s,;]+", texte or ""):
        a = a.strip().lower()
        if a and EMAIL_RE.match(a) and a not in vus:
            vus.append(a)
    return vus[:10]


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


def construire(c, hotel_id, debut, fin, libelle) -> dict:
    """Le contenu complet d'un compte rendu (JSON) pour la période [début, fin[ en heure locale."""
    h = c.execute("select nom from hotels where id = %s", (hotel_id,)).fetchone()
    r = stats.reglages(c, hotel_id)
    types = ["Inbound"] + (["Internal"] if r["test"] else [])
    duree = fin - debut
    A = stats.charger(c, hotel_id, debut, fin, types)
    B = stats.charger(c, hotel_id, debut - duree, debut, types)
    sortants = len(stats.charger(c, hotel_id, debut, fin, ["Outbound"]))

    def chiffres(L):
        dec = [a for a in L if stats.decroche(a)]
        issues = Counter(stats.issue(a) for a in L)
        conv = [stats._conv(a) for a in dec]
        att = [x for x in (stats.attente_decroche(a) for a in dec) if x is not None]
        return {"recus": len(L), "decroches": len(dec), "taux": _taux(len(dec), len(L)),
                "manques": issues["Sans réponse"] + issues["Abandonné"], "messagerie": issues["Messagerie"],
                "conv_moy": sum(conv) / len(conv) if conv else None, "attente_moy": sum(att) / len(att) if att else None,
                "appelants": len({a["origine_empreinte"] for a in L if a["origine_empreinte"]})}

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

    return {"organisation": h["nom"], "periode": libelle, "debut": debut.isoformat(), "fin": fin.isoformat(),
            "genere_le": maintenant_local(r["fuseau"]).strftime("%d/%m/%Y à %H:%M"), "objectif": r["objectif_decroche"],
            "test": r["test"], "tuiles": tuiles, "telephones": telephones, "transferts": transferts,
            "creneaux": creneaux, "conversations": conversations, "points": pts}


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
    p.multi_cell(W, 8, _latin(f"Compte rendu · {cr['organisation']}"), new_x="LMARGIN", new_y="NEXT")
    p.set_font("Helvetica", "", 10)
    p.set_text_color(*gris)
    p.cell(W, 6, _latin(f"Période : {cr['periode']} · généré le {cr['genere_le']}"), new_x="LMARGIN", new_y="NEXT")
    p.set_text_color(17, 24, 39)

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
    base = re.sub(r"[^A-Za-z0-9]+", "-", _latin(f"compte-rendu-{doc['contenu']['organisation']}-{doc['contenu']['periode']}")
                  .encode("ascii", "ignore").decode()).strip("-").lower()
    return (base or "compte-rendu") + ".pdf"


# ----------------------------------------------------------------- génération, envoi, échéances
def generer(c, hotel_id, debut, fin, libelle, cree_par=None, programme_id=None) -> dict:
    cr = construire(c, hotel_id, debut, fin, libelle)
    return c.execute("insert into documents (hotel_id, genre, titre, debut, fin, contenu, programme_id, cree_par) "
                     "values (%s, 'compte_rendu', %s, %s, %s, %s, %s, %s) returning *",
                     (hotel_id, f"Compte rendu · {libelle}", debut, fin, json.dumps(cr), programme_id, cree_par)).fetchone()


def envoyer(c, doc, destinataires: list[str], par: str | None = None) -> dict:
    """Envoie le document en PDF à chaque destinataire et garde la trace de l'envoi."""
    cr = doc["contenu"] if isinstance(doc["contenu"], dict) else json.loads(doc["contenu"])
    doc = {**doc, "contenu": cr}
    fichier = (nom_fichier(doc), pdf(cr), "application/pdf")
    tuiles = {t["nom"]: t["texte"] for t in cr["tuiles"]}
    resume = (f"Appels reçus : {tuiles.get('Appels reçus')} · décrochés : {tuiles.get('Taux de décroché')} · "
              f"manqués : {tuiles.get('Appels manqués')}")
    statuts = {}
    for a in destinataires:
        statuts[a] = emails.envoyer_suivi(
                       a, f"{doc['titre']} · {cr['organisation']}",
                       f"Bonjour,\n\nVoici le compte rendu CallPlot de {cr['organisation']} pour la période : {cr['periode']}."
                       f"\n\n{resume}\n\nPoints d'attention :\n" + "\n".join(f"• {x}" for x in cr["points"][:4]) +
                       f"\n\nLe compte rendu complet est joint en PDF. Vous pouvez aussi le consulter en ligne :\n"
                       f"{config.URL}/h/{doc['hotel_id']}/documents/{doc['id']}\n"
                       + (f"\nEnvoyé par {par}.\n" if par else ""),
                       bouton="Voir le compte rendu", pieces=[fichier])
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
                debut, fin, libelle = periode(p["frequence"], p["fuseau"], ref)
                doc = generer(c, p["hotel_id"], debut, fin, libelle, programme_id=p["id"])
                statuts = envoyer(c, doc, list(p["destinataires"]))
                ko = [a for a, e in statuts.items() if e]
                notifications.pour_organisation(
                    c, p["hotel_id"], f"Compte rendu {'non envoyé' if ko else 'envoyé'} : {libelle}",
                    (f"« {p['nom']} » : envoi en échec pour {', '.join(ko)}. Le PDF reste disponible dans l'historique."
                     if ko else f"« {p['nom']} » envoyé à {len(p['destinataires'])} destinataire(s)."),
                    f"/h/{p['hotel_id']}/documents/{doc['id']}")
                erreur = statuts[ko[0]] if ko else None
                n += 1
            except Exception as e:               # noqa: BLE001 — un compte rendu en échec n'arrête pas les autres
                log.exception("Compte rendu programmé %s en échec", p["id"])
                erreur = f"Compte rendu non généré : {e}"[:300]
            prochain = prochaine_echeance(p["frequence"], p["fuseau"], maintenant_local(p["fuseau"]))
            c.execute("update comptes_rendus_programmes set dernier_envoi = now(), prochain = %s, derniere_erreur = %s "
                      "where id = %s", (prochain.replace(tzinfo=ZoneInfo(p["fuseau"] or "Europe/Paris")), erreur, p["id"]))
    return n
