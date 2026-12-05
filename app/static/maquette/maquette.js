/* Julie AI : maquette visuelle de l'espace client.
   Toutes les données et opérations sont simulées dans le navigateur (rien n'est envoyé ni enregistré).
   Navigation par l'ancre de l'adresse (#vue-ensemble, #journal, …). */
{
"use strict";

// ------------------------------------------------------------------ outils
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const nb = v => v == null ? "Indisponible" : Math.round(v).toLocaleString("fr-FR");
const pct = (v, d = 0) => v == null || !isFinite(v) ? "Indisponible" : (v * 100).toLocaleString("fr-FR", {maximumFractionDigits: d, minimumFractionDigits: d}) + " %";
const euros = v => v.toLocaleString("fr-FR", {minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2}) + " €";
function duree(s) {
  if (s == null) return "Indisponible";
  s = Math.round(s);
  if (s < 60) return s + " s";
  const m = Math.floor(s / 60), r = s % 60;
  if (m < 60) return m + " min" + (r ? " " + String(r).padStart(2, "0") : "");
  return Math.floor(m / 60) + " h " + String(m % 60).padStart(2, "0");
}
const heures = h => { const H = Math.floor(h), M = Math.round((h - H) * 60); return H + " h" + (M ? " " + String(M).padStart(2, "0") : ""); };
const MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
const JOURS = ["dim.", "lun.", "mar.", "mer.", "jeu.", "ven.", "sam."];
const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const parse = s => { const [y, m, j] = s.split("-").map(Number); return new Date(y, m - 1, j); };
const jourCourt = d => `${d.getDate()} ${MOIS[d.getMonth()]}`;
const jourLong = d => `${JOURS[d.getDay()]} ${d.getDate()} ${MOIS[d.getMonth()]} ${d.getFullYear()}`;
const ajoute = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const AUJ = new Date(2026, 11, 5);   // date de démonstration figée
function graine(n) { return () => { n |= 0; n = n + 0x6D2B79F5 | 0; let t = Math.imul(n ^ n >>> 15, 1 | n); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const hachage = s => [...s].reduce((h, c) => Math.imul(h ^ c.charCodeAt(0), 16777619), 2166136261);
const i = t => `<span class="i" tabindex="0" role="img" aria-label="${esc(t)}" data-t="${esc(t)}">i</span>`;
const DEMO = `<span class="demo-tag" title="Données de démonstration">Démonstration</span>`;
const AV = t => `<span class="avalider" title="Choix par défaut à valider">À valider : ${esc(t)}</span>`;
const ICO = {
  vue: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>',
  tdb: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>',
  julie: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/><path d="M8.5 11h.01M12 11h.01M15.5 11h.01"/></svg>',
  hotel: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M16 9h2a2 2 0 0 1 2 2v10M2 21h20M8 7h4M8 11h4M8 15h4"/></svg>',
  integ: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 7V3M15 7V3M7 7h10v4a5 5 0 0 1-10 0V7zM12 16v5"/></svg>',
  equipe: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6 6 0 0 1 3.5 6"/></svg>',
  profil: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
  paie: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20M6 15h4"/></svg>',
  support: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5h.01"/></svg>',
  cloche: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.9 1.9 0 0 0 3.4 0"/></svg>',
  logo: '<svg width="26" height="26" viewBox="0 0 32 32"><rect width="32" height="32" rx="9" fill="#0F6B66"/><path d="M11 9h10M16 9v10a4 4 0 0 1-8 0" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="23" cy="22" r="2.5" fill="#84b9f3"/></svg>',
};

// ------------------------------------------------------------------ état de la démonstration
const S = {
  connecte: false, role: "administration", facturation: true, etat: "normal", abo: "actif", paiement: "reussit",
  periode: "30j", du: iso(ajoute(AUJ, -29)), au: iso(AUJ), hotel: 0, menuTdb: true, demoOuvert: false, menuMobile: false,
  deroulant: null, premiereFois: true,
};
const HOTELS = [
  {nom: "Ki Space", ville: "Marseille", role: "Administration"},
  {nom: "Hôtel Les Dunes", ville: "Hyères", role: "Consultation"},
];
const MOI = {nom: "Thomas Martin", email: "direction@kispace-hotel.fr", initiales: "TM"};
const SERVICES = [
  {nom: "Réception", part: .46, poste: "201"}, {nom: "Réservations", part: .2, poste: "210"},
  {nom: "Restaurant", part: .12, poste: "220"}, {nom: "Spa", part: .09, poste: "230"},
  {nom: "Conciergerie", part: .08, poste: "240"}, {nom: "Room service", part: .05, poste: "250"},
];
const LANGUES = [["Français", .6], ["Anglais", .22], ["Allemand", .05], ["Espagnol", .04], ["Italien", .03], ["Néerlandais", .015], ["Non identifiée", .045]];
const THEMES = [
  ["Réservation et disponibilités", .24, "Quelles sont vos disponibilités pour le week-end prochain ?"],
  ["Tarifs et offres", .14, "Combien coûte une chambre double avec petit-déjeuner ?"],
  ["Restaurant : horaires et réservation", .12, "Le restaurant est-il ouvert ce soir, et peut-on réserver ?"],
  ["Arrivée et départ", .1, "À quelle heure peut-on récupérer la chambre ?"],
  ["Room service et demandes en chambre", .09, "Pouvez-vous monter des serviettes supplémentaires ?"],
  ["Spa et soins", .08, "Reste-t-il un créneau de massage demain matin ?"],
  ["Accès et stationnement", .07, "Où peut-on se garer près de l'hôtel ?"],
  ["Taxi et transports", .06, "Pouvez-vous me réserver un taxi pour la gare ?"],
  ["Facture et paiement", .05, "Pouvez-vous me renvoyer ma facture ?"],
  ["Réclamation", .05, "Le chauffage de la chambre ne fonctionne pas."],
];
const MOTS = [["disponibilité", 9], ["petit-déjeuner", 8], ["parking", 7], ["ce soir", 7], ["réserver une table", 6], ["navette", 5], ["massage", 5], ["late check-out", 5], ["facture", 4], ["animaux", 3], ["piscine", 4], ["taxi", 5], ["climatisation", 3], ["vue mer", 4], ["annulation", 4]];

// ------------------------------------------------------------------ données simulées
function periodeJours() {
  if (S.periode === "jour") return [AUJ];
  if (S.periode === "7j") return Array.from({length: 7}, (_, k) => ajoute(AUJ, k - 6));
  if (S.periode === "mois") return Array.from({length: AUJ.getDate()}, (_, k) => new Date(2026, 11, k + 1));
  if (S.periode === "perso") {
    let a = parse(S.du), b = parse(S.au); if (b < a) [a, b] = [b, a];
    const n = Math.min(366, Math.round((b - a) / 864e5) + 1);
    return Array.from({length: n}, (_, k) => ajoute(a, k));
  }
  return Array.from({length: 30}, (_, k) => ajoute(AUJ, k - 29));
}
function libellePeriode() {
  const j = periodeJours();
  if (j.length === 1) return "Aujourd'hui, " + jourLong(j[0]);
  return `Du ${jourCourt(j[0])} au ${jourCourt(j.at(-1))} ${j.at(-1).getFullYear()} · ${j.length} jours`;
}
const HEURES = [0, 0, 0, 0, 0, .2, .5, 2.4, 6, 8.2, 8.8, 8.1, 6.4, 5.2, 6.6, 7.4, 7.6, 7.1, 6.8, 5.6, 4.2, 3.1, 1.9, 1];
function jourData(d) {
  const r = graine(hachage(iso(d) + S.hotel));
  const we = d.getDay() === 0 || d.getDay() === 6;
  const recus = Math.round((we ? 74 : 92) * (0.82 + r() * 0.36));
  const taux = 0.8 + r() * 0.11;
  const dec = Math.round(recus * taux);
  const trans = Math.round(dec * (0.27 + r() * 0.08));
  const transOk = Math.round(trans * (0.78 + r() * 0.12));
  return {d, recus, dec, man: recus - dec, trans, transOk, delai: 9 + r() * 12, duree: 140 + r() * 70, chambre: Math.round(recus * (0.32 + r() * 0.08))};
}
function stats() {
  const jours = periodeJours().map(jourData);
  const somme = k => jours.reduce((s, j) => s + j[k], 0);
  const recus = somme("recus"), dec = somme("dec"), trans = somme("trans"), transOk = somme("transOk"), chambre = somme("chambre");
  const moy = k => jours.reduce((s, j) => s + j[k] * j.dec, 0) / Math.max(1, dec);
  const analyses = Math.round(dec * 0.82);
  // période précédente de même longueur
  const prev = jours.map(j => jourData(ajoute(j.d, -jours.length)));
  const pRecus = prev.reduce((s, j) => s + j.recus, 0), pDec = prev.reduce((s, j) => s + j.dec, 0);
  return {jours, recus, dec, man: recus - dec, taux: dec / recus, trans, transOk, chambre, ext: recus - chambre,
    delai: moy("delai"), duree: moy("duree"), analyses, heuresIA: analyses * 2.6 / 60,
    pRecus, pTaux: pDec / pRecus, pMan: pRecus - pDec};
}
function evo(v, p, inverse) {
  if (!p) return "";
  const d = (v - p) / p, bon = inverse ? d < 0 : d > 0;
  return `<span class="${Math.abs(d) < .005 ? "" : bon ? "mieux" : "moins"}">${d > 0 ? "+" : ""}${(d * 100).toLocaleString("fr-FR", {maximumFractionDigits: 1})} %</span> vs période précédente`;
}
function evoPts(v, p) {
  const d = (v - p) * 100, bon = d > 0;
  return `<span class="${Math.abs(d) < .05 ? "" : bon ? "mieux" : "moins"}">${d > 0 ? "+" : ""}${d.toLocaleString("fr-FR", {maximumFractionDigits: 1})} pt</span> vs période précédente`;
}
function parService(st, filtre) {
  const r = graine(hachage("svc" + st.recus + S.hotel));
  return SERVICES.map(s => {
    const recus = Math.round(st.recus * s.part * (0.9 + r() * 0.2));
    const dec = Math.round(recus * (s.nom === "Spa" ? .72 : s.nom === "Restaurant" ? .78 : .84 + r() * .1));
    return {...s, recus, dec, man: recus - dec, delai: 8 + r() * 20};
  });
}
function trajets(st) {
  const r = graine(hachage("tr" + st.trans + S.hotel));
  const T = [["Réception", "Réservations", .3], ["Réception", "Restaurant", .17], ["Réception", "Spa", .13], ["Réception", "Room service", .1],
    ["Réception", "Conciergerie", .09], ["Réservations", "Réception", .07], ["Restaurant", "Réception", .05], ["Conciergerie", "Réservations", .04], ["Spa", "Réception", .03], ["Réception", "Direction", .02]];
  return T.map(([de, vers, p]) => {
    const vol = Math.max(1, Math.round(st.trans * p * (0.85 + r() * .3)));
    const ok = Math.round(vol * (vers === "Spa" ? .62 : vers === "Restaurant" ? .7 : .8 + r() * .14));
    return {de, vers, vol, ok, ko: vol - ok, attente: vers === "Direction" ? null : 9 + r() * 26};
  });
}
function langues(st, service) {
  const r = graine(hachage("lg" + (service || "") + st.recus));
  const base = service ? Math.round(st.trans * (SERVICES.find(s => s.nom === service)?.part || .1) * 1.4) : st.recus;
  const L = LANGUES.map(([n, p]) => [n, p * (service && n !== "Français" && n !== "Non identifiée" ? (service === "Spa" || service === "Conciergerie" ? 1.6 : .8) * (.8 + r() * .4) : 1)]);
  const tot = L.reduce((s, x) => s + x[1], 0);
  return {base, liste: L.map(([n, p]) => ({nom: n, v: Math.round(base * p / tot), p: p / tot}))};
}
// journal d'appels
const ISSUES = ["Répondu", "Sans réponse", "Transféré, répondu", "Transféré, sans réponse", "Abandonné"];
const SYNTH = {
  "Réservation et disponibilités": "Demande de disponibilité pour deux nuits le week-end prochain, chambre double. L'agent propose une chambre vue mer et envoie un devis par e-mail.",
  "Tarifs et offres": "Question sur le tarif avec petit-déjeuner et sur l'offre spa. Le client souhaite rappeler après avoir consulté son conjoint.",
  "Restaurant : horaires et réservation": "Réservation d'une table pour quatre personnes ce soir à 20 h. Transférée au restaurant, réservation confirmée.",
  "Arrivée et départ": "Le client arrive vers 23 h et demande comment récupérer sa clé. La réception explique la procédure d'arrivée tardive.",
  "Room service et demandes en chambre": "Demande depuis la chambre de serviettes supplémentaires et d'un oreiller ferme. Transmise au service d'étage.",
  "Spa et soins": "Demande de créneau de massage pour demain matin. Transfert au spa resté sans réponse ; la réception propose un rappel.",
  "Accès et stationnement": "Question sur le parking et la hauteur maximale autorisée pour un utilitaire.",
  "Taxi et transports": "Réservation d'un taxi pour la gare Saint-Charles demain à 7 h 30.",
  "Facture et paiement": "Le client demande le renvoi de sa facture au nom de son entreprise. La réception l'envoie par e-mail.",
  "Réclamation": "Le chauffage de la chambre ne fonctionne pas. Un technicien est envoyé ; le client demande un geste commercial.",
};
function journal() {
  const jours = periodeJours(), r = graine(hachage("j" + iso(jours[0]) + jours.length + S.hotel));
  const n = Math.min(80, 18 + jours.length * 3), out = [];
  for (let k = 0; k < n; k++) {
    const d = jours[Math.floor(r() * jours.length)];
    let h = 7 + Math.floor(r() * 15), m = Math.floor(r() * 60);
    const sv = SERVICES[Math.min(5, Math.floor(r() * r() * 6.5))];
    const th = THEMES[Math.floor(r() * THEMES.length)];
    const x = r(), issue = x < .62 ? 0 : x < .74 ? 1 : x < .88 ? 2 : x < .95 ? 3 : 4;
    const lgx = r(), lg = lgx < .6 ? "Français" : lgx < .82 ? "Anglais" : lgx < .87 ? "Allemand" : lgx < .91 ? "Espagnol" : lgx < .95 ? "Italien" : "Non identifiée";
    const chambre = r() < .34;
    const dur = issue === 1 || issue === 4 ? 0 : Math.round(40 + r() * 330);
    const dest = issue >= 2 ? (["Restaurant", "Spa", "Réservations", "Room service"])[Math.floor(r() * 4)] : null;
    const synthEtat = dur < 25 ? (issue === 1 || issue === 4 ? "absente" : "courte") : r() < .06 ? "encours" : "ok";
    out.push({id: "A" + (4200 + k), d, h, m, sv: sv.nom, th: th[0], issue: ISSUES[issue], lg, chambre, num: chambre ? "Chambre " + (100 + Math.floor(r() * 320)) : "Client #" + Math.floor(r() * 65535).toString(16).padStart(4, "0"),
      dur, sonnerie: Math.round(4 + r() * 22), dest, attenteTr: dest ? Math.round(8 + r() * 30) : null, synthEtat});
  }
  return out.sort((a, b) => (b.d - a.d) || (b.h * 60 + b.m) - (a.h * 60 + a.m));
}
// rapports Julie (mémoire de la session)
const ANALYSES = [
  {id: 3, date: new Date(2026, 11, 2, 9, 40), auteur: "Thomas Martin", periode: "Du 24 nov. au 30 nov. 2026", q: "Quels services ont reçu le plus de transferts sans réponse cette semaine ?", suivis: 1, docs: [2]},
  {id: 2, date: new Date(2026, 10, 25, 17, 5), auteur: "Claire Dubois", periode: "Du 1 nov. au 24 nov. 2026", q: "Pourquoi les appels en anglais sont-ils plus souvent manqués le soir ?", suivis: 2, docs: [1]},
  {id: 1, date: new Date(2026, 10, 12, 11, 20), auteur: "Thomas Martin", periode: "Octobre 2026", q: "Quelles sont les trois demandes les plus fréquentes depuis les chambres ?", suivis: 0, docs: []},
];
const DOCS = [
  {id: 2, titre: "Transferts sans réponse, semaine 48", date: new Date(2026, 11, 2, 9, 52), periode: "Du 24 nov. au 30 nov. 2026", analyse: 3, etat: "pret"},
  {id: 1, titre: "Appels en langue étrangère le soir", date: new Date(2026, 10, 25, 17, 31), periode: "Du 1 nov. au 24 nov. 2026", analyse: 2, etat: "pret"},
];
const DEMANDES = [
  {ref: "SUP-1043", date: new Date(2026, 11, 3), objet: "Ajouter la ligne du restaurant", synth: "Demande d'intégration : rattacher le numéro direct du restaurant (SIP) au Ki Space.", statut: "en cours", type: "Intégration"},
  {ref: "SUP-1038", date: new Date(2026, 10, 28), objet: "Export des appels manqués", synth: "Comment exporter la liste des appels manqués du mois pour la réunion d'équipe ?", statut: "résolue", type: "Question"},
  {ref: "SUP-1031", date: new Date(2026, 10, 19), objet: "Facture de novembre", synth: "Le numéro de TVA intracommunautaire n'apparaît pas sur la facture.", statut: "en attente", type: "Facturation"},
];
const MEMBRES = [
  {nom: "Thomas Martin", email: "direction@kispace-hotel.fr", role: "Administration", fact: true, vu: "Aujourd'hui", moi: true},
  {nom: "Claire Dubois", email: "c.dubois@kispace-hotel.fr", role: "Consultation", fact: false, vu: "Hier"},
  {nom: "Karim Benali", email: "reception@kispace-hotel.fr", role: "Consultation", fact: false, vu: "Il y a 6 jours"},
  {nom: "Sophie Laurent", email: "compta@kispace-hotel.fr", role: "Consultation", fact: true, vu: "Il y a 12 jours"},
];
const INVITS = [{email: "spa@kispace-hotel.fr", role: "Consultation", fact: false, envoi: "Il y a 2 jours", expire: "dans 5 jours"}];
const PRESTAS = [{nom: "TelSud Solutions", contact: "support@telsud.fr", depuis: "Octobre 2026", role: "Intégration"}];
const FORMULES = [
  {id: "essentiel", nom: "Essentiel", prix: 49, h: 30, pour: "Petits hôtels et maisons d'hôtes"},
  {id: "pro", nom: "Pro", prix: 99, h: 100, pour: "Hôtels de 30 à 100 chambres"},
  {id: "grand", nom: "Grand hôtel", prix: 199, h: 300, pour: "Établissements à fort trafic"},
];
const FACTURES = [
  {num: "F-2026-0112", date: "1 déc. 2026", montant: 118.8, statut: "due"},
  {num: "F-2026-0098", date: "1 nov. 2026", montant: 118.8, statut: "payée"},
  {num: "F-2026-0081", date: "1 oct. 2026", montant: 124.8, statut: "payée", note: "dont 10 h supplémentaires"},
  {num: "F-2026-0064", date: "1 sept. 2026", montant: 118.8, statut: "payée"},
];
const NOTIFS = [
  {t: "Document prêt", d: "« Transferts sans réponse, semaine 48 » peut être ouvert.", quand: "Il y a 3 jours", lien: "documents", lu: false},
  {t: "Facture disponible", d: "Facture de décembre : 118,80 € à régler.", quand: "Il y a 4 jours", lien: "abonnement", lu: false},
  {t: "Réponse du support", d: "SUP-1043 est passée « en cours ».", quand: "Il y a 2 jours", lien: "support", lu: false},
  {t: "Synchronisation rétablie", d: "Yeastar Ki Space fonctionne à nouveau.", quand: "Il y a 9 jours", lien: "integrations", lu: true},
];
const ABO = {formule: "pro", periodicite: "mensuelle", conso: 71.5};

// ------------------------------------------------------------------ composants
function toast(t) {
  const z = $("#toasts"), e = document.createElement("div");
  e.className = "toast"; e.textContent = t; z.appendChild(e);
  setTimeout(() => e.remove(), 3800);
}
let auFermer = null;
function fenetre({titre, corps, pied = "", large = false, tiroir = false, ouvert}) {
  fermerFenetre();
  const v = document.createElement("div");
  v.className = "voile" + (tiroir ? " pour-tiroir" : ""); v.id = "voile";
  v.innerHTML = `<div class="${tiroir ? "tiroir" : "fenetre" + (large ? " large" : "")}" role="dialog" aria-modal="true" aria-labelledby="ftitre">
    <div class="ft"><h2 id="ftitre">${titre}</h2><button class="fermer" data-fermer aria-label="Fermer">×</button></div>
    <div class="fc">${corps}</div>${pied ? `<div class="fp">${pied}</div>` : ""}</div>`;
  document.body.appendChild(v);
  v.addEventListener("click", e => { if (e.target === v || e.target.closest("[data-fermer]")) fermerFenetre(); });
  const f = v.querySelector("input,select,textarea,button:not(.fermer)") || v.querySelector(".fermer");
  f && f.focus();
  ouvert && ouvert(v);
  return v;
}
function fermerFenetre() { const v = $("#voile"); if (v) { v.remove(); auFermer && auFermer(); auFermer = null; } }
document.addEventListener("keydown", e => { if (e.key === "Escape") { fermerFenetre(); if (S.deroulant) { S.deroulant = null; rendre(); } } });
function confirmer(titre, texte, bouton, action, danger = true) {
  fenetre({titre, corps: `<p>${texte}</p>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="${danger ? "btn btn-danger" : "btn"}" id="ok">${bouton}</button>`,
    ouvert: v => $("#ok", v).onclick = () => { fermerFenetre(); action(); }});
}
function vide(titre, texte, action = "") {
  return `<div class="vide"><div class="rond">∅</div><h3>${titre}</h3><p class="discret" style="max-width:52ch">${texte}</p>${action}</div>`;
}
function squelette(n = 3) {
  return `<div class="tuiles">${'<div class="squelette" style="height:92px"></div>'.repeat(4)}</div>` +
    Array.from({length: n}, () => '<div class="squelette" style="height:260px"></div>').join("");
}
function erreurBloc() {
  return `<div class="carte"><div class="vide"><div class="rond" style="background:var(--ko-fond);color:var(--ko)">!</div><h3>Les statistiques n'ont pas pu être chargées</h3>
    <p class="discret">Un problème technique empêche l'affichage. Vos données ne sont pas perdues.</p>
    <div class="ligne" style="justify-content:center"><button class="btn" data-action="reessayer">Réessayer</button><a class="btn2" href="#support">Contacter le support</a></div></div></div>`;
}
function quotaBloc(quoi) {
  return `<div class="carte"><div class="vide"><div class="rond" style="background:var(--att-fond);color:var(--att)">h</div><h3>Heures d'analyse épuisées pour ce mois</h3>
    <p class="discret">${quoi} demande l'analyse des conversations par Julie. Les statistiques téléphoniques restent disponibles, sans limite.
    Le compteur repart à zéro le 1er janvier.</p>
    <div class="ligne" style="justify-content:center">${peutFacturer() ? `<a class="btn" href="#abonnement">Passer à la formule supérieure</a><button class="btn2" data-action="heures-sup">Autoriser les heures supplémentaires (0,50 €/h)</button>` : `<span class="discret">Demandez à une personne habilitée à la facturation.</span>`}</div></div></div>`;
}
// graphiques
function colonnes(series, libelles, couleurs, bulle) {
  const max = Math.max(1, ...series[0].map((_, k) => series.reduce((s, sr) => s + sr[k], 0)));
  const pas = Math.ceil(libelles.length / 12);
  return `<div class="colonnes">${series[0].map((_, k) => `<div class="c">${series.map((sr, j) => `<i style="height:${sr[k] / max * 100}%;background:${couleurs[j]}"></i>`).join("")}<span class="bulle">${bulle(k)}</span></div>`).join("")}</div>
    <div class="axe">${libelles.map((l, k) => `<span>${k % pas ? "" : esc(l)}</span>`).join("")}</div>`;
}
function barres(rows, {max, couleurs = ["var(--serie)"], val, sel, cle} = {}) {
  const M = max || Math.max(1, ...rows.map(r => r.v.reduce((a, b) => a + b, 0)));
  return `<div class="barres">${rows.map(r => `<div class="barre${sel && sel === r.l ? " sel" : ""}"${cle ? ` data-${cle}="${esc(r.l)}" style="cursor:pointer"` : ""}><span>${esc(r.l)}</span><span class="fond">${r.v.map((v, j) => `<i style="width:${v / M * 100}%;background:${couleurs[j]}"></i>`).join("")}</span><span class="v">${val(r)}</span></div>`).join("")}</div>`;
}
function courbe(a, b, libelles) {
  const max = Math.max(1, ...a) * 1.12, n = a.length, W = 1000, H = 240;
  const x = k => n === 1 ? W / 2 : k / (n - 1) * W, y = v => H - v / max * H;
  const ligne = s => s.map((v, k) => `${k ? "L" : "M"}${x(k).toFixed(1)} ${y(v).toFixed(1)}`).join("");
  const aire = ligne(a) + `L${W} ${H}L0 ${H}Z`;
  const pas = Math.ceil(n / 10), grads = [0, .25, .5, .75, 1].map(f => Math.round(max * f));
  return `<div class="courbe" style="margin-left:34px"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
    ${grads.map(g => `<line x1="0" x2="${W}" y1="${y(g)}" y2="${y(g)}" stroke="#E7E7E7" vector-effect="non-scaling-stroke"/>`).join("")}
    <path d="${aire}" fill="#257de0" fill-opacity=".09"/>
    <path d="${ligne(a)}" fill="none" stroke="#257de0" stroke-width="2.5" vector-effect="non-scaling-stroke"/>
    <path d="${ligne(b)}" fill="none" stroke="#0F6B66" stroke-width="2" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/></svg>
    ${grads.map(g => `<span class="grad" style="top:${y(g) / H * 100}%;left:-34px">${g}</span>`).join("")}</div>
    <div class="axe" style="margin-left:34px">${libelles.map((l, k) => `<span>${k % pas ? "" : esc(l)}</span>`).join("")}</div>`;
}

// ------------------------------------------------------------------ droits
const estAdmin = () => S.role === "administration";
const estPresta = () => S.role === "integration";
const peutFacturer = () => S.facturation && !estPresta();
const aboInactif = () => S.abo === "expire";
const quotaH = () => (S.abo === "essai" || S.abo === "essai3") ? 5 : FORMULES.find(f => f.id === ABO.formule).h;
const PAGES = {
  "vue-ensemble": {t: "Vue d'ensemble", zone: "pilotage", ok: () => !estPresta()},
  telephonie: {t: "Téléphonie", zone: "pilotage", ok: () => !estPresta()},
  conversations: {t: "Conversations", zone: "pilotage", ok: () => !estPresta()},
  transferts: {t: "Transferts", zone: "pilotage", ok: () => !estPresta()},
  multilingue: {t: "Analyse multilingue", zone: "pilotage", ok: () => !estPresta()},
  journal: {t: "Journal d'appels", zone: "pilotage", ok: () => !estPresta()},
  analyse: {t: "Nouvelle analyse", zone: "rapports", ok: () => !estPresta()},
  historique: {t: "Historique des analyses", zone: "rapports", ok: () => !estPresta()},
  documents: {t: "Documents générés", zone: "rapports", ok: () => !estPresta()},
  etablissement: {t: "Établissement", zone: "gestion", ok: () => !estPresta()},
  integrations: {t: "Intégrations", zone: "gestion", ok: () => true},
  equipe: {t: "Équipe et accès", zone: "gestion", ok: estAdmin},
  profil: {t: "Mon profil", zone: "gestion", ok: () => true},
  abonnement: {t: "Paiement et abonnement", zone: "gestion", ok: peutFacturer},
  support: {t: "Support", zone: "gestion", ok: () => true},
  "presta-hotels": {t: "Mes hôtels clients", zone: "presta", ok: () => true},
  "presta-integration": {t: "Intégration d'un hôtel", zone: "presta", ok: () => true},
  "presta-equipe": {t: "Équipe du prestataire", zone: "presta", ok: () => true},
};
const PUBLIQUES = ["accueil", "connexion", "mot-de-passe", "invitation", "choix-etablissement", "mentions", "introuvable", "session-expiree", "maintenance"];

// ------------------------------------------------------------------ cadre
function lien(id, ico, t, sous) {
  const actif = route().id === id || (id === "historique" && route().id === "analyse-detail");
  return `<a href="#${id}" class="${actif ? "actif" : ""}${sous ? " sous" : ""}"${actif ? ' aria-current="page"' : ""}>${ico || ""}${t}</a>`;
}
function menu() {
  const ok = id => PAGES[id].ok();
  const presta = route().zone === "presta";
  if (presta) return `<nav class="menu${S.menuMobile ? " ouvert" : ""}" aria-label="Menu du prestataire">
    <div class="titre">TelSud Solutions</div>
    ${lien("presta-hotels", ICO.hotel, "Mes hôtels clients")}${lien("presta-integration", ICO.integ, "Intégration d'un hôtel")}${lien("presta-equipe", ICO.equipe, "Équipe du prestataire")}
    <div class="titre">Compte</div>${lien("profil", ICO.profil, "Mon profil")}${lien("support", ICO.support, "Support")}
    <div class="bas">Espace prestataire : accès limité aux intégrations, sans statistiques ni conversations.</div></nav>`;
  const tdb = ["telephonie", "conversations", "transferts", "multilingue", "journal"];
  return `<nav class="menu${S.menuMobile ? " ouvert" : ""}" aria-label="Menu de l'établissement">
    ${ok("vue-ensemble") ? lien("vue-ensemble", ICO.vue, "Vue d'ensemble") : ""}
    ${ok("telephonie") ? `<button class="grp${S.menuTdb ? " ouvert" : ""}" data-action="menu-tdb" aria-expanded="${S.menuTdb}">${ICO.tdb}Tableau de bord<span class="fl">›</span></button>
      ${S.menuTdb ? `${lien("telephonie", "", "Téléphonie", 1)}${lien("conversations", "", "Conversations", 1)}${lien("transferts", "", "Transferts", 1)}${lien("multilingue", "", "Analyse multilingue", 1)}${lien("journal", "", "Journal d'appels", 1)}` : ""}` : ""}
    ${ok("analyse") ? `<div class="titre">Rapports Julie</div>${lien("analyse", ICO.julie, "Nouvelle analyse")}${lien("historique", "", "Historique des analyses", 1)}${lien("documents", "", "Documents générés", 1)}` : ""}
    <div class="titre">Gestion</div>
    ${ok("etablissement") ? lien("etablissement", ICO.hotel, "Établissement") : ""}
    ${lien("integrations", ICO.integ, "Intégrations")}
    ${ok("equipe") ? lien("equipe", ICO.equipe, "Équipe et accès") : ""}
    ${lien("profil", ICO.profil, "Mon profil")}
    ${ok("abonnement") ? lien("abonnement", ICO.paie, "Paiement et abonnement") : ""}
    ${lien("support", ICO.support, "Support")}
    <div class="bas">Votre rôle ici : <strong>${({administration: "Administration", consultation: "Consultation", integration: "Intégration"})[S.role]}</strong>${peutFacturer() ? " + Facturation" : ""}</div></nav>`;
}
function barreHaut() {
  const presta = route().zone === "presta";
  const nonLues = NOTIFS.filter(n => !n.lu).length;
  return `<header class="haut">
    <button class="burger" data-action="burger" aria-label="Ouvrir le menu">☰</button>
    <a class="logo" href="#${presta ? "presta-hotels" : "vue-ensemble"}">${ICO.logo}<span class="mot">Julie AI</span></a>
    <button class="selhotel" data-action="deroulant" data-quoi="hotels" aria-haspopup="true"><span>${presta ? "TelSud Solutions" : esc(HOTELS[S.hotel].nom)}</span>▾</button>
    <span class="esp"></span>
    ${presta ? "" : badgeAbo()}
    <button class="icone-btn" data-action="deroulant" data-quoi="notifs" aria-label="Notifications, ${nonLues} non lues">${ICO.cloche}${nonLues ? `<span class="pastille">${nonLues}</span>` : ""}</button>
    <button class="icone-btn" data-action="deroulant" data-quoi="perso" aria-label="Menu personnel"><span class="avatar">${MOI.initiales}</span></button>
    ${S.deroulant ? deroulant() : ""}</header>`;
}
function deroulant() {
  if (S.deroulant === "hotels") return `<div class="deroulant" style="left:12px;right:auto">
    <div class="discret" style="padding:6px 12px">Vos espaces</div>
    ${HOTELS.map((h, k) => `<button class="item" data-action="hotel" data-k="${k}"><span>${ICO.hotel}</span><span><strong>${esc(h.nom)}</strong><br><span class="discret">${esc(h.ville)} · ${h.role}</span></span>${k === S.hotel && route().zone !== "presta" ? '<span style="margin-left:auto">✓</span>' : ""}</button>`).join("")}
    <div class="sep"></div><a href="#presta-hotels"><span>${ICO.integ}</span><span><strong>TelSud Solutions</strong><br><span class="discret">Espace prestataire</span></span></a>
    <div class="sep"></div><a href="#choix-etablissement">Voir tous mes espaces</a></div>`;
  if (S.deroulant === "notifs") return `<div class="deroulant"><div class="ligne" style="padding:6px 12px"><strong class="pousse">Notifications</strong><button class="btn3 petit" data-action="tout-lu">Tout marquer comme lu</button></div>
    ${NOTIFS.map((n, k) => `<a href="#${n.lien}" data-action="notif" data-k="${k}" style="${n.lu ? "opacity:.6" : ""}"><span style="width:8px;height:8px;border-radius:50%;margin-top:7px;flex:none;background:${n.lu ? "transparent" : "var(--accent)"}"></span><span><strong>${n.t}</strong><br>${n.d}<br><span class="discret">${n.quand}</span></span></a>`).join("")}
    <div class="sep"></div><span class="discret" style="padding:4px 12px">${DEMO} Préférences d'envoi par e-mail dans <a href="#profil">Mon profil</a></span></div>`;
  return `<div class="deroulant" style="width:280px"><div style="padding:8px 12px"><strong>${MOI.nom}</strong><br><span class="discret">${MOI.email}</span></div><div class="sep"></div>
    <a href="#profil">Mon profil</a><a href="#choix-etablissement">Changer d'établissement</a><a href="#support">Aide et support</a><div class="sep"></div>
    <button class="item" data-action="deconnexion">Se déconnecter</button></div>`;
}
function badgeAbo() {
  const b = {essai: ["info", "Essai gratuit · J-9"], essai3: ["att", "Essai gratuit · J-3"], actif: ["ok", "Pro"], retard: ["ko", "Paiement en retard"], expire: ["ko", "Abonnement terminé"]}[S.abo];
  const t = `<span class="badge ${b[0]}" style="font-size:12.5px;padding:5px 12px">${b[1]}</span>`;
  return peutFacturer() ? `<a href="#abonnement" style="text-decoration:none" title="Voir l'abonnement">${t}</a>` : t;
}
function alertes() {
  const a = [];
  if (S.etat === "sync" && !estPresta()) a.push(`<div class="alerte ko"><span class="pousse"><strong>Synchronisation Yeastar en échec depuis 2 h 10.</strong> Les appels de cette période seront récupérés dès le rétablissement.</span><a class="btn2 petit" href="#integrations">Voir l'intégration</a></div>`);
  if (S.abo === "retard" && peutFacturer()) a.push(`<div class="alerte ko"><span class="pousse"><strong>Facture de décembre impayée (118,80 €).</strong> Sans règlement avant le 15 décembre, les analyses par Julie seront suspendues.</span><a class="btn petit" href="#abonnement">Régler la facture</a></div>`);
  if (S.etat === "quota" && !estPresta()) a.push(`<div class="alerte att"><span class="pousse"><strong>${quotaH()} h d'analyse sur ${quotaH()} utilisées ${S.abo.startsWith("essai") ? "pendant l'essai" : "ce mois-ci"}.</strong> Les statistiques restent disponibles ; les nouvelles analyses par Julie sont en pause.</span>${peutFacturer() ? `<a class="btn2 petit" href="#abonnement">Voir les formules</a>` : ""}</div>`);
  if (S.abo === "essai3" && !estPresta()) a.push(`<div class="alerte att"><span class="pousse"><strong>Votre essai gratuit se termine dans 3 jours</strong> (le 8 décembre). Ensuite, seul l'accès au paiement restera ouvert jusqu'à la souscription.</span>${peutFacturer() ? `<a class="btn petit" href="#abonnement">Choisir une formule</a>` : ""}</div>`);
  return a.join("");
}
function bandeauPeriode(avecApprofondir = true) {
  const P = [["jour", "Aujourd'hui"], ["7j", "7 jours"], ["30j", "30 jours"], ["mois", "Ce mois"], ["perso", "Dates précises"]];
  return `<div class="bandeau-periode">
    <div class="segment" role="group" aria-label="Période">${P.map(([k, l]) => `<button data-action="periode" data-p="${k}" class="${S.periode === k ? "actif" : ""}" aria-pressed="${S.periode === k}">${l}</button>`).join("")}</div>
    ${S.periode === "perso" ? `<span class="dates"><input type="date" id="du" value="${S.du}" aria-label="Du"> <span>au</span> <input type="date" id="au" value="${S.au}" aria-label="Au"></span>` : ""}
    <span class="discret pousse">${libellePeriode()} · comparée à la période précédente</span>
    ${avecApprofondir ? `<button class="btn petit" data-action="approfondir" ${aboInactif() ? "disabled title='Abonnement requis'" : ""}>${ICO.julie} Approfondir cette période</button>` : ""}
  </div>`;
}
function entete(t, q, droite = "") {
  return `<div class="entete"><div class="t"><h1>${t}</h1>${q ? `<p class="question">${q}</p>` : ""}</div>${droite}</div>`;
}

// ------------------------------------------------------------------ pilotage
function pilotage(id, t, q, corps, ia) {
  let c;
  if (S.etat === "premier") c = id === "vue-ensemble" ? premierDemarrage() : `<div class="carte">${vide("Pas encore de données", "Cette page se remplira dès que votre standard téléphonique sera connecté. Les premiers appels apparaissent dans les 5 minutes qui suivent.", estAdmin() ? `<a class="btn" href="#integrations">Connecter mon standard</a>` : "")}</div>`;
  else if (S.etat === "chargement") c = squelette();
  else if (S.etat === "erreur") c = erreurBloc();
  else if (S.etat === "vide") c = `<div class="carte">${vide("Aucun appel sur cette période", "Aucun appel n'a été reçu entre ces dates. Essayez une période plus longue.", `<button class="btn2" data-action="periode" data-p="30j">Voir les 30 derniers jours</button>`)}</div>`;
  else if (ia && S.etat === "quota") c = quotaBloc(t);
  else if (ia && aboInactif()) c = `<div class="carte">${vide("Analyse des conversations désactivée", "Cette page s'appuie sur l'analyse des conversations par Julie, incluse dans l'abonnement.", peutFacturer() ? `<a class="btn" href="#abonnement">Choisir une formule</a>` : "")}</div>`;
  else c = corps();
  return entete(t, q, S.etat === "premier" ? "" : `<div class="ligne">${DEMO}<button class="btn2 petit" data-action="exporter">Exporter (CSV)</button></div>`) +
    (S.etat === "premier" && id === "vue-ensemble" ? "" : bandeauPeriode()) + c;
}
function premierDemarrage() {
  return `<div class="carte"><div class="carte-tete"><h2>Bienvenue sur Julie AI</h2><span class="badge att">Configuration en cours</span></div>
    <p class="discret">Trois étapes pour voir l'activité téléphonique de ${esc(HOTELS[S.hotel].nom)}. Vous pouvez aussi confier la connexion à votre prestataire téléphonique.</p>
    <div class="guide">
      <div class="etape fait"><span class="num">✓</span><h3>Compléter la fiche établissement</h3><p class="discret">Nom, adresse et services de l'hôtel.</p><a href="#etablissement">Modifier</a></div>
      <div class="etape"><span class="num">2</span><h3>Connecter le standard</h3><p class="discret">Yeastar en 4 étapes, ou invitation de votre prestataire.</p><a class="btn petit" href="#integrations" style="align-self:flex-start">Connecter</a></div>
      <div class="etape"><span class="num">3</span><h3>Inviter l'équipe</h3><p class="discret">Direction, réception, comptabilité : chacun avec ses droits.</p><a href="#equipe">Inviter</a></div>
    </div></div>
    <div class="carte" style="opacity:.55">${vide("Vos chiffres clés apparaîtront ici", "Appels reçus, taux de décroché, appels manqués et évolution jour par jour.")}</div>`;
}
function tuile(lib, val, evol, info) {
  return `<div class="tuile"><span class="lib">${lib}${info ? i(info) : ""}</span><span class="val">${val}</span><span class="evo">${evol || "&nbsp;"}</span></div>`;
}
function pVue() {
  return pilotage("vue-ensemble", "Vue d'ensemble", "Que s'est-il passé sur la période ?", () => {
    const s = stats(), lib = s.jours.map(j => s.jours.length === 1 ? "" : jourCourt(j.d));
    const jour = s.jours.length === 1;
    const hs = HEURES.map(h => Math.round(s.recus * h / 100));
    const svc = parService(s).sort((a, b) => (b.man / b.recus) - (a.man / a.recus))[0];
    const tr = trajets(s).sort((a, b) => b.ko - a.ko)[0];
    return `<div class="tuiles">
      ${tuile("Appels reçus", nb(s.recus), evo(s.recus, s.pRecus), "Appels entrants venant de l'extérieur ou des chambres. Les transferts internes ne sont pas recomptés.")}
      ${tuile("Taux de décroché", pct(s.taux, 1), evoPts(s.taux, s.pTaux), "Appels entrants décrochés / appels entrants.")}
      ${tuile("Appels manqués", nb(s.man), evo(s.man, s.pMan, true), "Appels entrants jamais décrochés, y compris ceux raccrochés pendant la sonnerie.")}
      ${tuile("Délai moyen avant réponse", duree(s.delai), "", "De la première sonnerie au décroché, sur les appels décrochés.")}
      ${tuile("Conversations analysées", nb(s.analyses), `${heures(s.heuresIA)} d'analyse utilisées`, "Appels décrochés dont la conversation a été transcrite et résumée par Julie.")}
    </div>
    <div class="carte"><div class="carte-tete"><h2>Évolution de l'activité</h2>
      <div class="legende"><span><i style="background:#257de0"></i>Appels reçus</span><span><i style="background:#0F6B66"></i>Appels décrochés</span></div></div>
      ${jour ? colonnes([hs.slice(6)], HEURES.slice(6).map((_, k) => (k + 6) + " h"), ["var(--serie)"], k => `${k + 6} h : ${hs[k + 6]} appels`) : courbe(s.jours.map(j => j.recus), s.jours.map(j => j.dec), lib)}
    </div>
    <div class="grille3">
      <a class="carte" href="#telephonie" style="text-decoration:none;color:inherit"><span class="badge ko" style="align-self:flex-start">À surveiller</span><h3>${svc.nom} : ${pct(svc.man / svc.recus)} d'appels manqués</h3><p class="discret">Le service le moins joignable sur la période. Voir le détail par tranche horaire →</p></a>
      <a class="carte" href="#transferts" style="text-decoration:none;color:inherit"><span class="badge att" style="align-self:flex-start">Transferts</span><h3>${tr.ko} transferts ${esc(tr.de)} → ${esc(tr.vers)} sans réponse</h3><p class="discret">Le trajet qui perd le plus d'appels. Voir les trajets →</p></a>
      <a class="carte" href="#conversations" style="text-decoration:none;color:inherit"><span class="badge info" style="align-self:flex-start">Conversations</span><h3>« ${THEMES[0][0]} » : ${pct(THEMES[0][1])} des conversations</h3><p class="discret">Le premier motif d'appel. Voir les thèmes →</p></a>
    </div>`;
  });
}
function pTelephonie() {
  return pilotage("telephonie", "Téléphonie", "Quand appelle-t-on et comment les appels sont-ils pris en charge ?", () => {
    const s = stats(), sv = parService(s), jour = s.jours.length === 1;
    const hs = HEURES.map(h => s.recus * h / 100);
    return `<div class="tuiles">
      ${tuile("Appels entrants", nb(s.recus), evo(s.recus, s.pRecus), "Appels reçus depuis l'extérieur ou les chambres.")}
      ${tuile("Décrochés", nb(s.dec), "", "Appels entrants pris par une personne, quel que soit le service.")}
      ${tuile("Manqués", nb(s.man), evo(s.man, s.pMan, true), "Appels entrants jamais décrochés.")}
      ${tuile("Taux de décroché", pct(s.taux, 1), evoPts(s.taux, s.pTaux), "Décrochés / entrants.")}
      ${tuile("Délai moyen avant réponse", duree(s.delai), "", "De la première sonnerie au décroché, appels décrochés seulement.")}
      ${tuile("Durée moyenne de conversation", duree(s.duree), "", "Du décroché au raccroché, appels décrochés seulement.")}
    </div>
    <div class="carte"><div class="carte-tete"><h2>${jour ? "Volume par heure" : "Volume par jour"}</h2><div class="legende"><span><i style="background:var(--serie)"></i>Décrochés</span><span><i style="background:var(--orange)"></i>Manqués</span></div></div>
      ${jour ? colonnes([hs.map(v => Math.round(v * s.taux)).slice(6), hs.map(v => Math.round(v * (1 - s.taux))).slice(6)], HEURES.slice(6).map((_, k) => (k + 6) + " h"), ["var(--serie)", "var(--orange)"], k => `${k + 6} h`)
        : colonnes([s.jours.map(j => j.dec), s.jours.map(j => j.man)], s.jours.map(j => jourCourt(j.d)), ["var(--serie)", "var(--orange)"], k => `${jourLong(s.jours[k].d)} : ${s.jours[k].recus} reçus, ${s.jours[k].man} manqués`)}</div>
    <div class="grille2">
      <div class="carte"><div class="carte-tete"><h2>Par tranche horaire</h2>${i("Appels entrants cumulés sur la période, selon l'heure de la première sonnerie.")}</div>
        ${colonnes([hs.slice(6).map(Math.round)], HEURES.slice(6).map((_, k) => (k + 6) + "h"), ["var(--nuit)"], k => `${k + 6} h – ${k + 7} h : ${Math.round(hs[k + 6])} appels`)}
        <p class="discret">Pic entre 10 h et 11 h, puis entre 16 h et 17 h.</p></div>
      <div class="carte"><div class="carte-tete"><h2>Par provenance</h2>${i("La provenance « chambre » vient du numéro de poste appelant. Elle est indisponible si le standard ne la transmet pas.")}</div>
        <div class="empile"><i style="width:${s.ext / s.recus * 100}%;background:var(--serie)">Extérieur ${pct(s.ext / s.recus)}</i><i style="width:${s.chambre / s.recus * 100}%;background:var(--nuit)">Chambres ${pct(s.chambre / s.recus)}</i></div>
        <div class="def"><dt>Extérieur</dt><dd>${nb(s.ext)} appels · taux de décroché ${pct(s.taux - .03, 1)}</dd><dt>Chambres</dt><dd>${nb(s.chambre)} appels · taux de décroché ${pct(Math.min(.99, s.taux + .06), 1)}</dd></div></div>
    </div>
    <div class="carte plat"><div class="carte-tete" style="padding:16px 20px"><h2>Par service</h2>${i("Service qui a fait sonner l'appel en premier. Les appels transférés sont comptés dans la page Transferts.")}</div>
      <div class="tableau"><table class="stack"><thead><tr><th>Service</th><th class="n">Entrants</th><th class="n">Décrochés</th><th class="n">Manqués</th><th class="n">Taux de décroché</th><th class="n">Délai moyen</th></tr></thead>
      <tbody>${sv.map(v => `<tr><td><strong>${v.nom}</strong></td><td class="n">${nb(v.recus)}</td><td class="n">${nb(v.dec)}</td><td class="n">${nb(v.man)}</td><td class="n"><span class="badge ${v.dec / v.recus < .8 ? "ko" : v.dec / v.recus < .86 ? "att" : "ok"}">${pct(v.dec / v.recus, 1)}</span></td><td class="n">${duree(v.delai)}</td></tr>`).join("")}</tbody></table></div></div>`;
  });
}
let filtreConv = "tous";
function pConversations() {
  return pilotage("conversations", "Conversations", "Pourquoi les clients appellent-ils ?", () => {
    const s = stats(), N = s.analyses;
    const r = graine(hachage("cv" + N));
    const T = THEMES.map(([n, p, q]) => {
      const ch = n.startsWith("Room") ? 2.6 : n.startsWith("Réclamation") || n.startsWith("Arrivée") ? 1.5 : n.startsWith("Réservation") || n.startsWith("Tarifs") ? .35 : 1;
      return {n, q, tous: Math.round(N * p), ch: Math.round(N * .36 * p * ch / 1.05), ext: Math.round(N * .64 * p / ch ** .25)};
    });
    const k = filtreConv === "chambres" ? "ch" : filtreConv === "ext" ? "ext" : "tous";
    const base = filtreConv === "chambres" ? Math.round(N * .36) : filtreConv === "ext" ? Math.round(N * .64) : N;
    const tri = [...T].sort((a, b) => b[k] - a[k]);
    return `<p class="discret">${nb(N)} conversations analysées par Julie sur ${nb(s.dec)} appels décrochés. Les parts sont calculées sur les conversations analysées. ${i("Une conversation n'est analysée que si l'appel a été décroché, enregistré et dure plus de 20 secondes.")}</p>
    <div class="ligne"><div class="segment" role="group" aria-label="Provenance">${[["tous", "Toutes provenances"], ["chambres", "Chambres"], ["ext", "Extérieur"], ["comparer", "Comparer"]].map(([v, l]) => `<button data-action="filtre-conv" data-v="${v}" class="${filtreConv === v ? "actif" : ""}">${l}</button>`).join("")}</div></div>
    ${filtreConv === "comparer" ? `<div class="carte"><div class="carte-tete"><h2>Chambres et extérieur, thème par thème</h2><div class="legende"><span><i style="background:var(--nuit)"></i>Chambres</span><span><i style="background:var(--serie)"></i>Extérieur</span></div></div>
      <div class="tableau"><table class="stack"><thead><tr><th>Thème</th><th class="n">Chambres</th><th class="n">Part chambres</th><th class="n">Extérieur</th><th class="n">Part extérieur</th></tr></thead><tbody>
      ${T.map(t => `<tr><td>${t.n}</td><td class="n">${nb(t.ch)}</td><td class="n">${pct(t.ch / (N * .36))}</td><td class="n">${nb(t.ext)}</td><td class="n">${pct(t.ext / (N * .64))}</td></tr>`).join("")}</tbody></table></div>
      <p class="discret">Les chambres appellent surtout pour le room service et les problèmes en chambre ; l'extérieur pour réserver et connaître les tarifs.</p></div>` : `
    <div class="grille2">
      <div class="carte"><div class="carte-tete"><h2>Thèmes</h2>${i("Nombre de conversations concernées et part parmi les conversations analysées. Une conversation peut porter sur deux thèmes.")}</div>
        ${barres(tri.map(t => ({l: t.n, v: [t[k]]})), {couleurs: [k === "ch" ? "var(--nuit)" : "var(--serie)"], val: r => `${nb(r.v[0])} · ${pct(r.v[0] / base)}`, cle: "theme"})}
        <p class="discret">Cliquez sur un thème pour voir les appels concernés.</p></div>
      <div class="carte"><div class="carte-tete"><h2>Questions les plus posées</h2></div>
        <ol style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:10px">${tri.slice(0, 6).map(t => `<li>« ${t.q} »<br><span class="discret">${nb(Math.round(t[k] * .55))} conversations</span></li>`).join("")}</ol></div>
    </div>
    <div class="carte"><div class="carte-tete"><h2>Mots et expressions fréquents</h2>${i("Expressions qui reviennent le plus dans les conversations analysées, hors mots courants.")}</div>
      <div class="nuage">${MOTS.map(([m, p]) => `<span style="font-size:${12 + p * 2.2}px;opacity:${.55 + p / 20}">${m}</span>`).join("")}</div></div>`}`;
  }, true);
}
let trajetSel = null;
function pTransferts() {
  return pilotage("transferts", "Transferts", "Qui transfère à qui, et avec quelle attente ?", () => {
    const s = stats(), T = trajets(s);
    const parDest = {};
    T.forEach(t => { parDest[t.vers] = parDest[t.vers] || {ok: 0, ko: 0}; parDest[t.vers].ok += t.ok; parDest[t.vers].ko += t.ko; });
    const D = Object.entries(parDest).sort((a, b) => (b[1].ok + b[1].ko) - (a[1].ok + a[1].ko));
    const tot = T.reduce((a, t) => a + t.vol, 0), ok = T.reduce((a, t) => a + t.ok, 0);
    const att = T.filter(t => t.attente != null), attMoy = att.reduce((a, t) => a + t.attente * t.ok, 0) / att.reduce((a, t) => a + t.ok, 0);
    return `<div class="tuiles">
      ${tuile("Tentatives de transfert", nb(tot), "", "Chaque lancement de transfert vers un autre service, même si personne ne répond.")}
      ${tuile("Transferts décrochés", nb(ok), pct(ok / tot, 1) + " des tentatives", "Le service destinataire a décroché.")}
      ${tuile("Transferts sans réponse", nb(tot - ok), "", "Personne n'a décroché chez le destinataire ; l'appel revient ou est perdu.")}
      ${tuile("Attente moyenne après transfert", duree(attMoy), "", "Du lancement du transfert au décroché du service destinataire, sur les transferts décrochés.")}
    </div>
    <div class="carte"><div class="carte-tete"><h2>Par service destinataire</h2><div class="legende"><span><i style="background:var(--serie)"></i>Décrochés</span><span><i style="background:var(--orange)"></i>Sans réponse</span></div></div>
      ${barres(D.map(([n, v]) => ({l: n, v: [v.ok, v.ko]})), {couleurs: ["var(--serie)", "var(--orange)"], val: r => `${nb(r.v[0] + r.v[1])} · ${pct(r.v[1] / (r.v[0] + r.v[1]))} sans réponse`})}</div>
    <div class="carte plat"><div class="carte-tete" style="padding:16px 20px"><h2>Trajets</h2><span class="discret">Une tentative compte dès le lancement du transfert ; une réponse, seulement si le destinataire décroche.</span></div>
      <div class="tableau"><table class="stack"><thead><tr><th>Départ</th><th>Arrivée</th><th class="n">Tentatives</th><th class="n">Décrochés</th><th class="n">Sans réponse</th><th class="n">Attente moyenne avant décroché</th></tr></thead>
      <tbody>${T.sort((a, b) => b.vol - a.vol).map((t, k) => `<tr class="clic" data-action="trajet" data-k="${k}"><td>${t.de}</td><td><strong>${t.vers}</strong></td><td class="n">${nb(t.vol)}</td><td class="n">${nb(t.ok)}</td><td class="n">${t.ko ? `<span class="badge ${t.ko / t.vol > .25 ? "ko" : "att"}">${nb(t.ko)}</span>` : "0"}</td><td class="n">${t.attente == null ? `Indisponible ${i("Le poste de la direction ne transmet pas l'heure de décroché.")}` : duree(t.attente)}</td></tr>`).join("")}</tbody></table></div></div>`;
  });
}
let serviceLg = "";
function pMultilingue() {
  return pilotage("multilingue", "Analyse multilingue", "Quelles langues parlent les appelants, et vers quels services sont-ils transférés ?", () => {
    const s = stats(), L = langues(s, serviceLg);
    return `<div class="carte"><div class="carte-tete"><h2>${serviceLg ? `Langues des appels transférés vers ${esc(serviceLg)}` : "Langues de tous les appels de la sélection"}</h2>
      <label class="champ" style="flex-direction:row;align-items:center;gap:8px">Service destinataire <select id="svc-lg" style="width:auto"><option value="">Tous les appels</option>${SERVICES.map(v => `<option${v.nom === serviceLg ? " selected" : ""}>${v.nom}</option>`).join("")}</select></label></div>
      <p class="discret">${serviceLg ? `Répartition recalculée sur les ${nb(L.base)} appels transférés vers ${esc(serviceLg)}.` : `Pourcentages calculés sur les ${nb(L.base)} appels de la sélection, y compris ceux dont la langue n'a pas pu être identifiée.`} ${i("La langue est détectée sur les premières secondes de la conversation. « Non identifiée » : appel trop court, silence ou qualité audio insuffisante.")}</p>
      ${barres(L.liste.map(x => ({l: x.nom, v: [x.v]})), {couleurs: ["var(--serie)"], val: r => `${nb(r.v[0])} · ${pct(r.v[0] / L.base, 1)}`})}</div>
    <div class="carte plat"><div class="carte-tete" style="padding:16px 20px"><h2>Langues étrangères par service destinataire</h2></div>
      <div class="tableau"><table class="stack"><thead><tr><th>Service</th>${LANGUES.slice(1, 5).map(l => `<th class="n">${l[0]}</th>`).join("")}<th class="n">Non identifiée</th></tr></thead><tbody>
      ${SERVICES.map(v => { const x = langues(s, v.nom); return `<tr class="clic" data-action="svc-lg" data-v="${v.nom}"><td><strong>${v.nom}</strong></td>${x.liste.slice(1, 5).map(y => `<td class="n">${pct(y.p, 1)}</td>`).join("")}<td class="n">${pct(x.liste.at(-1).p, 1)}</td></tr>`; }).join("")}
      </tbody></table></div></div>`;
  }, true);
}
const FJ = {date: "", service: "", langue: "", provenance: "", issue: "", q: ""};
function pJournal() {
  return pilotage("journal", "Journal d'appels", "Que s'est-il passé sur un appel précis ?", () => {
    const J = journal(), jours = periodeJours();
    const L = J.filter(a => (!FJ.date || iso(a.d) === FJ.date) && (!FJ.service || a.sv === FJ.service || a.dest === FJ.service) && (!FJ.langue || a.lg === FJ.langue) &&
      (!FJ.provenance || (FJ.provenance === "Chambre") === a.chambre) && (!FJ.issue || a.issue === FJ.issue) && (!FJ.q || (a.num + a.th).toLowerCase().includes(FJ.q.toLowerCase())));
    const sel = (id, lib, opts) => `<label class="champ">${lib}<select data-fj="${id}"><option value="">Tous</option>${opts.map(o => `<option${FJ[id] === o ? " selected" : ""}>${o}</option>`).join("")}</select></label>`;
    return `<div class="carte" style="padding:14px 16px"><div class="grille3" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px">
      <label class="champ">Date<select data-fj="date"><option value="">Toute la période</option>${jours.slice().reverse().map(d => `<option value="${iso(d)}"${FJ.date === iso(d) ? " selected" : ""}>${jourLong(d)}</option>`).join("")}</select></label>
      ${sel("service", "Service", SERVICES.map(s => s.nom))}${sel("langue", "Langue", LANGUES.map(l => l[0]))}${sel("provenance", "Provenance", ["Extérieur", "Chambre"])}${sel("issue", "Issue", ISSUES)}
      <label class="champ">Recherche<input type="search" data-fj="q" value="${esc(FJ.q)}" placeholder="Chambre 214, Client #a1f3…"></label></div>
      ${Object.values(FJ).some(Boolean) ? `<div><button class="btn3 petit" data-action="fj-raz">Effacer les filtres</button></div>` : ""}</div>
    <div class="carte plat"><div class="carte-tete" style="padding:14px 20px"><h2>${L.length} appels</h2><span class="discret">Cliquez sur un appel pour ouvrir sa fiche.</span></div>
      ${L.length ? `<div class="tableau"><table class="stack"><thead><tr><th>Date et heure</th><th>Appelant</th><th>Service</th><th>Langue</th><th>Issue</th><th class="n">Durée</th><th>Thème</th></tr></thead><tbody>
      ${L.slice(0, 50).map(a => `<tr class="clic" data-action="fiche" data-id="${a.id}"><td style="white-space:nowrap">${jourCourt(a.d)} · ${a.h} h ${String(a.m).padStart(2, "0")}</td><td>${a.num}</td><td>${a.sv}${a.dest ? ` → ${a.dest}` : ""}</td><td>${a.lg}</td>
        <td><span class="badge ${a.issue === "Répondu" || a.issue === "Transféré, répondu" ? "ok" : a.issue === "Abandonné" ? "neutre" : "ko"}">${a.issue}</span></td><td class="n">${a.dur ? duree(a.dur) : "—"}</td><td class="discret">${a.synthEtat === "ok" ? a.th : "—"}</td></tr>`).join("")}</tbody></table></div>` :
      vide("Aucun appel ne correspond", "Modifiez ou effacez les filtres.", `<button class="btn2" data-action="fj-raz">Effacer les filtres</button>`)}</div>
    <p class="discret">Les numéros des appelants ne sont pas conservés : « Client #a1f3 » est une empreinte qui permet de repérer les rappels.</p>`;
  });
}
function ficheAppel(id) {
  const a = journal().find(x => x.id === id); if (!a) return;
  const t0 = a.h * 3600 + a.m * 60, hm = s => `${String(Math.floor(s / 3600)).padStart(2, "0")}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  const et = [[t0, "Appel entrant", `${a.chambre ? a.num : "Depuis l'extérieur"} sur la ligne principale`, ""]];
  et.push([t0 + 1, `Sonnerie : ${a.sv}`, `Poste ${SERVICES.find(s => s.nom === a.sv).poste}`, ""]);
  if (a.issue === "Sans réponse" || a.issue === "Abandonné") et.push([t0 + a.sonnerie, a.issue === "Abandonné" ? "L'appelant raccroche pendant la sonnerie" : "Sans réponse, fin de l'appel", "", "e-ko"]);
  else {
    et.push([t0 + a.sonnerie, `Décroché par ${a.sv}`, `Après ${a.sonnerie} s de sonnerie`, "e-ok"]);
    if (a.dest) {
      const tt = t0 + a.sonnerie + Math.round(a.dur * .3);
      et.push([tt, `Transfert lancé vers ${a.dest}`, "Tentative de transfert", ""]);
      if (a.issue === "Transféré, répondu") et.push([tt + a.attenteTr, `Décroché par ${a.dest}`, `Attente après transfert : ${a.attenteTr} s`, "e-ok"]);
      else { et.push([tt + 30, `${a.dest} ne répond pas`, "Retour vers la réception", "e-ko"]); et.push([tt + 34, `Repris par ${a.sv}`, "", "e-ok"]); }
    }
    et.push([t0 + a.sonnerie + a.dur, "Fin de l'appel", `Durée de conversation : ${duree(a.dur)}`, ""]);
  }
  const synth = a.synthEtat === "ok" ? `<p>${SYNTH[a.th]}</p><p class="discret">Thème : ${a.th} · Langue : ${a.lg} · Synthèse anonymisée par Julie ${DEMO}</p>` :
    a.synthEtat === "encours" ? `<p class="discret">Synthèse en cours de production (quelques minutes après la fin de l'appel).</p>` :
    S.etat === "quota" ? `<p class="discret">Synthèse indisponible : heures d'analyse épuisées ce mois-ci.</p>` :
    a.synthEtat === "courte" ? `<p class="discret">Pas de synthèse : appel trop court (moins de 20 secondes).</p>` : `<p class="discret">Pas de synthèse : l'appel n'a pas été décroché.</p>`;
  fenetre({tiroir: true, titre: `Appel du ${jourCourt(a.d)} à ${a.h} h ${String(a.m).padStart(2, "0")}`, corps: `
    <div class="ligne"><span class="badge ${a.issue.includes("répondu") || a.issue === "Répondu" ? "ok" : "ko"}">${a.issue}</span><span class="badge neutre">${a.chambre ? "Chambre" : "Extérieur"}</span><span class="badge neutre">${a.lg}</span></div>
    <dl class="def"><dt>Appelant</dt><dd>${a.num}</dd><dt>Date</dt><dd>${jourLong(a.d)}</dd><dt>Heure</dt><dd>${a.h} h ${String(a.m).padStart(2, "0")}</dd><dt>Durée</dt><dd>${a.dur ? duree(a.dur) : "—"}</dd><dt>Sonnerie avant réponse</dt><dd>${a.issue === "Sans réponse" || a.issue === "Abandonné" ? "—" : a.sonnerie + " s"}</dd><dt>Référence</dt><dd>${a.id}</dd></dl>
    <h3>Synthèse</h3>${synth}
    <h3>Parcours de l'appel</h3><ol class="parcours">${et.map(([t, l, d, c]) => `<li class="${c}"><span class="h">${hm(t)}</span><span class="pt"></span><span><strong>${l}</strong>${d ? `<br><span class="discret">${d}</span>` : ""}</span></li>`).join("")}</ol>`,
    pied: `<button class="btn2" data-fermer>Fermer</button>${aboInactif() ? "" : `<button class="btn" data-action="analyser-appel" data-id="${a.id}">Analyser cet appel avec Julie</button>`}`});
}

// ------------------------------------------------------------------ rapports Julie
let conv = null;   // analyse en cours : {id, periode, msgs:[{qui, html}], docs:[]}
const EXEMPLES = ["Quels services ont reçu le plus de transferts sans réponse cette semaine ?", "À quelles heures manque-t-on le plus d'appels ?",
  "Quelles demandes reviennent le plus depuis les chambres ?", "Les appels en anglais sont-ils aussi bien pris en charge que les autres ?"];
function reponseJulie(q) {
  const s = stats(), ql = q.toLowerCase(), T = trajets(s).sort((a, b) => b.ko - a.ko), sv = parService(s).sort((a, b) => b.man / b.recus - a.man / a.recus);
  if (ql.includes("transfert")) return `<p>Sur la période, <strong>${nb(T.reduce((a, t) => a + t.ko, 0))} transferts sont restés sans réponse</strong>, soit ${pct(T.reduce((a, t) => a + t.ko, 0) / T.reduce((a, t) => a + t.vol, 0), 1)} des tentatives.</p>
    <ul>${T.slice(0, 3).map(t => `<li><strong>${t.vers}</strong> (depuis ${t.de}) : ${nb(t.ko)} sans réponse sur ${nb(t.vol)} tentatives</li>`).join("")}</ul>
    <p>Les transferts vers le Spa échouent surtout entre 12 h et 14 h, quand le poste n'est pas couvert. Piste : renvoyer le poste du Spa vers la réception sur ce créneau.</p>`;
  if (ql.includes("heure") || ql.includes("manqu")) return `<p>Les appels manqués se concentrent sur <strong>deux créneaux</strong> : 12 h – 14 h (${pct(.31)} des manqués) et 19 h – 21 h (${pct(.22)}).</p>
    <ul><li>${sv[0].nom} est le service le moins joignable : ${pct(sv[0].man / sv[0].recus)} d'appels manqués.</li><li>Le samedi matin, le délai avant réponse double (${duree(s.delai * 2)}).</li></ul><p>Je peux détailler un créneau ou un service si vous le souhaitez.</p>`;
  if (ql.includes("chambre")) return `<p>Depuis les chambres, les trois demandes les plus fréquentes sont :</p><ol><li>Room service et demandes en chambre (${pct(.23)})</li><li>Arrivée et départ, dont le départ tardif (${pct(.15)})</li><li>Réclamations techniques : chauffage, climatisation, télévision (${pct(.12)})</li></ol>
    <p>Les réclamations ont augmenté de 18 % par rapport à la période précédente, surtout au 2e étage.</p>`;
  return `<p>Les appels en anglais représentent <strong>${pct(.22)}</strong> des appels. Leur taux de décroché est comparable (${pct(s.taux - .01, 1)}), mais ils sont <strong>transférés deux fois plus souvent</strong>, principalement vers la conciergerie et le spa.</p>
    <p>Le soir après 20 h, ${pct(.34)} des appels en anglais transférés restent sans réponse.</p>`;
}
const OP = "Données et réponses simulées pour la maquette.";
function pAnalyse(id) {
  if (id && (!conv || conv.id !== id)) {
    const a = ANALYSES.find(x => x.id === id); if (!a) return pIntrouvable();
    conv = {id, periode: a.periode, msgs: [{qui: "moi", html: esc(a.q)}, {qui: "julie", html: reponseJulie(a.q)}], docs: a.docs.slice(), date: a.date, auteur: a.auteur};
    if (a.suivis) conv.msgs.push({qui: "moi", html: "Peux-tu détailler par jour de la semaine ?"}, {qui: "julie", html: "<p>Le samedi concentre 27 % des transferts sans réponse, contre 11 % en moyenne les autres jours. Le dimanche est le jour le plus calme.</p>"});
  }
  if (!id && conv && conv.id && ANALYSES.find(a => a.id === conv.id && !a.neuve)) conv = null;
  const reste = Math.max(0, quotaH() - (S.abo.startsWith("essai") ? 2.4 : ABO.conso));
  const bloque = S.etat === "quota";
  const tete = id ? entete(esc(ANALYSES.find(a => a.id === id).q), `Analyse du ${jourLong(conv.date)} par ${esc(conv.auteur)} · période étudiée : ${esc(conv.periode)}`, `<a class="btn2 petit" href="#historique">← Historique</a>`)
    : entete("Nouvelle analyse", "Posez une question à Julie sur votre activité téléphonique.", `<span class="discret">Il reste <strong>${heures(reste)}</strong> d'analyse ${S.abo.startsWith("essai") ? "sur votre essai" : "ce mois-ci"} ${i("Chaque réponse de Julie consomme quelques minutes d'analyse. Les statistiques, elles, sont illimitées.")}</span>`);
  if (S.etat === "chargement") return tete + squelette(1);
  if (S.etat === "erreur") return tete + erreurBloc();
  if (bloque) return tete + quotaBloc("La nouvelle analyse");
  const fil = conv && conv.msgs.length ? `<div class="bulles" id="fil">${conv.msgs.map(m => `<div class="msg ${m.qui}"><span class="qui">${m.qui === "moi" ? "Vous" : "Julie"}</span>${m.html}</div>`).join("")}
      ${conv.attente ? `<div class="msg julie"><span class="qui">Julie</span><p class="discret">Julie analyse les appels de la période…</p><div class="squelette" style="height:14px;width:70%"></div><div class="squelette" style="height:14px;width:50%"></div></div>` : ""}</div>
      ${conv.docs.length ? `<div class="carte" style="padding:14px 16px"><h3>Documents de cette analyse</h3>${conv.docs.map(d => { const x = DOCS.find(y => y.id === d); return `<div class="ligne"><span class="pousse">📄 ${esc(x.titre)}</span><button class="btn3 petit" data-action="doc-ouvrir" data-id="${x.id}">Ouvrir</button><button class="btn3 petit" data-action="doc-dl" data-id="${x.id}">Télécharger</button></div>`; }).join("")}</div>` : ""}
      <div class="carte" style="padding:14px 16px"><label class="champ">Préciser votre demande<textarea id="suite" placeholder="Par exemple : et le week-end uniquement ?" style="min-height:64px"></textarea></label>
      <div class="ligne"><span class="discret pousse">${DEMO} ${OP}</span><button class="btn2" data-action="generer" ${conv.attente ? "disabled" : ""}>Générer un document</button><button class="btn" data-action="envoyer-suite" ${conv.attente ? "disabled" : ""}>Envoyer</button></div></div>` : "";
  if (id) return tete + fil;
  return tete + `<div class="carte"><div class="bandeau-periode" style="border:0;padding:0">
      <span><strong>Période :</strong> ${libellePeriode()}</span><a class="btn3 petit" href="#vue-ensemble">Changer depuis le pilotage</a><span class="pousse"></span><span class="discret">Établissement : ${esc(HOTELS[S.hotel].nom)}</span></div>
    ${conv && conv.msgs.length ? "" : `<label class="champ">Que souhaitez-vous analyser ?<textarea id="question" placeholder="Quels services ont reçu le plus de transferts sans réponse cette semaine ?"></textarea></label>
    <div class="puces">${EXEMPLES.map(e => `<button data-action="exemple">${esc(e)}</button>`).join("")}</div>
    <div class="ligne"><span class="discret pousse">${DEMO} ${OP}</span><button class="btn" data-action="lancer">${ICO.julie} Lancer l'analyse</button></div>`}
    ${conv && conv.msgs.length ? `<div class="ligne"><span class="pousse"></span><button class="btn2 petit" data-action="nouvelle">Nouvelle question</button></div>` : ""}</div>` + fil;
}
function envoyer(q) {
  q = q.trim(); if (!q) return toast("Écrivez votre question avant de lancer l'analyse.");
  if (!conv) {
    const id = Math.max(...ANALYSES.map(a => a.id)) + 1;
    conv = {id, periode: libellePeriode().replace(/ · \d+ jours$/, ""), msgs: [], docs: [], date: new Date(), auteur: MOI.nom};
    ANALYSES.unshift({id, date: conv.date, auteur: MOI.nom, periode: conv.periode, q, suivis: 0, docs: conv.docs, neuve: true});
  } else { const a = ANALYSES.find(x => x.id === conv.id); a && a.suivis++; }
  conv.msgs.push({qui: "moi", html: esc(q)}); conv.attente = true; rendre();
  setTimeout(() => { conv.attente = false; conv.msgs.push({qui: "julie", html: reponseJulie(q)}); rendre(); const f = $("#fil"); f && f.lastElementChild.scrollIntoView({behavior: "smooth", block: "nearest"}); }, 1400);
}
function generer() {
  const q = conv.msgs[0].html.replace(/&[^;]+;/g, "'");
  fenetre({titre: "Générer un document", corps: `<label class="champ">Titre<input type="text" id="dtitre" value="${esc(q.length > 70 ? q.slice(0, 67) + "…" : q)}"></label>
    <label class="champ">Format<select id="dformat"><option>PDF</option><option>Word (.docx)</option></select></label>
    <fieldset style="border:0;padding:0;margin:0;display:flex;flex-direction:column;gap:4px"><legend class="discret" style="margin-bottom:6px">Contenu</legend>
    <label class="case"><input type="checkbox" checked> Réponses de Julie et échanges</label><label class="case"><input type="checkbox" checked> Graphiques de la période</label><label class="case"><input type="checkbox"> Liste des appels cités</label></fieldset>
    <p class="discret">Le document reprend la période ${esc(conv.periode)} et reste lié à cette analyse.</p>`,
    pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Générer</button>`,
    ouvert: v => $("#ok", v).onclick = () => {
      const d = {id: Math.max(...DOCS.map(x => x.id)) + 1, titre: $("#dtitre").value || "Rapport Julie", date: new Date(), periode: conv.periode, analyse: conv.id, etat: "encours"};
      DOCS.unshift(d); conv.docs.push(d.id); fermerFenetre(); rendre(); toast("Génération du document en cours…");
      setTimeout(() => { d.etat = "pret"; NOTIFS.unshift({t: "Document prêt", d: `« ${d.titre} » peut être ouvert.`, quand: "À l'instant", lien: "documents", lu: false}); rendre();
        fenetre({titre: "Document prêt", corps: `<p><strong>${esc(d.titre)}</strong> est prêt. Il est aussi rangé dans Documents générés.</p>`, pied: `<button class="btn2" data-action="doc-dl" data-id="${d.id}">Télécharger</button><button class="btn" data-action="doc-ouvrir" data-id="${d.id}">Ouvrir</button>`}); }, 1800);
    }});
}
function apercu(id) {
  const d = DOCS.find(x => x.id === id), a = ANALYSES.find(x => x.id === d.analyse);
  fenetre({large: true, titre: esc(d.titre), corps: `<div style="border:1px solid var(--bord);border-radius:8px;padding:clamp(18px,4vw,40px);display:flex;flex-direction:column;gap:14px;background:#fff">
    <div class="ligne"><span class="logo">${ICO.logo} Julie AI</span><span class="pousse"></span><span class="discret">${esc(HOTELS[S.hotel].nom)} · ${esc(d.periode)}</span></div>
    <h1 style="font-size:24px">${esc(d.titre)}</h1><p class="discret">Généré le ${jourLong(d.date)} à partir de l'analyse : « ${a ? esc(a.q) : ""} »</p>
    <h3>Synthèse</h3>${a ? reponseJulie(a.q) : ""}<h3>Activité de la période</h3>${courbe(stats().jours.map(j => j.recus), stats().jours.map(j => j.dec), stats().jours.map(j => jourCourt(j.d)))}
    <p class="discret">${DEMO} Aperçu simulé du document.</p></div>`,
    pied: `${a ? `<a class="btn2" href="#analyse-${a.id}" data-fermer>Voir l'analyse d'origine</a>` : ""}<button class="btn" data-action="doc-dl" data-id="${d.id}">Télécharger</button>`});
}
function pHistorique() {
  const t = entete("Historique des analyses", "Retrouvez chaque question posée à Julie, sa réponse et ses documents.", `<a class="btn" href="#analyse" data-action="nouvelle">${ICO.julie} Nouvelle analyse</a>`);
  if (S.etat === "premier") return t + `<div class="carte">${vide("Aucune analyse pour l'instant", "Vos analyses avec Julie apparaîtront ici, avec la question, la période et les documents produits.", `<a class="btn" href="#analyse">Lancer une première analyse</a>`)}</div>`;
  if (S.etat === "chargement") return t + squelette(1);
  return t + `<div class="carte plat"><div class="tableau"><table class="stack"><thead><tr><th>Date</th><th>Question initiale</th><th>Période étudiée</th><th>Auteur</th><th class="n">Échanges</th><th class="n">Documents</th></tr></thead><tbody>
    ${ANALYSES.map(a => `<tr class="clic" data-action="ouvrir-analyse" data-id="${a.id}"><td style="white-space:nowrap">${jourCourt(a.date)} ${a.date.getFullYear()}</td><td><strong>${esc(a.q)}</strong></td><td>${esc(a.periode)}</td><td>${esc(a.auteur)}</td><td class="n">${1 + a.suivis}</td><td class="n">${a.docs.length || "—"}</td></tr>`).join("")}
    </tbody></table></div></div><p class="discret">${DEMO} Historique simulé.</p>`;
}
function pDocuments() {
  const t = entete("Documents générés", "Tous les documents produits par vos analyses.");
  if (S.etat === "premier") return t + `<div class="carte">${vide("Aucun document", "Depuis une analyse, cliquez sur « Générer un document » : il sera rangé ici.", `<a class="btn" href="#analyse">Nouvelle analyse</a>`)}</div>`;
  if (S.etat === "chargement") return t + squelette(1);
  return t + `<div class="carte plat"><div class="tableau"><table class="stack"><thead><tr><th>Titre</th><th>Date</th><th>Période couverte</th><th>Analyse d'origine</th><th></th></tr></thead><tbody>
    ${DOCS.map(d => { const a = ANALYSES.find(x => x.id === d.analyse); return `<tr><td><strong>${esc(d.titre)}</strong></td><td style="white-space:nowrap">${jourCourt(d.date)} ${d.date.getFullYear()}</td><td>${esc(d.periode)}</td><td>${a ? `<a href="#analyse-${a.id}">${esc(a.q.length > 48 ? a.q.slice(0, 46) + "…" : a.q)}</a>` : "—"}</td>
      <td style="white-space:nowrap">${d.etat === "pret" ? `<button class="btn3 petit" data-action="doc-ouvrir" data-id="${d.id}">Ouvrir</button><button class="btn3 petit" data-action="doc-dl" data-id="${d.id}">Télécharger</button>` : d.etat === "echec" ? `<span class="badge ko">Échec</span> <button class="btn3 petit" data-action="doc-reessayer" data-id="${d.id}">Réessayer</button>` : `<span class="badge att">En cours de génération</span>`}</td></tr>`; }).join("")}
    </tbody></table></div></div><p class="discret">${DEMO} Documents simulés ; le téléchargement n'est pas actif dans la maquette.</p>`;
}

// ------------------------------------------------------------------ gestion
const ETAB = {nom: "Ki Space", raison: "KI SPACE HOTELLERIE SAS", siret: "912 345 678 00021", adresse: "12 quai de Rive-Neuve, 13007 Marseille", contact: "Sophie Laurent", emailFact: "compta@kispace-hotel.fr", tva: "FR41912345678"};
function pEtablissement() {
  const ro = !estAdmin(), dis = ro ? "disabled" : "", incomplet = S.etat === "premier";
  const champ = (id, lib, v, fact) => `<label class="champ">${lib}<input type="text" id="e-${id}" value="${incomplet && fact ? "" : esc(v)}" ${ro && !(fact && peutFacturer()) ? "disabled" : ""}></label>`;
  return entete("Établissement", "Informations communes à tout l'établissement, réutilisées sur les factures.") +
    (incomplet ? `<div class="alerte att"><span class="pousse"><strong>Fiche à compléter avant la première facture :</strong> raison sociale, SIRET et contact de facturation.</span></div>` : "") +
    (ro ? `<div class="alerte info">Vous consultez cette fiche. Seuls les administrateurs peuvent la modifier${peutFacturer() ? " ; vous pouvez modifier le contact de facturation" : ""}.</div>` : "") +
    `<div class="grille2"><div class="carte"><h2>Profil entreprise</h2>
      ${champ("nom", "Nom commercial", ETAB.nom)}${champ("raison", "Raison sociale", ETAB.raison, 1)}
      <label class="champ">SIRET<span class="ligne"><input type="text" value="${incomplet ? "" : ETAB.siret}" ${dis} style="flex:1"><span class="badge ok">Vérifié dans l'annuaire Sirene</span></span></label>
      ${champ("adr", "Adresse", ETAB.adresse)}${champ("tva", "N° de TVA intracommunautaire", ETAB.tva, 1)}</div>
    <div class="pile"><div class="carte"><h2>Contact de facturation</h2>${champ("contact", "Nom", ETAB.contact, 1)}${champ("emailf", "E-mail de réception des factures", ETAB.emailFact, 1)}
      <p class="discret">Ces coordonnées figurent sur chaque facture.</p></div>
      <div class="carte"><div class="carte-tete"><h2>Connexion téléphonique</h2><span class="badge ${S.etat === "premier" ? "att" : S.etat === "sync" ? "ko" : "ok"}">${S.etat === "premier" ? "Non connectée" : S.etat === "sync" ? "À vérifier" : "Opérationnelle"}</span></div>
      <p class="discret">Yeastar P-Series · 2 lignes, 6 services rattachés.</p><a href="#integrations">Voir les intégrations →</a></div></div></div>
    <div class="carte"><div class="carte-tete"><h2>Services de l'hôtel</h2>${estAdmin() ? `<button class="btn2 petit" data-action="service-ajout">Ajouter un service</button>` : ""}</div>
      <p class="discret">Les services regroupent les postes téléphoniques ; ils servent aux statistiques par service et aux transferts.</p>
      <div class="tableau"><table class="stack"><thead><tr><th>Service</th><th>Postes rattachés</th><th></th></tr></thead><tbody>
      ${SERVICES.map((s, k) => `<tr><td><strong>${esc(s.nom)}</strong></td><td>${s.poste}${k === 0 ? ", 202" : ""}</td><td class="n">${estAdmin() ? `<button class="btn3 petit" data-action="service-renommer" data-k="${k}">Renommer</button>` : ""}</td></tr>`).join("")}</tbody></table></div></div>
    ${ro ? "" : `<div class="ligne"><span class="pousse discret">${DEMO} Enregistrement simulé.</span><button class="btn" data-action="enregistrer">Enregistrer</button></div>`}`;
}
function pIntegrations() {
  const aucune = S.etat === "premier", admin = estAdmin() || estPresta();
  const t = entete("Intégrations", "Les systèmes connectés à Julie et l'état de leur synchronisation.", admin ? `<div class="ligne"><button class="btn2" data-action="demande-integ">Demander une intégration</button>${estAdmin() ? `<button class="btn2" data-action="inviter-presta">Inviter mon prestataire</button>` : ""}</div>` : "");
  if (aucune) return t + `<div class="carte">${vide("Aucune connexion pour l'instant", "Connectez votre standard pour que Julie récupère vos appels toutes les 5 minutes. Vous pouvez le faire vous-même ou le confier à votre prestataire téléphonique.",
    admin ? `<div class="ligne" style="justify-content:center"><button class="btn" data-action="connecter-yeastar">Je connecte mon standard Yeastar</button><button class="btn2" data-action="inviter-presta">J'invite mon prestataire</button></div>` : `<span class="discret">Un administrateur peut lancer la connexion.</span>`)}</div>`;
  const sync = S.etat === "sync";
  return t + `<div class="grille2">
    <div class="carte"><div class="carte-tete"><h2>Yeastar · Ki Space</h2><span class="badge ${sync ? "ko" : "ok"}">${sync ? "À vérifier" : "Opérationnelle"}</span></div>
      <dl class="def"><dt>Système</dt><dd>Yeastar P560 · API OpenAPI v2</dd><dt>Lignes rattachées</dt><dd>04 91 00 00 10 (principale), 04 91 00 00 11 (réservations)</dd><dt>Services</dt><dd>${SERVICES.map(s => s.nom).join(", ")}</dd>
      <dt>Dernière synchronisation réussie</dt><dd>${sync ? "Aujourd'hui à 2 h 45 (il y a 2 h 10)" : "Aujourd'hui à 4 h 55 (il y a 3 min)"}</dd><dt>Installée par</dt><dd>TelSud Solutions, le 14 oct. 2026</dd></dl>
      ${sync ? `<div class="alerte ko">Le standard refuse la connexion (code 20004 : identifiants révoqués). Votre prestataire a été prévenu par e-mail.</div>` : ""}
      <div class="ligne"><button class="btn2 petit" data-action="detail-integ">Voir le détail</button>${admin ? `<button class="btn3 petit" data-action="sync-maintenant">Synchroniser maintenant</button>` : ""}</div></div>
    <div class="carte"><div class="carte-tete"><h2>Ligne directe du restaurant (SIP)</h2><span class="badge att">En attente</span></div>
      <dl class="def"><dt>Système</dt><dd>Trunk SIP Orange Business</dd><dt>Lignes</dt><dd>04 91 00 00 20</dd><dt>Dernière synchronisation</dt><dd>Jamais</dd><dt>Demande</dt><dd><a href="#support">SUP-1043</a>, en cours de traitement</dd></dl></div></div>
    <p class="discret">${DEMO} Les opérations de cette page sont simulées. L'assistant de connexion Yeastar réel est déjà en ligne sur la plateforme.</p>`;
}
function assistantYeastar(etape = 1) {
  const E = ["Type de standard", "Autorisation", "Numéros et postes", "Vérification"];
  const corps = {
    1: `<div class="pile" style="gap:10px"><label class="case" style="border:2px solid var(--accent);border-radius:10px;padding:12px"><input type="radio" name="t" checked> <span><strong>Mon propre standard Yeastar</strong><br><span class="discret">P-Series ou S-Series installé dans l'hôtel ou dans le cloud.</span></span></label>
       <label class="case" style="border:1px solid var(--bord);border-radius:10px;padding:12px"><input type="radio" name="t"> <span><strong>Standard partagé par mon prestataire</strong><br><span class="discret">Plusieurs clients sur le même PBX : vous choisirez vos numéros.</span></span></label></div>`,
    2: `<label class="champ">Adresse du standard<input type="text" value="kispace.ras.yeastar.com"></label><label class="champ">Client ID<input type="text" value="jul_7f2c…"></label><label class="champ">Client Secret<input type="password" value="secret"></label><p class="discret">Ces informations se créent dans Yeastar : Intégrations › API.</p>`,
    3: `<p>Sélectionnez ce qui appartient à ${esc(HOTELS[S.hotel].nom)}.</p>${["04 91 00 00 10", "04 91 00 00 11"].map(n => `<label class="case"><input type="checkbox" checked> Numéro ${n}</label>`).join("")}${SERVICES.map(s => `<label class="case"><input type="checkbox" checked> Poste ${s.poste} · ${s.nom}</label>`).join("")}`,
    4: `<ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:6px"><li>✓ Connexion à l'API</li><li>✓ Lecture du journal des appels</li><li>✓ Enregistrements accessibles</li></ul><div class="alerte ok">Tout est prêt. Les premiers appels apparaîtront dans les 5 minutes.</div>`};
  fenetre({titre: "Connecter un standard Yeastar", corps: `<ol class="etapes">${E.map((e, k) => `<li class="${k + 1 < etape ? "fait" : k + 1 === etape ? "cours" : ""}">${k + 1}. ${e}</li>`).join("")}</ol>${corps[etape]}<p class="discret">${DEMO} Assistant simulé.</p>`,
    pied: `${etape > 1 ? `<button class="btn2" id="prec">Précédent</button>` : `<button class="btn2" data-fermer>Annuler</button>`}<button class="btn" id="suiv">${etape < 4 ? "Continuer" : "Terminer"}</button>`,
    ouvert: v => { $("#suiv", v).onclick = () => { if (etape < 4) assistantYeastar(etape + 1); else { fermerFenetre(); S.etat = "normal"; rendre(); toast("Standard connecté. Collecte toutes les 5 minutes."); } };
      const p = $("#prec", v); p && (p.onclick = () => assistantYeastar(etape - 1)); }});
}
function pEquipe() {
  return entete("Équipe et accès", "Qui peut voir et gérer l'espace de l'établissement.", `<button class="btn" data-action="inviter">Inviter une personne</button>`) +
    `<div class="carte plat"><div class="carte-tete" style="padding:16px 20px"><h2>Membres (${MEMBRES.length})</h2></div><div class="tableau"><table class="stack"><thead><tr><th>Nom</th><th>E-mail</th><th>Rôle</th><th>Facturation</th><th>Dernière connexion</th><th></th></tr></thead><tbody>
    ${MEMBRES.map((m, k) => `<tr><td><strong>${esc(m.nom)}</strong>${m.moi ? ' <span class="badge neutre">vous</span>' : ""}</td><td>${esc(m.email)}</td><td>${m.role}</td><td>${m.fact ? '<span class="badge ok">Oui</span>' : "—"}</td><td>${m.vu}</td>
      <td class="n" style="white-space:nowrap">${m.moi ? `<span class="discret" title="Au moins un administrateur doit rester">Seul administrateur</span>` : `<button class="btn3 petit" data-action="droits" data-k="${k}">Modifier les droits</button><button class="btn3 petit" style="color:var(--ko)" data-action="retirer" data-k="${k}">Retirer</button>`}</td></tr>`).join("")}</tbody></table></div></div>
    <div class="carte plat"><div class="carte-tete" style="padding:16px 20px"><h2>Invitations en attente (${INVITS.length})</h2></div>${INVITS.length ? `<div class="tableau"><table class="stack"><thead><tr><th>E-mail</th><th>Rôle proposé</th><th>Envoyée</th><th>Expire</th><th></th></tr></thead><tbody>
    ${INVITS.map((v, k) => `<tr><td>${esc(v.email)}</td><td>${v.role}${v.fact ? " + Facturation" : ""}</td><td>${v.envoi}</td><td>${v.expire}</td><td class="n" style="white-space:nowrap"><button class="btn3 petit" data-action="relancer" data-k="${k}">Renvoyer</button><button class="btn3 petit" data-action="annuler-inv" data-k="${k}">Annuler</button></td></tr>`).join("")}</tbody></table></div>` : `<p class="discret" style="padding:0 20px 16px">Aucune invitation en attente.</p>`}</div>
    <div class="carte plat"><div class="carte-tete" style="padding:16px 20px"><h2>Prestataires ayant accès</h2><span class="discret">Accès technique limité aux intégrations</span></div><div class="tableau"><table class="stack"><thead><tr><th>Société</th><th>Contact</th><th>Depuis</th><th>Accès</th><th></th></tr></thead><tbody>
    ${PRESTAS.map((p, k) => `<tr><td><strong>${p.nom}</strong></td><td>${p.contact}</td><td>${p.depuis}</td><td>${p.role}</td><td class="n"><button class="btn3 petit" style="color:var(--ko)" data-action="retirer-presta" data-k="${k}">Retirer l'accès</button></td></tr>`).join("")}</tbody></table></div></div>
    <div class="carte"><h2>Les rôles</h2><dl class="def"><dt>Administration</dt><dd>Tout voir et tout gérer : fiche établissement, intégrations, équipe.</dd><dt>Consultation</dt><dd>Voir le pilotage, le journal, lancer des analyses avec Julie et lire les documents.</dd><dt>Intégration</dt><dd>Pour le prestataire téléphonique : uniquement les intégrations, sans statistiques ni conversations.</dd><dt>+ Facturation</dt><dd>Droit à ajouter à un membre : accès à Paiement et abonnement.</dd></dl></div>
    <p class="discret">${DEMO} Membres et invitations simulés ; aucun e-mail n'est envoyé.</p>`;
}
function formMembre(m) {
  return `${m ? `<p><strong>${esc(m.nom)}</strong> · ${esc(m.email)}</p>` : `<label class="champ">E-mail<input type="email" id="m-email" placeholder="prenom.nom@hotel.fr"></label>`}
    <fieldset style="border:0;padding:0;margin:0;display:flex;flex-direction:column;gap:6px"><legend class="discret" style="margin-bottom:6px">Rôle</legend>
    ${["Administration", "Consultation"].map(r => `<label class="case"><input type="radio" name="m-role" value="${r}" ${(m ? m.role : "Consultation") === r ? "checked" : ""}> ${r}</label>`).join("")}</fieldset>
    <label class="case"><input type="checkbox" id="m-fact" ${m && m.fact ? "checked" : ""}> Droit Facturation (accès à Paiement et abonnement)</label>`;
}
function pProfil() {
  return entete("Mon profil", "Vos informations personnelles et vos paramètres de connexion.") + `<div class="grille2">
    <div class="carte"><h2>Identité</h2><label class="champ">Nom<input type="text" value="${MOI.nom}"></label>
      <label class="champ">E-mail<span class="ligne"><input type="email" value="${MOI.email}" disabled style="flex:1"><button class="btn2 petit" data-action="changer-email">Changer</button></span></label>
      <dl class="def"><dt>Rôle</dt><dd>${({administration: "Administration", consultation: "Consultation", integration: "Intégration"})[S.role]}${peutFacturer() ? " + Facturation" : ""}</dd><dt>Établissement</dt><dd>${estPresta() ? "TelSud Solutions" : `<a href="#etablissement">${esc(HOTELS[S.hotel].nom)}</a>`}</dd></dl></div>
    <div class="carte"><h2>Connexion et sécurité</h2><label class="champ">Nouveau mot de passe<input type="password" placeholder="Au moins 10 caractères"></label>
      <label class="case"><input type="checkbox" checked> Me permettre de recevoir un lien de connexion par e-mail</label>
      <div class="ligne"><button class="btn2" data-action="enregistrer">Changer le mot de passe</button></div>
      <p class="discret">Connecté sur 2 appareils.</p><div><button class="btn3" data-action="deco-partout">Se déconnecter de tous les appareils</button></div></div>
    <div class="carte"><h2>Notifications par e-mail</h2>
      ${["Document prêt", "Synchronisation en échec", "Résumé hebdomadaire de l'activité", "Réponse du support", ...(peutFacturer() ? ["Factures et fin d'essai"] : [])].map((n, k) => `<label class="case"><input type="checkbox" ${k !== 2 ? "checked" : ""}> ${n}</label>`).join("")}</div></div>
    <div class="ligne"><span class="pousse discret">${DEMO} Enregistrement simulé.</span><button class="btn" data-action="enregistrer">Enregistrer</button></div>`;
}
let ongletAbo = "abo";
function pAbonnement() {
  const F = FORMULES.find(f => f.id === ABO.formule), essai = S.abo.startsWith("essai"), exp = S.abo === "expire";
  const O = [["abo", "Mon abonnement"], ["formules", "Formules"], ["moyen", "Moyen de paiement"], ["factures", "Factures"]];
  const conso = essai ? 2.4 : ABO.conso, quota = quotaH();
  let c = "";
  if (ongletAbo === "abo") c = exp ? `<div class="carte"><div class="carte-tete"><h2>Abonnement terminé le 28 novembre 2026</h2><span class="badge ko">Accès suspendu</span></div>
      <p>L'accès à l'espace est suspendu, sauf cette page. <strong>Le paiement réactive tout immédiatement</strong>, avec l'historique intact.</p>
      <dl class="def"><dt>Vos données</dt><dd>Conservées jusqu'au <strong>26 février 2027</strong> (90 jours), puis supprimées. Vous serez prévenu par e-mail 30 jours et 7 jours avant.</dd>
      <dt>Export</dt><dd>Vos données restent exportables pendant ces 90 jours, depuis la page <a href="#export">Exporter mes données</a>.</dd><dt>Factures</dt><dd>Conservées 10 ans, toujours téléchargeables.</dd></dl>
      <div class="ligne"><button class="btn" data-action="onglet-abo" data-o="formules">Choisir une formule</button><a class="btn2" href="#export">Exporter mes données</a></div></div>`
    : `<div class="grille2"><div class="carte"><div class="carte-tete"><h2>${essai ? "Essai gratuit" : `Formule ${F.nom}`}</h2>
      <span class="badge ${essai ? "info" : S.abo === "retard" ? "ko" : "ok"}">${essai ? "Essai en cours" : S.abo === "retard" ? "Paiement en retard" : "Actif"}</span></div>
      <dl class="def">${essai ? `<dt>Fin de l'essai</dt><dd>${S.abo === "essai3" ? "8" : "14"} décembre 2026 (${S.abo === "essai3" ? 3 : 9} jours restants)</dd><dt>Montant</dt><dd>Gratuit, sans carte bancaire</dd><dt>Ensuite</dt><dd>Choisissez une formule pour continuer. Sans formule, l'accès est suspendu (sauf cette page).</dd>`
        : `<dt>Montant</dt><dd>${euros(F.prix)} HT / mois (${euros(F.prix * 1.2)} TTC)</dd><dt>Périodicité</dt><dd>Mensuelle</dd><dt>Prochaine échéance</dt><dd>1er janvier 2027</dd><dt>Client depuis</dt><dd>Septembre 2026</dd>`}</dl>
      <div class="ligne">${essai ? `<button class="btn" data-action="onglet-abo" data-o="formules">Choisir une formule</button>` : `<button class="btn2" data-action="onglet-abo" data-o="formules">Changer de formule</button><button class="btn3" style="color:var(--ko)" data-action="resilier">Résilier</button>`}</div></div>
      <div class="carte"><div class="carte-tete"><h2>Heures d'analyse</h2>${i("Les heures couvrent la transcription et la synthèse des conversations par Julie. Les statistiques téléphoniques sont illimitées.")}</div>
      <div class="ligne"><span class="tuile" style="border:0;padding:0"><span class="val">${heures(S.etat === "quota" ? quota : conso)}</span><span class="lib">sur ${quota} h incluses ${essai ? "dans l'essai" : "en décembre"}</span></span></div>
      <div class="jauge"><i style="width:${Math.min(100, (S.etat === "quota" ? quota : conso) / quota * 100)}%;${S.etat === "quota" ? "background:var(--ko)" : ""}"></i></div>
      <p class="discret">${essai ? "L'essai comprend 5 h d'analyse." : `Au-delà : 0,50 € HT par heure supplémentaire, si vous l'autorisez. Remise à zéro le 1er janvier.`}</p>
      <label class="case"><input type="checkbox" ${essai ? "disabled" : ""}> Autoriser les heures supplémentaires au-delà du forfait</label></div></div>
      <div class="carte"><h2>Conservation des données</h2><dl class="def"><dt>Statistiques et synthèses</dt><dd>Conservées sans limite pendant l'abonnement</dd><dt>Journal détaillé des appels</dt><dd>12 mois glissants, puis l'appelant est anonymisé</dd><dt>Après la fin de l'abonnement</dt><dd>Données supprimées au bout de 90 jours (avertissements à J-30 et J-7)</dd><dt>Factures</dt><dd>Conservées 10 ans</dd></dl></div>`;
  if (ongletAbo === "formules") c = `<div class="ligne"><div class="segment"><button class="actif">Mensuel</button><button data-action="toast" data-t="Tarifs annuels à définir.">Annuel</button></div><span class="discret">Prix hors taxes. Statistiques illimitées et conservées dans toutes les formules.</span></div>
    <div class="formules">${FORMULES.map(f => `<div class="formule${!essai && !exp && f.id === ABO.formule ? " actuelle" : ""}">${!essai && !exp && f.id === ABO.formule ? '<span class="badge ok" style="align-self:flex-start">Formule actuelle</span>' : ""}<h3>${f.nom}</h3><span class="discret">${f.pour}</span>
      <span class="prix">${f.prix} € <small>HT / mois</small></span><ul><li><strong>${f.h} h</strong> d'analyse IA par mois</li><li>Statistiques et journal illimités</li><li>Rapports Julie et documents</li><li>Heure supplémentaire : 0,50 €</li></ul>
      ${!essai && !exp && f.id === ABO.formule ? "" : `<button class="btn${f.id === "pro" ? "" : "2"}" data-action="choisir" data-f="${f.id}" style="margin-top:auto">${essai || exp ? "Choisir" : f.prix > F.prix ? "Passer à cette formule" : "Descendre à cette formule"}</button>`}</div>`).join("")}
      <div class="formule"><h3>Collectivités</h3><span class="discret">Mairies, offices de tourisme, établissements publics</span><span class="prix" style="font-size:22px">Sur devis</span><ul><li>Volume d'heures adapté</li><li>Paiement par virement ou mandat administratif</li><li>Factures déposées sur Chorus Pro</li></ul><button class="btn2" data-action="devis" style="margin-top:auto">Demander un devis</button></div></div>
    <p class="discret">${DEMO} Tarifs indicatifs, encore à définir.</p>`;
  if (ongletAbo === "moyen") c = `<div class="carte"><h2>Moyen de paiement</h2>${essai ? `<p class="discret">Aucun moyen de paiement enregistré pendant l'essai.</p>` : `<div class="ligne"><span style="font-size:26px">💳</span><span class="pousse"><strong>Visa se terminant par 4242</strong><br><span class="discret">Expire en 09/2028</span></span><button class="btn2" data-action="moyen">Modifier</button></div>`}
    <p class="discret">Paiement par carte ou prélèvement SEPA. Les collectivités règlent par virement, sur facture déposée sur Chorus Pro.</p></div>`;
  if (ongletAbo === "factures") c = `<div class="carte plat"><div class="tableau"><table class="stack"><thead><tr><th>Date</th><th>Numéro</th><th class="n">Montant TTC</th><th>Statut</th><th></th></tr></thead><tbody>
    ${(essai ? [] : FACTURES).map(f => { const st = f.statut === "due" && S.abo === "retard" ? "en retard" : f.statut === "due" && S.abo === "actif" ? "payée" : f.statut; return `<tr><td>${f.date}</td><td>${f.num}${f.note ? `<br><span class="discret">${f.note}</span>` : ""}</td><td class="n">${euros(f.montant)}</td><td><span class="badge ${st === "payée" ? "ok" : st === "due" ? "att" : "ko"}">${st}</span></td>
      <td class="n" style="white-space:nowrap"><button class="btn3 petit" data-action="toast" data-t="Téléchargement simulé de la facture ${f.num}.">Télécharger</button>${st !== "payée" ? `<button class="btn petit" data-action="payer-facture" data-n="${f.num}">Payer</button>` : ""}</td></tr>`; }).join("") || `<tr><td colspan="5">${vide("Aucune facture", "Votre première facture sera émise à la souscription.")}</td></tr>`}</tbody></table></div></div>
    <p class="discret">Coordonnées de facturation : ${ETAB.raison}, ${ETAB.adresse} (<a href="#etablissement">modifier dans la fiche Établissement</a>). Factures envoyées par e-mail et conservées 10 ans.</p>`;
  return entete("Paiement et abonnement", "La formule de l'établissement, sa consommation et ses factures.", DEMO) +
    `<div class="onglets" role="tablist">${O.map(([k, l]) => `<button role="tab" data-action="onglet-abo" data-o="${k}" class="${ongletAbo === k ? "actif" : ""}" aria-selected="${ongletAbo === k}">${l}</button>`).join("")}</div>` + c;
}
function parcoursPaiement(fid) {
  const f = FORMULES.find(x => x.id === fid), changement = !S.abo.startsWith("essai") && S.abo !== "expire";
  const cur = FORMULES.find(x => x.id === ABO.formule);
  fenetre({titre: changement ? `Passer à la formule ${f.nom}` : `Souscrire à la formule ${f.nom}`, corps: `
    <dl class="def"><dt>Formule</dt><dd>${f.nom} · ${f.h} h d'analyse par mois</dd><dt>Périodicité</dt><dd>Mensuelle</dd><dt>Montant</dt><dd>${euros(f.prix)} HT + TVA 20 % = <strong>${euros(f.prix * 1.2)} TTC / mois</strong></dd>
    ${changement ? `<dt>Date d'effet</dt><dd>${f.prix > cur.prix ? "Immédiate. Vous payez aujourd'hui la différence au prorata : " + euros((f.prix - cur.prix) * 1.2 * 26 / 31) + " TTC." : "Le 1er janvier 2027. Vous gardez la formule " + cur.nom + " jusque-là."}</dd>` : `<dt>Début</dt><dd>Aujourd'hui${S.abo.startsWith("essai") ? " (votre essai se termine)" : ", accès rétabli immédiatement"}</dd><dt>À payer maintenant</dt><dd><strong>${euros(f.prix * 1.2)} TTC</strong></dd>`}
    <dt>Facturé à</dt><dd>${ETAB.raison}<br>${ETAB.adresse}<br><a href="#etablissement" data-fermer>Modifier</a></dd></dl>
    ${!changement ? `<label class="champ">Carte bancaire<input type="text" value="4242 4242 4242 4242" inputmode="numeric"></label><p class="discret">${DEMO} Paiement simulé : aucun débit.</p>` : ""}`,
    pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">${changement && f.prix < cur.prix ? "Confirmer le changement" : `Payer ${euros(changement ? (f.prix - cur.prix) * 1.2 * 26 / 31 : f.prix * 1.2)}`}</button>`,
    ouvert: v => $("#ok", v).onclick = () => {
      fenetre({titre: "Paiement en cours", corps: `<div class="vide"><div class="squelette" style="width:56px;height:56px;border-radius:50%"></div><p>Confirmation par le prestataire de paiement…</p></div>`});
      setTimeout(() => {
        if (S.paiement === "echoue") return fenetre({titre: "Le paiement n'a pas abouti", corps: `<div class="alerte ko">Votre banque a refusé la transaction (fonds insuffisants ou carte expirée). Aucun montant n'a été prélevé.</div>`,
          pied: `<button class="btn2" data-fermer>Fermer</button><button class="btn" id="re">Réessayer</button>`, ouvert: w => $("#re", w).onclick = () => parcoursPaiement(fid)});
        ABO.formule = fid; S.abo = "actif"; ongletAbo = "abo";
        fenetre({titre: "Paiement confirmé", corps: `<div class="alerte ok">Merci ! Votre formule ${f.nom} est active. La facture a été envoyée à ${ETAB.emailFact}.</div>`, pied: `<button class="btn" data-fermer>Retour à mon abonnement</button>`});
        auFermer = () => rendre(); rendre();
      }, 1600);
    }});
}
let ongletSup = "faq", filtreSup = "";
function pSupport() {
  const O = [["faq", "FAQ"], ["contact", "Contacter le support"], ["demandes", `Mes demandes (${DEMANDES.length})`]];
  let c = "";
  if (ongletSup === "faq") c = `<div class="carte"><input type="search" placeholder="Rechercher dans la FAQ" aria-label="Rechercher dans la FAQ">
    ${[["Pourquoi un indicateur affiche « Indisponible » ?", "Votre standard ne transmet pas cette information (par exemple la provenance chambre). Ce n'est pas un zéro : la donnée n'existe pas dans les remontées téléphoniques."],
      ["À quelle fréquence les appels sont-ils mis à jour ?", "Julie récupère les nouveaux appels toutes les 5 minutes. Les synthèses arrivent quelques minutes après la fin de l'appel."],
      ["Que comprend une heure d'analyse ?", "Une heure de conversation transcrite et résumée par Julie. Les statistiques et le journal d'appels ne consomment pas d'heures."],
      ["Les numéros de mes clients sont-ils conservés ?", "Non : seule une empreinte (Client #a1f3) est gardée pour repérer les rappels. Les synthèses sont anonymisées."],
      ["Combien de temps mes données sont-elles conservées ?", "Pendant l'abonnement : statistiques et synthèses sans limite, journal détaillé sur 12 mois glissants. Après la fin : 90 jours, puis suppression. Les factures sont gardées 10 ans."],
      ["Comment donner accès à mon prestataire téléphonique ?", "Dans Intégrations, cliquez sur « Inviter mon prestataire ». Il n'aura accès qu'aux intégrations."]].map(([q, r]) => `<details class="faq"><summary>${q}</summary><p>${r}</p></details>`).join("")}</div>`;
  if (ongletSup === "contact") c = `<form class="carte" id="form-support"><label class="champ">Objet<input type="text" id="s-objet" required placeholder="Ex. : un service n'apparaît pas dans les transferts"></label>
    <label class="champ">Type<select id="s-type"><option>Question</option><option>Problème technique</option><option>Intégration</option><option>Facturation</option></select></label>
    <label class="champ">Description<textarea id="s-desc" required placeholder="Décrivez la situation, avec la date et l'heure d'un appel si possible."></textarea></label>
    <label class="champ">Pièce jointe (facultatif)<input type="file"></label>
    <div class="ligne"><span class="pousse discret">La demande est envoyée par e-mail au support et suivie dans « Mes demandes ». ${DEMO}</span><button class="btn">Envoyer</button></div></form>`;
  if (ongletSup === "demandes") { const L = DEMANDES.filter(d => !filtreSup || d.statut === filtreSup);
    c = `<div class="segment">${[["", "Toutes"], ["en attente", "En attente"], ["en cours", "En cours"], ["résolue", "Résolues"]].map(([v, l]) => `<button data-action="filtre-sup" data-v="${v}" class="${filtreSup === v ? "actif" : ""}">${l}</button>`).join("")}</div>
    <div class="carte plat">${L.length ? `<div class="tableau"><table class="stack"><thead><tr><th>Référence</th><th>Date</th><th>Objet</th><th>Synthèse</th><th>Statut</th></tr></thead><tbody>
    ${L.map(d => `<tr class="clic" data-action="demande" data-ref="${d.ref}"><td><strong>${d.ref}</strong></td><td style="white-space:nowrap">${jourCourt(d.date)}</td><td>${esc(d.objet)}<br><span class="discret">${d.type}</span></td><td class="discret">${esc(d.synth)}</td><td><span class="badge ${d.statut === "résolue" ? "ok" : d.statut === "en cours" ? "info" : "att"}">${d.statut}</span></td></tr>`).join("")}</tbody></table></div>` : vide("Aucune demande", "Aucune demande ne correspond à ce filtre.")}</div>`; }
  return entete("Support", "Questions fréquentes, contact et suivi de vos demandes.") +
    `<div class="onglets" role="tablist">${O.map(([k, l]) => `<button role="tab" data-action="onglet-sup" data-o="${k}" class="${ongletSup === k ? "actif" : ""}">${l}</button>`).join("")}</div>` + c;
}
function nouvelleDemande(objet, type, desc) {
  const ref = "SUP-" + (1044 + DEMANDES.length - 3);
  DEMANDES.unshift({ref, date: AUJ, objet, synth: desc.length > 110 ? desc.slice(0, 108) + "…" : desc, statut: "en attente", type});
  return ref;
}
// espace prestataire
function pPrestaHotels() {
  return entete("Mes hôtels clients", "Les établissements qui vous ont donné un accès technique.", `<button class="btn" data-action="proposer">Proposer Julie à un hôtel</button>`) +
    `<div class="carte plat"><div class="tableau"><table class="stack"><thead><tr><th>Établissement</th><th>Connexion</th><th>Dernière synchronisation</th><th>Accès depuis</th><th></th></tr></thead><tbody>
    ${[["Ki Space", "Opérationnelle", "ok", "Il y a 3 min", "Oct. 2026"], ["Hôtel Les Dunes", "À vérifier", "ko", "Il y a 2 h 10", "Nov. 2026"], ["Résidence Calanques", "En attente", "att", "Jamais", "Invitation envoyée"]].map(h => `<tr><td><strong>${h[0]}</strong></td><td><span class="badge ${h[2]}">${h[1]}</span></td><td>${h[3]}</td><td>${h[4]}</td><td class="n"><a class="btn2 petit" href="#presta-integration">Gérer l'intégration</a></td></tr>`).join("")}
    </tbody></table></div></div><p class="discret">${DEMO} Vous ne voyez ni les statistiques ni les conversations de ces hôtels.</p>`;
}
function pPrestaIntegration() {
  return entete("Intégration · Ki Space", "Accès technique accordé par l'hôtel.", `<a class="btn2 petit" href="#presta-hotels">← Mes hôtels</a>`) +
    pIntegrations().replace(/^<div class="entete">[\s\S]*?<\/div><\/div>/, "");
}
function pPrestaEquipe() {
  return entete("Équipe du prestataire", "Les techniciens de TelSud Solutions qui peuvent intervenir.", `<button class="btn" data-action="inviter-tech">Inviter un technicien</button>`) +
    `<div class="carte plat"><div class="tableau"><table class="stack"><thead><tr><th>Nom</th><th>E-mail</th><th>Hôtels</th></tr></thead><tbody>
    <tr><td><strong>Marc Olivier</strong></td><td>m.olivier@telsud.fr</td><td>Tous</td></tr><tr><td><strong>Inès Roux</strong></td><td>i.roux@telsud.fr</td><td>Ki Space, Les Dunes</td></tr></tbody></table></div></div>`;
}
function pBloque() {
  return `<div class="carte"><div class="vide"><div class="rond" style="background:var(--ko-fond);color:var(--ko)">⏸</div><h2>L'abonnement de ${esc(HOTELS[S.hotel].nom)} est terminé</h2>
    <p class="discret" style="max-width:56ch">L'accès est suspendu depuis le 28 novembre. Vos données sont conservées jusqu'au 26 février 2027 : dès le paiement, tout est rétabli immédiatement.</p>
    ${peutFacturer() ? `<div class="ligne" style="justify-content:center"><a class="btn" href="#abonnement">Se réabonner</a><a class="btn2" href="#export">Exporter mes données</a></div>` : `<p><a href="#export">Exporter mes données</a> reste possible jusqu'au 26 février 2027. Pour réactiver l'espace, contactez une personne habilitée à la facturation : <strong>Thomas Martin</strong> ou <strong>Sophie Laurent</strong>.</p>`}</div></div>`;
}
function pExport() {
  const exp = S.abo === "expire";
  return entete("Exporter mes données", exp ? "Disponible pendant les 90 jours qui suivent la fin de l'abonnement, jusqu'au 26 février 2027." : "Téléchargez vos données à tout moment.") +
    `<div class="carte"><h2>Que souhaitez-vous exporter ?</h2>
    ${[["Statistiques téléphoniques par jour (CSV)", true], ["Journal des appels, 12 derniers mois (CSV)", true], ["Synthèses des conversations, anonymisées (CSV)", true], ["Analyses Julie et documents générés (ZIP)", false]].map(([l, c]) => `<label class="case"><input type="checkbox" ${c ? "checked" : ""}> ${l}</label>`).join("")}
    <label class="champ" style="max-width:320px">Période<select><option>Toute la période disponible</option><option>12 derniers mois</option><option>Année 2026</option></select></label>
    <div class="ligne"><span class="pousse discret">Un lien de téléchargement vous est aussi envoyé par e-mail. ${DEMO}</span><button class="btn" data-action="exporter">Préparer l'export</button></div></div>
    ${exp ? `<div class="alerte att"><span class="pousse">Après le 26 février 2027, vos données seront supprimées définitivement (factures exceptées, conservées 10 ans). Rappels par e-mail 30 jours et 7 jours avant.</span>${peutFacturer() ? `<a class="btn petit" href="#abonnement">Se réabonner</a>` : ""}</div>` : ""}`;
}
function pIntrouvable() { return `<div class="erreur-page"><div class="code">404</div><h1>Cette page n'existe pas</h1><p class="discret">Le lien est peut-être incomplet ou la page a été déplacée.</p><a class="btn" href="#vue-ensemble">Retour à la vue d'ensemble</a></div>`; }
function pRefuse() {
  return `<div class="carte"><div class="vide"><div class="rond" style="background:var(--att-fond);color:var(--att)">🔒</div><h2>Accès réservé</h2><p class="discret" style="max-width:52ch">Votre rôle ne permet pas d'ouvrir cette page. Pour obtenir l'accès, contactez un administrateur de l'établissement : <strong>Thomas Martin</strong>.</p>
    <a class="btn2" href="#${estPresta() ? "presta-hotels" : "vue-ensemble"}">Retour</a></div></div>`;
}

// ------------------------------------------------------------------ zone publique
const PUB = {mdp: 1, inv: "ok", siret: null, emailPerso: false, inscrit: false, legal: "mentions", lienEnvoye: false};
const pubHaut = (cta = true) => `<header class="pub-haut"><a class="logo" href="#accueil">${ICO.logo}<span>Julie AI</span></a><span class="esp"></span>${cta ? `<a class="btn3" href="#inscription">Créer un compte</a><a class="btn" href="#connexion">Se connecter</a>` : ""}</header>`;
const pubPied = () => `<footer class="pub-pied"><span>© 2026 Julie AI</span><a href="#mentions" data-action="legal" data-o="mentions">Mentions légales</a><a href="#mentions" data-action="legal" data-o="cgv">Conditions générales</a><a href="#mentions" data-action="legal" data-o="conf">Confidentialité</a><a href="#mentions" data-action="legal" data-o="cookies">Cookies</a></footer>`;
function vAccueil() {
  return pubHaut() + `<section class="heros"><div class="pile" style="gap:20px"><h1>Comprenez ce qui se passe au téléphone de votre hôtel</h1>
    <p class="lead">Julie AI relie votre standard, mesure chaque appel et résume les conversations, pour que la direction sache où se perdent les clients et pourquoi ils appellent.</p>
    <div class="ligne"><a class="btn" href="#inscription">Essayer 14 jours gratuitement</a><a class="btn2" href="#connexion">Se connecter</a></div><p class="discret">Sans carte bancaire · Compatible Yeastar</p></div>
    <div class="video" role="img" aria-label="Emplacement de la future vidéo de présentation"><div class="play"><svg width="28" height="28" viewBox="0 0 24 24" fill="#fff"><path d="M8 5v14l11-7z"/></svg></div><span class="leg">Emplacement réservé : vidéo de présentation à venir</span></div></section>
    <section class="heros" style="padding-top:0"><div class="grille3" style="grid-column:1/-1">
      ${[["Téléphonie", "Appels décrochés, manqués, délais et transferts, service par service."], ["Conversations", "Les motifs d'appel et les langues, sans écouter un seul enregistrement."], ["Rapports Julie", "Posez une question, Julie analyse la période et rédige le rapport."]].map(([t, d]) => `<div class="carte"><h3>${t}</h3><p class="discret">${d}</p></div>`).join("")}</div></section>
    <p class="discret" style="text-align:center;padding-bottom:24px">Contenu visuel de l'accueil à définir ultérieurement.</p>` + pubPied();
}
function vConnexion() {
  return pubHaut(false) + `<div class="etroit"><h1>Se connecter</h1>
    ${PUB.lienEnvoye ? `<div class="alerte ok">Si un compte existe pour cette adresse, un lien de connexion vient d'être envoyé. Il est valable 15 minutes.</div>` : ""}
    <div class="alerte ko" id="err-cx" hidden>E-mail ou mot de passe incorrect. Après 5 essais, le compte est bloqué 15 minutes.</div>
    <form class="carte" id="form-cx"><label class="champ">E-mail<input type="email" id="cx-email" value="${MOI.email}" autocomplete="username" required></label>
      <label class="champ">Mot de passe<input type="password" id="cx-mdp" value="motdepasse" autocomplete="current-password"></label>
      <button class="btn">Se connecter</button><button type="button" class="btn2" data-action="lien-magique">Recevoir un lien de connexion par e-mail</button>
      <a href="#mot-de-passe" style="font-size:14px">Mot de passe oublié ?</a></form>
    <p class="discret">Pas encore de compte ? <a href="#inscription">Créer un compte, 14 jours gratuits</a></p>
    <p class="discret">${DEMO} Saisissez une adresse contenant « erreur » pour voir le message d'échec.</p></div>`;
}
const DOMAINES_PERSO = ["gmail.", "hotmail.", "yahoo.", "outlook.", "orange.fr", "free.fr", "laposte.net", "icloud.", "wanadoo."];
function vInscription() {
  if (PUB.inscrit) return pubHaut(false) + `<div class="etroit"><div class="carte"><div class="vide"><div class="rond">✉</div><h1 style="font-size:22px">Vérifiez votre boîte e-mail</h1>
    <p class="discret">Nous avons envoyé un lien de validation à <strong>${esc(PUB.email || MOI.email)}</strong>. Il est valable 24 heures. Votre essai de 14 jours démarre à la validation.</p>
    <button class="btn" data-action="valider-inscription">Simuler le clic sur le lien</button><button class="btn3" data-action="toast" data-t="Nouveau lien envoyé (simulé).">Renvoyer le lien</button></div></div></div>`;
  const s = PUB.siret;
  return pubHaut(false) + `<div class="etroit" style="max-width:560px"><h1>Créer un compte</h1><p class="discret">14 jours d'essai gratuit, 5 h d'analyse incluses, sans carte bancaire.</p>
    <form class="carte" id="form-ins">
      <h2>Votre établissement</h2>
      <label class="champ">SIRET<span class="ligne"><input type="text" id="i-siret" value="${s ? esc(s.siret) : ""}" placeholder="14 chiffres" inputmode="numeric" style="flex:1"><button type="button" class="btn2" data-action="verifier-siret">Vérifier</button></span></label>
      ${s === false ? `<div class="alerte ko">Ce SIRET est introuvable ou fermé dans l'annuaire Sirene de l'INSEE. Vérifiez les 14 chiffres.</div>` : ""}
      ${s ? `<div class="alerte ok" style="flex-direction:column;align-items:flex-start;gap:2px"><strong>${esc(ETAB.raison)}</strong><span>${esc(ETAB.adresse)}</span><span class="discret">Activité 55.10Z, hôtels et hébergement similaire · établissement actif · source : annuaire Sirene</span></div>
        <label class="champ">Nom commercial de l'hôtel<input type="text" value="Ki Space"></label>` : `<p class="discret">Nous vérifions que l'entreprise existe et est active dans l'annuaire officiel Sirene.</p>`}
      <h2>Vous</h2>
      <label class="champ">Prénom et nom<input type="text" id="i-nom" required value="Thomas Martin"></label>
      <label class="champ">E-mail professionnel<input type="email" id="i-email" required value="${esc(PUB.email || "")}" placeholder="prenom@votre-hotel.fr"></label>
      <div class="alerte att" id="i-perso" ${PUB.emailPerso ? "" : "hidden"}>Cette adresse semble personnelle. Vous pouvez continuer, mais une adresse au nom de l'hôtel facilite la vérification et la récupération du compte.</div>
      <label class="champ">Mot de passe<input type="password" required placeholder="Au moins 10 caractères"></label>
      <label class="case"><input type="checkbox" required> J'accepte les <a href="#mentions" data-action="legal" data-o="cgv">conditions générales</a> et la <a href="#mentions" data-action="legal" data-o="conf">politique de confidentialité</a></label>
      <button class="btn" ${s ? "" : "disabled title='Vérifiez d’abord le SIRET'"}>Créer mon compte</button></form>
    <p class="discret">Déjà inscrit ? <a href="#connexion">Se connecter</a> · ${DEMO} Saisissez 000 pour un SIRET introuvable.</p></div>`;
}
function vMdp() {
  const c = {1: `<form class="carte" id="form-mdp"><p class="discret">Indiquez votre e-mail : nous vous envoyons un lien pour choisir un nouveau mot de passe.</p><label class="champ">E-mail<input type="email" value="${MOI.email}" required></label><button class="btn">Envoyer le lien</button></form>`,
    2: `<div class="carte"><div class="alerte ok">Si un compte existe pour cette adresse, un lien vient d'être envoyé. Il est valable 1 heure.</div><button class="btn2" data-action="mdp" data-e="3">Simuler l'ouverture du lien</button><button class="btn3" data-action="mdp" data-e="4">Voir le cas « lien expiré »</button></div>`,
    3: `<form class="carte" id="form-mdp2"><label class="champ">Nouveau mot de passe<input type="password" required placeholder="Au moins 10 caractères"></label><label class="champ">Confirmer<input type="password" required></label><button class="btn">Enregistrer et me connecter</button></form>`,
    4: `<div class="carte"><div class="alerte ko">Ce lien a expiré ou a déjà été utilisé.</div><button class="btn" data-action="mdp" data-e="1">Recevoir un nouveau lien</button></div>`}[PUB.mdp];
  return pubHaut(false) + `<div class="etroit"><h1>Mot de passe oublié</h1>${c}<a href="#connexion">← Retour à la connexion</a></div>`;
}
function vInvitation() {
  const v = PUB.inv;
  const c = v === "ok" ? `<div class="carte"><p><strong>Thomas Martin</strong> vous invite à rejoindre <strong>Ki Space</strong> sur Julie AI.</p><dl class="def"><dt>Rôle proposé</dt><dd>Consultation</dd><dt>E-mail</dt><dd>spa@kispace-hotel.fr</dd><dt>Valable jusqu'au</dt><dd>10 décembre 2026</dd></dl>
      <label class="champ">Votre nom<input type="text" placeholder="Prénom Nom"></label><label class="champ">Choisissez un mot de passe<input type="password" placeholder="Au moins 10 caractères"></label>
      <div class="ligne"><button class="btn" data-action="accepter-inv">Accepter et rejoindre</button><button class="btn2" data-action="toast" data-t="Invitation refusée. Thomas Martin en est informé.">Refuser</button></div></div>`
    : v === "expiree" ? `<div class="carte"><div class="alerte ko">Cette invitation a expiré. Demandez à Thomas Martin de vous en renvoyer une.</div></div>`
    : v === "deja" ? `<div class="carte"><div class="alerte info">Cette invitation a déjà été acceptée.</div><a class="btn" href="#connexion">Se connecter</a></div>`
    : `<div class="carte"><div class="alerte info">Un compte existe déjà avec cette adresse. Connectez-vous pour accepter l'invitation.</div><a class="btn" href="#connexion">Se connecter</a></div>`;
  return pubHaut(false) + `<div class="etroit"><h1>Invitation</h1>${c}<p class="discret">${DEMO} Autres cas : ${[["ok", "valide"], ["expiree", "expirée"], ["deja", "déjà acceptée"], ["compte", "compte existant"]].map(([k, l]) => `<button class="btn3 petit" data-action="inv" data-v="${k}">${l}</button>`).join("")}</p></div>`;
}
function vChoix() {
  return pubHaut(false) + `<div class="etroit" style="max-width:600px"><h1>Choisir un espace</h1><p class="discret">Vous avez accès à plusieurs espaces. Julie ouvrira le dernier consulté lors de vos prochaines connexions.</p>
    ${HOTELS.map((h, k) => `<button class="carte" data-action="hotel" data-k="${k}" style="text-align:left;cursor:pointer;flex-direction:row;align-items:center"><span>${ICO.hotel}</span><span class="pousse"><strong>${h.nom}</strong><br><span class="discret">${h.ville} · ${h.role}</span></span><span>→</span></button>`).join("")}
    <a class="carte" href="#presta-hotels" style="text-decoration:none;color:inherit;flex-direction:row;align-items:center"><span>${ICO.integ}</span><span class="pousse"><strong>TelSud Solutions</strong><br><span class="discret">Espace prestataire · 3 hôtels clients</span></span><span>→</span></a></div>`;
}
function vLegal() {
  const O = {mentions: ["Mentions légales", "Éditeur du site, hébergeur (Scaleway, France), directeur de la publication, contact."], cgv: ["Conditions générales", "Objet du service, essai gratuit de 14 jours, formules et heures d'analyse, paiement, résiliation, suspension en fin d'abonnement, responsabilité."],
    conf: ["Politique de confidentialité", "Données traitées (journaux d'appels, enregistrements, synthèses anonymisées), finalités, hébergement en France, durées de conservation : statistiques et synthèses pendant l'abonnement, journal détaillé 12 mois glissants, suppression 90 jours après la fin de l'abonnement, factures 10 ans. Droits des personnes."], cookies: ["Cookies", "Uniquement les cookies nécessaires à la connexion. Aucun cookie publicitaire."]};
  return pubHaut() + `<div class="etroit" style="max-width:760px"><div class="onglets">${Object.entries(O).map(([k, [t]]) => `<button data-action="legal" data-o="${k}" class="${PUB.legal === k ? "actif" : ""}">${t}</button>`).join("")}</div>
    <div class="carte"><h1>${O[PUB.legal][0]}</h1><p>${O[PUB.legal][1]}</p><p class="discret">Texte définitif à rédiger.</p></div></div>` + pubPied();
}
function vErreur(type) {
  const E = {"session-expiree": ["⏱", "Votre session a expiré", "Pour protéger vos données, vous avez été déconnecté après une longue inactivité.", `<a class="btn" href="#connexion">Se reconnecter</a>`],
    maintenance: ["⚙", "Julie AI est en maintenance", "Une mise à jour est en cours. Le service revient vers 6 h 30. Vos appels continuent d'être collectés.", `<a class="btn2" href="#accueil">Retour à l'accueil</a>`],
    introuvable: ["404", "Cette page n'existe pas", "Le lien est peut-être incomplet ou la page a été déplacée.", `<a class="btn" href="#accueil">Retour à l'accueil</a>`]}[type];
  return pubHaut(false) + `<div class="erreur-page"><div class="code">${E[0]}</div><h1>${E[1]}</h1><p class="discret">${E[2]}</p>${E[3]}</div>`;
}

