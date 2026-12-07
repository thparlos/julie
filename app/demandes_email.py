"""Analyses demandées par e-mail : on écrit à rapport@callplot.io, le texte de l'e-mail est la demande, et le PDF
de l'analyse revient à l'expéditeur et aux personnes mises en copie.

Toutes les minutes, la boîte est relevée en IMAP (messages des 3 derniers jours, chacun traité une seule fois grâce
à la table demandes_email : lire la boîte dans un webmail ne gêne donc pas). Pour chaque e-mail :

1. Réponses automatiques, rebonds et listes de diffusion sont ignorés (pas de boucle entre robots).
2. L'adresse de l'expéditeur doit être prouvée : signature DKIM valide d'un domaine aligné sur l'adresse « From »
   (ce que vérifie DMARC), ou, si JULIE_RAPPORT_AUTH_SERVEUR est réglé, le résultat « dmarc=pass » écrit par le
   serveur de réception de confiance. Sans preuve, l'e-mail peut être une usurpation : aucune donnée n'est envoyée.
3. L'expéditeur doit avoir un compte vérifié et le rôle Consultation (ou Administration) sur l'organisation. S'il en
   a plusieurs, le nom de l'organisation doit figurer dans l'objet (ou le texte) ; sinon on lui répond avec la liste.
4. La période s'écrit dans la demande comme dans une Nouvelle analyse (« du 1er juillet au 5 décembre »,
   « pendant les vacances de la Toussaint »), sinon les 7 derniers jours. Forfait et suspension sont respectés.
5. Le PDF part à l'expéditeur et aux autres destinataires (À et Cc), 10 au plus, selon JULIE_RAPPORT_COPIE :
   « tous » (par défaut), « membres » (seulement les membres de l'organisation) ou « admin » (externes seulement si
   l'expéditeur a le rôle Administration).
"""
import hashlib
import html
import imaplib
import logging
import re
import ssl
import threading
import unicodedata
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.utils import getaddresses, parseaddr

import config
import db
import emails

log = logging.getLogger("julie.demandes_email")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_COPIES = 10
TAILLE_MAX = 10 * 1024 * 1024
_dnsfunc = None          # remplacé dans les tests (clé DKIM fictive) ; None = vraie résolution DNS


# ----------------------------------------------------------------- lecture de l'e-mail
def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def adresse(valeur) -> str:
    a = parseaddr(str(valeur or ""))[1].strip().lower()
    return a if EMAIL_RE.match(a) else ""


def domaine(a: str) -> str:
    return a.rsplit("@", 1)[-1].lower().rstrip(".") if "@" in a else ""


def aligne(d: str, dom: str) -> bool:
    """Alignement souple de DMARC : même domaine, ou l'un est un sous-domaine de l'autre."""
    d, dom = d.lower().rstrip("."), dom.lower().rstrip(".")
    return bool(d and dom) and (d == dom or dom.endswith("." + d) or d.endswith("." + dom))


def automatique(msg) -> str | None:
    """Raison d'ignorer un e-mail envoyé par un robot, None pour un e-mail écrit par une personne."""
    if (msg.get("Auto-Submitted") or "no").strip().lower() != "no":
        return "réponse automatique"
    if (msg.get("Precedence") or "").strip().lower() in ("bulk", "junk", "list", "auto_reply"):
        return "envoi en nombre"
    if msg.get("List-Id") or msg.get("List-Unsubscribe"):
        return "liste de diffusion"
    if msg.get("X-Autoreply") or msg.get("X-Autorespond") or msg.get("X-Auto-Response-Suppress", "").lower() in ("all", "oof"):
        return "réponse automatique"
    if (msg.get("Return-Path") or "").strip() == "<>":
        return "rebond"
    exp = adresse(msg.get("From"))
    local = exp.split("@")[0]
    if local in ("mailer-daemon", "postmaster", "noreply", "no-reply", "ne-pas-repondre", "nepasrepondre"):
        return "adresse de robot"
    if aligne(domaine(exp), domaine(config.RAPPORT_ADRESSE)):
        return "envoyé par CallPlot"
    return None


