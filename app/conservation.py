"""Suppression des données 90 jours après la fin d'un abonnement (ou d'un essai non suivi d'une souscription).

Rappels à J-30 et J-7 aux administrateurs (e-mail et notification), avec l'export et la souscription possibles
jusqu'au bout. À l'échéance, toutes les données de l'organisation sont supprimées : appels, synthèses,
documents, standard, téléphones, équipe et accès. La ligne de l'organisation et ses factures sont gardées
(obligation légale). Chaque suppression est journalisée dans suppressions_donnees.

Appelé par la boucle de collecte (une fois par heure). Pour voir ce qui serait fait sans rien toucher :
    python conservation.py --simulation
"""
import json
import logging
import sys
from datetime import datetime, timedelta, timezone

import abonnement
import config
import db
import emails
import notifications as notif

log = logging.getLogger("julie.conservation")
J = abonnement.CONSERVATION_JOURS

# Ordre de suppression : les appels d'abord (étapes, événements, transcriptions et sujets suivent en cascade).
TABLES = ["appels", "passages_files", "choix_menus", "traitements_audio", "syntheses", "sujets_catalogue", "rapports", "documents",
          "comptes_rendus_programmes", "stats_cache", "notifications", "postes", "numeros", "services",
          "pbx_connexions", "interets_integration", "invitations", "acces_prestataire", "membres_hotel"]


def fin_abonnement(h) -> datetime | None:
    """Date de fin de l'accès : abonnement terminé, ou essai expiré sans souscription."""
    if h["abonnement"] == "termine":
        return h["termine_le"]
    if h["abonnement"] == "essai" and h["essai_fin"] and h["essai_fin"] < datetime.now(timezone.utc):
        return h["essai_fin"]
    return None


def _admins(c, hid):
    return [r["email"] for r in c.execute(
        "select u.email from membres_hotel m join utilisateurs u on u.id = m.user_id "
        "where m.hotel_id = %s and 'administration' = any(m.roles::text[])", (hid,))]


def rappel(c, h, jours: int, quand: datetime) -> None:
    hid, date = h["id"], quand.astimezone(timezone.utc).strftime("%d/%m/%Y")
    titre = f"Données de {h['nom']} supprimées dans {jours} jours"
    texte = (f"Votre abonnement est terminé. Le {date}, toutes les données de {h['nom']} seront supprimées "
             f"(appels, analyses, documents). Exportez-les ou souscrivez une formule pour les garder.")
    notif.pour_organisation(c, hid, titre, texte, f"/h/{hid}/abonnement", cle=f"suppression-j{jours}-{hid}-{date}",
                            roles=("administration",))
    for a in _admins(c, hid):
        emails.notifier(a, titre, f"Bonjour,\n\n{texte}\n\nExporter vos données (CSV) :\n{config.URL}/h/{hid}/export\n\n"
                                  f"Souscrire une formule :\n{config.URL}/h/{hid}/abonnement?vue=formules\n\n"
                                  f"Les factures restent conservées.\n", bouton="Exporter mes données")
    c.execute(f"update hotels set rappel_j{jours}_le = now() where id = %s", (hid,))


def supprimer(c, h, simulation: bool = False) -> dict:
    """Supprime (ou compte, en simulation) les données de l'organisation. Renvoie le nombre de lignes par table."""
    hid, details = h["id"], {}
    admins = _admins(c, hid)
    for t in TABLES:
        details[t] = c.execute(f"select count(*) n from {t} where hotel_id = %s", (hid,)).fetchone()["n"]
        if not simulation and details[t]:
            c.execute(f"delete from {t} where hotel_id = %s", (hid,))
    details["factures_gardees"] = c.execute("select count(*) n from paiements_simules where hotel_id = %s",
                                            (hid,)).fetchone()["n"]
    if not simulation:
        c.execute("update hotels set donnees_supprimees_le = now(), transcription = false where id = %s", (hid,))
    c.execute("insert into suppressions_donnees (hotel_id, organisation, fin_abonnement, simulation, details) "
              "values (%s, %s, %s, %s, %s)", (hid, h["nom"], fin_abonnement(h), simulation, json.dumps(details)))
    if not simulation:
        for a in admins:
            emails.notifier(a, f"Les données de {h['nom']} ont été supprimées",
                            f"Bonjour,\n\nComme annoncé, {J} jours après la fin de l'abonnement, les données de "
                            f"{h['nom']} ont été supprimées de CallPlot. Les factures restent conservées.\n\n"
                            f"Vous pouvez recréer un espace à tout moment :\n{config.URL}\n")
        log.info("Données de %s supprimées : %s", h["nom"], details)
    return details


def passage(simulation: bool = False, maintenant: datetime | None = None) -> dict:
    """Envoie les rappels dus et supprime les données arrivées à échéance. Renvoie ce qui a été fait."""
    m = maintenant or datetime.now(timezone.utc)
    fait = {"rappels_j30": [], "rappels_j7": [], "suppressions": []}
    with db.proprio() as c:
        for h in c.execute("select * from hotels where donnees_supprimees_le is null "
                           "and abonnement in ('termine', 'essai')").fetchall():
            fin = fin_abonnement(h)
            if not fin:
                continue
            echeance = fin + timedelta(days=J)
            if m >= echeance:
                fait["suppressions"].append({"organisation": h["nom"], "details": supprimer(c, h, simulation)})
            elif m >= echeance - timedelta(days=7) and not h["rappel_j7_le"]:
                fait["rappels_j7"].append(h["nom"])
                if not simulation:
                    rappel(c, h, 7, echeance)
            elif m >= echeance - timedelta(days=30) and not h["rappel_j30_le"] and not h["rappel_j7_le"]:
                fait["rappels_j30"].append(h["nom"])
                if not simulation:
                    rappel(c, h, 30, echeance)
    return fait


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    simulation = "--reel" not in sys.argv
    print("Simulation : rien n'est modifié." if simulation else "Mode réel.")
    print(json.dumps(passage(simulation=simulation), ensure_ascii=False, indent=2))
