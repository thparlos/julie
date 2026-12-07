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
EXPEDITEUR = os.getenv("JULIE_EXPEDITEUR", "CallPlot <noreply@example.invalid>")

COLLECTE_INTERVALLE = int(os.getenv("JULIE_COLLECTE_INTERVALLE", "300"))
HISTORIQUE_JOURS = int(os.getenv("JULIE_HISTORIQUE_JOURS", "30"))       # premier passage : 30 derniers jours
IMPORT_SECONDES = float(os.getenv("JULIE_IMPORT_SECONDES", "120"))      # temps d'import d'historique par tour
IMPORT_PAUSE_S = float(os.getenv("JULIE_IMPORT_PAUSE_S", "0.5"))        # pause entre deux pages Yeastar
COLLECTE_ACTIVE = os.getenv("JULIE_COLLECTE", "1") == "1"
COOKIE_SECURISE = URL.startswith("https://")
STATS_INTERVALLE = int(os.getenv("JULIE_STATS_INTERVALLE", "600"))   # pré-calcul du tableau de bord

# Analyse des conversations (transcription + synthèse). Deux API compatibles OpenAI :
# par défaut Scaleway Generative APIs (Paris) ; un serveur auto-hébergé (faster-whisper, llama.cpp…)
# se branche en changeant seulement les adresses et les modèles.
IA_CLE = os.getenv("JULIE_IA_CLE", "")                       # clé secrète Scaleway (IAM > API keys)
IA_TRANSCRIPTION_URL = os.getenv("JULIE_IA_TRANSCRIPTION_URL", "https://api.scaleway.ai/v1").rstrip("/")
IA_TRANSCRIPTION_MODELE = os.getenv("JULIE_IA_TRANSCRIPTION_MODELE", "whisper-large-v3")
IA_SYNTHESE_URL = os.getenv("JULIE_IA_SYNTHESE_URL", "https://api.scaleway.ai/v1").rstrip("/")
IA_SYNTHESE_MODELE = os.getenv("JULIE_IA_SYNTHESE_MODELE", "mistral-small-3.2-24b-instruct-2506")
IA_SYNTHESE_CLE = os.getenv("JULIE_IA_SYNTHESE_CLE", "") or IA_CLE
# Une adresse Scaleway sans clé = analyse coupée ; une adresse auto-hébergée peut se passer de clé.
IA_ACTIVE = os.getenv("JULIE_IA", "1") == "1" and bool(IA_CLE or "api.scaleway.ai" not in IA_TRANSCRIPTION_URL)
IA_MAX_MINUTES_JOUR = int(os.getenv("JULIE_IA_MAX_MINUTES_JOUR", "600"))   # plafond de sécurité, tous hôtels
IA_PAR_TOUR = int(os.getenv("JULIE_IA_PAR_TOUR", "40"))                  # appels traités par passage
IA_CONVERSATION_MIN_S = int(os.getenv("JULIE_IA_CONVERSATION_MIN_S", "5"))
# Tampon des enregistrements (audio.py) : récupérés dès l'appel terminé, analysés ensuite à leur rythme.
TAMPON_HEURES = int(os.getenv("JULIE_TAMPON_HEURES", "48"))          # au-delà, l'audio non analysé est supprimé
TAMPON_MAX_MO = int(os.getenv("JULIE_TAMPON_MAX_MO", "5000"))        # place maximale du tampon en base
RECUP_PAR_TOUR = int(os.getenv("JULIE_RECUP_PAR_TOUR", "300"))       # appels récupérés par passage (5 min)
ENREG_ALERTE_PCT = int(os.getenv("JULIE_ENREG_ALERTE_PCT", "90"))    # alerte quand le standard est plein à 90 %
# Prix servant à estimer la facture affichée dans les réglages (HT, Scaleway, décembre 2026)
IA_PRIX_MINUTE = float(os.getenv("JULIE_IA_PRIX_MINUTE", "0.003"))
IA_PRIX_MTOK_ENTREE = float(os.getenv("JULIE_IA_PRIX_MTOK_ENTREE", "0.15"))
IA_PRIX_MTOK_SORTIE = float(os.getenv("JULIE_IA_PRIX_MTOK_SORTIE", "0.35"))
EMAIL_SUPPORT = os.getenv("JULIE_EMAIL_SUPPORT", "")   # prévenu des demandes « Être prévenu » (facultatif)
ADMINS = {e.strip().lower() for e in os.getenv("JULIE_ADMINS", "").split(",") if e.strip()}   # administrateurs CallPlot (support)

# Analyses demandées par e-mail (demandes_email.py) : boîte relevée en IMAP. Vide = fonction coupée.
RAPPORT_ADRESSE = os.getenv("JULIE_RAPPORT_ADRESSE", "rapport@callplot.io").strip().lower()
RAPPORT_IMAP_HOTE = os.getenv("JULIE_RAPPORT_IMAP_HOTE", "")              # OVH : ssl0.ovh.net
RAPPORT_IMAP_PORT = int(os.getenv("JULIE_RAPPORT_IMAP_PORT", "993"))
RAPPORT_IMAP_UTILISATEUR = os.getenv("JULIE_RAPPORT_IMAP_UTILISATEUR", "") or RAPPORT_ADRESSE
RAPPORT_IMAP_MOT_DE_PASSE = os.getenv("JULIE_RAPPORT_IMAP_MOT_DE_PASSE", "")
RAPPORT_INTERVALLE = int(os.getenv("JULIE_RAPPORT_INTERVALLE", "60"))
RAPPORT_MAX_JOUR = int(os.getenv("JULIE_RAPPORT_MAX_JOUR", "20"))         # analyses par personne sur 24 h
RAPPORT_COPIE = os.getenv("JULIE_RAPPORT_COPIE", "tous")                  # tous | membres | admin
RAPPORT_AUTH_SERVEUR = os.getenv("JULIE_RAPPORT_AUTH_SERVEUR", "").strip()  # serveur de réception dont on croit le dmarc=pass