def verifier_expediteur(brut: bytes, msg) -> tuple[bool, str]:
    """(prouvé, détail). Prouvé = signature DKIM valide alignée sur le « From », ou dmarc=pass du serveur de confiance."""
    froms = msg.get_all("From") or []
    if len(froms) != 1 or len(getaddresses(froms)) != 1:
        return False, "plusieurs expéditeurs"
    dom = domaine(adresse(froms[0]))
    if not dom:
        return False, "adresse d'expéditeur illisible"
    if config.RAPPORT_AUTH_SERVEUR:             # premier en-tête de notre serveur de réception (il est ajouté en haut)
        for ar in msg.get_all("Authentication-Results") or []:
            ar = re.sub(r"\s+", " ", str(ar))
            if ar.split(";", 1)[0].strip().lower() != config.RAPPORT_AUTH_SERVEUR.lower():
                continue
            m = re.search(r"\bdmarc=(\w+)[^;]*?header\.from=([^\s;]+)", ar, re.I)
            if m and m.group(1).lower() == "pass" and aligne(m.group(2), dom):
                return True, f"dmarc:{dom}"
            break
    try:
        import dkim
    except ImportError:
        return False, "vérification DKIM indisponible (paquet dkimpy manquant)"
    n = len(msg.get_all("DKIM-Signature") or [])
    vus = []
    for i in range(min(n, 5)):
        d = dkim.DKIM(brut, minkey=1024, timeout=5)
        try:
            ok = d.verify(idx=i, dnsfunc=_dnsfunc) if _dnsfunc else d.verify(idx=i)
        except Exception as e:                   # noqa: BLE001 — signature mal formée, DNS en panne…
            log.info("Signature DKIM %s illisible : %s", i, e)
            continue
        signe = (d.domain or b"").decode(errors="ignore").lower()
        if not ok:
            vus.append(f"{signe} invalide")
            continue
        if b"l" in (d.signature_fields or {}):    # corps signé en partie seulement : on pourrait y ajouter du texte
            vus.append(f"{signe} partielle")
            continue
        if aligne(signe, dom):
            return True, f"dkim:{signe}"
        vus.append(f"{signe} non aligné")
    return False, "aucune signature valide de " + dom + (f" ({', '.join(vus)})" if vus else "")


_COUPURES = re.compile(
    r"^\s*(--\s*|_{5,}|-{5,}.*|(le|on)\s.{0,200}\s(a écrit|wrote)\s*:?|(de|from|envoyé|sent)\s*:.*@.*|"
    r"envoyé de mon .*|sent from my .*|(bien )?cordialement[ ,.!]*|bien à vous.*|best regards.*|regards[ ,.!]*)\s*$",
    re.I)


def texte_demande(msg) -> str:
    """Texte écrit par la personne : sans citation, signature ni historique de la conversation."""
    part = msg.get_body(preferencelist=("plain", "html"))
    texte = ""
    if part is not None:
        try:
            texte = part.get_content()
        except Exception:                        # noqa: BLE001 — jeu de caractères inconnu
            texte = part.get_payload(decode=True).decode("utf-8", "replace")
        if part.get_content_subtype() == "html":
            texte = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", texte)
            texte = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", texte)
            texte = html.unescape(re.sub(r"<[^>]+>", " ", texte))
    lignes = []
    for l in texte.replace("\r", "").split("\n"):
        if _COUPURES.match(l):
            break
        if l.lstrip().startswith(">"):
            continue
        lignes.append(l.strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lignes)).strip()[:2000]


def sujet_propre(msg) -> str:
    s = re.sub(r"\s+", " ", str(msg.get("Subject") or "")).strip()
    return re.sub(r"^((re|tr|fwd?|réf)\s*:\s*)+", "", s, flags=re.I)[:200]


def empreinte(brut: bytes, msg) -> str:
    mid = str(msg.get("Message-ID") or "").strip()
    return hashlib.sha256((mid or brut[:20000].decode("latin-1")).encode()).hexdigest()


# ----------------------------------------------------------------- droits
def organisations(c, uid) -> list[dict]:
    """Organisations où la personne a Consultation ou Administration (en direct ou par son prestataire)."""
    lignes = c.execute(
        "select h.id, h.nom, m.roles::text[] roles from membres_hotel m join hotels h on h.id = m.hotel_id "
        "where m.user_id = %(u)s union all "
        "select h.id, h.nom, a.roles::text[] from acces_prestataire a join membres_prestataire mp "
        "on mp.prestataire_id = a.prestataire_id join hotels h on h.id = a.hotel_id "
        "where mp.user_id = %(u)s and a.statut = 'actif'", {"u": uid}).fetchall()
    orgs = {}
    for l in lignes:
        o = orgs.setdefault(str(l["id"]), {"id": l["id"], "nom": l["nom"], "roles": set()})
        o["roles"] |= set(l["roles"])
    return sorted((o for o in orgs.values() if o["roles"] & {"consultation", "administration"}), key=lambda o: o["nom"])


