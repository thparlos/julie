"""Suivi des demandes : ouverture, rapprochement, actions, état recalculé et décisions figées.

Spécification « Demandes à suivre » (décembre 2026). Trois idées :
- l'unité suivie est la demande (un besoin), pas le numéro ;
- les faits sont des événements datés, jamais modifiés ; l'état est recalculé par des règles versionnées ;
- chaque changement d'état laisse une décision qui fige les critères testés, leur valeur et leur provenance,
  pour expliquer la fiche, la juger plus tard et rejouer une nouvelle version de règle.

`evaluer` est une fonction pure (aucun accès à la base) : elle reçoit la demande, ses actions et ses événements, et
dit l'état, la règle appliquée et les critères. Le reste lit et écrit la base. Pas de score, pas de poids : chaque
critère a un rôle (déclencheur, condition nécessaire, motif de blocage, contexte). Le numéro n'est jamais transmis
au modèle ; ici on ne manipule que des empreintes et des références d'appels.
"""
import logging
from datetime import date, datetime, time, timedelta

from psycopg.types.json import Jsonb

import db
import horaires
import ia

log = logging.getLogger("julie.suivi")

MOTEUR = "suivi-4"
OUVRANTES = {"nouvelle_reservation", "modification", "annulation", "devis"}
PRESTATIONS_PRECISES = {"seminaire", "evenement", "groupe"}
REFUS = {"refusee_par_hotel", "declinee_par_client"}
CLOSES = {"close_reservee", "close_sans_suite"}
JOURS_CANDIDATS = 30          # rapprochement : demandes ouvertes, ou closes depuis moins de 30 jours
JOURS_SANS_NOUVELLES = 30     # R7
ATTENTE_SYNTHESE = timedelta(hours=6)   # R5 : délai laissé à la synthèse d'un rappel décroché avant de demander l'issue
JOURS_ARRIVEE_PROCHE = 2      # priorité haute : arrivée dans 2 jours ou moins

# Règles : identifiant -> (version, état produit, phrase affichée). Les phrases de R1 à R7 et C1, C2 sont celles de
# la spécification ; C0, R8, R9 et A1 couvrent des cas que la spécification décrit sans leur donner de nom.
REGLES = {
    "C0": (1, None, "Ouvrir la demande déjà close lorsque l'appel d'origine conclut lui-même la réservation ou le refus."),
    "C1": (1, None, "Fermer la demande lorsqu'un appel ultérieur, lié de façon certaine, confirme ou refuse la demande."),
    "C2": (1, None, "Fermer la demande selon la réponse de l'équipe."),
    "R1": (1, "a_traiter", "Proposer un rappel lorsqu'une demande de réservation explicite est interrompue, que le client "
                           "est joignable et qu'aucune résolution liée à cette demande n'est connue."),
    "R2": (1, "a_traiter", "Proposer un rappel lorsque l'hôtel a promis de rappeler, que le client est joignable et "
                           "qu'aucun échange ultérieur lié à cette demande n'est connu."),
    "R3": (2, "a_verifier", "Demander une vérification lorsqu'une action promise par e-mail ou un autre canal a dépassé "
                            "son échéance, car CallPlot ne voit pas ce canal, sauf si l'équipe a confirmé qu'elle reste "
                            "à faire."),
    "R4": (1, "a_verifier", "Demander à l'équipe à quelle demande se rattache un appel qui peut concerner plusieurs "
                            "demandes ouvertes."),
    "R5": (1, "a_verifier", "Demander l'issue lorsqu'un rappel a abouti à un échange dont le contenu n'est pas disponible."),
    "R6": (1, "a_verifier", "Demander de retrouver l'appel dans le standard lorsque le rappel serait justifié mais que "
                            "le numéro n'est pas conservé."),
    "R7": (1, "a_verifier", "Demander une vérification lorsqu'une demande ouverte n'a aucune nouvelle depuis 30 jours."),
    "R8": (1, "a_traiter", "Proposer de faire l'action promise par l'hôtel (devis, information, disponibilités) tant que "
                           "son échéance n'est pas dépassée."),
    "R9": (1, "a_verifier", "Demander l'issue d'une demande lorsque l'appel ne dit ni ce qui a été conclu ni ce qu'il "
                            "reste à faire."),
    "R10": (1, "a_traiter", "Proposer un rappel lorsque le client a rappelé l'hôtel sans obtenir de réponse depuis le "
                            "dernier échange, et que plus rien n'était attendu de l'hôtel."),
    "R11": (1, "a_traiter", "Proposer un rappel dès l'ouverture lorsqu'une demande de réservation (hébergement, "
                            "séminaire, groupe, événement) a été faite quand le service concerné était fermé, que le "
                            "client est joignable et qu'aucun échange n'a eu lieu depuis."),
    "A1": (1, "en_attente_client", "Ne rien proposer lorsque seul le client (ou un tiers) doit encore agir, ou que "
                                   "l'hôtel a fait ce qu'il avait promis."),
}

JOURS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
OBJETS_TEXTE = {"nouvelle_reservation": "Réservation", "modification": "Modification", "annulation": "Annulation",
                "devis": "Devis", "information": "Information", "reclamation": "Réclamation", "indetermine": "Demande"}
PRESTATIONS_TEXTE = {"hebergement": "hébergement", "seminaire": "séminaire", "groupe": "groupe", "evenement": "événement",
                     "restaurant": "restaurant", "spa": "spa", "autre": "autre"}
QUOI_TEXTE = {"rappeler": "le rappel", "envoyer_devis": "le devis", "envoyer_information": "l'information",
              "verifier_disponibilite": "la vérification des disponibilités", "transmettre": "la transmission",
              "autre": "l'action"}
QUOI_COURT = {"rappeler": "rappel", "envoyer_devis": "devis", "envoyer_information": "information",
              "verifier_disponibilite": "disponibilités", "transmettre": "transmission", "autre": "action"}
PRIORITES = {"haute": "Priorité haute", "suivre": "À suivre de près", "courant": "Suivi courant"}
CANAL_TEXTE = {"email": "par e-mail", "sms": "par SMS", "telephone": "par téléphone", "inconnu": ""}
LIMITE_SUITE = "Recherche limitée aux appels importés. Une réservation en ligne reste possible."


# ------------------------------------------------------------------ textes
def heure(dt) -> str:
    return f"{dt.hour} h" if dt.minute == 0 else f"{dt.hour} h {dt.minute:02d}"


def quand(dt) -> str:
    return f"{JOURS[dt.weekday()]} {dt.day} {MOIS[dt.month - 1]} {heure(dt)}"


def jour(d) -> str:
    return f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]}"


def resume_demande(d) -> str:
    """« Devis séminaire, 40 personnes, 12 mars » : ce que le client a demandé, d'après l'extraction."""
    morceaux = [OBJETS_TEXTE.get(d.get("objet"), "Demande") + (f" {PRESTATIONS_TEXTE.get(d['prestation'], d['prestation'])}" if d.get("prestation") else "")]
    if d.get("chambres"):
        morceaux.append(f"{d['chambres']} chambre{'s' if d['chambres'] > 1 else ''}")
    if d.get("participants"):
        morceaux.append(f"{d['participants']} personnes")
    if d.get("date_arrivee"):
        a = d["date_arrivee"]
        dep = d.get("date_depart")
        morceaux.append(f"du {a.day} au {dep.day} {MOIS[dep.month - 1]}" if dep and dep.month == a.month
                        else f"{a.day} {MOIS[a.month - 1]}")
    if d.get("nuits") and not d.get("date_depart"):
        morceaux.append(f"{d['nuits']} nuit{'s' if d['nuits'] > 1 else ''}")
    return ", ".join(morceaux)


# ------------------------------------------------------------------ évaluation pure
def _tri(e):
    return (e["survenu_le"], e.get("id") or 0)


def _critere(critere, valeur, provenance, role, rempli, limite=None):
    return {"critere": critere, "valeur": valeur, "provenance": provenance, "limite": limite, "role": role,
            "rempli": rempli}


def liens(evenements) -> dict:
    """État de chaque lien appel -> demande d'après les événements (le dernier l'emporte) : appel_id -> (certitude, événement)."""
    etat = {}
    for e in sorted(evenements, key=_tri):
        if e["type"] == "lien_ajoute":
            etat[e["appel_id"]] = ((e.get("detail") or {}).get("certitude", "certain"), e)
        elif e["type"] == "lien_refuse":
            etat[e["appel_id"]] = ("refuse", e)
    return etat


def actions_faites(actions, evenements) -> dict:
    """action_id -> événement qui l'a rendue faite (ou None si elle est encore ouverte).
    Faite : déclarée faite par l'équipe, rappel décroché (contact_sortant), ou remplacée par un échange ultérieur
    rattaché de façon certaine (le nouvel appel apporte ses propres actions)."""
    evs = sorted(evenements, key=_tri)
    res = {}
    for a in actions:
        fait = None
        for e in evs:
            if e.get("action_id") == a["id"] and e["type"] == "action_declaree_faite":
                fait = fait or e
            elif e.get("action_id") == a["id"] and e["type"] == "contact_sortant" and a["quoi"] == "rappeler":
                fait = fait or e
            elif e["type"] == "synthese_ajoutee" and e["survenu_le"] > a["cree_le"] and e.get("appel_id") != a.get("appel_id"):
                fait = fait or e
        res[a["id"]] = fait
    return res


