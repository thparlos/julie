"""Envoi des e-mails de la plateforme par SMTP (Scaleway Transactional Email, Brevo ou boîte OVH).

Chaque e-mail part en texte et en HTML. L'envoi se fait dans un fil séparé : la page répond tout de suite
et une panne SMTP est écrite dans le journal sans faire planter la page. Sans SMTP configuré, l'e-mail
(avec son lien) est seulement écrit dans le journal.

Test depuis le serveur :  bash serveur/tester-email.sh vous@exemple.fr
"""
import html
import logging
import re
import smtplib
import ssl
import sys
import threading
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr

import config

log = logging.getLogger("julie.emails")
_URL_RE = re.compile(r"https?://[^\s<>\"]+")


def _expediteur() -> tuple[str, str]:
    nom, adresse = parseaddr(config.EXPEDITEUR)
    if not nom or nom.lower().startswith("julie"):    # ancien nom du produit dans JULIE_EXPEDITEUR
        nom = "CallPlot"
    return nom, adresse or config.SMTP_UTILISATEUR


def _html(sujet: str, texte: str, bouton: str | None) -> str:
    """Mise en page HTML sobre : paragraphes, liens cliquables, premier lien de la plateforme en bouton."""
    lien_bouton = None
    if bouton:
        lien_bouton = next((u for u in _URL_RE.findall(texte) if u.startswith(config.URL)), None)
    blocs = []
    for para in re.split(r"\n\s*\n", texte.strip()):
        lignes = []
        for ligne in para.split("\n"):
            if lien_bouton and ligne.strip() == lien_bouton:
                continue  # remplacé par le bouton
            echappe = html.escape(ligne)
            echappe = _URL_RE.sub(lambda m: f'<a href="{m.group(0)}" style="color:#0F6B66">{m.group(0)}</a>', echappe)
            lignes.append(echappe)
        if any(l.strip() for l in lignes):
            blocs.append('<p style="margin:0 0 16px">' + "<br>".join(lignes) + "</p>")
        if lien_bouton and lien_bouton in para:
            u = html.escape(lien_bouton, quote=True)
            blocs.append(
                f'<p style="margin:8px 0 24px"><a href="{u}" style="display:inline-block;background:#0F6B66;'
                f'color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:8px;font-weight:600">'
                f'{html.escape(bouton)}</a></p>'
                f'<p style="margin:0 0 16px;font-size:13px;color:#6b7280">Si le bouton ne marche pas, copiez ce lien '
                f'dans votre navigateur :<br><a href="{u}" style="color:#0F6B66;word-break:break-all">{u}</a></p>')
            lien_bouton = None
    return (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width"><title>{html.escape(sujet)}</title></head>'
        '<body style="margin:0;background:#f4f4f7;font-family:Helvetica,Arial,sans-serif;color:#111827">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:24px 12px">'
        '<tr><td align="center"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:560px;background:#ffffff;border-radius:12px;padding:32px;font-size:15px;line-height:1.5">'
        '<tr><td><div style="font-size:22px;font-weight:700;color:#0F6B66;margin-bottom:24px">CallPlot</div>'
        + "".join(blocs) +
        '</td></tr></table><p style="font-size:12px;color:#9ca3af;margin-top:16px">'
        'E-mail automatique envoyé par CallPlot. Merci de ne pas y répondre.</p></td></tr></table></body></html>')


def composer(destinataire: str, sujet: str, texte: str, bouton: str | None = None, pieces=None) -> EmailMessage:
    nom, adresse = _expediteur()
    msg = EmailMessage()
    msg["From"] = formataddr((nom, adresse))
    msg["To"] = destinataire
    msg["Subject"] = sujet
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=adresse.rsplit("@", 1)[-1] if "@" in adresse else None)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(texte.rstrip() + "\n\n-- \nCallPlot · " + config.URL + "\n")
    msg.add_alternative(_html(sujet, texte, bouton), subtype="html")
    for nom, contenu, mime in pieces or []:          # pièces jointes : (nom, octets, type MIME)
        principal, _, sous = mime.partition("/")
        msg.add_attachment(contenu, maintype=principal, subtype=sous, filename=nom)
    return msg


def _expedier(msg: EmailMessage) -> None:
    contexte = ssl.create_default_context()
    ssl_direct = config.SMTP_PORT in (465, 2465)
    if ssl_direct:                   # SSL dès la connexion
        s = smtplib.SMTP_SSL(config.SMTP_HOTE, config.SMTP_PORT, timeout=20, context=contexte)
    else:                            # 587, 2587 : STARTTLS
        s = smtplib.SMTP(config.SMTP_HOTE, config.SMTP_PORT, timeout=20)
    with s:
        if not ssl_direct:
            s.starttls(context=contexte)
        if config.SMTP_UTILISATEUR:
            s.login(config.SMTP_UTILISATEUR, config.SMTP_MOT_DE_PASSE)
        s.send_message(msg)


