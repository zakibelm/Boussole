// Gestes et mouvements de Z12 PM. Sans ce fichier, chaque lien et chaque formulaire marche encore.
(() => {
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const root = document.documentElement;
const mark = (element, on) => (on ? element.setAttribute("aria-current", "true") : element.removeAttribute("aria-current"));
const save = (key, value) => { try { localStorage.setItem(key, value); } catch { /* navigation privée */ } };
const moving = !matchMedia("(prefers-reduced-motion: reduce)").matches && !!window.gsap;
if (moving) gsap.registerPlugin(Flip);
const enter = (selector, from = {}) => {
  const items = $$(selector).filter((e) => e.offsetParent);
  if (moving && items.length) {
    gsap.from(items, { y: 14, opacity: 0.01, duration: 0.42, stagger: { amount: 0.22 }, ease: "power3.out",
      clearProps: "transform,opacity", ...from });
  }
};
const grow = (selector) => {
  const items = $$(selector).filter((e) => e.offsetParent);
  if (moving && items.length) {
    gsap.from(items, { scaleX: 0, transformOrigin: "0 50%", duration: 0.5, stagger: { amount: 0.3 },
      ease: "power2.out", clearProps: "transform" });
  }
};
// Le chiffre roule jusqu'au pourcentage et l'anneau se remplit.
const dial = (box, from = 0, arcs = true) => {
  const number = box && $(".n[data-pct]", box);
  if (!moving || !number) return;
  const text = number.textContent, count = { v: from };
  gsap.to(count, { v: +number.dataset.pct, duration: 0.6, ease: "power3.out",
    onUpdate: () => { number.textContent = `${Math.round(count.v)} %`; },
    onComplete: () => { number.textContent = text; } });
  if (arcs) {
    $$(".arc", box).forEach((arc, i) => gsap.from(arc, { attr: { "stroke-dasharray": "0 100" },
      duration: 0.6, delay: i * 0.08, ease: "power3.out" }));
  }
};

// Menu, mode clair ou sombre
const menu = $("#menu"), mode = $("#mode");
$("#ouvre").addEventListener("click", (e) => { e.stopPropagation(); menu.classList.add("on"); $("nav a", menu).focus(); });
document.addEventListener("click", (e) => { if (!e.target.closest("#menu")) menu.classList.remove("on"); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu.classList.remove("on"); });
$("#plier").addEventListener("click", () => save("z12pm-menu", root.classList.toggle("etroit") ? "etroit" : "large"));
const system = matchMedia("(prefers-color-scheme: dark)");
const dark = () => (root.dataset.theme ? root.dataset.theme === "dark" : system.matches);
const showMode = () => {
  $("span", mode).textContent = tr(dark() ? "Mode clair" : "Mode sombre");
  mode.title = $("span", mode).textContent;
  $("svg", mode).innerHTML = dark()
    ? '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.600 5.600l1.400 1.400M17 17l1.400 1.400M5.600 18.400 7 17M17 7l1.400-1.400"/>'
    : '<path d="M20 14.500A8.500 8.500 0 0 1 9.500 4a8.500 8.500 0 1 0 10.500 10.500z"/>';
};
mode.addEventListener("click", () => { root.dataset.theme = dark() ? "light" : "dark"; save("z12pm-mode", root.dataset.theme); showMode(); });
system.addEventListener("change", showMode);
showMode();

// Fenêtres
for (const b of $$("[data-dialog]")) b.addEventListener("click", () => $(`#${b.dataset.dialog}`).showModal());
for (const b of $$("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());

// Projets : la liste à gauche, le détail à droite. L'anneau de la ligne vole dans le détail.
const rows = $$(".pl"), pct = (box) => +($(".n[data-pct]", box)?.dataset.pct ?? 0);
const choose = (row) => {
  const next = $(`#volet-${row.dataset.p}`), current = $(".volet:not([hidden])");
  if (next === current) return;
  const flight = moving && Flip.getState($(".an", row));
  rows.forEach((r) => mark(r, r === row));
  current.hidden = true; next.hidden = false;
  dial(next, pct(current), false);
  if (flight) {
    Flip.from(flight, { targets: $(".cad", next), duration: 0.5, ease: "power3.inOut", scale: true, clearProps: "transform" });
    gsap.from($$(".tete > :not(.hero), .cote > *, .apres", next), { opacity: 0.01, y: 10, duration: 0.35, delay: 0.12,
      stagger: 0.035, ease: "power2.out", clearProps: "transform,opacity" });
  }
};
rows.forEach((row, i) => {
  // Premier clic : l'aperçu à droite. Deuxième clic, « Ouvrir » ou téléphone : le projet.
  row.addEventListener("click", (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest(".o") || innerWidth < 1000 || row.hasAttribute("aria-current")) return;
    e.preventDefault(); choose(row);
  });
  row.addEventListener("keydown", (e) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key], to = step && rows[i + step];
    if (to) { e.preventDefault(); $(".choix", to).focus(); choose(to); }
  });
});
$("#cherche")?.addEventListener("input", (e) => {
  const wanted = e.target.value.toLowerCase();
  rows.forEach((r) => { r.hidden = !$("b", r).textContent.toLowerCase().includes(wanted); });
  $$(".liste > h3").forEach((h) => {
    let row = h.nextElementSibling, seen = false;
    while (row?.matches(".pl")) { seen ||= !row.hidden; row = row.nextElementSibling; }
    h.hidden = !seen;
  });
  $(".rien").hidden = rows.some((r) => !r.hidden);
});

// Page d'un projet : une section à la fois, d'après l'adresse
const tabs = $$("#onglets a"), sections = $$(".volet-p");
const show = (animate) => {
  if (!tabs.length) return;
  // Après une saisie refusée, l'adresse est celle du formulaire : on rouvre sa section.
  const refused = { costs: "couts", time: "temps", kanban: "kanban" }[location.pathname.split("/").findLast((x) => /^(costs|time|kanban)$/.test(x))];
  const wanted = location.hash.slice(1) || refused;
  const id = sections.some((s) => s.id === wanted) ? wanted : "rapport";
  sections.forEach((s) => { s.hidden = s.id !== id; });
  $(".pj").hidden = id === "rapport";
  tabs.forEach((t) => {
    const here = t.hash === `#${id}`;
    mark(t, here);
    if (here) t.scrollIntoView({ block: "nearest", inline: "nearest" });
  });
  // Le navigateur défile vers l'ancre; la section doit s'ouvrir par le haut.
  const top = () => { scrollTo(0, 0); $(".sec").scrollTop = 0; };
  top(); requestAnimationFrame(top);
  if (id === "rapport") { enter(".bento > *", { y: 16 }); enter(".bilan li", { y: 8 }); dial($("#rapport")); grow(".mini-g i"); }
  else if (animate) enter(`#${id} .ac, #${id} tbody tr, #${id} .g-row, #${id} form`, { duration: 0.32 });
  if (id === "gantt") grow(".g-bar");
};
addEventListener("hashchange", () => show(true));
show(true);

// Glisser une action d'une colonne à l'autre envoie le même formulaire que « Déplacer »
let dragged = null;
document.addEventListener("dragstart", (e) => {
  dragged = e.target.closest?.(".ac");
  if (dragged) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ""); }
});
document.addEventListener("dragover", (e) => {
  const column = dragged && e.target.closest?.("[data-col]");
  $$(".over").forEach((c) => c !== column && c.classList.remove("over"));
  if (column) { e.preventDefault(); column.classList.add("over"); }
});
document.addEventListener("dragend", () => { dragged = null; $$(".over").forEach((c) => c.classList.remove("over")); });
document.addEventListener("drop", (e) => {
  const column = dragged && e.target.closest?.("[data-col]");
  if (!column) return;
  e.preventDefault();
  const form = $("form.move", dragged);
  if (!form || column.contains(dragged)) return;
  form.elements.to.value = column.dataset.col;
  column.append(dragged);
  form.submit();
});

// Entrées
enter(".cinq > *", { y: 8 });
enter(".pl, .carte, .flux .card, .page .g-row");
if (!tabs.length) { grow(".page .g-bar"); enter(".volet:not([hidden])", { y: 16 }); dial($(".volet:not([hidden])")); }
})();