def choisir(orgs: list[dict], sujet: str, texte: str) -> dict | None:
    """Une seule organisation : elle. Plusieurs : celle dont le nom est écrit dans l'objet, sinon dans le texte."""
    if len(orgs) == 1:
        return orgs[0]
    for zone in (_norm(sujet), _norm(texte)):
        trouvees = [o for o in orgs if _norm(o["nom"]) and f" {_norm(o['nom'])} " in f" {zone} "]
        if trouvees:
            trouvees.sort(key=lambda o: -len(_norm(o["nom"])))
            if len(trouvees) == 1 or len(_norm(trouvees[0]["nom"])) > len(_norm(trouvees[1]["nom"])):
                return trouvees[0]
    return None


def peut_recevoir(c, a: str, hotel_id) -> bool:
    u = c.execute("select id from utilisateurs where lower(email) = %s and email_verifie_le is not null", (a,)).fetchone()
    return bool(u) and any(str(o["id"]) == str(hotel_id) for o in organisations(c, u["id"]))


# ----------------------------------------------------------------- traitement
def _deja_repondu(c, exp: str, motif: str) -> bool:
    """Une seule réponse de refus par motif et par jour : pas de ping-pong avec un expéditeur ou un robot."""
    return bool(c.execute("select 1 from demandes_email where expediteur = %s and motif = %s and statut = 'refuse' "
                          "and recu_le > now() - interval '1 day' limit 1", (exp, motif)).fetchone())


def _noter(c, e, **champs):
    ligne = {"empreinte": e["empreinte"], "expediteur": e["expediteur"], "sujet": e["sujet"],
             "verification": e.get("verification"), **champs}
    cles = list(ligne)
    c.execute(f"insert into demandes_email ({', '.join(cles)}) values ({', '.join('%s' for _ in cles)}) "
              "on conflict (empreinte) do nothing", [ligne[k] for k in cles])
    return ligne


AIDE = (f"Comment demander une analyse par e-mail :\n\n"
        "• Écrivez votre question dans le texte de l'e-mail, comme dans une Nouvelle analyse. Par exemple : "
        "« Quels créneaux manquent de personnel du 1er juillet au 5 décembre ? » ou « Motifs d'appel pendant les "
        "vacances de la Toussaint ». Sans période écrite, l'analyse porte sur les 7 derniers jours.\n"
        "• Mettez en copie les personnes qui doivent aussi recevoir le PDF.\n"
        "• Si vous avez accès à plusieurs organisations, écrivez le nom de l'organisation dans l'objet.")


def _refuser(c, e, motif: str, texte: str | None, repondre: bool, **champs):
    if repondre and texte and not _deja_repondu(c, e["expediteur"], motif):
        emails.envoyer(e["expediteur"], f"Votre demande d'analyse : {e['sujet'] or 'sans objet'}",
                       f"Bonjour,\n\n{texte}\n\n{AIDE}")
    return _noter(c, e, statut="refuse", motif=motif, **champs)