def relances(evenements, L=None) -> list:
    """Appels du client vers l'hôtel qui ne sont pas rattachés à la demande par leur contenu."""
    L = liens(evenements) if L is None else L
    return [e for e in sorted(evenements, key=_tri) if e["type"] == "relance_client" and e.get("appel_id") not in L]


def dernier_echange(evenements):
    """Le dernier échange connu sur la demande : l'appel d'origine, un appel lié par son contenu, un rappel décroché."""
    return max((e["survenu_le"] for e in evenements
                if e["type"] in ("ouverte", "synthese_ajoutee", "contact_sortant", "contact_entrant")), default=None)


def limite(a) -> datetime | None:
    """Heure limite d'une action : son heure si elle est dite, sinon la fin du jour."""
    if not a.get("echeance"):
        return None
    return datetime.combine(a["echeance"], a.get("echeance_heure") or time(23, 59))


def arrivee_txt(d, aujourd_hui: date) -> tuple[str | None, bool]:
    """« arrivée demain » et si elle est proche (2 jours ou moins)."""
    a = d.get("date_arrivee")
    if not a:
        return None, False
    n = (a - aujourd_hui).days
    if 0 <= n <= JOURS_ARRIVEE_PROCHE:
        return "arrivée " + ("aujourd'hui", "demain", "après-demain")[n], True
    return f"arrivée le {a.day} {MOIS[a.month - 1]}", False


def taille_txt(d) -> str | None:
    if d.get("chambres"):
        return f"{d['chambres']} chambre{'s' if d['chambres'] > 1 else ''}"
    if d.get("participants"):
        return f"{d['participants']} personne{'s' if d['participants'] > 1 else ''}"
    return None


VENTES = {"hebergement", "seminaire", "groupe", "evenement"}
TYPES_VENTE = {"vente": "Vente d'hébergement", "annexe": "Vente annexe", "service": "Suivi de service"}


def type_vente(d: dict) -> str:
    """vente : une réservation d'hébergement (ou un séminaire, un groupe, un événement) encore à concrétiser ;
    annexe : spa, restaurant… souvent pour un client déjà réservé ; service : rien à vendre. D'après « a_vendre »
    quand l'extraction le donne, sinon déduit de l'objet et de la prestation (extractions plus anciennes)."""
    av = d.get("a_vendre")
    if av:
        return "vente" if av in VENTES else "service" if av == "rien" else "annexe"
    if d.get("sejour_reserve") == "oui":
        return "annexe" if d.get("prestation") in ("spa", "restaurant") else "service"
    if d.get("prestation") in ("spa", "restaurant"):
        return "annexe"
    if d.get("objet") in ("reclamation", "annulation", "modification"):
        return "service"
    if d.get("objet") in ("nouvelle_reservation", "devis") or d.get("prestation") in VENTES:
        return "vente"
    return "service"


def hors_horaires(d: dict, evenements: list) -> datetime | None:
    """La demande a été faite quand son service était fermé (horaires réglés par l'équipe), et aucun échange n'a eu
    lieu depuis : renvoie la réouverture qui suit la demande. Sinon None."""
    h, debut = d.get("horaires"), d.get("ouverte_le")
    if not h or not debut or horaires.ouvert(h, debut) is not False:
        return None
    dern = dernier_echange(sorted(evenements, key=_tri))
    if dern is not None and dern > debut:
        return None
    return horaires.prochaine_ouverture(h, debut)


def priorite(d: dict, r: dict, actions: list, evenements: list, maintenant: datetime) -> dict:
    """Priorité opérationnelle, jamais une probabilité de vente.
    Haute : l'hôtel a la main (R1, R2, R8, R10), le besoin est précis (dates ou taille) et un fait justifie d'agir
    maintenant (échéance dépassée, arrivée dans 2 jours ou moins, le client a rappelé depuis le dernier échange).
    À suivre de près : toute autre fiche à traiter ou à vérifier. Suivi courant : le client a la main, ou c'est clos.
    Une échéance promise par l'hôtel et pas encore passée fixe le moment d'agir : l'arrivée proche ne compte alors
    pas comme urgence. Une promesse hors téléphone n'est jamais haute seule (R3) : elle le devient quand l'équipe confirme qu'elle
    reste à faire, ce qui la fait passer en R8."""
    evs = sorted([e for e in evenements if e["survenu_le"] <= maintenant], key=_tri)
    acts = [a for a in actions if a["cree_le"] <= maintenant]
    faites = actions_faites(acts, evs)
    hotel = [a for a in acts if a["qui"] == "hotel" and not faites.get(a["id"])]
    taille = taille_txt(d)
    arrivee, proche = arrivee_txt(d, maintenant.date())
    faits = []
    if taille:
        faits.append({"fait": taille, "provenance": "extraction", "role": "contexte"})
    if arrivee:
        faits.append({"fait": arrivee, "provenance": "extraction", "role": "urgence" if proche else "contexte"})
    promesse = None
    for a in hotel:
        lim = limite(a)
        mot = QUOI_COURT.get(a["quoi"], "action")
        if lim and maintenant > lim:
            faits.append({"fait": f"{mot} promis en retard", "provenance": "extraction", "role": "urgence"})
        elif lim and promesse is None:
            promesse = f"{mot[0].upper() + mot[1:]} promis " + (
                f"avant {heure(lim)}" if a.get("echeance_heure") and lim.date() == maintenant.date()
                else f"pour le {jour(lim.date())}")
    if promesse and not any(f["fait"].endswith("promis en retard") for f in faits):
        # L'hôtel s'est engagé sur une heure qui n'est pas passée : c'est elle qui fixe le moment d'agir.
        for f in faits:
            if f["fait"] == arrivee:
                f["role"] = "contexte"
    dern = dernier_echange(evs)
    if any(dern is None or e["survenu_le"] > dern for e in relances(evs)):
        faits.append({"fait": "le client a rappelé", "provenance": "yeastar", "role": "urgence"})
    ferme = hors_horaires(d, evs)
    if ferme:
        # Demande faite quand le service était fermé : le client n'a pas pu conclure, c'est à l'hôtel de reprendre
        # contact. Le moment d'agir est la réouverture : avant, c'est un contexte ; dès qu'il ouvre, une urgence.
        if maintenant >= ferme:
            faits.append({"fait": f"demandé quand {d['service']} était fermé", "provenance": "horaires",
                          "role": "urgence"})
        elif promesse is None:
            promesse = f"À rappeler dès l'ouverture, {quand(ferme)}"
            faits.append({"fait": f"demandé quand {d['service']} était fermé", "provenance": "horaires",
                          "role": "contexte"})
    urgences = [f["fait"] for f in faits if f["role"] == "urgence"]
    tv = type_vente(d)
    if r["etat"] in ("a_traiter", "a_verifier") and tv != "vente":
        # Ventes annexes et suivi de service : jamais devant une réservation d'hébergement à concrétiser.
        motif = promesse or ACTION_SUGGEREE.get(r["regle"]) or "À vérifier"
        libelle = " · ".join(x for x in [TYPES_VENTE[tv], arrivee, motif] if x)
        return {"priorite": "courant", "priorite_libelle": libelle, "priorite_faits": faits}
    if r["etat"] in ("a_traiter", "a_verifier"):
        haute = r["etat"] == "a_traiter" and r["regle"] in ("R1", "R2", "R8", "R10", "R11") \
            and (d.get("date_arrivee") or d.get("chambres") or d.get("participants")) and urgences
        niveau = "haute" if haute else "suivre"
        motif = None if haute else (promesse or ACTION_SUGGEREE.get(r["regle"]) or "À vérifier")
        libelle = " · ".join(x for x in [taille, arrivee, *[u for u in urgences if u != arrivee], motif] if x)
    else:
        niveau = "courant"
        libelle = {"en_attente_client": "La prochaine étape revient au client", "close_reservee": "Réservation confirmée",
                   "close_sans_suite": "Demande close"}[r["etat"]]
    return {"priorite": niveau, "priorite_libelle": libelle[0].upper() + libelle[1:], "priorite_faits": faits}


def attribution(evenements, confirmation) -> str:
    """« confirmée après rappel » seulement si un contact sortant de l'hôtel, lié à la demande, précède la confirmation."""
    return "confirmee_apres_rappel" if any(
        e["type"] == "contact_sortant" and _tri(e) < _tri(confirmation) for e in evenements) else "resolue_sans_rappel"


def evaluer(d: dict, actions: list, evenements: list, maintenant: datetime, joignable: bool) -> dict:
    """État et priorité d'une demande à un instant, d'après ce qui est connu à cet instant."""
    r = _evaluer(d, actions, evenements, maintenant, joignable)
    r.update(priorite(d, r, actions, evenements, maintenant))
    return r


