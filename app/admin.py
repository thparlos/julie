"""Back office CallPlot : vue d'ensemble des organisations, prestataires et standards, actions manuelles journalisées.

Réservé aux adresses de JULIE_ADMINS (voir serveur/configurer-support.sh). Toutes les lectures passent par la
connexion propriétaire (pas de RLS) : les routes vérifient l'accès avant d'appeler ces fonctions.
"""
import json
from datetime import datetime, timedelta, timezone

import abonnement

STATUTS_ORG = {"essai": ("Essai", "info"), "actif": ("Payant", "ok"), "termine": ("Terminé", "ko"),
               "suspendu": ("Suspendu", "ko")}
LIBELLES_ACTIONS = {
    "prolonger_essai": "Essai prolongé",
    "formule": "Formule activée ou changée",
    "suspendre": "Compte suspendu",
    "reactiver": "Compte réactivé",
    "renvoyer_verification": "E-mail de vérification renvoyé",
    "emails_prestataire": "E-mails du prestataire activés ou coupés",
}


def debut_mois():
    n = datetime.now(timezone.utc)
    return n.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def journaliser(c, moi, action, cible, cible_id, cible_nom=None, **details):
    c.execute("insert into journal_admin (par, par_email, action, cible, cible_id, cible_nom, details) "
              "values (%s, %s, %s, %s, %s, %s, %s)",
              (moi["id"], moi["email"], action, cible, str(cible_id), cible_nom, json.dumps(details, default=str)))


def cout_ia(c, hid=None, depuis=None):
    """Coût IA (transcriptions et documents générés) depuis le début du mois, en euros."""
    depuis = depuis or debut_mois()
    f = " and hotel_id = %s" if hid else ""
    a = (depuis, hid) if hid else (depuis,)
    t = c.execute(f"select coalesce(sum(cout_euros), 0) s from traitements_audio where cree_le >= %s{f}", a).fetchone()["s"]
    d = c.execute(f"select coalesce(sum(cout_euros), 0) s from documents where cree_le >= %s{f}", a).fetchone()["s"]
    return float(t) + float(d)


def _etat_standard(c, hid):
    """Connexion au standard d'une organisation (la sienne ou celle, mutualisée, de son prestataire)."""
    cx = c.execute("select cx.*, p.nom prestataire from pbx_connexions cx left join prestataires p on p.id = cx.prestataire_id "
                   "where cx.archive_le is null and (cx.hotel_id = %s or cx.id in (select connexion_id from postes "
                   "where hotel_id = %s and valable_au is null union select connexion_id from numeros where hotel_id = %s)) "
                   "order by cx.connecte_le nulls last limit 1", (hid, hid, hid)).fetchone()
    if not cx:
        return {"libelle": "Pas connecté", "classe": "att", "cx": None, "derniere": None}
    der = c.execute("select * from collectes where connexion_id = %s order by id desc limit 1", (cx["id"],)).fetchone()
    if not cx["connecte_le"]:
        return {"libelle": "Connexion inachevée", "classe": "att", "cx": cx, "derniere": der}
    if der and der["erreur"]:
        return {"libelle": "En erreur", "classe": "ko", "cx": cx, "derniere": der}
    return {"libelle": "Connecté", "classe": "ok", "cx": cx, "derniere": der}


def ligne_org(c, h):
    e = abonnement.etat(h, abonnement.heures_utilisees(c, h["id"]))
    statut = e["statut"]
    if statut == "termine" and h["abonnement"] == "essai":
        libelle = ("Essai terminé", "ko")
    else:
        libelle = STATUTS_ORG.get(statut, (statut, ""))
    fin = (h["essai_fin"] if statut == "essai" or h["abonnement"] == "essai" else h["termine_le"])
    return {**h, "etat": e, "statut": statut, "statut_libelle": libelle[0], "statut_classe": libelle[1],
            "formule_nom": (abonnement.FORMULES.get(h["formule"]) or {}).get("nom") if h["abonnement"] == "actif" else None,
            "fin": fin, "cout_mois": cout_ia(c, h["id"]), "standard": _etat_standard(c, h["id"])}


