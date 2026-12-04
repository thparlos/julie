"""Envoi des e-mails (Scaleway Transactional Email en SMTP). Sans SMTP configuré, le lien est journalisé."""
import logging
import smtplib
from email.message import EmailMessage

import config

log = logging.getLogger("julie.emails")


def envoyer(destinataire: str, sujet: str, texte: str) -> None:
    if not config.SMTP_HOTE:
        log.warning("SMTP non configuré : e-mail non envoyé à %s — %s\n%s", destinataire, sujet, texte)
        return
    msg = EmailMessage()
    msg["From"] = config.EXPEDITEUR
    msg["To"] = destinataire
    msg["Subject"] = sujet
    msg.set_content(texte)
    with smtplib.SMTP(config.SMTP_HOTE, config.SMTP_PORT, timeout=15) as s:
        s.starttls()
        s.login(config.SMTP_UTILISATEUR, config.SMTP_MOT_DE_PASSE)
        s.send_message(msg)
