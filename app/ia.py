"""Analyse d'un appel par IA : transcription (Whisper) puis synthèse anonymisée, sujets et langues.

Deux API compatibles OpenAI, Scaleway Generative APIs par défaut (hébergée à Paris) :
  POST {JULIE_IA_TRANSCRIPTION_URL}/audio/transcriptions   (audio → texte, langue détectée)
  POST {JULIE_IA_SYNTHESE_URL}/chat/completions            (texte → synthèse JSON)
Un serveur auto-hébergé exposant les mêmes routes (faster-whisper-server, llama.cpp, vLLM…) se
branche en changeant l'adresse et le modèle dans /etc/julie/julie.env.

Règles de confidentialité : l'audio et la transcription brute ne quittent jamais la mémoire ;
la synthèse renvoyée par le modèle est nettoyée une seconde fois (numéros, e-mails, codes).
L'IA ne calcule aucun chiffre du tableau de bord : elle résume et classe, c'est tout.
"""
import json
import re
from datetime import date, datetime

import httpx

import config

ISSUES = ["Renseigné", "Réservation prise", "Réservation probable", "Problème résolu", "Demande transmise",
          "Rappel nécessaire", "Non résolu", "Autre"]
RESSENTIS = ["Satisfait", "Neutre", "Impatient", "Mécontent"]

# Demandes extraites dans la même passe que la synthèse (contrat « demandes-1 », voir db/0031).
# null = le client ne l'a pas dit (inconnu) ; rien n'est deviné.
SCHEMA_DEMANDES = "demandes-1"
OBJETS = ["nouvelle_reservation", "modification", "annulation", "devis", "information", "reclamation", "indetermine"]
PRESTATIONS = ["hebergement", "seminaire", "groupe", "evenement", "restaurant", "spa", "autre"]
CONCLUSIONS = ["commande_confirmee", "refusee_par_hotel", "declinee_par_client", "reponse_apportee", "action_convenue",
               "issue_inconnue"]
LIENS = ["nouvelle", "suite_de", "incertain"]
QUI = ["hotel", "client", "tiers"]
QUOI = ["rappeler", "envoyer_devis", "envoyer_information", "verifier_disponibilite", "transmettre", "autre"]
CANAUX = ["telephone", "email", "sms"]
UNITES = ["total", "par_nuit", "par_chambre_nuit", "par_personne"]
A_VENDRE = ["hebergement", "seminaire", "groupe", "evenement", "restaurant", "spa", "autre", "rien"]
MAX_DEMANDES = 5

LANGUES = {
    "fr": "Français", "en": "Anglais", "es": "Espagnol", "de": "Allemand", "it": "Italien", "pt": "Portugais",
    "nl": "Néerlandais", "ar": "Arabe", "zh": "Chinois", "ja": "Japonais", "ko": "Coréen", "ru": "Russe",
    "uk": "Ukrainien", "pl": "Polonais", "tr": "Turc", "he": "Hébreu", "el": "Grec", "sv": "Suédois",
    "da": "Danois", "no": "Norvégien", "fi": "Finnois", "cs": "Tchèque", "ro": "Roumain", "hu": "Hongrois",
    "hi": "Hindi", "th": "Thaï", "vi": "Vietnamien", "id": "Indonésien", "ca": "Catalan", "eu": "Basque",
}
# Whisper (API OpenAI ou Scaleway) renvoie parfois le nom anglais de la langue au lieu du code
_NOMS_ANGLAIS = {
    "french": "fr", "english": "en", "spanish": "es", "german": "de", "italian": "it", "portuguese": "pt",
    "dutch": "nl", "arabic": "ar", "chinese": "zh", "japanese": "ja", "korean": "ko", "russian": "ru",
    "ukrainian": "uk", "polish": "pl", "turkish": "tr", "hebrew": "he", "greek": "el", "swedish": "sv",
    "danish": "da", "norwegian": "no", "finnish": "fi", "czech": "cs", "romanian": "ro", "hungarian": "hu",
    "hindi": "hi", "thai": "th", "vietnamese": "vi", "indonesian": "id", "catalan": "ca", "basque": "eu",
}


class ErreurIA(Exception):
    """Échec d'un appel à l'IA. `definitif` = inutile de réessayer (audio vide, refus du contenu…)."""

    def __init__(self, message: str, definitif: bool = False):
        super().__init__(message)
        self.definitif = definitif