def organisations(c, q="", statut=""):
    rows = c.execute("select h.*, u.email cree_par_email, (select count(*) from membres_hotel m where m.hotel_id = h.id) membres "
                     "from hotels h left join utilisateurs u on u.id = h.cree_par "
                     "where (%s = '' or h.nom ilike %s or h.siret like %s or u.email ilike %s) order by h.cree_le desc",
                     (q, f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
    res = [ligne_org(c, h) for h in rows]
    if statut:
        res = [o for o in res if o["statut"] == statut or (statut == "essai_termine" and o["statut"] == "termine"
                                                            and o["abonnement"] == "essai")]
    return res


def organisation(c, hid):
    h = c.execute("select h.*, u.email cree_par_email from hotels h left join utilisateurs u on u.id = h.cree_par "
                  "where h.id = %s", (hid,)).fetchone()
    if not h:
        return None
    o = ligne_org(c, h)
    o["membres_liste"] = c.execute(
        "select u.id, u.email, u.nom, u.email_verifie_le, m.roles::text[] roles from membres_hotel m "
        "join utilisateurs u on u.id = m.user_id where m.hotel_id = %s order by u.email", (hid,)).fetchall()
    o["prestataires"] = c.execute(
        "select p.id, p.nom, a.statut, a.roles::text[] roles, a.accorde_le from acces_prestataire a "
        "join prestataires p on p.id = a.prestataire_id where a.hotel_id = %s order by a.statut = 'actif' desc, p.nom",
        (hid,)).fetchall()
    o["paiements"] = c.execute("select * from paiements_simules where hotel_id = %s order by paye_le desc limit 12",
                               (hid,)).fetchall()
    o["interets"] = [r["systeme"] for r in c.execute("select systeme from interets_integration where hotel_id = %s", (hid,))]
    o["journal"] = c.execute("select * from journal_admin where cible = 'organisation' and cible_id = %s "
                             "order by le desc limit 30", (str(hid),)).fetchall()
    o["appels_30j"] = c.execute("select count(*) n from appels where hotel_id = %s and debut > now() - interval '30 days'",
                                (hid,)).fetchone()["n"]
    return o


def prestataires(c):
    ps = c.execute("select p.*, u.email cree_par_email, "
                   "(select count(*) from membres_prestataire m where m.prestataire_id = p.id) membres "
                   "from prestataires p left join utilisateurs u on u.id = p.cree_par order by p.nom").fetchall()
    for p in ps:
        p["clients"] = c.execute("select h.id, h.nom, a.statut from acces_prestataire a join hotels h on h.id = a.hotel_id "
                                 "where a.prestataire_id = %s and a.statut in ('actif', 'en_attente') order by h.nom",
                                 (p["id"],)).fetchall()
        p["standards"] = c.execute("select count(*) n from pbx_connexions where prestataire_id = %s and archive_le is null",
                                   (p["id"],)).fetchone()["n"]
    return ps


def standards(c):
    cxs = c.execute("select cx.*, h.nom organisation, p.nom prestataire from pbx_connexions cx "
                    "left join hotels h on h.id = cx.hotel_id left join prestataires p on p.id = cx.prestataire_id "
                    "where cx.archive_le is null order by cx.connecte_le desc nulls last").fetchall()
    for cx in cxs:
        cx["derniere"] = c.execute("select * from collectes where connexion_id = %s order by id desc limit 1",
                                   (cx["id"],)).fetchone()
        cx["derniere_ok"] = c.execute("select max(fin) le from collectes where connexion_id = %s and erreur is null",
                                      (cx["id"],)).fetchone()["le"]
        cx["erreurs_24h"] = c.execute("select count(*) n from collectes where connexion_id = %s and erreur is not null "
                                      "and fin > now() - interval '24 hours'", (cx["id"],)).fetchone()["n"]
        cx["clients"] = c.execute("select distinct h.id, h.nom from hotels h where h.id in (select hotel_id from postes "
                                  "where connexion_id = %s and valable_au is null union select hotel_id from numeros "
                                  "where connexion_id = %s) or h.id = %s order by h.nom",
                                  (cx["id"], cx["id"], cx["hotel_id"])).fetchall()
        if not cx["connecte_le"]:
            cx["etat"] = ("Connexion inachevée", "att")
        elif cx["derniere"] and cx["derniere"]["erreur"]:
            cx["etat"] = ("En erreur", "ko")
        elif not cx["derniere"]:
            cx["etat"] = ("Pas encore synchronisé", "att")
        else:
            cx["etat"] = ("Connecté", "ok")
    return cxs


def interets(c):
    rows = c.execute("select i.systeme, i.demande_le, h.id hotel_id, h.nom organisation, u.email from interets_integration i "
                     "join hotels h on h.id = i.hotel_id left join utilisateurs u on u.id = i.demande_par "
                     "order by i.demande_le desc").fetchall()
    par = {}
    for r in rows:
        par.setdefault(r["systeme"], []).append(r)
    return par


def journal(c, limite=200):
    actions = c.execute("select le, par_email, action, cible, cible_id, cible_nom, details from journal_admin "
                        "order by le desc limit %s", (limite,)).fetchall()
    suppr = c.execute("select le, organisation, simulation, details, fin_abonnement, hotel_id from suppressions_donnees "
                      "order by le desc limit %s", (limite,)).fetchall()
    lignes = [{"le": a["le"], "genre": "action", "qui": a["par_email"],
               "quoi": LIBELLES_ACTIONS.get(a["action"], a["action"]), "cible": a["cible_nom"] or a["cible_id"],
               "lien": f"/admin/organisations/{a['cible_id']}" if a["cible"] == "organisation" else None,
               "details": a["details"]} for a in actions]
    lignes += [{"le": s["le"], "genre": "suppression", "qui": "Automatique",
                "quoi": "Simulation de suppression" if s["simulation"] else "Données supprimées (90 jours)",
                "cible": s["organisation"], "lien": None,
                "details": {"fin_abonnement": abonnement.date_fr(s["fin_abonnement"]), **{k: v for k, v in (s["details"] or {}).items() if v}}}
               for s in suppr]
    return sorted(lignes, key=lambda x: x["le"], reverse=True)[:limite]


def tableau(c):
    orgs = organisations(c)
    compte = lambda f: sum(1 for o in orgs if f(o))
    payants = [o for o in orgs if o["statut"] == "actif"]
    return {
        "organisations": len(orgs),
        "prestataires": c.execute("select count(*) n from prestataires").fetchone()["n"],
        "essais": compte(lambda o: o["statut"] == "essai"),
        "payants": len(payants),
        "termines": compte(lambda o: o["statut"] == "termine"),
        "suspendus": compte(lambda o: o["statut"] == "suspendu"),
        "impayes": 0,      # le paiement n'est pas encore branché : aucun impayé possible pour l'instant
        "revenu_mensuel": sum((abonnement.FORMULES.get(o["formule"]) or {}).get("prix", 0) for o in payants),
        "cout_ia": cout_ia(c),
        "standards_erreur": compte(lambda o: o["standard"]["classe"] == "ko"),
        "inscrits_7j": c.execute("select count(*) n from utilisateurs where cree_le > now() - interval '7 days'").fetchone()["n"],
        "support_ouvert": c.execute("select count(*) n from demandes_support where statut <> 'resolue'").fetchone()["n"],
        "non_verifies": c.execute("select id, email, nom, cree_le from utilisateurs where email_verifie_le is null "
                                  "order by cree_le desc limit 20").fetchall(),
        "essais_bientot": [o for o in orgs if o["statut"] == "essai" and o["etat"]["jours"] <= 3],
        "dernieres": orgs[:6],
    }


def prolonger_essai(c, h, jours):
    """Prolonge un essai en cours, ou rouvre un essai terminé, de N jours à partir d'aujourd'hui au plus tôt."""
    c.execute("update hotels set essai_fin = greatest(coalesce(essai_fin, now()), now()) + make_interval(days => %s), "
              "rappel_j30_le = null, rappel_j7_le = null where id = %s returning essai_fin", (jours, h["id"]))
    return c.execute("select essai_fin from hotels where id = %s", (h["id"],)).fetchone()["essai_fin"]


def activer_formule(c, h, formule):
    c.execute("update hotels set abonnement = 'actif', formule = %s, abonne_le = coalesce(abonne_le, now()), "
              "termine_le = null, rappel_j30_le = null, rappel_j7_le = null where id = %s", (formule, h["id"]))
