/* BE Interunit Control web UI. Vanilla JS, relative paths so it works behind HA ingress. */
"use strict";

// ---------- language ----------------------------------------------------------------------------------------
const T = {
  da: {
    taper: "Bremse ladning ved fuld", taper_hint: "Når én pakke er foran de andre og dens højeste celle når grænsen, sættes inverterens ladeeffekt 100 W ned pr. minut, så længe en celle i en af pakkerne er ved grænsen (aldrig op), også når de andre har indhentet den, til controlleren melder 100 % eller systemet aflader. Så skrives den gamle værdi tilbage.",
    taper_on: "Aktiv: {0} W (før {1} W), højeste celle i {2}", taper_off: "Ikke aktiv", g_taper: "Bremse ladning ved fuld",
    auto_allowed: "Må balancere automatisk", balance_next: "Balancér ved næste opladning",
    monitor: "Cellemonitor", cm_none: "Ingen cellespændinger endnu. Slå \"send alle cellespændinger\" til i MQTT-indstillingerne i Battery-Emulator; de kommer én gang i minuttet.",
    cm_frozen: "Pakken sover (balancerer) og sender ikke: de sidste rigtige værdier vises.", cm_soc_note: "Målt ved {0} % SoC: skævheden er mest retvisende over 90 %.",
    cm_avg: "Gennemsnit", cm_high: "Højeste", cm_low: "Laveste", cm_sd: "Spredning", cm_measured: "Målt", cm_missing: "{0} celler uden måling", cm_cell: "Celle", cm_module: "modul",
    cm_above: "Over gennemsnit", cm_below: "Under gennemsnit", cm_bal: "Balancerer", cm_table: "Vis som tabel", cm_dev: "Fra gennemsnit (mV)", cm_label: "Cellespændinger for {0}",
    overview: "Oversigt", cells: "Celler", balancing: "Balancering", settings: "Indstillinger", log: "Log",
    stored: "Lagret energi", online_cap: "Kapacitet online", missing: "Mangler", packs_out: "Pakker ude", packs_held: "Ude, men talt med",
    none: "ingen", of_total: "af {0} kWh i alt", reserve: "reserve {0} kWh", compare: "Sammenlign: {0}",
    soc: "SoC", capacity: "Brugbar kapacitet", energy: "Lagret", delta_full: "Delta ved fuld", delta_now: "Delta nu",
    voltage: "Spænding", power: "Effekt", gap: "Spændingsforskel", last_bal: "Sidst balanceret", need: "Behov",
    source: "kilde", learned: "lært", bms: "BMS, foreløbig", soh: "SOH, beregnet", nominal: "nominel", src_full: "BMS ved fuld", src_counted: "talt mellem fuld og inverterens minimum", anchor_soc: "foreløbig, fra SoC", anchor_bms: "kalibreret til BMS", calib: "Kalibrér lagret energi til BMS", calib_hint: "Sætter den talte energi til BMS'ens værdi for alle pakker, der er online. Den lærte kapacitet røres ikke. Bedst når batteriet har hvilet lidt.", calib_confirm: "Sæt lagret energi til BMS'ens værdi for alle pakker, der er online?", calib_done: "Kalibreret til BMS", anchor_full: "inverterens maksimum", bms_cmp: "Batteriets remaining {0} kWh · afvigelse {1} kWh", ctrl_cmp: "Controller {0} kWh · afvigelse {1} kWh",
    info_label: "Forklaring",
    info_stored: "Lagret energi: det, der kan tages ud over inverterens minimum, efter BMS'ernes SoC og udjævnet. Predbat bruger samme tal plus reserven under minimum.",
    info_counted: "Talt: appens egen optælling af strømmen ind og ud af pakkerne, også over minimum.",
    info_ctrl: "Controller: den restenergi i kWh, som pakkernes BMS'er selv oplyser, lagt sammen af controlleren. Det, der ligger under inverterens minimum, er trukket fra.",
    info_auto: "Automatisk balancering: starter selv en balancering, når det planlagte vindue åbner, og stopper den igen. Har en pakke med højere spænding end de andre ventet 10 minutter på at koble ind, starter den også selv hjælp til ind-kobling, uden at spørge. Det sker først, når systemet har afladet i 15 minutter, og ikke hvis der kommer en opladning inden for 3 timer, som de andre pakker rækker til.",
    info_taper: "Bremse ladning ved fuld: når én pakke er foran de andre nær fuld, sænkes inverterens ladeeffekt gradvist. Den gamle værdi skrives tilbage bagefter.",
    info_rejoin: "Hjælp ind-kobling: gør pakken med højeste spænding til hovedpakke. Controlleren sættes på pause, alle kontaktorer åbnes, og når der ikke løber strøm, lukker controlleren den højeste pakke ind først. De andre følger via pre-join. Batteriet er helt frakoblet i mindst 10 sekunder.",
    info_rejoin_when: "Det kræver, at en pakke venter på at koble ind, og at systemet aflader med mindst 300 W. Her på siden spørges der først; knappen i Home Assistant starter med det samme.",
    info_abort: "Afbryd alt: stopper balancering og hjælp til ind-kobling og lader alle pakker komme ind igen.",
    info_diff: "Afvigelsen er lagret energi minus controllerens tal, kun for de pakker, der er inde: controlleren ser ikke de andre. Lidt afvigelse er normal, for SoC er afrundet.", anchor_empty: "inverterens minimum", inv_power: "Inverter {0} kW · pakker {1} kW", above_min: "over inverterens minimum ({0} %)", counted_kwh: "Talt {0} kWh", usable_over: "{0} kWh over minimum",
    st_online: "Online", st_balancing: "Balancerer", st_offline: "Offline", st_fault: "Fejl", st_paused: "Pauset", fl_auto: "Auto", fl_excluded: "Ikke auto-balancering", fl_next: "Balancér ved næste opladning",
    st_waiting_to_reconnect: "Venter på ind-kobling",
    need_ok: "OK", need_watch: "Hold øje", need_needed: "Nødvendig",
    start_bal: "Start balancering", stop_bal: "Stop balancering", rejoin: "Hjælp ind-kobling", abort: "Afbryd alt",
    auto: "Automatisk balancering", auto_hint: "Fra: pilot'en anbefaler og logger kun, hvad den ville gøre.",
    plan: "Plan", no_plan: "Ingen pakke har brug for balancering.", window: "Vindue", no_window: "Intet egnet vindue i prognosen.",
    provisional: "Foreløbigt: ligger efter Predbats prognose for lagret energi. Batteriets tilstand er skønnet ud fra samme klokkeslæt i prognosen (≈). Det tjekkes for alvor, når prognosen når frem.",
    mean_price: "Gennemsnitspris", deadline: "Senest", price_src: "Priser: {0}",
    would_start: "Vinduet er åbent – ville starte nu (auto er fra).", blocked: "Blokeret: {0}",
    session: "Igangværende balancering", no_session: "Ingen pakke balancerer.", started: "Startet", planned_end: "Planlagt slut",
    by: "Startet af", rejoin_state: "Ind-kobling", phase: "Fase", direction: "Retning", isolated: "Isoleret",
    rj_wait: "Hjælpen venter", rj_wait_discharge: "til systemet har afladet i 15 minutter", rj_wait_charge: "opladning ventes fra", rj_wait_lasts: "de andre rækker",
    waiting: "Venter", result: "Sidste resultat", price: "Pris (øre/kWh)", soc_fc: "Predbat SoC-prognose (kWh)",
    threshold: "Dyr over", expensive_slots: "Dyre halvtimer", drop: "Fald i vinduet", others: "Andre pakker ved start",
    ends_before: "Slutter før afladning", yes: "ja", no: "nej", history: "Historik",
    rate: "mV/t", done_early: "Færdig før tid", d_start: "Delta start", d_end: "Delta slut", rec_hours: "Anbefalet tid", rec_hint: "{0} mV/t (median af {1})", rate_min: "mindst – pakken var muligvis færdig før tid",
    start: "Start", end: "Slut", hours: "Timer", before: "Delta før", after: "Delta efter",
    cell_v: "Cellespænding (V)", delta_mv: "Celle-delta (mV)", soc_pct: "SoC (%)", sleep: "Sover (balancerer)",
    zoom_reset: "Nulstil zoom", zoom_hint: "Zoom: Ctrl + rullehjul over en graf, træk for at flytte, dobbeltklik for at nulstille. På telefon: knib og træk med én finger.",
    all_packs: "Alle", cmax_v: "Højeste celle (V)", all_hint: "Klik på et navn for at skjule eller vise det. Controllerens SoC (stiplet) er den, inverteren ser. En pakkes linje er afbrudt, mens den sover (balancerer).",
    cmax: "Højeste celle", cmin: "Laveste celle", delta: "Delta", at_full: "Delta ved fuld (dagsværdi)",
    no_data: "Ingen data endnu.", frozen: "Pakken sover – værdierne er frosne og vises ikke.",
    save: "Gem", saved: "Gemt", emulators: "Emulatorer", name: "Navn", role: "Rolle", controller: "Controller",
    topic: "MQTT-emne", btype: "Batteritype", no_cmd: "kan ikke sættes til at balancere", status: "Status", r_pack: "Pakke", r_controller: "Controller", r_ignore: "Ignorér",
    g_need: "Balanceringsbehov", g_window: "Balanceringsvindue", g_rejoin: "Ind-kobling", g_energy: "Energitælling", g_sources: "Kilder i Home Assistant",
    time: "Tid", level: "Niveau", message: "Besked", pack: "Pakke", queue: "Kommandokø", disconnected: "Ingen forbindelse til add-on'en",
    mqtt_down: "MQTT afbrudt", live: "Live", confirm_start: "Start balancering af {0} i {1} timer?",
    confirm_abort: "Stop balancering/ind-kobling og slip alle pakker fri (RESUME)?", confirm_rejoin: "Gør pakken med højeste spænding til hovedpakke? Controlleren får Pause charge/discharge, efter 5 s Open Contactors (STOP, alle kontaktorer åbnes), og når der ikke løber strøm, Resume charge/discharge: controlleren lukker den højeste ind først, de andre kommer ind via pre-join.",
    controller_info: "Controller", forecast_err: "Prognose: {0}", range: "Periode", h6: "6 t", h12: "12 t", h24: "24 t", h48: "48 t",
    sec: "sek", ago: "{0} siden", never: "aldrig", dir_charge: "opladning", dir_discharge: "afladning",
  },
  en: {
    taper: "Charge taper near full", taper_hint: "When one pack is ahead of the others and its highest cell reaches the limit, the inverter's charge rate is lowered by 100 W a minute while a cell in any pack is at the limit (never raised), also once the others have caught up, until the controller reports 100 % or the system discharges. Then the old value is written back.",
    taper_on: "Active: {0} W (was {1} W), highest cell in {2}", taper_off: "Not active", g_taper: "Charge taper near full",
    auto_allowed: "May balance automatically", balance_next: "Balance at the next charge",
    monitor: "Cell monitor", cm_none: "No cell voltages yet. Turn on \"send all cell voltages\" in Battery-Emulator's MQTT settings; they come once a minute.",
    cm_frozen: "The pack is asleep (balancing) and does not send: the last real values are shown.", cm_soc_note: "Measured at {0} % SoC: the spread tells most above 90 %.",
    cm_avg: "Average", cm_high: "Highest", cm_low: "Lowest", cm_sd: "Spread (SD)", cm_measured: "Measured", cm_missing: "{0} cells without a reading", cm_cell: "Cell", cm_module: "module",
    cm_above: "Above average", cm_below: "Below average", cm_bal: "Balancing", cm_table: "Show as table", cm_dev: "From average (mV)", cm_label: "Cell voltages of {0}",
    overview: "Overview", cells: "Cells", balancing: "Balancing", settings: "Settings", log: "Log",
    stored: "Stored energy", online_cap: "Capacity online", missing: "Missing", packs_out: "Packs out", packs_held: "Out, still counted",
    none: "none", of_total: "of {0} kWh in total", reserve: "reserve {0} kWh", compare: "Compare: {0}",
    soc: "SoC", capacity: "Usable capacity", energy: "Stored", delta_full: "Delta at full", delta_now: "Delta now",
    voltage: "Voltage", power: "Power", gap: "Voltage gap", last_bal: "Last balanced", need: "Need",
    source: "source", learned: "learned", bms: "BMS, preliminary", soh: "SOH, calculated", nominal: "nominal", src_full: "BMS at full", src_counted: "counted between full and the inverter's minimum", anchor_soc: "preliminary, from the SoC", anchor_bms: "calibrated to the BMS", calib: "Calibrate stored energy to the BMS", calib_hint: "Sets the counted energy to the BMS's figure for every pack that is online. The learned capacity is not touched. Best when the battery has rested a while.", calib_confirm: "Set stored energy to the BMS's figure for every pack that is online?", calib_done: "Calibrated to the BMS", anchor_full: "inverter's maximum", bms_cmp: "Battery's remaining {0} kWh · difference {1} kWh", ctrl_cmp: "Controller {0} kWh · difference {1} kWh",
    info_label: "Explanation",
    info_stored: "Stored energy: what can be taken out above the inverter's minimum, from the BMSs' SoC and smoothed. Predbat uses the same figure plus the reserve below the minimum.",
    info_counted: "Counted: the app's own count of the power in and out of the packs, also above the minimum.",
    info_ctrl: "Controller: the remaining energy in kWh the packs' BMSs report themselves, added up by the controller. What lies below the inverter's minimum is taken off.",
    info_auto: "Automatic balancing: starts a balancing when the planned window opens and stops it again. When a pack with a higher voltage than the others has waited 10 minutes to join, it also starts the rejoin assist, without asking. Only once the system has discharged for 15 minutes, and not when a charge comes within 3 hours that the other packs last until.",
    info_taper: "Charge taper near full: when one pack is ahead of the others near full, the inverter's charge rate is lowered step by step. The old value is written back afterwards.",
    info_rejoin: "Rejoin assist: makes the pack with the highest voltage the main pack. The controller is paused, every contactor opens, and once no current flows the controller closes the highest pack first. The others follow by pre-join. The battery is fully disconnected for at least 10 seconds.",
    info_rejoin_when: "It needs a pack that waits to join, and the system discharging with at least 300 W. This page asks first; the button in Home Assistant starts at once.",
    info_abort: "Abort all: stops a balancing and the rejoin assist and lets every pack in again.",
    info_diff: "The difference is the stored energy minus the controller's figure, only for the packs that are in: the controller does not see the others. A little is normal, as the SoC is rounded.", anchor_empty: "inverter's minimum", inv_power: "Inverter {0} kW · packs {1} kW", above_min: "above the inverter's minimum ({0} %)", counted_kwh: "Counted {0} kWh", usable_over: "{0} kWh above the minimum",
    st_online: "Online", st_balancing: "Balancing", st_offline: "Offline", st_fault: "Fault", st_paused: "Paused", fl_auto: "Auto", fl_excluded: "No auto balancing", fl_next: "Balance at next charge",
    st_waiting_to_reconnect: "Waiting to reconnect",
    need_ok: "OK", need_watch: "Watch", need_needed: "Needed",
    start_bal: "Start balancing", stop_bal: "Stop balancing", rejoin: "Rejoin assist", abort: "Abort all",
    auto: "Automatic balancing", auto_hint: "Off: the pilot only recommends and logs what it would do.",
    plan: "Plan", no_plan: "No pack needs balancing.", window: "Window", no_window: "No suitable window in the forecast.",
    provisional: "Provisional: past Predbat's forecast of the stored energy. The battery's state is estimated from the same clock time in the forecast (≈). It is checked for real once the forecast reaches it.",
    mean_price: "Mean price", deadline: "Deadline", price_src: "Prices: {0}",
    would_start: "The window is open – would start now (auto is off).", blocked: "Blocked: {0}",
    session: "Balancing in progress", no_session: "No pack is balancing.", started: "Started", planned_end: "Planned end",
    by: "Started by", rejoin_state: "Rejoin", phase: "Phase", direction: "Direction", isolated: "Isolated",
    rj_wait: "The assist waits", rj_wait_discharge: "until the system has discharged for 15 minutes", rj_wait_charge: "a charge is expected from", rj_wait_lasts: "the others last until then",
    waiting: "Waiting", result: "Last result", price: "Price (øre/kWh)", soc_fc: "Predbat SoC forecast (kWh)",
    threshold: "Expensive above", expensive_slots: "Expensive half hours", drop: "Drop in the window", others: "Other packs at start",
    ends_before: "Ends before discharge", yes: "yes", no: "no", history: "History",
    rate: "mV/h", done_early: "Done early", d_start: "Delta start", d_end: "Delta end", rec_hours: "Recommended time", rec_hint: "{0} mV/h (median of {1})", rate_min: "at least – the pack may have been done early", 
    start: "Start", end: "End", hours: "Hours", before: "Delta before", after: "Delta after",
    cell_v: "Cell voltage (V)", delta_mv: "Cell delta (mV)", soc_pct: "SoC (%)", sleep: "Asleep (balancing)",
    zoom_reset: "Reset zoom", zoom_hint: "Zoom: Ctrl + wheel over a chart, drag to move, double-click to reset. On a phone: pinch, and drag with one finger.",
    all_packs: "All", cmax_v: "Highest cell (V)", all_hint: "Click a name to hide or show it. The controller's SoC (dashed) is what the inverter sees. A pack's line breaks while it sleeps (balancing).",
    cmax: "Highest cell", cmin: "Lowest cell", delta: "Delta", at_full: "Delta at full (daily value)",
    no_data: "No data yet.", frozen: "The pack is asleep – its values are frozen and not shown.",
    save: "Save", saved: "Saved", emulators: "Emulators", name: "Name", role: "Role", controller: "Controller",
    topic: "MQTT topic", btype: "Battery type", no_cmd: "cannot be told to balance", status: "Status", r_pack: "Pack", r_controller: "Controller", r_ignore: "Ignore",
    g_need: "Balancing need", g_window: "Balancing window", g_rejoin: "Rejoin", g_energy: "Energy counting", g_sources: "Home Assistant sources",
    time: "Time", level: "Level", message: "Message", pack: "Pack", queue: "Command queue", disconnected: "No connection to the add-on",
    mqtt_down: "MQTT disconnected", live: "Live", confirm_start: "Start balancing {0} for {1} hours?",
    confirm_abort: "Stop balancing/rejoin and let every pack in again (RESUME)?", confirm_rejoin: "Make the pack with the highest voltage the main pack? The controller gets Pause charge/discharge, after 5 s Open Contactors (STOP, every contactor opens), and once no current flows, Resume charge/discharge: the controller closes the highest pack first, the others come in by pre-join.",
    controller_info: "Controller", forecast_err: "Forecast: {0}", range: "Range", h6: "6 h", h12: "12 h", h24: "24 h", h48: "48 h",
    sec: "s", ago: "{0} ago", never: "never", dir_charge: "charging", dir_discharge: "discharging",
  },
};
let lang = localStorage.getItem("beic.lang") || ((navigator.language || "").startsWith("da") ? "da" : "en");
const t = (key, ...args) => {
  let s = (T[lang] && T[lang][key]) ?? T.en[key] ?? key;
  args.forEach((a, i) => { s = s.replace(`{${i}}`, a); });
  return s;
};

