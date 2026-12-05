"""Demandes de support suivies : référence, statut (en attente, en cours, résolue) et échanges.

La personne écrit depuis la page Support ; le support (adresse JULIE_EMAIL_SUPPORT) reçoit un e-mail. Les
administrateurs CallPlot (JULIE_ADMINS) répondent et changent le statut sur /admin/support ; la personne
reçoit une notification et un e-mail à chaque réponse ou changement de statut.
"""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import config
import emails
import notifications as notif

CATEGORIES = {"question": "Question sur CallPlot", "integration": "Connexion du standard",
              "facturation": "Abonnement et facturation", "donnees": "Données et confidentialité",
              "probleme": "Quelque chose ne marche pas", "idee": "Idée ou suggestion"}
STATUTS = {"en_attente": ("En attente", "att"), "en_cours": ("En cours", "info"), "resolue": ("Résolue", "ok")}


def reference(d) -> str:
    return f"S-{d['id']:05d}"


def maintenant() -> str:
    return datetime.now(ZoneInfo("Europe/Paris")).strftime("%d/%m/%Y à %H:%M")


def synthese(d, n=140) -> str:
    t = " ".join(str(d["description"]).split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def creer(c, moi, hotel_id, categorie, objet, description) -> dict:
    categorie = categorie if categorie in CATEGORIES else "question"
    d = c.execute("insert into demandes_support (auteur, email, hotel_id, categorie, objet, description, echanges) "
                  "values (%s, %s, %s, %s, %s, %s, %s) returning *",
                  (moi["id"], moi["email"], hotel_id, categorie, objet, description,
                   json.dumps([{"de": "client", "par": moi["nom"] or moi["email"], "texte": description,
                                "le": maintenant()}]))).fetchone()
    org = c.execute("select nom from hotels where id = %s", (hotel_id,)).fetchone() if hotel_id else None
    if config.EMAIL_SUPPORT:
        emails.envoyer(config.EMAIL_SUPPORT, f"[{reference(d)}] {objet}",
                       f"Nouvelle demande de support {reference(d)}\n\nDe : {moi['nom'] or ''} <{moi['email']}>\n"
                       f"Organisation : {org['nom'] if org else '—'}\nCatégorie : {CATEGORIES[categorie]}\n\n"
                       f"{description}\n\nRépondre et suivre la demande :\n{config.URL}/admin/support/{d['id']}\n",
                       bouton="Ouvrir la demande")
    emails.envoyer(moi["email"], f"Demande {reference(d)} bien reçue : {objet}",
                   f"Bonjour,\n\nNous avons bien reçu votre demande « {objet} » (référence {reference(d)}). "
                   f"Nous vous répondons sous un jour ouvré.\n\nSuivre votre demande :\n{config.URL}/support/demandes/{d['id']}\n",
                   bouton="Suivre ma demande")
    return d


def ajouter(c, d, de: str, par: str, texte: str | None, statut: str | None) -> dict:
    """Ajoute un message (client ou support) et/ou change le statut. Le client est prévenu de chaque réponse
    ou changement de statut du support ; le support est prévenu d'un nouveau message du client."""
    echanges = list(d["echanges"])
    if texte:
        echanges.append({"de": de, "par": par, "texte": texte, "le": maintenant()})
    ancien = d["statut"]
    if de == "client" and texte and ancien == "resolue":
        statut = "en_attente"                    # le client relance une demande résolue : elle est rouverte
    statut = statut if statut in STATUTS else ancien
    d = c.execute("update demandes_support set echanges = %s, statut = %s, maj_le = now() where id = %s returning *",
                  (json.dumps(echanges), statut, d["id"])).fetchone()
    lien = f"/support/demandes/{d['id']}"
    if de == "support" and d["auteur"]:
        if statut != ancien:
            titre = f"Demande {reference(d)} : {STATUTS[statut][0].lower()}"
        else:
            titre = f"Réponse du support à votre demande {reference(d)}"
        notif.creer(c, d["auteur"], titre, (texte or d["objet"])[:200], lien, d["hotel_id"])
        emails.envoyer(d["email"], f"{titre} · {d['objet']}",
                       f"Bonjour,\n\n" + (f"Le support CallPlot vous a répondu :\n\n{texte}\n\n" if texte else "")
                       + f"Statut de votre demande : {STATUTS[statut][0]}.\n\nVoir la demande :\n{config.URL}{lien}\n",
                       bouton="Voir ma demande")
    elif de == "client" and texte and config.EMAIL_SUPPORT:
        emails.envoyer(config.EMAIL_SUPPORT, f"[{reference(d)}] Nouveau message : {d['objet']}",
                       f"{par} a ajouté un message :\n\n{texte}\n\n{config.URL}/admin/support/{d['id']}\n")
    return d
