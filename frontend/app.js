// Photobox touch UI.
// States: live → countdown → (capture) → result → live
//         live → gallery → viewer → gallery → live
//         gallery → select (several photos) → share
//         result / viewer / select → share (QR codes for phones) → back
//         live → wifi (hotspot QR code) → live
//         live → settings (status over the preview) → live
//         settings → help → settings
//         settings → history → settings     (tap the System box: charts over time)
//         settings → netmode → settings      (Wi-Fi mode: home / standalone / photobox)
//         netmode → homewifi → settings      (which home Wi-Fi, if there are several)
//         settings → confirm → settings      (SSH, restart)
//         live ↔ filters (strip at the bottom of the live picture)
//         settings → power1 → power2 → powering (two confirmations)
//         settings → confirm → rebooting

import { HELP, TEXTS, loadLanguage, saveLanguage } from "./i18n.js";

const $ = (sel) => document.querySelector(sel);
const app = $("#app");
const preview = $("#preview");
const countdownEl = $("#countdown");
const flash = $("#flash");
const resultImg = $("#result-img");
const galleryEl = $("#gallery");
const galleryGrid = $("#gallery-grid");
const viewerEl = $("#viewer");
const viewerImg = $("#viewer-img");
const viewerCounter = $("#viewer-counter");
const toast = $("#toast");
const menuButtons = $("#menu-buttons");
const shareEl = $("#share");
const wifiQr = $("#wifi-qr");
const wifiSsid = $("#wifi-ssid");
const photoQr = $("#photo-qr");
const shareTimerEl = $("#share-timer");
const powerTitle = $("#power-title");
const powerText = $("#power-text");
const powerIcon = $("#power-icon");
const statsEl = $("#stats");
const helpEl = $("#help");
const helpSections = $("#help-sections");
const netmodeCards = $("#netmode-cards");
const homewifiList = $("#homewifi-list");
const costumes = $("#costumes");
const filterStrip = $("#filter-strip");
const historyCharts = $("#history-charts");

let config = {
  countdown_seconds: 3,
  countdown_choices: [], // seconds the countdown button offers (empty = no button)
  mirror_preview: true,
  idle_timeout_seconds: 60,
  default_language: "en",
  hotspot: false, // the guest Wi-Fi is on (photobox mode); "To phone" offers to turn it on
  hotspot_enabled: false,
  link_seconds: 300,
  max_shared: 20, // photos in one link
  power_off: false,
  reboot: false,
  network_mode: false,
  home_wifis: [], // [{id, ssid}] to choose from in home mode
  ssh_password: false,
  camera: true,
  filters: [], // [{id, name: {en, de}, sprites: [file], widths: [template width], heads: [bool]}]
  filter: null, // id of the chosen one
};
let lang = "en";
let state = "live";
let idleTimer = null;
let toastTimer = null;
let galleryPhotos = [];
let selected = new Set(); // names of the photos selected in the gallery
let viewerIndex = 0;
let sliding = false;
let lastPhoto = null; // the photo shown on the result screen
let shareReturn = "live"; // where "Back" goes from the QR codes
let shareTimer = null;
let sharing = false; // a share request is on its way
let status = null; // last /api/status, shown on the settings screen
let statusTimer = null;
let confirmation = null; // the question on the confirm screen
let historyMinutes = 60; // time range of the charts
let historyData = null; // last /api/history
let historyTimer = null;
let historyAt = null; // time picked by tapping a chart (null = none)

const t = (key) => TEXTS[lang][key] ?? key;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- menu ----------

// Taking a photo: tap the live preview (the hint says so), no extra button.
// Items with `when: false` are left out (e.g. no hotspot configured).
const liveMenu = (disabled) => [
  {
    key: "filter",
    icon: "filter",
    sub: filterName(config.filter),
    primary: state === "filters",
    grow: true,
    action: () => (state === "filters" ? closeFilters() : openFilters()),
    disabled,
    when: config.filters.length > 0 && config.camera,
  },
  { key: "gallery", icon: "gallery", grow: true, action: openGallery, disabled },
  { key: "phone_wifi", icon: "wifi", action: () => withHotspot(state, openWifi), disabled, when: config.hotspot_enabled },
  {
    key: "countdown",
    icon: "timer",
    sub: fmt("seconds", { n: config.countdown_seconds }),
    small: true,
    action: () => setState("timer"),
    disabled,
    when: config.countdown_choices.length > 0,
  },
  { key: "language", icon: "language", small: true, action: toggleLanguage, disabled },
  { key: "settings", icon: "settings", small: true, action: openSettings, disabled },
];

// The buttons show what they will do; they are off until the status is known.
function settingsMenu() {
  const password = status?.ssh?.password;
  return [
    { key: "back", icon: "back", primary: true, action: goLive },
    { key: "help", icon: "help", compact: true, action: openHelp },
    {
      key: "switch_wifi",
      icon: "wifi",
      compact: true,
      disabled: !status?.mode,
      action: openNetmode,
      when: config.network_mode,
    },
    {
      key: password ? "ssh_pw_block" : "ssh_pw_allow",
      icon: "key",
      compact: true,
      warn: !!password,
      disabled: password === undefined,
      action: () => askSshPassword(!password),
      when: config.ssh_password,
    },
    { key: "reboot", icon: "restart", compact: true, action: askReboot, when: config.reboot },
    { key: "power_off", icon: "power", compact: true, action: () => setState("power1"), when: config.power_off },
  ];
}