const SETTING_GROUPS = [
  ["g_need", [
    ["watch_mv", "mV", { da: "Hold øje fra", en: "Watch from" }],
    ["needed_mv", "mV", { da: "Nødvendig fra", en: "Needed from" }],
    ["measure_soc", "%", { da: "Mål delta over SoC", en: "Measure delta above SoC" }],
    ["measure_current_a", "A", { da: "Mål under strøm", en: "Measure below current" }],
    ["measure_minutes", "min", { da: "Median over", en: "Median over" }],
    ["max_days_between", { da: "dage", en: "days" }, { da: "Nødvendig efter", en: "Needed after" }],
  ]],
  ["g_window", [
    ["balancing_hours", { da: "t", en: "h" }, { da: "Balanceringstid", en: "Balancing time" }],
    ["start_soc", "%", { da: "Pakken skal være mindst", en: "The pack must be at least" }],
    ["price_margin", "", { da: "Dyr over median × (1 + margin)", en: "Expensive above median × (1 + margin)" }],
    ["energy_margin", "", { da: "Energimargin for de andre pakker", en: "Energy margin for the other packs" }],
    ["plan_days", { da: "dage", en: "days" }, { da: "Søg billigste vindue frem", en: "Search the cheapest window ahead" }],
    ["defer_margin", { da: "øre/kWh", en: "øre/kWh" }, { da: "Vent kun hvis senere vindue er billigere med", en: "Wait only if a later window is cheaper by" }],
    ["needed_within_days", { da: "dage", en: "days" }, { da: "Nødvendig: balancér senest efter", en: "Needed: balance within" }],
    ["watch_within_days", { da: "dage", en: "days" }, { da: "Hold øje: balancér senest efter", en: "Watch: balance within" }],
  ]],
  ["g_energy", [
    ["inverter_max_soc", "%", { da: "Inverterens maksimum SoC (fuld)", en: "Inverter maximum SoC (full)" }],
    ["inverter_min_soc", "%", { da: "Inverterens minimum SoC (0 kWh)", en: "Inverter minimum SoC (0 kWh)" }],
    ["controller_min_soc", "%", { da: "Controllerens SoC-minimum (skalering)", en: "Controller SoC minimum (scaling)" }],
  ]],
  ["g_taper", [
    ["taper_cell_v", "V", { da: "Højeste celle i pakken foran mindst", en: "Highest cell of the leading pack at least" }],
    ["taper_lead_pct", "%", { da: "Starter når en pakke er foran den laveste med mindst", en: "Starts when a pack is ahead of the lowest by at least" }],
    ["taper_step_w", "W", { da: "Ned pr. minut, mens cellen er ved grænsen", en: "Down a minute while the cell is at the limit" }],
    ["taper_min_w_pack", "W", { da: "Aldrig under pr. pakke", en: "Never below per pack" }],
    ["charge_rate_entity", "", { da: "Inverterens ladeeffekt (entity)", en: "Inverter charge rate (entity)" }],
  ]],
  ["g_sources", [
    ["price_service", "", { da: "Pris-service (7 dage)", en: "Price service (7 days)" }],
    ["price_entry_id", "", { da: "Open Spot Forecast entry-id (kun ved flere regioner)", en: "Open Spot Forecast entry id (only with several regions)" }],
    ["predbat_rates_entity", "", { da: "Predbat priser (reserve)", en: "Predbat rates (fallback)" }],
    ["predbat_soc_entity", "", { da: "Predbat SoC-prognose", en: "Predbat SoC forecast" }],
    ["compare_entity", "", { da: "Sammenlign med (valgfri)", en: "Compare with (optional)" }],
    ["inverter_power_entity", "", { da: "Inverterens batterieffekt (valgfri)", en: "Inverter battery power (optional)" }],
    ["inverter_power_factor", "", { da: "Faktor til BE-fortegn, −1 for Kostal", en: "Factor to BE's sign, −1 for Kostal" }],
  ]],
];

