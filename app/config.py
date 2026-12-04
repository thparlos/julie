"""Réglages lus dans l'environnement (fichier /etc/julie/julie.env sur le serveur)."""
import os


def _obligatoire(nom: str) -> str:
    v = os.getenv(nom)
    if not v:
        raise RuntimeError(f"Variable d'environnement manquante : {nom}")
    return v


DB_PROPRIO = _obligatoire("JULIE_DB_PROPRIO")      # julie_admin : collecte et écritures contrôlées
DB_WEB = _obligatoire("JULIE_DB_WEB")              # julie_web : lectures soumises à la RLS
SECRET = _obligatoire("JULIE_SECRET")              # signature des cookies de session
CHIFFREMENT = _obligatoire("JULIE_CHIFFREMENT")    # clé Fernet des secrets Yeastar
HMAC = _obligatoire("JULIE_HMAC")                  # empreinte des numéros appelants
URL = os.getenv("JULIE_URL", "http://127.0.0.1:8000").rstrip("/")

SMTP_HOTE = os.getenv("JULIE_SMTP_HOTE", "")       # OVH : ssl0.ovh.net
SMTP_PORT = int(os.getenv("JULIE_SMTP_PORT", "465"))  # 465 = SSL direct, 587 = STARTTLS
SMTP_UTILISATEUR = os.getenv("JULIE_SMTP_UTILISATEUR", "")  # adresse complète, ex. noreply@callplot.io
SMTP_MOT_DE_PASSE = os.getenv("JULIE_SMTP_MOT_DE_PASSE", "")
EXPEDITEUR = os.getenv("JULIE_EXPEDITEUR", "Julie <noreply@example.invalid>")

COLLECTE_INTERVALLE = int(os.getenv("JULIE_COLLECTE_INTERVALLE", "300"))
COLLECTE_ACTIVE = os.getenv("JULIE_COLLECTE", "1") == "1"
COOKIE_SECURISE = URL.startswith("https://")
STATS_INTERVALLE = int(os.getenv("JULIE_STATS_INTERVALLE", "600"))   # pré-calcul du tableau de bord