const MENUS = {
  live: () => liveMenu(false),
  filters: () => liveMenu(false),
  countdown: () => liveMenu(true),
  // countdown length: one button per choice, the current one highlighted
  timer: () => [
    { key: "back", icon: "back", primary: true, action: goLive },
    ...config.countdown_choices.map((n) => ({
      text: fmt("seconds", { n }),
      number: true,
      chosen: n === config.countdown_seconds,
      action: () => chooseCountdown(n),
    })),
  ],
  result: () => [
    { key: "to_phone", icon: "phone", grow: true, action: () => sharePhotos([lastPhoto], "result"), when: config.hotspot_enabled },
    { key: "done", icon: "done", primary: true, action: goLive },
  ],
  gallery: () => [
    { key: "back", icon: "back", primary: true, action: goLive },
    {
      key: "select",
      icon: "select",
      action: startSelecting,
      disabled: galleryPhotos.length === 0,
    },
  ],
  select: () => [
    { key: "cancel", icon: "back", grow: true, action: backToGallery },
    {
      key: "to_phone",
      icon: "phone",
      sub: fmt(selected.size === 1 ? "selected_one" : "selected_many", { n: selected.size }),
      primary: true,
      action: shareSelected,
      disabled: selected.size === 0,
      when: config.hotspot_enabled,
    },
    { key: "trash", icon: "trash", danger: true, action: askTrash, disabled: selected.size === 0 },
  ],
  viewer: () => [
    { key: "previous", icon: "prev", grow: true, action: () => step(-1), disabled: viewerIndex <= 0 },
    { key: "next", icon: "next", grow: true, action: () => step(1), disabled: viewerIndex >= galleryPhotos.length - 1 },
    { key: "to_phone", icon: "phone", action: () => sharePhotos([galleryPhotos[viewerIndex]], "viewer"), when: config.hotspot_enabled },
    { key: "gallery", icon: "gallery", small: true, action: backToGallery },
  ],
  share: () => [{ key: "back", icon: "back", primary: true, action: closeShare }],
  wifi: () => [{ key: "back", icon: "back", primary: true, action: goLive }],
  settings: settingsMenu,
  // the current mode can't be chosen again (but another Wi-Fi in home mode)
  netmode: () => [
    { key: "cancel", icon: "back", primary: true, action: openSettings },
    ...NET_MODES.map((mode) => ({
      key: `mode_${mode}`,
      icon: NET_MODE_ICONS[mode],
      grow: true,
      disabled: status?.mode === mode && !choosesHomeWifi(mode),
      action: () => (choosesHomeWifi(mode) ? openHomewifi() : switchNetworkMode(mode)),
    })),
  ],
  homewifi: () => [
    { key: "back", icon: "back", primary: true, action: openNetmode },
    ...config.home_wifis.map(({ id, ssid }) => ({
      text: ssid,
      icon: "wifi",
      grow: true,
      disabled: status?.home_wifi === id,
      action: () => switchNetworkMode(`home:${id}`),
    })),
  ],
  history: () => [
    { key: "back", icon: "back", primary: true, action: openSettings },
    ...HISTORY_RANGES.map(([key, minutes]) => ({
      key,
      icon: "chart",
      compact: true,
      disabled: historyMinutes === minutes,
      action: () => setHistoryRange(minutes),
    })),
  ],
  help: () => [
    { key: "back", icon: "back", primary: true, action: openSettings },
    { key: "language", icon: "language", small: true, action: toggleLanguage },
  ],
  confirm: () => [
    { key: "cancel", icon: "back", primary: true, grow: true, action: confirmation.cancel ?? openSettings },
    { key: confirmation.yes, icon: confirmation.icon, danger: confirmation.danger, action: confirmYes },
  ],
  // "Yes" sits at the bottom first and at the top second, so a double tap
  // on the same spot can't turn the box off by accident.
  power1: () => [
    { key: "cancel", icon: "back", primary: true, grow: true, action: openSettings },
    { key: "power_confirm", icon: "power", danger: true, action: () => setState("power2") },
  ],
  power2: () => [
    { key: "power_confirm", icon: "power", danger: true, grow: true, action: powerOff },
    { key: "cancel", icon: "back", primary: true, action: openSettings },
  ],
  powering: () => [],
  rebooting: () => [],
};

function renderMenu() {
  menuButtons.replaceChildren(
    ...MENUS[state]().filter((item) => item.when !== false).map((item) => {
      const btn = document.createElement("button");
      btn.className =
        "menu-btn" +
        (item.primary ? " primary" : "") +
        (item.danger ? " danger" : "") +
        (item.small ? " small" : "") +
        (item.compact ? " compact" : "") +
        (item.warn ? " warn" : "") +
        (item.number ? " number" : "") +
        (item.chosen ? " chosen" : "") +
        (item.grow ? " grow" : "");
      btn.disabled = !!item.disabled;
      btn.innerHTML = (item.icon ? `<svg aria-hidden="true"><use href="#icon-${item.icon}"></use></svg>` : "") + "<span></span>";
      btn.querySelector("span").textContent = item.text ?? t(item.key);
      if (item.sub) btn.querySelector("span").append(el("small", null, item.sub));
      if (item.action) btn.addEventListener("click", item.action);
      return btn;
    }),
  );
}

// states that show the question/goodbye box
const BOX_STATES = ["power1", "power2", "powering", "confirm", "rebooting"];
// states during which the status keeps updating
const STATUS_STATES = ["settings", "netmode", "homewifi", "confirm", "power1", "power2"];
// states that are for reading or watching, so the idle timeout is longer
const SLOW_STATES = [...STATUS_STATES, "help", "history"];

function setState(next) {
  if (state === "share" && next !== "share") stopShareTimer();
  if (next !== state) blockClicks(CLICK_GUARD_MS); // the screen changed under the finger
  state = next;
  app.dataset.state = next;
  if (BOX_STATES.includes(next)) renderBox();
  if (!STATUS_STATES.includes(next)) stopStatus();
  if (next !== "history") stopHistory();
  updateCostumes();
  renderMenu();
  resetIdleTimer();
}

function applyTexts() {
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i18n]").forEach((el) => (el.textContent = t(el.dataset.i18n)));
  if (BOX_STATES.includes(state)) renderBox();
  if (status) renderStatus();
  if (state === "help") renderHelp();
  renderFilters();
  if (state === "netmode") renderNetmode();
  if (state === "homewifi") renderHomewifi();
  if (state === "history") renderHistory();
  renderMenu();
}

function toggleLanguage() {
  lang = lang === "en" ? "de" : "en";
  saveLanguage(lang);
  applyTexts();
}

// ---------- double taps ----------

// The touch panel may report a tap twice (as touch and as mouse), and a tap
// that changes the screen must not also hit the button that appears under
// the finger. So clicks right after a click or a screen change are dropped.
const CLICK_GUARD_MS = 400;
let clicksBlockedUntil = 0;

function blockClicks(ms) {
  clicksBlockedUntil = Math.max(clicksBlockedUntil, performance.now() + ms);
}

document.addEventListener(
  "click",
  (e) => {
    if (performance.now() < clicksBlockedUntil) {
      e.stopImmediatePropagation();
      e.preventDefault();
      return;
    }
    // selecting photos may be quick; doubled taps are dropped in toggleSelected()
    if (state === "select" && e.target.closest(".thumb")) return;
    blockClicks(CLICK_GUARD_MS);
  },
  true, // capture phase: before any button sees the click
);

// ---------- idle timeout ----------

function resetIdleTimer() {
  clearTimeout(idleTimer);
  if (["live", "countdown", "powering", "rebooting"].includes(state)) return;
  // the QR codes close after the idle time too; the link itself stays valid
  const onIdle = state === "share" ? closeShare : goLive;
  // the status and help screens are for watching/reading, so they stay longer
  const factor = SLOW_STATES.includes(state) ? 5 : 1;
  idleTimer = setTimeout(onIdle, config.idle_timeout_seconds * 1000 * factor);
}
document.addEventListener("pointerdown", resetIdleTimer, { passive: true });

// ---------- preview ----------

function startPreview() {
  preview.src = `/api/stream?t=${Date.now()}`;
}
preview.addEventListener("error", () => {
  if (state === "powering" || state === "rebooting") return; // the backend is going away on purpose
  showToast(t("error_preview"));
  setTimeout(startPreview, 2000);
});

// tap on the live preview also starts a photo
$("#stage").addEventListener("click", (e) => {
  if (e.target !== preview) return;
  if (state === "live") return startCountdown();
  if (state === "countdown") cancelCountdown();
  if (state === "filters") closeFilters(); // no photo by accident while choosing
  if (state === "timer") goLive();
});

// ---------- filters: costumes over the live picture ----------

// The strip: whatever is in the middle is chosen right away and can be tried
// on. Tapping it, the menu button or the picture keeps it and closes the strip.

