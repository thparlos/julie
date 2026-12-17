/* Journal d'appels : le fil d'un client s'ouvre dans le panneau de droite sans recharger la page. */
(function () {
  const grille = document.querySelector(".journal-grille");
  const panneau = document.getElementById("panneau-fil");
  if (!grille || !panneau) return;
  const hotel = grille.dataset.hotel;
  function marquer(id) {
    document.querySelectorAll(".appel.actif").forEach(e => e.classList.remove("actif"));
    const a = id && document.getElementById("appel-" + id);
    if (a) a.classList.add("actif");
  }
  function fermer() {
    panneau.hidden = true; panneau.innerHTML = ""; grille.classList.remove("avec-fil"); marquer(null);
    const u = new URL(location.href); u.searchParams.delete("fil"); u.hash = ""; history.replaceState(null, "", u);
  }
  document.addEventListener("click", async (ev) => {
    if (ev.target.closest("[data-fermer-fil]")) { ev.preventDefault(); fermer(); return; }
    const lien = ev.target.closest("a[data-fil]");
    if (!lien || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    ev.preventDefault();
    const id = lien.dataset.fil;
    try {
      const r = await fetch(`/h/${hotel}/journal/fil/${id}`, {credentials: "same-origin"});
      if (!r.ok) throw new Error(r.status);
      panneau.innerHTML = await r.text();
    } catch (e) { location.href = lien.href; return; }
    panneau.hidden = false; grille.classList.add("avec-fil"); marquer(id);
    const u = new URL(location.href); u.searchParams.set("fil", id); u.hash = ""; history.replaceState(null, "", u);
    if (window.innerWidth < 980) panneau.scrollIntoView({behavior: "smooth", block: "start"});
  });
})();