// ------------------------------------------------------------------ routeur
function route() {
  const h = (location.hash || "#accueil").slice(1);
  const m = h.match(/^analyse-(\d+)$/);
  if (m) return {id: "analyse-detail", n: Number(m[1]), zone: "rapports"};
  if (PUBLIQUES.includes(h)) return {id: h, pub: true};
  if (h === "export") return {id: h, zone: "gestion"};
  if (PAGES[h]) return {id: h, zone: PAGES[h].zone};
  return {id: "introuvable", pub: !S.connecte};
}
const VUES = {"vue-ensemble": pVue, telephonie: pTelephonie, conversations: pConversations, transferts: pTransferts, multilingue: pMultilingue, journal: pJournal,
  analyse: () => pAnalyse(), historique: pHistorique, documents: pDocuments, etablissement: pEtablissement, integrations: pIntegrations, equipe: pEquipe, profil: pProfil,
  abonnement: pAbonnement, support: pSupport, "presta-hotels": pPrestaHotels, "presta-integration": pPrestaIntegration, "presta-equipe": pPrestaEquipe, export: pExport};
const VPUB = {accueil: vAccueil, connexion: vConnexion, inscription: vInscription, "mot-de-passe": vMdp, invitation: vInvitation, "choix-etablissement": vChoix, mentions: vLegal,
  introuvable: () => vErreur("introuvable"), "session-expiree": () => vErreur("session-expiree"), maintenance: () => vErreur("maintenance")};