def _evaluer(d: dict, actions: list, evenements: list, maintenant: datetime, joignable: bool) -> dict:
    """État d'une demande à un instant, d'après ce qui est connu à cet instant. Ordre : correction de l'équipe,
    clôtures, vérifications, rappels, attente du client. Renvoie état, règle, version, phrase, question, critères."""
    evs = sorted([e for e in evenements if e["survenu_le"] <= maintenant], key=_tri)
    acts = [a for a in actions if a["cree_le"] <= maintenant]
    L = liens(evs)
    certains = {appel for appel, (c, _) in L.items() if c == "certain"}
    a_faire = {e.get("action_id") for e in evs if e["type"] == "action_a_faire_confirmee"}
    demande_c = _critere("Demande du client", resume_demande(d), "extraction", "condition nécessaire", True,
                         "Reformulation de la conversation.")

    def resultat(regle, criteres, question=None, etat=None, attrib=None):
        version, etat_regle, phrase = REGLES[regle]
        return {"etat": etat or etat_regle, "regle": regle, "version": version, "phrase": phrase,
                "question": question, "criteres": [demande_c] + criteres, "attribution": attrib,
                "evenements": [{"id": e.get("id"), "type": e["type"], "appel_id": e.get("appel_id"),
                                "le": e["survenu_le"].isoformat(timespec="minutes")} for e in evs]}

    # 1. Une correction de l'équipe l'emporte toujours.
    corrections = [e for e in evs if e["type"] == "correction_equipe"]
    if corrections:
        issue = (corrections[-1].get("detail") or {}).get("issue")
        if issue in ("reservee", "perdue", "sans_objet", "pas_une_demande"):
            return resultat("C2", [_critere("Réponse de l'équipe", issue, "equipe", "motif de blocage", True)],
                            etat="close_reservee" if issue == "reservee" else "close_sans_suite")

    # 2 et 3. Résolution observée dans un appel lié de façon certaine.
    resolutions = [e for e in evs if e["type"] in ("confirmation_observee", "refus_observe") and e.get("appel_id") in certains]
    if resolutions:
        r = resolutions[-1]
        lien = L[r["appel_id"]][1]
        reservee = r["type"] == "confirmation_observee"
        origine = r.get("appel_id") == d.get("appel_origine_id")
        crit = [_critere("Résolution", ("Réservation confirmée" if reservee else "Demande refusée ou abandonnée")
                         + f" lors de l'appel du {quand(r['survenu_le'])}", "extraction", "motif de blocage", True,
                         "Reformulation de la conversation.")]
        if not origine:
            crit.append(_critere("Rapprochement", ", ".join((lien.get("detail") or {}).get("indices") or [])
                                 or "confirmé par l'équipe", (lien.get("detail") or {}).get("source", "regle"),
                                 "condition nécessaire", True))
        attrib = None
        if reservee and not origine:
            attrib = attribution(evs, r)
            sortants = [e for e in evs if e["type"] in ("tentative_sortante", "contact_sortant") and _tri(e) < _tri(r)]
            crit.append(_critere("Rappel de l'hôtel avant la confirmation",
                                 f"{len(sortants)} appel(s) sortant(s), dont "
                                 f"{sum(e['type'] == 'contact_sortant' for e in sortants)} décroché(s)",
                                 "yeastar", "contexte", attrib == "confirmee_apres_rappel"))
        return resultat("C0" if origine else "C1", crit, etat="close_reservee" if reservee else "close_sans_suite",
                        attrib=attrib)

    faites = actions_faites(acts, evs)
    ouvertes = [a for a in acts if not faites.get(a["id"])]
    ouverture = next((e for e in evs if e["type"] == "ouverture" or e["type"] == "ouverte"), None)
    parcours = (ouverture.get("detail") or {}) if ouverture else {}
    suite_c = _critere("Suite connue", "Aucune résolution rattachée à " + heure(maintenant), "yeastar",
                       "motif de blocage", True, LIMITE_SUITE)

    # 4. Vérifications.
    proposes = [(appel, e) for appel, (c, e) in L.items() if c == "propose"]
    if proposes:
        appel, e = proposes[-1]
        return resultat("R4", [_critere("Rapprochement", (e.get("detail") or {}).get("raison")
                                        or "plusieurs demandes possibles, aucun indice distinctif", "regle",
                                        "motif de blocage", True)],
                        question=f"L'appel du {quand(e['survenu_le'])} concerne-t-il cette demande ?")
    for a in ouvertes:
        if a["qui"] == "hotel" and a["canal"] in ("email", "sms") and a.get("echeance") and a["echeance"] < maintenant.date() \
                and a["id"] not in a_faire:
            q = QUOI_TEXTE.get(a["quoi"], "l'action")
            return resultat("R3", [_critere("Action promise hors téléphone",
                                            f"{q[0].upper() + q[1:]} {CANAL_TEXTE[a['canal']]} pour le {jour(a['echeance'])}",
                                            "extraction", "déclencheur", True),
                                   _critere("Canal visible par CallPlot", "Non", "callplot", "contexte", False,
                                            "CallPlot ne voit pas les e-mails ni les SMS.")],
                            question=f"{q[0].upper() + q[1:]} promis {CANAL_TEXTE[a['canal']]} pour le "
                                     f"{jour(a['echeance'])} a-t-il été fait ?")
    for e in reversed(evs):
        if e["type"] == "contact_sortant" and e.get("action_id") and maintenant - e["survenu_le"] >= ATTENTE_SYNTHESE \
                and not any(s["type"] == "synthese_ajoutee" and _tri(s) > _tri(e) for s in evs):
            return resultat("R5", [_critere("Rappel décroché", quand(e["survenu_le"]), "yeastar", "déclencheur", True),
                                   _critere("Contenu de l'échange", "Inconnu", "inconnu", "motif de blocage", True,
                                            "Pas d'enregistrement ou pas de synthèse rattachée.")],
                            question=f"Quelle a été l'issue du rappel du {quand(e['survenu_le'])} ?")
    derniere = max((e["survenu_le"] for e in evs), default=None)
    if derniere and maintenant - derniere >= timedelta(days=JOURS_SANS_NOUVELLES):
        return resultat("R7", [_critere("Dernière nouvelle", quand(derniere), "yeastar", "déclencheur", True)],
                        question=f"Sans nouvelles depuis le {jour(derniere)} : où en est cette demande ?")

    # 5. Ce que l'hôtel doit faire.
    hotel = [a for a in ouvertes if a["qui"] == "hotel"]
    rappels = [a for a in hotel if a["quoi"] == "rappeler" and a["canal"] in ("telephone", "inconnu")]
    tentatives = [e for e in evs if e["type"] == "tentative_sortante"]
    tent_c = _critere("Tentatives", f"{len(tentatives)} tentative(s)"
                      + (f", la dernière {quand(tentatives[-1]['survenu_le'])}" if tentatives else ""),
                      "yeastar", "contexte", True)
    valeur_c = _critere("Valeur de la demande", f"{d['montant_annonce']} € annoncés" if d.get("montant_annonce") else "Inconnue",
                        "extraction" if d.get("montant_annonce") else "inconnu", "contexte", True)
    if rappels:
        a = rappels[0]
        joint_c = _critere("Possibilité de rappeler", "Numéro disponible pour l'équipe autorisée" if joignable
                           else "Numéro non conservé", "callplot", "condition nécessaire", joignable)
        if a["source"] == "regle":
            declencheur = _critere("Parcours", parcours.get("parcours") or "Appel interrompu", "yeastar", "déclencheur",
                                   True, "Observé dans le journal Yeastar.")
            regle = "R1"
        else:
            declencheur = _critere("Rappel promis par l'hôtel", a.get("echeance_texte")
                                   or (jour(a["echeance"]) if a.get("echeance") else "sans échéance"),
                                   "extraction", "déclencheur", True, "Reformulation de la conversation.")
            regle = "R2"
        crit = [declencheur, suite_c, joint_c, tent_c, valeur_c]
        if not joignable:
            return resultat("R6", crit, question="Retrouvez l'appel du "
                            + (quand(datetime.fromisoformat(parcours["appel_le"])) if parcours.get("appel_le") else "client")
                            + " dans votre standard pour rappeler le client.")
        return resultat(regle, crit)
    if hotel:
        a = hotel[0]
        q = QUOI_TEXTE.get(a["quoi"], "l'action")
        return resultat("R8", [_critere("Action promise par l'hôtel", f"{q[0].upper() + q[1:]} {CANAL_TEXTE[a['canal']]}"
                                        + (f" pour le {jour(a['echeance'])}" if a.get("echeance") else ""),
                                        "extraction", "déclencheur", True), suite_c, valeur_c])

    # 6. Le client a rappelé sans réponse depuis le dernier échange : la main revient à l'hôtel.
    manques = [e for e in relances(evs, L) if not (e.get("detail") or {}).get("decroche")
               and (dernier_echange(evs) is None or e["survenu_le"] > dernier_echange(evs))]
    if manques:
        m = manques[-1]
        crit = [_critere("Appel du client sans réponse", quand(m["survenu_le"])
                         + (f" ({len(manques)} appels)" if len(manques) > 1 else ""), "yeastar", "déclencheur", True,
                         "Appel non rattaché par son contenu : le motif reste inconnu."),
                _critere("Possibilité de rappeler", "Numéro disponible pour l'équipe autorisée" if joignable
                         else "Numéro non conservé", "callplot", "condition nécessaire", joignable)]
        if not joignable:
            return resultat("R6", crit, question=f"Retrouvez l'appel du {quand(m['survenu_le'])} dans votre standard "
                                                 "pour rappeler le client.")
        return resultat("R10", crit)

    # 7. Demande de réservation faite service fermé (« rappelez demain ») : le client n'a pas pu conclure, même s'il
    # a dit qu'il rappellerait. L'hôtel reprend la main à l'ouverture.
    ferme = hors_horaires(d, evs)
    if ferme and type_vente(d) == "vente" and joignable:
        return resultat("R11", [_critere("Demande faite service fermé",
                                         f"{d['service']} fermé le {quand(d['ouverte_le'])}", "horaires", "déclencheur",
                                         True, "D'après les horaires réglés pour ce service."),
                                _critere("Réouverture", quand(ferme), "horaires", "contexte", True), suite_c, valeur_c])

    # 8 et 9. Plus rien à faire pour l'hôtel.
    if ouvertes or acts or d.get("conclusion_origine") not in (None, "issue_inconnue"):
        return resultat("A1", [_critere("Prochaine étape", "Attendue du client" if ouvertes else "Faite par l'hôtel",
                                        "extraction", "motif de blocage", True)])
    return resultat("R9", [_critere("Issue de l'appel", "Inconnue", "inconnu", "déclencheur", True)],
                    question="Quelle a été l'issue de cette demande ?")


