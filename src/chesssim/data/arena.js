"use strict";
/* An explicit local token protects motor launches. All dynamic content is text. */
const $ = id => document.getElementById(id);
const token = new URLSearchParams(window.location.hash.slice(1)).get("token");
let roster = [];
let customPlayers = [];
let customRefreshCounter = 0;
let customLoading = false;
let busy = false;
let duelBusy = false;
let currentSession = null;
let initialized = false;
let familyReady = null;
let loading = false;
let refreshVersion = 0;

function setFeedback(message, bad=false) {
  const el = $("launch-feedback");
  el.textContent = message;
  el.className = "feedback " + (bad ? "error" : "good");
}
function player(slug) { return roster.find(p => p.slug === slug); }
const family = window.ChessSimEngineFamily.mount("duel-family", () => {
  fillPlayer($("white"), "fischer");
  fillPlayer($("black"), "tal");
  updateForm();
});
function fillPlayer(select, preferred) {
  const prior = select.value || preferred;
  select.replaceChildren();
  for (const p of roster) {
    const option = document.createElement("option");
    option.value = p.slug;
    option.disabled = !family.installed(p);
    option.textContent = p.name + (family.installed(p) ? "" : family.plays(p) ?
      " · não instalado" : " · em breve");
    select.appendChild(option);
  }
  if (customPlayers.length) {
    const group = document.createElement("optgroup");
    group.label = "Seus personagens · ainda não jogam";
    for (const p of customPlayers) {
      const option = document.createElement("option");
      option.value = p.id;
      option.disabled = true;
      option.textContent = p.name;
      group.appendChild(option);
    }
    select.appendChild(group);
  }
  const usable = slug => family.installed(player(slug));
  select.value = usable(prior) ? prior : usable(preferred) ? preferred :
    roster.find(p => family.installed(p))?.slug || preferred;
}
function applyCustomCatalog(data) {
  if (!data || data.schema !== "chesssim-custom-arena-catalog-v1" ||
      typeof data.configured !== "boolean" || !Array.isArray(data.players) ||
      data.players.length > 256) {
    throw new Error("Formato da biblioteca local inválido");
  }
  const entries = [];
  const seen = new Set();
  for (const p of data.players) {
    if (!p || typeof p.id !== "string" || !/^user-[0-9a-f]{32}$/.test(p.id) ||
        seen.has(p.id) || typeof p.name !== "string" || p.name.length > 80 ||
        !["METADATA_ONLY_NOT_PLAYABLE", "RETIRED_METADATA_ONLY"].includes(p.status) ||
        p.kind !== "fictional-player" || p.installed !== false ||
        p.uci_eligible !== false || p.historically_validated !== false ||
        !Number.isInteger(p.revision) || p.revision < 0 || p.revision > 64) {
      throw new Error("Registro de personagem local inválido");
    }
    seen.add(p.id);
    entries.push(p);
  }
  if (!data.configured && entries.length) {
    throw new Error("Biblioteca não configurada retornou perfis");
  }
  customPlayers = entries;
  const list = $("custom-profile-list");
  list.replaceChildren();
  for (const p of entries) {
    const row = document.createElement("li");
    row.textContent = p.name;
    list.appendChild(row);
  }
  $("custom-profile-panel").hidden = !entries.length;
  $("custom-profile-status").textContent = "";
  fillPlayer($("white"), "fischer");
  fillPlayer($("black"), "tal");
  updateForm();
}
async function refreshCustomCatalog() {
  if (customLoading) return;
  customLoading = true;
  // A hanging optional GET cannot consume the only catalog polling slot
  // indefinitely. The live board continues refreshing independently.
  const controller = typeof AbortController === "function" ?
    new AbortController() : null;
  const timeout = controller ? setTimeout(() => controller.abort(), 5000) : null;
  try {
    const response = await fetch("/api/arena/custom-players", {
      cache:"no-store", ...(controller ? {signal:controller.signal} : {})
    });
    if (!response.ok) throw new Error("Biblioteca local indisponível");
    applyCustomCatalog(await response.json());
  } catch (_) {
    // The historical UCI arena remains usable, but stale custom identities
    // are removed and the problem is explicit, never a silent empty list.
    customPlayers = [];
    $("custom-profile-list").replaceChildren();
    $("custom-profile-status").textContent =
      "Não foi possível carregar seus personagens.";
    fillPlayer($("white"), "fischer");
    fillPlayer($("black"), "tal");
    updateForm();
  } finally {
    if (timeout !== null) clearTimeout(timeout);
    customLoading = false;
  }
}
function displayProfile(slot, slug) {
  const el = $(slot + "-profile");
  el.replaceChildren();
  const p = player(slug);
  el.hidden = !p?.reference_period;
  if (!p?.reference_period) return;
  el.textContent = "Fase representada: " + p.reference_period;
}
function updateForm() {
  const clock = $("preset").value;
  $("custom-clock-wrap").hidden = clock !== "custom";
  $("clock-note").textContent = clock === "none" ? "" : "São duas partidas, uma com cada cor.";
  $("reverse").disabled = clock !== "none";
  if (clock !== "none") $("reverse").checked = true;
  displayProfile("white", $("white").value);
  displayProfile("black", $("black").value);
  const anyone = roster.some(p => family.installed(p));
  $("search-note").hidden = anyone;
  $("search-note").textContent = anyone ? "" :
    "Os enxadristas ainda não foram instalados. Siga as instruções do terminal.";
  $("launch").disabled = busy || !token || !family.installed(player($("white").value)) ||
    !family.installed(player($("black").value)) || $("white").value === $("black").value;
  $("stop").disabled = !duelBusy || !token;
}
function configFromForm() {
  const clock = $("preset").value;
  const config = {
    white:$("white").value, black:$("black").value, personality_mode:family.value,
    reverse:$("reverse").checked, max_plies:600,
    // A new draw of opening lines for every match.
    seed:Math.floor(Math.random() * 2147483648)
  };
  if (clock !== "none") {
    config.preset = clock;
    if (clock === "custom") {
      config.initial_seconds = Number($("custom-minutes").value) * 60;
      config.increment_seconds = Number($("custom-increment").value);
    }
  }
  return config;
}
function renderSession() {
  const state = currentSession;
  const config = state && state.config;
  const nameOf = slug => player(slug)?.name || slug;
  $("session-title").textContent = config ?
    nameOf(config.white) + " × " + nameOf(config.black) : "Nenhum confronto ainda";
  const results = (state?.duel?.results || []).filter(r => r !== "*")
    .map(r => r === "1/2-1/2" ? "½–½" : r.replace("-", "–"));
  const label = {STARTING:"Preparando", RUNNING:"Ao vivo", COMPLETED:"Encerrado",
    FAILED:"Não foi possível concluir a partida"}[state?.status] || "Interrompido";
  $("session-status").textContent = !config ? "Escolha os jogadores e comece." :
    [label, ...results].join(" · ");
}
async function refresh() {
  if (loading) return;
  loading = true;
  const thisRun = ++refreshVersion;
  try {
    const response = await fetch("/api/arena", {cache:"no-store"});
    if (!response.ok) throw new Error("HTTP " + response.status);
    const data = await response.json();
    if (thisRun !== refreshVersion) return;
    roster = data.players;
    const ready = [data.qualified_ready, data.calibrated_ready].join();
    if (!initialized || familyReady !== ready) {
      initialized = true;
      familyReady = ready;
      family.update(data);
      fillPlayer($("white"), "fischer");
      fillPlayer($("black"), "tal");
    }
    currentSession = data.session;
    busy = data.busy;
    duelBusy = data.duel_busy;
    $("connection").textContent = "";
    $("connection").className = "online";
    updateForm();
    renderSession();
    // The optional catalog is independent of /api/arena and never blocks
    // historical launches. Poll it less often than the live game state.
    if (++customRefreshCounter % 10 === 1) void refreshCustomCatalog();
  } catch (err) {
    $("connection").textContent = "● Sem conexão";
    $("connection").className = "offline";
    setFeedback("O aplicativo não respondeu. Verifique se ele continua aberto.", true);
  } finally {
    loading = false;
  }
}
async function post(path, payload) {
  if (!token || token.length < 32) {
    throw new Error("Abra o endereço completo mostrado no terminal.");
  }
  const response = await fetch(path, {
    method:"POST",
    headers:{"Content-Type":"application/json", "X-Chesssim-Token":token},
    body:JSON.stringify(payload),
    cache:"no-store"
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "A operação foi recusada");
  return result;
}
$("duel-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!$("duel-form").reportValidity()) return;
  $("launch").disabled = true;
  setFeedback("Preparando a partida…");
  try {
    await post("/api/arena/launch", configFromForm());
    busy = true;
    setFeedback("Partida iniciada.");
    await refresh();
  } catch (error) {
    setFeedback(error.message, true);
    await refresh();
  }
});
$("stop").addEventListener("click", async () => {
  if (!window.confirm("Parar este confronto?")) return;
  try {
    await post("/api/arena/stop", {});
    setFeedback("Parando o confronto…");
  } catch (error) {
    setFeedback(error.message, true);
  }
});
$("swap").addEventListener("click", () => {
  const a = $("white").value;
  $("white").value = $("black").value;
  $("black").value = a;
  updateForm();
});
for (const field of ["white","black","preset","custom-minutes","custom-increment","reverse"]) {
  $(field).addEventListener("change", updateForm);
}
$("launch").disabled = true;
if (!token) setFeedback("Abra o endereço completo mostrado no terminal.", true);
refresh();
setInterval(refresh, 1500);
