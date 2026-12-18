"""Surveillance de l'analyse des conversations, une fois par heure.

Trois situations sont signalées (cloche et e-mail, une fois par semaine ou par mois au plus) :
- le standard est connecté et reçoit des appels, mais l'analyse des conversations n'est pas activée ;
- l'analyse est activée, des appels sont décrochés, mais le standard ne transmet pas (ou peu) d'enregistrements ;
- les enregistrements arrivent mais la transcription échoue (problème de notre côté : le support est prévenu).
Et, à part : le standard garde presque autant de minutes d'enregistrement que sa capacité (il va effacer les
plus anciens), mesuré par audio.mesurer_standards().
Seul le flux continu compte : l'analyse d'appels passés lancée à la main n'entre pas dans ce calcul.
"""
import logging
from datetime import datetime

import abonnement
import config
import db
import emails
import notifications as notif

log = logging.getLogger("julie.surveillance")

ESSAIS = 3          # = audio.ESSAIS : au-delà, l'appel est en échec définitif
MIN_APPELS = 3      # en dessous, trop peu d'appels pour conclure


def etat(c, h) -> dict | None:
    """La situation la plus importante pour cette organisation, ou None si tout va bien."""
    if h.get("suspendu_le") or h.get("abonnement") == "termine" or h.get("donnees_supprimees_le"):
        return None
    hid = h["id"]
    connecte = c.execute(
        "select 1 from pbx_connexions cx where cx.archive_le is null and cx.connecte_le is not null "
        "and cx.secret_chiffre is not null and (cx.hotel_id = %s or cx.id in (select connexion_id from postes "
        "where hotel_id = %s and valable_au is null union select connexion_id from numeros where hotel_id = %s)) "
        "limit 1", (hid, hid, hid)).fetchone()
    if not connecte:
        return None
    if not h["transcription"]:
        n = c.execute("select count(*) n from appels a where a.hotel_id = %s and a.importe_le > now() - interval '7 days' "
                      "and a.debut > (now() at time zone %s) - interval '7 days' "
                      "and exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain)",
                      (hid, h.get("fuseau") or "Europe/Paris")).fetchone()["n"]
        return {"niveau": "desactive", "decroches": n} if n >= MIN_APPELS else None
    r = c.execute(
        "select count(*) filter (where t.statut = 'traite') traites, "
        "count(*) filter (where t.statut = 'absent' and coalesce(t.erreur, '') not like 'Enregistrement introuvable%%') absents, "
        "count(*) filter (where t.statut = 'erreur' and t.essais >= %s) echecs "
        "from traitements_audio t where t.hotel_id = %s and t.cree_le > now() - interval '7 days' "
        "and t.cree_le >= (select coalesce(transcription_depuis, '-infinity') from hotels where id = %s) "
        "and not exists (select 1 from recherches_enregistrements r where r.hotel_id = t.hotel_id "
        "                and r.lance_le is not null and t.appel_id = any(r.appels))",
        (ESSAIS, hid, hid)).fetchone()
    r = dict(r)
    if r["absents"] >= MIN_APPELS and r["traites"] == 0:
        return {"niveau": "aucun", **r}
    if r["echecs"] >= MIN_APPELS and r["traites"] == 0:
        return {"niveau": "echec", **r}
    if r["absents"] >= MIN_APPELS and r["absents"] > r["traites"]:
        return {"niveau": "partiel", **r}
    return None


def etat_remplissage(c, h) -> dict | None:
    """Le standard de l'organisation est-il presque plein d'enregistrements ? (seulement si l'analyse est active)"""
    if not h["transcription"] or h.get("suspendu_le") or h.get("donnees_supprimees_le"):
        return None
    hid = h["id"]
    cx = c.execute(
        "select cx.enreg_minutes, cx.enreg_quota_min, cx.enreg_couverture_h from pbx_connexions cx "
        "where cx.archive_le is null and cx.enreg_maj_le > now() - interval '1 day' and cx.enreg_quota_min > 0 "
        "and (cx.hotel_id = %s or cx.id in (select connexion_id from postes where hotel_id = %s and valable_au is null "
        "union select connexion_id from numeros where hotel_id = %s)) "
        "order by cx.enreg_minutes::float / cx.enreg_quota_min desc limit 1", (hid, hid, hid)).fetchone()
    if not cx or cx["enreg_minutes"] is None:
        return None
    pct = round(100 * cx["enreg_minutes"] / cx["enreg_quota_min"])
    if pct < config.ENREG_ALERTE_PCT:
        return None
    return {"niveau": "plein", "pct": pct, "minutes": cx["enreg_minutes"], "quota": cx["enreg_quota_min"],
            "couverture_h": float(cx["enreg_couverture_h"]) if cx["enreg_couverture_h"] is not None else None}


