"""CallPlot — plateforme en ligne (callplot.io).

Comptes (mot de passe ou lien magique), espaces organisation / prestataire, rôles par organisation,
invitations, intégration Yeastar (PBX propre ou mutualisé), tableau de bord, journal d'appels,
essai gratuit et abonnement (paiement simulé pour l'instant).
Dans le code et la base, une organisation cliente s'appelle encore « hotel » (nom historique).
"""
import csv
import json
import io
import logging
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import quote

from fastapi import Body, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg.types.json import Jsonb

import abonnement
import alertes
import assistant
import audio
import correspondants
import collecte
import comptes_rendus as cr
import demandes_email
import support
import historique
import horaires
import rapports_yeastar
import structure
import calendrier
import surveillance
import admin
import config
import db
import emails
import indicateurs
import notifications as notif
import securite
import stats
import recit
import suivi
import telephones as tel
import yeastar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("julie")
ICI = Path(__file__).parent
ROLES = ("administration", "consultation", "integration")
NOMS_ROLES = {"administration": "Administration", "consultation": "Consultation", "integration": "Intégration"}
TYPES_ACTIVITE = {"hotellerie": "Hôtellerie", "comptabilite": "Cabinet comptable", "collectivite": "Mairie ou collectivité",
                  "sante": "Santé", "commerce": "Commerce ou services", "autre": "Autre activité"}