// ---------- helpers ------------------------------------------------------------------------------------------
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toLocaleString(lang === "da" ? "da-DK" : "en-GB", { minimumFractionDigits: d, maximumFractionDigits: d }));
// A difference, with its sign: rounded first, so that it never says "+0,0" or "-0,0"
const signed = (v, d = 1) => {
  if (v === null || v === undefined) return num(v, d);
  const r = Number(v.toFixed(d)) || 0;
  return (r > 0 ? "+" : "") + num(r, d);
};
const fmtTime = (ts, withDate = true) => {
  if (!ts) return "–";
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  const opts = withDate ? { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" };
  return d.toLocaleString(lang === "da" ? "da-DK" : "en-GB", opts);
};
// With the weekday: a plan can be days ahead
const fmtDay = (ts) => {
  if (!ts) return "–";
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  return d.toLocaleString(lang === "da" ? "da-DK" : "en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};
const ago = (ts) => {
  if (!ts) return t("never");
  const s = Date.now() / 1000 - ts;
  if (s < 3600) return t("ago", `${Math.max(1, Math.round(s / 60))} min`);
  if (s < 172800) return t("ago", `${Math.round(s / 3600)} ${lang === "da" ? "t" : "h"}`);
  return t("ago", `${Math.round(s / 86400)} ${lang === "da" ? "dage" : "days"}`);
};
const STATUS_TONE = { online: "good", balancing: "warning", waiting_to_reconnect: "serious", paused: "serious", fault: "critical", offline: "critical" };
const NEED_TONE = { ok: "good", watch: "warning", needed: "serious" };
const badge = (tone, text) => `<span class="badge ${tone}">${esc(text)}</span>`;

function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, 4000);
}

async function post(path, body) {
  try {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      toast(data.error || (data.errors || []).join(", ") || `HTTP ${res.status}`);
      return null;
    }
    return data;
  } catch (e) {
    toast(t("disconnected"));
    return null;
  }
}

// ---------- state & connection -------------------------------------------------------------------------------
let S = null;
let tab = location.hash.slice(1) || "overview";
let cellsPack = null;
let cellsHours = 24;
const historyCache = {};
let ws = null;
let wsOk = false;