def message(niveau: str, e: dict, nom: str) -> tuple[str, str]:
    """(titre, texte) de la notification."""
    if niveau == "plein":
        periode = (f", soit environ les {e['couverture_h']:.0f} dernières heures" if e.get("couverture_h") else "")
        return (f"Le standard de {nom} est presque plein d'enregistrements",
                f"Le standard garde {e['minutes']} min d'enregistrements pour une capacité de {e['quota']} min "
                f"({e['pct']} %){periode}. Plein, Yeastar efface les plus anciens. CallPlot récupère chaque "
                "enregistrement quelques minutes après l'appel et le garde, chiffré, le temps de l'analyser : rien "
                "n'est perdu tant que la récupération fonctionne. Si de nouveaux appels n'ont plus d'enregistrement, "
                "vérifiez dans Yeastar (Système → Stockage → Nettoyage automatique) que les plus anciens sont bien "
                "effacés, ou augmentez la capacité d'enregistrement.")
    if niveau == "desactive":
        return (f"L'analyse des conversations n'est pas activée pour {nom}",
                f"Le standard est connecté et {e['decroches']} appel(s) ont été décrochés cette semaine, mais leurs "
                "conversations ne sont pas analysées : la case « Analyser les conversations de cette organisation » "
                "n'est pas cochée dans Organisation.")
    if niveau == "aucun":
        return (f"Aucun enregistrement d'appel reçu pour {nom}",
                f"{e['absents']} appel(s) décroché(s) cette semaine, aucun enregistrement trouvé sur le standard : "
                "l'analyse des conversations ne peut pas fonctionner. Il faut activer l'enregistrement des appels "
                "dans Yeastar (guide pas à pas).")
    if niveau == "partiel":
        return (f"Une partie des appels de {nom} n'a pas d'enregistrement",
                f"{e['absents']} appel(s) sans enregistrement cette semaine, contre {e['traites']} analysé(s). "
                "Certains postes ou lignes ne sont sans doute pas enregistrés dans Yeastar.")
    return (f"L'analyse des conversations de {nom} rencontre un problème",
            f"Les enregistrements arrivent, mais {e['echecs']} appel(s) n'ont pas pu être transcrits cette semaine. "
            "Notre équipe est prévenue et s'en occupe ; vous n'avez rien à faire.")


def destinataires(c, hid, niveau: str) -> list[dict]:
    """Administrateurs et membres « Intégration » de l'organisation, et l'équipe du prestataire qui a la main
    sur l'intégration. Une panne de transcription ne concerne que les administrateurs."""
    roles = ["administration"] if niveau == "echec" else ["administration", "integration"]
    gens = c.execute("select distinct u.id, u.email, 'administration' = any(m.roles::text[]) admin from membres_hotel m "
                     "join utilisateurs u on u.id = m.user_id where m.hotel_id = %s and m.roles::text[] && %s::text[]",
                     (hid, roles)).fetchall()
    if niveau != "echec":
        vus = {g["id"] for g in gens}
        gens += [g for g in c.execute(
            "select distinct u.id, u.email, false admin from acces_prestataire a "
            "join membres_prestataire mp on mp.prestataire_id = a.prestataire_id join utilisateurs u on u.id = mp.user_id "
            "where a.hotel_id = %s and a.statut = 'actif' and 'integration' = any(a.roles::text[])", (hid,)).fetchall()
            if g["id"] not in vus]
    return gens


def lien(hid, niveau: str, admin: bool) -> str:
    if niveau == "desactive":
        return f"/h/{hid}/reglages#analyse" if admin else f"/h/{hid}/integration?etape=5#analyse"
    if niveau == "echec":
        return f"/h/{hid}/reglages#analyse"
    if niveau == "plein":
        return f"/h/{hid}/standard#remplissage" if admin else f"/h/{hid}/integration"
    return f"/h/{hid}/standard#enregistrement" if admin else f"/h/{hid}/integration?etape=5#enregistrement"


def cle(hid, niveau: str, maintenant: datetime | None = None) -> str:
    m = maintenant or datetime.now()
    periode = m.strftime("%Y-%m") if niveau == "desactive" else m.strftime("%G-%V")   # par mois, sinon par semaine
    return f"surveillance-{niveau}-{hid}-{periode}"


def signaler(c, h, e: dict) -> int:
    """Cloche et e-mail pour chaque destinataire, une seule fois par période. Renvoie le nombre de personnes prévenues."""
    hid, niveau = h["id"], e["niveau"]
    titre, texte = message(niveau, e, h["nom"])
    k, n = cle(hid, niveau), 0
    for g in destinataires(c, hid, niveau):
        url = lien(hid, niveau, g["admin"])
        if notif.creer(c, g["id"], titre, texte, url, hid, k):
            n += 1
            emails.notifier(g["email"], titre, f"Bonjour,\n\n{texte}\n\n{config.URL}{url}\n",
                            bouton="Voir dans CallPlot")
    if niveau == "echec" and n and config.EMAIL_SUPPORT:
        emails.envoyer(config.EMAIL_SUPPORT, f"[Surveillance] Transcriptions en échec : {h['nom']}",
                       f"{e['echecs']} appel(s) en échec définitif cette semaine pour {h['nom']} ({hid}), "
                       f"aucun traité.\n\n{config.URL}/admin/organisations/{hid}\n")
    return n


def passage() -> dict:
    res = {"signalements": 0, "personnes": 0}
    with db.proprio() as c:
        for h in c.execute("select * from hotels where donnees_supprimees_le is null and suspendu_le is null "
                           "and abonnement <> 'termine'").fetchall():
            try:
                if abonnement.etat(h, 0)["bloque"]:          # essai fini, accès suspendu : rien à surveiller
                    continue
                for e in (etat(c, h), etat_remplissage(c, h)):
                    if e:
                        n = signaler(c, h, e)
                        if n:
                            res["signalements"] += 1
                            res["personnes"] += n
            except Exception:                                # noqa: BLE001
                log.exception("Surveillance de l'organisation %s en échec", h["id"])
    return res