DOMAINES_PERSO = {"gmail.com", "yahoo.fr", "yahoo.com", "hotmail.fr", "hotmail.com", "outlook.fr", "outlook.com",
                  "live.fr", "live.com", "orange.fr", "wanadoo.fr", "free.fr", "sfr.fr", "laposte.net", "icloud.com",
                  "gmx.fr", "gmx.com", "aol.com", "bbox.fr", "neuf.fr", "protonmail.com", "proton.me"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.ouvrir()
    arret = threading.Event()
    if config.COLLECTE_ACTIVE:
        threading.Thread(target=collecte.boucle, args=(arret,), daemon=True, name="collecte").start()
        if demandes_email.actif():           # analyses demandées par e-mail (rapport@callplot.io)
            threading.Thread(target=demandes_email.boucle, args=(arret,), daemon=True, name="demandes-email").start()
    yield
    arret.set()
    collecte.reveiller()
    db.fermer()


app = FastAPI(title="CallPlot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")
tpl = Jinja2Templates(directory=ICI / "templates")
def _version_statique() -> str:
    """Empreinte des fichiers CSS/JS : leur adresse change à chaque version, le navigateur ne garde pas l'ancienne."""
    import hashlib
    h = hashlib.sha1()
    for f in ("style.css", "tableau.js", "assistant.js", "journal.js"):
        h.update((ICI / "static" / f).read_bytes())
    return h.hexdigest()[:10]


tpl.env.globals["V"] = _version_statique()
tpl.env.globals.update(NOMS_ROLES=NOMS_ROLES, duree=indicateurs.duree, TYPES_ACTIVITE=TYPES_ACTIVITE,
                       FORMULES=abonnement.FORMULES, euros=abonnement.euros, date_fr=abonnement.date_fr)
tpl.env.filters["technique"] = tel.nom_technique


def _erreur_en_deux(texte):
    """Erreur de collecte enregistrée → (phrase lisible, détail technique). Reprend aussi l'ancien format « (code N) »."""
    texte = texte or ""
    if " [détail : " in texte:
        lisible, detail = texte.split(" [détail : ", 1)
        return lisible, detail.rstrip("]")
    m = re.search(r"\(code (-?\d+|None)\)", texte)
    if m:
        code = None if m.group(1) == "None" else int(m.group(1))
        return str(yeastar.erreur(code, "")), texte
    return texte, None


tpl.env.filters["err_lisible"] = lambda t: _erreur_en_deux(t)[0]
tpl.env.filters["err_detail"] = lambda t: _erreur_en_deux(t)[1]
tpl.env.filters["roles_fr"] = lambda rs: ", ".join(NOMS_ROLES.get(r, r) for r in (rs or []))


class Redirection(Exception):
    def __init__(self, url):
        self.url = url


@app.exception_handler(Redirection)
async def _redir(request: Request, e: Redirection):
    return RedirectResponse(e.url, status_code=303)


@app.exception_handler(HTTPException)
async def _erreur(request: Request, e: HTTPException):
    return tpl.TemplateResponse(request, "message.html", {"titre": "Accès impossible", "texte": e.detail,
                                                          "moi": utilisateur(request)}, status_code=e.status_code)


# ----------------------------------------------------------------- utilitaires
def utilisateur(request: Request):
    uid = securite.lire_session(request.cookies.get(securite.COOKIE))
    if not uid:
        return None
    with db.proprio() as c:
        return c.execute("select id, email, nom, email_verifie_le, mot_de_passe_hash is not null a_mdp "
                         "from utilisateurs where id = %s", (uid,)).fetchone()


# Starlette refuse par défaut un formulaire de plus de 1000 champs. La page des téléphones en envoie 4 à 5 par
# téléphone (inclure, nom, type, nom affiché, ne pas importer) : un standard de plus de 200 postes, files et groupes
# dépassait la limite (« Too many fields »). La limite reste bornée pour ne pas accepter n'importe quoi.
MAX_CHAMPS_FORMULAIRE = 50_000


async def formulaire(request: Request):
    return await request.form(max_fields=MAX_CHAMPS_FORMULAIRE)


def connecte(request: Request, verifie: bool = True):
    """Personne connectée. Tant que son adresse e-mail n'est pas vérifiée, elle n'accède qu'à la page
    « Vérifiez votre e-mail » (verifie=False : pages qui restent ouvertes, comme une invitation reçue par e-mail)."""
    moi = utilisateur(request)
    if not moi:
        raise Redirection("/connexion?suite=" + quote(request.url.path))
    if verifie and not moi["email_verifie_le"]:
        raise Redirection("/verifier-email")
    return moi


VALIDITE_CODE_MIN = 60          # durée de validité du code de confirmation, en minutes
ESSAIS_CODE = 5                 # essais faux autorisés sur un même code


def marquer_verifie(c, uid):
    """Adresse prouvée (code de confirmation, code de connexion ou invitation reçue par e-mail).
    L'essai gratuit des organisations créées par la personne démarre à ce moment-là."""
    if c.execute("update utilisateurs set email_verifie_le = now() where id = %s and email_verifie_le is null "
                 "returning id", (uid,)).fetchone():
        c.execute("update hotels set essai_fin = now() + make_interval(days => %s) where cree_par = %s "
                  "and abonnement = 'essai' and essai_fin > now()", (abonnement.ESSAI_JOURS, uid))
        c.execute("delete from codes_verification where utilisateur_id = %s", (uid,))


def envoyer_verification(c, uid, email, nom="", suite=None):
    """Nouveau code de confirmation à 8 chiffres (valable 1 h), à saisir sur la page « Vérifiez votre e-mail ».
    Pas de lien : les filtres de messagerie qui ouvrent les liens avant la personne ne peuvent rien consommer.
    Le code précédent ne sert plus ; la page d'arrivée prévue à l'inscription est gardée."""
    code = securite.nouveau_code()
    c.execute("insert into codes_verification (utilisateur_id, code_hash, expire_le, suite) "
              "values (%s, %s, now() + make_interval(mins => %s), coalesce(%s, '/')) "
              "on conflict (utilisateur_id) do update set code_hash = excluded.code_hash, cree_le = now(), "
              "expire_le = excluded.expire_le, tentatives = 0, "
              "suite = coalesce(%s, codes_verification.suite)",
              (uid, securite.empreinte_code(uid, code), VALIDITE_CODE_MIN, suite, suite))
    essai = c.execute("select 1 from hotels where cree_par = %s and abonnement = 'essai'", (uid,)).fetchone()
    essai = (f"\n\nVotre essai gratuit de {abonnement.ESSAI_JOURS} jours commencera dès la confirmation, sans carte "
             f"bancaire. Il comprend {abonnement.ESSAI_HEURES} h d'analyse des conversations.") if essai else ""
    emails.envoyer(email, f"Votre code de confirmation CallPlot : {code}",
                   f"Bonjour{' ' + nom if nom else ''},\n\nBienvenue sur CallPlot. Pour accéder à votre espace, "
                   f"saisissez ce code sur la page « Vérifiez votre adresse e-mail » :\n\n{code}\n\n"
                   f"Il est valable 1 heure. Si la page n'est plus ouverte, connectez-vous sur {config.URL}/connexion : "
                   f"elle s'affichera.{essai}\n\n"
                   f"Si vous n'avez pas créé de compte CallPlot, ignorez cet e-mail.")


def espaces_client(uid):
    """Organisations dont la personne est membre en Administration ou Consultation : elle y est cliente.
    Un accès donné à son entreprise prestataire ne compte pas."""
    with db.proprio() as c:
        return c.execute("select h.id, h.nom from membres_hotel m join hotels h on h.id = m.hotel_id "
                         "where m.user_id = %s and m.roles::text[] && array['administration', 'consultation'] "
                         "order by h.cree_le", (uid,)).fetchall()


def mes_espaces(moi, actif=None):
    """Espaces de la personne pour la barre du haut. Un client ne voit que ses organisations ; l'espace
    prestataire n'apparaît que pour un compte qui n'est client d'aucune organisation."""
    hs = espaces_client(moi["id"])
    with db.web(moi["id"]) as c:
        ps = [] if hs else c.execute("select id, nom from prestataires order by nom").fetchall()
    return ([{"nom": h["nom"], "lien": f"/h/{h['id']}", "genre": "Organisation", "actif": str(h["id"]) == str(actif)}
             for h in hs] +
            [{"nom": p["nom"], "lien": f"/p/{p['id']}", "genre": "Espace prestataire", "actif": str(p["id"]) == str(actif)}
             for p in ps])


def invitation_en_attente(moi) -> bool:
    with db.proprio() as c:
        return bool(c.execute("select 1 from invitations where lower(email) = %s and accepte_le is null "
                              "and refuse_le is null and annule_le is null and inutile_le is null and expire_le > now() limit 1", (moi["email"].lower(),)).fetchone())


def page(request, gabarit, **ctx):
    ctx.setdefault("moi", utilisateur(request))
    if ctx["moi"] and "mes_espaces" not in ctx:
        actif = (ctx.get("h") or ctx.get("p") or {}).get("id")
        ctx["mes_espaces"] = mes_espaces(ctx["moi"], actif)
        ctx["invitation_en_attente"] = invitation_en_attente(ctx["moi"])
        ctx["notifs"] = notif.resume(ctx["moi"]["id"])
        ctx["est_admin"] = ctx["moi"]["email"].lower() in config.ADMINS
    r = tpl.TemplateResponse(request, gabarit, ctx)
    if ctx.get("h") and ctx.get("roles"):       # dernière organisation ouverte : on y revient à la connexion
        r.set_cookie("callplot_org", str(ctx["h"]["id"]), max_age=400 * 86400, httponly=True,
                     secure=config.COOKIE_SECURISE, samesite="lax")
    return r


def message(request, titre, texte, lien=None, libelle=None, code=200):
    return tpl.TemplateResponse(request, "message.html", {"titre": titre, "texte": texte, "lien": lien,
                                                          "libelle": libelle, "moi": utilisateur(request)},
                                status_code=code)


def ouvrir_session(uid, suite="/"):
    r = RedirectResponse(suite if suite.startswith("/") and not suite.startswith("//") else "/", status_code=303)
    r.set_cookie(securite.COOKIE, securite.creer_session(uid), max_age=securite.DUREE_SESSION,
                 httponly=True, secure=config.COOKIE_SECURISE, samesite="lax")
    return r


def exiger(moi, hotel_id, role):
    if not db.role(moi["id"], hotel_id, role):
        raise HTTPException(403, f"Cette page demande le rôle {NOMS_ROLES[role]} sur cette organisation.")


def hotel(hotel_id):
    with db.proprio() as c:
        h = c.execute("select * from hotels where id = %s", (hotel_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Organisation introuvable.")
    return h


def emails_admins(hotel_id) -> list[str]:
    with db.proprio() as c:
        return [r["email"] for r in c.execute(
            "select u.email from membres_hotel m join utilisateurs u on u.id = m.user_id "
            "where m.hotel_id = %s and 'administration' = any(m.roles::text[])", (hotel_id,))]


# Systèmes téléphoniques proposés à l'intégration. Seul Yeastar P-Series est branché aujourd'hui ; les autres
# sont affichés pour montrer la feuille de route, avec « Être prévenu ».
SYSTEMES = [
    {"cle": "yeastar-p", "nom": "Yeastar P-Series", "dispo": True,
     "detail": "Cloud Edition, Appliance Edition et Software Edition"},
    {"cle": "yeastar-s", "nom": "Yeastar S-Series", "dispo": False,
     "detail": "S20, S50, S100, S300, S412 : une autre API, à venir"},
    {"cle": "3cx", "nom": "3CX", "dispo": False, "detail": "Version 20 et plus récentes"},
    {"cle": "webex", "nom": "Cisco Webex Calling", "dispo": False, "detail": "Téléphonie cloud de Cisco"},
    {"cle": "teams", "nom": "Microsoft Teams Phone", "dispo": False, "detail": "Téléphonie de Microsoft Teams"},
]


def systemes_hotel(hid) -> list[dict]:
    with db.proprio() as c:
        prevenus = {r["systeme"] for r in c.execute("select systeme from interets_integration where hotel_id = %s", (hid,))}
    return [{**s, "prevenu": s["cle"] in prevenus} for s in SYSTEMES]


def creer_invitation(c, *, sens, cible, hotel_id, email, roles, invite_par, prestataire_id=None) -> str:
    jeton, empreinte = securite.nouveau_jeton()
    c.execute("insert into invitations (sens, cible, hotel_id, prestataire_id, email, roles, jeton_hash, invite_par) "
              "values (%s, %s, %s, %s, %s, %s, %s, %s)",
              (sens, cible, hotel_id, prestataire_id, email.lower(), roles, empreinte, invite_par))
    return f"{config.URL}/invitation/{jeton}"


def services_hotel(c, hotel_id) -> list[str]:
    """Noms affichés existants (aucun n'est créé d'avance : par défaut, chaque téléphone garde son nom Yeastar)."""
    return [r["nom"] for r in c.execute("select nom from services where hotel_id = %s order by nom", (hotel_id,))]


def siret_valide(siret: str) -> bool:
    """14 chiffres et clé de Luhn (cas particulier de La Poste). La vérification dans Sirene viendra ensuite."""
    if not re.fullmatch(r"\d{14}", siret):
        return False
    if siret.startswith("356000000"):
        return sum(int(x) for x in siret) % 5 == 0
    total = 0
    for i, ch in enumerate(reversed(siret)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def creer_organisation(c, nom, uid, type_activite="hotellerie", siret=None):
    """Nouvelle organisation, en essai gratuit de 14 jours."""
    return c.execute("insert into hotels (nom, cree_par, type_activite, siret, abonnement, essai_fin) "
                     "values (%s, %s, %s, %s, 'essai', now() + make_interval(days => %s)) returning id",
                     (nom, uid, type_activite if type_activite in TYPES_ACTIVITE else "autre", siret or None,
                      abonnement.ESSAI_JOURS)).fetchone()["id"]


# ----------------------------------------------------------------- comptes
@app.get("/connexion", response_class=HTMLResponse)
def connexion_page(request: Request, suite: str = "/", info: str = ""):
    return page(request, "connexion.html", suite=suite, info=info)


@app.post("/connexion")
def connexion(request: Request, email: str = Form(...), mot_de_passe: str = Form(...), suite: str = Form("/")):
    email = email.strip().lower()
    ip = request.client.host if request.client else "?"
    if not securite.limiteur_connexion.autorise(f"{ip}|{email}"):
        return page(request, "connexion.html", suite=suite, erreur="Trop de tentatives. Réessayez dans 15 minutes.")
    with db.proprio() as c:
        u = c.execute("select id, mot_de_passe_hash from utilisateurs where lower(email) = %s", (email,)).fetchone()
    if not u or not securite.verifier_mot_de_passe(u["mot_de_passe_hash"], mot_de_passe):
        return page(request, "connexion.html", suite=suite, email=email, erreur="E-mail ou mot de passe incorrect.")
    return ouvrir_session(u["id"], suite)


VALIDITE_CODE_CONNEXION_MIN = 15


@app.post("/lien-magique")
def lien_magique(request: Request, email: str = Form(...), suite: str = Form("/")):
    """Connexion sans mot de passe : un code à 8 chiffres (valable 15 minutes) est envoyé par e-mail et se saisit
    sur la page suivante. La page est la même que l'adresse ait un compte ou non."""
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        return page(request, "connexion.html", suite=suite, erreur="Adresse e-mail invalide.")
    ip = request.client.host if request.client else "?"
    with db.proprio() as c:
        u = c.execute("select id from utilisateurs where lower(email) = %s", (email,)).fetchone()
        recent = u and c.execute("select 1 from codes_connexion where utilisateur_id = %s "
                                 "and cree_le > now() - interval '1 minute'", (u["id"],)).fetchone()
        if not recent and securite.limiteur_emails.autorise(f"{ip}|{email}"):
            if not u:
                u = c.execute("insert into utilisateurs (email) values (%s) returning id", (email,)).fetchone()
            code = securite.nouveau_code()
            c.execute("insert into codes_connexion (utilisateur_id, code_hash, expire_le, suite) "
                      "values (%s, %s, now() + make_interval(mins => %s), %s) "
                      "on conflict (utilisateur_id) do update set code_hash = excluded.code_hash, cree_le = now(), "
                      "expire_le = excluded.expire_le, tentatives = 0, suite = excluded.suite",
                      (u["id"], securite.empreinte_code(u["id"], code, "connexion"), VALIDITE_CODE_CONNEXION_MIN,
                       suite or "/"))
            emails.envoyer(email, f"Votre code de connexion CallPlot : {code}",
                           f"Bonjour,\n\nPour vous connecter à CallPlot, saisissez ce code sur la page de connexion :"
                           f"\n\n{code}\n\nIl est valable 15 minutes.\n\n"
                           f"Si vous n'avez rien demandé, ignorez cet e-mail.")
            info = f"Si l'adresse est valide, un code à 8 chiffres vient d'être envoyé à {email}."
        else:
            info = "Un code vient déjà de partir. Patientez une minute avant d'en demander un autre."
    return page(request, "code_connexion.html", email=email, suite=suite, info=info)


@app.post("/connexion/code")
def connexion_code(request: Request, email: str = Form(...), code: str = Form(""), suite: str = Form("/")):
    """Saisie du code de connexion : 5 essais par code, puis il faut en demander un nouveau."""
    email, code = email.strip().lower(), re.sub(r"\D", "", code)
    ip = request.client.host if request.client else "?"
    ctx = dict(email=email, suite=suite, code=code)
    if not securite.limiteur_connexion.autorise(f"{ip}|{email}"):
        return page(request, "code_connexion.html", erreur="Trop de tentatives. Réessayez dans 15 minutes.", **ctx)
    with db.proprio() as c:
        cv = c.execute("select v.utilisateur_id, v.code_hash, v.expire_le > now() valide, v.tentatives "
                       "from codes_connexion v join utilisateurs u on u.id = v.utilisateur_id "
                       "where lower(u.email) = %s for update of v", (email,)).fetchone()
        if not cv or not cv["valide"] or cv["tentatives"] >= ESSAIS_CODE:
            erreur = ("Ce code a expiré. Demandez-en un nouveau." if cv and not cv["valide"] else
                      "Trop d'essais avec ce code. Demandez-en un nouveau." if cv else
                      "Aucun code en cours pour cette adresse. Demandez-en un nouveau.")
            return page(request, "code_connexion.html", erreur=erreur, **ctx)
        uid = cv["utilisateur_id"]
        if len(code) != 8 or not securite.code_correct(uid, code, cv["code_hash"], "connexion"):
            n = c.execute("update codes_connexion set tentatives = tentatives + 1 where utilisateur_id = %s "
                          "returning tentatives", (uid,)).fetchone()["tentatives"]
            reste = ESSAIS_CODE - n
            erreur = ("Code incorrect. " + (f"Il vous reste {reste} essai{'s' if reste > 1 else ''}." if reste else
                      "Ce code ne fonctionne plus : demandez-en un nouveau."))
            return page(request, "code_connexion.html", erreur=erreur, **ctx)
        c.execute("delete from codes_connexion where utilisateur_id = %s", (uid,))
        marquer_verifie(c, uid)          # le code reçu prouve l'adresse
    return ouvrir_session(uid, suite)


@app.get("/lien/{jeton}")
def lien(request: Request, jeton: str, suite: str = "/"):
    with db.proprio() as c:
        j = c.execute("update jetons_connexion set utilise_le = now() where jeton_hash = %s and utilise_le is null "
                      "and usage <> 'reinitialisation' and expire_le > now() returning utilisateur_id",
                      (securite.empreinte_jeton(jeton),)).fetchone()
        if j:
            marquer_verifie(c, j["utilisateur_id"])
    if not j:
        moi = utilisateur(request)
        if moi and not moi["email_verifie_le"]:
            return message(request, "Lien expiré", "Ce lien n'est plus valable. Confirmez votre adresse avec le "
                           "code à 8 chiffres reçu par e-mail.", "/verifier-email", "Saisir mon code", 400)
        return message(request, "Lien expiré", "Ce lien n'est plus valable. Demandez-en un nouveau.",
                       "/connexion", "Retour à la connexion", 400)
    return ouvrir_session(j["utilisateur_id"], suite)


@app.get("/mot-de-passe-oublie", response_class=HTMLResponse)
def oubli_page(request: Request, email: str = ""):
    return page(request, "oubli.html", email=email)


@app.post("/mot-de-passe-oublie")
def oubli(request: Request, email: str = Form(...)):
    email = email.strip().lower()
    ip = request.client.host if request.client else "?"
    if EMAIL_RE.match(email) and securite.limiteur_emails.autorise(f"{ip}|{email}"):
        with db.proprio() as c:
            u = c.execute("select id, nom from utilisateurs where lower(email) = %s", (email,)).fetchone()
            if u:
                jeton, empreinte = securite.nouveau_jeton()
                c.execute("insert into jetons_connexion (jeton_hash, utilisateur_id, usage, expire_le) "
                          "values (%s, %s, 'reinitialisation', now() + interval '1 hour')", (empreinte, u["id"]))
        if u:
            emails.envoyer(email, "Réinitialisez votre mot de passe CallPlot",
                           f"Bonjour{' ' + u['nom'] if u['nom'] else ''},\n\nVous avez demandé à changer votre mot de "
                           f"passe CallPlot. Choisissez-en un nouveau avec ce lien (valable 1 heure) :\n"
                           f"{config.URL}/reinitialiser/{jeton}\n\n"
                           f"Si vous n'avez rien demandé, ignorez cet e-mail : votre mot de passe actuel reste valable.",
                           bouton="Choisir un nouveau mot de passe")
    return message(request, "Vérifiez votre boîte mail",
                   "Si un compte existe avec cette adresse, un lien pour choisir un nouveau mot de passe vient "
                   "d'être envoyé. Il est valable 1 heure. Pensez à regarder dans les indésirables.")


def jeton_reinitialisation(c, jeton):
    return c.execute("select j.utilisateur_id, u.email from jetons_connexion j join utilisateurs u "
                     "on u.id = j.utilisateur_id where j.jeton_hash = %s and j.usage = 'reinitialisation' "
                     "and j.utilise_le is null and j.expire_le > now()", (securite.empreinte_jeton(jeton),)).fetchone()


def lien_expire(request):
    return message(request, "Lien expiré", "Ce lien n'est plus valable. Demandez-en un nouveau.",
                   "/mot-de-passe-oublie", "Mot de passe oublié", 400)


@app.get("/reinitialiser/{jeton}", response_class=HTMLResponse)
def reinitialiser_page(request: Request, jeton: str):
    with db.proprio() as c:
        j = jeton_reinitialisation(c, jeton)
    if not j:
        return lien_expire(request)
    return page(request, "reinitialiser.html", jeton=jeton, email=j["email"])


@app.post("/reinitialiser/{jeton}")
def reinitialiser(request: Request, jeton: str, mot_de_passe: str = Form(...)):
    with db.proprio() as c:
        j = jeton_reinitialisation(c, jeton)
        if not j:
            return lien_expire(request)
        if len(mot_de_passe) < 10:
            return page(request, "reinitialiser.html", jeton=jeton, email=j["email"],
                        erreur="Le mot de passe doit faire au moins 10 caractères.")
        c.execute("update utilisateurs set mot_de_passe_hash = %s, email_verifie_le = coalesce(email_verifie_le, now()) "
                  "where id = %s", (securite.hacher_mot_de_passe(mot_de_passe), j["utilisateur_id"]))
        # Ce lien et les autres liens de réinitialisation en cours ne servent plus
        c.execute("update jetons_connexion set utilise_le = now() where utilisateur_id = %s "
                  "and usage = 'reinitialisation' and utilise_le is null", (j["utilisateur_id"],))
    return ouvrir_session(j["utilisateur_id"], "/")


@app.get("/inscription", response_class=HTMLResponse)
def inscription_page(request: Request, suite: str = "/", invite: int = 0):
    return page(request, "inscription.html", suite=suite, invite=invite, domaines_perso=sorted(DOMAINES_PERSO))


@app.post("/inscription")
def inscription(request: Request, nom: str = Form(...), email: str = Form(...), mot_de_passe: str = Form(...),
                type_espace: str = Form("invite"), nom_espace: str = Form(""), type_activite: str = Form("hotellerie"),
                siret: str = Form(""), suite: str = Form("/")):
    email, nom, nom_espace = email.strip().lower(), nom.strip(), nom_espace.strip()
    siret = re.sub(r"\s", "", siret)
    if type_espace == "hotel":
        type_espace = "organisation"
    ctx = dict(suite=suite, invite=int(type_espace == "invite"), nom=nom, email=email, nom_espace=nom_espace,
               type_espace=type_espace, type_activite=type_activite, siret=siret, domaines_perso=sorted(DOMAINES_PERSO))
    if not EMAIL_RE.match(email):
        return page(request, "inscription.html", erreur="Adresse e-mail invalide.", **ctx)
    if len(mot_de_passe) < 10:
        return page(request, "inscription.html", erreur="Le mot de passe doit faire au moins 10 caractères.", **ctx)
    if type_espace in ("organisation", "prestataire") and not nom_espace:
        return page(request, "inscription.html", erreur="Indiquez le nom de votre organisation ou de votre entreprise.",
                    **ctx)
    if type_espace in ("organisation", "prestataire") and not siret_valide(siret):
        return page(request, "inscription.html", erreur="Le numéro SIRET doit compter 14 chiffres valides "
                    "(il figure sur votre extrait Kbis ou sur annuaire-entreprises.data.gouv.fr).", **ctx)
    with db.proprio() as c:
        existe = c.execute("select id, mot_de_passe_hash from utilisateurs where lower(email) = %s", (email,)).fetchone()
        if existe and existe["mot_de_passe_hash"]:
            return page(request, "inscription.html", erreur="Un compte existe déjà avec cet e-mail : connectez-vous.",
                        **ctx)
        h = securite.hacher_mot_de_passe(mot_de_passe)
        if existe:          # compte créé par un lien magique, sans mot de passe
            uid = existe["id"]
            c.execute("update utilisateurs set nom = %s, mot_de_passe_hash = %s where id = %s", (nom, h, uid))
        else:
            uid = c.execute("insert into utilisateurs (email, nom, mot_de_passe_hash) values (%s, %s, %s) returning id",
                            (email, nom, h)).fetchone()["id"]
        suite_finale = suite
        if type_espace == "organisation":
            hid = creer_organisation(c, nom_espace, uid, type_activite, siret)
            c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, %s)",
                      (hid, uid, list(ROLES)))
            suite_finale = f"/h/{hid}"
        elif type_espace == "prestataire":
            pid = c.execute("insert into prestataires (nom, cree_par) values (%s, %s) returning id", (nom_espace, uid)
                            ).fetchone()["id"]
            c.execute("insert into membres_prestataire (prestataire_id, user_id, admin) values (%s, %s, true)",
                      (pid, uid))
            suite_finale = f"/p/{pid}"
        # Arrivée par une invitation reçue à cette adresse : le lien de l'e-mail prouve déjà l'adresse.
        m = re.fullmatch(r"/invitation/([A-Za-z0-9_\-]+)", suite or "")
        inv = c.execute("select email from invitations where jeton_hash = %s",
                        (securite.empreinte_jeton(m.group(1)),)).fetchone() if m else None
        if inv and inv["email"].lower() == email:
            marquer_verifie(c, uid)
            return ouvrir_session(uid, suite_finale)
        envoyer_verification(c, uid, email, nom, suite_finale)
    return ouvrir_session(uid, "/verifier-email")


@app.post("/deconnexion")
def deconnexion():
    r = RedirectResponse("/connexion", status_code=303)
    r.delete_cookie(securite.COOKIE)
    return r


def cadre_organisation(request, moi) -> dict:
    """Contexte de la dernière organisation cliente ouverte, pour garder le menu latéral sur les pages générales."""
    ids = [str(o["id"]) for o in espaces_client(moi["id"])]
    derniere = request.cookies.get("callplot_org")
    hid = derniere if derniere in ids else (ids[0] if ids else None)
    return contexte_hotel(moi, hid, libre=True) if hid else {}


def profil(request, moi, **extra):
    """Mon profil : affiché dans le cadre de la dernière organisation ouverte, avec son menu latéral."""
    orgs = espaces_client(moi["id"])
    with db.web(moi["id"]) as c:
        prestas = [] if orgs else c.execute("select id, nom from prestataires order by nom").fetchall()
    for o in orgs:
        o["roles"] = ", ".join(NOMS_ROLES[r] for r in ROLES if r in db.roles(moi["id"], o["id"]))
    ids = [str(o["id"]) for o in orgs]
    derniere = request.cookies.get("callplot_org")
    hid = derniere if derniere in ids else (ids[0] if ids else None)
    ctx = contexte_hotel(moi, hid, libre=True) if hid else {}
    pctx = cadre_prestataire(moi) if not hid else {}
    return page(request, "compte.html" if hid else ("compte_presta.html" if pctx else "compte_seul.html"), moi=moi, **ctx,
                **pctx, mes_orgs=orgs, mes_prestas=prestas, menu="profil", **extra)


@app.get("/compte", response_class=HTMLResponse)
def compte(request: Request, info: str = ""):
    return profil(request, connecte(request), info=info)


@app.post("/compte/nom")
def changer_nom(request: Request, nom: str = Form(...)):
    moi = connecte(request)
    if not nom.strip():
        return profil(request, moi, erreur="Indiquez votre nom.")
    with db.proprio() as c:
        c.execute("update utilisateurs set nom = %s where id = %s", (nom.strip()[:120], moi["id"]))
    raise Redirection("/compte?info=" + quote("Nom enregistré."))


# ----------------------------------------------------------------- vérification de l'adresse e-mail
def page_verification(request, moi, **kw):
    return page(request, "verifier_email.html", moi=moi, mes_espaces=[], **kw)


@app.get("/verifier-email", response_class=HTMLResponse)
def verifier_email_page(request: Request, info: str = "", erreur: str = ""):
    moi = connecte(request, verifie=False)
    if moi["email_verifie_le"]:
        raise Redirection("/")
    return page_verification(request, moi, info=info, erreur=erreur)


def peut_renvoyer(c, request, moi):
    """Un envoi par minute au plus, et 5 par quart d'heure (limiteur commun aux e-mails)."""
    recent = c.execute("select 1 from codes_verification where utilisateur_id = %s "
                       "and cree_le > now() - interval '1 minute'", (moi["id"],)).fetchone()
    ip = request.client.host if request.client else "?"
    return not recent and securite.limiteur_emails.autorise(f"{ip}|{moi['email']}")


@app.post("/verifier-email/renvoyer")
def verifier_email_renvoyer(request: Request):
    moi = connecte(request, verifie=False)
    if moi["email_verifie_le"]:
        raise Redirection("/")
    with db.proprio() as c:
        if not peut_renvoyer(c, request, moi):
            raise Redirection("/verifier-email?erreur=" + quote(
                "Un e-mail vient déjà de partir. Patientez une minute avant d'en demander un autre."))
        envoyer_verification(c, moi["id"], moi["email"], moi["nom"] or "")
    raise Redirection("/verifier-email?info=" + quote(f"Un nouveau code vient d'être envoyé à {moi['email']}. "
                                                      "Le code précédent ne fonctionne plus."))


@app.post("/verifier-email/code")
def verifier_email_code(request: Request, code: str = Form("")):
    """Saisie du code à 8 chiffres reçu par e-mail : 5 essais par code, puis il faut en demander un nouveau."""
    moi = connecte(request, verifie=False)
    if moi["email_verifie_le"]:
        raise Redirection("/")
    code = re.sub(r"\D", "", code)
    with db.proprio() as c:
        cv = c.execute("select code_hash, suite, expire_le > now() valide, tentatives from codes_verification "
                       "where utilisateur_id = %s for update", (moi["id"],)).fetchone()
        if not cv or not cv["valide"] or cv["tentatives"] >= ESSAIS_CODE:
            erreur = ("Ce code a expiré. Cliquez sur « Recevoir un nouveau code »." if cv and not cv["valide"] else
                      "Trop d'essais avec ce code. Cliquez sur « Recevoir un nouveau code »." if cv else
                      "Aucun code en cours. Cliquez sur « Recevoir un nouveau code ».")
            return page_verification(request, moi, erreur=erreur)
        if len(code) != 8 or not securite.code_correct(moi["id"], code, cv["code_hash"]):
            n = c.execute("update codes_verification set tentatives = tentatives + 1 where utilisateur_id = %s "
                          "returning tentatives", (moi["id"],)).fetchone()["tentatives"]
            reste = ESSAIS_CODE - n
            erreur = ("Code incorrect. " + (f"Il vous reste {reste} essai{'s' if reste > 1 else ''}." if reste else
                      "Ce code ne fonctionne plus : demandez-en un nouveau."))
            return page_verification(request, moi, erreur=erreur, code=code)
        suite = cv["suite"]
        marquer_verifie(c, moi["id"])
    raise Redirection(suite if suite.startswith("/") and not suite.startswith("//") else "/")


@app.post("/verifier-email/changer")
def verifier_email_changer(request: Request, email: str = Form(...)):
    """Adresse mal saisie à l'inscription : on la corrige et on envoie un code à la nouvelle adresse."""
    moi = connecte(request, verifie=False)
    if moi["email_verifie_le"]:
        raise Redirection("/")
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise Redirection("/verifier-email?erreur=" + quote("Adresse e-mail invalide."))
    if email == moi["email"].lower():
        raise Redirection("/verifier-email?erreur=" + quote("C'est déjà l'adresse de votre compte."))
    with db.proprio() as c:
        if c.execute("select 1 from utilisateurs where lower(email) = %s", (email,)).fetchone():
            raise Redirection("/verifier-email?erreur=" + quote(
                "Un compte existe déjà avec cette adresse. Déconnectez-vous et connectez-vous avec elle."))
        if not peut_renvoyer(c, request, moi):
            raise Redirection("/verifier-email?erreur=" + quote(
                "Un e-mail vient déjà de partir. Patientez une minute avant de changer d'adresse."))
        c.execute("update utilisateurs set email = %s where id = %s", (email, moi["id"]))
        envoyer_verification(c, moi["id"], email, moi["nom"] or "")
    raise Redirection("/verifier-email?info=" + quote(f"Adresse modifiée. Un code vient d'être envoyé à {email}."))


@app.post("/compte/mot-de-passe")
def changer_mdp(request: Request, mot_de_passe: str = Form(...)):
    moi = connecte(request)
    if len(mot_de_passe) < 10:
        return profil(request, moi, erreur="Le mot de passe doit faire au moins 10 caractères.")
    with db.proprio() as c:
        c.execute("update utilisateurs set mot_de_passe_hash = %s where id = %s",
                  (securite.hacher_mot_de_passe(mot_de_passe), moi["id"]))
    raise Redirection("/compte?info=" + quote("Mot de passe enregistré."))


# ----------------------------------------------------------------- espaces
@app.get("/", response_class=HTMLResponse)
def accueil(request: Request):
    """Après connexion, on arrive directement sur le tableau de bord de son organisation."""
    moi = utilisateur(request)
    if not moi:
        return page(request, "accueil.html")
    if not moi["email_verifie_le"]:
        raise Redirection("/verifier-email")
    clients = [str(r["id"]) for r in espaces_client(moi["id"])]
    with db.web(moi["id"]) as c:
        prestataires = [str(r["id"]) for r in c.execute("select id from prestataires order by cree_le")]
    if not invitation_en_attente(moi):
        derniere = request.cookies.get("callplot_org")
        if clients:            # client (même s'il est aussi prestataire) : son tableau de bord
            raise Redirection(f"/h/{derniere if derniere in clients else clients[0]}")
        if prestataires:       # prestataire : son espace, la liste de ses clients
            raise Redirection(f"/p/{prestataires[0]}")
    return espaces(request)


@app.get("/espaces", response_class=HTMLResponse)
def espaces(request: Request):
    moi = connecte(request)
    with db.web(moi["id"]) as c:
        hotels = c.execute("select id, nom, a_role(id,'administration') adm, a_role(id,'consultation') con, "
                           "a_role(id,'integration') integ from hotels order by nom").fetchall()
        prestataires = c.execute("select id, nom from prestataires order by nom").fetchall()
    with db.proprio() as c:
        invitations = c.execute(
            "select i.id, i.sens, i.cible, i.roles::text[] roles, h.nom hotel, p.nom prestataire from invitations i "
            "join hotels h on h.id = i.hotel_id left join prestataires p on p.id = i.prestataire_id "
            "where lower(i.email) = %s and i.accepte_le is null and i.refuse_le is null and i.annule_le is null and i.inutile_le is null and i.expire_le > now() "
            "order by i.expire_le", (moi["email"].lower(),)).fetchall()
    for h in hotels:
        h["roles"] = ", ".join(NOMS_ROLES[r] for r, k in (("administration", "adm"), ("consultation", "con"),
                                                           ("integration", "integ")) if h[k])
    return page(request, "espaces.html", moi=moi, hotels=hotels, prestataires=prestataires, invitations=invitations)


@app.post("/espaces/hotel")
def nouvel_hotel(request: Request, nom: str = Form(...), type_activite: str = Form("autre")):
    moi = connecte(request)
    with db.proprio() as c:
        hid = creer_organisation(c, nom.strip(), moi["id"], type_activite)
        c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, %s)", (hid, moi["id"], list(ROLES)))
    raise Redirection(f"/h/{hid}")


@app.post("/espaces/prestataire")
def nouveau_prestataire(request: Request, nom: str = Form(...)):
    moi = connecte(request)
    with db.proprio() as c:
        pid = c.execute("insert into prestataires (nom, cree_par) values (%s, %s) returning id",
                        (nom.strip(), moi["id"])).fetchone()["id"]
        c.execute("insert into membres_prestataire values (%s, %s, true)", (pid, moi["id"]))
    raise Redirection(f"/p/{pid}")


# ----------------------------------------------------------------- notifications
@app.get("/notifications", response_class=HTMLResponse)
def notifications_page(request: Request):
    moi = connecte(request)
    ctx = cadre_organisation(request, moi)
    pctx = cadre_prestataire(moi) if not ctx else {}
    return page(request, "notifications.html" if ctx else ("notifications_presta.html" if pctx else "notifications_seul.html"),
                moi=moi, **ctx, **pctx, liste=notif.toutes(moi["id"]), menu="notifications")


@app.post("/notifications/tout-lu")
def notifications_tout_lu(request: Request, suite: str = Form("/notifications")):
    moi = connecte(request)
    notif.tout_lire(moi["id"])
    raise Redirection(suite if suite.startswith("/") and not suite.startswith("//") else "/notifications")


@app.get("/notifications/{nid}")
def notification_ouvrir(request: Request, nid: int):
    moi = connecte(request)
    lien = notif.ouvrir(moi["id"], nid)
    raise Redirection(lien if lien and lien.startswith("/") and not lien.startswith("//") else "/notifications")


# ----------------------------------------------------------------- organisation
def alertes_abonnement(h, abo, admin):
    hid, a = h["id"], []
    if abo["statut"] == "essai" and abo["jours"] <= 3:
        a.append({"classe": "att", "texte": f"<strong>Votre essai gratuit se termine dans {abo['jours']} jour(s)</strong> "
                  f"(le {abo['fin']}). Ensuite, seuls le paiement et l'export resteront accessibles jusqu'à la souscription.",
                  "lien": f"/h/{hid}/abonnement?vue=formules" if admin else None, "bouton": "Choisir une formule"})
    if not h["transcription"] or abo["statut"] == "termine":
        return a
    u, q = abo["utilisees"], abo["quota"]
    hfr = lambda x: f"{x:.1f} h".replace(".", ",")
    if abo["pause"]:
        cause = (f"Les {abonnement.ESSAI_HEURES} h de l'essai sont utilisées." if abo["statut"] == "essai" else
                 f"Forfait de {q:.0f} h et plafond de dépassement atteints.")
        a.append({"classe": "ko", "texte": f"<strong>Analyse des conversations en pause.</strong> {cause} Les statistiques "
                  f"continuent ; les nouveaux appels ne sont pas résumés.",
                  "lien": f"/h/{hid}/abonnement" if admin else None, "bouton": "Voir mon abonnement"})
    elif abo["statut"] == "actif" and abo["hors_forfait"] > 0:
        a.append({"classe": "info", "texte": f"<strong>Forfait dépassé : {hfr(u)} utilisées sur {q:.0f} h.</strong> "
                  f"{hfr(abo['hors_forfait'])} supplémentaires, soit {abonnement.euros(abo['cout_hors_forfait'])} HT "
                  f"sur un plafond de {abonnement.euros(abo['plafond'])} par mois.",
                  "lien": f"/h/{hid}/abonnement" if admin else None, "bouton": "Modifier le plafond"})
    elif q and abo["pct"] >= 0.8:
        a.append({"classe": "att", "texte": f"<strong>{hfr(u)} d'analyse utilisées sur {q:.0f} h "
                  f"({abo['pct']:.0%}).</strong> " + ("Au-delà, l'analyse se met en pause jusqu'à la souscription."
                  if abo["statut"] == "essai" else "Au-delà, chaque heure est facturée selon votre formule, dans la "
                  "limite de votre plafond."), "lien": f"/h/{hid}/abonnement" if admin else None,
                  "bouton": "Voir ma consommation"})
    return a


def contexte_hotel(moi, hid, libre=False):
    """Rôles, abonnement et alertes de l'organisation. libre=True pour les pages ouvertes même accès suspendu."""
    roles = db.roles(moi["id"], hid)
    if not roles:
        raise HTTPException(403, "Vous n'avez pas accès à cette organisation.")
    h = hotel(hid)
    admin = "administration" in roles
    concerne = admin or "consultation" in roles       # un prestataire en Intégration seule n'est pas concerné
    with db.proprio() as c:
        abo = abonnement.etat(h, abonnement.heures_utilisees(c, hid))
        retour_presta = None
        if not c.execute("select 1 from membres_hotel where hotel_id = %s and user_id = %s", (hid, moi["id"])).fetchone():
            r = c.execute("select a.prestataire_id from acces_prestataire a join membres_prestataire m on "
                          "m.prestataire_id = a.prestataire_id where a.hotel_id = %s and m.user_id = %s "
                          "and a.statut = 'actif' limit 1", (hid, moi["id"])).fetchone()
            retour_presta = r and r["prestataire_id"]
    bloque = abo["bloque"] and concerne
    with db.proprio() as c:      # cloche et e-mail : surveillance.passage(), une fois par heure
        suivi = surveillance.etat(c, h) if concerne or "integration" in roles else None
    enreg = suivi if suivi and suivi["niveau"] in ("aucun", "partiel") else None
    if bloque and not libre:
        raise Redirection(f"/h/{hid}/abonnement" if admin else f"/h/{hid}/export")
    abo["lien"] = f"/h/{hid}/abonnement" if admin else None
    if concerne:
        notifier_abonnement(h, abo)
    alertes = alertes_abonnement(h, abo, admin) if concerne else []
    if suivi and suivi["niveau"] != "desactive" and (admin or "integration" in roles):
        titre, texte = surveillance.message(suivi["niveau"], suivi, h["nom"])
        alertes.append({"classe": {"aucun": "ko", "echec": "att", "partiel": "att"}[suivi["niveau"]],
                        "texte": f"<strong>{escape(titre)}.</strong> {escape(texte)}",
                        "lien": surveillance.lien(hid, suivi["niveau"], admin) if admin or suivi["niveau"] != "echec" else None,
                        "bouton": "Voir le réglage" if suivi["niveau"] == "echec" else "Voir le guide"})
    return {"h": h, "roles": roles, "retour_presta": retour_presta, "enreg": enreg, "suivi": suivi,
            "roles_libelle": ", ".join(NOMS_ROLES[r] for r in ROLES if r in roles),
            "abo": abo if concerne else None, "bloque": bloque, "alertes": alertes}


def notifier_abonnement(h, abo):
    """Les alertes d'abonnement deviennent aussi des notifications (une seule fois chacune) pour les administrateurs."""
    hid, mois, n = h["id"], datetime.now().strftime("%Y-%m"), []
    if abo["statut"] == "essai" and abo["jours"] <= 3:
        n.append((f"essai-j3-{hid}", f"Votre essai gratuit se termine le {abo['fin']}",
                  "Choisissez une formule pour garder l'accès à votre espace.", f"/h/{hid}/abonnement?vue=formules"))
    if abo["statut"] == "termine":
        n.append((f"essai-fin-{hid}-{h.get('termine_le') or ''}", "Votre accès est suspendu",
                  "Choisissez une formule pour rouvrir votre espace. L'export reste disponible.", f"/h/{hid}/abonnement"))
    elif h["transcription"] and abo["pause"]:
        n.append((f"quota100-{hid}-{mois}", "Analyse des conversations en pause",
                  "Votre forfait est entièrement utilisé : les nouveaux appels ne sont plus résumés.", f"/h/{hid}/abonnement"))
    elif h["transcription"] and abo["quota"] and abo["pct"] >= 0.8:
        n.append((f"quota80-{hid}-{mois}", f"{abo['pct']:.0%} de votre forfait d'analyse utilisé",
                  "Au-delà de 100 %, " + ("l'analyse se met en pause." if abo["statut"] == "essai" else
                                          "les heures sont facturées dans la limite de votre plafond."), f"/h/{hid}/abonnement"))
    if n:
        with db.proprio() as c:
            for cle, titre, texte, lien in n:
                notif.pour_organisation(c, hid, titre, texte, lien, cle=cle, roles=("administration",))


def connexion_de_l_hotel(c, hid):
    return c.execute(
        "select cx.*, p.nom prestataire from pbx_connexions cx left join prestataires p on p.id = cx.prestataire_id "
        "where cx.archive_le is null and (cx.hotel_id = %s or cx.id in (select connexion_id from postes "
        "where hotel_id = %s and valable_au is null union select connexion_id from numeros where hotel_id = %s)) "
        "order by cx.connecte_le desc nulls last limit 1", (hid, hid, hid)).fetchone()


def archiver_ancien_standard(c, hid, garder_cx):
    """L'organisation passe sur un autre standard : l'ancien n'est plus lu. Son historique d'appels reste,
    ses téléphones sont clos (un même numéro de poste peut désigner un autre téléphone sur le nouveau),
    et les enregistrements encore en attente ne seront jamais demandés au nouveau standard."""
    anciens = [r["id"] for r in c.execute(
        "select id from pbx_connexions where id <> %s and archive_le is null and (hotel_id = %s or id in "
        "(select connexion_id from postes where hotel_id = %s and valable_au is null "
        "union select connexion_id from numeros where hotel_id = %s))", (garder_cx, hid, hid, hid))]
    for cx_id in anciens:
        c.execute("update postes set valable_au = current_date where connexion_id = %s and hotel_id = %s "
                  "and valable_au is null", (cx_id, hid))
        c.execute("delete from numeros where connexion_id = %s and hotel_id = %s", (cx_id, hid))
        c.execute("update traitements_audio t set statut = 'absent', erreur = 'Standard remplacé', maj_le = now() "
                  "from appels a where a.id = t.appel_id and a.connexion_id = %s and a.hotel_id = %s "
                  "and t.statut in ('attendu', 'en_cours', 'erreur')", (cx_id, hid))
        # Le PBX propre à l'organisation est archivé ; un PBX mutualisé continue pour les autres clients.
        c.execute("update pbx_connexions set archive_le = now(), secret_chiffre = null "
                  "where id = %s and hotel_id = %s", (cx_id, hid))
        collecte.oublier(cx_id, c)
    if anciens:
        # Le nouveau standard ne reprend pas ce qui précède le dernier appel déjà importé : pas de doublon si
        # c'est le même appareil sous une autre adresse, pas d'historique d'un autre standard mélangé.
        c.execute("update pbx_connexions set frontiere = (select max(uid) from appels where hotel_id = %s "
                  "and connexion_id = any(%s)) where id = %s and frontiere is null", (hid, anciens, garder_cx))
    return len(anciens)


def etat_connexion(hid):
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        derniere = c.execute("select fin, erreur from collectes where connexion_id = %s order by id desc limit 1",
                             (cx["id"],)).fetchone() if cx else None
        invitation = c.execute("select email, expire_le from invitations where hotel_id = %s and cible = 'prestataire' "
                               "and sens = 'hotel_invite' and accepte_le is null and annule_le is null and inutile_le is null and expire_le > now() "
                               "order by expire_le desc limit 1", (hid,)).fetchone()
    return {"cx": cx, "derniere": derniere, "invitation": invitation}


# Pages du tableau de bord : adresse → (onglet des statistiques, titre, question à laquelle la page répond)
ONGLETS = {"telephonie": ("telephonie", "Téléphonie", "Combien d'appels, à quelle heure, et combien sont décrochés ?"),
           "conversations": ("conversationnel", "Conversations",
                             "De quoi parlent vos appelants, et obtiennent-ils une réponse ?"),
           "transferts": ("transferts", "Transferts", "Les appels transférés aboutissent-ils au bon service ?"),
           "multilingue": ("multilingue", "Analyse multilingue", "Dans quelles langues vous appelle-t-on ?")}
ANCIENS_ONGLETS = {v[0]: k for k, v in ONGLETS.items()}
CARTES_ENSEMBLE = "tel-tuiles,tel-volume,tr-tuiles,cv-sujets"


def pilotage(request, hid):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    if "consultation" not in ctx["roles"]:
        raise Redirection(f"/h/{hid}/integration")
    return moi, ctx


@app.get("/h/{hid}", response_class=HTMLResponse)
def ensemble(request: Request, hid: str, onglet: str = ""):
    if onglet in ANCIENS_ONGLETS:            # anciennes adresses /h/<id>?onglet=…
        raise Redirection(f"/h/{hid}/tableau/{ANCIENS_ONGLETS[onglet]}")
    moi, ctx = pilotage(request, hid)
    mer = mise_en_route(hid, ctx["h"]) if "administration" in ctx["roles"] else None
    return page(request, "ensemble.html", moi=moi, **ctx, **etat_connexion(hid), periodes=stats.PERIODES,
                appels=indicateurs.appels(moi["id"], hid, 8), cartes_ids=CARTES_ENSEMBLE, menu="ensemble", mer=mer)


def mise_en_route(hid, h) -> dict:
    """Checklist « Mise en route » de la vue d'ensemble : ce qui reste à faire pour bien utiliser CallPlot."""
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        tels = c.execute("select p.numero, s.nom from postes p left join services s on s.id = p.service_id "
                         "where p.hotel_id = %s and p.valable_au is null", (hid,)).fetchall()
        appels = c.execute("select count(*) n from appels where hotel_id = %s", (hid,)).fetchone()["n"]
        analyses = c.execute("select count(*) n from traitements_audio where hotel_id = %s and statut = 'traite'",
                             (hid,)).fetchone()["n"]
        equipe = c.execute("select (select count(*) from membres_hotel where hotel_id = %s) + (select count(*) from "
                           "invitations where hotel_id = %s and cible <> 'prestataire') n", (hid, hid)).fetchone()["n"]
    techniques = sum(tel.nom_technique(t["nom"], t["numero"]) for t in tels)
    etapes = [
        {"fait": bool(cx and cx["connecte_le"]), "titre": "Connecter le standard", "lien": f"/h/{hid}/standard",
         "texte": "Vous-même ou votre prestataire, en 4 étapes."},
        {"fait": bool(tels) and not techniques, "titre": "Donner un nom parlant aux téléphones", "lien": f"/h/{hid}/telephones",
         "texte": f"{techniques} téléphone(s) ont encore un nom technique." if techniques else
                  "« Réception » se lit mieux que « 1001 » dans les statistiques."},
        {"fait": appels > 0, "titre": "Recevoir un premier appel", "lien": f"/h/{hid}/journal",
         "texte": "Appelez votre numéro : l'appel apparaît dans le journal sous 5 minutes."},
        {"fait": equipe > 1, "titre": "Inviter l'équipe", "lien": f"/h/{hid}/membres",
         "texte": "Administration pour gérer, Consultation pour suivre les statistiques."},
    ]
    if h["transcription"]:
        etapes.append({"fait": analyses > 0, "titre": "Recevoir une première conversation analysée",
                       "lien": f"/h/{hid}/standard#enregistrement",
                       "texte": "Il faut que l'enregistrement des appels soit activé dans Yeastar (guide pas à pas)."})
    faites = sum(e["fait"] for e in etapes)
    return {"etapes": etapes, "faites": faites, "total": len(etapes), "fini": faites == len(etapes),
            "analyse_proposee": not h["transcription"]}


@app.get("/h/{hid}/tableau/{vue}", response_class=HTMLResponse)
def tableau(request: Request, hid: str, vue: str):
    if vue not in ONGLETS:
        raise HTTPException(404, "Cette page n'existe pas.")
    moi, ctx = pilotage(request, hid)
    onglet, titre, question = ONGLETS[vue]
    return page(request, "hotel.html", moi=moi, **ctx, **etat_connexion(hid), onglet=onglet, titre=titre,
                question=question, periodes=stats.PERIODES, menu=onglet)


PERIODES_LISTE = {"tout": "Tout l'historique", **stats.PERIODES}
DATE_HEURE = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?")


def periode_demandee(h, periode: str, du: str, au: str) -> dict:
    """Période d'une page (journal, export) : raccourci ou « Personnalisée » avec dates et heures."""
    fuseau = h.get("fuseau") or "Europe/Paris"
    if periode in ("dates", "") and du and au and DATE_HEURE.fullmatch(du) and DATE_HEURE.fullmatch(au):
        debut, fin, _, _, libelle = stats.bornes("", fuseau, du, au)
        return {"periode": "dates", "du": du[:16] if "T" in du else du + "T00:00",
                "au": au[:16] if "T" in au else au + "T23:59", "debut": debut, "fin": fin, "libelle": libelle}
    if periode in stats.PERIODES:
        debut, fin, _, _, libelle = stats.bornes(periode, fuseau)
        return {"periode": periode, "du": "", "au": "", "debut": debut, "fin": fin, "libelle": libelle}
    return {"periode": "tout", "du": "", "au": "", "debut": None, "fin": None, "libelle": PERIODES_LISTE["tout"]}


def _requete_periode(p) -> str:
    if p["periode"] == "dates":
        return "?" + "&".join(f"{k}={quote(p[k])}" for k in ("du", "au"))
    return f"?periode={p['periode']}" if p["periode"] != "tout" else ""


@app.get("/h/{hid}/journal", response_class=HTMLResponse)
def journal(request: Request, hid: str, periode: str = "", du: str = "", au: str = "", filtre: str = "", q: str = "",
            appel: int | None = None, fil: int | None = None):
    moi, ctx = pilotage(request, hid)
    appel = appel or fil                         # ?fil= : ancien lien vers la fiche d'un client
    p = periode_demandee(ctx["h"], periode, du, au)
    limite = 200 if p["periode"] == "tout" else 1000
    filtre = filtre if filtre in indicateurs.FILTRES else ""
    q = q.strip()[:100]
    tous = indicateurs.appels(moi["id"], hid, limite, p["debut"], p["fin"])
    requete = _requete_periode(p)

    def lien(f):
        return requete + ("&" if requete else "?") + f"filtre={f}" if f else (requete or "?")
    return page(request, "journal.html", moi=moi, **ctx, **etat_connexion(hid), per=p, periodes_liste=PERIODES_LISTE,
                appels=indicateurs.filtrer(tous, filtre, q), total=len(tous), t=indicateurs.tuiles(tous), limite=limite,
                filtre=filtre, q=q, filtres=indicateurs.FILTRES, liens={f: lien(f) for f in ["", *indicateurs.FILTRES]},
                detail=indicateurs.detail_appel(moi["id"], hid, appel) if appel else None,
                fil=indicateurs.fil_client(moi["id"], hid, appel) if appel else None,
                numeros_mode=ctx["h"].get("numeros_mode") or "aucun", requete=requete, menu="journal")


@app.get("/h/{hid}/journal/appel/{appel_id}", response_class=HTMLResponse)
def journal_appel(request: Request, hid: str, appel_id: int):
    """Un appel ouvert depuis le journal : son parcours en schéma et la fiche de son client, côte à côte."""
    moi, ctx = pilotage(request, hid)
    detail = indicateurs.detail_appel(moi["id"], hid, appel_id)
    if not detail:
        raise HTTPException(404, "Appel introuvable.")
    return tpl.TemplateResponse(request, "partiels/appel_detail.html",
                                {"detail": detail, "fil": indicateurs.fil_client(moi["id"], hid, appel_id),
                                 "h": ctx["h"]})


def exiger_export(moi, hid):
    ctx = contexte_hotel(moi, hid, libre=True)
    exiger(moi, hid, "consultation")
    fin = (ctx["abo"] or {}).get("export_jusquau")
    if fin and fin < datetime.now(timezone.utc):
        raise HTTPException(410, "Le délai d'export de 90 jours après la fin de l'abonnement est passé.")
    return ctx


@app.get("/h/{hid}/journal.csv")
def journal_csv(request: Request, hid: str, periode: str = "", du: str = "", au: str = ""):
    moi = connecte(request)
    ctx = exiger_export(moi, hid)
    p = periode_demandee(ctx["h"], periode, du, au)
    sortie = io.StringIO()
    w = csv.writer(sortie, delimiter=";")
    w.writerow(["Date", "Type", "Appelant (empreinte)", "Rappel", "Parcours", "Transfert", "Durée (s)", "Statut",
                "Langue", "Synthèse", "Résultat", "Ressenti", "À rappeler", "Suivi", "Lien avec les appels précédents"])
    for a in indicateurs.appels(moi["id"], hid, 1_000_000, p["debut"], p["fin"]):
        w.writerow([a["debut"].strftime("%Y-%m-%d %H:%M:%S") if a["debut"] else "", a["type"] or "",
                    a["appelant"] or "", "oui" if a.get("rappels") else "", a["parcours"] or "",
                    "oui" if a.get("transfere") else "", a.get("traitement_s") or a.get("duree_s") or "",
                    a["statut"] or "", a.get("langue") or "", a.get("resume") or "", a.get("issue") or "",
                    a.get("ressenti") or "", {True: "oui", False: "non"}.get(a.get("a_rappeler"), ""),
                    " · ".join(x for x in (a.get("suivi_service"), a.get("suivi")) if x), a.get("contexte") or ""])
    nom = re.sub(r"[^A-Za-z0-9]+", "-", ctx["h"]["nom"]).strip("-").lower() or "organisation"
    return Response("\ufeff" + sortie.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="callplot-journal-{nom}'
                             + (f'-{p["debut"]:%Y%m%d-%H%M}-{p["fin"]:%Y%m%d-%H%M}' if p["debut"] else "") + '.csv"'})