def nom_langue(code: str | None) -> str:
    return LANGUES.get(code or "", (code or "Inconnue").upper() if code and len(code) <= 3 else "Inconnue")


def code_langue(v) -> str | None:
    s = str(v or "").strip().lower()
    if not s:
        return None
    if s in _NOMS_ANGLAIS:
        return _NOMS_ANGLAIS[s]
    s = s.split("-")[0].split("_")[0]
    return s if re.fullmatch(r"[a-z]{2}", s) else None


# ----------------------------------------------------------------- anonymisation
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_CHIFFRES = re.compile(r"(?<![\w])(?:\+?\d[\d .\-/]{2,}\d)(?![\w])")
_CODE = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9-]{6,}\b")
_URL = re.compile(r"https?://\S+")


_CHAMBRE = re.compile(r"\b(chambres?|room|suite)\s*(?:n[°o]\.?|num[ée]ro)?\s*\d{1,4}\b", re.I)


def anonymiser(texte: str) -> str:
    """Filet de sécurité après le modèle : e-mails, adresses web, numéros (téléphone, carte, chambre,
    réservation) et codes alphanumériques sont masqués. Les années et les petits nombres restent."""
    t = _EMAIL.sub("[masqué]", texte or "")
    t = _CHAMBRE.sub(lambda m: m.group(1) + " [masqué]", t)
    t = _URL.sub("[masqué]", t)

    def chiffres(m):
        brut = m.group(0)
        n = re.sub(r"\D", "", brut)
        if len(n) < 4 or (len(n) == 4 and re.fullmatch(r"(19|20)\d\d", n) and brut.strip() == n):
            return brut
        if re.fullmatch(r"\d{1,2}[/.]\d{1,2}([/.]\d{2,4})?", brut.strip()):   # date
            return brut
        return "[masqué]"
    t = _CHIFFRES.sub(chiffres, t)
    t = _CODE.sub("[masqué]", t)
    return re.sub(r"(\[masqué\][\s,]*){2,}", "[masqué] ", t).strip()


# ----------------------------------------------------------------- transcription
def _entetes(cle: str) -> dict:
    return {"Authorization": f"Bearer {cle}"} if cle else {}


def _detail_erreur(r) -> str:
    """Le motif donné par le service (« audio trop court », « format non pris en charge »…), sans chiffres
    longs, pour comprendre un refus sans rien garder de l'appel."""
    try:
        corps = r.json()
        e = corps.get("error") if isinstance(corps, dict) else None
        texte = (e.get("message") if isinstance(e, dict) else e) or corps.get("detail") or corps.get("message")
    except (ValueError, AttributeError):
        texte = r.text
    texte = re.sub(r"\d{5,}", "…", str(texte or "")).strip()
    return texte[:160]


def transcrire(audio: bytes, mime: str, http: httpx.Client | None = None) -> dict:
    """Audio en mémoire → {"texte", "langue" (code ISO ou None), "duree" (s ou None)}."""
    nom = "appel.wav" if mime == "audio/wav" else "appel.mp3"
    client = http or httpx.Client(timeout=300)
    try:
        for format_ in ("verbose_json", "json"):
            try:
                r = client.post(f"{config.IA_TRANSCRIPTION_URL}/audio/transcriptions",
                                headers=_entetes(config.IA_CLE),
                                data={"model": config.IA_TRANSCRIPTION_MODELE, "response_format": format_,
                                      "temperature": "0"},
                                files={"file": (nom, audio, mime)})
            except httpx.HTTPError as e:
                raise ErreurIA(f"Service de transcription injoignable ({type(e).__name__}).") from None
            if r.status_code == 400 and format_ == "verbose_json":
                continue                             # serveur qui ne connaît que le format simple
            break
    finally:
        if http is None:
            client.close()
    if r.status_code in (401, 403):
        raise ErreurIA("Clé IA refusée par le service de transcription.")
    if r.status_code == 413:
        raise ErreurIA("Enregistrement trop long pour le service de transcription.", definitif=True)
    if r.status_code >= 400:
        detail = _detail_erreur(r)
        raise ErreurIA(f"Transcription refusée (HTTP {r.status_code})" + (f" : {detail}" if detail else "."),
                       definitif=r.status_code in (400, 415, 422))
    try:
        corps = r.json()
    except ValueError:
        raise ErreurIA("Réponse illisible du service de transcription.") from None
    try:
        duree = int(round(float(corps.get("duration"))))
    except (TypeError, ValueError):
        duree = None
    return {"texte": (corps.get("text") or "").strip(), "langue": code_langue(corps.get("language")), "duree": duree}