def traiter(brut: bytes) -> dict:
    """Traite un e-mail reçu (octets bruts) et renvoie la ligne notée dans demandes_email."""
    msg = message_from_bytes(brut, policy=policy.default)
    e = {"empreinte": empreinte(brut, msg), "expediteur": adresse(msg.get("From")) or "?", "sujet": sujet_propre(msg)}
    with db.proprio() as c:
        if c.execute("select 1 from demandes_email where empreinte = %s", (e["empreinte"],)).fetchone():
            return {**e, "statut": "deja"}
        raison = automatique(msg)
        if raison or e["expediteur"] == "?":
            return _noter(c, e, statut="ignore", motif=raison or "expéditeur illisible")
        prouve, e["verification"] = verifier_expediteur(brut, msg)
        u = c.execute("select id, nom, email, email_verifie_le from utilisateurs where lower(email) = %s",
                      (e["expediteur"],)).fetchone()
        if not prouve:
            # Peut-être une usurpation : rien n'est envoyé, sauf un avertissement sans donnée au vrai titulaire.
            log.warning("Demande par e-mail refusée (%s) : %s", e["verification"], e["expediteur"])
            return _refuser(c, e, "non_verifie",
                            "Nous avons bien reçu un e-mail à votre nom, mais nous n'avons pas pu vérifier qu'il venait "
                            "vraiment de votre adresse (signature électronique absente ou invalide). Par sécurité, "
                            "aucune analyse n'a été envoyée. Si c'était bien vous, écrivez depuis votre messagerie "
                            "habituelle, sans passer par un service de transfert, ou utilisez Nouvelle analyse sur "
                            f"{config.URL}.\n\nSi ce n'était pas vous, vous pouvez ignorer ce message.",
                            repondre=bool(u))
        if not u or not u["email_verifie_le"]:
            return _refuser(c, e, "inconnu",
                            f"L'adresse {e['expediteur']} n'a pas de compte CallPlot confirmé. Les analyses par e-mail "
                            f"sont réservées aux personnes inscrites : {config.URL}/connexion", repondre=True)
        orgs = organisations(c, u["id"])
        if not orgs:
            return _refuser(c, e, "sans_organisation",
                            "Votre compte n'a le rôle Consultation sur aucune organisation : demandez-le à "
                            "l'administrateur de votre organisation.", repondre=True, user_id=u["id"])
        texte = texte_demande(msg)
        org = choisir(orgs, e["sujet"], texte)
        if not org:
            return _refuser(c, e, "organisation",
                            "Vous avez accès à plusieurs organisations. Renvoyez votre demande en écrivant dans "
                            "l'objet le nom de celle à analyser :\n" + "\n".join(f"• {o['nom']}" for o in orgs),
                            repondre=True, user_id=u["id"])
        demande = texte if len(texte) >= 10 else (e["sujet"] + "\n" + texte).strip()
        if len(demande) < 10:
            return _refuser(c, e, "vide", "Votre e-mail ne contient pas de demande.", repondre=True,
                            user_id=u["id"], hotel_id=org["id"])
        envoyes = c.execute("select count(*) n from demandes_email where expediteur = %s and statut = 'envoye' "
                            "and recu_le > now() - interval '1 day'", (e["expediteur"],)).fetchone()["n"]
        if envoyes >= config.RAPPORT_MAX_JOUR:
            return _refuser(c, e, "limite", f"Vous avez atteint la limite de {config.RAPPORT_MAX_JOUR} analyses par "
                            "e-mail sur 24 heures. Réessayez plus tard ou utilisez Nouvelle analyse sur le site.",
                            repondre=True, user_id=u["id"], hotel_id=org["id"])
        import abonnement
        h = c.execute("select * from hotels where id = %s", (org["id"],)).fetchone()
        abo = abonnement.etat(h, abonnement.heures_utilisees(c, h["id"]))
        if abo["bloque"] or abo["pause"]:
            return _refuser(c, e, "abonnement",
                            f"L'accès de {h['nom']} est suspendu ou son forfait d'analyse de ce mois est atteint : "
                            "aucune analyse ne peut être générée pour le moment (page Abonnement sur le site).",
                            repondre=True, user_id=u["id"], hotel_id=h["id"])
        copies, ecartes = destinataires(c, msg, e["expediteur"], h["id"], org["roles"])
    # La génération (calcul et IA) peut prendre une minute : hors de la transaction de contrôle.
    return _generer_et_envoyer(e, u, h, demande, copies, ecartes)


def destinataires(c, msg, exp: str, hotel_id, roles: set) -> tuple[list[str], list[str]]:
    """Autres destinataires (À et Cc) qui recevront le PDF, et ceux qui sont écartés."""
    vus, copies, ecartes = {exp}, [], []
    for _, a in getaddresses([str(v) for v in (msg.get_all("To") or []) + (msg.get_all("Cc") or [])]):
        a = a.strip().lower()
        if not EMAIL_RE.match(a) or a in vus or aligne(domaine(a), domaine(config.RAPPORT_ADRESSE)):
            continue
        vus.add(a)
        mode = config.RAPPORT_COPIE
        libre = mode == "tous" or (mode == "admin" and "administration" in roles)
        if len(copies) < MAX_COPIES and (libre or peut_recevoir(c, a, hotel_id)):
            copies.append(a)
        else:
            ecartes.append(a)
    return copies, ecartes