function connect() {
  const url = new URL("api/ws", location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(url);
  ws.onopen = () => { wsOk = true; renderConn(); };
  ws.onmessage = (ev) => { S = JSON.parse(ev.data); renderConn(); render(false); };
  ws.onclose = () => { wsOk = false; renderConn(); setTimeout(connect, 3000); };
  ws.onerror = () => ws.close();
}

async function poll() {
  if (wsOk) return;
  try {
    const res = await fetch("api/state");
    if (res.ok) { S = await res.json(); render(false); }
  } catch (e) { /* the socket retry shows the state */ }
}

function renderConn() {
  const el = $("#conn");
  const ok = wsOk && S && S.mqtt_connected;
  const text = !wsOk ? t("disconnected") : S && !S.mqtt_connected ? t("mqtt_down") : t("live");
  el.innerHTML = `${badge(ok ? "good" : "critical", text)} <span>v${esc(S ? S.version : "")}</span>
    <button class="btn" id="langbtn" title="Language">${lang === "da" ? "EN" : "DA"}</button>`;
  $("#langbtn").onclick = () => { lang = lang === "da" ? "en" : "da"; localStorage.setItem("beic.lang", lang); document.documentElement.lang = lang; renderTabs(); renderConn(); render(true); };
}

const TABS = ["overview", "cells", "monitor", "balancing", "settings", "log"];
function renderTabs() {
  $("#tabs").innerHTML = TABS.map((k) => `<button role="tab" data-tab="${k}" aria-selected="${k === tab}">${t(k)}</button>`).join("");
  $("#tabs").querySelectorAll("button").forEach((b) => { b.onclick = () => { tab = b.dataset.tab; location.hash = tab; renderTabs(); render(true); }; });
}

// Forms must not be redrawn under the user's fingers; the other pages redraw on every push.
function render(force) {
  if (!S) return;
  if (tab === "settings" && !force && $("#view").dataset.tab === "settings") return;
  if (!force && document.querySelector(".info-i:hover, .info-i:focus-visible")) return;  // being read: the next push redraws
  // A drag or pinch is under way: not redrawn under the fingers, but once it ends
  if (!force && gestureActive()) { renderPending = true; return; }
  if (force) { gestures.clear(); renderPending = false; }
  const view = $("#view");
  view.dataset.tab = tab;
  const pages = { overview: pageOverview, cells: pageCells, monitor: pageMonitor, balancing: pageBalancing, settings: pageSettings, log: pageLog };
  (pages[tab] || pageOverview)(view, force);
}

// ---------- overview -----------------------------------------------------------------------------------------
// The "i" in a card's title: its box is shown while the mouse is over it (CSS), or with the keyboard on it.
// Texts written as "Name: explanation" get the name in bold.
function infoIcon(id, keys) {
  const rows = keys.map((k) => {
    const [, head, text] = /^([^:.]+: )?(.*)$/.exec(t(k));
    return `<span>${head ? `<b>${esc(head)}</b>` : ""}${esc(text)}</span>`;
  });
  return `<span class="info-i" tabindex="0" role="img" aria-label="${esc(t("info_label"))}" aria-describedby="${id}">i<span class="pop" role="tooltip" id="${id}">${rows.join("")}</span></span>`;
}

function pageOverview(view) {
  const sys = S.system;
  const cmp = S.compare && S.compare.state !== undefined ? `<div class="sub">${esc(t("compare", `${S.compare.state} ${S.compare.unit || ""}`))}</div>` : "";
  view.innerHTML = `
    <div class="row">
      <div class="card"><h2>${t("stored")}${infoIcon("stored-info", ["info_stored", "info_ctrl", "info_diff", "info_counted"])}</h2><div class="hero">${num(sys.stored_bms_usable_kwh, 1)}<small>kWh</small></div>
        <div class="sub">${esc(t("above_min", num(sys.inverter_min_soc, 0)))}</div>
        ${sys.controller_usable_kwh != null ? `<div class="sub">${esc(t("ctrl_cmp", num(sys.controller_usable_kwh, 1), signed(sys.stored_bms_controller_diff_kwh, 1)))}</div>` : ""}
        <div class="sub">${esc(t("counted_kwh", num(sys.stored_usable_kwh, 1)))}</div>${cmp}
        ${sys.inverter_power_w != null ? `<div class="sub">${esc(t("inv_power", num(sys.inverter_power_w / 1000, 2), num(sys.packs_power_w / 1000, 2)))}</div>` : ""}</div>
      <div class="card"><h2>${t("online_cap")}</h2><div class="hero">${num(sys.capacity_online_kwh, 1)}<small>kWh</small></div>
        <div class="sub">${t("of_total", num(sys.capacity_total_kwh, 1))} · ${esc(t("usable_over", num(sys.usable_online_kwh, 1)))}</div></div>
      <div class="card"><h2>${t("missing")}</h2><div class="hero">${num(sys.capacity_missing_kwh, 1)}<small>kWh</small></div>
        <div class="sub">${t("packs_out")}: ${sys.packs_out.length ? esc(sys.packs_out.join(", ")) : t("none")}</div>${(sys.packs_held || []).length ? `<div class="sub">${t("packs_held")}: ${esc(sys.packs_held.join(", "))}</div>` : ""}</div>
      ${controllerCard(sys.controller)}
    </div>
    <div class="packs">${S.packs.map(packCard).join("") || `<div class="card empty">${t("no_data")}</div>`}</div>`;
  bindActions(view);
}

function controllerCard(c) {
  if (!c) return "";
  return `<div class="card"><h2>${t("controller_info")} · ${esc(c.name)}</h2>
    <div class="hero">${num(c.power != null ? c.power / 1000 : null, 2)}<small>kW</small></div>
    <div class="sub">${num(c.voltage, 1)} V · ${num(c.current, 1)} A · ${esc(c.bms_status || "–")} · ${esc(c.pause_status || "–")}</div></div>`;
}

// Shown under the status only when a pack differs from normal service.
function packFlags(p) {
  const auto = S.settings && S.settings.auto_balancing;
  let out = "";
  if (p.auto_allowed === false) out += badge("", t("fl_excluded"));
  else if (auto) out += badge("good", t("fl_auto"));
  if (p.balance_next) out += badge("info", t("fl_next"));
  return out;
}

function packCard(p) {
  const src = { full: t("src_full"), counted: t("src_counted"), learned: t("learned"), bms: t("bms"), soh: t("soh"), nominal: t("nominal") }[p.capacity_source] || p.capacity_source;
  const when = p.capacity_measured_at ? ` ${fmtTime(p.capacity_measured_at)}` : "";
  const socW = Math.max(0, Math.min(100, p.soc || 0));
  return `<div class="card">
    <div class="packhead"><div><h3>${esc(p.name)}</h3><span class="sub">${esc(p.profile_name || "")}</span></div><div class="badges">${badge(STATUS_TONE[p.status] || "", t("st_" + p.status))}${packFlags(p)}</div></div>
    <div class="hero">${num(p.soc, 1)}<small>%</small></div>
    <div class="bar" role="img" aria-label="SoC ${num(p.soc, 0)} %"><span style="width:${socW}%"></span></div>
    ${p.sleeping ? `<p class="sub">${t("frozen")}</p>` : ""}
    <dl class="kv">
      <dt>${t("energy")}</dt><dd>${num(p.stored_usable_kwh, 2)} kWh${p.remaining_usable_kwh != null ? `<br><span class="sub">${esc(t("bms_cmp", num(p.remaining_usable_kwh, 2), signed(p.remaining_diff_kwh, 2)))}</span>` : ""}${p.energy_usable_kwh != null ? `<br><span class="sub">${esc(t("counted_kwh", num(p.energy_usable_kwh, 2)))}${p.energy_anchor ? ` (${esc(t("anchor_" + p.energy_anchor))})` : ""}</span>` : ""}</dd>
      <dt>${t("capacity")}</dt><dd>${num(p.capacity_kwh, 2)} kWh <span class="sub">(${esc(src)}${esc(when)}; ${esc(t("usable_over", num(p.usable_kwh, 2)))})</span></dd>
      <dt>${t("delta_now")}</dt><dd>${p.delta_mv != null ? num(p.delta_mv, 0) + " mV" : "–"}</dd>
      <dt>${t("delta_full")}</dt><dd>${p.delta_at_full_mv != null ? num(p.delta_at_full_mv, 0) + " mV" : "–"}</dd>
      <dt>${t("need")}</dt><dd>${badge(NEED_TONE[p.need] || "", t("need_" + p.need))}</dd>
      <dt>${t("voltage")}</dt><dd>${num(p.voltage, 1)} V</dd>
      <dt>${t("power")}</dt><dd>${num(p.power != null ? p.power / 1000 : null, 2)} kW</dd>
      <dt>${t("gap")}</dt><dd>${p.voltage_gap != null ? num(p.voltage_gap, 2) + " V" : "–"}</dd>
      <dt>${t("last_bal")}</dt><dd>${ago(p.last_balanced)}</dd>
    </dl>
    <div class="sub" style="margin-top:6px">${esc(p.need_reason || "")}</div>
  </div>`;
}

// ---------- zoom ---------------------------------------------------------------------------------------------
// Charts with the same cfg.zoom key zoom together: Ctrl + wheel (or a trackpad pinch) around the pointer, drag to
// move, double-click or the button to reset; on a phone, pinch and drag with one finger (vertical swipes still
// scroll the page). The zoom is a time span kept per key while the page updates; the y axis fits what is shown.
const ZOOM = {};
const MIN_ZOOM_S = 1800;
const zoomDirty = new Set();  // keys whose charts are redrawn at the next frame
let zoomFrame = null;
const gestures = new Set();  // charts with a pointer down: the page waits with its live redraw
let renderPending = false;  // a live redraw skipped during a gesture, made when it ends

// The span a chart shows: the zoom of its key, kept inside its own full range
function zoomView(key, base) {
  const z = key && ZOOM[key];
  if (!z) return { x0: base.x0, x1: base.x1 };
  const span = Math.min(z.x1 - z.x0, base.x1 - base.x0);
  const x0 = Math.max(base.x0, Math.min(z.x0, base.x1 - span));
  return { x0, x1: x0 + span };
}

function setZoom(key, base, a, b) {
  const full = base.x1 - base.x0;
  const span = Math.max(MIN_ZOOM_S, Math.min(b - a, full));
  if (span >= full - 1) delete ZOOM[key];
  else {
    const start = Math.max(base.x0, Math.min(a, base.x1 - span));
    ZOOM[key] = { x0: start, x1: start + span };
  }
  zoomDirty.add(key);
  if (zoomFrame) return;
  zoomFrame = requestAnimationFrame(() => {  // one redraw a frame, however fast the wheel or the fingers
    zoomFrame = null;
    const keys = [...zoomDirty];
    zoomDirty.clear();
    keys.forEach((k) => document.querySelectorAll(`.chart[data-zoom="${k}"]`).forEach((c) => { if (c.__cfg) lineChart(c, c.__cfg); }));
  });
}

// A gesture holds the live redraw back only while its chart is still on the page
function gestureActive() {
  for (const el of gestures) if (!el.isConnected) gestures.delete(el);
  return gestures.size > 0;
}

function hideTip(el) {
  const tip = $("#tip");
  if (tip) tip.hidden = true;
  const cross = el.querySelector(".cross");
  if (cross) cross.setAttribute("visibility", "hidden");
}

function bindZoom(el) {
  if (el.__zoomBound) return;
  el.__zoomBound = true;
  const down = new Map();  // pointer id -> clientX
  let g = null;  // the gesture: the span and the pointers when it (re)started
  const key = () => el.dataset.zoom;
  const plot = () => {
    const v = el.__view, r = el.getBoundingClientRect(), k = r.width / v.W;
    return { left: r.left + v.m.l * k, width: v.iw * k };
  };
  const begin = () => {
    if (!down.size) { g = null; return; }
    const v = zoomView(key(), el.__base), xs = [...down.values()], p = plot();
    const cx = xs.reduce((s, x) => s + x, 0) / xs.length;
    g = { x0: v.x0, x1: v.x1, n: xs.length, cx, dist: xs.length > 1 ? Math.abs(xs[0] - xs[1]) : 0, ...p,
      anchor: v.x0 + ((cx - p.left) / p.width) * (v.x1 - v.x0) };
  };
  el.addEventListener("wheel", (ev) => {
    if (!ev.ctrlKey || !el.__view) return;
    ev.preventDefault();  // not the browser's page zoom
    // In step with how far it turns: a wheel notch is about 20 %, a trackpad pinch (many small events) is smooth
    const dy = ev.deltaY * (ev.deltaMode === 1 ? 33 : ev.deltaMode === 2 ? 400 : 1);
    if (!dy) return;
    const f = Math.exp(Math.max(-0.5, Math.min(0.5, dy * 0.002)));
    const v = zoomView(key(), el.__base), p = plot();
    const at = v.x0 + ((ev.clientX - p.left) / p.width) * (v.x1 - v.x0);
    setZoom(key(), el.__base, at - (at - v.x0) * f, at + (v.x1 - at) * f);
  }, { passive: false });
  el.addEventListener("pointerdown", (ev) => {
    if (!el.__view || ev.target.closest(".zoomreset") || (ev.pointerType === "mouse" && ev.button !== 0)) return;
    gestures.add(el);
    hideTip(el);
    down.set(ev.pointerId, ev.clientX);
    el.setPointerCapture(ev.pointerId);
    begin();
  });
  el.addEventListener("pointermove", (ev) => {
    if (!down.has(ev.pointerId)) return;
    down.set(ev.pointerId, ev.clientX);
    const xs = [...down.values()];
    if (!g || xs.length !== g.n) { begin(); return; }
    const span = g.x1 - g.x0;
    if (xs.length >= 2) {  // pinch: the time under the fingers' middle stays under it
      const dist = Math.abs(xs[0] - xs[1]);
      if (dist < 10 || g.dist < 10) return;
      const ns = span * (g.dist / dist), mid = (xs[0] + xs[1]) / 2;
      const a = g.anchor - ((mid - g.left) / g.width) * ns;
      setZoom(key(), el.__base, a, a + ns);
    } else {  // drag: move the shown span
      const a = g.x0 - ((xs[0] - g.cx) / g.width) * span;
      setZoom(key(), el.__base, a, a + span);
    }
  });
  const up = (ev) => {
    if (!down.delete(ev.pointerId)) return;
    if (!down.size) {
      gestures.delete(el);
      if (renderPending && !gestureActive()) { renderPending = false; render(false); }
    }
    begin();
  };
  el.addEventListener("pointerup", up);
  el.addEventListener("pointercancel", up);  // a vertical swipe: the page scrolls instead
  el.addEventListener("lostpointercapture", up);
  el.addEventListener("dblclick", () => { if (el.__base) setZoom(key(), el.__base, el.__base.x0, el.__base.x1); });
}

// ---------- charts -------------------------------------------------------------------------------------------
// One y axis per chart. series: [{name, color, points:[[t,v]], step?, dash?}], bands: [{from,to,fill,label}],
// markers: [{t,v,label}], hlines: [{v,label}], zoom: a key shared by the charts that zoom together
let clipId = 0;
function lineChart(el, cfg) {
  const W = Math.max(320, el.clientWidth || 800);
  const H = cfg.height || 200;
  const m = { l: 48, r: 16, t: 10, b: 24 };
  const iw = W - m.l - m.r;
  const ih = H - m.t - m.b;
  const every = [];
  cfg.series.forEach((s) => s.points.forEach((p) => { if (p[1] != null) every.push(p); }));
  (cfg.markers || []).forEach((p) => every.push([p.t, p.v]));
  if (!every.length || cfg.x0 == null) {
    el.innerHTML = `<div class="empty">${t("no_data")}</div>`;
    return;
  }
  const zoomed = !!(cfg.zoom && ZOOM[cfg.zoom]);
  const { x0, x1 } = zoomView(cfg.zoom, { x0: cfg.x0, x1: cfg.x1 });
  if (cfg.zoom) {
    el.dataset.zoom = cfg.zoom;
    el.__cfg = cfg;
    el.__base = { x0: cfg.x0, x1: cfg.x1 };
    el.__view = { x0, x1, W, m, iw };
    el.classList.toggle("zoomed", zoomed);
    bindZoom(el);
  }
  // The y axis fits what is shown (a jump stands out once zoomed in), with each line's points just outside the
  // edges too: the line runs to them, and a held step value comes from before. All of it when nothing is in view.
  const seen = [];
  cfg.series.forEach((s) => {
    let before = null, after = null;
    for (const p of s.points) {
      if (p[1] == null) continue;
      if (p[0] < x0) before = p;
      else if (p[0] <= x1) seen.push(p);
      else { after = p; break; }
    }
    if (before) seen.push(before);
    if (after) seen.push(after);
  });
  (cfg.markers || []).forEach((p) => { if (p.t >= x0 && p.t <= x1) seen.push([p.t, p.v]); });
  const all = seen.length ? seen : every;
  let y0 = cfg.yMin ?? Math.min(...all.map((p) => p[1]), ...(cfg.hlines || []).map((h) => h.v));
  let y1 = cfg.yMax ?? Math.max(...all.map((p) => p[1]), ...(cfg.hlines || []).map((h) => h.v));
  if (y1 - y0 < (cfg.minSpan || 1e-6)) { const c = (y0 + y1) / 2; y0 = c - (cfg.minSpan || 1) / 2; y1 = c + (cfg.minSpan || 1) / 2; }
  const pad = (y1 - y0) * 0.08;
  if (cfg.yMin == null) y0 -= pad;
  if (cfg.yMax == null) y1 += pad;
  const X = (v) => m.l + ((v - x0) / (x1 - x0)) * iw;
  const Y = (v) => m.t + ih - ((v - y0) / (y1 - y0)) * ih;
  const ticks = niceTicks(y0, y1, 4);
  const xt = timeTicks(x0, x1, Math.max(2, Math.floor(iw / 110)));
  // Lines run on past the edges (so they reach them when zoomed in) and are clipped to the plot
  const clip = `clip${++clipId}`;
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(cfg.label || "")}">`;
  svg += `<defs><clipPath id="${clip}"><rect x="${m.l}" y="${m.t - 2}" width="${iw}" height="${ih + 4}"/></clipPath></defs>`;
  (cfg.bands || []).forEach((b) => {
    const a = Math.max(x0, b.from), z = Math.min(x1, b.to);
    if (z > a) svg += `<rect x="${X(a)}" y="${m.t}" width="${Math.max(1, X(z) - X(a))}" height="${ih}" fill="${b.fill}"><title>${esc(b.label || "")}</title></rect>`;
  });
  svg += `<g class="grid">${ticks.map((v) => `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/>`).join("")}</g>`;
  svg += `<g class="axis">${ticks.map((v) => `<text x="${m.l - 6}" y="${Y(v) + 4}" text-anchor="end">${num(v, cfg.yDec ?? 0)}</text>`).join("")}`;
  svg += xt.map((v) => `<text x="${X(v)}" y="${H - 6}" text-anchor="middle">${fmtTime(v, x1 - x0 > 86400 * 1.2)}</text>`).join("") + "</g>";
  (cfg.hlines || []).forEach((h) => {
    svg += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(h.v)}" y2="${Y(h.v)}" stroke="var(--text-secondary)" stroke-dasharray="4 4" stroke-width="1"/>`;
    svg += `<text x="${m.l + 4}" y="${Y(h.v) - 4}" fill="var(--text-secondary)" font-size="11">${esc(h.label)}</text>`;
  });
  const ends = [];  // end labels, placed after the lines so close ones can be pushed apart
  cfg.series.forEach((s) => {
    let d = "", pen = false, prev = null;
    s.points.forEach((p) => {
      if (p[1] == null || p[0] < x0 - 3600 || p[0] > x1 + 3600) { pen = false; prev = null; return; }
      if (prev && p[0] - prev[0] > (cfg.gap || 300)) pen = false;
      if (s.step && pen) d += `L${X(p[0]).toFixed(1)},${Y(prev[1]).toFixed(1)}`;
      d += `${pen ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`;
      pen = true; prev = p;
    });
    if (s.step && prev && cfg.stepEnd) d += `L${X(Math.min(x1, prev[0] + cfg.stepEnd)).toFixed(1)},${Y(prev[1]).toFixed(1)}`;
    svg += `<path class="line" d="${d}" stroke="${s.color}" clip-path="url(#${clip})"${s.dash ? ` stroke-dasharray="5 4"` : ""}/>`;
    if (cfg.endLabels) {
      const last = [...s.points].reverse().find((p) => p[1] != null && p[0] <= x1 && p[0] >= x0);
      if (last) ends.push({ x: Math.min(X(last[0]) + 4, W - m.r), y: Y(last[1]) - 6, name: s.name });
    }
  });
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 13);
  ends.forEach((e) => { svg += `<text x="${e.x}" y="${e.y}" font-size="11" fill="var(--text-secondary)" text-anchor="end">${esc(e.name)}</text>`; });
  (cfg.markers || []).forEach((p) => {
    if (p.t < x0 || p.t > x1) return;
    svg += `<circle cx="${X(p.t)}" cy="${Y(p.v)}" r="5" fill="${cfg.markerColor || "var(--text-primary)"}" stroke="var(--surface-1)" stroke-width="2"><title>${esc(p.label)}</title></circle>`;
  });
  svg += `<line class="cross" x1="0" x2="0" y1="${m.t}" y2="${m.t + ih}" visibility="hidden"/>`;
  svg += `<rect x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" fill="transparent" class="hit"/>`;
  svg += "</svg>";
  el.innerHTML = svg + (zoomed ? `<button type="button" class="zoomreset">${t("zoom_reset")}</button>` : "");
  if (zoomed) el.querySelector(".zoomreset").onclick = () => setZoom(cfg.zoom, el.__base, cfg.x0, cfg.x1);

  // crosshair + tooltip
  const svgEl = el.querySelector("svg");
  const cross = svgEl.querySelector(".cross");
  const tip = $("#tip");
  const hit = svgEl.querySelector(".hit");
  hit.addEventListener("mousemove", (ev) => {
    const r = svgEl.getBoundingClientRect();
    const px = ((ev.clientX - r.left) / r.width) * W;
    const tx = x0 + ((px - m.l) / iw) * (x1 - x0);
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    let rows = "";
    cfg.series.forEach((s) => {
      const p = nearest(s.points, tx, s.step);
      rows += `<div><span><i style="background:${s.color}"></i>${esc(s.name)}</span><span>${p && p[1] != null ? num(p[1], cfg.tipDec ?? cfg.yDec ?? 0) + (cfg.unit ? " " + cfg.unit : "") : "–"}</span></div>`;
    });
    const band = (cfg.bands || []).find((b) => tx >= b.from && tx <= b.to && b.label);
    tip.innerHTML = `<b>${fmtTime(tx)}</b>${rows}${band ? `<div class="sub">${esc(band.label)}</div>` : ""}`;
    tip.hidden = false;
    const tw = tip.offsetWidth;
    tip.style.left = `${ev.clientX + 14 + tw > innerWidth ? ev.clientX - tw - 14 : ev.clientX + 14}px`;
    tip.style.top = `${ev.clientY + 12}px`;
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
}

function nearest(points, tx, step) {
  let best = null;
  for (const p of points) {
    if (step) { if (p[0] <= tx) best = p; else break; }
    else if (!best || Math.abs(p[0] - tx) < Math.abs(best[0] - tx)) best = p;
  }
  if (!step && best && Math.abs(best[0] - tx) > 900) return null;
  return best;
}

function niceTicks(a, b, n) {
  const span = b - a;
  const raw = span / n;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((s) => span / s <= n + 1) || mag * 10;
  const out = [];
  for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

function timeTicks(a, b, n) {
  const steps = [900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];
  const step = steps.find((s) => (b - a) / s <= n) || 86400;
  const tz = new Date().getTimezoneOffset() * 60;
  const out = [];
  for (let v = Math.ceil((a - tz) / step) * step + tz; v <= b; v += step) out.push(v);
  return out;
}

function legend(items) {
  return `<div class="legend">${items.map((i) => `<span><i class="${i.box ? "box" : ""}" style="background:${i.color}"></i>${esc(i.name)}</span>`).join("")}</div>`;
}

// A legend whose names show or hide their lines (the combined cells view)
function toggleLegend(items, hidden) {
  return `<div class="legend toggles">${items.map((i) => `<button type="button" data-series="${esc(i.key)}" aria-pressed="${hidden.has(i.key) ? "false" : "true"}"><i class="${i.dash ? "dash" : ""}" style="background:${i.color}"></i>${esc(i.name)}</button>`).join("")}</div>`;
}

function sleepBands(rows) {
  const bands = [];
  let start = null;
  rows.forEach((r, i) => {
    if (r[5] && start === null) start = r[0];
    if ((!r[5] || i === rows.length - 1) && start !== null) { bands.push({ from: start, to: r[0], fill: "var(--band-sleep)", label: t("sleep") }); start = null; }
  });
  return bands;
}

// ---------- cells --------------------------------------------------------------------------------------------
const ALL = "__all__";
const PACK_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)"];
let cellsHidden = new Set(JSON.parse(localStorage.getItem("beic.cells_hidden") || "[]"));

function packButtons() {
  return `<div class="actions" style="margin:0">
    <button class="btn ${cellsPack === ALL ? "primary" : ""}" data-pack="${ALL}">${t("all_packs")}</button>
    ${S.packs.map((x) => `<button class="btn ${x.topic === cellsPack ? "primary" : ""}" data-pack="${esc(x.topic)}">${esc(x.name)}</button>`).join("")}</div>`;
}

function rangeSelect() {
  return `<label class="sub">${t("range")}
    <select id="range">${[6, 12, 24, 48].map((h) => `<option value="${h}" ${h === cellsHours ? "selected" : ""}>${t("h" + h)}</option>`).join("")}</select></label>`;
}

const historyLoading = {};  // topic -> the fetch in flight, so state updates meanwhile do not start more
function loadHistory(topic, force) {
  const cached = historyCache[topic];
  if (!force && cached && Date.now() - cached.at <= 60000) return Promise.resolve();
  if (historyLoading[topic]) return historyLoading[topic];
  historyLoading[topic] = (async () => {
    try {
      const res = await fetch(`api/history?pack=${encodeURIComponent(topic)}`);
      historyCache[topic] = { at: Date.now(), rows: (await res.json()).rows || [] };
    } catch (e) { historyCache[topic] = { at: Date.now(), rows: [] }; }
    delete historyLoading[topic];
  })();
  return historyLoading[topic];
}

// Every pack in one chart per figure, to see which one jumps. A pack's colour follows its place in the pack list,
// so hiding one never repaints the others. The controller's SoC (what the inverter sees) is the dashed line.
async function pageCellsAll(view, force) {
  const ctrls = (S.emulators || []).filter((e) => e.role === "controller");
  const topics = [...S.packs.map((p) => p.topic), ...ctrls.map((c) => c.topic)];
  const stale = topics.some((tp) => !historyCache[tp] || Date.now() - historyCache[tp].at > 60000);
  if (force || stale) {
    if (!view.querySelector(".cellcharts")) view.innerHTML = `<div class="card empty">…</div>`;
    await Promise.all(topics.map((tp) => loadHistory(tp, force)));
    if (tab !== "cells" || cellsPack !== ALL) return;
  }
  const x1 = S.now, x0 = x1 - cellsHours * 3600;
  const packs = S.packs.map((p, i) => ({ key: p.topic, name: p.name, color: PACK_COLORS[i % PACK_COLORS.length],
    rows: (historyCache[p.topic] || { rows: [] }).rows.filter((r) => r[0] >= x0) }));
  const ctrlItems = ctrls.map((c) => ({ key: c.topic, name: `${c.name || c.topic} (${t("controller")})`, color: "var(--text-secondary)", dash: true,
    rows: (historyCache[c.topic] || { rows: [] }).rows.filter((r) => r[0] >= x0) }));
  const shown = packs.filter((p) => !cellsHidden.has(p.key));
  const ctrlShown = ctrlItems.filter((c) => !cellsHidden.has(c.key));
  const scrollY = window.scrollY;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.series : null;
  view.innerHTML = `
    <div class="card">
      <div class="packhead">${packButtons()}${rangeSelect()}</div>
      <p class="sub">${t("zoom_hint")}</p>
      <p class="sub">${t("all_hint")}</p>
      ${toggleLegend([...packs, ...ctrlItems], cellsHidden)}
      <div class="cellcharts">
        <p class="charttitle">${t("soc_pct")}</p>
        <div class="chart" id="c-as"></div>
        <p class="charttitle">${t("cmax_v")}</p>
        <div class="chart" id="c-av"></div>
        <p class="charttitle">${t("delta_mv")}</p>
        <div class="chart" id="c-ad"></div>
      </div>
    </div>`;
  view.querySelectorAll("[data-pack]").forEach((b) => { b.onclick = () => { cellsPack = b.dataset.pack; render(true); }; });
  $("#range").onchange = (e) => { cellsHours = +e.target.value; delete ZOOM.cells; render(false); };
  view.querySelectorAll("[data-series]").forEach((b) => {
    b.onclick = () => {
      const k = b.dataset.series;
      if (cellsHidden.has(k)) cellsHidden.delete(k); else cellsHidden.add(k);
      localStorage.setItem("beic.cells_hidden", JSON.stringify([...cellsHidden]));
      render(false);
    };
  });
  // The view is drawn again on each state update: keep the keyboard on the toggle it was on
  if (focused) { const b = view.querySelector(`[data-series="${CSS.escape(focused)}"]`); if (b) b.focus(); }
  const series = (col, withCtrl) => [
    ...shown.map((p) => ({ name: p.name, color: p.color, points: p.rows.map((r) => [r[0], r[col]]) })),
    ...(withCtrl ? ctrlShown.map((c) => ({ name: c.name, color: c.color, dash: true, points: c.rows.map((r) => [r[0], r[col]]) })) : []),
  ];
  const s = S.settings;
  const socSeries = series(4, true);
  // Direct labels at the line ends only while they can sit apart
  lineChart($("#c-as"), { x0, x1, zoom: "cells", unit: "%", yDec: 0, tipDec: 1, yMin: 0, yMax: 100, gap: 300, label: t("soc_pct"),
    endLabels: socSeries.length <= 4, series: socSeries });
  lineChart($("#c-av"), { x0, x1, zoom: "cells", unit: "V", yDec: 2, tipDec: 3, minSpan: 0.05, gap: 300, label: t("cmax_v"),
    endLabels: shown.length <= 4, series: series(2, false) });
  lineChart($("#c-ad"), { x0, x1, zoom: "cells", unit: "mV", yDec: 0, minSpan: 10, yMin: 0, gap: 300, label: t("delta_mv"), endLabels: shown.length <= 4,
    hlines: [{ v: s.watch_mv, label: `${t("need_watch")} ${s.watch_mv} mV` }, { v: s.needed_mv, label: `${t("need_needed")} ${s.needed_mv} mV` }],
    series: series(3, false) });
  if (!force) window.scrollTo(0, scrollY);
}

async function pageCells(view, force) {
  if (!S.packs.length) { view.innerHTML = `<div class="card empty">${t("no_data")}</div>`; return; }
  if (cellsPack === ALL) return pageCellsAll(view, force);
  if (!cellsPack || !S.packs.find((p) => p.topic === cellsPack)) cellsPack = S.packs[0].topic;
  const topic = cellsPack;
  const p = S.packs.find((x) => x.topic === topic);
  const cached = historyCache[topic];
  if (force || !cached || Date.now() - cached.at > 60000) {
    if (!view.querySelector(".cellcharts")) view.innerHTML = `<div class="card empty">…</div>`;
    await loadHistory(topic, force);
    if (tab !== "cells" || cellsPack !== topic) return;  // another pack (or All) was picked meanwhile
  }
  const rows = historyCache[topic].rows;
  const scrollY = window.scrollY;
  view.innerHTML = `
    <div class="card">
      <div class="packhead">${packButtons()}${rangeSelect()}</div>
      <p class="sub">${t("zoom_hint")}</p>
      ${p.sleeping ? `<p class="notice warn">${t("frozen")}</p>` : ""}
      <div class="cellcharts">
        <p class="charttitle">${t("cell_v")}</p>
        ${legend([{ name: t("cmax"), color: "var(--series-1)" }, { name: t("cmin"), color: "var(--series-2)" }, { name: t("sleep"), color: "var(--band-sleep)", box: true }])}
        <div class="chart" id="c-v"></div>
        <p class="charttitle">${t("delta_mv")}</p>
        ${legend([{ name: t("delta"), color: "var(--series-3)" }, { name: t("at_full"), color: "var(--text-primary)" }, { name: t("sleep"), color: "var(--band-sleep)", box: true }])}
        <div class="chart" id="c-d"></div>
        <p class="charttitle">${t("soc_pct")}</p>
        <div class="chart" id="c-s"></div>
      </div>
    </div>
    <div class="card"><h2>${t("delta_full")}</h2>${dailyTable(p)}</div>`;
  view.querySelectorAll("[data-pack]").forEach((b) => { b.onclick = () => { cellsPack = b.dataset.pack; render(true); }; });
  $("#range").onchange = (e) => { cellsHours = +e.target.value; delete ZOOM.cells; render(false); };
  const x1 = S.now, x0 = x1 - cellsHours * 3600;
  const rs = rows.filter((r) => r[0] >= x0);
  const bands = sleepBands(rs);
  const s = S.settings;
  lineChart($("#c-v"), { x0, x1, zoom: "cells", bands, unit: "V", yDec: 2, tipDec: 3, minSpan: 0.05, gap: 300, label: t("cell_v"),
    series: [{ name: t("cmax"), color: "var(--series-1)", points: rs.map((r) => [r[0], r[2]]) }, { name: t("cmin"), color: "var(--series-2)", points: rs.map((r) => [r[0], r[1]]) }] });
  lineChart($("#c-d"), { x0, x1, zoom: "cells", bands, unit: "mV", yDec: 0, minSpan: 10, yMin: 0, gap: 300, label: t("delta_mv"),
    hlines: [{ v: s.watch_mv, label: `${t("need_watch")} ${s.watch_mv} mV` }, { v: s.needed_mv, label: `${t("need_needed")} ${s.needed_mv} mV` }],
    series: [{ name: t("delta"), color: "var(--series-3)", points: rs.map((r) => [r[0], r[3]]) }],
    markers: (p.delta_daily || []).map((d) => ({ t: d.t, v: d.mv, label: `${t("at_full")}: ${d.mv} mV (${d.date})` })) });
  lineChart($("#c-s"), { x0, x1, zoom: "cells", bands, unit: "%", yDec: 0, yMin: 0, yMax: 100, gap: 300, height: 140, label: t("soc_pct"),
    series: [{ name: t("soc"), color: "var(--series-1)", points: rs.map((r) => [r[0], r[4]]) }] });
  if (!force) window.scrollTo(0, scrollY);
}

function dailyTable(p) {
  const d = [...(p.delta_daily || [])].reverse();
  if (!d.length) return `<div class="empty">${t("no_data")}</div>`;
  return `<table><thead><tr><th>${t("time")}</th><th class="num">mV</th></tr></thead><tbody>
    ${d.map((x) => `<tr><td>${esc(x.date)}</td><td class="num">${num(x.mv, 0)}</td></tr>`).join("")}</tbody></table>`;
}

// ---------- cell monitor -------------------------------------------------------------------------------------
// One card per pack, one bar per cell in cell order. The bar heights are drawn the way Battery-Emulator's own cell
// monitor draws them: from the lowest cell - 20 mV up to the highest + 20 mV, so a few mV show. Above the pack's
// average in one colour, below it in the other; the average is the dashed line.
function pageMonitor(view) {
  if (!S.packs.length) { view.innerHTML = `<div class="card empty">${t("no_data")}</div>`; return; }
  const scrollY = window.scrollY;
  const open = new Set([...view.querySelectorAll("details[data-pack][open]")].map((d) => d.dataset.pack));
  view.innerHTML = S.packs.map((p) => monitorCard(p, open.has(p.topic))).join("");
  S.packs.forEach((p) => { const el = view.querySelector(`.cellbars[data-pack="${CSS.escape(p.topic)}"]`); if (el) cellBars(el, p); });
  window.scrollTo(0, scrollY);
}

function cellStats(c) {
  const vals = c.v.map((v, i) => [i, v]).filter((x) => x[1] != null);
  if (!vals.length) return null;
  const avg = vals.reduce((a, x) => a + x[1], 0) / vals.length;
  const lo = vals.reduce((a, x) => (x[1] < a[1] ? x : a));
  const hi = vals.reduce((a, x) => (x[1] > a[1] ? x : a));
  const sd = Math.sqrt(vals.reduce((a, x) => a + (x[1] - avg) ** 2, 0) / vals.length);
  return { avg, lo, hi, sd, n: vals.length };
}

function monitorCard(p, open) {
  const c = p.cells;
  const head = `<div class="packhead"><div><h3>${esc(p.name)}</h3><span class="sub">${esc(p.profile_name || "")}</span></div>${badge(STATUS_TONE[p.status] || "", t("st_" + p.status))}</div>`;
  if (!c || !c.v || !c.v.length) return `<div class="card">${head}<p class="notice">${t("cm_none")}</p></div>`;
  const st = cellStats(c);
  if (!st) return `<div class="card">${head}<p class="notice">${t("cm_none")}</p></div>`;
  const mv = (v) => num(v * 1000, 0);
  const notes = [];
  if (p.sleeping) notes.push(`<p class="notice warn">${t("cm_frozen")}</p>`);
  if (c.soc != null && c.soc < 90) notes.push(`<p class="sub">${esc(t("cm_soc_note", num(c.soc, 0)))}</p>`);
  const flagged = (c.balancing || []).filter(Boolean).length;
  const rows = c.v.map((v, i) => `<tr><td>${i + 1}</td><td class="num">${v != null ? num(v, 3) : "–"}</td><td class="num">${v != null ? (v >= st.avg ? "+" : "") + num((v - st.avg) * 1000, 1) : "–"}</td><td>${c.balancing && c.balancing[i] ? t("cm_bal") : ""}</td></tr>`).join("");
  return `<div class="card">
    ${head}
    <dl class="kv cmstats">
      <dt>${t("cm_avg")}</dt><dd>${num(st.avg, 3)} V</dd>
      <dt>${t("cm_high")}</dt><dd>${num(st.hi[1], 3)} V <span class="sub">(${t("cm_cell")} ${st.hi[0] + 1})</span></dd>
      <dt>${t("cm_low")}</dt><dd>${num(st.lo[1], 3)} V <span class="sub">(${t("cm_cell")} ${st.lo[0] + 1})</span></dd>
      <dt>${t("delta")}</dt><dd>${mv(st.hi[1] - st.lo[1])} mV</dd>
      <dt>${t("cm_sd")}</dt><dd>${num(st.sd * 1000, 1)} mV</dd>
      <dt>${t("cm_measured")}</dt><dd>${fmtTime(c.at)} · ${c.soc != null ? num(c.soc, 0) + " %" : "–"}${st.n < c.v.length ? ` · ${esc(t("cm_missing", c.v.length - st.n))}` : ""}</dd>
    </dl>
    ${notes.join("")}
    ${legend([{ name: t("cm_above"), color: "var(--series-2)", box: true }, { name: t("cm_below"), color: "var(--series-1)", box: true }, ...(flagged ? [{ name: t("cm_bal"), color: "var(--series-3)", box: true }] : [])])}
    <div class="chart cellbars" data-pack="${esc(p.topic)}"></div>
    <details data-pack="${esc(p.topic)}" ${open ? "open" : ""}><summary class="sub">${t("cm_table")}</summary>
      <table><thead><tr><th>${t("cm_cell")}</th><th class="num">V</th><th class="num">${t("cm_dev")}</th><th></th></tr></thead><tbody>${rows}</tbody></table>
    </details>
  </div>`;
}

function cellBars(el, p) {
  const c = p.cells, st = cellStats(c), n = c.v.length;
  const W = 960, H = 240, m = { l: 48, r: 8, t: 12, b: 24 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const y0 = st.lo[1] - 0.020, y1 = st.hi[1] + 0.020;  // as Battery-Emulator: lowest - 20 mV to highest + 20 mV
  const Y = (v) => m.t + ih - ((v - y0) / (y1 - y0)) * ih;
  const slot = iw / n, gap = slot > 6 ? 2 : 1, bw = Math.max(1, slot - gap), rad = Math.min(2, bw / 2);
  const ticks = niceTicks(y0, y1, 4).filter((v) => v >= y0 && v <= y1);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t("cm_label", p.name))}">`;
  svg += `<g class="grid">${ticks.map((v) => `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/>`).join("")}</g>`;
  svg += `<g class="axis">${ticks.map((v) => `<text x="${m.l - 6}" y="${Y(v) + 4}" text-anchor="end">${num(v, 3)}</text>`).join("")}`;
  const per = c.per_module || 0, step = per || (n > 48 ? 12 : 8);
  for (let i = 0; i < n; i += step) svg += `<text x="${m.l + (i + 0.5) * slot}" y="${H - 6}" text-anchor="middle">${i + 1}</text>`;
  svg += "</g>";
  if (per) for (let i = per; i < n; i += per) svg += `<line x1="${m.l + i * slot - gap / 2}" x2="${m.l + i * slot - gap / 2}" y1="${m.t}" y2="${m.t + ih}" stroke="var(--grid)" stroke-width="1"/>`;
  const base = m.t + ih;
  c.v.forEach((v, i) => {
    if (v == null) return;
    const x = m.l + i * slot + gap / 2, y = Y(v), h = Math.max(1, base - y);
    // rounded top, square at the baseline
    svg += `<path d="M${x},${base}V${y + rad}Q${x},${y} ${x + rad},${y}H${x + bw - rad}Q${x + bw},${y} ${x + bw},${y + rad}V${base}Z" fill="${v >= st.avg ? "var(--series-2)" : "var(--series-1)"}"/>`;
    if (c.balancing && c.balancing[i]) svg += `<circle cx="${x + bw / 2}" cy="${Math.max(m.t - 4, y - 6)}" r="${Math.max(2, Math.min(4, bw / 2))}" fill="var(--series-3)"/>`;
  });
  svg += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(st.avg)}" y2="${Y(st.avg)}" stroke="var(--text-primary)" stroke-dasharray="4 4" stroke-width="1"/>`;
  svg += `<line x1="${m.l}" x2="${W - m.r}" y1="${base}" y2="${base}" stroke="var(--text-secondary)" stroke-width="1"/>`;
  svg += `<rect x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" fill="transparent" class="hit"/></svg>`;
  el.innerHTML = svg;
  const svgEl = el.querySelector("svg"), hit = svgEl.querySelector(".hit"), tip = $("#tip");
  const show = (ev) => {
    const r = svgEl.getBoundingClientRect();
    const i = Math.floor((((ev.clientX - r.left) / r.width) * W - m.l) / slot);
    if (i < 0 || i >= n) { tip.hidden = true; return; }
    const v = c.v[i];
    tip.innerHTML = `<b>${t("cm_cell")} ${i + 1}${per ? ` <span class="sub">· ${t("cm_module")} ${Math.floor(i / per) + 1}</span>` : ""}</b>` +
      `<div><span>${t("voltage")}</span><span>${v != null ? num(v, 3) + " V" : "–"}</span></div>` +
      `<div><span>${t("cm_dev")}</span><span>${v != null ? (v >= st.avg ? "+" : "") + num((v - st.avg) * 1000, 1) + " mV" : "–"}</span></div>` +
      (c.balancing && c.balancing[i] ? `<div><span>${t("cm_bal")}</span><span></span></div>` : "");
    tip.hidden = false;
    const tw = tip.offsetWidth;
    tip.style.left = `${ev.clientX + 14 + tw > innerWidth ? ev.clientX - tw - 14 : ev.clientX + 14}px`;
    tip.style.top = `${ev.clientY + 12}px`;
  };
  hit.addEventListener("pointermove", show);
  hit.addEventListener("pointerdown", show);
  hit.addEventListener("pointerleave", () => { tip.hidden = true; });
}

