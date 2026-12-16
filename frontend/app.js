// DocAgent : interface web (sans framework, servie par l'API FastAPI).
// Les données viennent toutes de l'API : /health, /analyze*, /projects/{id}/...

const main = document.getElementById("main");
const statusEl = document.getElementById("model-status");
const toastEl = document.getElementById("toast");

const state = {
  health: null,
  source: "git",          // onglet de l'accueil : git | zip
  zipFile: null,
  project: null,          // résumé renvoyé par /analyze
  elements: [],
  issues: [],
  issuesByKey: new Map(),
  file: null,
  tab: "copie",
  onlyTodo: false,
  proposals: new Map(),   // key -> proposition de l'agent
  editing: new Set(),     // éléments déjà dans le patch qu'on rouvre pour les modifier
  kept: new Map(),        // key -> {file, qualname, docstring}
  qa: [],
  patches: new Map(),    // key -> patch généré pour cette docstring seule
};

// --------------------------------------------------------------------------- outils

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;
const pct = (x) => `${Math.round(x)} %`;
const nf = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.json !== undefined) {
    opts.method = opts.method || "POST";
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(opts.json);
    delete opts.json;
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    throw new Error("L'API ne répond pas. Vérifiez qu'elle tourne (uvicorn api.main:app).");
  }
  let data = null;
  try { data = await res.json(); } catch { /* corps vide */ }
  if (!res.ok) {
    let msg = data && data.detail;
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join(" ");
    throw new Error(msg || `Erreur ${res.status}.`);
  }
  return data;
}

let toastTimer;
function toast(msg) {
  toastEl.textContent = msg;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 3200);
}

const store = {
  get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { v == null ? sessionStorage.removeItem(k) : sessionStorage.setItem(k, v); } catch { /* stockage indisponible */ } },
};

// Les docstrings proposées, corrigées et retenues sont gardées dans le navigateur :
// elles survivent à un rafraîchissement de la page (F5).
function editsKey(p) {
  // même projet relu une deuxième fois (démo, même dépôt) : on retrouve les corrections
  return `docagent.edits.v2.${p.source === "archive .zip" ? `zip:${zipName(p) || p.project_id}` : p.source}`;
}
function saveEdits() {
  if (!state.project) return;
  try { localStorage.setItem(editsKey(state.project), JSON.stringify({ p: [...state.proposals], k: [...state.kept], t: [...state.patches] })); } catch { /* stockage plein ou bloqué */ }
}
function loadEdits() {
  try {
    const d = JSON.parse(localStorage.getItem(editsKey(state.project)) || "null");
    if (!d) return;
    const keys = new Set(state.elements.map((e) => e.key));
    state.proposals = new Map(d.p.filter(([k]) => keys.has(k)));
    state.kept = new Map(d.k.filter(([k]) => keys.has(k)));
    state.patches = new Map((d.t || []).filter(([k]) => state.kept.has(k)));
  } catch { /* données illisibles : on repart de zéro */ }
}

// Générateur pseudo-aléatoire : le même élément reçoit toujours le même trait de stylo.
function rng(seedStr) {
  let h = 1779033703 ^ seedStr.length;
  for (let i = 0; i < seedStr.length; i++) { h = Math.imul(h ^ seedStr.charCodeAt(i), 3432918353); h = (h << 13) | (h >>> 19); }
  return () => {
    h = Math.imul(h ^ (h >>> 16), 2246822507); h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967296;
  };
}

// Ellipse tracée à la main : rayon irrégulier et léger dépassement à la fin du trait.
function penEllipse(w, h, seed) {
  const r = rng(seed);
  const cx = w / 2, cy = h / 2, rx = w / 2 - 6, ry = h / 2 - 6;
  const a0 = -2.2 + r() * 0.4, sweep = Math.PI * 2 + 0.55;
  const pts = [];
  for (let i = 0; i <= 22; i++) {
    const t = a0 + (sweep * i) / 22;
    const k = 1 + (r() - 0.5) * 0.07 + (i / 22) * 0.06;
    pts.push([cx + Math.cos(t) * rx * k, cy + Math.sin(t) * ry * k]);
  }
  return smooth(pts);
}

function smooth(pts) {
  let d = `M${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    d += ` C${c1[0].toFixed(1)} ${c1[1].toFixed(1)} ${c2[0].toFixed(1)} ${c2[1].toFixed(1)} ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}

// Rectangle « au crayon » : deux passages légèrement décalés.
function penRect(x, y, w, h, seed) {
  const r = rng(seed);
  const j = () => (r() - 0.5) * 2.2;
  const one = () => `M${x + j()} ${y + j()} L${x + w + j()} ${y + j()} L${x + w + j()} ${y + h + j()} L${x + j()} ${y + h + j()} Z`;
  return one() + " " + one();
}

const MARKS = {
  ok: `<svg viewBox="0 0 30 30" aria-hidden="true"><path d="M5 16c3 2 5.2 4.8 7 8 3.6-8 8.6-14 15-19" fill="none" stroke="var(--vert)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  ecart: `<svg viewBox="0 0 30 30" aria-hidden="true"><path d="M7 6c5 6 10.5 12.5 17 19.5M24.5 5.5C18 12 12.5 18.5 6 25" fill="none" stroke="var(--rouge)" stroke-width="2.6" stroke-linecap="round"/></svg>`,
  manquant: `<svg viewBox="0 0 30 30" aria-hidden="true"><path d="M4.5 25C8.5 18 11.5 11.5 15 5.5c3.2 6.5 6.4 12.5 10.5 19" fill="none" stroke="var(--rouge)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  a_verifier: `<svg viewBox="0 0 30 30" aria-hidden="true"><text x="9" y="25" font-family="Playwrite FR Moderne, cursive" font-size="22" fill="var(--rouge)">?</text></svg>`,
};
const TICK = `<svg class="tick" viewBox="0 0 30 30" aria-hidden="true"><path d="M5 16c3 2 5.2 4.8 7 8 3.6-8 8.6-14 15-19" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

// --------------------------------------------------------------------------- coloration Python

const KW = new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield".split(" "));
const TOKEN = /(#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?'''|[rbfu]{0,2}"(?:\\.|[^"\\\n])*"|[rbfu]{0,2}'(?:\\.|[^'\\\n])*')|(@[\w.]+)|\b(\d[\d_.]*)\b|\b([A-Za-z_]\w*)\b/g;

function highlightPython(src, firstLine = 1) {
  const tokens = [];
  let last = 0, prevWord = "";
  for (const m of src.matchAll(TOKEN)) {
    if (m.index > last) tokens.push(["", src.slice(last, m.index)]);
    let cls = "";
    if (m[1]) cls = "c";
    else if (m[2]) cls = "s";
    else if (m[3]) cls = "d";
    else if (m[4]) cls = "n";
    else if (m[5]) {
      if (prevWord === "def" || prevWord === "class") cls = "f";
      else if (KW.has(m[5])) cls = "k";
      prevWord = m[5];
    }
    tokens.push([cls, m[0]]);
    last = m.index + m[0].length;
  }
  if (last < src.length) tokens.push(["", src.slice(last)]);

  const lines = [[]];
  for (const [cls, text] of tokens) {
    text.split("\n").forEach((part, i) => {
      if (i > 0) lines.push([]);
      if (part) lines[lines.length - 1].push(cls ? `<span class="${cls}">${esc(part)}</span>` : esc(part));
    });
  }
  if (lines.length > 1 && lines[lines.length - 1].length === 0) lines.pop();
  return lines.map((l, i) => `<span class="ln" data-n="${firstLine + i}">${l.join("") || " "}</span>`).join("");
}

// --------------------------------------------------------------------------- état du modèle

async function loadHealth() {
  try {
    const h = await api("/health");
    state.health = h;
    const m = h.modele || {};
    statusEl.innerHTML = m.mode === "modele"
      ? `Résumés rédigés par <strong>CodeT5-small fine-tuné</strong>, <span class="surligne">notre propre modèle</span>.`
      : `Notre modèle n'est pas chargé : les résumés utilisent un gabarit. <span title="${esc(m.erreur || "")}">Pourquoi ?</span>`;
  } catch (e) {
    statusEl.textContent = e.message;
  }
}