# ----------------------------------------------------------------- synthèse
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["resume", "issue", "ressenti", "a_rappeler", "suivi", "suivi_service", "contexte", "langue", "langues",
                 "sujets", "chambre"],
    "properties": {
        "resume": {"type": "string", "description": "2 ou 3 phrases, anonymisées"},
        "issue": {"type": "string", "enum": ISSUES},
        "ressenti": {"type": ["string", "null"], "enum": [*RESSENTIS, None]},
        "a_rappeler": {"type": "boolean", "description": "quelqu'un de l'organisation doit-il recontacter le client"},
        "suivi": {"type": ["string", "null"], "description": "ce qu'il reste à faire, une phrase courte, anonymisée"},
        "suivi_service": {"type": ["string", "null"], "description": "service qui doit s'en charger, si on le sait"},
        "contexte": {"type": ["string", "null"],
                     "description": "lien avec les appels précédents du même client, une phrase, anonymisée"},
        "langue": {"type": "string", "description": "langue principale du client, code ISO 639-1"},
        "chambre": {"type": ["string", "null"], "description": "numéro de chambre cité, appel d'une chambre seulement"},
        "langues": {"type": "array", "items": {"type": "string"}, "description": "toutes les langues parlées, codes ISO"},
        "sujets": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["code", "libelle", "service", "reformulation", "repondu"],
            "properties": {
                "code": {"type": "string", "description": "code du catalogue, ou 'nouveau'"},
                "libelle": {"type": "string", "description": "libellé court et général du sujet"},
                "service": {"type": ["string", "null"], "description": "service qui a traité la question"},
                "reformulation": {"type": "string", "description": "la question reformulée, anonymisée"},
                "repondu": {"type": "boolean", "description": "le client a-t-il obtenu une réponse"},
            }}},
        "demandes": {"type": "array", "description": "chaque besoin identifiable du client, au plus 5", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["lien", "lien_demande_id", "lien_raison", "objet", "prestation", "service", "date_arrivee",
                         "date_depart", "chambres", "nuits", "participants", "montant_annonce", "montant_unite",
                         "reference", "conclusion", "client_relance", "actions", "justification", "etape",
                         "sejour_reserve", "a_vendre"],
            "properties": {
                "lien": {"type": "string", "enum": LIENS},
                "lien_demande_id": {"type": ["integer", "null"], "description": "id pris dans demandes_precedentes si suite_de"},
                "lien_raison": {"type": ["string", "null"], "description": "ce qui prouve que c'est la même demande"},
                "objet": {"type": "string", "enum": OBJETS},
                "prestation": {"type": ["string", "null"], "enum": [*PRESTATIONS, None]},
                "service": {"type": ["string", "null"]},
                "date_arrivee": {"type": ["string", "null"], "description": "AAAA-MM-JJ"},
                "date_depart": {"type": ["string", "null"], "description": "AAAA-MM-JJ"},
                "chambres": {"type": ["integer", "null"]},
                "nuits": {"type": ["integer", "null"]},
                "participants": {"type": ["integer", "null"]},
                "montant_annonce": {"type": ["number", "null"]},
                "montant_unite": {"type": ["string", "null"], "enum": [*UNITES, None]},
                "reference": {"type": ["string", "null"], "description": "numéro de devis ou de réservation cité"},
                "conclusion": {"type": "string", "enum": CONCLUSIONS},
                "client_relance": {"type": "boolean"},
                "actions": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["qui", "quoi", "canal", "echeance", "echeance_heure", "echeance_texte", "service"],
                    "properties": {
                        "qui": {"type": ["string", "null"], "enum": [*QUI, None]},
                        "quoi": {"type": "string", "enum": QUOI},
                        "canal": {"type": ["string", "null"], "enum": [*CANAUX, None]},
                        "echeance": {"type": ["string", "null"], "description": "AAAA-MM-JJ"},
                        "echeance_heure": {"type": ["string", "null"], "description": "HH:MM"},
                        "echeance_texte": {"type": ["string", "null"], "description": "les mots employés"},
                        "service": {"type": ["string", "null"]},
                    }}},
                "justification": {"type": "string", "description": "reformulation fidèle et anonymisée, 200 caractères"},
                "etape": {"type": ["integer", "null"]},
                "sejour_reserve": {"type": ["string", "null"], "enum": ["oui", "non", None],
                                   "description": "le client a-t-il déjà une réservation d'hébergement pour ce séjour"},
                "a_vendre": {"type": ["string", "null"], "enum": [*A_VENDRE, None],
                             "description": "ce que l'organisation peut encore vendre grâce à cette demande"},
            }}},
    },
}

