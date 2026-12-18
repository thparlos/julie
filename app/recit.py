"""Le fil d'une demande : un court paragraphe en français courant et une chronologie des appels, assemblés à partir
des faits connus (journal Yeastar, synthèses rattachées, engagements extraits, événements de suivi).

Rien n'est rédigé par un modèle : chaque phrase est un modèle rempli avec des champs déjà extraits, pour qu'aucun fait
ne soit inventé et que le même fil se relise à l'identique. Chaque fait porte sa source : « Journal Yeastar » pour le
parcours, « Synthèse IA » pour ce qui a été dit (reformulé, jamais cité), « Équipe » pour ce que l'équipe a déclaré.

Tons des cases : ok (décroché), manque (sans réponse, messagerie, fin sans reprise), engagement_hotel (l'hôtel doit
agir), engagement_client (le client doit revenir), neutre (étape de passage : menu, file traversée)."""
from datetime import datetime

import suivi
import telephones

SOURCES = {"yeastar": "Journal Yeastar", "extraction": "Synthèse IA", "equipe": "Équipe"}
VERBE_OBJET = {"nouvelle_reservation": "demande une réservation", "modification": "demande une modification",
               "annulation": "demande une annulation", "devis": "demande un devis",
               "information": "demande une information", "reclamation": "fait une réclamation",
               "indetermine": "appelle"}
VERBE_HOTEL = {"rappeler": "rappeler le client", "envoyer_devis": "envoyer le devis",
               "envoyer_information": "envoyer l'information", "verifier_disponibilite": "vérifier les disponibilités",
               "transmettre": "transmettre la demande", "autre": "donner suite"}
VERBE_CLIENT = {"rappeler": "rappellera", "envoyer_devis": "enverra les éléments", "envoyer_information":
                "enverra les éléments", "verifier_disponibilite": "reviendra vers l'hôtel", "transmettre":
                "reviendra vers l'hôtel", "autre": "reviendra vers l'hôtel"}


def duree(s) -> str:
    s = int(s or 0)
    if s < 60:
        return f"{s} s"
    return f"{s // 60} min" + (f" {s % 60:02d} s" if s % 60 else "")


def date_courte(dt) -> str:
    return f"{dt.day} {suivi.MOIS[dt.month - 1]}"


def _nommer(e, noms) -> tuple[str, str]:
    info = noms.get(e["vers_numero"] or "") or {}
    genre = info.get("genre") or "poste"
    nom = e["service"] or info.get("nom") or e["vers"] or "Poste"
    if genre == "menu" and not nom.lower().startswith("menu"):
        return f"Menu {nom}", genre
    if genre == "file" and not nom.lower().startswith("file"):
        return f"File {nom}", genre
    return nom, genre


def cases_parcours(c, appel_id, noms) -> list[dict]:
    """Les étapes du standard pour un appel, une case chacune, avec son ton."""
    rows = c.execute("""select e.numero, e.vers_numero, e.vers, e.decroche_humain, e.messagerie, e.sonnerie_s, e.attente_s,
                               e.conversation_s, s.nom service
                          from etapes e left join services s on s.id = e.service_id
                         where e.appel_id = %s order by e.numero""", (appel_id,)).fetchall()
    cases = []
    for i, e in enumerate(rows):
        nom, genre = _nommer(e, noms)
        dernier = i == len(rows) - 1
        if e["decroche_humain"]:
            texte, ton = f"{nom} · décroché" + (f" · {duree(e['conversation_s'])}" if e["conversation_s"] else ""), "ok"
        elif e["messagerie"]:
            texte, ton = f"{nom} · messagerie", "manque"
        elif genre == "menu":
            texte, ton = nom, "neutre"
        elif dernier:
            texte, ton = f"{nom} · sans réponse" + (f" · sonnerie {duree(e['sonnerie_s'])}" if e["sonnerie_s"] else ""), \
                "manque"
        else:
            attente = e["attente_s"] or e["sonnerie_s"]
            texte, ton = nom + (f" · attente {duree(attente)}" if attente else ""), "neutre"
        cases.append({"texte": texte, "ton": ton})
    if rows and not rows[-1]["decroche_humain"] and any(e["decroche_humain"] for e in rows):
        cases.append({"texte": "Fin de l'appel · sans reprise", "ton": "manque"})
    return cases