# ------------------------------------------------------------------ base : lecture
def maintenant_local(c, hotel_id) -> datetime:
    return c.execute("select (now() at time zone fuseau)::timestamp t from hotels where id = %s", (hotel_id,)).fetchone()["t"]


def charger(c, demande_id, jusqu_a: datetime | None = None):
    d = c.execute("select * from demandes where id = %s", (demande_id,)).fetchone()
    if d is not None:
        d = dict(d)
        h = c.execute("select horaires from services where hotel_id = %s and nom = %s",
                      (d["hotel_id"], d.get("service"))).fetchone() if d.get("service") else None
        d["horaires"] = h["horaires"] if h else None
    actions = c.execute("select * from actions where demande_id = %s order by id", (demande_id,)).fetchall()
    evs = c.execute("select * from evenements_suivi where demande_id = %s order by survenu_le, id", (demande_id,)).fetchall()
    if jusqu_a is not None:
        actions = [a for a in actions if a["cree_le"] <= jusqu_a]
        evs = [e for e in evs if e["survenu_le"] <= jusqu_a]
    return d, actions, evs


def joignable(c, demande_id) -> bool:
    """Un numéro de rappel encore lisible, sur un appel lié de façon certaine, et l'organisation garde les numéros."""
    return c.execute("""select exists (select 1 from numeros_rappel n join demande_appels da on da.appel_id = n.appel_id
                                         join hotels h on h.id = n.hotel_id
                         where da.demande_id = %s and da.certitude = 'certain' and n.expire_le > now()
                           and h.numeros_mode <> 'aucun') ok""", (demande_id,)).fetchone()["ok"]


def derniere_decision(c, demande_id):
    return c.execute("select * from decisions where demande_id = %s order by id desc limit 1", (demande_id,)).fetchone()


# ------------------------------------------------------------------ base : écriture
def evenement(c, demande_id, type_, survenu_le, source, appel_id=None, action_id=None, detail=None,
              utilisateur_id=None, unique=True):
    """Ajoute un fait daté. Les faits automatiques ont une clé : un réimport ou un second passage ne crée rien."""
    cle = f"{source}|{type_}|{appel_id}|{demande_id}|{action_id}" if unique else None
    r = c.execute("""insert into evenements_suivi (demande_id, action_id, type, survenu_le, source, appel_id, utilisateur_id,
                                                   detail, cle)
                     values (%s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict (cle) do nothing returning id""",
                  (demande_id, action_id, type_, survenu_le, source, appel_id, utilisateur_id, Jsonb(detail or {}), cle)
                  ).fetchone()
    return r["id"] if r else None


def _ajouter_actions(c, demande_id, de_actions, appel_id, quand_):
    for x in de_actions:
        precision = "heure" if x.get("echeance_heure") else "jour" if x.get("echeance") else "aucune"
        c.execute("""insert into actions (demande_id, qui, quoi, canal, echeance, echeance_heure, precision, echeance_texte,
                                          appel_id, source, cree_le)
                     values (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'extraction', %s)""",
                  (demande_id, x.get("qui") or "inconnu", x["quoi"], x.get("canal") or "inconnu", x.get("echeance"),
                   x.get("echeance_heure"), precision, x.get("echeance_texte"), appel_id, quand_))


def parcours(c, appel) -> dict:
    """Le parcours téléphonique de l'appel d'origine : interrompu si quelqu'un a décroché, puis que la dernière étape
    est restée sans réponse (transfert non décroché, attente) et que l'appel s'est terminé là."""
    etapes = c.execute("""select e.numero, e.decroche_humain, e.sonnerie_s, coalesce(s.nom, e.vers) vers
                            from etapes e left join services s on s.id = e.service_id
                           where e.appel_id = %s order by e.numero""", (appel["id"],)).fetchall()
    interrompu = appel.get("type") == "Inbound" and len(etapes) > 1 and any(e["decroche_humain"] for e in etapes) \
        and not etapes[-1]["decroche_humain"]
    texte = None
    if interrompu:
        premier = next(e for e in etapes if e["decroche_humain"])
        dernier = etapes[-1]
        texte = (f"{premier['vers'] or 'Un poste'} décroche, puis transfert vers {dernier['vers'] or 'un autre poste'} "
                 f"sans réponse" + (f" ({dernier['sonnerie_s']} s)" if dernier["sonnerie_s"] else "")
                 + ", puis fin de l'appel sans reprise")
    return {"interrompu": interrompu, "parcours": texte, "appel_le": appel["debut"].isoformat(timespec="minutes")}


def rapprocher(d, de) -> tuple[str, list, list]:
    """Indice positif obligatoire : même référence, ou mêmes dates avec la même taille ou la même prestation précise.
    Un champ contradictoire empêche toute certitude. Le même numéro seul ne suffit jamais."""
    indices, contra = [], []
    if d.get("reference_empreinte") and de.get("reference_empreinte"):
        (indices if d["reference_empreinte"] == de["reference_empreinte"] else contra).append("référence")
    a1, a2 = d.get("date_arrivee"), de.get("date_arrivee")
    dates = False
    if a1 and a2:
        f1, f2 = d.get("date_depart") or a1, de.get("date_depart") or a2
        dates = a1 <= f2 and a2 <= f1
        (indices if dates else contra).append(f"dates ({a2.day} {MOIS[a2.month - 1]})")
    taille = False
    for champ, mot in (("chambres", "chambres"), ("participants", "personnes")):
        if d.get(champ) is not None and de.get(champ) is not None:
            if d[champ] == de[champ]:
                taille = True
                indices.append(f"{de[champ]} {mot}")
            else:
                contra.append(mot)
    prest = False
    if d.get("prestation") and de.get("prestation"):
        if d["prestation"] == de["prestation"]:
            prest = d["prestation"] in PRESTATIONS_PRECISES
            if prest:
                indices.append(f"même prestation ({PRESTATIONS_TEXTE.get(de['prestation'], de['prestation'])})")
        else:
            contra.append("prestation")
    certain = not contra and ("référence" in indices or (dates and (taille or prest)))
    return ("certain" if certain else "propose"), indices, contra


def _appliquer(c, demande_id, de, appel):
    """Effets d'un appel rattaché de façon certaine : échange ultérieur, résolution, nouvelles actions."""
    if appel["type"] == "Inbound":
        evenement(c, demande_id, "contact_entrant", appel["debut"], "yeastar", appel["id"])
    evenement(c, demande_id, "synthese_ajoutee", appel["debut"], "extraction", appel["id"], detail={"rang": de["rang"]})
    if de["conclusion"] == "commande_confirmee":
        evenement(c, demande_id, "confirmation_observee", appel["debut"], "extraction", appel["id"])
    elif de["conclusion"] in REFUS:
        evenement(c, demande_id, "refus_observe", appel["debut"], "extraction", appel["id"],
                  detail={"conclusion": de["conclusion"]})
    _ajouter_actions(c, demande_id, de["actions"], appel["id"], appel["debut"])


def _rattacher(c, demande_id, de, appel, certitude, indices, raison):
    role = "confirmation" if de["conclusion"] == "commande_confirmee" else "suite"
    c.execute("""insert into demande_appels (demande_id, appel_id, rang, etape, role, certitude, source, justification)
                 values (%s, %s, %s, %s, %s, %s, 'regle', %s) on conflict do nothing""",
              (demande_id, appel["id"], de["rang"], de["etape"], role, certitude, raison))
    evenement(c, demande_id, "lien_ajoute", appel["debut"], "systeme", appel["id"],
              detail={"certitude": certitude, "indices": indices, "raison": raison, "rang": de["rang"], "source": "regle"})
    if certitude == "certain":
        _appliquer(c, demande_id, de, appel)


def _creer(c, de, appel, contact):
    d = c.execute("""insert into demandes (hotel_id, contact_empreinte, objet, prestation, service, date_arrivee, date_depart,
                                           chambres, nuits, participants, montant_annonce, montant_unite,
                                           reference_empreinte, conclusion_origine, justification, appel_origine_id,
                                           rang_origine, schema_version, ouverte_le, sejour_reserve, a_vendre)
                     values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                     returning id""",
                  (appel["hotel_id"], contact, de["objet"], de["prestation"], de["service"], de["date_arrivee"],
                   de["date_depart"], de["chambres"], de["nuits"], de["participants"], de["montant_annonce"],
                   de["montant_unite"], de["reference_empreinte"], de["conclusion"], de["justification"], appel["id"],
                   de["rang"], de["schema_version"], appel["debut"], de.get("sejour_reserve"),
                   de.get("a_vendre"))).fetchone()["id"]
    c.execute("""insert into demande_appels (demande_id, appel_id, rang, etape, role, certitude, source)
                 values (%s, %s, %s, %s, 'origine', 'certain', 'extraction')""", (d, appel["id"], de["rang"], de["etape"]))
    p = parcours(c, appel)
    evenement(c, d, "ouverte", appel["debut"], "extraction", appel["id"], detail=p)
    evenement(c, d, "lien_ajoute", appel["debut"], "extraction", appel["id"],
              detail={"certitude": "certain", "indices": ["appel d'origine"], "source": "extraction", "rang": de["rang"]})
    if de["conclusion"] == "commande_confirmee":
        evenement(c, d, "confirmation_observee", appel["debut"], "extraction", appel["id"])
    elif de["conclusion"] in REFUS:
        evenement(c, d, "refus_observe", appel["debut"], "extraction", appel["id"], detail={"conclusion": de["conclusion"]})
    _ajouter_actions(c, d, de["actions"], appel["id"], appel["debut"])
    if de["conclusion"] == "issue_inconnue" and not de["actions"] and p["interrompu"]:
        c.execute("""insert into actions (demande_id, qui, quoi, canal, precision, appel_id, source, cree_le)
                     values (%s, 'hotel', 'rappeler', 'telephone', 'aucune', %s, 'regle', %s)""", (d, appel["id"], appel["debut"]))
    return d