SYSTEME = """Tu analyses la transcription automatique d'un appel téléphonique reçu ou passé par une organisation
(entreprise, hôtel, cabinet, mairie, commerce…).
La transcription peut contenir des erreurs de reconnaissance : interprète avec bon sens.

« appel » dit qui appelle. Un appel « interne » est un échange entre deux membres du personnel (par exemple la
réception qui appelle la réservation, ou un téléphone de chambre) : il n'y a pas de client au téléphone, n'écris
jamais « le client » pour un membre du personnel. Désigne les interlocuteurs par leur service d'après « appelant » et
« parcours » (« la réception demande à la réservation… »), et parle du client seulement s'il est le sujet de
l'échange. Pour un échange interne, ressenti = null. Dans « parcours », une étape « menu vocal » est une voix
automatique : personne n'y parle.

Tu produis un objet JSON :
- resume : 2 ou 3 phrases en français qui disent ce que voulait le client et ce qui a été fait.
- issue : le résultat de l'appel, une valeur de la liste imposée. « Réservation prise » : la réservation est
  faite pendant l'appel. « Réservation probable » : le client annonce qu'il va réserver ou se montre décidé.
  « Problème résolu » : une réclamation ou une difficulté a été réglée pendant l'appel.
- ressenti : l'humeur du client à la fin de l'appel (Satisfait, Neutre, Impatient, Mécontent), d'après ses
  mots et son ton tels que la transcription les laisse voir ; null si on ne peut pas en juger.
- a_rappeler : true si quelqu'un de l'organisation doit recontacter le client (promesse de rappel, réponse
  attendue, demande non traitée). suivi : ce qu'il reste à faire, en une phrase courte (null sinon).
  suivi_service : le service qui doit s'en charger s'il est nommé ou évident (null sinon).
- contexte : si « appels_precedents » n'est pas vide, une phrase qui relie cet appel aux précédents du même
  client (« Relance de sa demande de facture du 12/12, toujours en attente. », « Rappelle après un appel
  manqué ce matin. ») ; null s'il n'y a pas de lien utile ou pas d'appel précédent. Les dates sont autorisées.
- langue : la langue principale parlée par le client (code ISO 639-1 : fr, en, es, de, it…).
- langues : toutes les langues parlées pendant l'appel, par le client ou le personnel (codes ISO).
- sujets : chaque question ou demande distincte du client (au plus 5). Pour chacune : le code du
  catalogue s'il correspond, sinon "nouveau" avec un libellé court et général, réutilisable pour
  d'autres appels (« Horaires du restaurant », pas « Le client veut savoir si le restaurant ouvre lundi ») ;
  le service qui a traité la question d'après le parcours (null si inconnu) ; une reformulation
  courte et anonymisée de la question ; repondu = true si le client a obtenu une réponse.
- chambre : seulement si « appel.type » vaut « chambre » (un client déjà à l'hôtel appelle depuis sa chambre) et
  que le numéro de sa chambre est dit : ce numéro, tel quel. null dans tous les autres cas. Il n'apparaît jamais
  dans les autres champs.
- demandes : les besoins du client (au plus 5), même si l'appel s'est bien passé : une réservation, une
  modification, une annulation, un devis, une information, une réclamation. Une seule demande par séjour :
  les questions sur un même séjour (navette, petit déjeuner, spa, restaurant pendant ce séjour) forment UNE
  demande, sauf si le client veut acheter quelque chose de distinct (un séminaire, un événement, un autre
  séjour). [] pour un échange interne, un appel d'une chambre, ou une conversation sans besoin. Pour chacune, des faits
  simples, et null pour tout ce qui n'a pas été dit (ne devine jamais) :
  - objet ; prestation (hebergement, seminaire, groupe, evenement, restaurant, spa, autre) ; service concerné.
  - date_arrivee, date_depart (AAAA-MM-JJ, calculées à partir de « appel.date » quand le client dit « samedi »
    ou « le 12 mars ») ; chambres, nuits, participants ; montant_annonce avec son unité (total, par_nuit,
    par_chambre_nuit, par_personne) ; reference : un numéro de devis ou de réservation s'il est cité (il ne
    sera jamais affiché).
  - conclusion : commande_confirmee (réservation ou commande faite pendant l'appel), refusee_par_hotel (complet,
    impossible), declinee_par_client (le client renonce), reponse_apportee (information donnée, rien à faire
    ensuite), action_convenue (quelqu'un doit faire quelque chose ensuite), issue_inconnue (l'appel ne permet
    pas de le savoir, par exemple il est coupé).
  - client_relance : true si le client dit attendre encore quelque chose qu'on lui avait promis.
  - actions : ce qui a été convenu, avec qui le fait. « Je vous rappelle » dit par l'hôtel : qui = hotel ;
    « je vous rappellerai » dit par le client : qui = client. quoi (rappeler, envoyer_devis,
    envoyer_information, verifier_disponibilite, transmettre, autre), canal (telephone, email, sms),
    echeance (AAAA-MM-JJ) et echeance_heure (HH:MM) seulement si une échéance a été dite, echeance_texte = les
    mots employés (« d'ici mercredi »).
  - lien : si « demandes_precedentes » contient la même demande (même séjour, même groupe, même devis),
    suite_de avec son id dans lien_demande_id et, dans lien_raison, ce qui le montre (mêmes dates, même
    taille, même référence). nouvelle si c'est une autre demande. incertain si tu ne peux pas trancher, par
    exemple « c'est réservé » sans précision alors que plusieurs demandes sont possibles.
  - justification : une phrase fidèle à ce qui a été dit, anonymisée (au plus 200 caractères).
  - etape : l'étape du parcours où la demande a été exprimée, si on le sait.
  - sejour_reserve : « oui » si le client dit avoir déjà réservé son hébergement pour ce séjour (il appelle
    pour une question sur sa réservation, il est déjà client), « non » s'il cherche à réserver ou se renseigne
    avant de réserver, null si on ne peut pas le savoir.
  - a_vendre : ce que l'organisation peut encore vendre grâce à cette demande : hebergement (une réservation de
    chambres pas encore faite), seminaire, groupe, evenement, restaurant, spa, autre ; « rien » si c'est une
    question pratique, une réclamation ou un service sans vente possible. Un client déjà réservé qui veut un
    soin ou une table : spa ou restaurant, jamais hebergement.

Anonymisation obligatoire, dans resume, reformulation, suivi, contexte, justification, lien_raison et
echeance_texte : n'écris jamais de nom de personne, de
numéro de téléphone, d'e-mail, d'adresse postale, de numéro de chambre (seul le champ « chambre » le porte), de
réservation, de carte
bancaire, de dossier ou de document. Écris « le client », « la cliente », « un membre du personnel », « une
réservation ». Les dates, horaires, prix et nombres de nuits ou de personnes sont autorisés.

N'invente rien. Si la transcription est vide ou inintelligible, resume = « Conversation inaudible
ou trop courte. », issue = « Autre », ressenti = null, a_rappeler = false, sujets = [], demandes = []. Ne relève pas
les formules de politesse."""