const filterName = (id) => config.filters.find((f) => f.id === id)?.name[lang];

function renderFilters() {
  filterStrip.replaceChildren(
    ...[null, ...config.filters.map((f) => f.id)].map((id) => {
      const item = el("button", "filter-item");
      item.dataset.id = id ?? "";
      const pic = el("span", "pic");
      if (id) {
        const img = document.createElement("img");
        img.src = `filters/${id}/icon.png`;
        img.alt = "";
        pic.append(img);
      } else {
        pic.innerHTML = '<svg aria-hidden="true"><use href="#icon-none"></use></svg>';
      }
      item.append(pic, el("span", "label", id ? filterName(id) : t("filter_none")));
      item.insertAdjacentHTML("beforeend", '<svg class="check" aria-hidden="true"><use href="#icon-done"></use></svg>');
      item.addEventListener("click", () => (item === middleFilter() ? closeFilters() : centerFilter(item, "smooth")));
      return item;
    }),
  );
  markFilter();
  if (state === "filters") {
    centerFilter(filterItem(config.filter), "instant");
    markMiddle();
  }
}

const filterItem = (id) => filterStrip.querySelector(`[data-id="${id ?? ""}"]`);

function centerFilter(item, behavior) {
  filterStrip.scrollTo({ left: item.offsetLeft + item.offsetWidth / 2 - filterStrip.clientWidth / 2, behavior });
}

function middleFilter() {
  const middle = filterStrip.scrollLeft + filterStrip.clientWidth / 2;
  const distance = (item) => Math.abs(item.offsetLeft + item.offsetWidth / 2 - middle);
  return [...filterStrip.children].reduce((a, b) => (distance(b) < distance(a) ? b : a));
}

function markFilter() {
  for (const item of filterStrip.children) item.classList.toggle("active", item.dataset.id === (config.filter ?? ""));
}

// the picture inside the frame grows while swiping
function markMiddle() {
  const middle = middleFilter();
  for (const item of filterStrip.children) item.classList.toggle("middle", item === middle);
}

function openFilters() {
  setState("filters");
  centerFilter(filterItem(config.filter), "instant");
  markMiddle();
}

function closeFilters() {
  chooseFilter(middleFilter().dataset.id || null); // the strip may still be moving
  setState("live");
}

let filterTimer = null;
filterStrip.addEventListener("scroll", () => {
  resetIdleTimer();
  markMiddle();
  clearTimeout(filterTimer);
  filterTimer = setTimeout(() => {
    if (state === "filters") chooseFilter(middleFilter().dataset.id || null);
  }, 120);
});

async function chooseFilter(id) {
  if (id === config.filter) return;
  const before = config.filter;
  config.filter = id;
  markFilter();
  updateCostumes();
  renderMenu();
  try {
    await post("/api/filter", { id });
  } catch (err) {
    console.error("filter failed", err);
    if (config.filter !== id) return; // another one was chosen meanwhile
    config.filter = before;
    markFilter();
    updateCostumes();
    renderMenu();
    showToast(t("error_settings"));
  }
}

// The backend finds the people and says where each picture goes (a matrix, see
// backend/photobox/filters/place.py); here they are drawn and moved smoothly.

const FACE_WINDOW = [600, 640, 165, 205]; // stays free of other costumes, see FACE_WINDOW in place.py
const COSTUME_STATES = ["live", "filters", "countdown"];
const COSTUME_RES = 0.6; // canvas pixels per screen pixel, saves work on the Pi
const COSTUME_FPS = 20;
const COSTUME_EASE_MS = 80; // how fast a costume follows its person
let costumeEvents = null;
let costumeAspect = 4 / 3;
let costumeItems = new Map(); // "person:sprite" → {sprite, now: matrix, goal: matrix}
let costumeFaces = new Map(); // person → {now, goal}: matrix of the head
let costumeImages = []; // of the chosen filter
let costumeFilter = null; // whose pictures are loaded
let costumeDrawn = 0;
let costumeFrame = null;

function updateCostumes() {
  const on = config.filter && COSTUME_STATES.includes(state);
  if (costumeFilter !== config.filter) {
    costumeFilter = config.filter;
    costumeItems.clear();
    costumeFaces.clear();
    costumeImages = (config.filters.find((f) => f.id === config.filter)?.sprites ?? []).map((file) => {
      const img = new Image();
      img.src = `filters/${config.filter}/${file}`;
      return img;
    });
  }
  if (on && !costumeEvents) {
    costumeEvents = new EventSource("/api/filter/live");
    costumeEvents.onmessage = (e) => placeCostumes(JSON.parse(e.data));
    costumes.width = costumes.clientWidth * COSTUME_RES;
    costumes.height = costumes.clientHeight * COSTUME_RES;
    costumeFrame = requestAnimationFrame(drawCostumes);
  } else if (!on && costumeEvents) {
    costumeEvents.close();
    costumeEvents = null;
    cancelAnimationFrame(costumeFrame);
    costumeItems.clear();
    costumes.getContext("2d").clearRect(0, 0, costumes.width, costumes.height);
  }
}

function placeCostumes(message) {
  if (message.filter !== config.filter) return; // sent before the last change
  costumeAspect = message.aspect;
  const items = new Map();
  for (const [person, sprite, goal] of message.items) {
    const key = `${person}:${sprite}`;
    items.set(key, { person, sprite, goal, now: costumeItems.get(key)?.now ?? goal });
  }
  costumeItems = items; // keeps the painting order of the message
  costumeFaces = new Map(message.faces.map(([person, goal]) => [person, { goal, now: costumeFaces.get(person)?.now ?? goal }]));
}

function drawCostumes(time) {
  costumeFrame = requestAnimationFrame(drawCostumes);
  const elapsed = time - costumeDrawn;
  if (elapsed < 1000 / COSTUME_FPS - 4) return;
  costumeDrawn = time;
  const ctx = costumes.getContext("2d");
  const { width, height } = costumes;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, width, height);
  // same as "object-fit: cover" of the preview
  const scale = Math.max(width, height * costumeAspect);
  const left = (width - scale) / 2;
  const top = (height - scale / costumeAspect) / 2;
  const { widths = [], heads = [] } = config.filters.find((f) => f.id === config.filter) ?? {};
  const ease = 1 - Math.exp(-elapsed / COSTUME_EASE_MS);
  const move = (item) => (item.now = item.now.map((v, i) => v + (item.goal[i] - v) * ease));
  const windows = new Map();
  for (const [person, face] of costumeFaces) {
    const [a, b, c, d, e, f] = move(face);
    const path = new Path2D();
    const ellipse = new Path2D();
    ellipse.ellipse(...FACE_WINDOW, 0, 0, 2 * Math.PI);
    path.addPath(ellipse, new DOMMatrix([a * scale, b * scale, c * scale, d * scale, e * scale + left, f * scale + top]));
    windows.set(person, path);
  }
  // everything except the faces; the own head costume may cover the own face
  const around = (except) => {
    const path = new Path2D();
    path.rect(0, 0, width, height);
    for (const [person, face] of windows) if (person !== except) path.addPath(face);
    return path;
  };
  const everywhere = around(null);
  for (const item of costumeItems.values()) {
    move(item);
    const img = costumeImages[item.sprite];
    if (!img?.complete || !img.naturalWidth) continue;
    const [a, b, c, d, e, f] = item.now;
    const unit = (scale * widths[item.sprite]) / img.naturalWidth;
    ctx.save();
    ctx.clip(heads[item.sprite] ? around(item.person) : everywhere, "evenodd");
    ctx.setTransform(a * unit, b * unit, c * unit, d * unit, e * scale + left, f * scale + top);
    ctx.drawImage(img, 0, 0);
    ctx.restore();
  }
}

