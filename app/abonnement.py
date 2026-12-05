"""Abonnement CallPlot : essai gratuit, formules, heures d'analyse, dépassement et plafond.

Le paiement est simulé pour l'instant (aucun prestataire de paiement branché) : souscrire enregistre
la formule et une ligne dans paiements_simules. Les règles d'accès, elles, sont réelles :
- essai de 14 jours sans carte, 5 h d'analyse ;
- à la fin de l'essai ou de l'abonnement, seules les pages Paiement et Export restent ouvertes ;
- l'analyse des conversations se met en pause quand le forfait et le plafond de dépassement sont atteints.
"""
from datetime import datetime, timedelta, timezone

FORMULES = {
    "essentiel": {"id": "essentiel", "nom": "Essentiel", "prix": 49, "heures": 30, "depassement": 0.60,
                  "pour": "Petites structures, une ou deux lignes"},
    "pro": {"id": "pro", "nom": "Pro", "prix": 99, "heures": 100, "depassement": 0.50,
            "pour": "Structures avec plusieurs services"},
    "grand": {"id": "grand", "nom": "Grand volume", "prix": 199, "heures": 300, "depassement": 0.40,
              "pour": "Organisations à fort trafic d'appels"},
}
ESSAI_JOURS, ESSAI_HEURES, CONSERVATION_JOURS = 14, 5, 90
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]


def date_fr(d) -> str:
    return f"{d.day}{'er' if d.day == 1 else ''} {MOIS[d.month - 1]} {d.year}" if d else "—"


def euros(x) -> str:
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",").replace(",00 €", " €")


def heures_utilisees(c, hotel_id) -> float:
    """Heures d'audio analysées depuis le début du mois (ou depuis le début de l'essai)."""
    r = c.execute("select coalesce(sum(t.secondes_audio), 0) s from traitements_audio t join hotels h on h.id = t.hotel_id "
                  "where t.hotel_id = %s and t.statut = 'traite' and t.cree_le >= case when h.abonnement = 'essai' "
                  "then coalesce(h.essai_fin - make_interval(days => %s), h.cree_le) else date_trunc('month', now()) end",
                  (hotel_id, ESSAI_JOURS)).fetchone()
    return float(r["s"]) / 3600


def etat(h, utilisees: float = 0.0) -> dict:
    """État de l'abonnement d'une organisation (ligne de la table hotels), pour l'en-tête et les pages."""
    now = datetime.now(timezone.utc)
    statut = h.get("abonnement") or "actif"
    termine = None
    if h.get("suspendu_le"):        # suspension manuelle par CallPlot (back office) : tout est fermé sauf l'export
        e = {"statut": "suspendu", "classe": "ko", "bloque": True, "quota": 0.0, "plafond_h": 0.0, "formule": None,
             "libelle": "Compte suspendu", "suspendu": date_fr(h["suspendu_le"]), "motif": h.get("suspendu_motif")}
    elif statut == "essai":
        fin = h.get("essai_fin")
        if fin and fin > now:
            reste = fin - now
            jours = reste.days + (1 if reste.seconds or reste.microseconds else 0)
            e = {"statut": "essai", "jours": jours, "fin": date_fr(fin), "classe": "att" if jours <= 3 else "info",
                 "libelle": f"Essai gratuit · J-{jours}", "bloque": False, "quota": float(ESSAI_HEURES),
                 "plafond_h": float(ESSAI_HEURES), "formule": None}
        else:
            termine = fin or now
    elif statut == "termine":
        termine = h.get("termine_le") or now
    if termine is not None:
        e = {"statut": "termine", "classe": "ko", "bloque": True, "quota": 0.0, "plafond_h": 0.0, "formule": None,
             "libelle": "Essai terminé" if statut == "essai" else "Abonnement terminé",
             "termine": date_fr(termine), "suppression": date_fr(termine + timedelta(days=CONSERVATION_JOURS)),
             "export_jusquau": termine + timedelta(days=CONSERVATION_JOURS)}
    elif statut != "essai" and not h.get("suspendu_le"):
        f = FORMULES.get(h.get("formule") or "pro", FORMULES["pro"])
        plafond = float(h.get("plafond_euros") or 0) if h.get("depassement", True) else 0.0
        e = {"statut": "actif", "classe": "ok", "libelle": f["nom"], "bloque": False, "formule": f,
             "quota": float(f["heures"]), "plafond": plafond, "depassement": bool(h.get("depassement", True)),
             "plafond_h": f["heures"] + plafond / f["depassement"]}
    e["utilisees"] = utilisees
    e["pct"] = utilisees / e["quota"] if e["quota"] else 0
    if e["statut"] == "actif":
        hs = max(0.0, utilisees - e["quota"])
        e["hors_forfait"], e["cout_hors_forfait"] = hs, hs * e["formule"]["depassement"]
    e["pause"] = e["statut"] not in ("termine", "suspendu") and utilisees >= e["plafond_h"]
    return e


def hotels_en_pause(c) -> list:
    """Organisations dont l'analyse est suspendue : accès terminé, ou forfait et plafond atteints."""
    res = []
    for h in c.execute("select * from hotels where transcription").fetchall():
        e = etat(h, heures_utilisees(c, h["id"]))
        if e["bloque"] or e["pause"]:
            res.append(h["id"])
    return res
