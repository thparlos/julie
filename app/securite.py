"""Mots de passe, sessions, jetons, chiffrement des secrets Yeastar, empreinte des numéros."""
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from itsdangerous import BadSignature, URLSafeTimedSerializer

import config

_ph = PasswordHasher()
_sessions = URLSafeTimedSerializer(config.SECRET, salt="session")
_fernet = Fernet(config.CHIFFREMENT.encode())
COOKIE = "julie_session"
DUREE_SESSION = 14 * 24 * 3600


def hacher_mot_de_passe(mdp: str) -> str:
    return _ph.hash(mdp)


def verifier_mot_de_passe(hash_: str | None, mdp: str) -> bool:
    if not hash_:
        return False
    try:
        return _ph.verify(hash_, mdp)
    except (VerificationError, InvalidHashError):
        return False


def creer_session(uid) -> str:
    return _sessions.dumps({"u": str(uid)})


def lire_session(valeur: str | None):
    if not valeur:
        return None
    try:
        return _sessions.loads(valeur, max_age=DUREE_SESSION).get("u")
    except BadSignature:
        return None


def nouveau_jeton() -> tuple[str, str]:
    """Renvoie (jeton à envoyer par e-mail, empreinte à stocker)."""
    j = secrets.token_urlsafe(32)
    return j, empreinte_jeton(j)


def empreinte_jeton(j: str) -> str:
    return hashlib.sha256(j.encode()).hexdigest()


def nouveau_code() -> str:
    """Code de confirmation à 8 chiffres, tiré au hasard."""
    return f"{secrets.randbelow(10**8):08d}"


def empreinte_code(uid, code: str, usage: str = "verification") -> str:
    """Empreinte du code liée au compte et à son usage (HMAC avec la clé du serveur) : la base seule ne permet
    pas de le retrouver, et un code de confirmation ne sert pas à se connecter (ni l'inverse)."""
    return hmac.new(config.HMAC.encode(), f"code|{usage}|{uid}|{code}".encode(), hashlib.sha256).hexdigest()


def code_correct(uid, code: str, empreinte: str, usage: str = "verification") -> bool:
    return hmac.compare_digest(empreinte_code(uid, code, usage), empreinte)


def chiffrer(texte: str) -> bytes:
    return _fernet.encrypt(texte.encode())


def dechiffrer(donnee: bytes) -> str:
    return _fernet.decrypt(bytes(donnee)).decode()


# Audio du tampon (audio.py) : AES-256-GCM avec une clé dérivée de JULIE_CHIFFREMENT, propre à cet usage.
# Le contexte (appel, enregistrement) est authentifié : un contenu recopié sur une autre ligne ne se déchiffre pas.
_cle_audio = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                  info=b"julie-tampon-audio").derive(config.CHIFFREMENT.encode())


def chiffrer_audio(audio: bytes, contexte: str) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(_cle_audio).encrypt(nonce, audio, contexte.encode())


def dechiffrer_audio(donnee: bytes, contexte: str) -> bytes:
    donnee = bytes(donnee)
    return AESGCM(_cle_audio).decrypt(donnee[:12], donnee[12:], contexte.encode())


def empreinte_numero(numero: str | None) -> str | None:
    """HMAC du numéro appelant : permet de repérer les rappels sans garder le numéro."""
    n = "".join(ch for ch in str(numero or "") if ch.isdigit() or ch == "+")
    if not n:
        return None
    return hmac.new(config.HMAC.encode(), n.encode(), hashlib.sha256).hexdigest()[:32]


def empreinte_reference(hotel_id, reference: str | None) -> str | None:
    """HMAC d'un numéro de devis ou de réservation cité dans un appel, propre à l'organisation : sert à relier deux
    appels qui citent la même référence, sans jamais garder la référence elle-même."""
    r = "".join(ch for ch in str(reference or "").upper() if ch.isalnum())
    if not r:
        return None
    return hmac.new(config.HMAC.encode(), f"ref|{hotel_id}|{r}".encode(), hashlib.sha256).hexdigest()[:32]


class Limiteur:
    """Limite simple en mémoire : n tentatives par fenêtre glissante."""

    def __init__(self, n: int, fenetre_s: int):
        self.n, self.fenetre = n, fenetre_s
        self.tentatives: dict[str, deque] = defaultdict(deque)

    def autorise(self, cle: str) -> bool:
        now = time.monotonic()
        d = self.tentatives[cle]
        while d and d[0] < now - self.fenetre:
            d.popleft()
        if len(d) >= self.n:
            return False
        d.append(now)
        return True


limiteur_connexion = Limiteur(10, 15 * 60)
limiteur_emails = Limiteur(5, 15 * 60)