// ---------- photo flow ----------

let countdownRun = 0; // goes up with every start and cancel, so an old countdown notices
let capturing = false; // too late to cancel

async function startCountdown() {
  if (state === "countdown" || capturing) return;
  const run = ++countdownRun;
  setState("live"); // make sure the preview is visible
  setState("countdown");

  for (let n = config.countdown_seconds; n > 0; n--) {
    countdownEl.classList.remove("small");
    countdownEl.textContent = n;
    countdownEl.classList.remove("tick");
    void countdownEl.offsetWidth; // restart animation
    countdownEl.classList.add("tick");
    await sleep(1000);
    if (run !== countdownRun) return; // cancelled
  }

  capturing = true;
  countdownEl.textContent = t("smile");
  countdownEl.classList.add("small");
  flash.classList.remove("on");
  void flash.offsetWidth;
  flash.classList.add("on");

  try {
    const res = await fetch("/api/capture", { method: "POST" });
    if (res.status === 503) {
      showToast(t("error_capture_camera"));
      setState("live");
      return;
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const photo = await res.json();
    lastPhoto = photo;
    await showResult(photo);
  } catch (err) {
    console.error("capture failed", err);
    showToast(t("error_capture"));
    setState("live");
  } finally {
    capturing = false;
  }
}

// another tap on the picture during the countdown
function cancelCountdown() {
  if (capturing) return;
  countdownRun++;
  setState("live");
}

function showResult(photo) {
  return new Promise((resolve) => {
    resultImg.onload = resultImg.onerror = () => {
      setState("result");
      resolve();
    };
    resultImg.src = photo.url;
  });
}

// ---------- countdown length ----------

async function chooseCountdown(seconds) {
  try {
    const res = await fetch("/api/countdown", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seconds }),
    });
    if (!res.ok) throw new Error(res.status);
    config.countdown_seconds = (await res.json()).countdown_seconds;
  } catch {
    showToast(t("error_countdown"));
    return;
  }
  if (state === "timer") goLive();
}

function goLive() {
  viewerImg.removeAttribute("src");
  setState("live");
}

// ---------- gallery ----------

async function openGallery() {
  selected.clear();
  setState("gallery");
  galleryEl.scrollTop = 0;
  try {
    const res = await fetch("/api/photos?limit=60");
    galleryPhotos = await res.json();
    galleryEl.classList.toggle("empty", galleryPhotos.length === 0);
    galleryGrid.replaceChildren(
      ...galleryPhotos.map((p, i) => {
        const img = document.createElement("img");
        img.src = p.thumb_url;
        img.loading = "lazy";
        img.alt = "";
        const thumb = el("div", "thumb");
        thumb.dataset.name = p.name;
        thumb.append(img);
        thumb.insertAdjacentHTML("beforeend", '<svg class="check" aria-hidden="true"><use href="#icon-done"></use></svg>');
        thumb.addEventListener("click", () => (state === "select" ? toggleSelected(thumb) : openViewer(i)));
        return thumb;
      }),
    );
  } catch (err) {
    console.error("gallery failed", err);
    galleryPhotos = [];
    galleryEl.classList.add("empty");
  }
  if (state === "gallery") renderMenu(); // "Select" needs photos
}

// select several photos to send them to a phone together or to delete them
function startSelecting() {
  selected.clear();
  for (const thumb of galleryGrid.children) thumb.classList.remove("selected");
  setState("select");
}

function shareSelected() {
  if (selected.size > config.max_shared) return showToast(fmt("selected_max", { n: config.max_shared }), "info");
  sharePhotos(galleryPhotos.filter((p) => selected.has(p.name)), "select");
}

// the photos only leave the gallery, the files are kept in the trash folder
function askTrash() {
  ask({
    title: selected.size === 1 ? "q_trash_one" : "q_trash_many",
    text: "q_trash_text",
    values: { n: selected.size },
    icon: "trash",
    yes: "trash_confirm",
    danger: true,
    cancel: () => setState("select"),
    run: () => post("/api/photos/trash", { names: [...selected] }),
    after: openGallery,
  });
}

let lastToggle = { thumb: null, at: 0 };

function toggleSelected(thumb) {
  const now = performance.now();
  if (lastToggle.thumb === thumb && now - lastToggle.at < CLICK_GUARD_MS) return; // doubled tap
  lastToggle = { thumb, at: now };
  const { name } = thumb.dataset;
  if (!selected.delete(name)) selected.add(name);
  thumb.classList.toggle("selected", selected.has(name));
  renderMenu();
}

// back from the viewer keeps the gallery's scroll position (no reload)
function backToGallery() {
  setState("gallery");
}

// ---------- viewer: full-size photo, swipe left/right ----------

const SWIPE_THRESHOLD = 80; // px the finger must travel to change photo
const TAP_SLOP = 10; // px of movement that still counts as a tap
const SLIDE_MS = 220;

function openViewer(index) {
  viewerIndex = index;
  setViewerImage(0);
  setState("viewer");
  updateViewer();
}

function setViewerImage(offsetPx, animate = false) {
  viewerImg.style.transition = animate ? `transform ${SLIDE_MS}ms ease-out` : "none";
  viewerImg.style.transform = `translateX(${offsetPx}px)`;
}

function updateViewer() {
  const photo = galleryPhotos[viewerIndex];
  viewerImg.src = photo.url;
  viewerCounter.textContent = `${viewerIndex + 1} / ${galleryPhotos.length}`;
  // preload neighbours so the next swipe is instant
  for (const i of [viewerIndex - 1, viewerIndex + 1]) {
    if (galleryPhotos[i]) new Image().src = galleryPhotos[i].url;
  }
  renderMenu(); // enable/disable ◀ ▶
}

// dir: +1 = next (older), -1 = previous (newer)
async function step(dir) {
  const target = viewerIndex + dir;
  if (target < 0 || target >= galleryPhotos.length || sliding) return;
  sliding = true;
  const width = viewerEl.clientWidth;
  setViewerImage(-dir * width, true); // slide current photo out
  await sleep(SLIDE_MS);
  viewerIndex = target;
  updateViewer();
  setViewerImage(dir * width); // new photo starts on the other side…
  void viewerImg.offsetWidth;
  setViewerImage(0, true); // …and slides in
  await sleep(SLIDE_MS);
  sliding = false;
}

let drag = null;

viewerEl.addEventListener("pointerdown", (e) => {
  // ignore the doubled tap that just opened the viewer (see "double taps")
  if (sliding || performance.now() < clicksBlockedUntil) return;
  drag = { id: e.pointerId, x: e.clientX, dx: 0 };
  viewerEl.setPointerCapture(e.pointerId);
});