@app.get("/h/{hid}/export", response_class=HTMLResponse)
def export(request: Request, hid: str):
    moi = connecte(request)
    ctx = exiger_export(moi, hid)
    return page(request, "export.html", moi=moi, **ctx, menu="export", periodes_liste=PERIODES_LISTE,
                per=periode_demandee(ctx["h"], "tout", "", ""))


VUES_RAPPORTS = {"analyse": "analyse", "historique": "historique", "automatiques": "automatiques",
                 "documents": "documents"}


@app.get("/h/{hid}/rapports", response_class=HTMLResponse)
@app.get("/h/{hid}/rapports/{vue}", response_class=HTMLResponse)
def rapports(request: Request, hid: str, vue: str = "analyse", q: str = "", info: str = "", erreur: str = "",
             genre: str = "", du: str = "", au: str = "", periode: str = "", cible: list[str] = Query(default=[])):
    if vue == "generes":          # ancien onglet : l'historique est désormais sous les comptes rendus automatiques
        raise Redirection(f"/h/{hid}/rapports/automatiques#historique")
    if vue not in VUES_RAPPORTS:
        raise HTTPException(404, "Cette page n'existe pas.")
    moi, ctx = pilotage(request, hid)
    donnees = {}
    sql_docs = ("select d.id, d.genre, d.titre, d.cree_le, d.maj_le, d.envois, d.programme_id, d.contenu->>'periode' periode, "
                "d.contenu->>'demande' demande, jsonb_array_length(coalesce(d.contenu->'echanges', '[]')) / 2 tours, "
                "u.nom auteur, p.nom programme from documents d left join utilisateurs u on u.id = d.cree_par "
                "left join comptes_rendus_programmes p on p.id = d.programme_id where d.hotel_id = %s ")
    with db.proprio() as c:
        if vue == "automatiques":
            donnees["programmes"] = c.execute(
                "select p.*, u.nom auteur, (select count(*) from documents d where d.programme_id = p.id) envoyes "
                "from comptes_rendus_programmes p left join utilisateurs u on u.id = p.cree_par "
                "where p.hotel_id = %s order by p.cree_le", (hid,)).fetchall()
            donnees.update(frequences=cr.FREQUENCES, periodes_cr=cr.PERIODES_IMMEDIATES, couvertures=cr.COUVERTURES,
                           modeles=cr.MODELES, jours=cr.JOURS, telephones_cibles=services_hotel(c, hid),
                           libelle_programme=cr.libelle_programme, ia_active=config.IA_ACTIVE)
            donnees["docs"] = c.execute(sql_docs + "and d.genre = 'compte_rendu' order by d.cree_le desc limit 100",
                                        (hid,)).fetchall()
        elif vue == "historique":
            donnees["docs"] = c.execute(sql_docs + "and d.genre = 'document' order by d.maj_le desc limit 200",
                                        (hid,)).fetchall()
        elif vue == "analyse":
            tels = services_hotel(c, hid)
            per = periode_analyse(ctx["h"], periode or ("dates" if du and au else "7j"), du, au)
            donnees.update(periodes_analyse=PERIODES_ANALYSE, telephones_cibles=tels, ia_active=config.IA_ACTIVE,
                           per=per or periode_analyse(ctx["h"], "7j", "", ""), cibles_choisies=[x for x in cible if x in tels],
                           pause=bool(ctx["abo"] and ctx["abo"].get("pause")), exemples=EXEMPLES_ANALYSE,
                           adresse_rapport=config.RAPPORT_ADRESSE if demandes_email.actif() else "",
                           docs=c.execute(sql_docs + "and d.genre = 'document' order by d.maj_le desc limit 5",
                                          (hid,)).fetchall())
        elif vue == "documents":
            where, args = "", [hid]
            if genre in ("compte_rendu", "document", "alerte"):
                where += "and d.genre = %s "
                args.append(genre)
            for borne, op, plus in ((du, ">=", 0), (au, "<", 1)):
                if borne and re.fullmatch(r"\d{4}-\d{2}-\d{2}", borne):
                    where += f"and d.cree_le {op} (%s::date + {plus}) "
                    args.append(borne)
            donnees["docs"] = c.execute(sql_docs + where + "order by d.cree_le desc limit 500", args).fetchall()
            donnees["filtre"] = {"genre": genre, "du": du, "au": au}
    return page(request, "rapports.html", moi=moi, **ctx, vue=vue, q=q.strip()[:300], menu=vue, info=info,
                erreur=erreur, **donnees)


# ----------------------------------------------------------------- demandes à suivre
@app.get("/h/{hid}/demandes", response_class=HTMLResponse)
def page_demandes(request: Request, hid: str, info: str = ""):
    """Demandes à suivre, en trois colonnes : la liste triée par priorité, la fiche ouverte, le contexte du contact.
    Sans fiche choisie, la première à traiter s'ouvre. Une journée sans fiche est un résultat normal."""
    return _ecran_demandes(request, hid, None, info)


@app.get("/h/{hid}/demandes/{did}", response_class=HTMLResponse)
def fiche_demande(request: Request, hid: str, did: int, info: str = ""):
    return _ecran_demandes(request, hid, did, info)


def _ecran_demandes(request: Request, hid: str, did: int | None, info: str):
    moi, ctx = pilotage(request, hid)
    f = numero = fil = contact = None
    with db.proprio() as c:
        listes = suivi.liste(c, hid)
        choisie = did
        did = did or suivi.premiere(listes)
        if did:
            f = suivi.fiche(c, hid, did)
            if not f:
                raise HTTPException(404, "Demande introuvable.")
            # Le numéro ne s'affiche que sur une fiche ouverte exprès, jamais sur la page de liste.
            numero = suivi.numero_a_rappeler(c, did) if f["ouverte"] and choisie else None
            fil = recit.fil(c, did)
            contact = suivi.contexte_contact(c, hid, did)
            notes = c.execute("""select n.texte, n.cree_le, coalesce(u.nom, split_part(u.email, '@', 1)) auteur
                                   from notes_demandes n left join utilisateurs u on u.id = n.auteur
                                  where n.demande_id = %s order by n.cree_le""", (did,)).fetchall()
    fiche_client = None
    if f and f["d"]["appel_origine_id"]:
        fiche_client = indicateurs.fil_client(moi["id"], hid, f["d"]["appel_origine_id"])
        if fiche_client and not numero:      # le numéro ne s'affiche que sur une fiche ouverte exprès
            fiche_client["numero"] = fiche_client["numero_a_rappeler"] = None
    with db.proprio() as c:
        a_classer = correspondants.a_classer(c, hid, suivi.maintenant_local(c, hid))
    return page(request, "demandes.html", moi=moi, **ctx, menu="demandes", info=info, listes=listes, a_classer=a_classer,
                etats=suivi.ETATS, f=f, numero=numero, fil=fil, contact=contact, choisie=did,
                fiche_client=fiche_client, notes=notes if f else [],
                issues=suivi.ISSUES, corrections=suivi.CORRECTIONS, suites=suivi.SUITES, priorites=suivi.PRIORITES)


@app.post("/h/{hid}/demandes/{did}/repondre")
async def repondre_demande(request: Request, hid: str, did: int):
    """Réponse de l'équipe à la question de la fiche ; l'état est recalculé tout de suite."""
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    choix = str(f.get("choix") or "")
    info = "Réponse enregistrée."
    with db.proprio() as c:
        if not c.execute("select 1 from demandes where id = %s and hotel_id = %s", (did, hid)).fetchone():
            raise HTTPException(404, "Demande introuvable.")
        if choix in ("lien_oui", "lien_non"):
            appel = int(f.get("appel_id") or 0)
            if not c.execute("select 1 from demande_appels where demande_id = %s and appel_id = %s", (did, appel)).fetchone():
                raise HTTPException(400, "Appel inconnu pour cette demande.")
            suivi.trancher_lien(c, did, appel, choix == "lien_oui", moi["id"])
        elif choix == "fait":
            action = int(f.get("action_id") or 0)
            if not c.execute("select 1 from actions where id = %s and demande_id = %s", (action, did)).fetchone():
                raise HTTPException(400, "Action inconnue pour cette demande.")
            suivi.declarer_action_faite(c, did, action, moi["id"])
        elif choix in suivi.ISSUES:
            montant = str(f.get("montant") or "").replace(",", ".").replace(" ", "").strip()
            suivi.corriger(c, did, choix, moi["id"],
                           montant=float(montant) if re.fullmatch(r"\d{1,9}(\.\d{1,2})?", montant) else None)
        elif choix in ("tentative", "client_joint", "reserve_au_rappel", "deja_traitee"):
            source = suivi.decision_source(c, did)
            if choix == "reserve_au_rappel":
                suivi.corriger(c, did, "reservee", moi["id"])
                suivi.enregistrer_retour(c, source["id"], moi["id"], suite="reservee")
                info = "Réservation confirmée pendant le rappel : la fiche est close."
            elif choix == "deja_traitee":
                suivi.corriger(c, did, "sans_objet", moi["id"])
                suivi.enregistrer_retour(c, source["id"], moi["id"], pertinence="non", correction="deja_traitee")
                info = "Demande déjà traitée : la fiche est close et la correction est notée."
            else:
                suivi.enregistrer_retour(c, source["id"], moi["id"], suite=choix)
                info = "Suite notée : la fiche reste ouverte."
        elif choix == "pas_encore":
            action = int(f.get("action_id") or 0)
            if action and c.execute("select 1 from actions where id = %s and demande_id = %s", (action, did)).fetchone():
                suivi.confirmer_a_faire(c, did, action, moi["id"])
            info = "D'accord : la fiche reste à traiter."
        else:
            raise HTTPException(400, "Réponse inconnue.")
        suivi.recalculer(c, did, suivi.maintenant_local(c, hid))
    raise Redirection(f"/h/{hid}/demandes/{did}?info=" + quote(info))


@app.get("/h/{hid}/numeros-frequents", response_class=HTMLResponse)
def numeros_frequents(request: Request, hid: str, info: str = ""):
    """Les numéros qui appellent ou que l'hôtel appelle le plus : l'équipe dit lesquels ne sont pas des clients."""
    moi, ctx = pilotage(request, hid)
    with db.proprio() as c:
        liste = correspondants.frequents(c, hid, suivi.maintenant_local(c, hid))
    return page(request, "numeros_frequents.html", moi=moi, **ctx, menu="demandes", info=info, liste=liste,
                categories=correspondants.CATEGORIES, explications=correspondants.EXPLICATIONS,
                jours=correspondants.JOURS, seuil=correspondants.SEUIL_APPELS)


