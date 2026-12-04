"""Julie AI — plateforme en ligne (tranche 1).

Comptes (mot de passe ou lien magique), espaces hôtel / prestataire, rôles par hôtel,
invitations, intégration Yeastar (PBX propre ou mutualisé), liste des appels et chiffres clés.
"""
import logging
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import audio
import collecte
import config
import db
import emails
import indicateurs
import securite
import stats
import yeastar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("julie")
ICI = Path(__file__).parent
ROLES = ("administration", "consultation", "integration")
NOMS_ROLES = {"administration": "Administration", "consultation": "Consultation", "integration": "Intégration"}
SERVICES_DEFAUT = ["Réception", "Réservations", "Spa", "Restaurant"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.ouvrir()
    arret = threading.Event()
    if config.COLLECTE_ACTIVE:
        threading.Thread(target=collecte.boucle, args=(arret,), daemon=True, name="collecte").start()
    yield
    arret.set()
    collecte.reveiller()
    db.fermer()


app = FastAPI(title="Julie AI", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")
tpl = Jinja2Templates(directory=ICI / "templates")
tpl.env.globals.update(NOMS_ROLES=NOMS_ROLES, duree=indicateurs.duree)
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


def connecte(request: Request):
    moi = utilisateur(request)
    if not moi:
        raise Redirection("/connexion?suite=" + quote(request.url.path))
    return moi


def page(request, gabarit, **ctx):
    ctx.setdefault("moi", utilisateur(request))
    return tpl.TemplateResponse(request, gabarit, ctx)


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
        raise HTTPException(403, f"Cette page demande le rôle {NOMS_ROLES[role]} sur cet hôtel.")


def hotel(hotel_id):
    with db.proprio() as c:
        h = c.execute("select * from hotels where id = %s", (hotel_id,)).fetchone()
    if not h:
        raise HTTPException(404, "Hôtel introuvable.")
    return h


def emails_admins(hotel_id) -> list[str]:
    with db.proprio() as c:
        return [r["email"] for r in c.execute(
            "select u.email from membres_hotel m join utilisateurs u on u.id = m.user_id "
            "where m.hotel_id = %s and 'administration' = any(m.roles::text[])", (hotel_id,))]


def creer_invitation(c, *, sens, cible, hotel_id, email, roles, invite_par, prestataire_id=None) -> str:
    jeton, empreinte = securite.nouveau_jeton()
    c.execute("insert into invitations (sens, cible, hotel_id, prestataire_id, email, roles, jeton_hash, invite_par) "
              "values (%s, %s, %s, %s, %s, %s, %s, %s)",
              (sens, cible, hotel_id, prestataire_id, email.lower(), roles, empreinte, invite_par))
    return f"{config.URL}/invitation/{jeton}"


def services_hotel(c, hotel_id) -> list[str]:
    noms = [r["nom"] for r in c.execute("select nom from services where hotel_id = %s order by id", (hotel_id,))]
    if not noms:
        for n in SERVICES_DEFAUT:
            c.execute("insert into services (hotel_id, nom) values (%s, %s) on conflict do nothing", (hotel_id, n))
        noms = list(SERVICES_DEFAUT)
    return noms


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


@app.post("/lien-magique")
def lien_magique(request: Request, email: str = Form(...), suite: str = Form("/")):
    email = email.strip().lower()
    ip = request.client.host if request.client else "?"
    if EMAIL_RE.match(email) and securite.limiteur_emails.autorise(f"{ip}|{email}"):
        with db.proprio() as c:
            u = c.execute("select id from utilisateurs where lower(email) = %s", (email,)).fetchone()
            if not u:
                u = c.execute("insert into utilisateurs (email) values (%s) returning id", (email,)).fetchone()
            jeton, empreinte = securite.nouveau_jeton()
            c.execute("insert into jetons_connexion (jeton_hash, utilisateur_id, usage, expire_le) "
                      "values (%s, %s, 'lien_magique', now() + interval '20 minutes')", (empreinte, u["id"]))
        emails.envoyer(email, "Votre lien de connexion à Julie",
                       f"Bonjour,\n\nCliquez sur ce lien pour vous connecter à Julie (valable 20 minutes) :\n"
                       f"{config.URL}/lien/{jeton}?suite={quote(suite)}\n\n"
                       f"Si vous n'avez rien demandé, ignorez cet e-mail.", bouton="Me connecter")
    return message(request, "Vérifiez votre boîte mail",
                   "Si l'adresse est valide, un lien de connexion vient d'être envoyé. Il est valable 20 minutes.")


@app.get("/lien/{jeton}")
def lien(request: Request, jeton: str, suite: str = "/"):
    with db.proprio() as c:
        j = c.execute("update jetons_connexion set utilise_le = now() where jeton_hash = %s and utilise_le is null "
                      "and usage <> 'reinitialisation' and expire_le > now() returning utilisateur_id",
                      (securite.empreinte_jeton(jeton),)).fetchone()
        if j:
            c.execute("update utilisateurs set email_verifie_le = coalesce(email_verifie_le, now()) where id = %s",
                      (j["utilisateur_id"],))
    if not j:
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
            emails.envoyer(email, "Réinitialisez votre mot de passe Julie",
                           f"Bonjour{' ' + u['nom'] if u['nom'] else ''},\n\nVous avez demandé à changer votre mot de "
                           f"passe Julie. Choisissez-en un nouveau avec ce lien (valable 1 heure) :\n"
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
    return page(request, "inscription.html", suite=suite, invite=invite)


@app.post("/inscription")
def inscription(request: Request, nom: str = Form(...), email: str = Form(...), mot_de_passe: str = Form(...),
                type_espace: str = Form("invite"), nom_espace: str = Form(""), suite: str = Form("/")):
    email, nom, nom_espace = email.strip().lower(), nom.strip(), nom_espace.strip()
    ctx = dict(suite=suite, invite=int(type_espace == "invite"), nom=nom, email=email, nom_espace=nom_espace)
    if not EMAIL_RE.match(email):
        return page(request, "inscription.html", erreur="Adresse e-mail invalide.", **ctx)
    if len(mot_de_passe) < 10:
        return page(request, "inscription.html", erreur="Le mot de passe doit faire au moins 10 caractères.", **ctx)
    if type_espace in ("hotel", "prestataire") and not nom_espace:
        return page(request, "inscription.html", erreur="Indiquez le nom de votre hôtel ou de votre entreprise.", **ctx)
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
        if type_espace == "hotel":
            hid = c.execute("insert into hotels (nom, cree_par) values (%s, %s) returning id", (nom_espace, uid)
                            ).fetchone()["id"]
            c.execute("insert into membres_hotel (hotel_id, user_id, roles) values (%s, %s, %s)",
                      (hid, uid, list(ROLES)))
            suite_finale = f"/h/{hid}"
        elif type_espace == "prestataire":
            pid = c.execute("insert into prestataires (nom, cree_par) values (%s, %s) returning id", (nom_espace, uid)
                            ).fetchone()["id"]
            c.execute("insert into membres_prestataire (prestataire_id, user_id, admin) values (%s, %s, true)",
                      (pid, uid))
            suite_finale = f"/p/{pid}"
        jeton, empreinte = securite.nouveau_jeton()
        c.execute("insert into jetons_connexion (jeton_hash, utilisateur_id, usage, expire_le) "
                  "values (%s, %s, 'verification', now() + interval '3 days')", (empreinte, uid))
    emails.envoyer(email, "Confirmez votre adresse e-mail Julie",
                   f"Bonjour {nom},\n\nConfirmez votre adresse en cliquant sur ce lien :\n{config.URL}/lien/{jeton}\n",
                   bouton="Confirmer mon adresse")
    return ouvrir_session(uid, suite_finale)


@app.post("/deconnexion")
def deconnexion():
    r = RedirectResponse("/connexion", status_code=303)
    r.delete_cookie(securite.COOKIE)
    return r


@app.get("/compte", response_class=HTMLResponse)
def compte(request: Request):
    return page(request, "compte.html", moi=connecte(request))


@app.post("/compte/mot-de-passe")
def changer_mdp(request: Request, mot_de_passe: str = Form(...)):
    moi = connecte(request)
    if len(mot_de_passe) < 10:
        return page(request, "compte.html", moi=moi, erreur="Au moins 10 caractères.")
    with db.proprio() as c:
        c.execute("update utilisateurs set mot_de_passe_hash = %s where id = %s",
                  (securite.hacher_mot_de_passe(mot_de_passe), moi["id"]))
    return page(request, "compte.html", moi=moi, info="Mot de passe enregistré.")


# ----------------------------------------------------------------- espaces
@app.get("/", response_class=HTMLResponse)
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
            "where lower(i.email) = %s and i.accepte_le is null and i.refuse_le is null and i.expire_le > now() "
            "order by i.expire_le", (moi["email"].lower(),)).fetchall()
    for h in hotels:
        h["roles"] = ", ".join(NOMS_ROLES[r] for r, k in (("administration", "adm"), ("consultation", "con"),
                                                           ("integration", "integ")) if h[k])
    return page(request, "espaces.html", moi=moi, hotels=hotels, prestataires=prestataires, invitations=invitations)


@app.post("/espaces/hotel")
def nouvel_hotel(request: Request, nom: str = Form(...)):
    moi = connecte(request)
    with db.proprio() as c:
        hid = c.execute("insert into hotels (nom, cree_par) values (%s, %s) returning id", (nom.strip(), moi["id"])
                        ).fetchone()["id"]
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


# ----------------------------------------------------------------- hôtel
def contexte_hotel(moi, hid):
    roles = db.roles(moi["id"], hid)
    if not roles:
        raise HTTPException(403, "Vous n'avez pas accès à cet hôtel.")
    return {"h": hotel(hid), "roles": roles, "roles_libelle": ", ".join(NOMS_ROLES[r] for r in ROLES if r in roles)}


def connexion_de_l_hotel(c, hid):
    return c.execute(
        "select cx.*, p.nom prestataire from pbx_connexions cx left join prestataires p on p.id = cx.prestataire_id "
        "where cx.hotel_id = %s or cx.id in (select connexion_id from postes where hotel_id = %s "
        "union select connexion_id from numeros where hotel_id = %s) order by cx.connecte_le desc nulls last limit 1",
        (hid, hid, hid)).fetchone()


ONGLETS = {"telephonie": "Téléphonie", "transferts": "Transferts et décroché",
           "conversationnel": "Conversationnel", "multilingue": "Multilingue"}


@app.get("/h/{hid}", response_class=HTMLResponse)
def tableau(request: Request, hid: str, onglet: str = "telephonie"):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    if "consultation" not in ctx["roles"]:
        raise Redirection(f"/h/{hid}/integration")
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
        derniere = c.execute("select fin, erreur from collectes where connexion_id = %s order by id desc limit 1",
                             (cx["id"],)).fetchone() if cx else None
        invitation = c.execute("select email, expire_le from invitations where hotel_id = %s and cible = 'prestataire' "
                               "and sens = 'hotel_invite' and accepte_le is null and expire_le > now() "
                               "order by expire_le desc limit 1", (hid,)).fetchone()
    onglet = onglet if onglet in ONGLETS else "telephonie"
    return page(request, "hotel.html", moi=moi, **ctx, cx=cx, derniere=derniere, invitation=invitation,
                appels=indicateurs.appels(moi["id"], hid) if onglet == "telephonie" else [],
                onglets=ONGLETS, onglet=onglet, periodes=stats.PERIODES, menu="tableau")


@app.get("/h/{hid}/stats.json")
def stats_json(request: Request, hid: str, periode: str = "7j", comparer: str = "precedente", type: str = "",
               service: str = "", poste: str = "", numero: str = "", du: str = "", au: str = ""):
    moi = connecte(request)
    if not db.role(moi["id"], hid, "consultation"):
        raise HTTPException(403, "Vous n'avez pas accès à ce tableau de bord.")
    for d in (du, au):
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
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


@app.get("/h/{hid}/reglages", response_class=HTMLResponse)
def reglages(request: Request, hid: str, enregistre: int = 0, erreur: str = ""):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    with db.proprio() as c:
        r = c.execute("select objectif_decroche, jour_debut, jour_fin, transcription, transcription_depuis "
                      "from hotels where id = %s", (hid,)).fetchone()
        services = c.execute("select id, nom, objectif_decroche from services where hotel_id = %s order by nom",
                             (hid,)).fetchall()
    return page(request, "reglages.html", moi=moi, **ctx, r=r, services=services, enregistre=enregistre,
                erreur=erreur, menu="reglages", ia_active=config.IA_ACTIVE, conso=audio.consommation(hid),
                prix_minute=config.IA_PRIX_MINUTE)


@app.post("/h/{hid}/reglages")
async def enregistrer_reglages(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    f = await request.form()

    def nombre(nom, lo, hi, vide=None):
        v = str(f.get(nom, "")).strip().rstrip("%").strip()
        if not v:
            return vide
        if not v.isdigit() or not lo <= int(v) <= hi:
            raise Redirection(f"/h/{hid}/reglages?erreur=" + quote("Valeur hors limites : vérifiez les champs."))
        return int(v)

    objectif = nombre("objectif_decroche", 1, 100, 90)
    debut, fin = nombre("jour_debut", 0, 23, 7), nombre("jour_fin", 1, 24, 22)
    if debut >= fin:
        raise Redirection(f"/h/{hid}/reglages?erreur=" + quote("L'heure de début de journée doit précéder l'heure de fin."))
    with db.proprio() as c:
        c.execute("update hotels set objectif_decroche = %s, jour_debut = %s, jour_fin = %s, "
                  "transcription_depuis = case when %s and not transcription then now() else transcription_depuis end, "
                  "transcription = %s where id = %s",
                  (objectif, debut, fin, f.get("transcription") == "1", f.get("transcription") == "1", hid))
        for s in c.execute("select id from services where hotel_id = %s", (hid,)).fetchall():
            c.execute("update services set objectif_decroche = %s where id = %s",
                      (nombre(f"service_{s['id']}", 1, 100), s["id"]))
        c.execute("delete from stats_cache where hotel_id = %s", (hid,))
    raise Redirection(f"/h/{hid}/reglages?enregistre=1")


@app.get("/h/{hid}/standard", response_class=HTMLResponse)
def standard(request: Request, hid: str, envoye: int = 0):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    if "administration" not in ctx["roles"]:
        raise Redirection(f"/h/{hid}/integration")
    with db.proprio() as c:
        cx = connexion_de_l_hotel(c, hid)
    return page(request, "standard.html", moi=moi, **ctx, cx=cx, envoye=envoye, menu="standard")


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
    emails.envoyer(email, f"{h['nom']} vous invite à connecter son standard téléphonique",
                   f"Bonjour,\n\n{moi['nom'] or moi['email']} ({h['nom']}) vous demande de connecter son PBX Yeastar "
                   f"à Julie. Vous aurez le rôle Intégration sur cet hôtel : vous configurez la connexion et les "
                   f"postes, sans accès aux appels ni aux comptes rendus.\n\nAccepter l'invitation (valable 7 jours) :\n"
                   f"{lien_}\n\nSi vous avez déjà un compte Julie, cet hôtel s'ajoutera à vos espaces.",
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
    return cx if ok else None


def prestataires_avec_acces(moi, hid):
    with db.proprio() as c:
        return c.execute(
            "select p.id, p.nom from acces_prestataire a join prestataires p on p.id = a.prestataire_id "
            "join membres_prestataire m on m.prestataire_id = p.id where a.hotel_id = %s and a.statut = 'actif' "
            "and m.user_id = %s and 'integration' = any(a.roles::text[])", (hid, moi["id"])).fetchall()


@app.get("/h/{hid}/integration", response_class=HTMLResponse)
def integration(request: Request, hid: str, etape: int = 1, cx: int | None = None, erreur: str = ""):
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
            donnees["controles"] = [{"nom": "Connexion à l'API", "ok": False, "detail": str(e), "aide": yeastar.aide(e.code)}]
    if etape == 4:
        donnees.update(liste_postes(hid, connexion_))
    return page(request, "integration.html", moi=moi, **ctx, etape=etape, cx=connexion_, prestas=prestas,
                mutualisees=mutualisees, erreur=erreur, menu="integration", seul_integ="consultation" not in ctx["roles"],
                **donnees)


@app.post("/h/{hid}/integration/autorisation")
def autorisation(request: Request, hid: str, mode: str = Form("propre"), hote: str = Form(""),
                 client_id: str = Form(""), secret: str = Form(""), connexion_id: str = Form(""),
                 prestataire_id: str = Form(""), nom: str = Form("")):
    moi = connecte(request)
    exiger(moi, hid, "integration")
    if mode == "existante":
        cx = connexion_utilisable(moi, hid, int(connexion_id or 0))
        if not cx:
            raise HTTPException(403, "Cette connexion PBX n'est pas utilisable pour cet hôtel.")
        raise Redirection(f"/h/{hid}/integration?etape=3&cx={cx['id']}")
    try:
        hote_n = yeastar.normaliser_hote(hote)
        essai = yeastar.Client(hote_n, client_id, secret)
        try:
            essai.jeton_valide()
        finally:
            essai.fermer()
    except yeastar.ErreurYeastar as e:
        raise Redirection(f"/h/{hid}/integration?etape=2&erreur={quote(str(e))}")
    with db.proprio() as c:
        if mode == "mutualise":
            if prestataire_id not in {str(p["id"]) for p in prestataires_avec_acces(moi, hid)}:
                raise HTTPException(403, "Choisissez une entreprise prestataire qui a accès à cet hôtel.")
            cx_id = c.execute("insert into pbx_connexions (prestataire_id, nom, hote, client_id, secret_chiffre) "
                              "values (%s, %s, %s, %s, %s) returning id",
                              (prestataire_id, nom.strip() or "PBX mutualisé", hote_n, client_id.strip(),
                               securite.chiffrer(secret))).fetchone()["id"]
        else:
            existe = c.execute("select id from pbx_connexions where hotel_id = %s", (hid,)).fetchone()
            if existe:
                cx_id = existe["id"]
                c.execute("update pbx_connexions set hote = %s, client_id = %s, secret_chiffre = %s where id = %s",
                          (hote_n, client_id.strip(), securite.chiffrer(secret), cx_id))
            else:
                cx_id = c.execute("insert into pbx_connexions (hotel_id, nom, hote, client_id, secret_chiffre) "
                                  "values (%s, 'PBX de l''hôtel', %s, %s, %s) returning id",
                                  (hid, hote_n, client_id.strip(), securite.chiffrer(secret))).fetchone()["id"]
    collecte.oublier(cx_id)
    raise Redirection(f"/h/{hid}/integration?etape=3&cx={cx_id}")


def liste_postes(hid, cx):
    c_ = collecte.client(cx)
    try:
        pbx_postes, pbx_numeros, erreur = c_.postes(), c_.numeros(), None
    except yeastar.ErreurYeastar as e:
        pbx_postes, pbx_numeros, erreur = [], [], str(e)
    mutualise = cx["hotel_id"] is None
    with db.proprio() as c:
        services = services_hotel(c, hid)
        attribues = {r["numero"]: r for r in c.execute(
            "select p.numero, p.hotel_id, s.nom service from postes p left join services s on s.id = p.service_id "
            "where p.connexion_id = %s and p.valable_au is null", (cx["id"],))}
        nums = {r["numero"]: r["hotel_id"] for r in c.execute(
            "select numero, hotel_id from numeros where connexion_id = %s", (cx["id"],))}
    postes = []
    for p in pbx_postes:
        a = attribues.get(p["numero"])
        autre = a is not None and str(a["hotel_id"]) != str(hid)
        postes.append({**p, "pris": autre, "coche": (a is not None and not autre) or (not mutualise),
                       "service": (a or {}).get("service") if not autre else None})
    numeros = []
    for n in sorted(set(pbx_numeros) | set(nums)):
        autre = n in nums and str(nums[n]) != str(hid)
        numeros.append({"numero": n, "pris": autre, "coche": (n in nums and not autre) or (not mutualise)})
    return {"postes": postes, "numeros": numeros, "services": services, "mutualise": mutualise, "erreur_pbx": erreur}


@app.post("/h/{hid}/integration/postes")
async def enregistrer_postes(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "integration")
    form = await request.form()
    cx = connexion_utilisable(moi, hid, int(form.get("cx") or 0))
    if not cx:
        raise HTTPException(403, "Connexion PBX inconnue.")
    mutualise = cx["hotel_id"] is None
    postes = [k[6:] for k in form if k.startswith("poste_")]
    numeros = [k[7:] for k in form if k.startswith("numero_")]
    numeros += [n.strip() for n in str(form.get("numeros_manuels") or "").replace(";", ",").split(",") if n.strip()]
    with db.proprio() as c:
        services_hotel(c, hid)
        sid = {r["nom"]: r["id"] for r in c.execute("select id, nom from services where hotel_id = %s", (hid,))}
        for k in [k for k in form if k.startswith("nouveau_service")]:
            n = str(form[k]).strip()
            if n and n not in sid:
                sid[n] = c.execute("insert into services (hotel_id, nom) values (%s, %s) returning id", (hid, n)
                                   ).fetchone()["id"]
        if mutualise:     # on retire ce qui n'est plus coché pour cet hôtel
            c.execute("delete from postes where connexion_id = %s and hotel_id = %s and not (numero = any(%s))",
                      (cx["id"], hid, postes))
            c.execute("delete from numeros where connexion_id = %s and hotel_id = %s and not (numero = any(%s))",
                      (cx["id"], hid, numeros))
        for num in postes:
            service = sid.get(str(form.get(f"service_{num}") or ""))
            c.execute("insert into postes (connexion_id, hotel_id, numero, nom_yeastar, service_id, detecte_le) "
                      "values (%s, %s, %s, %s, %s, now()) on conflict (connexion_id, numero, valable_du) do update "
                      "set service_id = excluded.service_id, nom_yeastar = excluded.nom_yeastar "
                      "where postes.hotel_id = excluded.hotel_id",
                      (cx["id"], hid, num, form.get(f"nom_{num}") or None, service))
        for num in numeros:
            c.execute("insert into numeros (connexion_id, hotel_id, numero) values (%s, %s, %s) on conflict do nothing",
                      (cx["id"], hid, num))
        premiere = cx["connecte_le"] is None
        c.execute("update pbx_connexions set connecte_le = coalesce(connecte_le, now()) where id = %s", (cx["id"],))
        # Les étapes déjà importées suivent la nouvelle correspondance poste → service.
        c.execute("update etapes e set poste_id = p.id, service_id = p.service_id from postes p, appels a "
                  "where a.id = e.appel_id and a.hotel_id = %s and p.connexion_id = a.connexion_id "
                  "and p.hotel_id = a.hotel_id and p.numero = e.vers_numero and p.valable_au is null", (hid,))
    collecte.reveiller()
    h = hotel(hid)
    if "consultation" not in db.roles(moi["id"], hid) or premiere:
        for adresse in emails_admins(hid):
            if adresse != moi["email"]:
                emails.envoyer(adresse, f"Le standard de {h['nom']} est connecté à Julie",
                               f"Bonjour,\n\n{moi['nom'] or moi['email']} a terminé la connexion de votre standard. "
                               f"Vos appels apparaissent dans Julie au fil de l'eau :\n{config.URL}/h/{hid}\n",
                               bouton="Voir les appels")
    return message(request, f"Standard connecté · {h['nom']}",
                   f"{len(postes)} poste(s) et {len(numeros)} numéro(s) attribués. Les appels arrivent dans "
                   f"quelques minutes. La direction de l'hôtel a été prévenue.", f"/h/{hid}" if
                   "consultation" in db.roles(moi["id"], hid) else "/", "Continuer")


# ----------------------------------------------------------------- membres
@app.get("/h/{hid}/membres", response_class=HTMLResponse)
def membres(request: Request, hid: str, envoye: int = 0):
    moi = connecte(request)
    ctx = contexte_hotel(moi, hid)
    exiger(moi, hid, "administration")
    with db.proprio() as c:
        personnes = c.execute("select u.id, u.nom, u.email, m.roles::text[] roles from membres_hotel m "
                              "join utilisateurs u on u.id = m.user_id where m.hotel_id = %s order by u.nom, u.email",
                              (hid,)).fetchall()
        entreprises = c.execute("select p.id, p.nom, a.roles::text[] roles, a.statut from acces_prestataire a "
                                "join prestataires p on p.id = a.prestataire_id where a.hotel_id = %s order by p.nom",
                                (hid,)).fetchall()
        attente = c.execute("select email, cible, roles::text[] roles, expire_le from invitations where hotel_id = %s "
                            "and accepte_le is null and refuse_le is null and expire_le > now() and sens = 'hotel_invite'",
                            (hid,)).fetchall()
    return page(request, "membres.html", moi=moi, **ctx, personnes=personnes, entreprises=entreprises,
                attente=attente, envoye=envoye, menu="membres", ROLES=ROLES)


@app.post("/h/{hid}/membres/{uid}")
async def roles_membre(request: Request, hid: str, uid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    form = await request.form()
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
    form = await request.form()
    roles = [r for r in ROLES if form.get(r) and r != "administration"]
    with db.proprio() as c:
        if roles:
            c.execute("update acces_prestataire set roles = %s, statut = 'actif', accorde_par = %s, "
                      "accorde_le = now() where hotel_id = %s and prestataire_id = %s", (roles, moi["id"], hid, pid))
        else:
            c.execute("update acces_prestataire set statut = 'retire' where hotel_id = %s and prestataire_id = %s",
                      (hid, pid))
    raise Redirection(f"/h/{hid}/membres")


@app.post("/h/{hid}/inviter-personne")
async def inviter_personne(request: Request, hid: str):
    moi = connecte(request)
    exiger(moi, hid, "administration")
    form = await request.form()
    email = str(form.get("email") or "").strip().lower()
    roles = [r for r in ROLES if form.get(r)]
    if not EMAIL_RE.match(email) or not roles:
        raise HTTPException(400, "Indiquez un e-mail valide et au moins un rôle.")
    h = hotel(hid)
    with db.proprio() as c:
        lien_ = creer_invitation(c, sens="hotel_invite", cible="personne", hotel_id=hid, email=email, roles=roles,
                                 invite_par=moi["id"])
    emails.envoyer(email, f"Invitation à rejoindre {h['nom']} sur Julie",
                   f"Bonjour,\n\n{moi['nom'] or moi['email']} vous invite sur l'espace de {h['nom']} dans Julie "
                   f"(rôles : {', '.join(NOMS_ROLES[r] for r in roles)}).\n\nAccepter (valable 7 jours) :\n{lien_}\n",
                   bouton="Voir l'invitation")
    raise Redirection(f"/h/{hid}/membres?envoye=1")


# ----------------------------------------------------------------- prestataire
@app.get("/p/{pid}", response_class=HTMLResponse)
def prestataire(request: Request, pid: str, envoye: int = 0, erreur: str = ""):
    moi = connecte(request)
    if not db.membre_prestataire(moi["id"], pid):
        raise HTTPException(403, "Vous n'êtes pas membre de cette entreprise.")
    with db.proprio() as c:
        p = c.execute("select * from prestataires where id = %s", (pid,)).fetchone()
        hotels = c.execute(
            "select h.id, h.nom, a.statut, a.roles::text[] roles, "
            "(select max(cx.connecte_le) from pbx_connexions cx where cx.hotel_id = h.id or cx.id in "
            " (select connexion_id from postes where hotel_id = h.id)) connecte_le, "
            "(select cx.prestataire_id is not null from pbx_connexions cx where cx.hotel_id = h.id or cx.id in "
            " (select connexion_id from postes where hotel_id = h.id) limit 1) mutualise "
            "from acces_prestataire a join hotels h on h.id = a.hotel_id where a.prestataire_id = %s "
            "and a.statut <> 'retire' order by h.nom", (pid,)).fetchall()
        invitations = c.execute(
            "select i.id, h.nom hotel, i.roles::text[] roles, i.expire_le, u.nom invite_par from invitations i "
            "join hotels h on h.id = i.hotel_id join utilisateurs u on u.id = i.invite_par "
            "where i.cible = 'prestataire' and i.sens = 'hotel_invite' and lower(i.email) = %s "
            "and i.accepte_le is null and i.expire_le > now()", (moi["email"].lower(),)).fetchall()
        connexions = c.execute(
            "select cx.id, cx.nom, cx.hote, cx.connecte_le, "
            "(select count(distinct hotel_id) from postes where connexion_id = cx.id) hotels, "
            "(select count(*) from postes where connexion_id = cx.id) postes, "
            "(select count(*) from numeros where connexion_id = cx.id) numeros, "
            "(select erreur from collectes where connexion_id = cx.id order by id desc limit 1) erreur "
            "from pbx_connexions cx where cx.prestataire_id = %s order by cx.nom", (pid,)).fetchall()
    return page(request, "prestataire.html", moi=moi, p=p, hotels=hotels, invitations=invitations,
                connexions=connexions, envoye=envoye, erreur=erreur, NOMS_ROLES=NOMS_ROLES)


@app.post("/p/{pid}/proposer")
def proposer(request: Request, pid: str, nom_hotel: str = Form(...), email: str = Form(...),
             consultation: str = Form("")):
    moi = connecte(request)
    if not db.membre_prestataire(moi["id"], pid):
        raise HTTPException(403, "Vous n'êtes pas membre de cette entreprise.")
    email = email.strip().lower()
    if not EMAIL_RE.match(email) or not nom_hotel.strip():
        raise Redirection(f"/p/{pid}?erreur={quote('Indiquez le nom de l’hôtel et un e-mail valide.')}")
    roles = ["integration", "consultation"] if consultation else ["integration"]
    with db.proprio() as c:
        p = c.execute("select nom from prestataires where id = %s", (pid,)).fetchone()
        hid = c.execute("insert into hotels (nom, cree_par) values (%s, %s) returning id",
                        (nom_hotel.strip(), moi["id"])).fetchone()["id"]
        c.execute("insert into acces_prestataire (hotel_id, prestataire_id, roles, statut) values (%s, %s, %s, 'en_attente')",
                  (hid, pid, roles))
        lien_ = creer_invitation(c, sens="prestataire_propose", cible="personne", hotel_id=hid, email=email,
                                 roles=list(ROLES), invite_par=moi["id"], prestataire_id=pid)
    acces = "connecter votre standard et consulter vos appels" if consultation else "connecter votre standard"
    emails.envoyer(email, f"{p['nom']} vous propose Julie pour {nom_hotel.strip()}",
                   f"Bonjour,\n\n{p['nom']}, votre prestataire téléphonique, vous propose Julie, l'analyse des appels "
                   f"de votre hôtel. Il demande l'accès pour {acces}.\n\nRien n'est connecté ni importé tant que vous "
                   f"n'avez pas accepté. Voir la demande (valable 7 jours) :\n{lien_}\n",
                   bouton="Voir la demande")
    raise Redirection(f"/p/{pid}?envoye=1")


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
    entreprises = []
    if moi and i["cible"] == "prestataire":
        with db.web(moi["id"]) as c:
            entreprises = c.execute("select id, nom from prestataires order by nom").fetchall()
    return page(request, "invitation.html", moi=moi, i=i, jeton=jeton, entreprises=entreprises, NOMS_ROLES=NOMS_ROLES,
                suite=f"/invitation/{jeton}")


@app.post("/invitations/{iid}/accepter")
def accepter_par_id(request: Request, iid: str, prestataire_id: str = Form(""), nouvelle_entreprise: str = Form("")):
    moi = connecte(request)
    return accepter(request, moi, invitation_par_id(moi, iid), prestataire_id, nouvelle_entreprise)


@app.post("/invitation/{jeton}/accepter")
def accepter_par_jeton(request: Request, jeton: str, prestataire_id: str = Form(""),
                       nouvelle_entreprise: str = Form("")):
    moi = connecte(request)
    i = invitation_par_jeton(jeton)
    refus = verifier_invitation(request, i, moi)
    if refus:
        return refus
    with db.proprio() as c:     # le lien reçu par e-mail prouve l'adresse
        c.execute("update utilisateurs set email_verifie_le = coalesce(email_verifie_le, now()) where id = %s", (moi["id"],))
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
    moi = connecte(request)
    i = invitation_par_jeton(jeton)
    refus = verifier_invitation(request, i, moi)
    if refus:
        return refus
    with db.proprio() as c:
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