viewerEl.addEventListener("pointermove", (e) => {
  if (!drag || e.pointerId !== drag.id) return;
  drag.dx = e.clientX - drag.x;
  const atEdge = (drag.dx > 0 && viewerIndex === 0) || (drag.dx < 0 && viewerIndex === galleryPhotos.length - 1);
  setViewerImage(atEdge ? drag.dx * 0.25 : drag.dx); // resist at the first/last photo
});

function endDrag(e) {
  if (!drag || e.pointerId !== drag.id) return;
  const { dx } = drag;
  drag = null;
  if (Math.abs(dx) < TAP_SLOP) {
    setViewerImage(0);
    backToGallery(); // a tap closes the viewer (and blocks the click that follows)
  } else if (dx <= -SWIPE_THRESHOLD && viewerIndex < galleryPhotos.length - 1) {
    step(1);
  } else if (dx >= SWIPE_THRESHOLD && viewerIndex > 0) {
    step(-1);
  } else {
    setViewerImage(0, true); // not far enough: snap back
  }
}
viewerEl.addEventListener("pointerup", endDrag);
viewerEl.addEventListener("pointercancel", endDrag);

// arrow keys, handy when testing with a keyboard
document.addEventListener("keydown", (e) => {
  if (state !== "viewer") return;
  if (e.key === "ArrowRight") step(1);
  if (e.key === "ArrowLeft") step(-1);
  if (e.key === "Escape") backToGallery();
});

// ---------- phones: hotspot + photo QR codes ----------

const HOTSPOT_WAIT_MS = 30000;
let wifiLoaded = false;

const sharePhotos = (photos, returnTo) => withHotspot(returnTo, () => openShare(photos, returnTo));

// "To phone" needs the guest Wi-Fi, which only runs in photobox mode. In the
// other modes ask first, switch, wait until it is up, then go on.
async function withHotspot(returnTo, action) {
  try {
    config.hotspot = !!(await (await fetch("/api/config")).json()).hotspot; // may have changed meanwhile
  } catch { /* keep what we know */ }
  if (state !== returnTo) return;
  if (config.hotspot) return action();
  ask({
    title: "q_hotspot",
    text: "q_hotspot_text",
    icon: "phone",
    yes: "hotspot_confirm",
    cancel: () => setState(returnTo),
    run: () => post("/api/network-mode", { mode: "photobox" }),
    after: async () => {
      setState(returnTo);
      showToast(t("hotspot_starting"), "info", HOTSPOT_WAIT_MS);
      const up = await hotspotUp();
      hideToast();
      if (!up) return showToast(t("error_hotspot"));
      config.hotspot = true;
      if (state === returnTo) action();
    },
  });
}

async function hotspotUp() {
  const end = Date.now() + HOTSPOT_WAIT_MS;
  while (Date.now() < end) {
    await sleep(1000);
    try {
      const s = await (await fetch("/api/status")).json();
      const wifi = s.networks.find((n) => n.id === "wifi");
      // no Wi-Fi at all: development machine
      if (s.hotspot && (!wifi || (wifi.ap && wifi.ipv4.length))) return true;
    } catch { /* try again */ }
  }
  return false;
}

async function loadWifi() {
  if (wifiLoaded) return;
  const res = await fetch("/api/hotspot");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = await res.json();
  wifiQr.innerHTML = body.qr_svg; // SVG generated by our own backend
  wifiSsid.textContent = body.ssid;
  wifiLoaded = true;
}

async function openWifi() {
  try {
    await loadWifi();
  } catch (err) {
    console.error("hotspot failed", err);
    showToast(t("error_share"));
    return;
  }
  shareEl.dataset.mode = "wifi";
  setState("wifi");
}

