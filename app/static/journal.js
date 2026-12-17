/* Journal d'appels : un clic sur un appel ouvre, sans recharger la page, son parcours en schéma et la fiche de
   son client ; la liste se réduit à gauche. Un clic sur un autre appel de la fiche met le parcours à jour. */
(function () {
  const grille = document.querySelector(".journal-grille");
  const volet = document.getElementById("volet-detail");
  if (!grille || !volet) return;
  const hotel = grille.dataset.hotel;
  function marquer(id) {
    document.querySelectorAll(".appel.actif").forEach(e => e.classList.remove("actif"));
    const a = id && document.getElementById("appel-" + id);
    if (a) a.classList.add("actif");
  }
  function adresse(id) {
    const u = new URL(location.href);
    u.searchParams.delete("fil");
    if (id) u.searchParams.set("appel", id); else u.searchParams.delete("appel");
    u.hash = ""; history.replaceState(null, "", u);
  }
  function fermer() {
    volet.hidden = true; volet.innerHTML = ""; grille.classList.remove("avec-detail"); marquer(null); adresse(null);
  }
  async function ouvrir(id, secours) {
    try {
      const r = await fetch(`/h/${hotel}/journal/appel/${id}`, {credentials: "same-origin"});
      if (!r.ok) throw new Error(r.status);
      volet.innerHTML = await r.text();
    } catch (e) { if (secours) location.href = secours; return; }
    volet.hidden = false; grille.classList.add("avec-detail"); marquer(id); adresse(id);
    const carte = document.getElementById("appel-" + id);
    if (carte) carte.scrollIntoView({block: "nearest"});
    if (window.innerWidth < 1100) volet.scrollIntoView({behavior: "smooth", block: "start"});
  }
  document.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-fermer-detail]")) { ev.preventDefault(); fermer(); return; }
    const cible = ev.target.closest("[data-appel]");
    if (!cible || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    const lien = ev.target.closest("a");
    if (lien && !lien.hasAttribute("data-appel")) return;        // autre lien dans la carte : on le suit
    if (window.getSelection && String(window.getSelection())) return;   // texte sélectionné : pas d'ouverture
    ev.preventDefault();
    ouvrir(cible.dataset.appel, lien ? lien.href : null);
  });
  document.addEventListener("keydown", (ev) => {
    const li = ev.target.closest && ev.target.closest("li[data-appel]");
    if (li && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); ouvrir(li.dataset.appel, null); }
  });
})();