// --------------------------------------------------------------------------- accueil

function renderHome() {
  store.set("docagent.project", null);
  document.title = "DocAgent, la doc corrigée comme une copie";
  main.innerHTML = `
  <div class="wrap home">
    <section class="home-intro" aria-labelledby="titre">
      <h1 id="titre">Votre code a changé. Sa documentation, pas toujours.</h1>
      <p class="lede">DocAgent relit un projet Python comme un professeur relit une copie&nbsp;: il rédige les docstrings qui manquent et corrige celles qui ne disent plus la vérité.</p>
      <ul class="home-facts">
        <li>${TICK.replace('class="tick"', "")}<span>Les résumés sont écrits par <span class="surligne">notre propre modèle</span>, CodeT5-small fine-tuné sur 100&nbsp;000 fonctions Python.</span></li>
        <li>${TICK.replace('class="tick"', "")}<span>Le code est lu, jamais exécuté.</span></li>
        <li>${TICK.replace('class="tick"', "")}<span>Rien n'est écrit dans votre dépôt&nbsp;: vous relisez, puis vous appliquez un patch.</span></li>
      </ul>

      <figure class="demo-copy">
        <div class="sheet" aria-label="Exemple de correction">
          <p class="note-marge" style="top:58px">À revoir</p>
          <div class="copie-doc"><span class="sig">def open_account(holder, initial_deposit=0.0):</span>
    """Create a new account for a customer.

    Args:
        <del class="rature">customer</del><ins class="correction">holder</ins> (str): name of the account holder.
        initial_deposit (float): first deposit.
    """</div>
          <p class="remarque" style="margin-top:10px">Le paramètre a été renommé, la docstring n'a pas suivi.</p>
        </div>
        <figcaption class="demo-caption">Un vrai écart trouvé par DocAgent dans le projet de démonstration.</figcaption>
      </figure>
    </section>

    <section class="home-form" aria-labelledby="titre-form">
      <div class="sheet">
        <p class="note-marge" style="top:40px">Lecture seule</p>
        <h2 id="titre-form">Quel projet relire&nbsp;?</h2>
        <p class="sub">Choisissez d'où vient le code.</p>
        <div class="source-tabs" role="tablist" aria-label="Source du code">
          ${[["git", "Dépôt GitHub"], ["zip", "Archive .zip"]]
            .map(([k, label]) => `<button role="tab" type="button" data-source="${k}" aria-selected="${state.source === k}">${label}</button>`).join("")}
        </div>
        <form id="analyze-form" novalidate>
          <div class="source-panel" data-panel="git" ${state.source !== "git" ? "hidden" : ""}>
            <div class="field">
              <label for="repo">Adresse du dépôt</label>
              <input class="input" id="repo" name="repo" type="url" inputmode="url" placeholder="https://github.com/pallets/click" autocomplete="off">
              <span class="hint">Dépôt public, en https.</span>
            </div>
            <label class="check"><input type="checkbox" id="incr"><span><strong>Comparer avec une version précédente</strong><br><span class="hint">Repère les paramètres ajoutés, renommés ou supprimés depuis ce commit. C'est le mode le plus fiable.</span></span></label>
            <div class="field" id="ref-field" hidden>
              <label for="ref">Commit de référence</label>
              <input class="input" id="ref" value="HEAD~1" autocomplete="off" spellcheck="false">
              <span class="hint">Un hash, une branche ou HEAD~n.</span>
            </div>
          </div>
          <div class="source-panel" data-panel="zip" ${state.source !== "zip" ? "hidden" : ""}>
            <label class="drop" id="drop" tabindex="0">
              <input type="file" id="zip" accept=".zip,application/zip" hidden>
              <strong id="drop-title">${state.zipFile ? esc(state.zipFile.name) : "Déposez une archive .zip ici"}</strong>
              <span>${state.zipFile ? "Cliquez pour en choisir une autre." : "ou cliquez pour la choisir. 50 Mo au maximum."}</span>
            </label>
          </div>
          <div class="form-actions">
            <button class="btn" type="submit" id="go">Analyser le projet</button>
          </div>
          <div id="form-error" class="error-box" role="alert" hidden></div>
        </form>
      </div>
    </section>
  </div>`;

  main.querySelectorAll("[data-source]").forEach((b) => b.addEventListener("click", () => {
    state.source = b.dataset.source;
    main.querySelectorAll("[data-source]").forEach((x) => x.setAttribute("aria-selected", x === b));
    main.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== state.source; });
  }));
  const incr = main.querySelector("#incr");
  incr.addEventListener("change", () => { main.querySelector("#ref-field").hidden = !incr.checked; });

  const drop = main.querySelector("#drop"), zip = main.querySelector("#zip");
  const setZip = (f) => {
    if (!f) return;
    state.zipFile = f;
    drop.querySelector("strong").textContent = f.name;
    drop.querySelector("span").textContent = "Cliquez pour en choisir une autre.";
  };
  zip.addEventListener("change", () => setZip(zip.files[0]));
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zip.click(); } });
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("is-over"); }));
  drop.addEventListener("drop", (e) => setZip(e.dataTransfer.files[0]));

  main.querySelector("#analyze-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const err = main.querySelector("#form-error");
    err.hidden = true;
    let job;
    if (state.source === "git") {
      const url = main.querySelector("#repo").value.trim();
      if (!/^https:\/\/\S+$/.test(url)) {
        err.textContent = "Entrez l'adresse https du dépôt, par exemple https://github.com/pallets/click.";
        err.hidden = false; main.querySelector("#repo").focus(); return;
      }
      const ref = incr.checked ? main.querySelector("#ref").value.trim() || null : null;
      job = { label: url.replace(/^https:\/\/(www\.)?github\.com\//, "").replace(/\.git$/, ""), ref,
        run: () => api("/analyze", { json: { repo_url: url, base_ref: ref } }) };
    } else if (state.source === "zip") {
      if (!state.zipFile) { err.textContent = "Choisissez d'abord une archive .zip."; err.hidden = false; return; }
      const fd = new FormData(); fd.append("file", state.zipFile);
      const zipName = state.zipFile.name.replace(/\.zip$/i, "");
      job = { label: state.zipFile.name, ref: null, run: async () => {
        const r = await api("/analyze/upload", { method: "POST", body: fd });
        // l'API ne connaît pas le nom du fichier : on le garde pour le titre et les corrections
        try { localStorage.setItem(`docagent.zipname.${r.project_id}`, zipName); } catch { /* stockage bloqué */ }
        return r;
      } };
    }
    runAnalysis(job);
  });
}