async function openShare(photos, returnTo) {
  if (!photos[0] || sharing || state === "share") return;
  sharing = true;
  let body;
  try {
    await loadWifi();
    const res = await fetch("/api/share", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ names: photos.map((p) => p.name) }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    body = await res.json();
  } catch (err) {
    console.error("share failed", err);
    showToast(t("error_share"));
    return;
  } finally {
    sharing = false;
  }
  if (state !== returnTo) return; // the guest moved on while the code was loading
  photoQr.innerHTML = body.qr_svg;
  const title = $("#share-step-photo");
  title.dataset.i18n = photos.length > 1 ? "share_step_photos" : "share_step_photo";
  title.textContent = t(title.dataset.i18n);
  shareEl.dataset.mode = "photo";
  shareReturn = returnTo;
  setState("share");

  // Count down; when the link expires the codes are useless, so close them.
  // Closing earlier ("Back" or idle) keeps the link valid for the phone.
  const expiresAt = Date.now() + body.expires_in * 1000;
  const tick = () => {
    if (state !== "share") return stopShareTimer();
    const left = Math.max(0, Math.round((expiresAt - Date.now()) / 1000));
    shareTimerEl.textContent = `${t("share_valid")} ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    if (left === 0) closeShare();
  };
  clearInterval(shareTimer);
  tick();
  shareTimer = setInterval(tick, 1000);
}

function stopShareTimer() {
  clearInterval(shareTimer);
  shareTimer = null;
  photoQr.replaceChildren();
}

function closeShare() {
  if (state === "share") setState(shareReturn);
}

// ---------- settings: status, network mode, SSH, restart ----------

function openSettings() {
  setState("settings");
  if (status) renderStatus();
  refreshStatus();
  clearInterval(statusTimer);
  statusTimer = setInterval(refreshStatus, 3000);
}

function stopStatus() {
  clearInterval(statusTimer);
  statusTimer = null;
}

async function refreshStatus() {
  try {
    const res = await fetch("/api/status");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    status = await res.json();
  } catch (err) {
    console.error("status failed", err);
    return;
  }
  config.hotspot = !!status.hotspot;
  if (!STATUS_STATES.includes(state)) return;
  renderStatus();
  if (state === "netmode") renderNetmode();
  if (state === "homewifi") renderHomewifi();
  if (["settings", "netmode", "homewifi"].includes(state)) renderMenu(); // buttons depend on the status
}

const fmt = (key, values) => t(key).replace(/\{(\w+)\}/g, (_, k) => values[k] ?? "");

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

// one "label: value" line; value is text or an element
function row(label, value, cls) {
  const r = el("div", "st-row");
  const v = el("span", cls);
  if (value instanceof Node) v.append(value);
  else v.textContent = value ?? "–";
  r.append(el("span", null, label), v);
  return r;
}

function card(titleKey, ...children) {
  const c = el("section", "st-card");
  c.append(el("h3", null, t(titleKey)), ...children);
  return c;
}

function duration(seconds) {
  if (seconds == null) return "–";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}

function renderStatus() {
  const s = status;
  const net = (id) => s.networks.find((n) => n.id === id);
  const ips = (n) => (n.ipv4.length ? n.ipv4.map((a) => a.split("/")[0]).join(", ") : null);

  // network
  const netCard = card("st_network");
  netCard.append(row(t("st_mode"), el("span", "st-badge", t(`mode_${s.mode}`))));
  const wifi = net("wifi");
  if (wifi) {
    const label = t(ROLE_LABELS[wifi.role] ?? "st_wifi");
    const chosen = config.home_wifis.find((w) => w.id === s.home_wifi)?.ssid; // say what it is looking for
    const what = wifi.ap
      ? wifi.ssid ?? (wifi.role === "admin" ? s.admin_wifi?.ssid : null)
      : wifi.ssid || [chosen, t("st_not_connected")].filter(Boolean).join(" · ");
    netCard.append(row(label, [what, ips(wifi)].filter(Boolean).join(" · "), wifi.ssid || wifi.ap ? null : "st-warn"));
    netCard.append(row("", dhcpText(wifi), "st-sub"));
  }
  const cable = net("cable");
  if (cable) {
    netCard.append(row(t("st_cable"), ips(cable) ?? t("st_not_connected"), ips(cable) ? null : "st-sub"));
  }
  if (s.admin_wifi) {
    const box = el("div", "st-admin");
    const qr = el("div", "qr");
    qr.innerHTML = s.admin_wifi.qr_svg; // SVG generated by our own backend
    box.append(qr, el("div", "st-sub", fmt("st_admin_hint", { ip: s.admin_wifi.address, ssid: s.admin_wifi.ssid })));
    netCard.append(box);
  }

  // usage
  const u = s.usage;
  const useCard = card(
    "st_usage",
    row(t("st_photos_24h"), String(u.photos_24h)),
    row(t("st_photos_total"), String(u.photos_total)),
    row(t("st_photos_stored"), String(u.photos_stored)),
  );

  // ssh
  const ssh = s.ssh;
  const sshCard = card(
    "st_ssh",
    row(t("st_service"), t(ssh.active ? "st_running" : "st_stopped"), ssh.active ? "st-good" : "st-warn"),
    row(t("st_login"), t(ssh.password ? "st_password_on" : "st_keys_only"), ssh.password ? "st-bad" : "st-good"),
    row(t("st_sessions"), ssh.sessions.length ? `${ssh.sessions.length}: ${ssh.sessions.join(", ")}` : t("st_none")),
  );

  // system
  const y = s.system;
  const temp = y.temp_c;
  const now = y.throttled.filter((f) => !f.endsWith("_past"));
  const past = y.throttled.filter((f) => f.endsWith("_past")).map((f) => t(`th_${f.replace("_past", "")}`));
  const throttleText = now.length
    ? now.map((f) => t(`th_${f}`)).join(", ")
    : past.length ? fmt("st_throttle_past", { list: past.join(", ") }) : t("st_throttle_none");
  const time = new Date(y.time);
  const sysCard = card(
    "st_system",
    row(t("st_cpu_temp"), temp == null ? null : `${temp.toFixed(1)} °C`, temp == null ? null : temp >= 80 ? "st-bad" : temp >= 70 ? "st-warn" : "st-good"),
    row(t("st_throttling"), throttleText, now.length ? "st-bad" : past.length ? "st-warn" : "st-good"),
    row(t("st_load"), y.cpu_percent == null ? null : `${Math.round(y.cpu_percent)} %`),
    row(t("st_memory"), y.mem_total_mb ? `${y.mem_used_mb} / ${y.mem_total_mb} MB` : null),
    row(t("st_disk"), y.disk_free_gb != null ? `${y.disk_free_gb} / ${y.disk_total_gb} GB` : null),
    row(t("st_camera"), y.camera === "unavailable" ? t("st_camera_missing") : y.camera.replace(/^picamera2 \((.*)\)$/, "$1"), y.camera === "unavailable" ? "st-bad" : null),
    row(
      t("st_time"),
      `${time.toLocaleString(lang === "de" ? "de-DE" : "en-GB", { dateStyle: "short", timeStyle: "short" })} · ${t(y.ntp ? "st_ntp_ok" : "st_ntp_no")}`,
      y.ntp === false ? "st-warn" : null,
    ),
    row(t("st_uptime"), duration(y.uptime_s)),
    row(t("st_build"), y.build),
  );
  // tap → charts over time
  sysCard.classList.add("st-link");
  sysCard.querySelector("h3").append(el("span", "st-more", `${t("st_more")} ›`));
  sysCard.addEventListener("click", openHistory);

  const left = el("div");
  left.style.display = "grid";
  left.style.gap = "20px";
  left.append(netCard, useCard);
  const right = el("div");
  right.style.display = "grid";
  right.style.gap = "20px";
  right.style.alignContent = "start";
  right.append(sshCard, sysCard);
  statsEl.replaceChildren(left, right);
}

function dhcpText(n) {
  if (n.dhcp === "server") return fmt("st_dhcp_server", { n: n.dhcp_leases ?? 0, pool: n.dhcp_pool ?? "?" });
  if (n.dhcp === "client") return t("st_dhcp_client");
  return "";
}

// ---------- history: CPU load, temperature, memory over time ----------

const HISTORY_RANGES = [
  ["range_15m", 15],
  ["range_1h", 60],
  ["range_6h", 360],
  ["range_24h", 1440],
  ["range_7d", 10080],
];
// time axis: a label every … seconds, per range
const HISTORY_TICKS = { 15: 300, 60: 900, 360: 3600, 1440: 4 * 3600, 10080: 24 * 3600 };
// one chart per measure (field = column in /api/history points); fixed scales compare well at a glance
const HISTORY_SERIES = [
  { field: 1, key: "st_load", unit: "%", min: 0, max: 100, ticks: [0, 50, 100] },
  { field: 2, key: "st_cpu_temp", unit: "°C", min: 30, max: 90, ticks: [40, 60, 80], limit: 80 },
  { field: 3, key: "st_memory", unit: "%", min: 0, max: 100, ticks: [0, 50, 100] },
];
const PAD = { left: 96, right: 20, top: 14, bottom: 40 };
let historyCross = []; // per chart: redraws the tapped-time marker

function openHistory() {
  historyAt = null;
  historyData = null;
  setState("history");
  renderHistory();
  refreshHistory();
  clearInterval(historyTimer);
  historyTimer = setInterval(refreshHistory, 5000);
}

function stopHistory() {
  clearInterval(historyTimer);
  historyTimer = null;
}

function setHistoryRange(minutes) {
  historyMinutes = minutes;
  historyAt = null;
  historyData = null;
  renderHistory();
  renderMenu();
  refreshHistory();
}

async function refreshHistory() {
  const minutes = historyMinutes;
  try {
    const res = await fetch(`/api/history?minutes=${minutes}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (minutes !== historyMinutes || state !== "history") return; // answer came too late
    historyData = data;
  } catch (err) {
    console.error("history failed", err);
    return;
  }
  renderHistory();
}

const valueText = (spec, v) => `${spec.unit === "°C" ? v.toFixed(1) : Math.round(v)} ${spec.unit}`;
// time labels; over several days the weekday matters ("Mo., 30.11." on the axis)
const clockText = (ts, { seconds = false, day = false } = {}) =>
  new Date(ts * 1000).toLocaleString(lang === "de" ? "de-DE" : "en-GB", {
    ...(day ? { weekday: "short" } : {}),
    hour: "2-digit",
    minute: "2-digit",
    ...(seconds ? { second: "2-digit" } : {}),
  });