def _service_decroche(c, appel_id) -> str | None:
    r = c.execute("""select s.nom from etapes e join services s on s.id = e.service_id
                      where e.appel_id = %s and e.decroche_humain order by e.numero desc limit 1""", (appel_id,)).fetchone()
    return r["nom"] if r else None


def _echeance(a, ref) -> str:
    """« avant 18 h » le jour même de l'appel `ref`, sinon « avant 18 h le 16 déc. » ou « pour le 16 déc. »."""
    lim = suivi.limite(a)
    if not lim:
        return ""
    if a.get("echeance_heure"):
        return f" avant {suivi.heure(lim)}" + ("" if lim.date() == ref.date() else f" le {date_courte(lim)}")
    return f" pour le {date_courte(lim)}"


def _phrase(texte) -> str:
    texte = texte.strip()
    return texte if texte.endswith(".") else texte + "."


def case_engagement(a, ref) -> dict:
    if a["qui"] == "hotel":
        quoi = suivi.QUOI_COURT.get(a["quoi"], "action")
        return {"texte": f"{quoi[0].upper() + quoi[1:]} promis par l'hôtel{_echeance(a, ref)}",
                "ton": "engagement_hotel"}
    return {"texte": f"Le client {VERBE_CLIENT.get(a['quoi'], 'reviendra vers l’hôtel')}{_echeance(a, ref)}",
            "ton": "engagement_client"}


def _details(d) -> str:
    """Le reste du résumé après l'objet : « hébergement, 4 chambres, 8 personnes, du 19 au 21 déc. »."""
    morceaux = suivi.resume_demande(d).split(", ")
    premier = morceaux[0].split(" ", 1)
    return ", ".join(([premier[1]] if len(premier) > 1 else []) + morceaux[1:])