// --------------------------------------------------------------------------- analyse en cours

const STEPS = [
  ["Charger le projet", "Clonage du dépôt ou lecture de l'archive."],
  ["Lire le code", "Analyse statique avec le module ast, sans rien exécuter."],
  ["Comparer avec la version de référence", "Ce qui a changé dans les signatures depuis ce commit."],
  ["Chercher les écarts", "Paramètres oubliés, renommés ou supprimés, docstrings absentes."],
  ["Indexer pour les questions", "Embeddings MiniLM rangés dans ChromaDB."],
];

async function runAnalysis(job) {
  main.innerHTML = `
  <div class="wrap">
    <div class="sheet progress-sheet" aria-live="polite">
      <h2>Relecture de ${esc(job.label)}</h2>
      <p class="sub">L'agent suit ces étapes dans l'ordre. Un gros dépôt peut prendre une minute.</p>
      <ol class="steps">${STEPS.map(([t, d], i) => `
        <li data-i="${i}"><span><span class="step-title">${t}</span><span class="step-detail">${i === 2 && !job.ref ? "Sautée : pas de version de référence choisie." : d}</span></span></li>`).join("")}
      </ol>
      <div id="progress-error" hidden></div>
    </div>
  </div>`;
  const items = [...main.querySelectorAll(".steps li")];
  let cur = 0;
  const skip = (i) => i === 2 && !job.ref;
  const show = (n) => items.forEach((li, i) => {
    li.classList.toggle("is-skip", skip(i) && i < n);
    li.classList.toggle("is-done", i < n && !skip(i));
    li.classList.toggle("is-current", i === n);
    li.querySelector(".tick")?.remove();
    li.querySelector(".pulse")?.remove();
    if (i < n && !skip(i)) li.insertAdjacentHTML("afterbegin", TICK);
    if (i === n) li.querySelector(".step-title").insertAdjacentHTML("afterend", `<span class="pulse" aria-hidden="true"></span>`);
  });
  show(0);
  const timer = setInterval(() => { if (cur < STEPS.length - 1) show(++cur); }, 900);
  try {
    const summary = await job.run();
    clearInterval(timer);
    show(STEPS.length);
    await new Promise((r) => setTimeout(r, 450));
    await openProject(summary);
  } catch (e) {
    clearInterval(timer);
    main.querySelectorAll(".pulse").forEach((p) => p.remove());
    const box = main.querySelector("#progress-error");
    box.hidden = false;
    box.innerHTML = `<div class="error-box" role="alert">${esc(e.message)}</div>
      <div class="form-actions"><button class="btn btn--ghost" type="button" data-action="home">Revenir à l'accueil</button></div>`;
  }
}

// --------------------------------------------------------------------------- projet

async function openProject(summary) {
  const pid = summary.project_id;
  const [elements, issues] = await Promise.all([
    api(`/projects/${pid}/elements`),
    api(`/projects/${pid}/issues`),
  ]);
  Object.assign(state, {
    project: summary, elements, issues,
    issuesByKey: new Map(), proposals: new Map(), kept: new Map(), editing: new Set(), qa: [], patches: new Map(),
    tab: "copie", onlyTodo: false,
  });
  for (const i of issues) {
    if (!state.issuesByKey.has(i.key)) state.issuesByKey.set(i.key, []);
    state.issuesByKey.get(i.key).push(i);
  }
  loadEdits();
  const files = fileList();
  state.file = files.find((f) => f.todo > 0)?.file || files[0]?.file || null;
  store.set("docagent.project", pid);
  renderProject(true);
}

function fileList() {
  const map = new Map();
  for (const el of state.elements) {
    if (!map.has(el.file)) map.set(el.file, { file: el.file, n: 0, todo: 0 });
    const f = map.get(el.file);
    f.n++;
    if (state.issuesByKey.has(el.key) && !state.kept.has(el.key)) f.todo++;
  }
  return [...map.values()].sort((a, b) => a.file.localeCompare(b.file));
}

function zipName(p) {
  try { return localStorage.getItem(`docagent.zipname.${p.project_id}`); } catch { return null; }
}

function isBankDemo() {
  return state.elements.some((e) => e.file.startsWith("bank/"));
}

function projectName(p) {
  if (p.source.startsWith("projet de démonstration")) return "Banque de démonstration";
  if (p.source === "archive .zip") return zipName(p) === "bank_demo" ? "Banque de démonstration" : (zipName(p) || "Archive .zip");
  const m = p.source.match(/github\.com\/([^/\s]+\/[^/\s]+?)(\.git)?$/);
  return m ? m[1] : p.source;
}

function appreciation(stats, ec) {
  const c = stats.couverture;
  const parts = [];
  if (c >= 90) parts.push("Très bien documenté.");
  else if (c >= 75) parts.push("Bien, quelques oublis.");
  else if (c >= 50) parts.push("Peut mieux faire.");
  else parts.push("Documentation insuffisante, à reprendre.");
  if (ec.ecarts) parts.push(plural(ec.ecarts, "écart à corriger.", "écarts à corriger."));
  return parts.join(" ");
}

// Chiffres « après vos corrections » : les éléments dont la docstring est dans le patch
// ne comptent plus comme écarts, et ceux qui n'en avaient pas deviennent documentés.
function liveStats() {
  const s = state.project.stats;
  const left = state.issues.filter((i) => !state.kept.has(i.key));
  const newlyDocumented = state.elements.filter((e) => state.kept.has(e.key) && !e.has_docstring).length;
  const documentes = s.documentes + newlyDocumented;
  return {
    left,
    documentes,
    couverture: s.elements ? (documentes / s.elements) * 100 : 0,
    ecarts: left.filter((i) => i.severity === "ecart").length,
    a_verifier: left.filter((i) => i.severity === "a_verifier").length,
    manquantes: left.filter((i) => i.severity === "manquant").length,
    corrected: state.kept.size,
  };
}