def _generer_et_envoyer(e, u, h, demande, copies, ecartes) -> dict:
    import calendrier
    import comptes_rendus as cr
    import stats
    fuseau = h.get("fuseau") or "Europe/Paris"
    nom = u["nom"] or u["email"]
    try:
        with db.proprio() as c:
            per = calendrier.periode_de_la_demande(c, demande, cr.maintenant_local(fuseau).date())
            if per:
                debut, fin, libelle = per["debut"], per["fin"], per["libelle"]
            else:
                debut, fin, _, _, libelle = stats.bornes("7j", fuseau)
                libelle = libelle[0].lower() + libelle[1:]
            doc = cr.question(c, h["id"], demande, debut, fin, libelle, [], cree_par=u["id"])
            err = doc["contenu"]["echanges"][-1].get("erreur")
            entete = (f"Voici l'analyse que vous avez demandée par e-mail : « {demande[:300]} »."
                      + (f"\n\nL'assistant n'a pas pu rédiger de réponse ({err}) : le PDF contient les chiffres de "
                         "la période." if err else "")
                      + (f"\n\nAussi envoyée à : {', '.join(copies)}." if copies else "")
                      + (f"\nNon envoyée à {', '.join(ecartes)} : ces adresses n'ont pas accès à {h['nom']}"
                         + (" (ou plus de 10 destinataires)." if len(copies) >= MAX_COPIES else ".") if ecartes else ""))
            statuts = cr.envoyer(c, doc, [e["expediteur"]], entete=entete)
            if copies:
                statuts |= cr.envoyer(c, doc, copies, par=f"{nom} ({e['expediteur']})")
            recus = [a for a, err_envoi in statuts.items() if not err_envoi]
            return _noter(c, e, statut="envoye" if recus else "erreur", user_id=u["id"], hotel_id=h["id"],
                          document_id=doc["id"], destinataires=recus, ecartes=ecartes,
                          motif=None if recus else next(iter(statuts.values()), None))
    except Exception as ex:                       # noqa: BLE001
        log.exception("Analyse demandée par e-mail en échec (%s)", e["expediteur"])
        with db.proprio() as c:
            return _noter(c, e, statut="erreur", user_id=u["id"], hotel_id=h["id"], motif=str(ex)[:300])


# ----------------------------------------------------------------- relève de la boîte
def actif() -> bool:
    return bool(config.RAPPORT_IMAP_HOTE and config.RAPPORT_IMAP_UTILISATEUR and config.RAPPORT_IMAP_MOT_DE_PASSE)


def relever() -> int:
    """Lit les e-mails des 3 derniers jours qui n'ont pas encore été traités. Renvoie le nombre traité."""
    n = 0
    boite = imaplib.IMAP4_SSL(config.RAPPORT_IMAP_HOTE, config.RAPPORT_IMAP_PORT,
                              ssl_context=ssl.create_default_context(), timeout=30)
    try:
        boite.login(config.RAPPORT_IMAP_UTILISATEUR, config.RAPPORT_IMAP_MOT_DE_PASSE)
        boite.select("INBOX")
        j = datetime.now() - timedelta(days=3)          # format IMAP : 04-Dec-2026 (mois en anglais)
        depuis = f"{j.day:02d}-{'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[j.month - 1]}-{j.year}"
        _, donnees = boite.uid("search", None, "SINCE", depuis)
        uids = (donnees[0] or b"").split()
        if not uids:
            return 0
        with db.proprio() as c:
            connues = {r["empreinte"] for r in c.execute(
                "select empreinte from demandes_email where recu_le > now() - interval '5 days'")}
        for uid in uids[-200:]:
            _, entetes = boite.uid("fetch", uid, "(RFC822.SIZE BODY.PEEK[HEADER])")
            if not entetes or not isinstance(entetes[0], tuple):
                continue
            taille = re.search(rb"RFC822\.SIZE (\d+)", entetes[0][0])
            m = message_from_bytes(entetes[0][1], policy=policy.default)
            if empreinte(entetes[0][1], m) in connues and m.get("Message-ID"):
                continue
            if taille and int(taille.group(1)) > TAILLE_MAX:
                with db.proprio() as c:
                    _noter(c, {"empreinte": empreinte(entetes[0][1], m), "expediteur": adresse(m.get("From")) or "?",
                               "sujet": sujet_propre(m)}, statut="ignore", motif="e-mail trop volumineux")
                continue
            _, corps = boite.uid("fetch", uid, "(BODY.PEEK[])")
            if not corps or not isinstance(corps[0], tuple):
                continue
            r = traiter(corps[0][1])
            if r.get("statut") != "deja":
                n += 1
                log.info("Demande par e-mail de %s : %s %s", r["expediteur"], r["statut"], r.get("motif") or "")
            boite.uid("store", uid, "+FLAGS", "(\\Seen)")
    finally:
        try:
            boite.logout()
        except Exception:                         # noqa: BLE001
            pass
    return n


def boucle(arret: threading.Event):
    while not arret.is_set():
        try:
            relever()
        except Exception:                         # noqa: BLE001
            log.exception("Relève de %s en échec", config.RAPPORT_ADRESSE)
        arret.wait(config.RAPPORT_INTERVALLE)