// ---------- balancing ----------------------------------------------------------------------------------------
function pageBalancing(view) {
  const s = S.settings;
  const plan = S.plan;
  const w = plan && plan.window;
  const ses = S.session;
  const rj = S.rejoin || {};
  const fc = S.forecast;
  const packName = (topic) => (S.packs.find((p) => p.topic === topic) || {}).name || topic;
  view.innerHTML = `
    <div class="row">
      <div class="card">
        <h2>${t("auto")}${infoIcon("functions-info", ["info_auto", "info_taper", "info_rejoin", "info_rejoin_when", "info_abort"])}</h2>
        <label class="switch"><input type="checkbox" id="auto" ${s.auto_balancing ? "checked" : ""}> <span>${s.auto_balancing ? "ON" : "OFF"}</span></label>
        <p class="sub">${t("auto_hint")}</p>
        <h2 style="margin-top:14px">${t("taper")}</h2>
        <label class="switch"><input type="checkbox" id="taper" ${s.taper_enabled ? "checked" : ""}> <span>${s.taper_enabled ? "ON" : "OFF"}</span></label>
        <p class="sub">${S.taper && S.taper.limit != null ? esc(t("taper_on", num(S.taper.limit, 0), num(S.taper.restore, 0), packName(S.taper.leader))) : t("taper_off")}</p>
        <p class="sub">${t("taper_hint")}</p>
        <div class="actions">
          <button class="btn" data-act="rejoin_assist">${t("rejoin")}</button>
          <button class="btn danger" data-act="abort_all">${t("abort")}</button>
        </div>
      </div>
      <div class="card">
        <h2>${t("plan")}</h2>
        ${!plan ? `<p>${t("no_plan")}</p>` : `
          <div class="packhead"><h3>${esc(plan.name)}</h3>${badge(NEED_TONE[plan.level] || "", t("need_" + plan.level))}</div>
          <p class="sub">${esc(plan.reason || "")}</p>
          ${w ? `<dl class="kv">
            <dt>${t("window")}</dt><dd>${fmtDay(w.start)} – ${fmtTime(w.end, new Date(w.end).toDateString() !== new Date(w.start).toDateString())}</dd>
            <dt>${t("mean_price")}</dt><dd>${num(w.mean_price, 1)} øre</dd>
            <dt>${t("expensive_slots")}</dt><dd>${w.expensive_slots}</dd>
            <dt>${t("threshold")}</dt><dd>${num(w.threshold, 1)} øre</dd>
            <dt>${t("drop")}</dt><dd>${w.provisional ? "≈ " : ""}${num(w.drop_kwh, 1)} kWh</dd>
            <dt>${t("others")}</dt><dd>${w.provisional ? "≈ " : ""}${num(w.others_kwh, 1)} kWh</dd>
            <dt>${t("ends_before")}</dt><dd>${w.ends_before_discharge ? t("yes") : t("no")}</dd></dl>
            ${w.provisional ? `<p class="notice">${t("provisional")}</p>` : ""}` : `<p>${t("no_window")}</p>`}
          ${plan.deadline ? `<dl class="kv"><dt>${t("deadline")}</dt><dd>${fmtDay(plan.deadline)}</dd></dl>` : ""}
          ${plan.would_start ? `<p class="notice">${t("would_start")}</p>` : ""}
          ${plan.blocked ? `<p class="notice warn">${esc(t("blocked", plan.blocked))}</p>` : ""}`}
      </div>
      <div class="card">
        <h2>${t("session")}</h2>
        ${!ses ? `<p>${t("no_session")}</p>` : `
          <h3>${esc(ses.name)}</h3>
          <dl class="kv"><dt>${t("started")}</dt><dd>${fmtTime(ses.start)}</dd>
            <dt>${t("planned_end")}</dt><dd>${ses.planned_end ? fmtTime(ses.planned_end) : "–"}</dd>
            <dt>${t("by")}</dt><dd>${esc(ses.by)}</dd></dl>
          <div class="actions"><button class="btn" data-act="stop_balancing" data-pack="${esc(ses.pack)}">${t("stop_bal")}</button></div>`}
      </div>
      <div class="card">
        <h2>${t("rejoin_state")}</h2>
        <dl class="kv"><dt>${t("phase")}</dt><dd>${esc(rj.phase || "idle")}</dd>
          ${rj.pack ? `<dt>${t("pack")}</dt><dd>${esc(packName(rj.pack))}</dd>` : ""}
          ${rj.direction ? `<dt>${t("direction")}</dt><dd>${t("dir_" + rj.direction)}</dd>` : ""}
          ${rj.isolated && rj.isolated.length ? `<dt>${t("isolated")}</dt><dd>${esc(rj.isolated.map(packName).join(", "))}</dd>` : ""}
          <dt>${t("waiting")}</dt><dd>${rj.waiting && rj.waiting.length ? esc(rj.waiting.join(", ")) : t("none")}</dd>
          ${rj.wait ? `<dt>${t("rj_wait")}</dt><dd>${rj.wait.why === "charge" ? `${t("rj_wait_charge")} ${fmtTime(rj.wait.at)}, ${t("rj_wait_lasts")}` : rj.wait.why === "refused" ? esc(rj.wait.text) : t("rj_wait_discharge")}</dd>` : ""}
          ${rj.result ? `<dt>${t("result")}</dt><dd>${esc(rj.result)}</dd>` : ""}</dl>
        ${S.queue && S.queue.length ? `<p class="sub">${t("queue")}: ${esc(S.queue.map((c) => `${packName(c.topic)} ${c.command}`).join(" → "))}</p>` : ""}
      </div>
    </div>
    <div class="card">
      ${fc && fc.error ? `<p class="notice warn">${esc(t("forecast_err", fc.error))}</p>` : ""}
      <p class="sub">${t("zoom_hint")}</p>
      <p class="charttitle">${t("price")}${fc && fc.price_source ? ` <span class="sub">· ${esc(t("price_src", fc.price_source))}</span>` : ""}</p>
      ${legend([{ name: t("price"), color: "var(--series-1)" }, { name: t("window"), color: "var(--band-window)", box: true }])}
      <div class="chart" id="c-price"></div>
      <p class="charttitle">${t("soc_fc")}</p>
      ${legend([{ name: "SoC", color: "var(--series-3)" }, { name: t("window"), color: "var(--band-window)", box: true }])}
      <div class="chart" id="c-soc"></div>
    </div>
    <div class="card"><h2>${t("need")}</h2>
      <table><thead><tr><th>${t("pack")}</th><th>${t("status")}</th><th>${t("need")}</th><th class="num">${t("delta_full")}</th><th class="num">${t("rec_hours")}</th><th>${t("last_bal")}</th><th>${t("auto_allowed")}</th><th>${t("balance_next")}</th><th></th></tr></thead><tbody>
      ${S.packs.map((p) => `<tr><td>${esc(p.name)}</td><td>${badge(STATUS_TONE[p.status] || "", t("st_" + p.status))}</td>
        <td>${badge(NEED_TONE[p.need] || "", t("need_" + p.need))}<div class="sub">${esc(p.need_reason)}</div></td>
        <td class="num">${p.delta_at_full_mv != null ? num(p.delta_at_full_mv, 0) + " mV" : "–"}</td>
        <td class="num">${recHours(p.recommended_hours)}</td><td>${ago(p.last_balanced)}</td>
        <td>${p.can_balance === false ? "–" : `<input type="checkbox" data-flag="auto_allowed" data-pack="${esc(p.topic)}" aria-label="${esc(t("auto_allowed") + " " + p.name)}" ${p.auto_allowed !== false ? "checked" : ""}>`}</td>
        <td>${p.can_balance === false ? "–" : `<input type="checkbox" data-flag="balance_next" data-pack="${esc(p.topic)}" aria-label="${esc(t("balance_next") + " " + p.name)}" ${p.balance_next ? "checked" : ""}>`}</td>
        <td><div class="actions" style="margin:0">
          ${p.can_balance === false ? `<span class="sub">${esc(p.profile_name)}: ${t("no_cmd")}</span>` : `
          <button class="btn" data-act="start_balancing" data-pack="${esc(p.topic)}" ${ses ? "disabled" : ""}>${t("start_bal")}</button>
          <button class="btn" data-act="stop_balancing" data-pack="${esc(p.topic)}">${t("stop_bal")}</button>`}</div></td></tr>`).join("")}
      </tbody></table></div>
    <div class="card"><h2>${t("history")}</h2>${sessionTable()}</div>`;
  bindActions(view);
  $("#auto").onchange = async (e) => {
    const ok = await post("api/settings", { auto_balancing: e.target.checked });
    if (!ok) e.target.checked = !e.target.checked;
  };
  view.querySelectorAll("[data-flag]").forEach((cb) => {
    cb.onchange = async (e) => {
      const ok = await post("api/packs", { topic: cb.dataset.pack, [cb.dataset.flag]: e.target.checked });
      if (!ok) e.target.checked = !e.target.checked;
    };
  });
  $("#taper").onchange = async (e) => {
    const ok = await post("api/settings", { taper_enabled: e.target.checked });
    if (!ok) e.target.checked = !e.target.checked;
  };
  if (fc && fc.rates && fc.rates.length) {
    // Out to the planned window, which can be days ahead
    const x0 = S.now - 3600, x1 = Math.max(S.now + 30 * 3600, w ? Date.parse(w.end) / 1000 + 6 * 3600 : 0);
    const bands = w ? [{ from: Date.parse(w.start) / 1000, to: Date.parse(w.end) / 1000, fill: "var(--band-window)", label: `${t("window")}: ${plan.name}` }] : [];
    const lastRate = fc.rates[fc.rates.length - 1][0];
    const stepEnd = fc.rates_end && fc.rates_end > lastRate ? Math.min(3600, fc.rates_end - lastRate) : 1800;
    lineChart($("#c-price"), { x0, x1, zoom: "balancing", bands, unit: "øre", yDec: 0, tipDec: 1, gap: 3700, step: true, stepEnd, label: t("price"),
      hlines: w ? [{ v: w.threshold, label: `${t("threshold")} ${num(w.threshold, 0)}` }] : [],
      series: [{ name: t("price"), color: "var(--series-1)", points: fc.rates, step: true }] });
    lineChart($("#c-soc"), { x0, x1, zoom: "balancing", bands, unit: "kWh", yDec: 0, tipDec: 1, yMin: 0, gap: 3700, height: 160, label: t("soc_fc"),
      hlines: fc.soc_max_kwh ? [{ v: fc.soc_max_kwh, label: `max ${num(fc.soc_max_kwh, 1)}` }] : [],
      series: [{ name: "SoC", color: "var(--series-3)", points: fc.soc_kwh }] });
  } else {
    $("#c-price").innerHTML = `<div class="empty">${t("no_data")}</div>`;
    $("#c-soc").innerHTML = "";
  }
}