function headHtml(first = false) {
  const p = state.project, s = p.stats, ec = p.ecarts, L = liveStats();
  const mode = p.reference ? `Mode incrémental, comparé à ${esc(p.reference)}.` : "Mode instantané, sans version de référence.";
  const changed = L.corrected > 0;
  const was = (now, before) => (changed && now !== before ? `<small class="avant">au départ ${before}</small>` : "");
  return `
      <div class="note-globale" title="Part des éléments qui ont une docstring${changed ? ", en comptant les corrections du patch" : ""}">
        <svg viewBox="0 0 150 112" aria-hidden="true"><path class="${first ? "trace" : ""}" pathLength="1" style="--len:1" d="${penEllipse(150, 112, p.project_id)}" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>
        <span class="valeur">${pct(L.couverture)}</span>
      </div>
      <div class="project-title">
        <h1>${esc(projectName(p))}</h1>
        <p class="meta">${plural(s.fichiers, "fichier", "fichiers")}, ${plural(s.fonctions_et_methodes, "fonction ou méthode", "fonctions et méthodes")}, ${plural(s.classes, "classe", "classes")}. ${L.documentes} éléments documentés sur ${s.elements}${changed ? ` (${s.documentes} avant vos corrections, ${pct(s.couverture)})` : ""}. ${mode}</p>
        <p class="appreciation remarque">${esc(appreciation({ couverture: L.couverture }, { ecarts: L.ecarts }))}</p>
      </div>
      <div class="counters">
        <button class="counter counter--rouge" type="button" data-goto="ecart"><b>${L.ecarts}</b><span>${L.ecarts > 1 ? "écarts" : "écart"}</span>${was(L.ecarts, ec.ecarts)}</button>
        <button class="counter counter--crayon" type="button" data-goto="a_verifier"><b>${L.a_verifier}</b><span>à vérifier</span>${was(L.a_verifier, ec.a_verifier)}</button>
        <button class="counter" type="button" data-goto="manquant"><b>${L.manquantes}</b><span>sans docstring</span>${was(L.manquantes, ec.docstrings_manquantes)}</button>
      </div>`;
}

