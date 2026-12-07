"""Client Yeastar P-Series Cloud (API v1.0, CDR v2.0), repris du connecteur v0.5."""
import re
import threading
from urllib.parse import urljoin, urlsplit
from time import time

import httpx

# Cloud Edition : xxx.yeastarcloud.com ; Appliance et Software Edition : leur FQDN Yeastar (ex. xxx.ras.yeastar.com),
# avec l'accès API à distance activé. Seuls les domaines de Yeastar sont acceptés (le serveur n'appelle rien d'autre).
HOTE_RE = r"(?:[a-zA-Z0-9-]+\.)+(?:yeastarcloud\.com|yeastar\.com)"

# Pour chaque code : ce qui se passe, puis quoi faire, en mots simples. Le code brut reste dans le détail technique.
MESSAGES = {
    -1: ("Le standard a refusé la connexion.",
         "Souvent temporaire : trop de connexions ouvertes en peu de temps. Cela se rétablit seul en moins de 30 minutes. "
         "Si cela dure, vérifiez dans Yeastar (Intégrations → API) que l'adresse IP du serveur CallPlot est autorisée "
         "et que l'identifiant et le secret n'ont pas changé."),
    60002: ("Le standard refuse temporairement de nouvelles connexions.",
            "Yeastar n'autorise que 8 connexions ouvertes à la fois ; la limite a été atteinte (tests ou redémarrages "
            "répétés). Rien à faire : cela se rétablit seul en moins de 30 minutes, sans perte d'appels."),
    10004: ("La session ouverte avec le standard a expiré.", "CallPlot en ouvre une nouvelle automatiquement."),
    10005: ("L'application API Yeastar n'a pas le droit de lire ces informations.",
            "Dans Yeastar (Intégrations → API), cochez les autorisations nécessaires (journal des appels, postes)."),
    70004: ("Le standard bloque l'adresse IP du serveur CallPlot.",
            "Dans Yeastar (Sécurité → Liste des IP bloquées), débloquez l'adresse du serveur CallPlot."),
    70087: ("L'adresse IP du serveur CallPlot n'est pas autorisée par le standard.",
            "Dans Yeastar (Intégrations → API), ajoutez l'adresse IP du serveur CallPlot à la liste autorisée."),
}
AIDE_CODES = {k: v[1] for k, v in MESSAGES.items()}


class ErreurYeastar(Exception):
    """str(e) : phrase lisible pour le client (ce qui se passe + quoi faire). e.technique : le détail brut."""
    def __init__(self, message: str, code=None, technique: str | None = None):
        super().__init__(message)
        self.code = code
        self.technique = technique


def erreur(code, contexte: str) -> ErreurYeastar:
    quoi, faire = MESSAGES.get(code, ("Le standard a refusé la demande.",
                                      "Réessayez dans quelques minutes ; si cela dure, prévenez votre prestataire."))
    return ErreurYeastar(f"{quoi} {faire}", code, f"{contexte} : errcode {code}")


def aide(code) -> str:
    return ""      # l'aide fait désormais partie du message lisible


def normaliser_hote(saisie: str) -> str:
    h = re.sub(r"^https?://", "", (saisie or "").strip()).split("/")[0].lower()
    if not re.fullmatch(HOTE_RE, h):
        raise ErreurYeastar("Adresse du PBX invalide : attendu xxx.yeastarcloud.com (Cloud Edition) ou le FQDN Yeastar "
                            "du standard, par exemple xxx.ras.yeastar.com (Appliance ou Software Edition)")
    return h