function recHours(r) {
  if (!r) return "–";
  const unit = lang === "da" ? "t" : "h";
  return `${num(r.hours, 1)} ${unit}<div class="sub">${esc(t("rec_hint", (r.rate_is_minimum ? "≥ " : "") + num(r.rate_mv_h, 2), r.sessions))}</div>`;
}

function sessionTable() {
  const rows = [];
  S.packs.forEach((p) => (p.balancing_log || []).forEach((b) => rows.push({ ...b, name: p.name })));
  rows.sort((a, b) => b.start - a.start);
  if (!rows.length) return `<div class="empty">${t("no_data")}</div>`;
  return `<table><thead><tr><th>${t("pack")}</th><th>${t("start")}</th><th>${t("end")}</th><th class="num">${t("hours")}</th><th class="num">${t("d_start")}</th><th class="num">${t("d_end")}</th><th class="num">${t("rate")}</th><th class="num">${t("after")}</th></tr></thead><tbody>
    ${rows.map((r) => {
      const start = r.delta_start != null ? r.delta_start : r.delta_before;
      const end = r.delta_end != null ? r.delta_end : r.delta_after;
      const rate = r.rate_mv_h != null ? (r.done_early ? "≥ " : "") + num(r.rate_mv_h, 2) : "–";
      return `<tr><td>${esc(r.name)}</td><td>${fmtTime(r.start)}</td><td>${fmtTime(r.end)}</td><td class="num">${num(r.hours, 1)}</td>
      <td class="num">${start != null ? num(start, 0) + " mV" : "–"}</td><td class="num">${end != null ? num(end, 0) + " mV" : "–"}</td>
      <td class="num" title="${r.done_early ? esc(t("rate_min")) : ""}">${rate}${r.done_early ? ` ${badge("good", t("done_early"))}` : ""}</td>
      <td class="num">${r.delta_after != null ? num(r.delta_after, 0) + " mV" : "–"}</td></tr>`;
    }).join("")}
    </tbody></table>`;
}

