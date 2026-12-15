"""Générateur d'analyses : répond à une demande écrite par l'utilisateur à partir des données calculées.

Même API que les synthèses d'appels (Scaleway Generative APIs, hébergée en UE ; voir ia.py). Le modèle reçoit
la demande, la période, les chiffres calculés par CallPlot (stats.py, comptes_rendus.construire) et les synthèses
d'appels déjà anonymisées, jamais l'audio, les transcriptions ni les numéros. Il ne calcule rien : il lit
les chiffres fournis, les commente et répond à la demande. Le texte rendu est nettoyé une seconde fois.
"""
import json

import httpx

import config
import ia

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["titre", "resume", "sections", "recommandations", "graphiques"],
    "properties": {
        "titre": {"type": "string", "description": "titre court de l'analyse"},
        "resume": {"type": "string", "description": "réponse directe à la demande, 2 à 4 phrases"},
        "sections": {"type": "array", "maxItems": 8, "items": {
            "type": "object", "additionalProperties": False, "required": ["titre", "texte", "points"],
            "properties": {"titre": {"type": "string"}, "texte": {"type": "string"},
                           "points": {"type": "array", "maxItems": 8, "items": {"type": "string"}}}}},
        "recommandations": {"type": "array", "maxItems": 5, "items": {"type": "string"}},
        "graphiques": {"type": "array", "maxItems": 5, "items": {
            "type": "object", "additionalProperties": False, "required": ["cle", "commentaire"],
            "properties": {"cle": {"type": "string", "description": "une clé de graphiques_disponibles"},
                           "commentaire": {"type": "string", "description": "ce que montre le graphique, une phrase"}}}},
    },
}

SYSTEME = """Tu es l'analyste de CallPlot, un service qui mesure l'activité téléphonique d'une organisation
(entreprise, hôtel, cabinet, mairie, commerce…). On te donne une demande écrite par un responsable, la période
étudiée, des chiffres déjà calculés et des synthèses d'appels anonymisées.

Réponds en français, à la demande et seulement à elle, dans un objet JSON :
- titre : titre court de l'analyse ;
- resume : la réponse directe, en 2 à 4 phrases ;
- sections : 1 à 8 parties, chacune avec un titre, un court texte et des points clés ;
- recommandations : 0 à 5 actions concrètes, si les données les justifient ;
- graphiques : 1 à 5 graphiques utiles pour répondre, choisis uniquement parmi graphiques_disponibles
  (par leur clé), chacun avec une phrase qui dit ce qu'il montre. Les graphiques sont dessinés par CallPlot
  à partir des vraies données : tu ne fournis pas de valeurs.

« bilan_detaille » contient les chiffres fins calculés par CallPlot : volumes et attentes par service, jour et heure
(créneaux d'attente longue et d'abandon), transferts comparés aux appels directs du même créneau (attente après
transfert et temps total depuis le début de l'appel), sujets et langues par service et créneaux où une langue est
sur-représentée, demandes non résolues au premier échange (prises en charge par un autre service, client qui a
rappelé, exemples anonymisés), files d'attente et menu vocal, vacances scolaires (appels par jour pendant et hors
vacances, mêmes vacances l'année précédente) et même période un an avant. Ses « definitions » disent comment chaque
chiffre est compté : appuie-toi dessus, et signale quand une partie est vide ou indisponible (et pourquoi).

Le document est lu par un responsable pressé : sois synthétique.
- « lecture_calculee » donne le verdict calculé par CallPlot à partir de l'habitude (périodes précédentes) et des
  objectifs, les problèmes déjà repérés (ils seront illustrés par CallPlot) et ce qui va bien. Ne le contredis pas.
- Quand tout va bien, dis-le simplement et clairement dans le résumé, sans chercher de problème.
- resume : réponds d'abord à la question posée, en 2 à 3 phrases.
- sections : 1 à 3 au plus, courtes (2 à 3 phrases, 3 points au plus), seulement ce qui aide à répondre.
- recommandations : une seule action concrète si les données la justifient (la plus utile), sinon aucune.
- graphiques : 0 à 2, seulement s'ils aident à répondre à la question ; les problèmes repérés ont déjà le leur.

Règles :
- Utilise uniquement les chiffres fournis : ne calcule pas de nouveaux totaux, n'invente aucune donnée.
  Si une information demandée n'est pas dans les données, dis-le simplement.
- Compare à la période précédente quand l'écart est fourni et significatif.
- Écris pour un responsable non technicien : phrases courtes, pas de jargon.
- N'écris jamais de nom de personne, de numéro de téléphone, d'e-mail ni d'identifiant de réservation.

Conversation : si « echanges_precedents » est fourni, la personne précise ou prolonge sa demande. Réponds à la
nouvelle demande en tenant compte des échanges précédents, et rends une analyse complète et à jour (pas
seulement la différence)."""

MAX_SYNTHESES = 80


