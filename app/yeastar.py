"""Client Yeastar P-Series Cloud (API v1.0, CDR v2.0), repris du connecteur v0.5."""
import re
import threading
from urllib.parse import urljoin, urlsplit
from time import monotonic

import httpx

HOTE_RE = r"(?:[a-zA-Z0-9-]+\.)+yeastarcloud\.com"

AIDE_CODES = {
    -1: "Échec générique Yeastar : vérifiez que l'adresse IP du serveur CallPlot est autorisée "
        "(Integrations → API), qu'il n'y a pas déjà 8 connexions ouvertes et que l'ID et le secret sont à jour.",
    10005: "Accès refusé : l'application API n'a pas le droit de lire cette ressource.",
    70004: "L'adresse IP du serveur CallPlot est bloquée par le PBX.",
    70087: "L'adresse IP du serveur CallPlot n'est pas autorisée dans Integrations → API.",
}


class ErreurYeastar(Exception):
    def __init__(self, message: str, code=None):
        super().__init__(message)
        self.code = code


def aide(code) -> str:
    return AIDE_CODES.get(code, "Consultez la liste des codes d'erreur Yeastar.")


def normaliser_hote(saisie: str) -> str:
    h = re.sub(r"^https?://", "", (saisie or "").strip()).split("/")[0].lower()
    if not re.fullmatch(HOTE_RE, h):
        raise ErreurYeastar("Adresse du PBX invalide : attendu xxx.yeastarcloud.com")
    return h


class Client:
    """Un client par connexion PBX ; le jeton est gardé en mémoire et renouvelé avant expiration."""

    def __init__(self, hote: str, client_id: str, secret: str, timeout: float = 15):
        self.hote = normaliser_hote(hote)
        self.client_id, self.secret = client_id.strip(), secret
        self.http = httpx.Client(base_url=f"https://{self.hote}/openapi/v1.0/",
                                 headers={"User-Agent": "OpenAPI"}, timeout=timeout)
        self.jeton, self.expire = None, 0.0
        self.verrou = threading.Lock()

    def fermer(self):
        self.http.close()

    def _authentifier(self):
        try:
            r = self.http.post("get_token", json={"username": self.client_id, "password": self.secret})
            r.raise_for_status()
            corps = r.json()
        except (httpx.HTTPError, ValueError):
            raise ErreurYeastar("PBX injoignable ou réponse illisible.") from None
        code = corps.get("errcode") if isinstance(corps, dict) else None
        if code != 0:
            raise ErreurYeastar(f"Connexion refusée par Yeastar (code {code}). {aide(code)}", code)
        self.jeton = corps.get("access_token")
        self.expire = monotonic() + int(corps.get("access_token_expire_time") or 1800)

    def jeton_valide(self) -> str:
        with self.verrou:
            if not self.jeton or self.expire <= monotonic() + 15:
                self._authentifier()
            return self.jeton

    def lire(self, chemin: str, **params) -> tuple[int | None, dict]:
        """Lecture brute : (errcode, corps), sans lever d'erreur sur un errcode non nul."""
        params["access_token"] = self.jeton_valide()
        # urljoin : un chemin absolu (/openapi/v2.0/...) remplace /openapi/v1.0/ au lieu de s'y ajouter
        url = urljoin(str(self.http.base_url), chemin)
        try:
            r = self.http.get(url, params=params)
            corps = r.json()
        except (httpx.HTTPError, ValueError) as e:
            return None, {"erreur": type(e).__name__}
        return corps.get("errcode"), corps

    def requete(self, chemin: str, **params) -> dict:
        code, corps = self.lire(chemin, **params)
        if code != 0:
            raise ErreurYeastar(f"Lecture {chemin} refusée (code {code}). {aide(code)}", code)
        return corps

    # ------------------------------------------------------------ intégration
    def verifier(self) -> list[dict]:
        controles = [{"nom": "Connexion à l'API", "ok": True, "detail": "jeton obtenu", "aide": None}]
        for nom, chemin, params in (
            ("Journal des appels", "/openapi/v2.0/cdr/list", {"page": 1, "page_size": 1}),
            ("Liste des postes", "extension/list", {"page": 1, "page_size": 1}),
            ("Enregistrements des appels", "recording/list", {"page": 1, "page_size": 1}),
        ):
            code, corps = self.lire(chemin, **params)
            ok = code == 0
            facultatif = chemin == "recording/list"   # utile seulement pour l'analyse des conversations
            controles.append({"nom": nom, "ok": ok, "facultatif": facultatif,
                              "detail": f"{corps.get('total_number', 0)} élément(s)" if ok
                              else (f"code {code}" if code is not None else "PBX injoignable"),
                              "aide": None if ok else ("Facultatif : nécessaire seulement pour l'analyse des "
                                                       "conversations. " if facultatif else "") + (aide(code) or "")})
        return controles

    def postes(self) -> list[dict]:
        corps = self.requete("extension/list", page=1, page_size=1000, sort_by="number", order_by="asc")
        return [{"numero": str(e.get("number")), "nom": e.get("caller_id_name") or ""}
                for e in corps.get("data", []) if e.get("number")]

    def numeros(self) -> list[str]:
        """Numéros entrants (SDA) vus dans les appels récents. Complétés à la main si besoin."""
        vus = set()
        try:
            corps = self.requete("/openapi/v2.0/cdr/list", page=1, page_size=200, sort_by="time", order_by="desc")
        except ErreurYeastar:
            return []
        for row in corps.get("data", []):
            d = did(row)
            if d:
                vus.add(d)
        return sorted(vus)

    # ------------------------------------------------------------ enregistrements
    def enregistrements(self, page: int, page_size: int = 100) -> list[dict]:
        """Une page de la liste des enregistrements, du plus récent au plus ancien."""
        corps = self.requete("recording/list", page=page, page_size=page_size, sort_by="time", order_by="desc")
        return corps.get("data") or []

    def telecharger(self, record_id) -> tuple[bytes, str]:
        """Télécharge un enregistrement en mémoire : (octets, type MIME). Rien n'est écrit sur disque."""
        corps = self.requete("recording/download", id=record_id)
        ressource = corps.get("download_resource_url")
        if not isinstance(ressource, str) or not ressource:
            raise ErreurYeastar("Fichier d'enregistrement indisponible sur le PBX.")
        base = str(self.http.base_url)
        url = urljoin(base, ressource)
        if urlsplit(url).netloc != urlsplit(base).netloc or urlsplit(url).scheme != "https":
            raise ErreurYeastar("Adresse de téléchargement inattendue.")
        try:
            r = self.http.get(url, params={"access_token": self.jeton_valide()}, timeout=120)
            r.raise_for_status()
        except httpx.HTTPError:
            raise ErreurYeastar("Téléchargement de l'enregistrement interrompu.") from None
        data = r.content
        if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            return data, "audio/wav"
        if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
            return data, "audio/mpeg"
        raise ErreurYeastar("Format audio inattendu (ni WAV ni MP3).")


def did(row: dict) -> str | None:
    dids = row.get("dids")
    if isinstance(dids, list) and dids:
        d = dids[0]
        return str(d.get("number") or d.get("name")) if isinstance(d, dict) else str(d)
    return str(dids) if isinstance(dids, str) and dids else None