def candidats(c, appel, contact) -> list:
    """Demandes du même hôtel et du même contact exploitable, ouvertes ou closes depuis moins de 30 jours,
    nées avant cet appel."""
    if not contact:
        return []
    return c.execute("""select d.*, v.etat from demandes d left join v_demandes_etat v on v.demande_id = d.id
                         where d.hotel_id = %s and d.contact_empreinte = %s and d.ouverte_le < %s
                           and (v.etat is null or v.etat not in ('close_reservee', 'close_sans_suite')
                                or v.decide_le >= %s)
                         order by d.ouverte_le""",
                     (appel["hotel_id"], contact, appel["debut"], appel["debut"] - timedelta(days=JOURS_CANDIDATS))).fetchall()


def integrer_appel(c, appel_id) -> list:
    """Passe l'extraction d'un appel dans le suivi : ouvre, rattache ou propose un rattachement. Une seule fois par appel."""
    if c.execute("select 1 from suivi_integrations where appel_id = %s", (appel_id,)).fetchone():
        return []
    appel = c.execute("select * from appels where id = %s", (appel_id,)).fetchone()
    if not appel or not c.execute("select 1 from extractions where appel_id = %s and schema_version = %s",
                                  (appel_id, ia.SCHEMA_DEMANDES)).fetchone():
        return []
    c.execute("insert into suivi_integrations (appel_id, schema_version) values (%s, %s)", (appel_id, ia.SCHEMA_DEMANDES))
    if appel.get("categorie") in ("chambres", "equipe", "partenaire"):
        return []                         # pas un client : jamais de fiche
    contact = appel["origine_empreinte"] if appel["type"] != "Internal" and not appel.get("renvoye") \
        and not appel.get("categorie") else None      # relais : de vrais clients, mais impossibles à relier
    des = c.execute("select * from demandes_extraites where appel_id = %s and schema_version = %s order by rang",
                    (appel_id, ia.SCHEMA_DEMANDES)).fetchall()
    cands = candidats(c, appel, contact)
    touchees, creees = [], []
    for de in des:
        de = dict(de)
        de["actions"] = c.execute("select * from actions_extraites where demande_extraite_id = %s order by id",
                                  (de["id"],)).fetchall()
        qualifie = de["objet"] in OUVRANTES or any(x["qui"] in ("hotel", None) for x in de["actions"])
        cible = None
        if de["lien_type"] == "suite_de" and de["lien_demande_id"]:
            ref = c.execute("select appel_id, rang from demandes_extraites where id = %s", (de["lien_demande_id"],)).fetchone()
            if ref:
                cible = next((d for d in cands if c.execute(
                    "select 1 from demande_appels where demande_id = %s and appel_id = %s and rang = %s "
                    "and certitude = 'certain'", (d["id"], ref["appel_id"], ref["rang"])).fetchone()), None)
        if cible:
            certitude, indices, contra = rapprocher(cible, de)
            raison = ("Indices : " + ", ".join(indices)) if certitude == "certain" else \
                (f"Champs différents : {', '.join(contra)}" if contra else "Aucun indice distinctif (ni dates, ni taille, ni référence)")
            _rattacher(c, cible["id"], de, appel, certitude, indices, raison)
            touchees.append(cible["id"])
            continue
        ouvertes = [d for d in cands if d["etat"] not in CLOSES]
        if de["lien_type"] in ("suite_de", "incertain") and ouvertes \
                and (qualifie or de["conclusion"] == "commande_confirmee" or de["conclusion"] in REFUS):
            for d in ouvertes:
                _rattacher(c, d["id"], de, appel, "propose", [],
                           f"Rapprochement incertain : {len(ouvertes)} demande(s) ouverte(s) pour ce contact")
                touchees.append(d["id"])
            continue
        if qualifie:
            meme = next((x for x in creees if _meme_sejour(x[1], de)), None)
            if meme:
                # Un même appel, un même séjour : une seule fiche, qui reçoit aussi les actions de ce besoin.
                _ajouter_actions(c, meme[0], de["actions"], appel["id"], appel["debut"])
                if type_vente(de) == "vente" and type_vente(meme[1]) != "vente":
                    c.execute("update demandes set a_vendre = %s, sejour_reserve = %s where id = %s",
                              (de.get("a_vendre"), de.get("sejour_reserve"), meme[0]))
                continue
            did = _creer(c, de, appel, contact)
            creees.append((did, de))
            touchees.append(did)
    return touchees


def _meme_sejour(a, b) -> bool:
    """Deux besoins d'un même appel qui portent sur le même séjour : mêmes dates, ou dates dites une seule fois.
    Un séminaire, un groupe ou un événement reste un achat distinct."""
    distinct = lambda d: d.get("prestation") in ("seminaire", "evenement", "groupe")
    if distinct(a) or distinct(b):
        return False
    if a.get("date_arrivee") and b.get("date_arrivee"):
        return a["date_arrivee"] == b["date_arrivee"]
    return True


def observer_sortants(c, demande_id, maintenant) -> int:
    """Appels de l'hôtel vers le contact d'une demande ouverte : tentative (non décroché) ou contact (décroché)."""
    d = c.execute("select * from demandes where id = %s", (demande_id,)).fetchone()
    if not d or not d["contact_empreinte"]:
        return 0
    rappels = c.execute("select id, cree_le from actions where demande_id = %s and quoi = 'rappeler' and qui = 'hotel' "
                        "order by cree_le, id", (demande_id,)).fetchall()
    n = 0
    for a in c.execute("""select a.id, a.debut, exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain) dec
                            from appels a where a.hotel_id = %s and a.type = 'Outbound' and a.origine_empreinte = %s
                             and not a.renvoye and a.categorie is null and a.debut > %s and a.debut <= %s order by a.debut""",
                       (d["hotel_id"], d["contact_empreinte"], d["ouverte_le"], maintenant)).fetchall():
        action = next((r["id"] for r in reversed(rappels) if r["cree_le"] < a["debut"]), None)
        if evenement(c, demande_id, "contact_sortant" if a["dec"] else "tentative_sortante", a["debut"], "yeastar",
                     a["id"], action_id=action):
            n += 1
    return n


def observer_entrants(c, demande_id, maintenant) -> int:
    """Appels du même contact vers l'hôtel, après l'ouverture, qui ne sont pas rattachés à la demande par leur contenu :
    non décrochés (tout de suite), ou décrochés sans analyse 6 h après (pas d'enregistrement, analyse coupée).
    Un appel analysé est laissé à l'intégration : il parle de cette demande, d'une autre, ou d'une nouvelle."""
    d = c.execute("select * from demandes where id = %s", (demande_id,)).fetchone()
    if not d or not d["contact_empreinte"]:
        return 0
    n = 0
    for a in c.execute("""select a.id, a.debut,
                                 exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain) dec
                            from appels a where a.hotel_id = %s and a.type = 'Inbound' and a.origine_empreinte = %s
                             and not a.renvoye and a.categorie is null and a.debut > %s and a.debut <= %s
                             and not exists (select 1 from demande_appels da where da.demande_id = %s and da.appel_id = a.id)
                             and not exists (select 1 from extractions x where x.appel_id = a.id and x.schema_version = %s)
                           order by a.debut""",
                       (d["hotel_id"], d["contact_empreinte"], d["ouverte_le"], maintenant, demande_id,
                        ia.SCHEMA_DEMANDES)).fetchall():
        if a["dec"] and maintenant - a["debut"] < ATTENTE_SYNTHESE:
            continue
        if evenement(c, demande_id, "relance_client", a["debut"], "yeastar", a["id"], detail={"decroche": a["dec"]}):
            n += 1
    return n


def recalculer(c, demande_id, maintenant: datetime) -> dict | None:
    """Évalue la demande ; ajoute une décision si l'état ou la règle change. Renvoie la nouvelle décision, sinon None."""
    d, actions, evs = charger(c, demande_id)
    j = joignable(c, demande_id)
    r = evaluer(d, actions, evs, maintenant, j)
    avant = derniere_decision(c, demande_id)
    if avant and (avant["etat_apres"], avant["regle"], avant["regle_version"], avant["priorite"],
                  avant["priorite_libelle"]) == (r["etat"], r["regle"], r["version"], r["priorite"], r["priorite_libelle"]):
        return None
    modele = c.execute("select moteur from extractions where appel_id = %s and schema_version = %s",
                       (d["appel_origine_id"], d["schema_version"])).fetchone() if d["appel_origine_id"] else None
    return c.execute("""insert into decisions (demande_id, decide_le, etat_avant, etat_apres, regle, regle_version, phrase,
                                              question, criteres, evenements, attribution, moteur_version,
                                              schema_version, modele, priorite, priorite_libelle, priorite_faits)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *""",
                     (demande_id, maintenant, avant["etat_apres"] if avant else None, r["etat"], r["regle"], r["version"],
                      r["phrase"], r["question"], Jsonb(r["criteres"]), Jsonb(r["evenements"]), r["attribution"],
                      MOTEUR, d["schema_version"], (modele or {}).get("moteur"), r["priorite"], r["priorite_libelle"],
                      Jsonb(r["priorite_faits"]))).fetchone()