def donnees_pour_ia(cr: dict, syntheses: list[dict]) -> dict:
    """Ce que voit le modèle : chiffres du compte rendu et synthèses anonymisées (pas d'empreinte d'appelant)."""
    from comptes_rendus import GRAPHIQUES, graphiques_disponibles
    disponibles = graphiques_disponibles(cr)
    return {
        "organisation": cr["organisation"], "periode": cr["periode"], "objectif_decroche_pct": cr["objectif"],
        "telephones_cibles": cr.get("cibles") or "tous",
        "chiffres_cles": [{"nom": t["nom"], "valeur": t["texte"], "evolution_vs_periode_precedente":
                           (f"{t['ev']:+d}{' points' if t.get('points') else ' %'}" if t.get("ev") is not None else None)}
                          for t in cr["tuiles"]],
        "lecture_calculee": {
            "verdict": cr["synthese"]["verdict"], "conseil": cr["synthese"]["conseil"], "verifie": cr["synthese"]["verifie"],
            "problemes": [{k: p[k] for k in ("niveau", "titre", "texte")} for p in cr["synthese"]["problemes"]],
            "reperes": {i["nom"]: {"valeur": i["texte"], "habituel": i["habituel"], "etat": i["etat"]}
                        for i in cr["synthese"]["indicateurs"]}} if cr.get("synthese") else None,
        "par_telephone": cr["telephones"], "transferts": cr["transferts"], "creneaux_appels_manques": cr["creneaux"],
        "conversations_analysees": cr["conversations"], "points_d_attention_calcules": cr["points"],
        "bilan_detaille": cr.get("bilan"),
        "syntheses_d_appels": syntheses[:MAX_SYNTHESES],
        "graphiques_disponibles": {k: GRAPHIQUES[k] for k in disponibles},
    }


def valider(brut: dict) -> dict:
    if not isinstance(brut, dict):
        raise ia.ErreurIA("Analyse vide.")
    net = lambda t, n: ia.anonymiser(str(t or "").strip())[:n]
    sections = []
    for s in (brut.get("sections") or [])[:8]:
        if isinstance(s, dict) and (s.get("titre") or s.get("texte")):
            sections.append({"titre": net(s.get("titre"), 120), "texte": net(s.get("texte"), 2500),
                             "points": [net(p, 400) for p in (s.get("points") or [])[:8] if str(p).strip()]})
    graphiques, vus = [], set()
    for g in (brut.get("graphiques") or [])[:5]:
        if isinstance(g, dict) and isinstance(g.get("cle"), str) and g["cle"] not in vus:
            vus.add(g["cle"])
            graphiques.append({"cle": g["cle"][:30], "commentaire": net(g.get("commentaire"), 300)})
    res = {"titre": net(brut.get("titre"), 140) or "Analyse", "resume": net(brut.get("resume"), 1500), "graphiques": graphiques,
           "sections": sections, "recommandations": [net(r, 400) for r in (brut.get("recommandations") or [])[:5]
                                                     if str(r).strip()]}
    if not res["resume"] and not sections:
        raise ia.ErreurIA("Analyse vide.")
    return res


def analyser(demande: str, donnees: dict, http: httpx.Client | None = None, echanges: list | None = None) -> dict:
    """Demande + données → analyse validée, avec `jetons_entree`, `jetons_sortie` et `cout`.
    echanges : [{"demande", "reponse"}] des tours précédents d'une conversation (Nouvelle analyse)."""
    if not config.IA_ACTIVE:
        raise ia.ErreurIA("Le générateur d'analyses n'est pas configuré sur le serveur (clé IA manquante).", True)
    message = {"demande": demande[:2000], "donnees": donnees}
    if echanges:
        message["echanges_precedents"] = [{"demande": str(e.get("demande") or "")[:2000],
                                           "reponse": str(e.get("reponse") or "")[:1500]} for e in echanges[-6:]]
    contenu = json.dumps(message, ensure_ascii=False, default=str)
    corps = {"model": config.IA_SYNTHESE_MODELE, "temperature": 0.2, "max_tokens": 4000,
             "messages": [{"role": "system", "content": SYSTEME}, {"role": "user", "content": contenu}]}
    client = http or httpx.Client(timeout=240)
    try:
        r = None
        for format_ in ({"type": "json_schema", "json_schema": {"name": "analyse", "strict": True, "schema": SCHEMA}},
                        {"type": "json_object"}, None):
            if format_:
                corps["response_format"] = format_
            else:
                corps.pop("response_format", None)
            try:
                r = client.post(f"{config.IA_SYNTHESE_URL}/chat/completions", headers=ia._entetes(config.IA_SYNTHESE_CLE),
                                json=corps)
            except httpx.HTTPError as e:
                raise ia.ErreurIA(f"Générateur d'analyses injoignable ({type(e).__name__}).") from None
            if r.status_code not in (400, 422):
                break
    finally:
        if http is None:
            client.close()
    if r.status_code in (401, 403):
        raise ia.ErreurIA("Clé IA refusée par le générateur d'analyses.", True)
    if r.status_code >= 400:
        raise ia.ErreurIA(f"Analyse refusée par le service IA (HTTP {r.status_code}).")
    try:
        rep = r.json()
        texte = rep["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ia.ErreurIA("Réponse illisible du générateur d'analyses.") from None
    res = valider(ia._extraire_json(texte))
    usage = rep.get("usage") or {}
    res["jetons_entree"] = int(usage.get("prompt_tokens") or 0)
    res["jetons_sortie"] = int(usage.get("completion_tokens") or 0)
    res["cout"] = ia.cout(0, res["jetons_entree"], res["jetons_sortie"])
    return res