function bindHead() {
  main.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", () => {
    setTab("ecarts");
    document.getElementById(`grp-${b.dataset.goto}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }));
}

function renderProject(first = false) {
  const p = state.project, s = p.stats, ec = p.ecarts;
  document.title = `${projectName(p)}, relu par DocAgent`;
  const mode = p.reference ? `Mode incrémental, comparé à ${esc(p.reference)}.` : "Mode instantané, sans version de référence.";
  const tabs = [
    ["copie", "La copie", ""],
    ["ecarts", "Écarts", liveStats().left.length],
    ["questions", "Questions", ""],
    ["architecture", "Architecture", ""],
    ["patch", "Patch", state.kept.size || ""],
  ];
  main.innerHTML = `
  <div class="wrap">
    <section class="project-head" id="project-head" aria-label="Résumé de la relecture">${headHtml(first)}
    </section>

    <div class="tabs" role="tablist" aria-label="Vues du projet">
      ${tabs.map(([k, label, n]) => `<button class="tab" role="tab" type="button" id="tab-${k}" data-tab="${k}" aria-selected="${state.tab === k}" aria-controls="panel">${label}${n !== "" ? `<span class="badge">${n}</span>` : ""}</button>`).join("")}
    </div>
    <section class="sheet" id="panel" role="tabpanel" aria-labelledby="tab-${state.tab}"></section>

    <details class="journal">
      <summary>Journal de l'agent</summary>
      <ol>${p.journal.map((l) => `<li>${esc(l)}</li>`).join("")}</ol>
    </details>
    <p style="margin-top:18px"><button class="btn-link" type="button" data-action="home">Relire un autre projet</button></p>
  </div>`;

  main.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
  main.querySelector('[role="tablist"]').addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const keys = tabs.map((t) => t[0]);
    const i = keys.indexOf(state.tab) + (e.key === "ArrowRight" ? 1 : -1);
    setTab(keys[(i + keys.length) % keys.length], true);
  });
  bindHead();
  renderPanel();
}

function setTab(tab, focus = false) {
  state.tab = tab;
  main.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
  main.querySelector("#panel").setAttribute("aria-labelledby", `tab-${tab}`);
  if (focus) main.querySelector(`#tab-${tab}`).focus();
  renderPanel();
}

function updateBadges() {
  const b = main.querySelector('#tab-patch');
  if (b) b.innerHTML = `Patch${state.kept.size ? `<span class="badge">${state.kept.size}</span>` : ""}`;
  const e = main.querySelector('#tab-ecarts');
  if (e) e.innerHTML = `Écarts<span class="badge">${liveStats().left.length}</span>`;
  const head = main.querySelector("#project-head");
  if (head) { head.innerHTML = headHtml(); bindHead(); }
  for (const f of fileList()) {
    const cnt = main.querySelector(`[data-file="${CSS.escape(f.file)}"] .cnt`);
    if (cnt) { cnt.textContent = f.todo || "✓"; cnt.classList.toggle("ok", !f.todo); }
  }
}

function renderPanel() {
  const panel = main.querySelector("#panel");
  ({ copie: renderCopie, ecarts: renderEcarts, questions: renderQuestions, architecture: renderArchitecture, patch: renderPatch })[state.tab](panel);
}

// --------------------------------------------------------------------------- onglet : la copie

const KIND = { fonction: "fonction", methode: "méthode", classe: "classe" };

function shortRemark(i) {
  const d = i.detail || {};
  switch (i.type) {
    case "docstring_manquante": return "Docstring manquante.";
    case "parametre_non_documente": return `« ${d.parametre} » n'est pas décrit.`;
    case "parametre_inexistant": return d.remplacant ? `« ${d.parametre} » n'existe plus : « ${d.remplacant} » ?` : `« ${d.parametre} » n'existe plus.`;
    case "parametre_renomme_probable": return `« ${d.ancien_nom} » s'appelle maintenant « ${d.parametre} ».`;
    case "parametre_non_mentionne": return `Et « ${d.parametre} » ?`;
    default: return i.message;
  }
}

function verdictOf(issues) {
  if (!issues || !issues.length) return "ok";
  if (issues.some((i) => i.severity === "ecart")) return "ecart";
  if (issues.some((i) => i.severity === "manquant")) return "manquant";
  return "a_verifier";
}

// Docstring affichée avec les mots faux raturés et la correction écrite au stylo rouge.
function markedDocstring(doc, issues) {
  let html = esc(doc);
  // Un seul paramètre disparu et un seul paramètre non décrit : c'est très probablement un renommage.
  const gone = (issues || []).filter((i) => i.type === "parametre_inexistant" && !(i.detail || {}).remplacant);
  const undocumented = (issues || []).filter((i) => i.type === "parametre_non_documente");
  const guess = gone.length === 1 && undocumented.length === 1 ? `${undocumented[0].detail.parametre} ?` : null;
  for (const i of issues || []) {
    const d = i.detail || {};
    let wrong = null, right = null;
    if (i.type === "parametre_inexistant") { wrong = d.parametre; right = d.remplacant || guess; }
    if (i.type === "parametre_renomme_probable") { wrong = d.ancien_nom; right = d.parametre; }
    if (!wrong) continue;
    const w = wrong.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const mark = (pre, word) => `${pre}<del class="rature">${word}</del>${right ? `<ins class="correction">${esc(right)}</ins>` : ""}`;
    const tries = [
      new RegExp(`(:param\\s+(?:[\\w\\[\\], ]+\\s+)?)(${w})(?=:)`),
      new RegExp(`(^[ \\t]+\\*{0,2})(${w})(?=[ \\t]*[(:])`, "m"),
      new RegExp(`(^|[^\\w])(${w})(?![\\w])`),
    ];
    for (const re of tries) {
      if (re.test(html)) { html = html.replace(re, (_, pre, word) => mark(pre, word)); break; }
    }
  }
  return html;
}

function signatureHtml(el) {
  const sig = esc(el.signature);
  const name = esc(el.name);
  return sig.replace(new RegExp(`(def |class )(${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`), `$1<span class="nom">$2</span>`);
}

function renderCopie(panel) {
  const files = fileList();
  if (!files.length) {
    panel.innerHTML = `<div class="empty"><h2>Aucun fichier Python trouvé</h2><p>Le dépôt ne contient pas de fichier .py lisible. Essayez avec un autre projet.</p></div>`;
    return;
  }
  const file = files.find((f) => f.file === state.file) || files[0];
  state.file = file.file;
  let els = state.elements.filter((e) => e.file === file.file).sort((a, b) => a.lineno - b.lineno);
  if (state.onlyTodo) els = els.filter((e) => state.issuesByKey.has(e.key));

  panel.innerHTML = `
    <div class="files-bar">
      <h2 id="files-h">Fichiers du projet</h2>
      <ul class="files" aria-labelledby="files-h">
        ${files.map((f) => `<li><button type="button" data-file="${esc(f.file)}" aria-current="${f.file === file.file}">${esc(f.file)}<span class="cnt ${f.todo ? "" : "ok"}">${f.todo ? f.todo : "✓"}</span></button></li>`).join("")}
      </ul>
      <div class="filter">
        <label><input type="checkbox" id="only-todo" ${state.onlyTodo ? "checked" : ""}> Afficher seulement ce qui est à corriger</label>
      </div>
    </div>
    <h2 class="file-title">${esc(file.file)}</h2>
    <p class="file-sub">${plural(file.n, "élément", "éléments")}, ${file.todo ? plural(file.todo, "à corriger", "à corriger") : "rien à corriger"}.</p>
    <div class="elements">
      ${els.length ? els.map(elementHtml).join("") : `<div class="empty"><p>Rien à corriger dans ce fichier.</p></div>`}
    </div>`;

  panel.querySelectorAll("[data-file]").forEach((b) => b.addEventListener("click", () => { state.file = b.dataset.file; renderCopie(panel); }));
  panel.querySelector("#only-todo").addEventListener("change", (e) => { state.onlyTodo = e.target.checked; renderCopie(panel); });
  panel.querySelectorAll(".element").forEach(bindElement);
  panel.querySelectorAll(".proposal textarea").forEach(fitTextarea);
}

function elementHtml(el) {
  const issues = state.issuesByKey.get(el.key) || [];
  const fixed = state.kept.has(el.key);
  const editing = fixed && state.editing.has(el.key);
  const v = fixed ? "ok" : verdictOf(issues);
  const prop = state.proposals.get(el.key);
  const end = el.end_lineno || el.lineno;
  return `
  <article class="element" data-key="${esc(el.key)}" aria-label="${esc(KIND[el.kind] || el.kind)} ${esc(el.qualname)}">
    <span class="lineno">l. ${el.lineno}</span>
    <span class="verdict" title="${fixed ? "Corrigé" : v === "ok" ? "Rien à redire" : issues.map((i) => esc(i.message)).join("\n")}">${MARKS[v]}</span>
    <div class="el-head"><span class="el-kind">${esc(KIND[el.kind] || el.kind)}${el.qualname.includes(".") ? ` de ${esc(el.qualname.split(".").slice(0, -1).join("."))}` : ""}</span></div>
    <div class="el-sig">${signatureHtml(el)}</div>
    ${fixed
      ? `<div class="el-doc copie-doc">${esc(state.kept.get(el.key).docstring)}</div>`
      : el.has_docstring
      ? `<div class="el-doc copie-doc">${markedDocstring(el.docstring, issues)}</div>`
      : issues.length
        ? `<div class="el-doc vide">Pas de docstring.</div>`
        : `<div class="el-doc vide neutre">Pas de docstring, ce n'est pas exigé pour un élément privé.</div>`}
    <div class="el-notes">
      ${fixed
        ? `<p class="remarque remarque--vert">Corrigé.</p>`
        : !issues.length
        ? `<p class="remarque remarque--vert">Rien à redire.</p>`
        : issues.map((i) => `<p class="remarque" title="${esc(i.message)}">${esc(shortRemark(i))}</p>`).join("")}
    </div>
    <div class="el-actions">
      ${fixed && !editing ? `<span class="kept">${MARKS.ok.replace('viewBox="0 0 30 30"', 'viewBox="0 0 30 30" width="18" height="18"')}Dans le patch</span>
        <button class="btn-link" type="button" data-act="edit" style="font-size:var(--t-0)">Modifier</button>
        <button class="btn-link" type="button" data-act="unkeep" style="font-size:var(--t-0)">Retirer du patch</button>` : ""}
      ${issues.length && !prop ? `<button class="btn btn--small" type="button" data-act="propose">${el.has_docstring ? "Proposer une correction" : "Rédiger la docstring"}</button>` : ""}
      ${!issues.length && !prop && !el.has_docstring ? `<button class="btn-link" type="button" data-act="propose" style="font-size:var(--t-0)">Rédiger quand même</button>` : ""}
    </div>
    ${prop && (!fixed || editing) ? proposalHtml(el, prop) : ""}
    <details class="el-code code">
      <summary>Voir le code (lignes ${el.lineno} à ${end})</summary>
      <pre class="src" data-src></pre>
    </details>
  </article>`;
}

function proposalHtml(el, prop) {
  const kept = state.kept.get(el.key);
  const text = kept ? kept.docstring : prop.docstring;
  const byModel = prop.source === "modele";
  const conf = typeof prop.confidence === "number" ? Math.round((prop.confidence <= 1 ? prop.confidence * 100 : prop.confidence)) : null;
  return `
  <div class="proposal" aria-live="polite">
    <div class="proposal-head">
      <span class="qui">${byModel ? `Proposée par <span class="surligne">notre propre modèle</span>`
        : prop.source === "docstring" ? "Résumé du développeur gardé, paramètres corrigés par l'agent"
        : "Proposée avec un gabarit (modèle non chargé)"}</span>
      ${conf !== null ? `<span class="meta confiance">confiance ${conf} %<span class="barre"><i style="width:${conf}%"></i></span></span>` : ""}
      ${prop.source === "modele" ? `<span class="meta">${prop.attempts > 1 ? `trouvée au ${prop.attempts}<sup>e</sup> essai` : "trouvée du premier coup"}</span>` : ""}
    </div>
    <textarea id="ta-${esc(el.key)}" spellcheck="false" aria-label="Docstring proposée, modifiable">${esc(text)}</textarea>
    ${prop.problems && prop.problems.length ? `<p class="problems">Points à relire : ${esc(prop.problems.join(" ; "))}</p>` : ""}
    <div class="row">
      ${kept
        ? `<button class="btn btn--small btn--vert" type="button" data-act="keep">Terminer</button><button class="btn btn--small btn--ghost" type="button" data-act="unkeep">Retirer du patch</button>`
        : `<button class="btn btn--small btn--vert" type="button" data-act="keep">Ajouter au patch</button>`}
      <span class="saved" aria-live="polite">${kept ? "Vos modifications sont enregistrées dans le patch." : "Modifiez le texte si besoin, puis ajoutez-le au patch."}</span>
    </div>
  </div>`;
}

function bindElement(node) {
  const key = node.dataset.key;
  const el = state.elements.find((e) => e.key === key);
  node.querySelector("details.code").addEventListener("toggle", (e) => {
    const pre = node.querySelector("[data-src]");
    if (e.target.open && !pre.dataset.done) { pre.innerHTML = highlightPython(el.source || "", el.lineno); pre.dataset.done = "1"; }
  }, { once: false });
  node.addEventListener("click", async (e) => {
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (!act) return;
    if (act === "propose") {
      const btn = e.target.closest("button");
      btn.disabled = true; btn.textContent = "L'agent rédige…";
      try {
        const prop = await api(`/projects/${state.project.project_id}/docstring`, { json: { key } });
        state.proposals.set(key, prop);
        state.kept.delete(key);
        saveEdits();
      } catch (err) { toast(err.message); }
      rerenderElement(key);
      updateBadges();
    } else if (act === "keep") {
      const text = node.querySelector("textarea").value;
      const wasKept = state.kept.has(key);
      state.kept.set(key, { file: el.file, qualname: el.qualname, docstring: text });
      state.editing.delete(key);
      state.patches.delete(key);
      saveEdits();
      rerenderElement(key); updateBadges();
      toast(wasKept ? "Modification enregistrée." : "Ajoutée au patch.");
    } else if (act === "edit") {
      state.editing.add(key);
      rerenderElement(key);
    } else if (act === "unkeep") {
      state.kept.delete(key); state.editing.delete(key); state.patches.delete(key); saveEdits();
      rerenderElement(key); updateBadges();
    }
  });
  node.addEventListener("input", (e) => {
    if (e.target.tagName !== "TEXTAREA") return;
    fitTextarea(e.target);
    // la correction est enregistrée à chaque frappe, même avant « Ajouter au patch »
    const k = state.kept.get(key);
    if (k) { k.docstring = e.target.value; state.patches.delete(key); }
    const p = state.proposals.get(key);
    if (p) p.docstring = e.target.value;
    saveEdits();
    const nd = node.querySelector(".el-doc");
    if (nd && k) nd.textContent = e.target.value;
    const st = node.querySelector(".saved");
    if (st) st.textContent = k ? "Correction enregistrée dans le patch." : "Brouillon enregistré.";
  });
}

// La zone de texte s'agrandit pour montrer toute la docstring, sans barre de défilement.
function fitTextarea(ta) {
  if (!ta) return;
  ta.style.height = "auto";
  ta.style.height = `${ta.scrollHeight + 4}px`;
}

function rerenderElement(key) {
  const old = main.querySelector(`.element[data-key="${CSS.escape(key)}"]`);
  if (!old) return;
  const el = state.elements.find((e) => e.key === key);
  const tpl = document.createElement("template");
  tpl.innerHTML = elementHtml(el).trim();
  const node = tpl.content.firstElementChild;
  old.replaceWith(node);
  bindElement(node);
  fitTextarea(node.querySelector("textarea"));
  node.querySelector("textarea")?.focus({ preventScroll: true });
}

function jumpTo(key) {
  const el = state.elements.find((e) => e.key === key);
  if (!el) return;
  state.file = el.file;
  state.onlyTodo = false;
  setTab("copie");
  const node = main.querySelector(`.element[data-key="${CSS.escape(key)}"]`);
  if (node) {
    node.scrollIntoView({ behavior: "smooth", block: "start" });
    node.classList.remove("is-flash"); void node.offsetWidth; node.classList.add("is-flash");
  }
}

// --------------------------------------------------------------------------- onglet : écarts

const GROUPS = [
  ["ecart", "Écarts", "La docstring contredit le code : un paramètre est oublié, renommé ou n'existe plus."],
  ["a_verifier", "À vérifier", "Cas douteux, à confirmer par une personne : la docstring parle de certains paramètres mais pas de tous."],
  ["manquant", "Docstrings manquantes", "Éléments publics sans aucune documentation. L'agent peut rédiger un premier jet."],
];

function renderEcarts(panel) {
  if (!state.issues.length) {
    panel.innerHTML = `<div class="empty"><h2>Aucun écart</h2><p>La documentation de ce projet correspond à son code. Rien à corriger.</p></div>`;
    return;
  }
  panel.innerHTML = GROUPS.map(([sev, title, expl]) => {
    const list = state.issues.filter((i) => i.severity === sev);
    if (!list.length) return "";
    const left = list.filter((i) => !state.kept.has(i.key)).length;
    return `
    <section class="issues-group" id="grp-${sev}" aria-labelledby="h-${sev}">
      <h2 id="h-${sev}">${title}<span class="n">${left ? `${left} à corriger` : "tout est corrigé"}${left !== list.length ? `, ${list.length - left} corrigé${list.length - left > 1 ? "s" : ""}` : ""}</span></h2>
      <p class="expl">${expl}</p>
      <ul class="issue-list">
        ${list.map((i) => {
          const done = state.kept.has(i.key);
          return `<li class="${done ? "is-done" : ""}"><button type="button" data-key="${esc(i.key)}">
          <span class="where">${esc(i.qualname)}<small>${esc(i.file)}, ligne ${i.lineno}</small></span>
          <span class="msg">${esc(i.message)}</span>
          <span class="go">${done ? "Corrigé" : "Voir dans la copie"}</span></button></li>`;
        }).join("")}
      </ul>
    </section>`;
  }).join("");
  panel.querySelectorAll("[data-key]").forEach((b) => b.addEventListener("click", () => jumpTo(b.dataset.key)));
}

// --------------------------------------------------------------------------- onglet : questions

function suggestions() {
  if (isBankDemo()) {
    return ["Où sont calculés les frais d'un virement ?", "Comment retirer de l'argent d'un compte ?", "Que se passe-t-il si le solde est insuffisant ?", "How do I convert a currency?"];
  }
  return ["Où le projet gère-t-il les erreurs ?", "Quelle fonction lit la configuration ?", "Comment une requête est-elle envoyée ?"];
}

const SRC_LABEL = {
  docstring: "résumé tiré de la docstring",
  modele: "résumé écrit par notre propre modèle",
  gabarit: "résumé par gabarit",
};

function renderQuestions(panel) {
  panel.innerHTML = `
    <form class="ask-form" id="ask">
      <label for="question" hidden>Votre question sur le code</label>
      <input class="input" id="question" placeholder="Posez une question sur le code, en français" autocomplete="off" minlength="3" required>
      <button class="btn" type="submit">Poser la question</button>
    </form>
    <div class="suggestions" aria-label="Exemples de questions">
      ${suggestions().map((q) => `<button type="button" data-q="${esc(q)}">${esc(q)}</button>`).join("")}
    </div>
    <div class="qa">${state.qa.map(qaHtml).join("")}</div>
    ${!state.qa.length ? `<div class="empty"><p>L'agent retrouve la fonction qui répond, avec son fichier et sa ligne. Il cherche par le sens des mots, pas seulement par les noms.</p></div>` : ""}`;

  const input = panel.querySelector("#question");
  const ask = async (q) => {
    if (q.trim().length < 3) { input.focus(); return; }
    const btn = panel.querySelector('#ask button');
    btn.disabled = true; btn.textContent = "Recherche…";
    try {
      const r = await api(`/projects/${state.project.project_id}/ask`, { json: { question: q.trim(), k: 5 } });
      state.qa.unshift(r);
      renderQuestions(panel);
    } catch (e) {
      toast(e.message);
      btn.disabled = false; btn.textContent = "Poser la question";
    }
  };
  panel.querySelector("#ask").addEventListener("submit", (e) => { e.preventDefault(); ask(input.value); });
  panel.querySelectorAll("[data-q]").forEach((b) => b.addEventListener("click", () => { input.value = b.dataset.q; ask(b.dataset.q); }));
  panel.querySelectorAll("[data-jump]").forEach((b) => b.addEventListener("click", () => jumpTo(b.dataset.jump)));
  panel.querySelectorAll("details.hit-code").forEach((d) => d.addEventListener("toggle", () => {
    const pre = d.querySelector("pre");
    if (d.open && !pre.dataset.done) { pre.innerHTML = highlightPython(pre.dataset.code, +pre.dataset.line); pre.dataset.done = "1"; }
  }));
}

function qaHtml(r) {
  const max = Math.max(...r.resultats.map((h) => h.score), 0.0001);
  return `
  <article class="qa-item">
    <p class="q">${esc(r.question)}</p>
    <p class="r">${esc(r.reponse)}</p>
    <ol class="hits">
      ${r.resultats.map((h) => `
      <li class="hit">
        <div class="hit-top">
          <span><span class="qual">${esc(h.qualname)}</span> <span class="loc">${esc(h.file)}, ligne ${h.lineno}</span></span>
          <span class="score" title="Similarité ${nf.format(h.score)}">pertinence<span class="barre"><i style="width:${Math.max(6, (h.score / max) * 100)}%"></i></span></span>
        </div>
        <p class="sum">${esc(h.summary)}</p>
        <p class="src-tag">${esc(SRC_LABEL[h.summary_source] || h.summary_source)}. <button class="btn-link" type="button" data-jump="${esc(h.key)}">Voir dans la copie</button></p>
        <details class="code hit-code"><summary>Voir le code</summary><pre class="src" data-code="${esc(h.source)}" data-line="${h.lineno}"></pre></details>
      </li>`).join("")}
    </ol>
  </article>`;
}

// --------------------------------------------------------------------------- onglet : architecture

function moduleOf(file) {
  return file.replace(/\.py$/, "").replace(/\/__init__$/, "").replace(/\//g, ".");
}

function renderArchitecture(panel) {
  const edges = [];
  const nodes = new Map();
  for (const line of (state.project.architecture_mermaid || "").split("\n")) {
    const m = line.match(/(\w+)\["([^"]+)"\]\s*-->\s*(\w+)\["([^"]+)"\]/);
    if (m) { edges.push([m[2], m[4]]); nodes.set(m[2], 1); nodes.set(m[4], 1); }
  }
  for (const el of state.elements) nodes.set(moduleOf(el.file), 1);
  const names = [...nodes.keys()];
  if (!names.length) {
    panel.innerHTML = `<div class="empty"><h2>Pas de dépendances internes</h2><p>Aucun module de ce projet n'en importe un autre.</p></div>`;
    return;
  }
  const out = new Map(names.map((n) => [n, edges.filter((e) => e[0] === n).map((e) => e[1])]));
  const depth = new Map();
  const dfs = (n, seen = new Set()) => {
    if (depth.has(n)) return depth.get(n);
    if (seen.has(n)) return 0;
    seen.add(n);
    const d = out.get(n).length ? 1 + Math.max(...out.get(n).map((m) => dfs(m, seen))) : 0;
    depth.set(n, d);
    return d;
  };
  names.forEach((n) => dfs(n));
  const maxD = Math.max(...depth.values());
  const cols = Array.from({ length: maxD + 1 }, () => []);
  names.sort().forEach((n) => cols[maxD - depth.get(n)].push(n));

  const charW = 7.9, nodeH = 40, rowGap = 26, colGap = 110, pad = 24;
  const widths = new Map(names.map((n) => [n, Math.max(90, n.length * charW + 28)]));
  const colW = cols.map((c) => Math.max(...c.map((n) => widths.get(n)), 90));
  const maxRows = Math.max(...cols.map((c) => c.length));
  const H = pad * 2 + maxRows * nodeH + (maxRows - 1) * rowGap;
  const colOf = new Map();
  cols.forEach((c, ci) => c.forEach((n) => colOf.set(n, ci)));
  const rowOf = new Map();
  cols.forEach((c) => c.forEach((n, i) => rowOf.set(n, i < c.length / 2 ? "haut" : "bas")));
  const skips = edges.filter(([a, b]) => colOf.get(b) - colOf.get(a) !== 1);
  const nUp = skips.filter(([, b]) => rowOf.get(b) === "haut").length;
  const nDown = skips.length - nUp;
  const top = nUp ? 30 + nUp * 12 : 0;
  const bottom = nDown ? 30 + nDown * 12 : 0;
  const Ht = H + top + bottom;
  const pos = new Map();
  let x = pad;
  cols.forEach((c, ci) => {
    const total = c.length * nodeH + (c.length - 1) * rowGap;
    let y = top + (H - total) / 2;
    c.forEach((n) => { pos.set(n, { x: x + (colW[ci] - widths.get(n)) / 2, y, w: widths.get(n) }); y += nodeH + rowGap; });
    x += colW[ci] + colGap;
  });
  const W = x - colGap + pad;

  let upIdx = 0, downIdx = 0;
  const edgeSvg = edges.map(([a, b]) => {
    const A = pos.get(a), B = pos.get(b);
    const r = rng(a + b);
    let d, head;
    if (colOf.get(b) - colOf.get(a) === 1) {
      const x1 = A.x + A.w, y1 = A.y + nodeH / 2, x2 = B.x - 6, y2 = B.y + nodeH / 2;
      const mx = (x1 + x2) / 2 + (r() - 0.5) * 16;
      d = `M${x1} ${y1} C${mx} ${y1 + (r() - 0.5) * 6}, ${mx} ${y2}, ${x2} ${y2}`;
      head = `M${x2 - 8} ${y2 - 5} L${x2} ${y2} L${x2 - 8} ${y2 + 5}`;
    } else {
      // import qui saute une colonne : l'arc passe au-dessus des autres modules
      const up = rowOf.get(b) === "haut";
      const x1 = A.x + A.w * 0.6, x2 = B.x + B.w * 0.4;
      if (up) {
        const cy = 14 + upIdx++ * 12, y1 = A.y, y2 = B.y - 6;
        d = `M${x1} ${y1} C${x1 + (r() - 0.5) * 10} ${cy}, ${x2} ${cy}, ${x2} ${y2}`;
        head = `M${x2 - 5} ${y2 - 8} L${x2} ${y2} L${x2 + 5} ${y2 - 8}`;
      } else {
        const cy = Ht - 14 - downIdx++ * 12, y1 = A.y + nodeH, y2 = B.y + nodeH + 6;
        d = `M${x1} ${y1} C${x1 + (r() - 0.5) * 10} ${cy}, ${x2} ${cy}, ${x2} ${y2}`;
        head = `M${x2 - 5} ${y2 + 8} L${x2} ${y2} L${x2 + 5} ${y2 + 8}`;
      }
    }
    return `<g class="edge-g" data-from="${esc(a)}" data-to="${esc(b)}"><path class="edge" d="${d}"/><path class="edge" d="${head}"/></g>`;
  }).join("");
  const nodeSvg = names.map((n) => {
    const P = pos.get(n);
    return `<g class="node" data-node="${esc(n)}" tabindex="0" role="img" aria-label="Module ${esc(n)}">
      <path d="${penRect(P.x, P.y, P.w, nodeH, n)}" fill="#fff" stroke="var(--encre)" stroke-width="1.3"/>
      <rect x="${P.x}" y="${P.y}" width="${P.w}" height="${nodeH}" fill="transparent" stroke="none"/>
      <text x="${P.x + P.w / 2}" y="${P.y + nodeH / 2 + 4.5}" text-anchor="middle">${esc(n)}</text></g>`;
  }).join("");

  panel.innerHTML = `
    <div class="archi">
      <h2 class="file-title" style="font-family:var(--sans)">Qui importe qui</h2>
      <div class="archi-wrap"><svg viewBox="0 0 ${W} ${Ht}" width="${W}" style="max-width:100%" role="group" aria-label="Graphe des dépendances entre modules">${edgeSvg}${nodeSvg}</svg></div>
      <p class="legend">Chaque flèche part d'un module et pointe vers un module qu'il importe. Survolez un module pour voir ses liens. ${plural(names.length, "module", "modules")}, ${plural(edges.length, "import interne", "imports internes")}.</p>
    </div>`;
  const svg = panel.querySelector("svg");
  const hl = (n) => {
    svg.querySelectorAll(".node").forEach((g) => g.classList.toggle("is-hover", g.dataset.node === n));
    svg.querySelectorAll(".edge-g").forEach((g) => g.querySelectorAll(".edge").forEach((p) => p.classList.toggle("is-hover", g.dataset.from === n || g.dataset.to === n)));
  };
  svg.querySelectorAll(".node").forEach((g) => {
    g.addEventListener("mouseenter", () => hl(g.dataset.node));
    g.addEventListener("focus", () => hl(g.dataset.node));
    g.addEventListener("mouseleave", () => hl(null));
    g.addEventListener("blur", () => hl(null));
  });
}