def _envoyer_maintenant(msg: EmailMessage) -> None:
    try:
        _expedier(msg)
        log.info("E-mail envoyé à %s — %s", msg["To"], msg["Subject"])
    except Exception:
        log.exception("Échec de l'envoi de l'e-mail à %s — %s", msg["To"], msg["Subject"])


def envoyer(destinataire: str, sujet: str, texte: str, bouton: str | None = None, pieces=None) -> None:
    """Envoie un e-mail. `bouton` : libellé du bouton qui reprend le premier lien de la plateforme du texte."""
    if not config.SMTP_HOTE:
        log.warning("SMTP non configuré : e-mail non envoyé à %s — %s\n%s", destinataire, sujet, texte)
        return
    msg = composer(destinataire, sujet, texte, bouton, pieces)
    threading.Thread(target=_envoyer_maintenant, args=(msg,), daemon=True, name="email").start()


def envoyer_suivi(destinataire: str, sujet: str, texte: str, bouton: str | None = None, pieces=None) -> str | None:
    """Envoi immédiat dont on garde le résultat (historique des comptes rendus) : None si parti, sinon la raison."""
    if not config.SMTP_HOTE:
        envoyer(destinataire, sujet, texte, bouton, pieces)          # journalisé, rien n'est envoyé
        return "Serveur d'e-mail non configuré : e-mail non envoyé."
    try:
        _expedier(composer(destinataire, sujet, texte, bouton, pieces))
        log.info("E-mail envoyé à %s — %s", destinataire, sujet)
        return None
    except Exception as e:                                           # noqa: BLE001
        log.exception("Échec de l'envoi de l'e-mail à %s — %s", destinataire, sujet)
        return f"Échec de l'envoi : {e}"[:200]


def muets(adresses, c=None) -> set[str]:
    """Adresses (en minuscules) des membres d'un prestataire dont les notifications par e-mail sont coupées
    dans le back office. En cas de souci de base, personne n'est coupé : mieux vaut un e-mail de trop qu'un perdu."""
    adresses = sorted({a.strip().lower() for a in adresses if a and a.strip()})
    if not adresses:
        return set()
    sql = ("select distinct lower(u.email) e from utilisateurs u join membres_prestataire mp on mp.user_id = u.id "
           "join prestataires p on p.id = mp.prestataire_id where not p.notifications_email and lower(u.email) = any(%s)")
    try:
        if c is not None:
            return {r["e"] for r in c.execute(sql, (adresses,))}
        import db
        with db.proprio() as cx:
            return {r["e"] for r in cx.execute(sql, (adresses,))}
    except Exception:                                    # noqa: BLE001
        log.exception("Notifications des prestataires : vérification impossible, e-mails envoyés quand même")
        return set()


def notifier(destinataire: str, sujet: str, texte: str, bouton: str | None = None, pieces=None, c=None) -> bool:
    """Comme envoyer(), pour une notification (alerte, compte rendu, surveillance, fin d'import…) : rien ne part
    si la personne est membre d'un prestataire dont les e-mails sont coupés. Renvoie True si l'e-mail part.
    Les e-mails qui répondent à une action de la personne (codes, mot de passe, invitations, support) passent
    toujours par envoyer()."""
    if destinataire and destinataire.strip().lower() in muets([destinataire], c):
        log.info("Notification non envoyée à %s (e-mails du prestataire coupés) — %s", destinataire, sujet)
        return False
    envoyer(destinataire, sujet, texte, bouton, pieces)
    return True


def notifier_suivi(destinataire: str, sujet: str, texte: str, bouton: str | None = None, pieces=None, c=None) -> str | None:
    """Comme envoyer_suivi(), avec la même règle que notifier()."""
    if destinataire and destinataire.strip().lower() in muets([destinataire], c):
        log.info("Notification non envoyée à %s (e-mails du prestataire coupés) — %s", destinataire, sujet)
        return "E-mails coupés pour ce prestataire (back office) : e-mail non envoyé."
    return envoyer_suivi(destinataire, sujet, texte, bouton, pieces)


if __name__ == "__main__":
    # python emails.py adresse@exemple.fr : envoi d'essai immédiat, erreurs affichées
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(sys.argv) != 2 or not config.SMTP_HOTE:
        sys.exit("Usage : python emails.py vous@exemple.fr  (et JULIE_SMTP_HOTE doit être rempli dans julie.env)")
    print(f"Serveur {config.SMTP_HOTE}:{config.SMTP_PORT}, compte {config.SMTP_UTILISATEUR}, expéditeur {config.EXPEDITEUR}")
    _expedier(composer(sys.argv[1], "Test d'envoi CallPlot",
                       "Bonjour,\n\nCet e-mail confirme que CallPlot sait envoyer des messages.\n\n"
                       f"{config.URL}/connexion\n\nBonne journée !", "Ouvrir CallPlot"))
    print(f"E-mail envoyé à {sys.argv[1]}. Regardez aussi dans les indésirables.")
