/* Fiche d'une demande : un clic sur un appel (frise ou fiche du client) ouvre son parcours dans une fenêtre, comme dans
   le journal ; « Ouvrir en grand » montre toute la frise d'un coup d'œil. Échap ou un clic à côté referme. */
(function () {
  const hotel = location.pathname.split("/")[2];
  const grand = document.getElementById("fenetre-grand");
  const appel = document.getElementById("fenetre-appel");
  if (!grand || !appel) return;
  let retour = null;
  function fermer() { [grand, appel].forEach(f => { f.hidden = true; }); document.body.classList.remove("fenetre-ouverte");
    if (retour) retour.focus(); }
  function montrer(f) { retour = document.activeElement; f.hidden = false; document.body.classList.add("fenetre-ouverte");
    f.querySelector("[data-fermer]").focus(); }
  async function ouvrirAppel(id) {
    const corps = appel.querySelector(".corps");
    corps.innerHTML = '<p class="discret">Chargement du parcours…</p>';
    grand.hidden = true; montrer(appel);
    try {
      const r = await fetch(`/h/${hotel}/journal/appel/${id}`, {credentials: "same-origin"});
      if (!r.ok) throw new Error(r.status);
      corps.innerHTML = await r.text();
    } catch (e) { location.href = `/h/${hotel}/journal/appel/${id}`; }
  }
  document.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-fermer], [data-fermer-detail]") || ev.target.classList.contains("dem-fenetre")) {
      ev.preventDefault(); fermer(); return;
    }
    if (ev.target.closest("[data-agrandir]")) {
      const frise = document.querySelector(".dem-centre .frise");
      grand.querySelector(".corps").replaceChildren(frise.cloneNode(true)); montrer(grand); return;
    }
    const cible = ev.target.closest("[data-appel]");
    if (cible) { ev.preventDefault(); ouvrirAppel(cible.dataset.appel); }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") { fermer(); return; }
    const li = ev.target.closest && ev.target.closest("[data-appel]");
    if (li && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); ouvrirAppel(li.dataset.appel); }
  });
})();