def _extraire_json(texte: str) -> dict:
    texte = (texte or "").strip()
    texte = re.sub(r"^```(?:json)?\s*|\s*```$", "", texte)
    try:
        return json.loads(texte)
    except ValueError:
        m = re.search(r"\{.*\}", texte, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise ErreurIA("La synthèse renvoyée n'est pas un JSON valide.")


def _date(v):
    """AAAA-MM-JJ plausible (pas plus de 3 ans d'écart avec aujourd'hui), sinon None."""
    try:
        d = datetime.strptime(str(v or "").strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return d if abs((d - date.today()).days) <= 3 * 366 else None


def _heure(v):
    m = re.fullmatch(r"([01]?\d|2[0-3])[:h]([0-5]\d)", str(v or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def _entier(v, maxi):
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= maxi and float(v) == n else None


def _montant(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        n = round(float(v), 2)
    except (TypeError, ValueError):
        return None
    return n if 0 < n < 10_000_000 else None


def _parmi(v, valeurs):
    return v if v in valeurs else None


def _texte(v, n):
    return re.sub(r"\s+", " ", anonymiser(str(v or ""))).strip()[:n] or None


def valider_demandes(brut, candidats: set[int] = frozenset()) -> list[dict]:
    """Nettoie les demandes renvoyées par le modèle : valeurs permises, null pour ce qui n'est pas sûr, textes
    anonymisés. Un lien vers une demande qui n'était pas proposée au modèle devient « incertain »."""
    res = []
    for d in (brut if isinstance(brut, list) else [])[:MAX_DEMANDES]:
        if not isinstance(d, dict) or d.get("objet") not in OBJETS:
            continue
        justification = _texte(d.get("justification"), 200)
        if not justification:
            continue
        lien, lien_id = (d.get("lien") if d.get("lien") in LIENS else "incertain"), None
        if lien == "suite_de":
            lien_id = _entier(d.get("lien_demande_id"), 2**62)
            if lien_id is None or lien_id not in candidats:
                lien, lien_id = "incertain", None
        arrivee, depart = _date(d.get("date_arrivee")), _date(d.get("date_depart"))
        if arrivee and depart and depart < arrivee:
            depart = None
        actions = []
        for a in (d.get("actions") if isinstance(d.get("actions"), list) else [])[:5]:
            if not isinstance(a, dict) or a.get("quoi") not in QUOI:
                continue
            actions.append({"qui": _parmi(a.get("qui"), QUI), "quoi": a["quoi"], "canal": _parmi(a.get("canal"), CANAUX),
                            "echeance": _date(a.get("echeance")), "echeance_heure": _heure(a.get("echeance_heure")),
                            "echeance_texte": _texte(a.get("echeance_texte"), 80), "service": _texte(a.get("service"), 80)})
        conclusion = d.get("conclusion") if d.get("conclusion") in CONCLUSIONS else "issue_inconnue"
        reference = re.sub(r"[^0-9A-Za-z]", "", str(d.get("reference") or "")).upper()
        montant = _montant(d.get("montant_annonce"))
        res.append({
            "lien": lien, "lien_demande_id": lien_id, "lien_raison": _texte(d.get("lien_raison"), 200) if lien != "nouvelle" else None,
            "objet": d["objet"], "prestation": _parmi(d.get("prestation"), PRESTATIONS), "service": _texte(d.get("service"), 80),
            "date_arrivee": arrivee, "date_depart": depart, "chambres": _entier(d.get("chambres"), 1000),
            "nuits": _entier(d.get("nuits"), 365), "participants": _entier(d.get("participants"), 10000),
            "montant_annonce": montant, "montant_unite": _parmi(d.get("montant_unite"), UNITES) if montant else None,
            "reference": reference if 4 <= len(reference) <= 40 else None,   # gardé en mémoire, puis haché (audio.py)
            "conclusion": conclusion, "client_relance": d.get("client_relance") is True, "actions": actions,
            "justification": justification, "etape": _entier(d.get("etape"), 100),
            "sejour_reserve": _parmi(d.get("sejour_reserve"), ("oui", "non")), "a_vendre": _parmi(d.get("a_vendre"), A_VENDRE)})
    return res


def valider(brut: dict, transcription_langue: str | None = None, candidats: set[int] = frozenset()) -> dict:
    """Nettoie la réponse du modèle : types, valeurs autorisées, longueurs, anonymisation."""
    if not isinstance(brut, dict):
        raise ErreurIA("Synthèse vide.")
    resume = anonymiser(str(brut.get("resume") or "").strip())[:700]
    if not resume:
        raise ErreurIA("Synthèse vide.")
    issue = brut.get("issue") if brut.get("issue") in ISSUES else "Autre"
    ressenti = brut.get("ressenti") if brut.get("ressenti") in RESSENTIS else None
    a_rappeler = brut.get("a_rappeler") is True or issue == "Rappel nécessaire"
    court = lambda k, n: (re.sub(r"\s+", " ", anonymiser(str(brut.get(k) or ""))).strip()[:n] or None)
    suivi, suivi_service, contexte = court("suivi", 200), court("suivi_service", 80), court("contexte", 300)
    langue = code_langue(brut.get("langue")) or transcription_langue
    langues = []
    for l in [langue, *(brut.get("langues") or [])]:
        c = code_langue(l)
        if c and c not in langues:
            langues.append(c)
    sujets, vus = [], set()
    for s in (brut.get("sujets") or [])[:5]:
        if not isinstance(s, dict):
            continue
        libelle = re.sub(r"\s+", " ", anonymiser(str(s.get("libelle") or "")).strip())[:80]
        code = str(s.get("code") or "nouveau").strip()[:60]
        if not libelle and code == "nouveau":
            continue
        cle = (code, libelle.lower())
        if cle in vus:
            continue
        vus.add(cle)
        service = s.get("service")
        sujets.append({"code": code, "libelle": libelle, "service": str(service)[:80] if service else None,
                       "reformulation": anonymiser(str(s.get("reformulation") or "")).strip()[:300],
                       "repondu": s.get("repondu") if isinstance(s.get("repondu"), bool) else None})
    return {"resume": resume, "issue": issue, "ressenti": ressenti, "a_rappeler": a_rappeler,
            "suivi": suivi if a_rappeler else None, "suivi_service": suivi_service if a_rappeler else None,
            "contexte": contexte, "langue": langue, "langues": langues, "sujets": sujets,
            "chambre": (re.sub(r"[^0-9A-Za-z-]", "", str(brut.get("chambre") or ""))[:8] or None),
            "demandes": valider_demandes(brut.get("demandes"), candidats)}


def synthetiser(transcription: str, parcours: list[dict], catalogue: list[dict],
                langue_detectee: str | None = None, http: httpx.Client | None = None,
                precedents: list[dict] | None = None, appel: dict | None = None,
                demandes_precedentes: list[dict] | None = None) -> dict:
    """Transcription + parcours de l'appel + catalogue de sujets + appels précédents du même client
    + demandes déjà extraites de ses appels précédents (candidates à un rapprochement)
    → synthèse validée et anonymisée, avec ses demandes et les jetons consommés (`jetons_entree`, `jetons_sortie`)."""
    demandes_precedentes = (demandes_precedentes or [])[:10]
    contenu = json.dumps({
        "catalogue": [{"code": c["code"], "libelle": c["libelle"]} for c in catalogue[:120]],
        "appel": appel or {"type": "entrant", "appelant": "client ou correspondant extérieur"},
        "parcours": parcours,
        "appels_precedents": (precedents or [])[:5],
        "demandes_precedentes": demandes_precedentes,
        "langue_detectee": langue_detectee,
        "transcription": transcription[:30000],
    }, ensure_ascii=False)
    corps = {"model": config.IA_SYNTHESE_MODELE, "temperature": 0.1, "max_tokens": 3000,
             "messages": [{"role": "system", "content": SYSTEME}, {"role": "user", "content": contenu}]}
    client = http or httpx.Client(timeout=180)
    try:
        r = None
        for format_ in ({"type": "json_schema", "json_schema": {"name": "synthese_appel", "strict": True, "schema": SCHEMA}},
                        {"type": "json_object"}, None):
            if format_:
                corps["response_format"] = format_
            else:
                corps.pop("response_format", None)
            try:
                r = client.post(f"{config.IA_SYNTHESE_URL}/chat/completions", headers=_entetes(config.IA_SYNTHESE_CLE),
                                json=corps)
            except httpx.HTTPError as e:
                raise ErreurIA(f"Service de synthèse injoignable ({type(e).__name__}).") from None
            if r.status_code not in (400, 422):      # format de réponse non pris en charge : on simplifie
                break
    finally:
        if http is None:
            client.close()
    if r.status_code in (401, 403):
        raise ErreurIA("Clé IA refusée par le service de synthèse.")
    if r.status_code >= 400:
        raise ErreurIA(f"Synthèse refusée (HTTP {r.status_code}).")
    try:
        rep = r.json()
        texte = rep["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ErreurIA("Réponse illisible du service de synthèse.") from None
    res = valider(_extraire_json(texte), langue_detectee, {d["id"] for d in demandes_precedentes if "id" in d})
    usage = rep.get("usage") or {}
    res["jetons_entree"] = int(usage.get("prompt_tokens") or 0)
    res["jetons_sortie"] = int(usage.get("completion_tokens") or 0)
    return res


def cout(secondes_audio: int, jetons_entree: int, jetons_sortie: int) -> float:
    """Coût estimé en euros HT, d'après les prix de config (Scaleway par défaut)."""
    return round(secondes_audio / 60 * config.IA_PRIX_MINUTE
                 + jetons_entree / 1e6 * config.IA_PRIX_MTOK_ENTREE
                 + jetons_sortie / 1e6 * config.IA_PRIX_MTOK_SORTIE, 5)