PUBLIQUES.push("inscription");
function menuBloque() {
  return `<nav class="menu${S.menuMobile ? " ouvert" : ""}" aria-label="Menu"><div class="titre">Abonnement terminé</div>
    ${peutFacturer() ? lien("abonnement", ICO.paie, "Paiement et abonnement") : ""}${lien("export", ICO.tdb, "Exporter mes données")}
    <div class="bas">Les autres pages sont suspendues jusqu'au réabonnement. Données conservées jusqu'au 26 février 2027.</div></nav>`;
}
function rendre() {
  const r = route(), app = $("#app");
  let html;
  if (r.pub) { html = VPUB[r.id](); document.title = "Julie AI · Maquette"; }
  else {
    if (!S.connecte) S.connecte = true;    // maquette : l'accès direct à une page connecte automatiquement
    const presta = r.zone === "presta";
    const bloque = S.abo === "expire" && !presta && !(r.id === "export" || (r.id === "abonnement" && peutFacturer()));
    let c;
    if (bloque) c = pBloque();
    else if (r.id === "analyse-detail") c = estPresta() ? pRefuse() : pAnalyse(r.n);
    else if (r.id === "introuvable") c = pIntrouvable();
    else if (PAGES[r.id] && !PAGES[r.id].ok()) c = pRefuse();
    else c = VUES[r.id]();
    const nav = S.abo === "expire" && !presta ? menuBloque() : menu();
    html = barreHaut() + `<div class="cadre">${nav}<main class="page" id="contenu"><div class="contenu">${alertes()}${c}</div></main></div>`;
    document.title = (PAGES[r.id]?.t || "Julie AI") + " · Julie AI";
  }
  const y = window.scrollY;
  app.innerHTML = html + panneauDemo();
  if (rendre.garder) window.scrollTo(0, y); rendre.garder = false;
}
function panneauDemo() {
  const sel = (id, lib, opts, v) => `<label class="champ">${lib}<select data-demo="${id}">${opts.map(([k, l]) => `<option value="${k}"${v === k ? " selected" : ""}>${l}</option>`).join("")}</select></label>`;
  const L = (h, t) => `<a href="#${h}">${t}</a>`;
  return `<button class="demo-btn" data-action="demo" aria-expanded="${S.demoOuvert}">${S.demoOuvert ? "Fermer" : `<span class="long">Panneau de </span>démonstration`}</button>
  ${S.demoOuvert ? `<div class="demo-pan" role="dialog" aria-label="Panneau de démonstration"><h3>Maquette : tout est simulé</h3>
    <p class="discret">Changez le contexte pour voir chaque écran et chaque état. Aucune donnée réelle n'est lue ni envoyée.</p>
    ${sel("role", "Rôle de la personne connectée", [["administration", "Administration"], ["consultation", "Consultation"], ["integration", "Intégration (prestataire)"]], S.role)}
    <label class="case"><input type="checkbox" data-demo="facturation" ${S.facturation ? "checked" : ""}> Droit Facturation</label>
    ${sel("abo", "Abonnement", [["essai", "Essai gratuit, J-9"], ["essai3", "Essai gratuit, J-3"], ["actif", "Formule Pro active"], ["retard", "Paiement en retard"], ["expire", "Abonnement terminé (accès suspendu)"]], S.abo)}
    ${sel("etat", "État des données", [["normal", "Normal"], ["premier", "Premier démarrage (rien de connecté)"], ["chargement", "Chargement"], ["vide", "Période sans appel"], ["erreur", "Erreur technique"], ["quota", "Heures d'analyse épuisées"], ["sync", "Synchronisation en échec"]], S.etat)}
    ${sel("paiement", "Résultat du paiement simulé", [["reussit", "Le paiement réussit"], ["echoue", "Le paiement échoue"]], S.paiement)}
    <div><strong style="font-size:12.5px">Pages publiques</strong><div class="liens">${L("accueil", "Accueil")}${L("connexion", "Connexion")}${L("inscription", "Inscription")}${L("mot-de-passe", "Mot de passe oublié")}${L("invitation", "Invitation")}${L("choix-etablissement", "Choix d'espace")}${L("mentions", "Pages légales")}${L("session-expiree", "Session expirée")}${L("maintenance", "Maintenance")}${L("introuvable", "Page introuvable")}</div></div>
    <div><strong style="font-size:12.5px">Espace connecté</strong><div class="liens">${Object.entries(PAGES).map(([k, p]) => L(k, p.t)).join("")}${L("export", "Exporter mes données")}</div></div>
    <div><strong style="font-size:12.5px">Choix retenus</strong><ol>
      <li>Un membre en Consultation peut lancer une analyse avec Julie.</li><li>Inscription libre avec vérification du SIRET (Sirene) et validation par e-mail ; adresse non professionnelle signalée, pas bloquée.</li>
      <li>Essai de 14 jours sans carte, 5 h d'analyse, statut visible en permanence dans l'en-tête.</li><li>Fin d'essai ou d'abonnement : seuls Paiement et Export restent ouverts ; le paiement rétablit tout.</li>
      <li>Export CSV sur les pages de pilotage, et pendant 90 jours après la fin. Données supprimées à 90 jours, factures gardées 10 ans.</li></ol></div>
  </div>` : ""}`;
}