def fil(c, demande_id, maintenant: datetime | None = None) -> dict:
    """Paragraphe, chronologie et situation à l'instant `maintenant`."""
    d, actions, evs = suivi.charger(c, demande_id)
    maintenant = maintenant or suivi.maintenant_local(c, d["hotel_id"])
    evs = [e for e in evs if e["survenu_le"] <= maintenant]
    noms = telephones.noms_postes(c, d["hotel_id"])
    L = suivi.liens(evs)
    faites = suivi.actions_faites(actions, evs)

    appels = []          # (debut, appel_id, genre, detail)
    for appel_id, (cert, e) in L.items():
        if cert in ("certain", "propose"):
            appels.append((e["survenu_le"], appel_id, "lie" if cert == "certain" else "propose", e))
    for e in suivi.relances(evs, L):
        appels.append((e["survenu_le"], e["appel_id"], "relance", e))
    for e in evs:
        if e["type"] in ("tentative_sortante", "contact_sortant") and e.get("appel_id"):
            appels.append((e["survenu_le"], e["appel_id"], e["type"], e))
    appels.sort(key=lambda x: (x[0], x[1]))

    etapes, phrases = [], []
    jour_prec = None
    for debut, appel_id, genre, e in appels:
        meme_jour = jour_prec == debut.date()
        quand_txt = f"à {suivi.heure(debut)}" if meme_jour else f"le {date_courte(debut)}"
        jour_prec = debut.date()
        cases = cases_parcours(c, appel_id, noms)
        acts = [a for a in actions if a.get("appel_id") == appel_id]
        cases += [case_engagement(a, debut) for a in acts if a["source"] == "extraction"]
        texte, source = None, "yeastar"
        if genre in ("lie", "propose"):
            rang = (e.get("detail") or {}).get("rang")
            de = c.execute("""select * from demandes_extraites where appel_id = %s and schema_version = %s
                               order by (rang = %s) desc, rang limit 1""",
                           (appel_id, d["schema_version"], rang or 1)).fetchone()
            texte, source = (de["justification"] if de else None), "extraction"
            origine = appel_id == d["appel_origine_id"]
            if origine:
                titre = "Demande du client"
                phrases.append(f"{quand_txt[0].upper() + quand_txt[1:]}, le client "
                               f"{VERBE_OBJET.get(d['objet'], 'appelle')}" + (f" : {_details(d)}" if _details(d) else "") + ".")
            elif genre == "propose":
                titre = "Appel peut-être lié, à confirmer"
                phrases.append(f"{quand_txt[0].upper() + quand_txt[1:]}, un appel du même client pourrait concerner "
                               "cette demande.")
            else:
                conf = any(x["type"] == "confirmation_observee" and x.get("appel_id") == appel_id for x in evs)
                refus = any(x["type"] == "refus_observe" and x.get("appel_id") == appel_id for x in evs)
                titre = "Réservation confirmée" if conf else "Demande refusée ou abandonnée" if refus else \
                    "Nouvel échange sur la demande"
                if conf:
                    phrases.append(f"{quand_txt[0].upper() + quand_txt[1:]}, la demande est confirmée au téléphone.")
                elif refus:
                    phrases.append(f"{quand_txt[0].upper() + quand_txt[1:]}, la demande est refusée ou abandonnée.")
                else:
                    phrases.append(f"{quand_txt[0].upper() + quand_txt[1:]}, le client reprend sa demande.")
            for a in acts:
                if a["source"] != "extraction":
                    continue
                if a["qui"] == "hotel":
                    qui = _service_decroche(c, appel_id)
                    phrases.append(f"{('Le service ' + qui) if qui else 'L’hôtel'} s'engage à "
                                   f"{VERBE_HOTEL.get(a['quoi'], 'donner suite')}{_echeance(a, debut)}.")
                elif a["qui"] == "client":
                    phrases.append(f"Le client indique qu'il {VERBE_CLIENT.get(a['quoi'], 'reviendra vers l’hôtel')}"
                                   f"{_echeance(a, debut)}.")
        elif genre == "relance":
            decroche = (e.get("detail") or {}).get("decroche")
            titre = "Le client rappelle" + ("" if decroche else " sans réponse")
            texte = ("Appel décroché, mais son contenu n'a pas été analysé." if decroche
                     else "Le même numéro a rappelé. Le motif de cette tentative reste inconnu.")
            phrases.append(f"Le client rappelle {quand_txt}"
                           + (", l'appel est décroché mais son contenu n'est pas connu." if decroche
                              else " sans obtenir de réponse."))
        elif genre == "tentative_sortante":
            titre, texte = "Rappel de l'hôtel sans réponse", "L'hôtel a appelé ce numéro, sans réponse."
            phrases.append(f"L'hôtel rappelle {quand_txt}, sans réponse.")
        else:
            titre, texte = "Rappel de l'hôtel", "L'hôtel a joint ce numéro."
            phrases.append(f"L'hôtel rappelle {quand_txt} et joint le client.")
        tons = [x["ton"] for x in cases]
        ton = "engagement_hotel" if "engagement_hotel" in tons else "engagement_client" if "engagement_client" in tons \
            else "ok" if "ok" in tons and tons[-1] != "manque" else "manque" if "manque" in tons else "neutre"
        etapes.append({"appel_id": appel_id, "le": suivi.quand(debut), "sens": "sortant" if genre in (
            "tentative_sortante", "contact_sortant") else "entrant", "titre": titre, "cases": cases, "ton": ton,
            "texte": texte or "Aucune conversation disponible.", "source": SOURCES[source]})

    # Ce que l'équipe a déclaré.
    for e in evs:
        if e["type"] == "action_declaree_faite":
            phrases.append(f"Le {date_courte(e['survenu_le'])}, l'équipe indique que l'action promise est faite.")
        elif e["type"] == "action_a_faire_confirmee":
            phrases.append(f"Le {date_courte(e['survenu_le'])}, l'équipe confirme que l'action promise reste à faire.")

    dec = suivi.derniere_decision(c, demande_id)
    situation = None
    dern = suivi.dernier_echange(evs)
    if dern:
        jours = (maintenant.date() - dern.date()).days
        depuis = ("Dernier échange aujourd'hui" if jours == 0 else "Dernier échange hier" if jours == 1
                  else f"{jours} jours depuis le dernier échange")
        apres = [x for x in suivi.relances(evs, L) if x["survenu_le"] > dern]
        vu = ("Le client a rappelé depuis, sans réponse." if any(not (x.get("detail") or {}).get("decroche") for x in apres)
              else "Le client a rappelé depuis." if apres else "Aucun nouvel appel visible dans Yeastar.")
        if dec and dec["etat_apres"] in ("a_traiter", "a_verifier"):
            suite = "Action proposée : " + ((suivi.ACTION_SUGGEREE.get(dec["regle"]) or "").lower()
                                            or (dec["question"] or "vérifier la demande").rstrip("?").strip()
                                            .lower()) + "."
        elif dec and dec["etat_apres"] == "en_attente_client":
            suite = "En attente du client : l'hôtel n'a pas d'engagement en cours."
        else:
            suite = ""
        situation = f"{depuis} · {suivi.quand(maintenant)}. {vu} {suite}".strip()
    bref, attendu, constat = en_bref(d, actions, evs, L, faites, appels, dec, maintenant, c)
    return {"paragraphe": " ".join(_phrase(p.replace("..", ".")) for p in phrases), "etapes": etapes, "situation": situation,
            "ouvertes": [a for a in actions if not faites.get(a["id"])], "bref": bref, "attendu": attendu,
            "constat": constat, "maintenant": suivi.quand(maintenant)}