class Client:
    """Un client par connexion PBX ; le jeton est gardé en mémoire et renouvelé avant expiration."""

    def __init__(self, hote: str, client_id: str, secret: str, timeout: float = 15,
                 jeton: str | None = None, expire: float = 0.0, sauver=None):
        """jeton/expire (heure Unix) : jeton déjà obtenu et gardé en base, réutilisé tant qu'il est valable.
        sauver(jeton, expire) : appelé à chaque nouveau jeton, pour le garder entre deux redémarrages.
        Yeastar n'accepte que 8 jetons valables à la fois par application : on n'en demande jamais un de trop."""
        self.hote = normaliser_hote(hote)
        self.client_id, self.secret = client_id.strip(), secret
        self.http = httpx.Client(base_url=f"https://{self.hote}/openapi/v1.0/",
                                 headers={"User-Agent": "OpenAPI"}, timeout=timeout)
        self.jeton, self.expire, self.sauver = jeton, float(expire or 0), sauver
        self.verrou = threading.Lock()

    def fermer(self, revoquer: bool = False):
        if revoquer:
            self.revoquer()
        self.http.close()

    def revoquer(self):
        """Libère le jeton auprès de Yeastar (il ne compte plus dans la limite de 8)."""
        with self.verrou:
            if self.jeton:
                try:
                    self.http.get("del_token", params={"access_token": self.jeton})
                except httpx.HTTPError:
                    pass
                self.jeton, self.expire = None, 0.0
                self._sauver()

    def _sauver(self):
        if self.sauver:
            try:
                self.sauver(self.jeton, self.expire)
            except Exception:       # noqa: BLE001 — garder le jeton en base est un plus, pas une condition
                pass

    def _authentifier(self):
        try:
            r = self.http.post("get_token", json={"username": self.client_id, "password": self.secret})
            r.raise_for_status()
            corps = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise ErreurYeastar("Le standard ne répond pas. Vérifiez son adresse et qu'il est bien en ligne ; "
                                "CallPlot réessaie toutes les 5 minutes.", None, f"get_token : {type(e).__name__}") from None
        code = corps.get("errcode") if isinstance(corps, dict) else None
        if code != 0:
            raise erreur(code, "get_token")
        self.jeton = corps.get("access_token")
        self.expire = time() + int(corps.get("access_token_expire_time") or 1800)
        self._sauver()

    def jeton_valide(self) -> str:
        with self.verrou:
            if not self.jeton or self.expire <= time() + 60:
                self._authentifier()
            return self.jeton

    def lire(self, chemin: str, **params) -> tuple[int | None, dict]:
        """Lecture brute : (errcode, corps), sans lever d'erreur sur un errcode non nul."""
        params["access_token"] = self.jeton_valide()
        code, corps = self._get(chemin, params)
        if code == 10004:            # jeton expiré ou révoqué côté Yeastar : un nouveau, une seule fois
            with self.verrou:
                self.jeton = None
            params["access_token"] = self.jeton_valide()
            code, corps = self._get(chemin, params)
        return code, corps

    def _get(self, chemin, params):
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
            raise erreur(code, f"lecture {chemin}")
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
                              else str(erreur(code, chemin)) if code is not None else "Le standard ne répond pas.",
                              "technique": None if ok else f"{chemin} : errcode {code}",
                              "aide": ("Facultatif : nécessaire seulement pour l'analyse des conversations."
                                       if facultatif and not ok else None)})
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

    # ------------------------------------------------------------ organisation du standard
    def _liste(self, chemin: str, cle: str = "data", **params) -> list[dict]:
        """Toutes les pages d'une liste de configuration (postes, files, groupes, menus, routes)."""
        res, page = [], 1
        while page <= 20:
            corps = self.requete(chemin, page=page, page_size=200, **params)
            lot = corps.get(cle) or corps.get("data") or []
            res += [x for x in lot if isinstance(x, dict)]
            total = entier_ou_none(corps.get("total_number"))
            if not lot or len(lot) < 200 or (total is not None and len(res) >= total):
                break
            page += 1
        return res

    def postes_details(self) -> list[dict]:
        """Postes avec leur identifiant Yeastar (pour relier les membres des files et des groupes)."""
        return [{"id": e.get("id"), "numero": str(e.get("number")), "nom": e.get("caller_id_name") or ""}
                for e in self._liste("extension/list", sort_by="number", order_by="asc") if e.get("number")]

    def files(self) -> list[dict]:
        return self._liste("queue/list", "queue_list", sort_by="number", order_by="asc")

    def groupes(self) -> list[dict]:
        res = []
        for g in self._liste("ringgroup/list", sort_by="number", order_by="asc"):
            code, corps = self.lire("ringgroup/get", id=g.get("id"))
            res.append({**g, **(corps.get("data") or {})} if code == 0 and isinstance(corps.get("data"), dict) else g)
        return res

    def menus(self) -> list[dict]:
        res = []
        for m in self._liste("ivr/list", sort_by="number", order_by="asc"):
            code, corps = self.lire("ivr/get", id=m.get("id"))
            res.append({**m, **(corps.get("data") or {})} if code == 0 and isinstance(corps.get("data"), dict) else m)
        return res

    def routes(self) -> list[dict]:
        res = []
        for r in self._liste("inbound_route/list", sort_by="pos", order_by="asc"):
            code, corps = self.lire("inbound_route/get", id=r.get("id"))
            res.append({**r, **(corps.get("data") or {})} if code == 0 and isinstance(corps.get("data"), dict) else r)
        return res

    # ------------------------------------------------------------ rapports (files d'attente, menu vocal)
    def rapport(self, type_: str, jour, fmt: str | None = None, **params) -> tuple[list[dict], str]:
        """Détail d'un rapport Yeastar (call_report/detail) pour un jour : (lignes, format de date accepté).

        Le format des dates suit l'affichage choisi dans le standard : on essaie les formats courants et on
        garde celui qui marche. Données récentes en v2.0, anciennes en v1.0."""
        cle = {"queueperformance": "queue_performance_detail", "ivr": "ivr_report_detail"}[type_]
        derniere = None
        for f in ([fmt] if fmt else list(FORMATS_RAPPORT)):
            debut, fin = jour.strftime(f) + " 00:00:00", jour.strftime(f) + " 23:59:59"
            for version in ("/openapi/v2.0/call_report/detail", "/openapi/v1.0/call_report/detail"):
                code, lignes = self._rapport_pages(version, cle, type=type_, start_time=debut, end_time=fin,
                                                   detail_time_begin=debut, detail_time_end=fin, **params)
                if code == 0:
                    return lignes, f
                derniere = code
        raise erreur(derniere, "lecture call_report/detail")

    def _rapport_pages(self, chemin, cle, **params) -> tuple[int | None, list[dict]]:
        lignes = []
        for page in range(1, 51):
            code, corps = self.lire(chemin, page=page, page_size=500, **params)
            if code != 0:
                return code, []
            lot = [x for x in (corps.get(cle) or []) if isinstance(x, dict)]
            if lignes and lot and lot[0] == lignes[0]:          # pagination ignorée : la même page revient
                break
            lignes += lot
            total = entier_ou_none(corps.get("total_number"))
            if not lot or len(lot) < 500 or (total is not None and len(lignes) >= total):
                break
        return 0, lignes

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


FORMATS_RAPPORT = ("%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y")


def entier_ou_none(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def did(row: dict) -> str | None:
    dids = row.get("dids")
    if isinstance(dids, list) and dids:
        d = dids[0]
        return str(d.get("number") or d.get("name")) if isinstance(d, dict) else str(d)
    return str(dids) if isinstance(dids, str) and dids else None