@app.post("/h/{hid}/numeros-frequents")
async def classer_numero(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    code, categorie = str(f.get("code") or ""), str(f.get("categorie") or "")
    if categorie not in correspondants.CATEGORIES:
        raise HTTPException(400, "Catégorie inconnue.")
    with db.proprio() as c:
        # seul un numéro de la liste peut être classé : le code court suffit à le retrouver
        cible = next((r for r in correspondants.frequents(c, hid, suivi.maintenant_local(c, hid)) if r["code"] == code), None)
        if not cible:
            raise HTTPException(404, "Numéro introuvable dans la liste.")
        r = correspondants.classer(c, hid, cible["empreinte"], categorie, moi["id"])
    texte = f"#{code} classé « {correspondants.CATEGORIES[categorie]} » : {r['appels']} appel(s) mis à jour"
    texte += f", {r['fiches_closes']} fiche(s) close(s)." if r["fiches_closes"] else "."
    raise Redirection(f"/h/{hid}/numeros-frequents?info=" + quote(texte))


@app.post("/h/{hid}/numeros-frequents/lignes")
async def lignes_sur_place(request: Request, hid: str):
    """Relais : les lignes cochées sont celles des clients déjà sur place (ex. la file « IA Chambre »)."""
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    code = str(f.get("code") or "")
    with db.proprio() as c:
        cible = next((r for r in correspondants.frequents(c, hid, suivi.maintenant_local(c, hid))
                      if r["code"] == code and r["categorie"] == "relais"), None)
        if not cible:
            raise HTTPException(404, "Relais introuvable dans la liste.")
        lignes = [k[6:] for k in f if k.startswith("ligne_")]
        r = correspondants.regler_lignes(c, hid, cible["empreinte"], lignes, moi["id"])
    texte = f"#{code} : {len(lignes)} ligne(s) « clients sur place »"
    texte += f", {r['fiches_closes']} fiche(s) close(s)." if r["fiches_closes"] else "."
    raise Redirection(f"/h/{hid}/numeros-frequents?info=" + quote(texte))


@app.post("/h/{hid}/demandes/{did}/note")
async def note_demande(request: Request, hid: str, did: int):
    """Une note libre de l'équipe sur la demande."""
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    texte = str(f.get("texte") or "").strip()[:2000]
    with db.proprio() as c:
        if not c.execute("select 1 from demandes where id = %s and hotel_id = %s", (did, hid)).fetchone():
            raise HTTPException(404, "Demande introuvable.")
        if texte:
            c.execute("insert into notes_demandes (demande_id, auteur, texte) values (%s, %s, %s)", (did, moi["id"], texte))
    raise Redirection(f"/h/{hid}/demandes/{did}?info=" + quote("Note enregistrée." if texte else "Note vide, rien n'est enregistré.")
                      + "#notes")


@app.post("/h/{hid}/demandes/{did}/retour")
async def retour_demande(request: Request, hid: str, did: int):
    """Deux réponses indépendantes : la fiche était-elle pertinente à ce moment-là, et quelle a été la suite."""
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    pertinence = f.get("pertinence") if f.get("pertinence") in ("oui", "non", "impossible") else None
    correction = f.get("correction") if f.get("correction") in suivi.CORRECTIONS else None
    suite = f.get("suite") if f.get("suite") in suivi.SUITES else None
    montant = str(f.get("montant") or "").replace(",", ".").replace(" ", "").strip()
    with db.proprio() as c:
        fi = suivi.fiche(c, hid, did)
        if not fi:
            raise HTTPException(404, "Demande introuvable.")
        criteres = {x["critere"] for x in fi["criteres_source"]}
        suivi.enregistrer_retour(c, fi["source"]["id"], moi["id"], pertinence=pertinence,
                                 critere=f.get("critere") if f.get("critere") in criteres else None,
                                 correction=correction if pertinence == "non" else None, suite=suite,
                                 montant=float(montant) if re.fullmatch(r"\d{1,9}(\.\d{1,2})?", montant) else None,
                                 commentaire=str(f.get("commentaire") or "").strip()[:500] or None)
    raise Redirection(f"/h/{hid}/demandes/{did}?info=" + quote("Merci, votre retour est enregistré."))


@app.get("/h/{hid}/suivi-demandes", response_class=HTMLResponse)
def page_suivi_demandes(request: Request, hid: str, jours: int = 30, info: str = ""):
    """Écran de suivi : cinq décomptes bruts, chacun avec ses cas, et l'échantillon d'appels sans fiche à relire."""
    moi, ctx = pilotage(request, hid)
    jours = jours if jours in (7, 30, 90) else 30
    with db.proprio() as c:
        fin = suivi.maintenant_local(c, hid) + timedelta(minutes=1)
        n = suivi.decomptes(c, hid, fin - timedelta(days=jours), fin)
        relire = suivi.echantillon(c, hid)
    return page(request, "suivi_demandes.html", moi=moi, **ctx, menu="demandes", info=info, n=n, jours=jours,
                relire=relire, seuil=suivi.SEUIL_POURCENTAGES)


@app.post("/h/{hid}/suivi-demandes/relecture")
async def relecture_demandes(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    with db.proprio() as c:
        if f.get("reponse") not in ("oui", "non") or not suivi.relire(
                c, hid, int(f.get("appel_id") or 0), f.get("reponse") == "oui", moi["id"],
                str(f.get("commentaire") or "").strip()[:500] or None):
            raise HTTPException(400, "Réponse ou appel inconnu.")
    raise Redirection(f"/h/{hid}/suivi-demandes?info=" + quote("Merci, relecture enregistrée.") + "#relire")


# ----------------------------------------------------------------- alertes
@app.get("/h/{hid}/alertes", response_class=HTMLResponse)
def page_alertes(request: Request, hid: str, info: str = "", erreur: str = ""):
    moi, ctx = pilotage(request, hid)
    with db.proprio() as c:
        reg = alertes.reglages(c, hid)
        lignes = alertes.regles(c, hid)
        dest = alertes.destinataires(c, hid)
        hist = alertes.historique(c, hid)
        en_cours = [e for e in hist if e["statut"] == "ouvert"]
        tels = services_hotel(c, hid)
        surveillable = alertes.surveillable(c, hid)
    return page(request, "alertes.html", moi=moi, **ctx, menu="alertes", info=info, erreur=erreur, reg=reg,
                regles=[r for r in lignes if r["type"] != "sur_mesure"], sur_mesure=[r for r in lignes if r["type"] == "sur_mesure"],
                types=alertes.TYPES, sensibilites=alertes.libelles_sensibilite, decrire=alertes.decrire, dest=dest,
                historique=hist, en_cours=en_cours, telephones_cibles=tels, admin="administration" in ctx["roles"],
                surveillable=surveillable, actives=sum(1 for r in lignes if r["actif"]),
                local=lambda d: d.astimezone(ZoneInfo(ctx["h"].get("fuseau") or "Europe/Paris")) if d else d)


def _admin_alertes(ctx, hid):
    if "administration" not in ctx["roles"]:
        raise Redirection(f"/h/{hid}/alertes?erreur=" + quote("Seul un administrateur peut changer ce réglage."))


@app.post("/h/{hid}/alertes/regles/{rid}")
async def regler_alerte(request: Request, hid: str, rid: int):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    with db.proprio() as c:
        r = c.execute("select * from alertes_regles where id = %s and hotel_id = %s", (rid, hid)).fetchone()
        if not r:
            raise HTTPException(404, "Alerte introuvable.")
        if r["type"] != "sur_mesure" or r["cree_par"] != moi["id"]:
            _admin_alertes(ctx, hid)
        action = str(f.get("action") or "enregistrer")
        if action == "supprimer" and r["type"] == "sur_mesure":
            c.execute("delete from alertes_regles where id = %s", (rid,))
            raise Redirection(f"/h/{hid}/alertes?info=" + quote("Alerte sur mesure supprimée."))
        connus = set(services_hotel(c, hid))
        sens = str(f.get("sensibilite") or r["sensibilite"])
        c.execute("update alertes_regles set actif = %s, cibles = %s, sensibilite = %s, cloche = %s, email = %s where id = %s",
                  (f.get("actif") == "1", [x for x in f.getlist("cibles") if x in connus][:30],
                   sens if sens in alertes.SENSIBILITES else r["sensibilite"], f.get("cloche") == "1", f.get("email") == "1", rid))
    raise Redirection(f"/h/{hid}/alertes?info=" + quote("Alerte enregistrée.") + f"#regle-{rid}")


@app.post("/h/{hid}/alertes/sur-mesure")
async def alerte_sur_mesure(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    phrase = str(f.get("phrase") or "").strip()[:200]
    with db.proprio() as c:
        regle = alertes.comprendre(phrase, services_hotel(c, hid))
        if not regle:
            raise Redirection(f"/h/{hid}/alertes?erreur=" + quote(
                "Je n'ai pas compris cette alerte. Précisez ce qui doit vous alerter et un seuil, par exemple « si les "
                "Réservations passent sous 80 % de décroché » ou « si plus de 10 appels sont perdus dans la journée ».") + "#sur-mesure")
        texte = alertes.decrire(regle, regle["cibles"])
        r = creer_sur_mesure(c, hid, moi["id"], phrase, regle)
    raise Redirection(f"/h/{hid}/alertes?info=" + quote(f"Alerte créée : {texte}.") + f"#regle-{r['id']}")


def creer_sur_mesure(c, hid, uid, phrase, regle):
    alertes.initialiser(c, hid)
    regle = dict(regle)
    cibles = regle.pop("cibles", [])
    nom = re.sub(r"^(?:pr[ée]viens|alerte|envoie|dis|signale)[- ]?(?:moi|nous)?\s*(?:une alerte)?\s*(?:si|quand|d[eè]s que|lorsque)?\s*",
                 "", phrase, flags=re.I).strip(" .") or alertes.decrire(regle, cibles)
    return c.execute("insert into alertes_regles (hotel_id, type, actif, cibles, cloche, email, nom, regle, cree_par) "
                     "values (%s, 'sur_mesure', true, %s, true, true, %s, %s, %s) returning *",
                     (hid, cibles, nom[:1].upper() + nom[1:200], json.dumps(regle), uid)).fetchone()


@app.post("/h/{hid}/alertes/destinataires")
async def destinataires_alertes(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    _admin_alertes(ctx, hid)
    f = await formulaire(request)
    with db.proprio() as c:
        connus = set(services_hotel(c, hid))
        for d in alertes.destinataires(c, hid):
            k = str(d["utilisateur_id"] or f"x{d['id']}")
            cibles = [x for x in f.getlist(f"cibles_{k}") if x in connus][:30]
            if d["externe"]:
                c.execute("update alertes_destinataires set par_email = %s, cibles = %s, graves_seulement = %s where id = %s",
                          (f.get(f"email_{k}") == "1", cibles, f.get(f"graves_{k}") == "1", d["id"]))
            else:
                alertes.choix_membre(c, hid, d["utilisateur_id"], cloche=f.get(f"cloche_{k}") == "1",
                                     par_email=f.get(f"email_{k}") == "1", cibles=cibles,
                                     graves_seulement=f.get(f"graves_{k}") == "1")
        c.execute("update alertes_reglages set nuit_calme = %s, un_par_jour = %s, retour_normale = %s where hotel_id = %s",
                  (f.get("nuit_calme") == "1", f.get("un_par_jour") == "1", f.get("retour_normale") == "1", hid))
    raise Redirection(f"/h/{hid}/alertes?info=" + quote("Destinataires enregistrés.") + "#destinataires")


@app.post("/h/{hid}/alertes/destinataires/ajouter")
async def ajouter_destinataire(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    _admin_alertes(ctx, hid)
    f = await formulaire(request)
    adr = cr.adresses(str(f.get("email") or ""))
    if not adr:
        raise Redirection(f"/h/{hid}/alertes?erreur=" + quote("Adresse e-mail invalide.") + "#destinataires")
    with db.proprio() as c:
        c.execute("insert into alertes_destinataires (hotel_id, email, cloche, par_email, graves_seulement) "
                  "values (%s, %s, false, true, true) on conflict do nothing", (hid, adr[0]))
    raise Redirection(f"/h/{hid}/alertes?info=" + quote(f"{adr[0]} recevra les alertes graves par e-mail.") + "#destinataires")


@app.post("/h/{hid}/alertes/destinataires/{did}/retirer")
def retirer_destinataire(request: Request, hid: str, did: int):
    moi, ctx = pilotage(request, hid)
    _admin_alertes(ctx, hid)
    with db.proprio() as c:
        c.execute("delete from alertes_destinataires where id = %s and hotel_id = %s and email is not null", (did, hid))
    raise Redirection(f"/h/{hid}/alertes?info=" + quote("Adresse retirée.") + "#destinataires")


@app.post("/h/{hid}/alertes/moi")
async def mes_alertes(request: Request, hid: str):
    """Chaque membre choisit pour lui-même : cloche et e-mail."""
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    with db.proprio() as c:
        d = next((x for x in alertes.destinataires(c, hid) if x["utilisateur_id"] == moi["id"]), None)
        if d:
            alertes.choix_membre(c, hid, moi["id"], cloche=f.get("cloche") == "1", par_email=f.get("email") == "1",
                                 cibles=d["cibles"], graves_seulement=d["graves_seulement"])
    raise Redirection(f"/h/{hid}/alertes?info=" + quote("Vos préférences sont enregistrées.") + "#destinataires")


@app.get("/h/{hid}/alertes/{eid}/pdf")
def pdf_alerte(request: Request, hid: str, eid: int):
    pilotage(request, hid)
    with db.proprio() as c:
        e = c.execute("select * from alertes_evenements where id = %s and hotel_id = %s", (eid, hid)).fetchone()
    if not e:
        raise HTTPException(404, "Alerte introuvable.")
    import pdf_synthese
    contenu = {**(e["contenu"] or {}), "titre": e["titre"], "texte": e["texte"], "grave": e["grave"], "lien": alertes.lien(hid, eid)}
    return Response(pdf_synthese.construire_alerte(contenu, config.URL), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="alerte-callplot-{eid}.pdf"'})


def _periode_cr(f, fuseau):
    """Période choisie dans un formulaire : raccourci, ou « personnalisée » avec dates et heures."""
    genre = str(f.get("periode") or "semaine")
    if genre == "perso":
        try:
            debut, fin = datetime.fromisoformat(str(f.get("du"))), datetime.fromisoformat(str(f.get("au")))
        except ValueError:
            return None
        if fin <= debut or fin - debut > timedelta(days=400):
            return None
        return debut, fin, f"du {debut:%d/%m/%Y} {debut.hour} h{debut:%M} au {fin:%d/%m/%Y} {fin.hour} h{fin:%M}".replace(" h00", " h")
    return cr.periode(genre, fuseau)


def _demande_analyse(f, hid):
    """Modèle, demande écrite et téléphones ciblés d'un formulaire d'analyse."""
    modele = "personnalise" if f.get("modele") == "personnalise" else "complet"
    demande = str(f.get("demande") or "").strip()[:2000]
    if modele == "personnalise" and len(demande) < 10:
        raise Redirection(f"/h/{hid}/rapports/automatiques?erreur=" + quote(
            "Décrivez l'analyse que vous voulez recevoir (au moins une phrase), ou choisissez le compte rendu complet."))
    with db.proprio() as c:
        connus = set(services_hotel(c, hid))
    cibles = [x for x in f.getlist("cibles") if x in connus][:30]
    return modele, (demande if modele == "personnalise" else None), cibles


@app.post("/h/{hid}/comptes-rendus/programmes")
async def programmer_compte_rendu(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    frequence = str(f.get("frequence") or "")
    dest = cr.adresses(str(f.get("destinataires") or ""))
    retour = f"/h/{hid}/rapports/automatiques?erreur="
    if frequence not in cr.FREQUENCES or not dest:
        raise Redirection(retour + quote("Choisissez une fréquence et au moins une adresse e-mail valide."))
    modele, demande, cibles = _demande_analyse(f, hid)
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(f.get("heure") or "07:00"))
    heure, minute = (int(m.group(1)) % 24, int(m.group(2)) % 60) if m else (7, 0)
    jour = None
    if frequence == "hebdo":
        jour = int(f.get("jour_semaine") or 0) % 7
    elif frequence == "mensuel":
        jour = min(max(int(f.get("jour_mois") or 1), 1), 28)
    fuseau = ctx["h"].get("fuseau") or "Europe/Paris"
    date_unique = None
    if frequence == "unique":
        try:
            date_unique = datetime.fromisoformat(str(f.get("date_unique")))
        except ValueError:
            raise Redirection(retour + quote("Choisissez la date et l'heure de l'envoi."))
        heure, minute = date_unique.hour, date_unique.minute
    with db.proprio() as c:
        p = cr.creer_programme(c, hid, moi["id"], fuseau, frequence=frequence, destinataires=dest, modele=modele,
                               demande=demande, nom=str(f.get("nom") or ""), jour=jour, heure=heure, minute=minute,
                               couverture=str(f.get("couverture") or "auto"), cibles=cibles, date_unique=date_unique)
    prochain = p["prochain"].astimezone(ZoneInfo(fuseau))
    raise Redirection(f"/h/{hid}/rapports/automatiques?info=" + quote(
        f"« {p['nom']} » programmé : premier envoi le {cr.libelle_prochain(prochain)}."))


@app.post("/h/{hid}/comptes-rendus/programmes/{pid}/{action}")
def modifier_programme(request: Request, hid: str, pid: int, action: str):
    pilotage(request, hid)
    with db.proprio() as c:
        if action == "supprimer":
            c.execute("delete from comptes_rendus_programmes where id = %s and hotel_id = %s", (pid, hid))
            msg = "Envoi automatique supprimé. Les comptes rendus déjà générés restent disponibles."
        elif action in ("pause", "reprendre"):
            c.execute("update comptes_rendus_programmes set actif = %s where id = %s and hotel_id = %s",
                      (action == "reprendre", pid, hid))
            msg = "Envoi automatique repris." if action == "reprendre" else "Envoi automatique mis en pause."
        else:
            raise HTTPException(404, "Action inconnue.")
    raise Redirection(f"/h/{hid}/rapports/automatiques?info=" + quote(msg))


@app.post("/h/{hid}/comptes-rendus/maintenant")
async def compte_rendu_maintenant(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    per = _periode_cr(f, ctx["h"].get("fuseau") or "Europe/Paris")
    if f.get("modele") == "personnalise" and str(f.get("periode") or "") != "perso":
        with db.proprio() as c:
            ecrite = calendrier.periode_de_la_demande(c, str(f.get("demande") or ""),
                                                      cr.maintenant_local(ctx["h"].get("fuseau") or "Europe/Paris").date())
        if ecrite:
            per = (ecrite["debut"], ecrite["fin"], ecrite["libelle"])
    if not per:
        raise Redirection(f"/h/{hid}/rapports/automatiques?erreur=" + quote("Période invalide : la fin doit suivre le début."))
    dest = cr.adresses(str(f.get("destinataires") or ""))
    modele, demande, cibles = _demande_analyse(f, hid)
    with db.proprio() as c:
        doc = cr.generer(c, hid, *per, cree_par=moi["id"], modele=modele, demande=demande, cibles=cibles)
        statuts = cr.envoyer(c, doc, dest, par=moi["nom"] or moi["email"]) if dest else {}
    msg = "Analyse générée." if modele == "personnalise" else "Compte rendu généré."
    if doc["contenu"].get("analyse_erreur"):
        msg = f"L'analyse demandée n'a pas pu être rédigée : {doc['contenu']['analyse_erreur']} Le compte rendu complet a été généré à la place."
    if dest:
        ko = [a for a, e in statuts.items() if e]
        msg = (f"{msg} Envoi en échec pour {', '.join(ko)} : {statuts[ko[0]]}" if ko
               else f"{msg} Envoyé à {', '.join(dest)}.")
    raise Redirection(f"/h/{hid}/documents/{doc['id']}?info=" + quote(msg))


PERIODES_ANALYSE = {"jour": "Aujourd'hui", "hier": "Hier", "7j": "7 derniers jours", "30j": "30 derniers jours",
                    "90j": "3 derniers mois", "semaine": "La semaine dernière", "mois": "Le mois dernier"}
EXEMPLES_ANALYSE = ["Quels créneaux manquent de personnel ?", "Pourquoi des appels restent-ils sans réponse ?",
                    "Quels sont les motifs d'appel les plus fréquents ?", "Comment se passent les transferts entre services ?"]


def periode_analyse(h, periode: str, du: str = "", au: str = "") -> dict | None:
    """Période d'une Nouvelle analyse : raccourci ou dates et heures. None si les dates sont invalides."""
    fuseau = h.get("fuseau") or "Europe/Paris"
    if periode == "dates":
        if not (du and au and DATE_HEURE.fullmatch(du) and DATE_HEURE.fullmatch(au)):
            return None
        du, au = (du if "T" in du else du + "T00:00")[:16], (au if "T" in au else au + "T23:59")[:16]
        debut, fin = datetime.fromisoformat(du), datetime.fromisoformat(au)
        if fin <= debut or fin - debut > timedelta(days=400):
            return None
        libelle = stats.bornes("", fuseau, du, au)[4]
    elif periode in ("hier", "semaine", "mois"):
        debut, fin, libelle = cr.periode(periode, fuseau)
    elif periode in stats.PERIODES:
        debut, fin, _, _, libelle = stats.bornes(periode, fuseau)
        libelle = libelle[0].lower() + libelle[1:]
    else:
        return None
    return {"periode": periode, "du": du if periode == "dates" else "", "au": au if periode == "dates" else "",
            "debut": debut, "fin": fin, "libelle": libelle}


def _verifier_analyse(ctx, hid, retour):
    if ctx["abo"] and ctx["abo"].get("pause"):
        raise Redirection(retour + "erreur=" + quote(
            "Le forfait d'analyse de ce mois est atteint : les nouvelles analyses reprendront avec le prochain forfait "
            "ou après une augmentation du plafond (page Abonnement)."))


@app.post("/h/{hid}/analyses")
async def nouvelle_analyse(request: Request, hid: str):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    q = str(f.get("q") or "").strip()[:2000]
    per = periode_analyse(ctx["h"], str(f.get("periode") or "7j"), str(f.get("du") or ""), str(f.get("au") or ""))
    if str(f.get("periode") or "7j") != "dates":       # « du 1er juillet au 5 décembre » écrit dans la question
        with db.proprio() as c:        # ou « pendant les vacances de la Toussaint »
            ecrite = calendrier.periode_de_la_demande(c, q, cr.maintenant_local(ctx["h"].get("fuseau") or "Europe/Paris").date())
        if ecrite:
            per = {**ecrite, "periode": "dates", "du": ecrite["debut"].strftime("%Y-%m-%d"),
                   "au": (ecrite["fin"] - timedelta(days=1)).strftime("%Y-%m-%d")}
    with db.proprio() as c:
        connus = set(services_hotel(c, hid))
    cibles = [x for x in f.getlist("cibles") if x in connus][:30]
    retour = f"/h/{hid}/rapports/analyse?q={quote(q)}&" + "".join(f"cible={quote(x)}&" for x in cibles)
    _verifier_analyse(ctx, hid, retour)
    if len(q) < 10:
        raise Redirection(retour + "erreur=" + quote("Écrivez votre question en une phrase au moins."))
    if not per:
        raise Redirection(retour + "erreur=" + quote("Période invalide : choisissez un début et une fin, la fin après le début."))
    with db.proprio() as c:
        doc = cr.question(c, hid, q, per["debut"], per["fin"], per["libelle"], cibles, cree_par=moi["id"])
    err = doc["contenu"]["echanges"][-1].get("erreur")
    raise Redirection(f"/h/{hid}/documents/{doc['id']}" + (("?erreur=" + quote(
        f"L'assistant n'a pas pu répondre : {err} Les chiffres de la période sont affichés ci-dessous.")) if err else "")
                      + "#conversation")


@app.post("/h/{hid}/documents/{did}/preciser")
async def preciser_analyse(request: Request, hid: str, did: int):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    q = str(f.get("q") or "").strip()[:2000]
    retour = f"/h/{hid}/documents/{did}?"
    _verifier_analyse(ctx, hid, retour)
    if len(q) < 3:
        raise Redirection(retour + "erreur=" + quote("Écrivez votre précision avant d'envoyer.") + "#conversation")
    with db.proprio() as c:
        d = _document(c, hid, did)
        if d["genre"] != "document":
            raise HTTPException(404, "Seules les analyses de « Nouvelle analyse » se poursuivent en conversation.")
        doc = cr.question(c, hid, q, doc=d)
    err = doc["contenu"]["echanges"][-1].get("erreur")
    raise Redirection(retour + (("erreur=" + quote(f"L'assistant n'a pas pu répondre : {err}")) if err else "")
                      + "#conversation")


def _document(c, hid, did):
    d = c.execute("select d.*, u.nom auteur from documents d left join utilisateurs u on u.id = d.cree_par "
                  "where d.id = %s and d.hotel_id = %s", (did, hid)).fetchone()
    if not d:
        raise HTTPException(404, "Document introuvable.")
    return d


@app.get("/h/{hid}/documents/{did}", response_class=HTMLResponse)
def voir_document(request: Request, hid: str, did: int, info: str = "", erreur: str = ""):
    moi, ctx = pilotage(request, hid)
    with db.proprio() as c:
        d = _document(c, hid, did)
        if d["genre"] == "alerte":
            ev = c.execute("select id from alertes_evenements where document_id = %s", (did,)).fetchone()
            raise Redirection(alertes.lien(hid, ev["id"] if ev else None))
    return page(request, "compte_rendu.html", moi=moi, **ctx, doc=d, c=d["contenu"], info=info, erreur=erreur,
                figures=cr.graphiques_web(d["contenu"]),
                menu="automatiques" if d["genre"] == "compte_rendu" else "historique")


@app.get("/h/{hid}/documents/{did}/pdf")
def pdf_document(request: Request, hid: str, did: int):
    pilotage(request, hid)
    with db.proprio() as c:
        d = _document(c, hid, did)
    return Response(cr.pdf(d["contenu"]), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{cr.nom_fichier(d)}"'})


@app.post("/h/{hid}/documents/{did}/envoyer")
async def envoyer_document(request: Request, hid: str, did: int):
    moi, ctx = pilotage(request, hid)
    f = await formulaire(request)
    dest = cr.adresses(str(f.get("destinataires") or ""))
    retour = str(f.get("retour") or f"/h/{hid}/documents/{did}")
    retour = retour if retour.startswith(f"/h/{hid}/") else f"/h/{hid}/documents/{did}"
    sep = "&" if "?" in retour else "?"
    if not dest:
        raise Redirection(f"{retour}{sep}erreur=" + quote("Indiquez au moins une adresse e-mail valide."))
    with db.proprio() as c:
        statuts = cr.envoyer(c, _document(c, hid, did), dest, par=moi["nom"] or moi["email"])
    ko = [a for a, e in statuts.items() if e]
    if ko:
        raise Redirection(f"{retour}{sep}erreur=" + quote(f"Envoi en échec pour {', '.join(ko)} : {statuts[ko[0]]}"))
    raise Redirection(f"{retour}{sep}info=" + quote(f"Envoyé par e-mail à {', '.join(dest)}."))


# ----------------------------------------------------------------- assistant (bulle en bas à droite)
limiteur_assistant = securite.Limiteur(40, 10 * 60)


def _contexte_assistant(request, hid):
    """Personne et organisation pour l'assistant ; erreurs rendues en JSON plutôt qu'en page."""
    moi = utilisateur(request)
    if not moi or not moi["email_verifie_le"]:
        raise HTTPException(401, "Connectez-vous pour utiliser l'assistant.")
    try:
        ctx = contexte_hotel(moi, hid)
    except Redirection:
        return moi, None
    if "consultation" not in ctx["roles"]:       # Intégration seule (prestataire invité pour le standard)
        raise HTTPException(403, "L'assistant est réservé aux personnes qui consultent les statistiques.")
    return moi, ctx


def _env_assistant(moi, ctx, hid) -> dict:
    roles = list(ctx["roles"])
    with db.proprio() as c:
        telephones = services_hotel(c, hid)
        programmes = c.execute("select * from comptes_rendus_programmes where hotel_id = %s order by cree_le",
                               (hid,)).fetchall() if "consultation" in roles else []

    def chiffres(debut, fin, libelle):
        k = indicateurs.chiffres(moi["id"], hid, debut=debut, fin=fin, libelle=libelle)
        return {"periode": k["libelle"], "appels_recus": k["entrants"], "taux_decroche_pct": k["taux"],
                "appels_manques": k["manques"], "conversation_moyenne": indicateurs.duree(k["conv_moy"]),
                "appels_manques_selon_la_fin": k["manques_par_issue"],
                "appels_manques_sans_sonner_sur_un_telephone": k["manques_sans_telephone"],
                "par_telephone": [{"nom": x["nom"], "appels_qui_y_ont_sonne": x["appels"], "decroches": x["decroches"],
                                   "appels_manques_qui_y_ont_sonne": x["manques"]}
                                  for x in sorted(k["par_service"], key=lambda x: -x["appels"])[:20]],
                "a_savoir": "Un appel manqué n'a été décroché par personne. Un même appel peut sonner sur plusieurs "
                            "téléphones : la somme par téléphone peut dépasser le total. Les appels manqués « sans "
                            "sonner sur un téléphone » ont raccroché avant (accueil vocal, file d'attente)."}
    return {"uid": moi["id"], "hid": hid, "email": moi["email"], "nom": moi["nom"], "roles": roles,
            "organisation": ctx["h"]["nom"], "fuseau": ctx["h"].get("fuseau") or "Europe/Paris",
            "telephones": telephones, "programmes": programmes, "chiffres": chiffres}


@app.post("/h/{hid}/assistant")
def assistant_message(request: Request, hid: str, corps: dict = Body(...)):
    moi, ctx = _contexte_assistant(request, hid)
    if not ctx:
        return JSONResponse({"texte": "L'accès à cette organisation est suspendu : seuls l'abonnement, l'export et le "
                                      "support restent ouverts.", "liens": [{"titre": "Support", "url": "/support"}],
                             "propositions": []})
    if not limiteur_assistant.autorise(str(moi["id"])):
        return JSONResponse({"texte": "Beaucoup de messages en peu de temps : réessayez dans quelques minutes.",
                             "liens": [], "propositions": []}, status_code=429)
    rep = assistant.repondre(corps.get("messages") or [], _env_assistant(moi, ctx, hid))
    if rep.get("cout"):
        log.info("Assistant : organisation %s, coût IA %.5f €", hid, rep["cout"])
    return JSONResponse({"texte": rep["texte"], **{k: rep.get(k) or [] for k in ("liens", "propositions", "memo")}})


@app.post("/h/{hid}/assistant/confirmer")
def assistant_confirmer(request: Request, hid: str, corps: dict = Body(...)):
    moi, ctx = _contexte_assistant(request, hid)
    if not ctx or "consultation" not in ctx["roles"]:
        return JSONResponse({"ok": False, "texte": "Cette action demande le rôle Consultation sur une organisation active."},
                            status_code=403)
    try:
        d = assistant.lire_proposition(str(corps.get("jeton") or ""), moi["id"], hid)
    except ValueError as e:
        return JSONResponse({"ok": False, "texte": str(e)}, status_code=400)
    a, p = d["a"], d["p"]
    fuseau = ctx["h"].get("fuseau") or "Europe/Paris"
    with db.proprio() as c:
        connus = set(services_hotel(c, hid))
    cibles = [x for x in p.get("cibles") or [] if x in connus]
    dest = cr.adresses(" ".join(p.get("destinataires") or []))
    automatiques = {"titre": "Analyses automatiques", "url": f"/h/{hid}/rapports/automatiques"}
    if a == "programmer_envoi":
        if not dest:
            return JSONResponse({"ok": False, "texte": "Aucune adresse e-mail valide."}, status_code=400)
        date_unique = datetime.fromisoformat(p["date_unique"]) if p.get("date_unique") else None
        with db.proprio() as c:
            prog = cr.creer_programme(c, hid, moi["id"], fuseau, frequence=p["frequence"], destinataires=dest,
                                      modele=p["modele"], demande=p.get("demande"), nom=p.get("nom") or "", jour=p.get("jour"),
                                      heure=p["heure"], minute=p["minute"], couverture=p.get("couverture") or "auto",
                                      cibles=cibles, date_unique=date_unique)
        prochain = prog["prochain"].astimezone(ZoneInfo(fuseau))
        return JSONResponse({"ok": True, "texte": f"C'est fait : « {prog['nom']} » est programmé ({cr.libelle_programme(prog)}). "
                             f"Premier envoi le {cr.libelle_prochain(prochain)} à {', '.join(dest)}.", "lien": automatiques})
    if a == "creer_alerte":
        regle = dict(p["regle"])
        regle["cibles"] = [x for x in regle.get("cibles") or [] if x in connus]
        with db.proprio() as c:
            r = creer_sur_mesure(c, hid, moi["id"], p["phrase"], regle)
        return JSONResponse({"ok": True, "texte": f"C'est fait : l'alerte « {r['nom']} » est active. Vérifiée toutes les "
                             "10 minutes ; l'équipe sera prévenue dans la cloche et par e-mail.",
                             "lien": {"titre": "Alertes", "url": f"/h/{hid}/alertes#regle-{r['id']}"}})
    if a == "modifier_envoi":
        with db.proprio() as c:
            if p["action"] == "supprimer":
                n = c.execute("delete from comptes_rendus_programmes where id = %s and hotel_id = %s", (p["id"], hid)).rowcount
                texte = "Envoi automatique supprimé. Les comptes rendus déjà générés restent disponibles."
            else:
                n = c.execute("update comptes_rendus_programmes set actif = %s where id = %s and hotel_id = %s",
                              (p["action"] == "reprendre", p["id"], hid)).rowcount
                texte = "Envoi automatique repris." if p["action"] == "reprendre" else "Envoi automatique mis en pause."
        if not n:
            return JSONResponse({"ok": False, "texte": "Cet envoi n'existe plus."}, status_code=404)
        return JSONResponse({"ok": True, "texte": texte, "lien": automatiques})
    if ctx["abo"] and ctx["abo"].get("pause"):
        return JSONResponse({"ok": False, "texte": "Le forfait d'analyse de ce mois est atteint : les nouvelles analyses "
                             "reprendront avec le prochain forfait ou après une augmentation du plafond."}, status_code=402)
    if a == "envoyer_compte_rendu":
        per = cr.periode(p["periode"], fuseau)
        with db.proprio() as c:
            doc = cr.generer(c, hid, *per, cree_par=moi["id"], modele=p["modele"], demande=p.get("demande"), cibles=cibles)
            statuts = cr.envoyer(c, doc, dest, par=moi["nom"] or moi["email"]) if dest else {}
        ko = [x for x, e in statuts.items() if e]
        texte = (f"Document généré, mais l'envoi a échoué pour {', '.join(ko)} : {statuts[ko[0]]}" if ko
                 else f"Document généré et envoyé à {', '.join(dest)}.")
        if doc["contenu"].get("analyse_erreur"):
            texte += " L'analyse rédigée n'a pas pu être faite : c'est le compte rendu complet qui est parti."
        return JSONResponse({"ok": not ko, "texte": texte,
                             "lien": {"titre": "Voir le document", "url": f"/h/{hid}/documents/{doc['id']}"}})
    if a == "lancer_analyse":
        per = periode_analyse(ctx["h"], p["periode"])
        with db.proprio() as c:
            ecrite = calendrier.periode_de_la_demande(c, p["question"], cr.maintenant_local(fuseau).date())
            if ecrite:
                per = ecrite
            doc = cr.question(c, hid, p["question"], per["debut"], per["fin"], per["libelle"], cibles, cree_par=moi["id"])
        err = doc["contenu"]["echanges"][-1].get("erreur")
        return JSONResponse({"ok": True, "texte": f"Analyse prête ({per['libelle']})." if not err else
                             f"Les chiffres sont prêts, mais l'analyste n'a pas pu rédiger la réponse : {err}",
                             "lien": {"titre": "Voir l'analyse", "url": f"/h/{hid}/documents/{doc['id']}#conversation"}})
    return JSONResponse({"ok": False, "texte": "Action inconnue."}, status_code=400)


# ----------------------------------------------------------------- abonnement (paiement simulé)
@app.get("/h/{hid}/abonnement", response_class=HTMLResponse)
def abonnement_page(request: Request, hid: str, vue: str = "abo", info: str = ""):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid, libre=True)
    exiger(moi, hid, "administration")
    with db.proprio() as c:
        paiements = c.execute("select formule, montant, paye_le from paiements_simules where hotel_id = %s "
                              "order by paye_le desc", (hid,)).fetchall()
    return page(request, "abonnement.html", moi=moi, **ctx, vue=vue if vue in ("abo", "formules", "factures") else "abo",
                info=info, paiements=paiements, menu="abonnement")


@app.post("/h/{hid}/abonnement/souscrire")
def souscrire(request: Request, hid: str, formule: str = Form(...)):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    f = abonnement.FORMULES.get(formule)
    if not f:
        raise HTTPException(400, "Formule inconnue.")
    h = hotel(hid)
    if h.get("suspendu_le"):
        raise HTTPException(403, "Ce compte est suspendu par CallPlot. Écrivez au support pour le rouvrir.")
    with db.proprio() as c:
        c.execute("update hotels set abonnement = 'actif', formule = %s, abonne_le = coalesce(abonne_le, now()), "
                  "termine_le = null, rappel_j30_le = null, rappel_j7_le = null where id = %s", (formule, hid))
        c.execute("insert into paiements_simules (hotel_id, formule, montant, paye_par) values (%s, %s, %s, %s)",
                  (hid, formule, round(f["prix"] * 1.2, 2), moi["id"]))
    with db.proprio() as c:
        notif.pour_organisation(c, hid, f"Formule {f['nom']} active · facture disponible",
                                f"Paiement de {abonnement.euros(round(f['prix'] * 1.2, 2))} TTC (simulation).",
                                f"/h/{hid}/abonnement?vue=factures", roles=("administration",))
    emails.envoyer(moi["email"], f"Votre formule CallPlot {f['nom']} est active",
                   f"Bonjour,\n\nMerci ! La formule {f['nom']} est active pour {h['nom']} : {f['heures']} h d'analyse "
                   f"par mois, {abonnement.euros(f['prix'])} HT par mois.\n\nCe paiement est une simulation : aucun "
                   f"montant n'a été prélevé.\n\nVotre abonnement :\n{config.URL}/h/{hid}/abonnement\n",
                   bouton="Voir mon abonnement")
    raise Redirection(f"/h/{hid}/abonnement?info=" + quote(f"Paiement confirmé (simulation) : la formule {f['nom']} est "
                                                           f"active et tout l'espace est rouvert."))


@app.post("/h/{hid}/abonnement/plafond")
def plafond(request: Request, hid: str, plafond: str = Form("0"), depassement: str = Form("")):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    v = plafond.strip().replace("€", "").strip()
    if not v.isdigit() or int(v) > 10000:
        raise Redirection(f"/h/{hid}/abonnement?info=" + quote("Plafond invalide : indiquez un montant entre 0 et 10 000 €."))
    with db.proprio() as c:
        c.execute("update hotels set plafond_euros = %s, depassement = %s where id = %s", (int(v), depassement == "1", hid))
    raise Redirection(f"/h/{hid}/abonnement?info=" + quote("Dépassement et plafond enregistrés."))


@app.post("/h/{hid}/abonnement/test")
def abonnement_test(request: Request, hid: str, action: str = Form(...)):
    """Raccourcis de test (paiement simulé) : terminer l'essai ou l'abonnement pour voir l'accès suspendu."""
    moi = connecte(request)
    exiger(moi, hid, "administration")
    with db.proprio() as c:
        if action == "fin_essai":
            c.execute("update hotels set abonnement = 'essai', essai_fin = now() where id = %s", (hid,))
        elif action == "fin_abonnement":
            c.execute("update hotels set abonnement = 'termine', termine_le = now() where id = %s", (hid,))
        elif action == "essai_j3":
            c.execute("update hotels set abonnement = 'essai', essai_fin = now() + interval '2 days 20 hours' "
                      "where id = %s", (hid,))
        else:
            raise HTTPException(400, "Action inconnue.")
    raise Redirection(f"/h/{hid}/abonnement")


# ----------------------------------------------------------------- pages générales
def page_cadre(request, moi, partiel, titre_page, menu, **kw):
    """Une page générale dans le cadre de la personne : son organisation, son espace prestataire, ou sans menu."""
    ctx = cadre_organisation(request, moi) if moi else {}
    pctx = cadre_prestataire(moi) if moi and not ctx else {}
    gabarit = "cadre_org.html" if ctx else ("cadre_presta.html" if pctx else "cadre_seul.html")
    return page(request, gabarit, moi=moi, **ctx, **pctx, partiel=partiel, titre_page=titre_page, menu=menu, **kw)


@app.get("/support", response_class=HTMLResponse)
def support_page(request: Request, info: str = "", erreur: str = ""):
    moi = utilisateur(request)
    ouvertes = 0
    if moi:
        with db.proprio() as c:
            ouvertes = c.execute("select count(*) n from demandes_support where auteur = %s and statut <> 'resolue'",
                                 (moi["id"],)).fetchone()["n"]
    return page_cadre(request, moi, "partiels/support.html", "Aide et support", "support", info=info, erreur=erreur,
                      categories=support.CATEGORIES, ouvertes=ouvertes)


@app.post("/support/demandes")
def creer_demande(request: Request, categorie: str = Form("question"), objet: str = Form(""), description: str = Form("")):
    moi = connecte(request)
    objet, description = objet.strip()[:150], description.strip()[:5000]
    if len(objet) < 3 or len(description) < 10:
        raise Redirection("/support?erreur=" + quote("Indiquez un objet et décrivez votre demande en quelques mots."))
    ctx = cadre_organisation(request, moi)
    with db.proprio() as c:
        d = support.creer(c, moi, ctx["h"]["id"] if ctx else None, categorie, objet, description)
    raise Redirection(f"/support/demandes/{d['id']}?info=" + quote(
        f"Demande {support.reference(d)} envoyée. Nous vous répondons sous un jour ouvré ; vous serez prévenu ici."))


@app.get("/support/demandes", response_class=HTMLResponse)
def mes_demandes(request: Request, statut: str = ""):
    moi = connecte(request)
    with db.proprio() as c:
        demandes = c.execute("select * from demandes_support where auteur = %s"
                             + (" and statut = %s" if statut in support.STATUTS else "") + " order by maj_le desc",
                             (moi["id"], statut) if statut in support.STATUTS else (moi["id"],)).fetchall()
    return page_cadre(request, moi, "partiels/support_demandes.html", "Mes demandes", "support", demandes=demandes,
                      statut=statut, S=support)


def _demande(c, did):
    d = c.execute("select d.*, h.nom organisation from demandes_support d left join hotels h on h.id = d.hotel_id "
                  "where d.id = %s", (did,)).fetchone()
    if not d:
        raise HTTPException(404, "Demande introuvable.")
    return d


@app.get("/support/demandes/{did}", response_class=HTMLResponse)
def voir_demande(request: Request, did: int, info: str = ""):
    moi = connecte(request)
    with db.proprio() as c:
        d = _demande(c, did)
    if str(d["auteur"]) != str(moi["id"]):
        raise HTTPException(404, "Demande introuvable.")
    return page_cadre(request, moi, "partiels/support_demande.html", f"Demande {support.reference(d)}", "support",
                      d=d, info=info, S=support, admin=False)


@app.post("/support/demandes/{did}/message")
def message_demande(request: Request, did: int, texte: str = Form("")):
    moi = connecte(request)
    texte = texte.strip()[:5000]
    with db.proprio() as c:
        d = _demande(c, did)
        if str(d["auteur"]) != str(moi["id"]):
            raise HTTPException(404, "Demande introuvable.")
        if texte:
            support.ajouter(c, d, "client", moi["nom"] or moi["email"], texte, None)
    raise Redirection(f"/support/demandes/{did}?info=" + quote("Message envoyé au support."))


def exiger_admin_callplot(request):
    moi = connecte(request)
    if moi["email"].lower() not in config.ADMINS:
        raise HTTPException(404, "Cette page n'existe pas.")
    return moi


def page_admin(request, moi, partiel, titre_page, menu, **kw):
    """Une page du back office, dans son cadre avec le menu d'administration."""
    with db.proprio() as c:
        a_traiter = c.execute("select count(*) n from demandes_support where statut <> 'resolue'").fetchone()["n"]
    return page(request, "cadre_admin.html", moi=moi, partiel=partiel, titre_page=titre_page, menu=menu,
                a_traiter=a_traiter, A=admin, euros=abonnement.euros, date_fr=abonnement.date_fr,
                FORMULES=abonnement.FORMULES, NOMS_ROLES=NOMS_ROLES, SYSTEMES=SYSTEMES, **kw)


@app.get("/admin", response_class=HTMLResponse)
def admin_tableau(request: Request, info: str = ""):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        t = admin.tableau(c)
    return page_admin(request, moi, "partiels/admin_tableau.html", "Back office", "tableau", t=t, info=info)


@app.get("/admin/organisations", response_class=HTMLResponse)
def admin_organisations(request: Request, q: str = "", statut: str = ""):
    moi = exiger_admin_callplot(request)
    q = q.strip()[:100]
    with db.proprio() as c:
        orgs = admin.organisations(c, q, statut)
    return page_admin(request, moi, "partiels/admin_organisations.html", "Organisations · back office", "organisations",
                      liste_orgs=orgs, q=q, statut=statut)


@app.get("/admin/organisations/{hid}", response_class=HTMLResponse)
def admin_organisation(request: Request, hid: str, info: str = "", erreur: str = ""):
    moi = exiger_admin_callplot(request)
    if not re.fullmatch(r"[0-9a-f-]{36}", hid):
        raise HTTPException(404, "Organisation introuvable.")
    with db.proprio() as c:
        o = admin.organisation(c, hid)
    if not o:
        raise HTTPException(404, "Organisation introuvable.")
    return page_admin(request, moi, "partiels/admin_organisation.html", f"{o['nom']} · back office", "organisations",
                      o=o, info=info, erreur=erreur)


@app.post("/admin/organisations/{hid}/action")
def admin_action(request: Request, hid: str, action: str = Form(...), confirmer: str = Form(""), jours: int = Form(0),
                 formule: str = Form(""), motif: str = Form("")):
    """Actions manuelles sur une organisation : chacune demande une confirmation et entre dans le journal."""
    moi = exiger_admin_callplot(request)
    h = hotel(hid)
    retour = f"/admin/organisations/{hid}"
    if confirmer != "oui":
        raise Redirection(retour + "?erreur=" + quote("Cochez la case de confirmation pour valider l'action."))
    motif = motif.strip()[:300]
    with db.proprio() as c:
        if action == "prolonger_essai":
            if h["abonnement"] != "essai" or h.get("suspendu_le"):
                raise Redirection(retour + "?erreur=" + quote("Seul un essai (en cours ou terminé) peut être prolongé."))
            if not 1 <= jours <= 90:
                raise Redirection(retour + "?erreur=" + quote("Indiquez entre 1 et 90 jours."))
            fin = admin.prolonger_essai(c, h, jours)
            admin.journaliser(c, moi, action, "organisation", hid, h["nom"], jours=jours, nouvelle_fin=abonnement.date_fr(fin), motif=motif)
            notif.pour_organisation(c, hid, f"Votre essai gratuit est prolongé jusqu'au {abonnement.date_fr(fin)}",
                                    "Prolongation offerte par l'équipe CallPlot.", f"/h/{hid}/abonnement",
                                    roles=("administration",))
            info = f"Essai prolongé de {jours} jour(s), jusqu'au {abonnement.date_fr(fin)}."
        elif action == "formule":
            f = abonnement.FORMULES.get(formule)
            if not f:
                raise Redirection(retour + "?erreur=" + quote("Choisissez une formule."))
            avant = (abonnement.FORMULES.get(h["formule"], {}).get("nom") if h["abonnement"] == "actif"
                     else {"essai": "Essai", "termine": "Terminé"}.get(h["abonnement"], h["abonnement"]))
            admin.activer_formule(c, h, formule)
            admin.journaliser(c, moi, action, "organisation", hid, h["nom"], **{"avant": avant, "après": f["nom"],
                                                                              "motif": motif})
            notif.pour_organisation(c, hid, f"Formule {f['nom']} active", "Activée par l'équipe CallPlot.",
                                    f"/h/{hid}/abonnement", roles=("administration",))
            info = f"Formule {f['nom']} active (sans paiement enregistré)."
        elif action == "suspendre":
            if h.get("suspendu_le"):
                raise Redirection(retour + "?erreur=" + quote("Ce compte est déjà suspendu."))
            if not motif:
                raise Redirection(retour + "?erreur=" + quote("Indiquez le motif de la suspension."))
            c.execute("update hotels set suspendu_le = now(), suspendu_motif = %s where id = %s", (motif, hid))
            admin.journaliser(c, moi, action, "organisation", hid, h["nom"], motif=motif)
            notif.pour_organisation(c, hid, "Votre compte CallPlot est suspendu",
                                    "L'export reste disponible. Écrivez au support pour en savoir plus.", "/support",
                                    roles=("administration",))
            info = "Compte suspendu : seuls l'export et le support restent accessibles."
        elif action == "reactiver":
            if not h.get("suspendu_le"):
                raise Redirection(retour + "?erreur=" + quote("Ce compte n'est pas suspendu."))
            c.execute("update hotels set suspendu_le = null, suspendu_motif = null where id = %s", (hid,))
            admin.journaliser(c, moi, action, "organisation", hid, h["nom"], motif=motif)
            notif.pour_organisation(c, hid, "Votre compte CallPlot est réactivé", "Tout l'espace est de nouveau accessible.",
                                    f"/h/{hid}", roles=("administration",))
            info = "Compte réactivé."
        else:
            raise HTTPException(400, "Action inconnue.")
    raise Redirection(retour + "?info=" + quote(info))


@app.post("/admin/utilisateurs/{uid}/verification")
def admin_renvoyer_verification(request: Request, uid: str, retour: str = Form("/admin")):
    moi = exiger_admin_callplot(request)
    retour = retour if retour.startswith("/admin") else "/admin"
    sep = "&" if "?" in retour else "?"
    with db.proprio() as c:
        u = c.execute("select id, email, nom, email_verifie_le from utilisateurs where id = %s",
                      (uid if re.fullmatch(r"[0-9a-f-]{36}", uid) else None,)).fetchone()
        if not u:
            raise HTTPException(404, "Compte introuvable.")
        if u["email_verifie_le"]:
            raise Redirection(retour + sep + "erreur=" + quote(f"{u['email']} est déjà vérifiée."))
        envoyer_verification(c, u["id"], u["email"], u["nom"] or "")
        admin.journaliser(c, moi, "renvoyer_verification", "utilisateur", u["id"], u["email"])
    raise Redirection(retour + sep + "info=" + quote(f"E-mail de vérification renvoyé à {u['email']}."))


@app.get("/admin/prestataires", response_class=HTMLResponse)
def admin_prestataires(request: Request, info: str = ""):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        ps = admin.prestataires(c)
    return page_admin(request, moi, "partiels/admin_prestataires.html", "Prestataires · back office", "prestataires",
                      ps=ps, info=info)


@app.post("/admin/prestataires/{pid}/emails")
def admin_emails_prestataire(request: Request, pid: str, actif: str = Form("")):
    """Active ou coupe les e-mails de notification envoyés aux membres d'un prestataire (alertes, comptes rendus,
    surveillance, fin d'import…). La cloche dans CallPlot n'est pas concernée."""
    moi = exiger_admin_callplot(request)
    actif_ = actif == "oui"
    with db.proprio() as c:
        p = c.execute("update prestataires set notifications_email = %s where id = %s returning id, nom",
                      (actif_, pid if re.fullmatch(r"[0-9a-f-]{36}", pid) else None)).fetchone()
        if not p:
            raise HTTPException(404, "Prestataire introuvable.")
        admin.journaliser(c, moi, "emails_prestataire", "prestataire", p["id"], p["nom"],
                          etat="activés" if actif_ else "coupés")
    info = (f"Les membres de {p['nom']} reçoivent de nouveau les e-mails de notification." if actif_ else
            f"Les membres de {p['nom']} ne reçoivent plus les e-mails de notification.")
    raise Redirection("/admin/prestataires?info=" + quote(info))


@app.get("/admin/standards", response_class=HTMLResponse)
def admin_standards(request: Request):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        cxs = admin.standards(c)
    return page_admin(request, moi, "partiels/admin_standards.html", "Standards · back office", "standards", cxs=cxs)


@app.get("/admin/integrations", response_class=HTMLResponse)
def admin_interets(request: Request):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        par = admin.interets(c)
    return page_admin(request, moi, "partiels/admin_interets.html", "Intégrations demandées · back office", "interets",
                      par=par)


@app.get("/admin/journal", response_class=HTMLResponse)
def admin_journal(request: Request):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        lignes = admin.journal(c)
    return page_admin(request, moi, "partiels/admin_journal.html", "Journal · back office", "journal", lignes=lignes)


@app.get("/admin/support", response_class=HTMLResponse)
def admin_support(request: Request, statut: str = "ouvertes"):
    moi = exiger_admin_callplot(request)
    where = {"ouvertes": "where d.statut <> 'resolue'", "tout": ""}.get(statut, "where d.statut = %s")
    with db.proprio() as c:
        demandes = c.execute("select d.*, h.nom organisation from demandes_support d left join hotels h on h.id = d.hotel_id "
                             f"{where} order by d.statut = 'resolue', d.maj_le desc limit 300",
                             (statut,) if "%s" in where else ()).fetchall()
        compte = {r["statut"]: r["n"] for r in c.execute("select statut, count(*) n from demandes_support group by statut")}
    return page_admin(request, moi, "partiels/admin_support.html", "Support · administration", "support",
                      demandes=demandes, statut=statut, compte=compte, S=support)


@app.get("/admin/support/{did}", response_class=HTMLResponse)
def admin_demande(request: Request, did: int, info: str = ""):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        d = _demande(c, did)
    return page_admin(request, moi, "partiels/support_demande.html", f"Demande {support.reference(d)}", "support",
                      d=d, info=info, S=support, admin=True)


@app.post("/admin/support/{did}")
def admin_repondre(request: Request, did: int, texte: str = Form(""), statut: str = Form("")):
    moi = exiger_admin_callplot(request)
    with db.proprio() as c:
        d = _demande(c, did)
        support.ajouter(c, d, "support", "Support CallPlot", texte.strip()[:5000] or None, statut)
    raise Redirection(f"/admin/support/{did}?info=" + quote("Enregistré : la personne est prévenue."))


@app.get("/mentions", response_class=HTMLResponse)
def mentions(request: Request):
    return page(request, "mentions.html")


@app.get("/h/{hid}/stats.json")
def stats_json(request: Request, hid: str, periode: str = "7j", comparer: str = "precedente", type: str = "",
               service: str = "", poste: str = "", numero: str = "", du: str = "", au: str = ""):
    moi = connecte(request)
    if not db.role(moi["id"], hid, "consultation"):
        raise HTTPException(403, "Vous n'avez pas accès à ce tableau de bord.")
    for d in (du, au):
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?", d):
            raise HTTPException(400, "Date invalide.")
    periode = periode if periode in stats.PERIODES else "7j"
    defaut = comparer == "precedente" and not (type or service or poste or numero or du or au)
    with db.web(moi["id"]) as c:
        if defaut:
            r = c.execute("select valeur from stats_cache where hotel_id = %s and cle = %s "
                          "and calcule_le > now() - make_interval(secs => %s)",
                          (hid, periode, config.STATS_INTERVALLE + 300)).fetchone()
            if r:
                return JSONResponse(r["valeur"], headers={"Cache-Control": "no-store"})
        res = stats.calculer(c, hid, periode, comparer, type, service, poste, numero, du, au)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})




def estimation_analyse(abo, heures: float) -> dict:
    """Ce que coûterait l'analyse de N heures : incluse dans le forfait, facturée en dépassement, ou bloquée au plafond."""
    if not abo or abo["statut"] not in ("essai", "actif"):
        return {"texte": "Analyse impossible tant que l'accès est suspendu.", "bloque": True}
    reste_inclus = max(0.0, abo["quota"] - abo["utilisees"])
    reste_total = max(0.0, abo["plafond_h"] - abo["utilisees"])
    hfr = lambda x: f"{x:.1f} h".replace(".", ",")
    if heures <= reste_inclus:
        return {"texte": f"Inclus dans votre {'essai' if abo['statut'] == 'essai' else 'forfait'} "
                         f"(il vous reste {hfr(reste_inclus)} ce mois-ci) : aucun coût supplémentaire.", "cout": 0.0}
    if abo["statut"] == "essai":
        return {"texte": f"Votre essai comprend encore {hfr(reste_inclus)} : l'analyse s'arrêtera une fois ces heures "
                         f"utilisées. Choisissez une formule pour tout analyser.", "cout": 0.0}
    hors = min(heures, reste_total) - reste_inclus
    cout = hors * abo["formule"]["depassement"]
    texte = (f"{hfr(reste_inclus)} incluses dans votre forfait, puis {hfr(hors)} en dépassement, soit environ "
             f"{abonnement.euros(cout)} HT.")
    if heures > reste_total:
        texte += f" Au-delà de votre plafond ({hfr(reste_total)} au total), l'analyse s'arrêtera."
    return {"texte": texte, "cout": cout}


@app.get("/h/{hid}/reglages", response_class=HTMLResponse)
def reglages(request: Request, hid: str, enregistre: int = 0, erreur: str = "", info: str = "",
             recherche: int = 0):
    if recherche:                    # ancien lien : la recherche est désormais dans Intégrations
        raise Redirection(f"/h/{hid}/standard?recherche={recherche}#passe")
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    with db.proprio() as c:
        r = c.execute("select objectif_decroche, jour_debut, jour_fin, transcription, transcription_depuis, "
                      "numeros_mode, numeros_sans_limite from hotels where id = %s", (hid,)).fetchone()
        services_hotel(c, hid)
        services = c.execute("select id, nom, objectif_decroche from services where hotel_id = %s order by nom",
                             (hid,)).fetchall()
        hist = historique.etat(c, hid)
        restant = max(0.0, ctx["abo"]["plafond_h"] - ctx["abo"]["utilisees"]) if ctx.get("abo") else 0.0
    return page(request, "reglages.html", moi=moi, **ctx, r=r, services=services, enregistre=enregistre,
                erreur=erreur, info=info, menu="reglages", ia_active=config.IA_ACTIVE, conso=audio.consommation(hid),
                prix_minute=config.IA_PRIX_MINUTE, restant_h=restant, hist=hist)


@app.post("/h/{hid}/integrations/rechercher-enregistrements")
def rechercher_enregistrements(request: Request, hid: str, jours: int = Form(...)):
    """Avant d'analyser des appels passés : on demande au standard quels enregistrements il a encore."""
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    if jours not in (7, 30, 90):
        raise HTTPException(400, "Période inconnue.")
    if not ctx["h"]["transcription"]:
        raise Redirection(f"/h/{hid}/standard?erreur=" + quote("Activez d'abord l'analyse des conversations dans Organisation.") + "#passe")
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        if not cx or not cx["connecte_le"] or not cx["secret_chiffre"]:
            raise Redirection(f"/h/{hid}/standard?erreur=" + quote("Connectez d'abord le standard.") + "#passe")
        try:
            res = audio.rechercher_enregistrements(c, hid, cx, jours, moi["id"])
        except yeastar.ErreurYeastar as e:
            raise Redirection(f"/h/{hid}/standard?erreur=" + quote(
                f"Le standard n'a pas pu donner la liste de ses enregistrements : {e}") + "#passe")
    raise Redirection(f"/h/{hid}/standard?recherche={res['id']}#passe")


@app.post("/h/{hid}/integrations/analyser-passe")
def analyser_passe(request: Request, hid: str, recherche: int = Form(...), confirmer: str = Form("")):
    """Analyse des appels trouvés par la recherche, sur confirmation explicite."""
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    if confirmer != "oui":
        raise Redirection(f"/h/{hid}/standard?recherche={recherche}&erreur=" + quote("Cochez la case pour confirmer l'analyse.") + "#passe")
    if not ctx["h"]["transcription"]:
        raise Redirection(f"/h/{hid}/standard?erreur=" + quote("Activez d'abord l'analyse des conversations dans Organisation.") + "#passe")
    with db.proprio() as c:
        n = audio.lancer_recherche(c, hid, recherche)
    if not n:
        raise Redirection(f"/h/{hid}/standard?erreur=" + quote("Cette recherche a déjà été lancée ou a expiré : relancez une recherche.") + "#passe")
    collecte.reveiller()
    raise Redirection(f"/h/{hid}/standard?info=" + quote(
        f"{n} appel(s) mis en analyse. Ils sont traités au fil des passages (toutes les 5 minutes) et décomptés de "
        f"votre forfait.") + "#passe")


@app.post("/h/{hid}/historique")
def importer_historique(request: Request, hid: str, jours: int = Form(...), retour: str = Form("")):
    """Récupérer l'historique du journal des appels (30 jours à 24 mois), en arrière-plan."""
    moi = connecte(request)
    exiger(moi, hid, "integration")
    if jours not in historique.CHOIX:
        raise HTTPException(400, "Période inconnue.")
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        if not cx or not cx["connecte_le"]:
            raise HTTPException(400, "Connectez d'abord le standard.")
        historique.demander(c, hid, cx["id"], jours, moi["id"])
    collecte.reveiller()
    retour = retour if retour.startswith(f"/h/{hid}/") else f"/h/{hid}/standard"
    raise Redirection(retour + ("&" if "?" in retour else "?") + "info=" + quote(
        f"Import de l'historique lancé ({historique.CHOIX[jours]}). Il se fait en arrière-plan : vous pouvez fermer "
        f"cette page.") + "#historique")


@app.get("/h/{hid}/historique.json")
def historique_json(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "integration")
    with db.proprio() as c:
        e = historique.etat(c, hid)
    if not e:
        return JSONResponse({"en_cours": False})
    return JSONResponse({"en_cours": e["en_cours"], "pct": e["pct"], "importes": e["importes"],
                         "jusqu": e["jusqu"].strftime("%d/%m/%Y") if e["jusqu"] else None,
                         "erreur": e["erreur"]}, headers={"Cache-Control": "no-store"})


@app.post("/h/{hid}/integration/analyse")
def integration_analyse(request: Request, hid: str, activer: str = Form("0"), cx: str = Form("")):
    """Étape « Analyse des conversations » de l'intégration : un choix explicite de l'organisation (RGPD)."""
    moi = connecte(request)
    exiger(moi, hid, "administration")
    oui = activer == "1"
    with db.proprio() as c:
        c.execute("update hotels set transcription_depuis = case when %s and not transcription then now() "
                  "else transcription_depuis end, transcription = %s where id = %s", (oui, oui, hid))
    raise Redirection(f"/h/{hid}/integration?etape=5" + (f"&cx={quote(cx)}" if cx else "") + "&info=" + quote(
        "Analyse des conversations activée : pensez à activer l'enregistrement dans Yeastar (guide ci-dessous)."
        if oui else "Analyse des conversations désactivée.") + "#analyse")


@app.post("/h/{hid}/reglages")
async def enregistrer_reglages(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    f = await formulaire(request)

    def nombre(nom, lo, hi, vide=None):
        v = str(f.get(nom, "")).strip().rstrip("%").strip()
        if not v:
            return vide
        if not v.isdigit() or not lo <= int(v) <= hi:
            raise Redirection(f"/h/{hid}/reglages?erreur=" + quote("Valeur hors limites : vérifiez les champs."))
        return int(v)

    objectif = nombre("objectif_decroche", 1, 100, 90)
    debut, fin = nombre("jour_debut", 0, 23, 7), nombre("jour_fin", 1, 24, 22)
    mode_num = str(f.get("numeros_mode") or "aucun")
    mode_num = mode_num if mode_num in ("aucun", "rappel", "tous") else "aucun"
    if debut >= fin:
        raise Redirection(f"/h/{hid}/reglages?erreur=" + quote("L'heure de début de journée doit précéder l'heure de fin."))
    with db.proprio() as c:
        c.execute("update hotels set objectif_decroche = %s, jour_debut = %s, jour_fin = %s, "
                  "transcription_depuis = case when %s and not transcription then now() else transcription_depuis end, "
                  "transcription = %s, numeros_mode = %s, numeros_a_rappeler = %s, numeros_sans_limite = %s where id = %s",
                  (objectif, debut, fin, f.get("transcription") == "1", f.get("transcription") == "1",
                   mode_num, mode_num != "aucun", mode_num == "tous" and f.get("numeros_sans_limite") == "1", hid))
        if mode_num == "aucun":                          # désactivé : les numéros gardés sont effacés tout de suite
            c.execute("delete from numeros_rappel where hotel_id = %s", (hid,))
            c.execute("delete from numeros_etapes where hotel_id = %s", (hid,))
        collecte.appliquer_duree_numeros(c, hid)
        for s in c.execute("select id from services where hotel_id = %s", (hid,)).fetchall():
            c.execute("update services set objectif_decroche = %s where id = %s",
                      (nombre(f"service_{s['id']}", 1, 100), s["id"]))
        c.execute("delete from stats_cache where hotel_id = %s", (hid,))
    raise Redirection(f"/h/{hid}/reglages?enregistre=1")


@app.post("/h/{hid}/organisation")
def enregistrer_organisation(request: Request, hid: str, nom: str = Form(...), type_activite: str = Form("autre"),
                             siret: str = Form(""), adresse: str = Form("")):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    siret = re.sub(r"\s", "", siret)
    if not nom.strip():
        raise Redirection(f"/h/{hid}/reglages?erreur=" + quote("Le nom de l'organisation est obligatoire."))
    if siret and not siret_valide(siret):
        raise Redirection(f"/h/{hid}/reglages?erreur=" + quote("Le numéro SIRET doit compter 14 chiffres valides."))
    with db.proprio() as c:
        c.execute("update hotels set nom = %s, type_activite = %s, siret = %s, adresse = %s where id = %s",
                  (nom.strip()[:120], type_activite if type_activite in TYPES_ACTIVITE else "autre", siret or None,
                   adresse.strip()[:300] or None, hid))
    raise Redirection(f"/h/{hid}/reglages?info=" + quote("Fiche de l'organisation enregistrée."))


def exiger_telephones(moi, hid):
    ctx = contexte_hotel(moi, hid)
    if not {"administration", "integration"} & set(ctx["roles"]):
        raise HTTPException(403, "Cette page demande le rôle Administration ou Intégration sur cette organisation.")
    return ctx


@app.get("/h/{hid}/telephones", response_class=HTMLResponse)
def telephones(request: Request, hid: str, info: str = "", erreur: str = ""):
    """Téléphones et services : nom parlant de chaque téléphone, service auquel il appartient, liste des services."""
    moi = connecte(request)
    ctx = exiger_telephones(moi, hid)
    with db.proprio() as c:
        services = services_hotel(c, hid)
        cx = connexion_de_l_hotel(c, hid)
        postes = c.execute("select p.id, p.numero, p.nom_yeastar, p.genre, p.exclu, p.membres, p.numeros_entrants, "
                           "p.touches, s.nom service from postes p "
                           "left join services s on s.id = p.service_id "
                           "where p.hotel_id = %s and p.connexion_id = %s and p.valable_au is null "
                           "order by p.genre = 'poste' desc, p.genre, length(p.numero), p.numero",
                           (hid, cx["id"] if cx else 0)).fetchall()
        ouvertures = [{"id": r["id"], "nom": r["nom"], "texte": horaires.ecrire(r["horaires"])} for r in c.execute(
            "select id, nom, horaires from services where hotel_id = %s order by nom", (hid,))]
    for p in postes:
        p["defaut"] = tel.nom_par_defaut(p["numero"], p["nom_yeastar"])
        p["libelle_genre"] = structure.GENRES.get(p["genre"], "Poste")
        p["touches_txt"] = ", ".join(f"{k} → {v.get('libelle')}" for k, v in sorted((p["touches"] or {}).items()))
    return page(request, "telephones.html", moi=moi, **ctx, services=services, postes=postes, cx=cx, info=info,
                erreur=erreur, ouvertures=ouvertures, menu="telephones")


@app.post("/h/{hid}/horaires")
async def enregistrer_horaires(request: Request, hid: str):
    """Horaires d'ouverture de chaque service : une demande faite service fermé pèse plus lourd dans le suivi."""
    moi = connecte(request)
    exiger_telephones(moi, hid)
    f = await formulaire(request)
    with db.proprio() as c:
        services = c.execute("select id, nom from services where hotel_id = %s", (hid,)).fetchall()
        lus = {}
        for r in services:
            if f"horaires_{r['id']}" in f:
                try:
                    lus[r["id"]] = horaires.lire(str(f[f"horaires_{r['id']}"]))
                except horaires.HorairesIllisibles as e:
                    raise Redirection(f"/h/{hid}/telephones?erreur=" + quote(f"{r['nom']} : {e}") + "#horaires")
        for sid, h in lus.items():
            c.execute("update services set horaires = %s where id = %s and hotel_id = %s",
                      (Jsonb(h) if h else None, sid, hid))
        # les fiches ouvertes tiennent compte des nouveaux horaires tout de suite
        suivi.passage_hotel(c, hid)
    raise Redirection(f"/h/{hid}/telephones?info=" + quote("Horaires enregistrés.") + "#horaires")


@app.post("/h/{hid}/telephones")
async def enregistrer_telephones(request: Request, hid: str):
    moi = connecte(request)
    exiger_telephones(moi, hid)
    f = await formulaire(request)
    with db.proprio() as c:
        noms = {}
        for p in c.execute("select id, numero, nom_yeastar from postes where hotel_id = %s and valable_au is null",
                           (hid,)).fetchall():
            if f"nom_{p['id']}" in f:     # champ vidé : retour au nom du standard
                noms[p["id"]] = str(f[f"nom_{p['id']}"]).strip() or tel.nom_par_defaut(p["numero"], p["nom_yeastar"])
        avant = {r["id"]: r["nom"] for r in c.execute(
            "select p.id, s.nom from postes p left join services s on s.id = p.service_id where p.hotel_id = %s", (hid,))}
        tel.appliquer_noms(c, hid, noms)
        if "exclusions" in f:     # « Ne pas importer » : cases cochées = téléphones exclus
            exclus = [int(k[6:]) for k in f if k.startswith("exclu_") and k[6:].isdigit()]
            c.execute("update postes set exclu = (id = any(%s)) where hotel_id = %s and valable_au is null", (exclus, hid))
            purger_exclus(c, hid)
            structure.rattacher_services(c, hid)
        changes = [pid for pid, nom in noms.items() if avant.get(pid) != nom]
        if changes:
            qui = moi["nom"] or moi["email"]
            notif.pour_organisation(c, hid, f"{qui} a renommé {len(changes)} téléphone(s)",
                                    "Vérifiez que les noms vous parlent : ce sont ceux de vos statistiques.",
                                    f"/h/{hid}/telephones", sauf=moi["id"])
    raise Redirection(f"/h/{hid}/telephones?info=" + quote("Noms enregistrés."))


def jauge_recherche(rech) -> dict:
    """Part des appels décrochés de la période pour lesquels le standard a un enregistrement."""
    decroches = rech.get("decroches") or 0
    trouves = rech.get("trouves") if rech.get("trouves") is not None else len(rech["appels"])
    pct = round(100 * min(trouves, decroches) / decroches) if decroches else (100 if trouves else 0)
    return {"decroches": decroches, "trouves": trouves, "deja": rech.get("deja") or 0, "pct": pct,
            "classe": "ok" if pct >= 80 else ("att" if pct >= 30 else "ko")}


@app.get("/h/{hid}/standard", response_class=HTMLResponse)
def standard(request: Request, hid: str, envoye: int = 0, test: int = 0, info: str = "", erreur: str = "",
             recherche: int = 0):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    if "administration" not in ctx["roles"]:
        raise Redirection(f"/h/{hid}/integration")
    sante, controles = None, None
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        if cx and cx["connecte_le"]:
            sante = c.execute(
                "select (select fin from collectes where connexion_id = %(cx)s and erreur is null order by id desc limit 1) ok_le,"
                " (select erreur from collectes where connexion_id = %(cx)s order by id desc limit 1) erreur,"
                " (select fin from collectes where connexion_id = %(cx)s order by id desc limit 1) derniere,"
                " (select count(*) from postes where hotel_id = %(h)s and connexion_id = %(cx)s and valable_au is null) postes,"
                " (select count(*) from postes where hotel_id = %(h)s and connexion_id = %(cx)s and valable_au is null"
                "   and service_id is null) sans_service,"
                " (select count(distinct service_id) from postes where hotel_id = %(h)s and connexion_id = %(cx)s"
                "   and valable_au is null) services,"
                " (select count(*) from appels where hotel_id = %(h)s and connexion_id = %(cx)s) appels,"
                " (select count(*) from appels where hotel_id = %(h)s and connexion_id = %(cx)s"
                "   and importe_le > now() - interval '24 hours') appels_24h,"
                " (select max(debut) from appels where hotel_id = %(h)s and connexion_id = %(cx)s) dernier_appel,"
                " (select count(*) from pbx_connexions where hotel_id = %(h)s and archive_le is not null) archives",
                {"cx": cx["id"], "h": hid}).fetchone()
    if test and sante:
        try:
            controles = collecte.client(cx).verifier()
        except yeastar.ErreurYeastar as e:
            controles = [{"nom": "Connexion à l'API", "ok": False, "detail": str(e), "technique": e.technique}]
    with db.proprio() as c:
        hist = historique.etat(c, hid)
        rap = rapports_yeastar.etat(c, hid) if sante else None
        rech = c.execute("select * from recherches_enregistrements where id = %s and hotel_id = %s and lance_le is null "
                         "and cree_le > now() - interval '1 day'", (recherche, hid)).fetchone() if recherche else None
    if rech:
        rech["heures"] = rech["secondes"] / 3600
        rech["estimation"] = estimation_analyse(ctx.get("abo"), rech["heures"])
        rech["jauge"] = jauge_recherche(rech)
    return page(request, "standard.html", moi=moi, **ctx, cx=cx, envoye=envoye, sante=sante, controles=controles,
                info=info, erreur=erreur, rech=rech, systemes=systemes_hotel(hid), hist=hist, HIST_CHOIX=historique.CHOIX,
                conso=audio.consommation(hid) if sante else None, menu="standard", rap=rap,
                alerte_pct=config.ENREG_ALERTE_PCT, tampon_h=config.TAMPON_HEURES)


@app.post("/h/{hid}/integrations/capacite-enregistrement")
def capacite_enregistrement(request: Request, hid: str, minutes: int = Form(...)):
    """Capacité d'enregistrement du standard (en minutes), pour l'alerte de remplissage."""
    moi = connecte(request)
    contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    if not 0 <= minutes <= 1_000_000:
        raise HTTPException(400, "Capacité invalide.")
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        if not cx or str(cx["hotel_id"]) != str(hid):
            raise HTTPException(403, "Ce standard est géré par votre prestataire.")
        c.execute("update pbx_connexions set enreg_quota_min = %s where id = %s", (minutes, cx["id"]))
    raise Redirection(f"/h/{hid}/standard?info=" + quote("Capacité d'enregistrement enregistrée.") + "#remplissage")


@app.post("/h/{hid}/integrations/prevenir")
def etre_prevenu(request: Request, hid: str, systeme: str = Form(...), retour: str = Form("")):
    """« Être prévenu » pour un système téléphonique pas encore branché : l'intérêt est gardé et le support prévenu."""
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid, libre=True)
    if not ({"administration", "integration"} & set(ctx["roles"])):
        raise HTTPException(403, "Réservé à l'administration et à l'intégration.")
    s = next((x for x in SYSTEMES if x["cle"] == systeme and not x["dispo"]), None)
    if not s:
        raise HTTPException(404, "Système inconnu.")
    with db.proprio() as c:
        nouveau = c.execute("insert into interets_integration (hotel_id, systeme, demande_par) values (%s, %s, %s) "
                            "on conflict do nothing returning 1", (hid, systeme, moi["id"])).fetchone()
    if nouveau and config.EMAIL_SUPPORT:
        emails.envoyer(config.EMAIL_SUPPORT, f"Intérêt pour {s['nom']} : {ctx['h']['nom']}",
                       f"{ctx['h']['nom']} souhaite être prévenu quand {s['nom']} sera disponible "
                       f"(demandé par {moi['nom'] or moi['email']}).\n")
    retour = retour if retour.startswith(f"/h/{hid}/") else f"/h/{hid}/integration"
    sep = "&" if "?" in retour else "?"
    raise Redirection(f"{retour}{sep}info=" + quote(f"C'est noté : nous vous préviendrons dès que {s['nom']} sera disponible."))


@app.post("/h/{hid}/inviter-prestataire")
def inviter_prestataire(request: Request, hid: str, email: str = Form(...)):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Adresse e-mail invalide.")
    h = hotel(hid)
    with db.proprio() as c:
        lien_ = creer_invitation(c, sens="hotel_invite", cible="prestataire", hotel_id=hid, email=email,
                                 roles=["integration"], invite_par=moi["id"])
        notif.pour_email(c, email, f"{h['nom']} vous invite à connecter son standard",
                         "Acceptez l'invitation pour configurer la connexion.", "/espaces")
    emails.envoyer(email, f"{h['nom']} vous invite à connecter son standard téléphonique",
                   f"Bonjour,\n\n{moi['nom'] or moi['email']} ({h['nom']}) vous demande de connecter son PBX Yeastar "
                   f"à CallPlot. Vous aurez le rôle Intégration sur cette organisation : vous configurez la connexion et "
                   f"nommez les postes, sans accès aux appels ni aux synthèses.\n\nAccepter l'invitation (valable 7 jours) :\n"
                   f"{lien_}\n\nSi vous avez déjà un compte CallPlot, cette organisation s'ajoutera à vos espaces.",
                   bouton="Voir l'invitation")
    raise Redirection(f"/h/{hid}/standard?envoye=1")


# ----------------------------------------------------------------- intégration
def connexion_utilisable(moi, hid, cx_id):
    """La connexion appartient à l'hôtel, ou à une entreprise du membre qui a un accès actif à l'hôtel."""
    with db.proprio() as c:
        cx = c.execute("select * from pbx_connexions where id = %s", (cx_id,)).fetchone()
        if not cx:
            return None
        if str(cx["hotel_id"]) == str(hid):
            return cx
        ok = cx["prestataire_id"] and c.execute(
            "select 1 from acces_prestataire a join membres_prestataire m on m.prestataire_id = a.prestataire_id "
            "where a.hotel_id = %s and a.prestataire_id = %s and a.statut = 'actif' and m.user_id = %s",
            (hid, cx["prestataire_id"], moi["id"])).fetchone()
        if not ok and cx["prestataire_id"] and db.role(moi["id"], hid, "integration") and c.execute(
                "select 1 from postes where connexion_id = %s and hotel_id = %s", (cx_id, hid)).fetchone():
            # PBX mutualisé du prestataire qui sert déjà cette organisation : le client peut associer
            # ses propres téléphones à ses services, sans voir ceux des autres clients.
            return {**cx, "restreint": True}
    return cx if ok else None


def prestataires_avec_acces(moi, hid):
    with db.proprio() as c:
        return c.execute(
            "select p.id, p.nom from acces_prestataire a join prestataires p on p.id = a.prestataire_id "
            "join membres_prestataire m on m.prestataire_id = p.id where a.hotel_id = %s and a.statut = 'actif' "
            "and m.user_id = %s and 'integration' = any(a.roles::text[])", (hid, moi["id"])).fetchall()


@app.get("/h/{hid}/integration", response_class=HTMLResponse)
def integration(request: Request, hid: str, etape: int = 1, cx: int | None = None, erreur: str = "", change: int = 0,
                info: str = ""):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "integration")
    prestas = prestataires_avec_acces(moi, hid)
    with db.proprio() as c:
        actuelle = connexion_de_l_hotel(c, hid)
        mutualisees = c.execute("select id, nom, hote, prestataire_id from pbx_connexions where prestataire_id = any(%s) "
                                "order by nom", ([p["id"] for p in prestas],)).fetchall() if prestas else []
    cx_id = cx or (actuelle["id"] if actuelle else None)
    connexion_ = connexion_utilisable(moi, hid, cx_id) if cx_id else None
    donnees = {}
    if etape >= 3 and not connexion_:
        raise Redirection(f"/h/{hid}/integration?etape=2")
    if etape == 3:
        try:
            donnees["controles"] = collecte.client(connexion_).verifier()
        except yeastar.ErreurYeastar as e:
            donnees["controles"] = [{"nom": "Connexion à l'API", "ok": False, "detail": str(e), "technique": e.technique}]
    if etape in (4, 5):
        with db.proprio() as c:
            donnees["hist"] = historique.etat(c, hid)
        donnees["HIST_CHOIX"] = historique.CHOIX
    if etape == 4:
        donnees.update(liste_postes(hid, connexion_))
    if etape == 5:          # récapitulatif après l'enregistrement des associations
        with db.proprio() as c:
            donnees["associations"] = c.execute(
                "select p.numero, p.nom_yeastar, s.nom service from postes p left join services s on s.id = p.service_id "
                "where p.hotel_id = %s and p.connexion_id = %s and p.valable_au is null order by s.nom nulls last, p.numero",
                (hid, connexion_["id"])).fetchall()
            for a in donnees["associations"]:
                a["technique"] = tel.nom_technique(a["service"], a["numero"])
            donnees["nb_numeros"] = c.execute("select count(*) n from numeros where hotel_id = %s and connexion_id = %s",
                                              (hid, connexion_["id"])).fetchone()["n"]
            donnees["derniere"] = c.execute("select fin, erreur from collectes where connexion_id = %s "
                                            "order by id desc limit 1", (connexion_["id"],)).fetchone()
        donnees["mes_prestas"] = prestas
    return page(request, "integration.html", moi=moi, **ctx, etape=etape, cx=connexion_, prestas=prestas,
                mutualisees=mutualisees, erreur=erreur, change=change, menu="integration", info=info,
                systemes=systemes_hotel(hid), seul_integ="consultation" not in ctx["roles"],
                **donnees)


@app.post("/h/{hid}/integration/autorisation")
def autorisation(request: Request, hid: str, mode: str = Form("propre"), hote: str = Form(""),
                 client_id: str = Form(""), secret: str = Form(""), connexion_id: str = Form(""),
                 prestataire_id: str = Form(""), nom: str = Form("")):
    moi = connecte(request)
    exiger(moi, hid, "integration")
    if mode == "existante":
        cx = connexion_utilisable(moi, hid, int(connexion_id or 0))
        if not cx or cx.get("restreint"):
            raise HTTPException(403, "Cette connexion PBX n'est pas utilisable pour cette organisation.")
        raise Redirection(f"/h/{hid}/integration?etape=3&cx={cx['id']}")
    try:
        hote_n = yeastar.normaliser_hote(hote)
        essai = yeastar.Client(hote_n, client_id, secret)
        try:
            essai.jeton_valide()
        finally:
            essai.fermer(revoquer=True)      # libéré tout de suite : il ne compte pas dans la limite de 8
    except yeastar.ErreurYeastar as e:
        raise Redirection(f"/h/{hid}/integration?etape=2&erreur={quote(str(e))}")
    with db.proprio() as c:
        if mode == "mutualise":
            if prestataire_id not in {str(p["id"]) for p in prestataires_avec_acces(moi, hid)}:
                raise HTTPException(403, "Choisissez une entreprise prestataire qui a accès à cette organisation.")
            cx_id = c.execute("insert into pbx_connexions (prestataire_id, nom, hote, client_id, secret_chiffre) "
                              "values (%s, %s, %s, %s, %s) returning id",
                              (prestataire_id, nom.strip() or "PBX mutualisé", hote_n, client_id.strip(),
                               securite.chiffrer(secret))).fetchone()["id"]
        else:
            existe = c.execute("select id from pbx_connexions where hotel_id = %s and archive_le is null "
                               "and hote = %s", (hid, hote_n)).fetchone()
            if existe:        # même standard, nouvelles clés : la connexion continue

                cx_id = existe["id"]
                c.execute("update pbx_connexions set hote = %s, client_id = %s, secret_chiffre = %s where id = %s",
                          (hote_n, client_id.strip(), securite.chiffrer(secret), cx_id))
            else:
                cx_id = c.execute("insert into pbx_connexions (hotel_id, nom, hote, client_id, secret_chiffre) "
                                  "values (%s, 'PBX de l''organisation', %s, %s, %s) returning id",
                                  (hid, hote_n, client_id.strip(), securite.chiffrer(secret))).fetchone()["id"]
    collecte.oublier(cx_id)
    raise Redirection(f"/h/{hid}/integration?etape=3&cx={cx_id}")


def liste_postes(hid, cx):
    """Tout ce que le standard peut faire sonner (postes, files d'attente, groupes d'appel, menus vocaux), avec les
    numéros entrants qui y arrivent, et les numéros vus dans les appels."""
    c_ = collecte.client(cx)
    try:
        cfg = structure.lire(c_)
        pbx_postes, erreur = cfg["objets"], None
        if not any(o["genre"] == "poste" for o in pbx_postes):      # lecture détaillée refusée : liste simple
            pbx_postes = [{**p, "genre": "poste", "membres": [], "numeros_entrants": []} for p in c_.postes()] + \
                [o for o in pbx_postes if o["genre"] != "poste"]
        pbx_numeros = c_.numeros()
    except yeastar.ErreurYeastar as e:
        cfg, pbx_postes, pbx_numeros, erreur = {"routes": [], "erreurs": []}, [], [], str(e)
    mutualise = cx["hotel_id"] is None
    with db.proprio() as c:
        services = services_hotel(c, hid)
        attribues = {r["numero"]: r for r in c.execute(
            "select p.numero, p.hotel_id, p.exclu, s.nom service from postes p left join services s on s.id = p.service_id "
            "where p.connexion_id = %s and p.valable_au is null", (cx["id"],))}
        nums = {r["numero"]: r["hotel_id"] for r in c.execute(
            "select numero, hotel_id from numeros where connexion_id = %s", (cx["id"],))}
    if cx.get("restreint"):     # le client ne voit que ses propres téléphones
        pbx_postes = [p for p in pbx_postes if str((attribues.get(p["numero"]) or {}).get("hotel_id")) == str(hid)]
        pbx_numeros, nums, mutualise = [], {}, False
    siens = {n for n, a in attribues.items() if str(a["hotel_id"]) == str(hid)}
    postes = []
    for p in pbx_postes:
        a = attribues.get(p["numero"])
        autre = a is not None and str(a["hotel_id"]) != str(hid)
        # standard mutualisé : une file ou un groupe dont tous les membres sont à nous est proposé coché
        a_nous = bool(p.get("membres")) and all(m in siens for m in p["membres"])
        postes.append({**p, "pris": autre, "coche": (a is not None and not autre) or (not mutualise) or (a is None and a_nous),
                       "exclu": bool(a and a["exclu"] and not autre),
                       "service": (a or {}).get("service") if not autre else None,
                       "libelle_genre": structure.GENRES.get(p.get("genre"), "Poste"),
                       "defaut": tel.nom_par_defaut(p["numero"], p.get("nom"))})
    numeros = []
    for n in sorted(set(pbx_numeros) | set(nums)):
        autre = n in nums and str(nums[n]) != str(hid)
        r = structure.route_du_numero(cfg["routes"], n)
        numeros.append({"numero": n, "pris": autre, "coche": (n in nums and not autre) or (not mutualise),
                        "arrive": (r["destination"] or {}).get("libelle") if r and not autre else None})
    return {"postes": postes, "numeros": numeros, "services": services, "mutualise": mutualise, "erreur_pbx": erreur,
            "erreurs_config": cfg.get("erreurs") or []}


def purger_exclus(c, hid) -> int:
    """Retire les appels déjà importés qui ne sont passés que par des téléphones exclus (poste de test…)."""
    r = c.execute("""delete from appels a where a.hotel_id = %s
                     and exists (select 1 from etapes e join postes p on p.id = e.poste_id where e.appel_id = a.id and p.exclu)
                     and not exists (select 1 from etapes e join postes p on p.id = e.poste_id
                                     where e.appel_id = a.id and not p.exclu)""", (hid,))
    if r.rowcount:
        c.execute("delete from stats_cache where hotel_id = %s", (hid,))
    return r.rowcount


@app.post("/h/{hid}/integration/postes")
async def enregistrer_postes(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "integration")
    form = await formulaire(request)
    cx = connexion_utilisable(moi, hid, int(form.get("cx") or 0))
    if not cx:
        raise HTTPException(403, "Connexion PBX inconnue.")
    mutualise = cx["hotel_id"] is None and not cx.get("restreint")
    postes = [k[6:] for k in form if k.startswith("poste_")]
    numeros = [k[7:] for k in form if k.startswith("numero_")]
    numeros += [n.strip() for n in str(form.get("numeros_manuels") or "").replace(";", ",").split(",") if n.strip()]
    if cx.get("restreint"):     # seulement les téléphones déjà attribués à cette organisation
        with db.proprio() as c:
            siens = {r["numero"] for r in c.execute("select numero from postes where connexion_id = %s and hotel_id = %s",
                                                     (cx["id"], hid))}
        postes, numeros = [n for n in postes if n in siens], []
    with db.proprio() as c:
        if mutualise:     # on retire ce qui n'est plus coché pour cet hôtel
            c.execute("delete from postes where connexion_id = %s and hotel_id = %s and not (numero = any(%s))",
                      (cx["id"], hid, postes))
            c.execute("delete from numeros where connexion_id = %s and hotel_id = %s and not (numero = any(%s))",
                      (cx["id"], hid, numeros))
        changement = archiver_ancien_standard(c, hid, cx["id"]) if postes or numeros else 0
        noms = {}
        for num in postes:
            genre = str(form.get(f"genre_{num}") or "poste")
            r = c.execute("insert into postes (connexion_id, hotel_id, numero, nom_yeastar, detecte_le, genre, exclu) "
                          "values (%s, %s, %s, %s, now(), %s, %s) on conflict (connexion_id, numero, valable_du) do update "
                          "set nom_yeastar = coalesce(excluded.nom_yeastar, postes.nom_yeastar), valable_au = null, "
                          "genre = excluded.genre, exclu = excluded.exclu "
                          "where postes.hotel_id = excluded.hotel_id returning id, nom_yeastar",
                          (cx["id"], hid, num, form.get(f"nom_{num}") or None,
                           genre if genre in structure.GENRES else "poste", bool(form.get(f"exclu_{num}")))).fetchone()
            if r:      # nom affiché choisi, sinon le nom du poste dans le standard
                noms[r["id"]] = str(form.get(f"service_{num}") or "").strip() or tel.nom_par_defaut(num, r["nom_yeastar"])
        for num in numeros:
            c.execute("insert into numeros (connexion_id, hotel_id, numero) values (%s, %s, %s) on conflict do nothing",
                      (cx["id"], hid, num))
        premiere = cx["connecte_le"] is None
        c.execute("update pbx_connexions set connecte_le = coalesce(connecte_le, now()) where id = %s", (cx["id"],))
        if premiere:
            invitations_devenues_inutiles(c, hid, moi)
        # Les étapes déjà importées sont rattachées à leur téléphone, puis suivent son nom affiché.
        c.execute("update etapes e set poste_id = p.id from postes p, appels a "
                  "where a.id = e.appel_id and a.hotel_id = %s and p.connexion_id = a.connexion_id "
                  "and p.hotel_id = a.hotel_id and p.numero = e.vers_numero and p.valable_au is null", (hid,))
        tel.appliquer_noms(c, hid, noms)
        purger_exclus(c, hid)
        jours = int(form.get("historique") or 30)
        if (premiere or form.get("historique")) and jours in historique.CHOIX and (postes or numeros):
            historique.demander(c, hid, cx["id"], jours, moi["id"])
    try:          # membres des files et groupes, numéros entrants, touches du menu vocal ; service des files
        structure.synchroniser(db.proprio, cx, collecte.client(cx))
    except Exception as e:                               # noqa: BLE001 — relu par la collecte demain
        log.warning("Organisation du standard (connexion %s) : %s", cx["id"], e)
    collecte.reveiller()
    h = hotel(hid)
    with db.proprio() as c:
        tels_ = c.execute("select p.numero, s.nom from postes p left join services s on s.id = p.service_id "
                          "where p.hotel_id = %s and p.connexion_id = %s and p.valable_au is null", (hid, cx["id"])).fetchall()
        techniques = sum(tel.nom_technique(t["nom"], t["numero"]) for t in tels_)
        qui = moi["nom"] or moi["email"]
        notif.pour_organisation(c, hid, f"{qui} a {'connecté votre standard' if premiere else 'mis à jour vos téléphones'}",
                                f"{len(tels_)} téléphone(s) suivi(s)." + (f" {techniques} ont encore un nom technique : "
                                f"renommez-les pour vous y retrouver." if techniques else ""),
                                f"/h/{hid}/telephones", sauf=moi["id"])
    if "consultation" not in db.roles(moi["id"], hid) or premiere:
        with db.proprio() as c:
            tels = c.execute("select p.numero, s.nom from postes p left join services s on s.id = p.service_id "
                             "where p.hotel_id = %s and p.connexion_id = %s and p.valable_au is null order by p.numero",
                             (hid, cx["id"])).fetchall()
        liste = "\n".join(f"  • Poste {t['numero']} → {t['nom'] or '(sans nom)'}"
                           + ("  (à renommer)" if tel.nom_technique(t["nom"], t["numero"]) else "") for t in tels) or "  (aucun téléphone)"
        a_revoir = sum(tel.nom_technique(t["nom"], t["numero"]) for t in tels)
        for adresse in emails_admins(hid):
            if adresse != moi["email"]:
                emails.notifier(adresse, f"Le standard de {h['nom']} est connecté à CallPlot",
                                f"Bonjour,\n\n{moi['nom'] or moi['email']} a terminé la connexion de votre standard. "
                                f"Voici sous quel nom chaque téléphone apparaîtra dans vos statistiques et comptes rendus :\n\n"
                                f"{liste}\n\n"
                                + (f"{a_revoir} téléphone(s) ont encore un nom technique (marqués « à renommer ») : "
                                   f"donnez-leur un nom parlant, comme « Réception ».\n" if a_revoir else
                                   "Si un nom ne vous convient pas, vous pouvez le changer à tout moment.\n")
                                + f"{config.URL}/h/{hid}/telephones\n\n"
                                f"Vos appels apparaissent ensuite dans CallPlot au fil de l'eau.",
                                bouton="Vérifier les noms des téléphones")
    raise Redirection(f"/h/{hid}/integration?etape=5&cx={cx['id']}" + ("&change=1" if changement else ""))


# ----------------------------------------------------------------- membres
@app.get("/h/{hid}/membres", response_class=HTMLResponse)
def membres(request: Request, hid: str, envoye: int = 0, info: str = "", erreur: str = ""):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    with db.proprio() as c:
        personnes = c.execute("select u.id, u.nom, u.email, m.roles::text[] roles from membres_hotel m "
                              "join utilisateurs u on u.id = m.user_id where m.hotel_id = %s order by u.nom, u.email",
                              (hid,)).fetchall()
        entreprises = c.execute(
            "select p.id, p.nom, a.roles::text[] roles, a.statut, a.retire_le, exists(select 1 from postes po "
            "join pbx_connexions cx on cx.id = po.connexion_id where po.hotel_id = a.hotel_id and po.valable_au is null "
            "and cx.prestataire_id = p.id) mutualise from acces_prestataire a "
            "join prestataires p on p.id = a.prestataire_id where a.hotel_id = %s order by a.statut = 'retire', p.nom",
            (hid,)).fetchall()
        attente = c.execute("select email, cible, roles::text[] roles, expire_le from invitations where hotel_id = %s "
                            "and accepte_le is null and refuse_le is null and annule_le is null and inutile_le is null "
                            "and expire_le > now() and sens = 'hotel_invite'", (hid,)).fetchall()
    return page(request, "membres.html", moi=moi, **ctx, personnes=personnes, entreprises=entreprises,
                attente=attente, envoye=envoye, info=info, erreur=erreur, menu="membres", ROLES=ROLES)


@app.post("/h/{hid}/membres/{uid}")
async def roles_membre(request: Request, hid: str, uid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    form = await formulaire(request)
    roles = [r for r in ROLES if form.get(r)]
    with db.proprio() as c:
        if str(uid) == str(moi["id"]) and "administration" not in roles:
            raise HTTPException(400, "Vous ne pouvez pas retirer votre propre rôle Administration.")
        if roles:
            c.execute("update membres_hotel set roles = %s where hotel_id = %s and user_id = %s", (roles, hid, uid))
        else:
            c.execute("delete from membres_hotel where hotel_id = %s and user_id = %s", (hid, uid))
    raise Redirection(f"/h/{hid}/membres")


@app.post("/h/{hid}/acces/{pid}")
async def roles_entreprise(request: Request, hid: str, pid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    form = await formulaire(request)
    roles = [r for r in ROLES if form.get(r) and r != "administration"]
    with db.proprio() as c:
        if roles:
            c.execute("update acces_prestataire set roles = %s, statut = 'actif', accorde_par = %s, "
                      "accorde_le = now() where hotel_id = %s and prestataire_id = %s", (roles, moi["id"], hid, pid))
        elif c.execute("select 1 from acces_prestataire where hotel_id = %s and prestataire_id = %s and statut <> 'retire'",
                       (hid, pid)).fetchone():
            fin_acces_prestataire(c, hid, pid, moi, par_client=True)
    raise Redirection(f"/h/{hid}/membres")


@app.post("/h/{hid}/acces/{pid}/retirer")
def retirer_prestataire(request: Request, hid: str, pid: str, confirmer: str = Form("")):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    if not confirmer:
        raise Redirection(f"/h/{hid}/membres?erreur=" + quote("Cochez la case de confirmation pour retirer ce prestataire."))
    with db.proprio() as c:
        if not c.execute("select 1 from acces_prestataire where hotel_id = %s and prestataire_id = %s and statut <> 'retire'",
                         (hid, pid)).fetchone():
            raise HTTPException(404, "Prestataire introuvable.")
        fin_acces_prestataire(c, hid, pid, moi, par_client=True)
        nom = c.execute("select nom from prestataires where id = %s", (pid,)).fetchone()["nom"]
    raise Redirection(f"/h/{hid}/membres?info=" + quote(f"{nom} n'a plus accès à votre organisation. "
                                                        "Vos appels et vos réglages restent intacts."))


@app.post("/h/{hid}/inviter-personne")
async def inviter_personne(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    form = await formulaire(request)
    email = str(form.get("email") or "").strip().lower()
    roles = [r for r in ROLES if form.get(r)]
    if not EMAIL_RE.match(email) or not roles:
        raise HTTPException(400, "Indiquez un e-mail valide et au moins un rôle.")
    h = hotel(hid)
    with db.proprio() as c:
        lien_ = creer_invitation(c, sens="hotel_invite", cible="personne", hotel_id=hid, email=email, roles=roles,
                                 invite_par=moi["id"])
        notif.pour_email(c, email, f"Invitation à rejoindre {h['nom']}",
                         f"Rôles proposés : {', '.join(NOMS_ROLES[r] for r in roles)}.", "/espaces")
    emails.envoyer(email, f"Invitation à rejoindre {h['nom']} sur CallPlot",
                   f"Bonjour,\n\n{moi['nom'] or moi['email']} vous invite sur l'espace de {h['nom']} dans CallPlot "
                   f"(rôles : {', '.join(NOMS_ROLES[r] for r in roles)}).\n\nAccepter (valable 7 jours) :\n{lien_}\n",
                   bouton="Voir l'invitation")
    raise Redirection(f"/h/{hid}/membres?envoye=1")


# ----------------------------------------------------------------- prestataire
def espace_prestataire(request, pid):
    """L'entreprise prestataire et son menu latéral (la personne doit en être membre)."""
    moi = connecte(request)
    if not db.membre_prestataire(moi["id"], pid):
        raise HTTPException(403, "Vous n'êtes pas membre de cette entreprise.")
    with db.proprio() as c:
        p = c.execute("select * from prestataires where id = %s", (pid,)).fetchone()
        p["a_traiter"] = c.execute(
            "select count(*) n from invitations i where i.cible = 'prestataire' and i.sens = 'hotel_invite' "
            "and lower(i.email) = %s and i.accepte_le is null and i.refuse_le is null and i.annule_le is null "
            "and i.inutile_le is null and i.expire_le > now()", (moi["email"].lower(),)).fetchone()["n"]
    return moi, p


def cadre_prestataire(moi) -> dict:
    """Pour les pages générales (profil, notifications, support) d'un compte prestataire sans organisation cliente."""
    if espaces_client(moi["id"]):
        return {}
    with db.web(moi["id"]) as c:
        p = c.execute("select * from prestataires order by cree_le limit 1").fetchone()
    if p:
        with db.proprio() as c:
            p["a_traiter"] = c.execute(
                "select count(*) n from invitations i where i.cible = 'prestataire' and i.sens = 'hotel_invite' "
                "and lower(i.email) = %s and i.accepte_le is null and i.refuse_le is null and i.annule_le is null "
                "and i.inutile_le is null and i.expire_le > now()", (moi["email"].lower(),)).fetchone()["n"]
    return {"p": p} if p else {}


SQL_CONNECTE = ("(select min(cx.connecte_le) from pbx_connexions cx where cx.archive_le is null and (cx.hotel_id = {h} "
                "or cx.id in (select connexion_id from postes where hotel_id = {h} and valable_au is null "
                "union select connexion_id from numeros where hotel_id = {h})))")


def invitations_devenues_inutiles(c, hid, moi):
    """Le client a connecté son standard lui-même : ses invitations de prestataire encore ouvertes deviennent
    inutiles, et le prestataire invité est prévenu. Son lien reste valable s'il veut aider sur les noms."""
    if not c.execute("select 1 from membres_hotel where hotel_id = %s and user_id = %s", (hid, moi["id"])).fetchone():
        return      # connecté par un prestataire : rien n'est devenu inutile
    h = c.execute("select nom from hotels where id = %s", (hid,)).fetchone()
    for i in c.execute("update invitations set inutile_le = now() where hotel_id = %s and cible = 'prestataire' "
                       "and sens = 'hotel_invite' and accepte_le is null and refuse_le is null and annule_le is null "
                       "and inutile_le is null and expire_le > now() returning email", (hid,)).fetchall():
        notif.pour_email(c, i["email"], f"Plus besoin d'intervenir pour {h['nom']}",
                         f"{h['nom']} a connecté son standard lui-même. Vous pouvez encore accepter l'accès pour aider "
                         f"à nommer les téléphones, ou ignorer l'invitation.", "/espaces")


def statut_invitation(i) -> tuple[str, str]:
    """(libellé, classe du badge) d'une invitation."""
    if i.get("accepte_le"):
        return "Acceptée", "ok"
    if i.get("refuse_le"):
        return "Refusée", "ko"
    if i.get("annule_le"):
        return "Annulée", "neutre"
    if i.get("inutile_le") or (i.get("cible") == "prestataire" and i.get("connecte_le")):
        return "Devenue inutile", "neutre"
    if i["expire_le"] < datetime.now(timezone.utc):
        return "Expirée", "att"
    return "En attente", "info"


def fin_acces_prestataire(c, hid, pid, moi, par_client: bool) -> int:
    """Met fin à l'accès d'une entreprise prestataire à une organisation. Rien n'est supprimé chez le client.
    Retiré par le client : son standard continue d'être lu, même s'il passe par un standard mutualisé du
    prestataire (le client garde ses statistiques). Retiré par le prestataire : s'il servait ce client par son
    standard mutualisé, les téléphones et numéros du client y sont détachés (l'historique reste) et CallPlot
    ne récupère plus ses appels par ce standard. Renvoie le nombre de téléphones et numéros détachés."""
    c.execute("update acces_prestataire set statut = 'retire', retire_le = now(), retire_par = %s "
              "where hotel_id = %s and prestataire_id = %s", (moi["id"], hid, pid))
    mut = [r["id"] for r in c.execute("select id from pbx_connexions where prestataire_id = %s", (pid,))]
    n = 0
    if mut and not par_client:
        n = c.execute("update postes set valable_au = current_date where hotel_id = %s and connexion_id = any(%s) "
                      "and valable_au is null", (hid, mut)).rowcount
        n += c.execute("delete from numeros where hotel_id = %s and connexion_id = any(%s)", (hid, mut)).rowcount
    h = c.execute("select nom from hotels where id = %s", (hid,)).fetchone()
    pr = c.execute("select nom from prestataires where id = %s", (pid,)).fetchone()
    qui = moi["nom"] or moi["email"]
    suite = " Les appels ne sont plus récupérés par son standard mutualisé." if n else ""
    if par_client:
        titre_p, texte_p = f"{h['nom']} a mis fin à votre accès", f"Retiré par {qui}.{suite}"
        notif.pour_organisation(c, hid, f"{pr['nom']} n'a plus accès à {h['nom']}", f"Retiré par {qui}.{suite}",
                                f"/h/{hid}/membres", roles=("administration",), sauf=moi["id"])
    else:
        titre_p, texte_p = f"{h['nom']} retiré de vos clients", f"Par {qui}.{suite}"
        notif.pour_organisation(c, hid, f"{pr['nom']} a mis fin à son accès à {h['nom']}",
                                f"Vos données et vos appels restent intacts.{suite}" + (
                                    " Reconnectez votre standard dans Intégrations." if n else ""),
                                f"/h/{hid}/membres", roles=("administration",))
    for m in c.execute("select user_id from membres_prestataire where prestataire_id = %s", (pid,)).fetchall():
        if m["user_id"] != moi["id"]:
            notif.creer(c, m["user_id"], titre_p, texte_p, f"/p/{pid}")
    return n


@app.get("/p/{pid}", response_class=HTMLResponse)
def prestataire(request: Request, pid: str, envoye: int = 0, erreur: str = "", info: str = ""):
    moi, p = espace_prestataire(request, pid)
    with db.proprio() as c:
        hotels = c.execute(
            "select h.id, h.nom, a.statut, a.roles::text[] roles, " + SQL_CONNECTE.format(h="h.id") + " connecte_le, "
            "(select cx.prestataire_id = %s from pbx_connexions cx where cx.archive_le is null and cx.id in "
            " (select connexion_id from postes where hotel_id = h.id and valable_au is null "
            "  union select connexion_id from numeros where hotel_id = h.id) limit 1) mutualise_ici, "
            "(select co.fin from collectes co where co.connexion_id in (select cx.id from pbx_connexions cx where "
            " cx.hotel_id = h.id or cx.id in (select connexion_id from postes where hotel_id = h.id and valable_au is null)) "
            " and co.erreur is null order by co.id desc limit 1) derniere_synchro, "
            "(select co.erreur from collectes co where co.connexion_id in (select cx.id from pbx_connexions cx where "
            " cx.hotel_id = h.id or cx.id in (select connexion_id from postes where hotel_id = h.id and valable_au is null)) "
            " order by co.id desc limit 1) derniere_erreur, "
            "(select count(*) from postes where hotel_id = h.id and valable_au is null) nb_tels, "
            "(select count(*) from services s where s.hotel_id = h.id) nb_services "
            "from acces_prestataire a join hotels h on h.id = a.hotel_id where a.prestataire_id = %s "
            "and a.statut <> 'retire' order by h.nom", (pid, pid)).fetchall()
        for h in hotels:
            if h["statut"] == "en_attente":
                h["etat"] = ("En attente de l'accord du client", "neutre")
            elif h["statut"] == "refuse":
                h["etat"] = ("Refusé par le client", "ko")
            elif not h["connecte_le"]:
                h["etat"] = ("À connecter", "att")
            elif h["derniere_erreur"]:
                h["etat"] = ("Connexion en échec", "ko")
            elif h["nb_tels"] and not h["nb_services"]:
                h["etat"] = ("Connecté · noms à vérifier", "att")
            else:
                h["etat"] = ("Connecté", "ok")
            h["enreg"] = audio.etat_enregistrements(c, h["id"]) if h["statut"] == "actif" and h["connecte_le"] else None
    return page(request, "prestataire.html", moi=moi, p=p, hotels=hotels, envoye=envoye, erreur=erreur, info=info,
                NOMS_ROLES=NOMS_ROLES, menu="clients")


@app.post("/p/{pid}/clients/{hid}/retirer")
def retirer_client(request: Request, pid: str, hid: str, confirmer: str = Form("")):
    moi, p = espace_prestataire(request, pid)
    if not confirmer:
        raise Redirection(f"/p/{pid}?erreur=" + quote("Cochez la case de confirmation pour retirer ce client."))
    with db.proprio() as c:
        a = c.execute("select 1 from acces_prestataire where hotel_id = %s and prestataire_id = %s and statut <> 'retire'",
                      (hid, pid)).fetchone()
        if not a:
            raise HTTPException(404, "Client introuvable.")
        n = fin_acces_prestataire(c, hid, pid, moi, par_client=False)
        nom = c.execute("select nom from hotels where id = %s", (hid,)).fetchone()["nom"]
    raise Redirection(f"/p/{pid}?info=" + quote(
        f"{nom} retiré de vos clients. Ses données restent intactes chez lui."
        + (" CallPlot ne récupère plus ses appels par votre standard mutualisé." if n else "")))


@app.get("/p/{pid}/invitations", response_class=HTMLResponse)
def invitations_prestataire(request: Request, pid: str, info: str = "", erreur: str = "", envoye: int = 0):
    moi, p = espace_prestataire(request, pid)
    with db.proprio() as c:
        recues = c.execute(
            "select i.*, i.roles::text[] roles, h.nom hotel, u.nom invite_par_nom, " + SQL_CONNECTE.format(h="i.hotel_id")
            + " connecte_le from invitations i join hotels h on h.id = i.hotel_id join utilisateurs u on u.id = i.invite_par "
            "where i.cible = 'prestataire' and i.sens = 'hotel_invite' and lower(i.email) = %s "
            "order by i.expire_le desc limit 100", (moi["email"].lower(),)).fetchall()
        envoyees = c.execute(
            "select i.*, i.roles::text[] roles, h.nom hotel, u.nom invite_par_nom from invitations i "
            "join hotels h on h.id = i.hotel_id join utilisateurs u on u.id = i.invite_par "
            "where i.sens = 'prestataire_propose' and i.prestataire_id = %s order by i.expire_le desc limit 100",
            (pid,)).fetchall()
    for i in recues + envoyees:
        i["statut"], i["classe"] = statut_invitation(i)
    return page(request, "prestataire_invitations.html", moi=moi, p=p, recues=recues, envoyees=envoyees, info=info,
                maintenant=datetime.now(timezone.utc),
                erreur=erreur, envoye=envoye, menu="invitations")


def _invitation_envoyee(c, pid, iid):
    i = c.execute("select i.*, i.roles::text[] roles, h.nom hotel from invitations i join hotels h on h.id = i.hotel_id "
                  "where i.id = %s and i.prestataire_id = %s and i.sens = 'prestataire_propose'", (iid, pid)).fetchone()
    if not i:
        raise HTTPException(404, "Invitation introuvable.")
    if i["accepte_le"] or i["refuse_le"]:
        raise Redirection(f"/p/{pid}/invitations?erreur=" + quote("Cette invitation a déjà eu une réponse."))
    return i


@app.post("/p/{pid}/invitations/{iid}/relancer")
def relancer_invitation(request: Request, pid: str, iid: str):
    moi, p = espace_prestataire(request, pid)
    jeton, empreinte = securite.nouveau_jeton()
    with db.proprio() as c:
        i = _invitation_envoyee(c, pid, iid)
        c.execute("update invitations set jeton_hash = %s, expire_le = now() + interval '7 days', annule_le = null "
                  "where id = %s", (empreinte, iid))
        if i["prestataire_id"]:
            c.execute("update acces_prestataire set statut = 'en_attente' where hotel_id = %s and prestataire_id = %s "
                      "and statut = 'retire'", (i["hotel_id"], pid))
    lien_ = f"{config.URL}/invitation/{jeton}"
    emails.envoyer(i["email"], f"Rappel : {p['nom']} vous propose CallPlot pour {i['hotel']}",
                   f"Bonjour,\n\n{p['nom']}, votre prestataire téléphonique, vous a proposé CallPlot pour {i['hotel']}. "
                   f"Rien n'est connecté ni importé tant que vous n'avez pas accepté.\n\nVoir la demande (valable 7 jours) :"
                   f"\n{lien_}\n", bouton="Voir la demande")
    raise Redirection(f"/p/{pid}/invitations?info=" + quote(f"Invitation relancée auprès de {i['email']}, valable 7 jours."))


@app.post("/p/{pid}/invitations/{iid}/annuler")
def annuler_invitation(request: Request, pid: str, iid: str):
    moi, p = espace_prestataire(request, pid)
    with db.proprio() as c:
        i = _invitation_envoyee(c, pid, iid)
        c.execute("update invitations set annule_le = now() where id = %s", (iid,))
        c.execute("update acces_prestataire set statut = 'retire', retire_le = now(), retire_par = %s "
                  "where hotel_id = %s and prestataire_id = %s and statut = 'en_attente'", (moi["id"], i["hotel_id"], pid))
    raise Redirection(f"/p/{pid}/invitations?info=" + quote(f"Invitation à {i['email']} annulée : le lien ne marche plus."))


@app.get("/p/{pid}/entreprise", response_class=HTMLResponse)
def entreprise_prestataire(request: Request, pid: str):
    moi, p = espace_prestataire(request, pid)
    with db.proprio() as c:
        membres = c.execute("select u.nom, u.email, m.admin from membres_prestataire m join utilisateurs u on u.id = m.user_id "
                            "where m.prestataire_id = %s order by u.nom", (pid,)).fetchall()
        connexions = c.execute(
            "select cx.id, cx.nom, cx.hote, cx.connecte_le, "
            "(select count(distinct hotel_id) from postes where connexion_id = cx.id and valable_au is null) hotels, "
            "(select count(*) from postes where connexion_id = cx.id and valable_au is null) postes, "
            "(select count(*) from numeros where connexion_id = cx.id) numeros, "
            "(select erreur from collectes where connexion_id = cx.id order by id desc limit 1) erreur "
            "from pbx_connexions cx where cx.prestataire_id = %s order by cx.nom", (pid,)).fetchall()
    return page(request, "prestataire_entreprise.html", moi=moi, p=p, membres=membres, connexions=connexions,
                menu="entreprise")


@app.post("/p/{pid}/proposer")
def proposer(request: Request, pid: str, nom_hotel: str = Form(...), email: str = Form(...),
             consultation: str = Form(""), type_activite: str = Form("autre")):
    moi = connecte(request)
    if not db.membre_prestataire(moi["id"], pid):
        raise HTTPException(403, "Vous n'êtes pas membre de cette entreprise.")
    email = email.strip().lower()
    if not EMAIL_RE.match(email) or not nom_hotel.strip():
        raise Redirection(f"/p/{pid}/invitations?erreur={quote('Indiquez le nom de l’organisation et un e-mail valide.')}")
    roles = ["integration", "consultation"] if consultation else ["integration"]
    with db.proprio() as c:
        p = c.execute("select nom from prestataires where id = %s", (pid,)).fetchone()
        hid = creer_organisation(c, nom_hotel.strip(), moi["id"], type_activite)
        c.execute("insert into acces_prestataire (hotel_id, prestataire_id, roles, statut) values (%s, %s, %s, 'en_attente')",
                  (hid, pid, roles))
        lien_ = creer_invitation(c, sens="prestataire_propose", cible="personne", hotel_id=hid, email=email,
                                 roles=list(ROLES), invite_par=moi["id"], prestataire_id=pid)
        notif.pour_email(c, email, f"{p['nom']} vous propose CallPlot pour {nom_hotel.strip()}",
                         "Rien n'est connecté tant que vous n'avez pas accepté.", "/espaces")
    acces = "connecter votre standard et consulter vos appels" if consultation else "connecter votre standard"
    emails.envoyer(email, f"{p['nom']} vous propose CallPlot pour {nom_hotel.strip()}",
                   f"Bonjour,\n\n{p['nom']}, votre prestataire téléphonique, vous propose CallPlot, l'analyse des appels "
                   f"de votre organisation. Il demande l'accès pour {acces}.\n\nRien n'est connecté ni importé tant que vous "
                   f"n'avez pas accepté. Voir la demande (valable 7 jours) :\n{lien_}\n",
                   bouton="Voir la demande")
    raise Redirection(f"/p/{pid}/invitations?envoye=1")


# ----------------------------------------------------------------- invitations
def invitation_par_jeton(jeton):
    with db.proprio() as c:
        return c.execute("select i.*, i.roles::text[] roles, h.nom hotel, p.nom prestataire, u.nom invite_par_nom from invitations i "
                         "join hotels h on h.id = i.hotel_id left join prestataires p on p.id = i.prestataire_id "
                         "join utilisateurs u on u.id = i.invite_par where i.jeton_hash = %s",
                         (securite.empreinte_jeton(jeton),)).fetchone()


def invitation_par_id(moi, iid):
    with db.proprio() as c:
        i = c.execute("select i.*, i.roles::text[] roles, h.nom hotel, p.nom prestataire, u.nom invite_par_nom from invitations i "
                      "join hotels h on h.id = i.hotel_id left join prestataires p on p.id = i.prestataire_id "
                      "join utilisateurs u on u.id = i.invite_par where i.id = %s", (iid,)).fetchone()
    if not i or i["email"].lower() != moi["email"].lower() or not moi["email_verifie_le"]:
        raise HTTPException(403, "Cette invitation ne vous est pas adressée, ou votre e-mail n'est pas encore confirmé.")
    return i


def verifier_invitation(request, i, moi):
    if not i:
        return message(request, "Invitation introuvable", "Ce lien d'invitation n'est pas valable.", "/", "Accueil", 404)
    if i["accepte_le"] or i["refuse_le"]:
        return message(request, "Invitation déjà traitée", "Cette invitation a déjà été acceptée ou refusée.", "/", "Accueil")
    if i.get("annule_le"):
        return message(request, "Invitation annulée", "Cette invitation a été annulée par la personne qui l'a envoyée.",
                       "/", "Accueil", 410)
    if i["expire_le"] < datetime.now(timezone.utc):
        return message(request, "Invitation expirée", "Demandez une nouvelle invitation.", "/", "Accueil", 400)
    if moi and i["email"].lower() != moi["email"].lower():
        return message(request, "Mauvais compte",
                       f"Cette invitation est adressée à {i['email']}. Déconnectez-vous et connectez-vous avec cette "
                       f"adresse.", None, None, 403)
    return None


@app.get("/invitation/{jeton}", response_class=HTMLResponse)
def invitation(request: Request, jeton: str):
    moi = utilisateur(request)
    i = invitation_par_jeton(jeton)
    refus = verifier_invitation(request, i, moi)
    if refus:
        return refus
    entreprises, deja = [], None
    if i["cible"] == "prestataire":
        with db.proprio() as c:      # le client a-t-il déjà connecté son standard lui-même ?
            deja = c.execute("select " + SQL_CONNECTE.format(h="%s") + " le", (i["hotel_id"],) * 3).fetchone()["le"]
    if moi and i["cible"] == "prestataire":
        with db.web(moi["id"]) as c:
            entreprises = c.execute("select id, nom from prestataires order by nom").fetchall()
    return page(request, "invitation.html", moi=moi, i=i, jeton=jeton, entreprises=entreprises, NOMS_ROLES=NOMS_ROLES,
                suite=f"/invitation/{jeton}", deja=deja)


@app.post("/invitation/{jeton}/fermer")
def fermer_invitation(request: Request, jeton: str):
    """« Déjà fait » : le prestataire n'a plus besoin de l'accès. L'invitation passe en « devenue inutile »."""
    i = invitation_par_jeton(jeton)
    refus = verifier_invitation(request, i, utilisateur(request))
    if refus:
        return refus
    with db.proprio() as c:
        c.execute("update invitations set inutile_le = coalesce(inutile_le, now()) where id = %s", (i["id"],))
    return message(request, "C'est noté", f"Rien à faire : {i['hotel']} a déjà connecté son standard. "
                   "L'invitation est fermée.", "/", "Accueil")


@app.post("/invitations/{iid}/accepter")
def accepter_par_id(request: Request, iid: str, prestataire_id: str = Form(""), nouvelle_entreprise: str = Form("")):
    moi = connecte(request)
    return accepter(request, moi, invitation_par_id(moi, iid), prestataire_id, nouvelle_entreprise)


@app.post("/invitation/{jeton}/accepter")
def accepter_par_jeton(request: Request, jeton: str, prestataire_id: str = Form(""),
                       nouvelle_entreprise: str = Form("")):
    moi = connecte(request, verifie=False)
    i = invitation_par_jeton(jeton)
    refus = verifier_invitation(request, i, moi)
    if refus:
        return refus
    with db.proprio() as c:     # le lien reçu par e-mail prouve l'adresse
        marquer_verifie(c, moi["id"])
    return accepter(request, moi, i, prestataire_id, nouvelle_entreprise)


def accepter(request, moi, i, prestataire_id, nouvelle_entreprise):
    refus = verifier_invitation(request, i, moi)
    if refus:
        return refus
    hid = i["hotel_id"]
    with db.proprio() as c:
        if i["cible"] == "prestataire":
            if nouvelle_entreprise.strip():
                pid = c.execute("insert into prestataires (nom, cree_par) values (%s, %s) returning id",
                                (nouvelle_entreprise.strip(), moi["id"])).fetchone()["id"]
                c.execute("insert into membres_prestataire values (%s, %s, true)", (pid, moi["id"]))
            else:
                pid = prestataire_id
                if not c.execute("select 1 from membres_prestataire where prestataire_id = %s and user_id = %s",
                                 (pid or None, moi["id"])).fetchone():
                    raise HTTPException(400, "Choisissez votre entreprise ou créez-la.")
            c.execute("insert into acces_prestataire (hotel_id, prestataire_id, roles, statut, accorde_par, accorde_le) "
                      "values (%s, %s, %s, 'actif', %s, now()) on conflict (hotel_id, prestataire_id) do update "
                      "set roles = (select array(select distinct unnest(acces_prestataire.roles::text[] || "
                      "excluded.roles::text[])))::role_hotel[], statut = 'actif', accorde_par = excluded.accorde_par, "
                      "accorde_le = now()", (hid, pid, i["roles"], i["invite_par"]))
            suite = f"/h/{hid}/integration"
        else:
            c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, %s) "
                      "on conflict (hotel_id, user_id) do update set roles = (select array(select distinct unnest("
                      "membres_hotel.roles::text[] || excluded.roles::text[])))::role_hotel[]",
                      (hid, moi["id"], i["roles"]))
            if i["sens"] == "prestataire_propose":    # la direction donne son accord au prestataire
                c.execute("update acces_prestataire set statut = 'actif', accorde_par = %s, accorde_le = now() "
                          "where hotel_id = %s and prestataire_id = %s", (moi["id"], hid, i["prestataire_id"]))
            suite = f"/h/{hid}"
        c.execute("update invitations set accepte_le = now(), accepte_par = %s where id = %s", (moi["id"], i["id"]))
    raise Redirection(suite)


@app.post("/invitation/{jeton}/refuser")
def refuser(request: Request, jeton: str):
    moi = connecte(request, verifie=False)
    i = invitation_par_jeton(jeton)
    refus = verifier_invitation(request, i, moi)
    if refus:
        return refus
    with db.proprio() as c:
        marquer_verifie(c, moi["id"])
        c.execute("update invitations set refuse_le = now() where id = %s", (i["id"],))
        if i["sens"] == "prestataire_propose":
            c.execute("update acces_prestataire set statut = 'refuse' where hotel_id = %s and prestataire_id = %s",
                      (i["hotel_id"], i["prestataire_id"]))
    return message(request, "Demande refusée", "Rien n'a été connecté ni importé.", "/", "Accueil")


@app.get("/sante")
def sante():
    with db.proprio() as c:
        c.execute("select 1")
    return {"ok": True}