const dayText = (ts) =>
  new Date(ts * 1000).toLocaleDateString(lang === "de" ? "de-DE" : "en-GB", { weekday: "short", day: "numeric", month: "numeric" });

function renderHistory() {
  if (state !== "history") return;
  historyCross = [];
  const panels = HISTORY_SERIES.map((spec) => {
    const values = (historyData?.points ?? []).map((p) => p[spec.field]).filter((v) => v != null);
    const panel = el("section", "hist-card");
    const head = el("div", "hist-head");
    head.append(
      el("h3", null, t(spec.key)),
      el(
        "span",
        "hist-minmax",
        values.length ? fmt("hist_minmax", { min: valueText(spec, Math.min(...values)), max: valueText(spec, Math.max(...values)) }) : "",
      ),
      el("span", "hist-now", values.length ? valueText(spec, values.at(-1)) : "–"),
    );
    const plot = el("div", "hist-plot");
    panel.append(head, plot);
    return [panel, plot, spec, values];
  });
  historyCharts.replaceChildren(...panels.map(([panel]) => panel));
  for (const [, plot, spec, values] of panels) drawHistoryChart(plot, spec, values);
}

function drawHistoryChart(plot, spec, values) {
  const W = plot.clientWidth;
  const H = plot.clientHeight;
  if (!W || !H) return;
  const d = historyData;
  const t1 = d ? d.now : Date.now() / 1000;
  const t0 = t1 - historyMinutes * 60;
  // temperature: widen the scale if a value lies outside
  const lo = Math.min(spec.min, ...values.map((v) => Math.floor(v / 10) * 10));
  const hi = Math.max(spec.max, ...values.map((v) => Math.ceil(v / 10) * 10));
  const x = (ts) => PAD.left + ((ts - t0) / (t1 - t0)) * (W - PAD.left - PAD.right);
  const y = (v) => PAD.top + (1 - (v - lo) / (hi - lo)) * (H - PAD.top - PAD.bottom);
  const base = H - PAD.bottom;
  const f = (n) => n.toFixed(1);
  const parts = [];

  // grid and value labels
  for (const tick of spec.ticks) {
    parts.push(`<line class="hist-grid" x1="${PAD.left}" x2="${W - PAD.right}" y1="${f(y(tick))}" y2="${f(y(tick))}"/>`);
    parts.push(`<text x="${PAD.left - 12}" y="${f(y(tick) + 7)}" text-anchor="end">${tick} ${spec.unit}</text>`);
  }
  if (spec.limit != null) {
    parts.push(`<line class="hist-limit" x1="${PAD.left}" x2="${W - PAD.right}" y1="${f(y(spec.limit))}" y2="${f(y(spec.limit))}"/>`);
    parts.push(`<text class="hist-limit-label" x="${W - PAD.right - 6}" y="${f(y(spec.limit) - 8)}" text-anchor="end">${t("hist_throttle")}</text>`);
  }
  // time axis: labels on round local times
  parts.push(`<line class="hist-axis" x1="${PAD.left}" x2="${W - PAD.right}" y1="${base}" y2="${base}"/>`);
  const every = HISTORY_TICKS[historyMinutes];
  const shift = new Date().getTimezoneOffset() * 60;
  for (let ts = Math.ceil((t0 - shift) / every) * every + shift; ts <= t1; ts += every) {
    const px = x(ts);
    if (px < PAD.left + 30 || px > W - PAD.right - 30) continue;
    parts.push(`<line class="hist-axis" x1="${f(px)}" x2="${f(px)}" y1="${base}" y2="${base + 8}"/>`);
    parts.push(`<text x="${f(px)}" y="${base + 32}" text-anchor="middle">${historyMinutes > 1440 ? dayText(ts) : clockText(ts)}</text>`);
  }

  // the measurements; a gap (backend not running) breaks the line
  const pts = (d?.points ?? []).filter((p) => p[spec.field] != null).map((p) => [p[0], p[spec.field]]);
  const segments = [];
  for (const p of pts) {
    const seg = segments.at(-1);
    if (seg && p[0] - seg.at(-1)[0] <= 2.5 * d.step) seg.push(p);
    else segments.push([p]);
  }
  for (const seg of segments) {
    const line = seg.map(([ts, v]) => `${f(x(ts))},${f(y(v))}`).join(" ");
    if (seg.length > 1) {
      parts.push(`<polygon class="hist-area" points="${f(x(seg[0][0]))},${base} ${line} ${f(x(seg.at(-1)[0]))},${base}"/>`);
      parts.push(`<polyline class="hist-line" points="${line}"/>`);
    } else {
      parts.push(`<circle class="hist-dot" cx="${f(x(seg[0][0]))}" cy="${f(y(seg[0][1]))}" r="4"/>`);
    }
  }
  if (pts.length) parts.push(`<circle class="hist-dot" cx="${f(x(pts.at(-1)[0]))}" cy="${f(y(pts.at(-1)[1]))}" r="7"/>`);
  parts.push(`<g class="hist-cross"></g>`);

  plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">${parts.join("")}</svg>`;
  if (pts.length < 2) plot.append(el("div", "hist-empty", t("hist_empty")));

  // tapped time: vertical line, dot and the value at that time (same time on all charts)
  const cross = plot.querySelector(".hist-cross");
  const drawCross = () => {
    if (historyAt == null || !pts.length) return (cross.innerHTML = "");
    const [ts, v] = pts.reduce((a, b) => (Math.abs(b[0] - historyAt) < Math.abs(a[0] - historyAt) ? b : a));
    if (Math.abs(ts - historyAt) > 3 * d.step) return (cross.innerHTML = "");
    const px = x(ts);
    const label = `${clockText(ts, { seconds: historyMinutes <= 60, day: historyMinutes > 1440 })} · ${valueText(spec, v)}`;
    const boxW = label.length * 13 + 28;
    const bx = px + boxW + 16 > W - PAD.right ? px - boxW - 12 : px + 12;
    cross.innerHTML =
      `<line x1="${f(px)}" x2="${f(px)}" y1="${PAD.top}" y2="${base}"/>` +
      `<circle class="hist-dot" cx="${f(px)}" cy="${f(y(v))}" r="7"/>` +
      `<rect x="${f(bx)}" y="${PAD.top}" width="${boxW}" height="38" rx="8"/>` +
      `<text x="${f(bx + 14)}" y="${PAD.top + 27}">${label}</text>`;
  };
  historyCross.push(drawCross);
  drawCross();

  const pick = (e) => {
    const rect = plot.getBoundingClientRect();
    const share = (e.clientX - rect.left - PAD.left) / (W - PAD.left - PAD.right);
    historyAt = t0 + Math.min(1, Math.max(0, share)) * (t1 - t0);
    historyCross.forEach((draw) => draw());
  };
  plot.addEventListener("pointerdown", (e) => {
    plot.setPointerCapture(e.pointerId);
    pick(e);
  });
  plot.addEventListener("pointermove", (e) => {
    if (plot.hasPointerCapture(e.pointerId)) pick(e);
  });
}

