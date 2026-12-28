// Lu avant l'affichage : mode clair ou sombre et langue choisis dans ce navigateur (ADR 0016).
(() => {
  const read = (key) => { try { return localStorage.getItem(key); } catch { return null; } };
  const root = document.documentElement, mode = read("z12pm-mode"), lang = read("z12pm-langue");
  if (mode === "light" || mode === "dark") root.dataset.theme = mode;
  if (read("z12pm-menu") === "etroit") root.classList.add("etroit");
  root.classList.add("js");
  if (lang === "en" || lang === "ar") {
    root.lang = lang;
    root.dir = lang === "ar" ? "rtl" : "ltr";
    // La page attend sa traduction; elle s'affiche quand même si le script ne répond pas.
    root.classList.add("attend");
    setTimeout(() => root.classList.remove("attend"), 1500);
  }
})();