// --------------------------------------------------------------------------- onglet : patch

// Un patch par docstring : chacune se génère, se relit et se télécharge séparément.
const patchName = (it) => `docagent_${it.qualname.replace(/[^\w.-]+/g, "_")}.patch`;

function renderPatch(panel) {
  const items = [...state.kept.entries()];
  if (!items.length) {
    panel.innerHTML = `<div class="empty"><h2>Le patch est vide</h2>
      <p>Dans la copie, demandez une docstring à l'agent, relisez-la, puis cliquez sur « Ajouter au patch ». Rien n'est écrit dans votre dépôt tant que vous n'appliquez pas le patch vous-même.</p>
      <div class="form-actions"><button class="btn btn--ghost" type="button" id="to-copie">Ouvrir la copie</button></div></div>`;
    panel.querySelector("#to-copie").addEventListener("click", () => setTab("copie"));
    return;
  }
  panel.innerHTML = `
    <h2 class="file-title" style="font-family:var(--sans)">${plural(items.length, "docstring retenue", "docstrings retenues")}</h2>
    <p class="file-sub">Chaque docstring a son propre patch : générez, relisez et téléchargez-les une par une.</p>
    <ul class="patch-list">
      ${items.map(([key, it]) => {
        const p = state.patches.get(key);
        return `<li data-key="${esc(key)}">
          <div class="top"><b>${esc(it.qualname)}${p ? ` <span class="kept" style="margin-left:8px">${MARKS.ok.replace('viewBox="0 0 30 30"', 'viewBox="0 0 30 30" width="16" height="16"')}Patch généré</span>` : ""}</b><span class="loc" style="color:var(--crayon);font-size:.8125rem">${esc(it.file)}</span></div>
          <pre class="doc">${esc(it.docstring)}</pre>
          <div class="form-actions" style="margin-top:12px">
            <button class="btn btn--small" type="button" data-act="gen">${p ? "Générer à nouveau" : "Générer le patch"}</button>
          </div>
          ${p ? patchOutHtml(p, it) : ""}
        </li>`;
      }).join("")}
    </ul>`;

  panel.querySelectorAll(".patch-list > li").forEach((li) => {
    const key = li.dataset.key;
    const it = state.kept.get(key);
    li.addEventListener("click", async (e) => {
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (act === "gen") {
        const btn = e.target.closest("button");
        btn.disabled = true; btn.textContent = "Génération…";
        try {
          state.patches.set(key, await api(`/projects/${state.project.project_id}/patch`, { json: { items: [it] } }));
          saveEdits();
          renderPatch(panel);
          panel.querySelector(`li[data-key="${CSS.escape(key)}"] pre.diff`)?.scrollIntoView({ behavior: "smooth", block: "center" });
        } catch (err) {
          toast(err.message);
          btn.disabled = false; btn.textContent = "Générer le patch";
        }
      } else if (act === "dl") {
        const url = URL.createObjectURL(new Blob([state.patches.get(key).patch], { type: "text/x-diff" }));
        const a = Object.assign(document.createElement("a"), { href: url, download: patchName(it) });
        document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        toast(`${patchName(it)} téléchargé.`);
      } else if (act === "copy") {
        try { await navigator.clipboard.writeText(`git apply ${patchName(it)}`); toast("Commande copiée."); }
        catch { toast("Copie impossible : sélectionnez la commande à la main."); }
      }
    });
  });
}