VERBE_HOTEL_PRESENT = {"rappeler": "rappelle le client", "envoyer_devis": "envoie le devis",
                       "envoyer_information": "envoie l'information", "verifier_disponibilite": "vérifie les disponibilités",
                       "transmettre": "transmet la demande", "autre": "donne suite"}
OBJET_VOULAIT = {"nouvelle_reservation": "voulait réserver", "modification": "voulait modifier sa réservation",
                 "annulation": "voulait annuler", "devis": "voulait un devis", "information": "voulait des informations",
                 "reclamation": "avait une réclamation", "indetermine": "avait une demande"}


def _fois(n) -> str:
    return "une fois" if n == 1 else f"{n} fois"


def _jours(n) -> str:
    return "aujourd'hui" if n == 0 else "depuis hier" if n == 1 else f"depuis {n} jours"


def en_bref(d, actions, evs, L, faites, appels, dec, maintenant, c) -> tuple[list[str], list[dict], str | None]:
    """Le résumé en phrases courantes, la prochaine étape attendue (l'hôtel appelle / le client rappelle) et le constat.
    Chaque phrase vient d'un fait connu : journal Yeastar, synthèse rattachée ou déclaration de l'équipe."""
    entrants = [x for x in appels if x[2] in ("lie", "relance")]
    sortants = [x for x in appels if x[2] in ("tentative_sortante", "contact_sortant")]
    bref = []
    if entrants:
        p = f"Le client a appelé {_fois(len(entrants))}"
        if len(entrants) == 1:
            p += f", le {suivi.quand(entrants[0][0])}"
        if sortants:
            joint = any(x[2] == "contact_sortant" for x in sortants)
            p += f", et l'hôtel l'a rappelé {_fois(len(sortants))}" + ("" if joint else ", sans le joindre")
        bref.append(p + ".")
    details = _details(d).rstrip(".")
    quand_o = next((x[0] for x in appels if x[1] == d["appel_origine_id"]), d["ouverte_le"])
    bref.append(f"Le {suivi.jour(quand_o)}, le client {OBJET_VOULAIT.get(d['objet'], 'avait une demande')}"
                + (f" : {details}" if details else "") + ".")
    if d.get("justification"):
        bref.append("D'après la conversation : " + _phrase(d["justification"][0].lower() + d["justification"][1:]))
    for a in actions:
        if a["source"] != "extraction":
            continue
        ech = _echeance(a, a.get("cree_le") or quand_o)
        f_ = faites.get(a["id"])
        fait = "" if not f_ else (" C'est fait, d'après l'équipe." if f_["type"] == "action_declaree_faite"
                                  else " C'est fait : l'hôtel a joint le client." if f_["type"] == "contact_sortant"
                                  else " Un appel suivant a repris la demande.")
        if a["qui"] == "hotel":
            qui = _service_decroche(c, a["appel_id"]) if a.get("appel_id") else None
            bref.append(f"{('Le service ' + qui) if qui else 'L’hôtel'} s'est engagé à "
                        f"{VERBE_HOTEL.get(a['quoi'], 'donner suite')}{ech}.{fait}")
        elif a["qui"] == "client":
            bref.append(f"Le client a dit qu'il {VERBE_CLIENT.get(a['quoi'], 'reviendrait vers l’hôtel')}{ech}.{fait}")

    ouverte = dec and dec["etat_apres"] in ("a_traiter", "a_verifier", "en_attente_client")
    # Dernier appel du client et dernier appel de l'hôtel, pour dire ce qui s'est passé depuis.
    dernier = max((x[0] for x in appels), default=None)
    attendu, constat = [], None
    if ouverte and dernier:
        ref_client = max((x[0] for x in appels if x[2] == "lie"), default=dernier)
        apres_h = [x for x in sortants if x[0] > ref_client]
        apres_c = [x for x in entrants if x[0] > ref_client]
        email = [a for a in actions if a["qui"] == "hotel" and not faites.get(a["id"]) and a["canal"] in ("email", "sms")]
        if email:
            a = email[0]
            attendu.append({"sens": "sortant", "texte": f"L'hôtel {VERBE_HOTEL_PRESENT.get(a['quoi'], 'donne suite')} "
                            f"{suivi.CANAL_TEXTE.get(a['canal'], '')}".strip(),
                            "etat": "invisible", "detail": "CallPlot ne voit pas les e-mails : à confirmer par l'équipe."})
        elif apres_h:
            x = apres_h[-1]
            ok_ = x[2] == "contact_sortant"
            attendu.append({"sens": "sortant", "texte": "L'hôtel appelle ce numéro", "etat": "fait" if ok_ else "tente",
                            "detail": f"Le {suivi.quand(x[0])}" + (", client joint." if ok_ else ", sans réponse.")})
        else:
            attendu.append({"sens": "sortant", "texte": "L'hôtel appelle ce numéro", "etat": "pas_encore",
                            "detail": f"Pas encore fait depuis le {suivi.quand(ref_client)}."})
        if apres_c:
            x = apres_c[-1]
            decroche = (x[3].get("detail") or {}).get("decroche") if x[2] == "relance" else True
            attendu.append({"sens": "entrant", "texte": "Ce numéro rappelle l'hôtel", "etat": "fait" if decroche else "tente",
                            "detail": f"Le {suivi.quand(x[0])}" + (", décroché." if decroche else ", sans réponse.")})
        else:
            attendu.append({"sens": "entrant", "texte": "Ce numéro rappelle l'hôtel", "etat": "pas_encore",
                            "detail": f"Pas encore depuis le {suivi.quand(ref_client)}."})
        jours = (maintenant.date() - dernier.date()).days
        if all(x["etat"] == "pas_encore" for x in attendu):
            constat = f"Ni l'un ni l'autre ne s'est passé, plus aucun appel {_jours(jours)}."
        elif not any(x["etat"] == "fait" for x in attendu):
            constat = ("Aucun échange depuis le dernier appel, " + ("aujourd'hui." if jours == 0 else "hier." if jours == 1
                                                                     else f"il y a {jours} jours."))
        if dec["etat_apres"] in ("a_traiter", "a_verifier"):
            action = (suivi.ACTION_SUGGEREE.get(dec["regle"]) or "").rstrip(".")
            if action:
                constat = (constat + " " if constat else "") + f"Action proposée : {action[0].lower() + action[1:]}."
        bref.append(f"Depuis le dernier appel, le {suivi.quand(dernier)}, ni l'hôtel ni le client n'ont rappelé."
                    if all(x["etat"] == "pas_encore" for x in attendu) else f"Dernier appel : {suivi.quand(dernier)}.")
    arr = d.get("date_arrivee")
    if arr and ouverte:
        n = (arr - maintenant.date()).days
        if n >= 0:
            bref.append("L'arrivée est prévue " + ("aujourd'hui" if n == 0 else "demain" if n == 1
                                                     else f"le {suivi.jour(arr)}") + ".")
        else:
            bref.append(f"La date d'arrivée, le {suivi.jour(arr)}, est passée.")
    return bref, attendu, constat