// ------------------------------------------------------------------ événements
function connecter() {
  S.connecte = true;
  if (estPresta()) location.hash = "presta-hotels";
  else if (S.premiereFois && HOTELS.length > 1) { S.premiereFois = false; location.hash = "choix-etablissement"; }
  else location.hash = "vue-ensemble";
}
const ACTIONS = {
  demo: () => { S.demoOuvert = !S.demoOuvert; rendre.garder = true; rendre(); },
  burger: () => { S.menuMobile = !S.menuMobile; rendre.garder = true; rendre(); },
  "menu-tdb": () => { S.menuTdb = !S.menuTdb; rendre.garder = true; rendre(); },
  deroulant: b => { S.deroulant = S.deroulant === b.dataset.quoi ? null : b.dataset.quoi; rendre.garder = true; rendre(); },
  hotel: b => { S.hotel = Number(b.dataset.k); S.deroulant = null; conv = null; if (location.hash === "#vue-ensemble") rendre(); else location.hash = "vue-ensemble"; toast(`Espace ${HOTELS[S.hotel].nom}`); },
  "tout-lu": () => { NOTIFS.forEach(n => n.lu = true); rendre.garder = true; rendre(); },
  notif: b => { NOTIFS[b.dataset.k].lu = true; S.deroulant = null; },
  deconnexion: () => { S.connecte = false; S.deroulant = null; location.hash = "connexion"; toast("Vous êtes déconnecté."); },
  periode: b => { S.periode = b.dataset.p; if (S.etat === "vide") S.etat = "normal"; rendre.garder = true; rendre(); },
  approfondir: () => { conv = null; location.hash = "analyse"; toast(`Période reprise : ${libellePeriode()}`); },
  exporter: () => toast("Export CSV simulé : le fichier serait téléchargé et envoyé par e-mail."),
  reessayer: () => { S.etat = "normal"; rendre(); toast("Statistiques rechargées."); },
  "heures-sup": () => { S.etat = "normal"; rendre(); toast("Heures supplémentaires autorisées (0,50 € HT / h, simulé)."); },
  "filtre-conv": b => { filtreConv = b.dataset.v; rendre.garder = true; rendre(); },
  trajet: b => { const t = trajets(stats()).sort((a, c) => c.vol - a.vol)[b.dataset.k]; FJ.service = t.vers; FJ.issue = ""; location.hash = "journal"; toast(`Journal filtré : appels transférés vers ${t.vers}`); },
  "svc-lg": b => { serviceLg = b.dataset.v; rendre.garder = true; rendre(); },
  "fj-raz": () => { Object.keys(FJ).forEach(k => FJ[k] = ""); rendre.garder = true; rendre(); },
  fiche: b => ficheAppel(b.dataset.id),
  "analyser-appel": b => { fermerFenetre(); conv = null; location.hash = "analyse"; setTimeout(() => envoyer(`Analyse l'appel ${b.dataset.id} : qu'a demandé le client et a-t-il obtenu une réponse ?`), 50); },
  exemple: b => { $("#question").value = b.textContent; $("#question").focus(); },
  lancer: () => envoyer($("#question").value),
  "envoyer-suite": () => envoyer($("#suite").value),
  nouvelle: () => { conv = null; rendre(); },
  generer: () => generer(),
  "ouvrir-analyse": b => location.hash = "analyse-" + b.dataset.id,
  "doc-ouvrir": b => apercu(Number(b.dataset.id)),
  "doc-dl": () => toast("Téléchargement simulé du document (PDF)."),
  "doc-reessayer": b => { DOCS.find(d => d.id == b.dataset.id).etat = "pret"; rendre(); },
  enregistrer: () => toast("Modifications enregistrées (simulé)."),
  "service-ajout": () => fenetre({titre: "Ajouter un service", corps: `<label class="champ">Nom du service<input type="text" id="sv-nom" placeholder="Ex. : Bar"></label><label class="champ">Postes rattachés<input type="text" placeholder="Ex. : 260, 261"></label>`,
    pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Ajouter</button>`, ouvert: v => $("#ok", v).onclick = () => { const n = $("#sv-nom").value.trim() || "Bar"; SERVICES.push({nom: n, part: 0, poste: "260"}); fermerFenetre(); rendre(); toast(`Service « ${n} » ajouté.`); }}),
  "service-renommer": b => { const s = SERVICES[b.dataset.k]; fenetre({titre: "Renommer le service", corps: `<label class="champ">Nom<input type="text" id="sv-nom" value="${esc(s.nom)}"></label>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Enregistrer</button>`, ouvert: v => $("#ok", v).onclick = () => { s.nom = $("#sv-nom").value.trim() || s.nom; fermerFenetre(); rendre(); }}); },
  "connecter-yeastar": () => assistantYeastar(1),
  "detail-integ": () => fenetre({large: true, titre: "Yeastar · Ki Space", corps: `<h3>Postes et numéros suivis</h3><div class="tableau"><table class="stack"><thead><tr><th>Poste</th><th>Service</th><th>Statut</th></tr></thead><tbody>${SERVICES.map(s => `<tr><td>${s.poste}</td><td>${s.nom}</td><td><span class="badge ok">Suivi</span></td></tr>`).join("")}</tbody></table></div>
    <h3>Dernières synchronisations</h3><div class="tableau"><table class="stack"><thead><tr><th>Heure</th><th class="n">Appels importés</th><th>Résultat</th></tr></thead><tbody>${[["4 h 55", 2, "ok"], ["4 h 50", 0, "ok"], ["4 h 45", 1, "ok"], ["4 h 40", 0, "ok"], ["4 h 35", 3, "ok"]].map(([h, n]) => `<tr><td>${h}</td><td class="n">${n}</td><td><span class="badge ok">Réussie</span></td></tr>`).join("")}</tbody></table></div><p class="discret">${DEMO}</p>`}),
  "sync-maintenant": () => { toast("Synchronisation lancée…"); setTimeout(() => { if (S.etat === "sync") S.etat = "normal"; rendre(); toast("Synchronisation réussie : 2 nouveaux appels."); }, 1200); },
  "demande-integ": () => fenetre({titre: "Demander une intégration", corps: `<label class="champ">Système concerné<select id="di-sys"><option>Autre standard (3CX, Alcatel, Avaya…)</option><option>Ligne SIP supplémentaire</option><option>Logiciel hôtelier (PMS)</option><option>Autre</option></select></label>
    <label class="champ">Votre besoin<textarea id="di-besoin" placeholder="Ex. : rattacher la ligne directe du restaurant."></textarea></label><p class="discret">La demande est transmise au support et suivie dans Support › Mes demandes.</p>`,
    pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Envoyer la demande</button>`, ouvert: v => $("#ok", v).onclick = () => { const ref = nouvelleDemande("Intégration : " + $("#di-sys").value, "Intégration", $("#di-besoin").value || "Demande d'intégration."); fermerFenetre(); toast(`Demande ${ref} créée. Suivi dans Support.`); }}),
  "inviter-presta": () => fenetre({titre: "Inviter mon prestataire téléphonique", corps: `<label class="champ">E-mail du prestataire<input type="email" placeholder="technicien@prestataire.fr"></label><p class="discret">Il recevra un accès limité aux intégrations, sans statistiques ni conversations. Vous pourrez le retirer à tout moment.</p>`,
    pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Envoyer l'invitation</button>`, ouvert: v => $("#ok", v).onclick = () => { fermerFenetre(); toast("Invitation envoyée (simulé)."); }}),
  inviter: () => fenetre({titre: "Inviter une personne", corps: formMembre(), pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Envoyer l'invitation</button>`,
    ouvert: v => $("#ok", v).onclick = () => { const e = $("#m-email").value.trim(); if (!e.includes("@")) return toast("Saisissez une adresse e-mail valide."); INVITS.unshift({email: e, role: $("input[name=m-role]:checked").value, fact: $("#m-fact").checked, envoi: "À l'instant", expire: "dans 7 jours"}); fermerFenetre(); rendre(); toast(`Invitation envoyée à ${e}.`); }}),
  droits: b => { const m = MEMBRES[b.dataset.k]; fenetre({titre: "Modifier les droits", corps: formMembre(m), pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Enregistrer</button>`,
    ouvert: v => $("#ok", v).onclick = () => { m.role = $("input[name=m-role]:checked").value; m.fact = $("#m-fact").checked; fermerFenetre(); rendre(); toast("Droits mis à jour."); }}); },
  retirer: b => { const m = MEMBRES[b.dataset.k]; confirmer("Retirer l'accès", `<strong>${esc(m.nom)}</strong> ne pourra plus se connecter à l'espace de ${esc(HOTELS[S.hotel].nom)}. Les analyses qu'elle a lancées restent visibles par l'équipe.`, "Retirer l'accès", () => { MEMBRES.splice(b.dataset.k, 1); rendre(); toast("Accès retiré."); }); },
  "retirer-presta": b => confirmer("Retirer l'accès du prestataire", `${PRESTAS[b.dataset.k].nom} ne pourra plus intervenir sur vos intégrations. La connexion téléphonique continue de fonctionner.`, "Retirer l'accès", () => { PRESTAS.splice(b.dataset.k, 1); rendre(); }),
  relancer: () => toast("Invitation renvoyée."),
  "annuler-inv": b => { INVITS.splice(b.dataset.k, 1); rendre(); toast("Invitation annulée."); },
  "changer-email": () => fenetre({titre: "Changer d'adresse e-mail", corps: `<label class="champ">Nouvelle adresse<input type="email"></label><p class="discret">Un lien de confirmation sera envoyé à la nouvelle adresse. L'ancienne reste active jusqu'à la confirmation.</p>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok" data-fermer>Envoyer le lien</button>`}),
  "deco-partout": () => confirmer("Se déconnecter partout", "Vous serez déconnecté de tous vos appareils, y compris celui-ci.", "Se déconnecter partout", () => { S.connecte = false; location.hash = "connexion"; }, false),
  "onglet-abo": b => { ongletAbo = b.dataset.o; if (location.hash !== "#abonnement") location.hash = "abonnement"; else rendre(); },
  choisir: b => { const f = FORMULES.find(x => x.id === b.dataset.f); if (!S.abo.startsWith("essai") && S.abo !== "expire" && f.prix < FORMULES.find(x => x.id === ABO.formule).prix) return parcoursPaiement(f.id); parcoursPaiement(f.id); },
  resilier: () => confirmer("Résilier l'abonnement", `La résiliation prend effet le <strong>31 décembre 2026</strong>, fin de la période payée. Ensuite, l'accès sera suspendu (sauf paiement et export) et vos données supprimées au bout de 90 jours. Aucun remboursement au prorata.`, "Confirmer la résiliation", () => toast("Résiliation enregistrée pour le 31 décembre (simulé).")),
  moyen: () => fenetre({titre: "Modifier le moyen de paiement", corps: `<label class="champ">Numéro de carte<input type="text" inputmode="numeric" placeholder="1234 5678 9012 3456"></label><div class="grille2" style="gap:10px"><label class="champ">Expiration<input type="text" placeholder="MM/AA"></label><label class="champ">Cryptogramme<input type="text" inputmode="numeric" placeholder="123"></label></div><p class="discret">${DEMO} Formulaire simulé, aucune donnée n'est enregistrée.</p>`,
    pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok" data-fermer>Enregistrer</button>`}),
  "payer-facture": b => fenetre({titre: `Payer la facture ${b.dataset.n}`, corps: `<p>Montant : <strong>118,80 € TTC</strong>, avec la carte Visa se terminant par 4242.</p>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok">Payer 118,80 €</button>`,
    ouvert: v => $("#ok", v).onclick = () => { if (S.paiement === "echoue") return fenetre({titre: "Le paiement n'a pas abouti", corps: `<div class="alerte ko">Paiement refusé par la banque.</div>`, pied: `<button class="btn" data-fermer>Fermer</button>`}); S.abo = "actif"; FACTURES[0].statut = "payée"; fermerFenetre(); rendre(); toast("Facture réglée. Merci !"); }}),
  devis: () => fenetre({titre: "Demander un devis collectivité", corps: `<label class="champ">Organisme<input type="text" placeholder="Mairie de…"></label><label class="champ">Nombre de lignes ou de services<input type="text"></label><label class="champ">Message<textarea></textarea></label><p class="discret">Paiement par virement, factures déposées sur Chorus Pro.</p>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" id="ok" data-fermer>Envoyer</button>`}),
  "onglet-sup": b => { ongletSup = b.dataset.o; rendre(); },
  "filtre-sup": b => { filtreSup = b.dataset.v; rendre(); },
  demande: b => { const d = DEMANDES.find(x => x.ref === b.dataset.ref); fenetre({titre: `${d.ref} · ${esc(d.objet)}`, corps: `<div class="ligne"><span class="badge ${d.statut === "résolue" ? "ok" : d.statut === "en cours" ? "info" : "att"}">${d.statut}</span><span class="discret">${d.type} · ouverte le ${jourLong(d.date)}</span></div>
    <div class="bulles"><div class="msg moi"><span class="qui">Vous</span>${esc(d.synth)}</div>${d.statut !== "en attente" ? `<div class="msg julie"><span class="qui">Support Julie</span>Bonjour, nous avons bien reçu votre demande et nous la traitons. Nous revenons vers vous sous 24 h ouvrées.</div>` : ""}</div>
    <label class="champ">Ajouter un message<textarea></textarea></label>`, pied: `<button class="btn2" data-fermer>Fermer</button><button class="btn" data-fermer>Envoyer</button>`}); },
  proposer: () => fenetre({titre: "Proposer Julie à un hôtel", corps: `<label class="champ">E-mail de la direction de l'hôtel<input type="email"></label><label class="champ">Nom de l'hôtel<input type="text"></label><p class="discret">L'hôtel reçoit une invitation à créer son espace ; vous obtiendrez l'accès Intégration dès qu'il l'accepte.</p>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" data-fermer>Envoyer</button>`}),
  "inviter-tech": () => fenetre({titre: "Inviter un technicien", corps: `<label class="champ">E-mail<input type="email"></label>`, pied: `<button class="btn2" data-fermer>Annuler</button><button class="btn" data-fermer>Envoyer</button>`}),
  toast: b => toast(b.dataset.t),
  "lien-magique": () => { PUB.lienEnvoye = true; rendre(); },
  "verifier-siret": () => { const v = $("#i-siret").value.replace(/\s/g, ""); PUB.email = $("#i-email").value; PUB.siret = v === "000" || (v && v.length !== 14) ? false : {siret: v || "91234567800021"}; rendre(); },
  "valider-inscription": () => { PUB.inscrit = false; S.abo = "essai"; S.etat = "premier"; S.role = "administration"; S.facturation = true; S.connecte = true; S.premiereFois = false; location.hash = "vue-ensemble"; toast("Adresse validée : votre essai de 14 jours commence."); },
  mdp: b => { PUB.mdp = Number(b.dataset.e); rendre(); },
  inv: b => { PUB.inv = b.dataset.v; rendre(); },
  "accepter-inv": () => { S.role = "consultation"; S.facturation = false; S.connecte = true; location.hash = "vue-ensemble"; toast("Bienvenue dans l'espace Ki Space."); },
  legal: b => { PUB.legal = b.dataset.o; if (location.hash === "#mentions") rendre(); },
};
document.addEventListener("click", e => {
  const b = e.target.closest("[data-action]");
  if (!b) { if (S.deroulant && !e.target.closest(".deroulant")) { S.deroulant = null; rendre.garder = true; rendre(); } return; }
  const f = ACTIONS[b.dataset.action]; if (!f) return;
  if (b.tagName === "BUTTON" || b.tagName === "TR") e.preventDefault();
  f(b);
});
document.addEventListener("change", e => {
  const t = e.target;
  if (t.dataset.demo) { S[t.dataset.demo] = t.type === "checkbox" ? t.checked : t.value; if (t.dataset.demo === "role" && t.value === "integration" && !location.hash.startsWith("#presta")) { location.hash = "presta-hotels"; return; } rendre.garder = true; rendre(); }
  else if (t.id === "svc-lg") { serviceLg = t.value; rendre.garder = true; rendre(); }
  else if (t.dataset.fj && t.tagName === "SELECT") { FJ[t.dataset.fj] = t.value; rendre.garder = true; rendre(); }
  else if (t.id === "du" || t.id === "au") { S[t.id] = t.value; rendre.garder = true; rendre(); }
});
let minuteurQ;
document.addEventListener("input", e => {
  if (e.target.dataset.fj === "q") { clearTimeout(minuteurQ); const v = e.target.value; minuteurQ = setTimeout(() => { FJ.q = v; rendre.garder = true; rendre(); const q = $('[data-fj="q"]'); q && (q.focus(), q.setSelectionRange(v.length, v.length)); }, 350); }
  if (e.target.id === "i-email") { const v = e.target.value.toLowerCase(); PUB.email = e.target.value; PUB.emailPerso = DOMAINES_PERSO.some(d => v.includes("@" + d)); const a = $("#i-perso"); a && (a.hidden = !PUB.emailPerso); }
});
document.addEventListener("submit", e => {
  e.preventDefault();
  const id = e.target.id;
  if (id === "form-cx") { if ($("#cx-email").value.includes("erreur")) { $("#err-cx").hidden = false; return; } connecter(); }
  if (id === "form-ins") { PUB.email = $("#i-email").value; PUB.inscrit = true; rendre(); window.scrollTo(0, 0); }
  if (id === "form-mdp") { PUB.mdp = 2; rendre(); }
  if (id === "form-mdp2") { PUB.mdp = 1; toast("Mot de passe enregistré."); connecter(); }
  if (id === "form-support") { const ref = nouvelleDemande($("#s-objet").value, $("#s-type").value, $("#s-desc").value);
    fenetre({titre: "Demande envoyée", corps: `<div class="alerte ok">Votre demande <strong>${ref}</strong> a été transmise au support par e-mail.</div><p class="discret">Vous la retrouvez dans « Mes demandes », avec son statut. Réponse sous 24 h ouvrées.</p>`, pied: `<button class="btn" data-fermer>Voir mes demandes</button>`});
    auFermer = () => { ongletSup = "demandes"; rendre(); }; }
});
window.addEventListener("hashchange", () => { S.menuMobile = false; S.deroulant = null; fermerFenetre(); rendre(); const m = $("#contenu"); window.scrollTo(0, 0); m && m.focus && m.focus({preventScroll: true}); });
rendre();
}