// ---------- help ----------

function openHelp() {
  renderHelp();
  helpEl.scrollTop = 0;
  setState("help");
}

// "**bold**" in help texts becomes <strong>; everything else stays plain text
function richText(parent, text) {
  text.split("**").forEach((part, i) => {
    if (part) parent.append(i % 2 ? el("strong", null, part) : document.createTextNode(part));
  });
}

function renderHelp() {
  const values = {
    countdown: config.countdown_seconds,
    idle: config.idle_timeout_seconds,
    link_min: Math.round(config.link_seconds / 60),
    admin_ssid: ADMIN_SSID(),
    admin_ip: status?.admin_wifi?.address ?? ADMIN_IP,
  };
  helpSections.replaceChildren(
    ...HELP[lang].filter((s) => !s.when || (Array.isArray(config[s.when]) ? config[s.when].length : config[s.when])).map((s) => {
      const section = el("section", "help-card");
      const list = el("ul");
      for (const item of s.items) {
        const li = el("li");
        richText(li, item.replace(/\{(\w+)\}/g, (_, k) => values[k] ?? ""));
        list.append(li);
      }
      section.append(el("h3", null, s.title), list);
      return section;
    }),
  );
}

// ---------- questions ----------

function ask(question) {
  confirmation = question;
  setState("confirm");
}

async function confirmYes() {
  const question = confirmation;
  try {
    await question.run();
  } catch (err) {
    console.error("settings action failed", err);
    showToast(t("error_settings"));
    (question.cancel ?? openSettings)();
    return;
  }
  if (question.after) question.after();
  else openSettings();
}

async function post(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
}

// ---------- Wi-Fi mode: home / standalone / photobox ----------

// The built-in Wi-Fi does one job at a time (see deploy/admin/netmode.sh).
const NET_MODES = ["home", "standalone", "photobox"];
const NET_MODE_ICONS = { home: "wifi", standalone: "key", photobox: "phone" };
// what the built-in Wi-Fi is doing (status "role") → label
const ROLE_LABELS = { home: "st_wifi", admin: "st_admin_wifi", guest: "st_guest", cable: "st_cable" };

function openNetmode() {
  renderNetmode();
  setState("netmode");
}

function renderNetmode() {
  const values = { ssid: ADMIN_SSID(), ip: ADMIN_IP };
  netmodeCards.replaceChildren(
    ...NET_MODES.map((mode) => {
      const active = status?.mode === mode;
      const c = el("section", "nm-card" + (active ? " active" : ""));
      const h = el("h3", null, t(`mode_${mode}`));
      if (active) h.append(el("span", "st-badge", t("mode_active")));
      c.append(h, el("p", null, fmt(`netmode_${mode}_text`, values)));
      if (mode !== "photobox" && config.hotspot_enabled) c.append(el("p", "st-sub", t("netmode_no_phone")));
      return c;
    }),
  );
}

// With several home Wi-Fis, "Home" first asks which one to join.
const choosesHomeWifi = (mode) => mode === "home" && config.home_wifis.length > 0;

function openHomewifi() {
  renderHomewifi();
  setState("homewifi");
}

function renderHomewifi() {
  homewifiList.replaceChildren(
    ...config.home_wifis.map(({ id, ssid }) => {
      const active = status?.home_wifi === id;
      const c = el("section", "nm-card" + (active ? " active" : ""));
      const h = el("h3", null, ssid);
      if (active) h.append(el("span", "st-badge", t("mode_active")));
      c.append(h);
      return c;
    }),
  );
}

const ADMIN_IP = "192.168.73.1";
const ADMIN_SSID = () => status?.admin_wifi?.ssid ?? "Photobox-Admin";

async function switchNetworkMode(mode) {
  try {
    await post("/api/network-mode", { mode });
  } catch (err) {
    console.error("network mode failed", err);
    showToast(t("error_settings"));
    return;
  }
  showToast(t("switching"), "info");
  openSettings();
}

function askSshPassword(enabled) {
  ask({
    title: enabled ? "q_ssh_on" : "q_ssh_off",
    text: enabled ? "q_ssh_on_text" : "q_ssh_off_text",
    icon: "key",
    yes: "yes",
    danger: enabled,
    run: () => post("/api/ssh-password", { enabled }),
  });
}

function askReboot() {
  ask({
    title: "q_reboot",
    text: "q_reboot_text",
    icon: "restart",
    yes: "reboot_confirm",
    danger: true,
    run: () => post("/api/reboot"),
    after: () => {
      preview.removeAttribute("src"); // stop the stream
      setState("rebooting");
      waitForRestart();
    },
  });
}

// after a restart the kiosk browser is started anew; this only helps when
// the page is open somewhere else (e.g. a laptop during development)
async function waitForRestart() {
  await sleep(20000);
  while (state === "rebooting") {
    try {
      if ((await fetch("/api/health", { cache: "no-store" })).ok) return location.reload();
    } catch { /* still down */ }
    await sleep(3000);
  }
}

// ---------- question / goodbye box ----------

function renderBox() {
  if (state === "confirm") {
    powerIcon.setAttribute("href", `#icon-${confirmation.icon}`);
    powerTitle.textContent = fmt(confirmation.title, confirmation.values ?? {});
    powerText.textContent = fmt(confirmation.text, confirmation.values ?? {});
    return;
  }
  const [icon, title, text] = {
    power1: ["power", "power_q1", null],
    power2: ["power", "power_q2", null],
    powering: ["power", "power_bye", "power_bye_text"],
    rebooting: ["restart", "rebooting", "rebooting_text"],
  }[state];
  powerIcon.setAttribute("href", `#icon-${icon}`);
  powerTitle.textContent = t(title);
  powerText.textContent = text ? t(text) : "";
}

// ---------- power off ----------

async function powerOff() {
  try {
    const res = await fetch("/api/power-off", { method: "POST" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
  } catch (err) {
    console.error("power off failed", err);
    showToast(t("error_power"));
    openSettings();
    return;
  }
  preview.removeAttribute("src"); // stop the stream
  setState("powering");
}

// ---------- toast ----------

function showToast(message, kind = "error", ms = 4000) {
  toast.textContent = message;
  toast.classList.toggle("info", kind === "info");
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, ms);
}

function hideToast() {
  toast.classList.remove("show");
}

// ---------- kiosk hardening ----------

// on the touchscreen (?kiosk=1) there is no mouse pointer
if (new URLSearchParams(location.search).has("kiosk")) document.documentElement.classList.add("kiosk");
document.addEventListener("contextmenu", (e) => e.preventDefault());
document.addEventListener("dragstart", (e) => e.preventDefault());

// ---------- start ----------

async function init() {
  try {
    const res = await fetch("/api/config");
    if (res.ok) config = { ...config, ...(await res.json()) };
  } catch { /* keep defaults */ }
  lang = loadLanguage(config.default_language);
  // without a camera the preview shows a notice, which must stay readable
  for (const layer of [preview, costumes]) layer.classList.toggle("mirrored", !!config.mirror_preview && config.camera);
  app.classList.toggle("no-camera", !config.camera);
  applyTexts();
  setState("live");
  startPreview();
}

init();