def rejouer(c, demande_id, a: datetime, evaluateur=evaluer) -> dict:
    """Rejoue la demande avec ce qui était connu à l'instant `a` : événements et actions datés d'avant, possibilité de
    rappeler telle qu'elle a été figée dans la décision de l'époque. Sert à tester une nouvelle version de règle."""
    d, actions, evs = charger(c, demande_id, jusqu_a=a)
    fige = c.execute("select criteres from decisions where demande_id = %s and decide_le <= %s order by id desc limit 1",
                     (demande_id, a)).fetchone()
    j = next((x["rempli"] for x in (fige or {}).get("criteres") or [] if x["critere"] == "Possibilité de rappeler"), None)
    return evaluateur(d, actions, evs, a, joignable(c, demande_id) if j is None else j)


def passage_hotel(c, hotel_id, maintenant: datetime | None = None) -> dict:
    maintenant = maintenant or maintenant_local(c, hotel_id)
    res = {"integres": 0, "sortants": 0, "relances": 0, "decisions": 0}
    touchees = set()
    for r in c.execute("""select x.appel_id from extractions x join appels a on a.id = x.appel_id
                           where x.hotel_id = %s and x.schema_version = %s and a.debut <= %s
                             and not exists (select 1 from suivi_integrations s where s.appel_id = x.appel_id)
                           order by a.debut, a.id""", (hotel_id, ia.SCHEMA_DEMANDES, maintenant)).fetchall():
        touchees |= set(integrer_appel(c, r["appel_id"]))
        res["integres"] += 1
    ouvertes = [r["id"] for r in c.execute(
        """select d.id from demandes d left join v_demandes_etat v on v.demande_id = d.id
            where d.hotel_id = %s and (v.etat is null or v.etat not in ('close_reservee', 'close_sans_suite'))""",
        (hotel_id,))]
    for did in ouvertes:
        res["sortants"] += observer_sortants(c, did, maintenant)
        res["relances"] += observer_entrants(c, did, maintenant)
    nouvelles = [r["id"] for r in c.execute(
        """select d.id from demandes d where d.hotel_id = %s and exists (select 1 from evenements_suivi e
             where e.demande_id = d.id and e.cree_le > coalesce((select max(cree_le) from decisions x
                                                                 where x.demande_id = d.id), '-infinity'))""",
        (hotel_id,))]
    for did in sorted(set(ouvertes) | touchees | set(nouvelles)):
        if recalculer(c, did, maintenant):
            res["decisions"] += 1
    return res


def passage() -> dict:
    """Appelé par la boucle de collecte : intègre les nouvelles extractions, observe les rappels, recalcule les états."""
    total = {"integres": 0, "sortants": 0, "relances": 0, "decisions": 0}
    with db.proprio() as c:
        hotels = [r["hotel_id"] for r in c.execute(
            "select distinct hotel_id from extractions union select distinct hotel_id from demandes")]
    for hid in hotels:
        try:
            with db.proprio() as c:
                for k, v in passage_hotel(c, hid).items():
                    total[k] += v
        except Exception:                                # noqa: BLE001
            log.exception("Suivi des demandes en échec (organisation %s)", hid)
    return total


# ------------------------------------------------------------------ réponses de l'équipe
def trancher_lien(c, demande_id, appel_id, oui: bool, utilisateur_id=None, le: datetime | None = None):
    """Réponse à « cet appel concerne-t-il cette demande ? ». Oui : le lien devient certain et l'appel produit ses effets."""
    appel = c.execute("select * from appels where id = %s", (appel_id,)).fetchone()
    le = le or maintenant_local(c, appel["hotel_id"])
    lien = c.execute("select * from demande_appels where demande_id = %s and appel_id = %s", (demande_id, appel_id)).fetchone()
    c.execute("update demande_appels set certitude = %s, source = 'equipe' where demande_id = %s and appel_id = %s",
              ("certain" if oui else "refuse", demande_id, appel_id))
    if not oui:
        evenement(c, demande_id, "lien_refuse", le, "equipe", appel_id, utilisateur_id=utilisateur_id, unique=False)
        return
    evenement(c, demande_id, "lien_ajoute", le, "equipe", appel_id, utilisateur_id=utilisateur_id, unique=False,
              detail={"certitude": "certain", "indices": ["confirmé par l'équipe"], "source": "equipe"})
    de = c.execute("select * from demandes_extraites where appel_id = %s and schema_version = %s and rang = %s",
                   (appel_id, ia.SCHEMA_DEMANDES, lien["rang"] if lien else None)).fetchone()
    if de:
        de = dict(de)
        de["actions"] = c.execute("select * from actions_extraites where demande_extraite_id = %s", (de["id"],)).fetchall()
        _appliquer(c, demande_id, de, appel)


def confirmer_a_faire(c, demande_id, action_id, utilisateur_id=None, le: datetime | None = None):
    """L'équipe confirme qu'une action promise hors téléphone n'est pas encore faite : la fiche repasse à traiter."""
    le = le or maintenant_local(c, c.execute("select hotel_id from demandes where id = %s", (demande_id,)).fetchone()["hotel_id"])
    evenement(c, demande_id, "action_a_faire_confirmee", le, "equipe", action_id=action_id, utilisateur_id=utilisateur_id,
              unique=False)


def declarer_action_faite(c, demande_id, action_id, utilisateur_id=None, le: datetime | None = None):
    le = le or maintenant_local(c, c.execute("select hotel_id from demandes where id = %s", (demande_id,)).fetchone()["hotel_id"])
    evenement(c, demande_id, "action_declaree_faite", le, "equipe", action_id=action_id, utilisateur_id=utilisateur_id,
              unique=False)


def corriger(c, demande_id, issue: str, utilisateur_id=None, le: datetime | None = None, montant=None):
    """Issue déclarée par l'équipe : reservee, perdue, sans_objet, pas_une_demande."""
    le = le or maintenant_local(c, c.execute("select hotel_id from demandes where id = %s", (demande_id,)).fetchone()["hotel_id"])
    evenement(c, demande_id, "correction_equipe", le, "equipe", utilisateur_id=utilisateur_id, unique=False,
              detail={"issue": issue})
    if issue == "reservee" and montant is not None:
        c.execute("update demandes set montant_confirme = %s where id = %s", (montant, demande_id))