function bindActions(root) {
  root.querySelectorAll("[data-act]").forEach((b) => {
    b.onclick = async () => {
      const act = b.dataset.act;
      const pack = b.dataset.pack || null;
      const name = pack ? (S.packs.find((p) => p.topic === pack) || {}).name : "";
      if (act === "start_balancing" && !confirm(t("confirm_start", name, S.settings.balancing_hours))) return;
      if (act === "abort_all" && !confirm(t("confirm_abort"))) return;
      if (act === "rejoin_assist" && !confirm(t("confirm_rejoin"))) return;
      b.disabled = true;
      const res = await post("api/action", { action: act, pack });
      b.disabled = false;
      if (res) toast(`${b.textContent}: OK`);
    };
  });
}

// ---------- settings -----------------------------------------------------------------------------------------
function pageSettings(view) {
  const s = S.settings;
  const label = (x) => (typeof x === "string" ? x : x[lang] || x.en);
  const groups = SETTING_GROUPS.map(([g, items]) => `
    <div class="card"><h2>${t(g)}</h2><form class="settings" data-group="${g}">
      ${items.map(([key, unit, text]) => {
        const v = s[key];
        const isText = typeof v === "string";
        return `<label><span>${esc(label(text))}${label(unit) ? ` <span class="hint">(${esc(label(unit))})</span>` : ""}</span>
          <input name="${key}" type="${isText ? "text" : "number"}" ${isText ? "" : 'step="any"'} value="${esc(v)}"></label>`;
      }).join("")}
      <div class="formend"><button class="btn primary" type="submit">${t("save")}</button></div>
    </form>${g === "g_energy" ? `<p class="sub">${esc(t("calib_hint"))}</p><div class="formend"><button class="btn" id="calib">${esc(t("calib"))}</button></div>` : ""}</div>`).join("");
  const emus = [...S.packs, ...S.emulators];
  const controllers = emus.filter((e) => e.role === "controller");
  view.innerHTML = `${groups}
    <div class="card"><h2>${t("emulators")}</h2>
      <table><thead><tr><th>${t("topic")}</th><th>${t("name")}</th><th>${t("role")}</th><th>${t("controller")}</th><th>${t("btype")}</th><th>${t("status")}</th><th></th></tr></thead><tbody>
      ${emus.map((e) => `<tr data-topic="${esc(e.topic)}"><td>${esc(e.topic)}</td>
        <td><input type="text" name="name" value="${esc(e.name)}" maxlength="40"></td>
        <td><select name="role">${["pack", "controller", "ignore"].map((r) => `<option value="${r}" ${r === e.role ? "selected" : ""}>${t("r_" + r)}</option>`).join("")}</select></td>
        <td><select name="controller"><option value="">–</option>${controllers.map((c) => `<option value="${esc(c.topic)}" ${c.topic === e.controller ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></td>
        <td>${e.role === "pack" ? `<select name="profile">${(S.profiles || []).map((pr) => `<option value="${esc(pr.key)}" ${pr.key === e.profile ? "selected" : ""}>${esc(pr.name)}</option>`).join("")}</select>` : "–"}</td>
        <td>${badge(e.online ? "good" : "critical", e.online ? t("st_online") : t("st_offline"))}</td>
        <td><button class="btn" data-save-emu>${t("save")}</button></td></tr>`).join("")}
      </tbody></table></div>`;
  view.querySelectorAll("form.settings").forEach((f) => {
    f.onsubmit = async (ev) => {
      ev.preventDefault();
      const body = {};
      new FormData(f).forEach((v, k) => { body[k] = typeof S.settings[k] === "string" ? String(v).trim() : Number(v); });
      const res = await post("api/settings", body);
      if (res) toast(t("saved"));
    };
  });
  $("#calib", view).onclick = async () => {
    if (!confirm(t("calib_confirm"))) return;
    const res = await post("api/action", { action: "calibrate_bms" });
    if (res) toast(t("calib_done"));
  };
  view.querySelectorAll("[data-save-emu]").forEach((b) => {
    b.onclick = async () => {
      const tr = b.closest("tr");
      const res = await post("api/packs", {
        topic: tr.dataset.topic, name: $("[name=name]", tr).value, role: $("[name=role]", tr).value, controller: $("[name=controller]", tr).value,
        ...($("[name=profile]", tr) ? { profile: $("[name=profile]", tr).value } : {}),
      });
      if (res) { toast(t("saved")); setTimeout(() => render(true), 500); }
    };
  });
}

// ---------- log ----------------------------------------------------------------------------------------------
function pageLog(view) {
  const ev = [...(S.events || [])].reverse();
  view.innerHTML = `<div class="card"><h2>${t("log")}</h2>${!ev.length ? `<div class="empty">${t("no_data")}</div>` : `
    <table class="log"><thead><tr><th>${t("time")}</th><th>${t("pack")}</th><th>${t("message")}</th></tr></thead><tbody>
    ${ev.map((e) => `<tr class="${esc(e.level)}"><td>${fmtTime(e.t)}</td><td>${esc(e.pack || "")}</td><td>${esc(e.message)}</td></tr>`).join("")}
    </tbody></table>`}</div>`;
}

// ---------- start --------------------------------------------------------------------------------------------
document.documentElement.lang = lang;
renderTabs();
renderConn();
connect();
setInterval(poll, 10000);
window.addEventListener("resize", () => { clearTimeout(window.__rz); window.__rz = setTimeout(() => render(true), 200); });