function patchOutHtml(p, it) {
  const lines = (p.patch || "").split("\n").map((l) => {
    const cls = l.startsWith("+++") || l.startsWith("---") ? "file" : l.startsWith("@@") ? "hunk" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : "";
    return `<span class="${cls}">${esc(l) || " "}</span>`;
  }).join("");
  return `
    <p class="file-sub" style="margin:14px 0 8px">En vert ce qui est ajouté, en rouge ce qui est retiré.</p>
    ${p.erreurs && p.erreurs.length ? `<div class="error-box">${p.erreurs.map(esc).join("<br>")}</div>` : ""}
    <pre class="diff">${lines}</pre>
    <div class="cmd">
      <button class="btn btn--small" type="button" data-act="dl">Télécharger ${esc(patchName(it))}</button>
      <code>git apply ${esc(patchName(it))}</code>
      <button class="btn btn--ghost btn--small" type="button" data-act="copy">Copier la commande</button>
    </div>`;
}

// --------------------------------------------------------------------------- démarrage

document.addEventListener("click", (e) => {
  if (e.target.closest('[data-action="home"]')) { e.preventDefault(); renderHome(); window.scrollTo(0, 0); }
});

async function start() {
  loadHealth();
  const pid = store.get("docagent.project");
  if (pid) {
    try { await openProject(await api(`/projects/${pid}`)); return; } catch { /* projet oublié par l'API */ }
  }
  renderHome();
}
start();