def enregistrer_retour(c, decision_id, utilisateur_id=None, pertinence=None, critere=None, correction=None, suite=None,
                       montant=None, commentaire=None):
    """Deux réponses indépendantes : la fiche était-elle pertinente à ce moment-là, et quelle a été la suite."""
    d = c.execute("select demande_id from decisions where id = %s", (decision_id,)).fetchone()
    return c.execute("""insert into retours (decision_id, demande_id, utilisateur_id, pertinence, critere, correction, suite,
                                             montant, commentaire)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                     (decision_id, d["demande_id"], utilisateur_id, pertinence, critere, correction, suite, montant,
                      commentaire)).fetchone()["id"]


# ------------------------------------------------------------------ explication
def historique(c, demande_id) -> dict:
    """Ce que la fiche raconte : les décisions dans l'ordre, et pour une demande close par un appel du client,
    pourquoi ce n'est pas une vente après rappel."""
    decs = c.execute("select * from decisions where demande_id = %s order by id", (demande_id,)).fetchall()
    lignes = []
    for x in decs:
        texte = {"a_traiter": "rappel proposé" if x["regle"] in ("R1", "R2", "R10", "R11") else "action proposée",
                 "a_verifier": "vérification demandée", "en_attente_client": "en attente du client",
                 "close_reservee": "réservation confirmée", "close_sans_suite": "close sans suite"}[x["etat_apres"]]
        if x["regle"] == "C1":
            texte = "demande résolue lors d'un nouvel appel du client, " + texte
        lignes.append(f"{heure(x['decide_le'])} : {texte} ({x['regle']} v{x['regle_version']})")
    attrib = None
    fin = decs[-1] if decs else None
    if fin and fin["etat_apres"] == "close_reservee" and fin["attribution"]:
        prop = next((x for x in decs if x["regle"] in ("R1", "R2", "R10", "R11")), None)
        conf = next((e for e in reversed(fin["evenements"]) if e["type"] == "confirmation_observee"), None)
        conf_le = datetime.fromisoformat(conf["le"]) if conf else fin["decide_le"]
        if fin["attribution"] == "resolue_sans_rappel":
            attrib = ("Réservation confirmée sans rappel de l'hôtel : aucun appel sortant de l'hôtel vers ce contact"
                      + (f" entre {heure(prop['decide_le'])} et {heure(conf_le)}." if prop else " avant la confirmation."))
        else:
            attrib = "Réservation confirmée après rappel de l'hôtel."
    return {"decisions": decs, "lignes": lignes, "attribution": attrib}


# ------------------------------------------------------------------ page « Demandes à suivre »
PROVENANCES = {"yeastar": "Observé dans Yeastar", "extraction": "Extrait de la conversation",
               "equipe": "Déclaré par l'équipe", "inconnu": "Inconnu", "callplot": "Vérifié par CallPlot",
               "regle": "Règle de rapprochement", "horaires": "Horaires du service"}
ETATS = {"a_traiter": "À traiter", "a_verifier": "À vérifier", "en_attente_client": "En attente du client",
         "close_reservee": "Close, réservée", "close_sans_suite": "Close, sans suite"}
ACTION_SUGGEREE = {"R1": "Rappeler le client", "R2": "Rappeler le client", "R8": "Faire ce qui a été promis",
                   "R10": "Rappeler le client", "R11": "Rappeler le client dès l'ouverture"}
CORRECTIONS = {"mauvais_motif": "Mauvais motif", "deja_traitee": "Demande déjà traitée",
               "transfert_repris": "Transfert en réalité repris", "mauvais_rapprochement": "Mauvais rapprochement",
               "client_devait_rappeler": "C'est le client qui devait rappeler", "doublon": "Doublon d'une autre fiche",
               "autre": "Autre"}
SUITES = {"tentative": "Tentative sans réponse", "client_joint": "Client joint", "reservee": "Réservation confirmée",
          "abandonnee": "Demande abandonnée", "reservee_ailleurs": "Déjà réservé par un autre canal avant la fiche",
          "reservee_par_le_client": "Le client a réservé de lui-même", "autre": "Autre"}
ISSUES = {"reservee": "Réservée", "perdue": "Perdue", "sans_objet": "Sans objet", "pas_une_demande": "Pas une demande"}


def _echeance(c, demande_id):
    """Échéance la plus proche parmi les actions de l'hôtel encore ouvertes."""
    d, actions, evs = charger(c, demande_id)
    faites = actions_faites(actions, evs)
    dates = [a["echeance"] for a in actions if a["qui"] == "hotel" and not faites.get(a["id"]) and a["echeance"]]
    return min(dates) if dates else None


def liste(c, hotel_id, maintenant: datetime | None = None) -> dict:
    """Les demandes par état. « À traiter » puis « À vérifier », triées par priorité, échéance dépassée, échéance du
    jour, puis ouverture la plus ancienne. La valeur n'entre jamais dans le tri."""
    maintenant = maintenant or maintenant_local(c, hotel_id)
    rows = c.execute("""select d.*, v.etat, v.regle, v.question, v.decide_le, v.decision_id, v.priorite,
                               v.priorite_libelle
                          from demandes d join v_demandes_suivi v on v.demande_id = d.id
                         where d.hotel_id = %s
                           and (v.etat not in ('close_reservee', 'close_sans_suite') or v.decide_le >= %s)
                         order by d.ouverte_le""", (hotel_id, maintenant - timedelta(days=7))).fetchall()
    res = {k: [] for k in ETATS}
    aujourd_hui = maintenant.date()
    for r in rows:
        r = dict(r)
        r["titre"] = resume_demande(r)
        r["phrase"] = REGLES[r["regle"]][2]
        r["action"] = ACTION_SUGGEREE.get(r["regle"])
        r["echeance"] = _echeance(c, r["id"]) if r["etat"] in ("a_traiter", "a_verifier") else None
        r["en_retard"] = bool(r["echeance"] and r["echeance"] < aujourd_hui)
        r["aujourdhui"] = r["echeance"] == aujourd_hui
        r["appel_le"] = quand(r["ouverte_le"])
        r["echeance_txt"] = jour(r["echeance"]) if r["echeance"] else None
        r["priorite"] = r["priorite"] or ("suivre" if r["etat"] in ("a_traiter", "a_verifier") else "courant")
        r["priorite_txt"] = PRIORITES[r["priorite"]]
        res[r["etat"]].append(r)
    # Ventes annexes et suivi de service : à part, sous les ventes d'hébergement.
    res["annexe"], res["service"] = [], []
    for k in ("a_traiter", "a_verifier"):
        garde = []
        for r in res[k]:
            r["type_vente"] = type_vente(r)
            (garde if r["type_vente"] == "vente" else res[r["type_vente"]]).append(r)
        res[k] = garde
    rang = {"haute": 0, "suivre": 1, "courant": 2}
    for k in ("a_traiter", "a_verifier", "annexe", "service"):
        res[k].sort(key=lambda r: (rang[r["priorite"]], 0 if r["en_retard"] else 1 if r["aujourdhui"] else 2,
                                   r["ouverte_le"]))
    return res


def numero_a_rappeler(c, demande_id):
    """Numéro lisible du dernier appel lié de façon certaine qui en garde un, selon le réglage de l'organisation."""
    import indicateurs
    import securite
    r = c.execute("""select n.numero_chiffre from numeros_rappel n join demande_appels da on da.appel_id = n.appel_id
                       join hotels h on h.id = n.hotel_id join appels a on a.id = n.appel_id
                      where da.demande_id = %s and da.certitude = 'certain' and n.expire_le > now()
                        and h.numeros_mode <> 'aucun' order by a.debut desc limit 1""", (demande_id,)).fetchone()
    if not r:
        return None
    try:
        return indicateurs.numero_lisible(securite.dechiffrer(r["numero_chiffre"]))
    except Exception:                                    # noqa: BLE001 — clé changée : le numéro n'est plus lisible
        return None


def _lisibles(criteres):
    return [{**x, "provenance_txt": PROVENANCES.get(x["provenance"], x["provenance"])} for x in criteres]


def fiche(c, hotel_id, demande_id) -> dict | None:
    """Tout ce que la fiche affiche : la demande, la décision qui l'a mise dans la liste (critères figés), les questions
    possibles, l'historique et l'attribution."""
    d = c.execute("select * from demandes where id = %s and hotel_id = %s", (demande_id, hotel_id)).fetchone()
    if not d:
        return None
    d = dict(d)
    h = historique(c, demande_id)
    decs = h["decisions"]
    if not decs:
        return None
    courante = decs[-1]
    # La fiche est née de la première décision qui l'a mise dans la liste (à traiter ou à vérifier) : le retour de
    # l'équipe s'y rattache, et ses critères restent ceux de ce moment-là.
    source = next((x for x in decs if x["etat_apres"] in ("a_traiter", "a_verifier")), courante)
    _, actions, evs = charger(c, demande_id)
    faites = actions_faites(actions, evs)
    propose = [{"appel_id": a, "le": quand(e["survenu_le"]), "raison": (e.get("detail") or {}).get("raison")}
               for a, (cert, e) in liens(evs).items() if cert == "propose"]
    appels = c.execute("""select a.id, a.debut, a.type, da.role, da.certitude, da.justification
                            from demande_appels da join appels a on a.id = da.appel_id
                           where da.demande_id = %s order by a.debut""", (demande_id,)).fetchall()
    ouverture = next((e for e in evs if e["type"] == "ouverte"), None)
    retours = c.execute("select * from retours where demande_id = %s order by id", (demande_id,)).fetchall()
    return {
        "d": d, "titre": resume_demande(d), "etat": courante["etat_apres"], "etat_txt": ETATS[courante["etat_apres"]],
        "courante": courante, "source": source, "action": ACTION_SUGGEREE.get(courante["regle"]),
        "criteres": _lisibles(courante["criteres"]), "criteres_source": _lisibles(source["criteres"]),
        "phrase": courante["phrase"], "regle": f"{courante['regle']}, version {courante['regle_version']}",
        "regle_source": f"{source['regle']}, version {source['regle_version']}", "meme": source["id"] == courante["id"],
        "question": courante["question"], "propose": propose,
        "actions_ouvertes": [a for a in actions if not faites.get(a["id"])],
        "parcours": ((ouverture or {}).get("detail") or {}).get("parcours"),
        "appels": [{**a, "le": quand(a["debut"])} for a in appels],
        "lignes": h["lignes"], "attribution": h["attribution"], "retours": retours,
        "ouverte": courante["etat_apres"] in ("a_traiter", "a_verifier"),
    }


def masquer(numero) -> str | None:
    """« 06 12 34 56 78 » → « 06 •• •• •• 78 » : assez pour reconnaître, pas pour composer."""
    if not numero:
        return None
    morceaux = numero.split(" ")
    if len(morceaux) == 5:
        return " ".join([morceaux[0], "••", "••", "••", morceaux[-1]])
    return numero[:2] + " … " + numero[-2:]


def contexte_contact(c, hotel_id, demande_id, jours: int = 90) -> dict:
    """La colonne de droite : le contact (code court, numéro masqué), ses appels récents et ses autres demandes,
    chacune avec son propre état : deux demandes du même numéro évoluent indépendamment."""
    d = c.execute("select * from demandes where id = %s and hotel_id = %s", (demande_id, hotel_id)).fetchone()
    if not d or not d["contact_empreinte"]:
        return {"code": None, "numero": None, "appels": [], "demandes": []}
    lies = {r["appel_id"] for r in c.execute("select appel_id from demande_appels where demande_id = %s", (demande_id,))}
    appels = c.execute("""select a.id, a.debut, a.type, coalesce(a.duree_s, 0) duree_s,
                                 exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain) dec
                            from appels a where a.hotel_id = %s and a.origine_empreinte = %s and not a.renvoye
                             and a.debut >= (select max(debut) from appels where hotel_id = %s and origine_empreinte = %s)
                                            - make_interval(days => %s)
                           order by a.debut desc limit 20""",
                       (hotel_id, d["contact_empreinte"], hotel_id, d["contact_empreinte"], jours)).fetchall()
    autres = c.execute("""select d.*, v.etat, v.priorite, v.priorite_libelle from demandes d
                            join v_demandes_suivi v on v.demande_id = d.id
                           where d.hotel_id = %s and d.contact_empreinte = %s and d.id <> %s
                           order by d.ouverte_le desc limit 10""",
                       (hotel_id, d["contact_empreinte"], demande_id)).fetchall()
    return {
        "code": d["contact_empreinte"][:4].upper(),
        "numero": masquer(numero_a_rappeler(c, demande_id)),
        "appels": [{"id": a["id"], "le": quand(a["debut"]), "sens": "Entrant" if a["type"] == "Inbound" else
                    "Sortant" if a["type"] == "Outbound" else "Interne", "decroche": a["dec"],
                    "duree": a["duree_s"], "lie": a["id"] in lies} for a in appels],
        "demandes": [{"id": x["id"], "titre": resume_demande(x), "etat_txt": ETATS[x["etat"]], "etat": x["etat"],
                      "priorite": x["priorite"] or "courant", "libelle": x["priorite_libelle"]} for x in autres],
    }


def decision_source(c, demande_id):
    """La décision qui a mis la fiche dans la liste : le retour de l'équipe s'y rattache."""
    return c.execute("""select * from decisions where demande_id = %s
                        order by (etat_apres in ('a_traiter', 'a_verifier')) desc, id limit 1""", (demande_id,)).fetchone()


def premiere(listes) -> int | None:
    """La fiche ouverte par défaut : la première à traiter, sinon à vérifier."""
    for k in ("a_traiter", "a_verifier", "annexe", "service", "en_attente_client"):
        if listes.get(k):
            return listes[k][0]["id"]
    return None


# ------------------------------------------------------------------ écran de suivi : cinq décomptes bruts
RELECTURE_PAR_JOUR = 5
RELECTURE_DUREE_MIN = 60          # secondes de conversation
SEUIL_POURCENTAGES = 50           # aucun pourcentage avant 50 cas jugés


def _fiches(c, hotel_id, debut, fin):
    """Décisions qui ont fait entrer une demande dans la liste (à traiter ou à vérifier) pendant la période,
    avec le dernier retour de l'équipe sur chacune."""
    return c.execute("""select x.id decision_id, x.demande_id, x.regle, x.regle_version, x.decide_le, x.etat_apres,
                               d.objet, d.prestation, d.chambres, d.participants, d.date_arrivee, d.date_depart, d.nuits,
                               r.pertinence, r.critere, r.correction, r.suite, r.montant
                          from decisions x join demandes d on d.id = x.demande_id
                          left join lateral (select * from retours r where r.decision_id = x.id
                                             order by r.id desc limit 1) r on true
                         where d.hotel_id = %s and x.decide_le >= %s and x.decide_le < %s
                           and x.etat_apres in ('a_traiter', 'a_verifier')
                           and (x.etat_avant is null or x.etat_avant not in ('a_traiter', 'a_verifier'))
                         order by x.decide_le""", (hotel_id, debut, fin)).fetchall()


def decomptes(c, hotel_id, debut: datetime, fin: datetime) -> dict:
    """Les cinq décomptes de l'écran de suivi, chacun avec la liste de ses cas. Des nombres, pas de pourcentages
    avant 50 cas jugés."""
    fiches = [dict(f, titre=resume_demande(f), le=quand(f["decide_le"])) for f in _fiches(c, hotel_id, debut, fin)]
    par_regle = {}
    for f in fiches:
        par_regle.setdefault(f["regle"], []).append(f)
    relues = [f for f in fiches if f["pertinence"]]
    verdicts = {k: [f for f in relues if f["pertinence"] == k] for k in ("oui", "non", "impossible")}
    erreurs = {}
    for f in verdicts["non"]:
        cle = (f["regle"], f["critere"] or "non précisé", CORRECTIONS.get(f["correction"], "non précisée"))
        erreurs.setdefault(cle, []).append(f)
    relectures = c.execute("""select r.*, a.debut, y.resume from relectures r join appels a on a.id = r.appel_id
                                left join syntheses y on y.appel_id = r.appel_id
                               where r.hotel_id = %s and a.debut >= %s and a.debut < %s order by a.debut""",
                           (hotel_id, debut, fin)).fetchall()
    closes = c.execute("""select d.*, v.decide_le, x.attribution,
                                 coalesce(d.montant_confirme, (select r.montant from retours r where r.demande_id = d.id
                                                               and r.montant is not null order by r.id desc limit 1)) montant
                            from demandes d join v_demandes_etat v on v.demande_id = d.id
                            join decisions x on x.id = v.decision_id
                           where d.hotel_id = %s and v.etat = 'close_reservee' and v.decide_le >= %s and v.decide_le < %s
                           order by v.decide_le""", (hotel_id, debut, fin)).fetchall()
    closes = [dict(r, titre=resume_demande(r), le=quand(r["decide_le"])) for r in closes]
    apres = [r for r in closes if r["attribution"] == "confirmee_apres_rappel"]
    return {
        "proposees": {"total": len(fiches), "par_regle": dict(sorted(par_regle.items()))},
        "relues": {"total": len(relues), "verdicts": verdicts, "pourcentages": len(relues) >= SEUIL_POURCENTAGES},
        "erreurs": sorted(erreurs.items(), key=lambda kv: -len(kv[1])), "erreurs_total": len(verdicts["non"]),
        "oublis": {"relues": len(relectures), "oublis": [r for r in relectures if r["action_a_faire"]],
                   "liste": [dict(r, le=quand(r["debut"])) for r in relectures]},
        "apres_rappel": {"nombre": len(apres), "montant": sum((r["montant"] or 0) for r in apres),
                         "sans_montant": sum(1 for r in apres if r["montant"] is None), "liste": apres},
        "sans_rappel": [r for r in closes if r["attribution"] != "confirmee_apres_rappel"],
    }


def echantillon(c, hotel_id, jour_: date | None = None, n: int = RELECTURE_PAR_JOUR) -> list:
    """Conversations analysées de plus d'une minute, sans demande ouverte, pas encore relues, tirées au hasard
    (le même tirage toute la journée), parmi les 7 derniers jours."""
    jour_ = jour_ or maintenant_local(c, hotel_id).date()
    rows = c.execute("""select a.id, a.debut, y.resume from appels a join syntheses y on y.appel_id = a.id
                          join extractions x on x.appel_id = a.id and x.schema_version = %s
                         where a.hotel_id = %s and a.debut >= %s and a.debut < %s
                           and x.statut in ('synthese_sans_demande', 'demandes_extraites')
                           and not exists (select 1 from demande_appels da where da.appel_id = a.id)
                           and not exists (select 1 from relectures r where r.appel_id = a.id)
                           and (select coalesce(sum(e.conversation_s), 0) from etapes e
                                 where e.appel_id = a.id and e.decroche_humain) > %s
                         order by md5(a.id::text || %s) limit %s""",
                     (ia.SCHEMA_DEMANDES, hotel_id, datetime.combine(jour_ - timedelta(days=7), datetime.min.time()),
                      datetime.combine(jour_ + timedelta(days=1), datetime.min.time()), RELECTURE_DUREE_MIN,
                      jour_.isoformat(), n)).fetchall()
    return [dict(r, le=quand(r["debut"])) for r in rows]


def relire(c, hotel_id, appel_id, action_a_faire: bool, utilisateur_id=None, commentaire=None) -> bool:
    if not c.execute("select 1 from appels where id = %s and hotel_id = %s", (appel_id, hotel_id)).fetchone():
        return False
    c.execute("""insert into relectures (appel_id, hotel_id, action_a_faire, utilisateur_id, commentaire)
                 values (%s, %s, %s, %s, %s) on conflict (appel_id) do update set action_a_faire = excluded.action_a_faire,
                   utilisateur_id = excluded.utilisateur_id, commentaire = excluded.commentaire, relu_le = now()""",
              (appel_id, hotel_id, action_a_faire, utilisateur_id, commentaire))
    return True


def comparer(c, hotel_id, evaluateur, debut: datetime, fin: datetime) -> dict:
    """Tester une nouvelle version de règle avant de l'activer : rejoue chaque décision de la période avec ce qui
    était connu à l'époque, et liste les fiches que la nouvelle version retire ou ajoute, avec le verdict de l'équipe.
    Rien n'est écrit."""
    retirees, ajoutees, vus = [], [], set()
    for x in c.execute("""select x.*, (select r.pertinence from retours r where r.decision_id = x.id
                                       order by r.id desc limit 1) pertinence
                            from decisions x join demandes d on d.id = x.demande_id
                           where d.hotel_id = %s and x.decide_le >= %s and x.decide_le < %s order by x.id""",
                       (hotel_id, debut, fin)).fetchall():
        if x["demande_id"] in vus:
            continue
        nouveau = rejouer(c, x["demande_id"], x["decide_le"], evaluateur)
        avant = x["etat_apres"] in ("a_traiter", "a_verifier")
        apres = nouveau["etat"] in ("a_traiter", "a_verifier")
        if avant != apres:
            d = c.execute("select * from demandes where id = %s", (x["demande_id"],)).fetchone()
            cas = {"demande_id": x["demande_id"], "titre": resume_demande(d), "le": quand(x["decide_le"]),
                   "avant": f"{x['regle']} v{x['regle_version']}", "apres": f"{nouveau['regle']} v{nouveau['version']}",
                   "pertinence": x["pertinence"]}
            (retirees if avant else ajoutees).append(cas)
            vus.add(x["demande_id"])
    return {"retirees": retirees, "ajoutees": ajoutees}
