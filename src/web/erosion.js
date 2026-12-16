/* Wind-erosion tab: model bar, manual composer, tile and detail drawer. */

const ER_DIGITS = {
  "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
  "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
  "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
  "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
};

const ER_STATE_FA = {
  not_loaded: "لود نشده",
  loading: "در حال لود…",
  ready: "آماده",
  error: "خطا",
};

const erEls = {
  badge: document.getElementById("erosion-badge"),
  loadTime: document.getElementById("erosion-load-time"),
  modelbar: document.getElementById("erosion-modelbar"),
  modelbarHint: document.getElementById("erosion-modelbar-hint"),
  hfRepo: document.getElementById("erosion-hf-repo"),
  hfFile: document.getElementById("erosion-hf-file"),
  fileName: document.getElementById("erosion-file-name"),
  copyName: document.getElementById("erosion-copy-name"),
  path: document.getElementById("erosion-path"),
  pathFeedback: document.getElementById("erosion-path-feedback"),
  browse: document.getElementById("erosion-browse"),
  shaBtn: document.getElementById("erosion-sha-btn"),
  shaValue: document.getElementById("erosion-sha-value"),
  loadBtn: document.getElementById("erosion-load-btn"),
  unloadBtn: document.getElementById("erosion-unload-btn"),
  healthBtn: document.getElementById("erosion-health-btn"),
  variant: document.getElementById("erosion-variant"),
  colorMode: document.getElementById("erosion-color-mode"),
  autoLoad: document.getElementById("erosion-auto-load"),
  strictRange: document.getElementById("erosion-strict-range"),
  statusLine: document.getElementById("erosion-status-line"),
  health: document.getElementById("erosion-health"),
  placeholder: document.getElementById("erosion-placeholder"),
  cellHost: document.getElementById("erosion-cell-host"),
  legend: document.getElementById("erosion-legend"),
  groups: document.getElementById("erosion-groups"),
  composer: document.getElementById("erosion-composer"),
  unitsHelp: document.getElementById("erosion-units-help"),
  generalHelp: document.getElementById("erosion-general-help"),
  collapseBtn: document.getElementById("erosion-collapse-btn"),
  predictBtn: document.getElementById("erosion-predict-btn"),
  sampleBtn: document.getElementById("erosion-sample-btn"),
  clearBtn: document.getElementById("erosion-clear-btn"),
  inputFeedback: document.getElementById("erosion-input-feedback"),
  predictStatus: document.getElementById("erosion-predict-status"),
  drawer: document.getElementById("erosion-drawer"),
  drawerBody: document.getElementById("erosion-drawer-body"),
  drawerClose: document.getElementById("erosion-drawer-close"),
  scrim: document.getElementById("erosion-scrim"),
};

let erSpec = null;
let erHelp = null;
let erSettings = {};
let erStatus = null;
let erPathValid = false;
let erValidateSeq = 0;
let erBusy = false;
let erShowValidation = false;
let erLastCell = null;
let erLastInputs = null;
let erLastFocus = null;
let erModelBarAutoCollapsed = false;

let erPopover = null;
let erPopoverBody = null;
let erPopoverTitle = null;
let erPopoverCloseBtn = null;
let erPopoverAnchor = null;
let erPopoverReturn = null;
let erHelpScrim = null;
let erTip = null;

// --------------------------------------------------------------- small helpers
function erEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function erNormalizeNumber(value) {
  return String(value ?? "")
    .replace(/[۰-۹٠-٩]/g, (digit) => ER_DIGITS[digit])
    .replace(/\u066b/g, ".")
    .replace(/[\u066c,\s\u00a0]/g, "");
}

function erFormatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  const abs = Math.abs(number);
  if (abs >= 1000) return String(Math.round(number));
  if (abs >= 100) return number.toFixed(1);
  if (abs >= 10) return number.toFixed(2);
  if (abs >= 1) return number.toFixed(3);
  return number.toFixed(4);
}

function erInput(name) {
  return document.getElementById("er-input-" + name);
}

function erSetStatusLine(message, kind) {
  erEls.statusLine.textContent = message || "";
  erEls.statusLine.dataset.kind = kind || "";
}

function erSetPredictStatus(message, kind) {
  erEls.predictStatus.textContent = message || "";
  erEls.predictStatus.dataset.kind = kind || "";
}

function erSetPathFeedback(message, kind) {
  erEls.pathFeedback.textContent = message || "";
  erEls.pathFeedback.dataset.kind = kind || "";
}

// -------------------------------------------------------------------- settings
async function erSaveSettings(partial) {
  try {
    const response = await py("erosion_set_settings", partial);
    if (response && response.ok) {
      erSettings = response.settings;
    } else if (response && response.message_fa) {
      erSetStatusLine(response.message_fa, "error");
    }
  } catch (error) {
    erSetStatusLine("ذخیرهٔ تنظیمات ناموفق بود: " + error.message, "error");
  }
}

// ------------------------------------------------------------------- model bar
function erFillSelect(select, items, value) {
  select.replaceChildren();
  for (const item of items) {
    const option = erEl("option", "", item.label_fa);
    option.value = item.id;
    option.selected = item.id === value;
    select.appendChild(option);
  }
}

function erBuildModelBar() {
  erEls.hfRepo.href = erSpec.hf_repo_url;
  erEls.hfFile.href = erSpec.hf_file_page_url;
  erEls.fileName.textContent = erSpec.model_file_name;
  erFillSelect(erEls.variant, erSpec.variants, erSettings.variant);
  erFillSelect(erEls.colorMode, erSpec.color_modes, erSettings.color_mode);
  erEls.autoLoad.checked = !!erSettings.auto_load_on_start;
  erEls.strictRange.checked = !!erSettings.strict_range;

  const path = erSettings.last_model_path || erSpec.default_path || "";
  erEls.path.value = path;
  if (path) erValidatePath(true);
}

// ----------------------------------------------------------------------- help
function erHelpFeature(name) {
  return erHelp && erHelp.features ? erHelp.features[name] || null : null;
}

function erHelpGroup(groupId) {
  return erHelp && erHelp.groups ? erHelp.groups[groupId] || null : null;
}

function erAnalysisHelp(key) {
  return erHelp && erHelp.analysis_settings
    ? erHelp.analysis_settings[key] || null
    : null;
}

function erAddHelpBlock(parent, title, text) {
  if (!text) return;
  const section = erEl("section", "erosion-pop-section");
  if (title) section.appendChild(erEl("h4", "", title));
  section.appendChild(erEl("p", "", text));
  parent.appendChild(section);
}

function erBuildHelpUi() {
  erTip = erEl("div", "erosion-tip");
  erTip.hidden = true;
  document.body.appendChild(erTip);

  erHelpScrim = erEl("div", "erosion-help-scrim");
  erHelpScrim.hidden = true;
  document.body.appendChild(erHelpScrim);
  erHelpScrim.addEventListener("click", erCloseHelp);

  erPopover = erEl("div", "erosion-popover");
  erPopover.hidden = true;
  erPopover.setAttribute("role", "dialog");
  erPopover.setAttribute("aria-modal", "false");
  erPopover.setAttribute("aria-labelledby", "erosion-popover-title");

  const head = erEl("div", "erosion-popover-head");
  erPopoverTitle = erEl("h3", "");
  erPopoverTitle.id = "erosion-popover-title";
  head.appendChild(erPopoverTitle);
  erPopoverCloseBtn = erEl("button", "erosion-drawer-close", "✕");
  erPopoverCloseBtn.type = "button";
  erPopoverCloseBtn.setAttribute("aria-label", "بستن راهنما");
  erPopoverCloseBtn.addEventListener("click", erCloseHelp);
  head.appendChild(erPopoverCloseBtn);
  erPopover.appendChild(head);

  erPopoverBody = erEl("div", "erosion-popover-body");
  erPopover.appendChild(erPopoverBody);
  document.body.appendChild(erPopover);

  document.addEventListener("click", (event) => {
    if (!erPopover || erPopover.hidden) return;
    if (erPopover.contains(event.target)) return;
    if (erPopoverAnchor && erPopoverAnchor.contains(event.target)) return;
    erCloseHelp();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && erPopover && !erPopover.hidden) {
      event.preventDefault();
      erCloseHelp();
    }
  });

  window.addEventListener("resize", erCloseHelp);
  window.addEventListener("scroll", () => {
    if (erPopover && !erPopover.hidden && erPopoverAnchor) erPositionHelp(erPopoverAnchor);
  }, { passive: true });

  if (erEls.unitsHelp) {
    erEls.unitsHelp.hidden = false;
    erEls.unitsHelp.addEventListener("click", () => {
      erOpenHelp(erEls.unitsHelp, (body) => erRenderUnitsHelp(body));
    });
  }
  if (erEls.generalHelp) {
    erEls.generalHelp.hidden = false;
    erEls.generalHelp.addEventListener("click", () => {
      erOpenHelp(erEls.generalHelp, (body) => erRenderGeneralHelp(body));
    });
  }
}

async function erLoadHelpPayload() {
  try {
    const payload = await py("erosion_get_help");
    if (payload && payload.features && payload.section_order) return payload;
  } catch (error) {
    // The tab keeps the old inline tooltips when help data is unavailable.
  }
  return null;
}

function erShowTip(anchor, text) {
  if (!erTip || !text) return;
  erTip.textContent = text;
  erTip.hidden = false;
  const rect = anchor.getBoundingClientRect();
  const width = erTip.offsetWidth;
  let left = rect.left + rect.width / 2 - width / 2;
  left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
  let top = rect.top - erTip.offsetHeight - 8;
  if (top < 8) top = rect.bottom + 8;
  erTip.style.left = `${left}px`;
  erTip.style.top = `${top}px`;
}

function erHideTip() {
  if (erTip) erTip.hidden = true;
}

function erInfoButton(kind, id, labelFa) {
  const button = erEl("button", "erosion-info", "?");
  button.type = "button";
  button.setAttribute("aria-label", `راهنمای ${labelFa}`);
  button.dataset.helpKind = kind;
  button.dataset.helpId = id;
  const item = kind === "feature" ? erHelpFeature(id)
    : kind === "analysis" ? erAnalysisHelp(id)
      : erHelpGroup(id);
  const short = item && item.short_fa ? item.short_fa : "";
  button.addEventListener("mouseenter", () => erShowTip(button, short));
  button.addEventListener("focus", () => erShowTip(button, short));
  button.addEventListener("mouseleave", erHideTip);
  button.addEventListener("blur", erHideTip);
  button.addEventListener("click", () => {
    erHideTip();
    erOpenHelp(button, kind === "feature"
      ? (body) => erRenderFeatureHelp(body, id)
      : kind === "analysis"
        ? (body) => erRenderAnalysisHelp(body, id)
        : (body) => erRenderGroupHelp(body, id));
  });
  return button;
}

function erPopChip(text, extraClass) {
  return erEl("span", "erosion-pop-chip" + (extraClass ? " " + extraClass : ""), text);
}

function erRenderFeatureHelp(body, name) {
  const item = erHelpFeature(name);
  if (!item) return "";
  const group = erHelpGroup(item.group);
  const meta = erEl("div", "erosion-pop-meta");
  if (group) meta.appendChild(erPopChip(group.title_fa));
  const unit = item.unit_info;
  const unitChip = unit ? `${item.unit} — ${unit.name_fa}` : item.unit;
  if (unitChip) meta.appendChild(erPopChip(unitChip, "erosion-pop-chip-unit"));
  body.appendChild(meta);

  if (unit) {
    const section = erEl("section", "erosion-pop-section");
    section.appendChild(erEl("h4", "", "واحد"));
    if (unit.meaning_fa) section.appendChild(erEl("p", "", unit.meaning_fa));
    if (unit.conversion_fa) section.appendChild(erEl("p", "", "تبدیل: " + unit.conversion_fa));
    if (unit.example_fa) section.appendChild(erEl("p", "", "مثال: " + unit.example_fa));
    body.appendChild(section);
  }

  for (const section of erHelp.section_order || []) {
    erAddHelpBlock(body, section.title_fa, item[section.key]);
  }

  if (unit && unit.note_fa) erAddHelpBlock(body, "نکتهٔ واحد", unit.note_fa);
  return item.label_fa || name;
}

function erRenderGroupHelp(body, groupId) {
  const group = erHelpGroup(groupId);
  if (!group) return "";
  erAddHelpBlock(body, "این گروه چیست؟", group.summary_fa);
  erAddHelpBlock(body, "منبع داده", group.source_fa);
  erAddHelpBlock(body, "جایگاه در مدل", group.model_note_fa);
  erAddHelpBlock(body, "نکته", group.tip_fa);
  return group.title_fa || groupId;
}

function erRenderAnalysisHelp(body, key) {
  const item = erAnalysisHelp(key);
  if (!item) return "";
  erAddHelpBlock(body, "این تنظیم چیست؟", item.meaning_fa);
  erAddHelpBlock(body, "واحد و مقدارها", item.values_fa);
  erAddHelpBlock(body, "چه اثری دارد؟", item.effect_fa);
  erAddHelpBlock(body, "نکته", item.note_fa);
  return item.title_fa || key;
}

function erRenderUnitsHelp(body) {
  const units = erHelp && erHelp.units ? erHelp.units : {};
  for (const unit of Object.values(units)) {
    const section = erEl("section", "erosion-pop-section erosion-pop-unit");
    section.appendChild(erEl("h4", "", `${unit.display} — ${unit.name_fa}`));
    if (unit.meaning_fa) section.appendChild(erEl("p", "", unit.meaning_fa));
    if (unit.conversion_fa) section.appendChild(erEl("p", "", "تبدیل: " + unit.conversion_fa));
    if (unit.example_fa) section.appendChild(erEl("p", "", "مثال: " + unit.example_fa));
    if (unit.note_fa) section.appendChild(erEl("p", "erosion-pop-note", unit.note_fa));
    body.appendChild(section);
  }
  return "راهنمای واحدها";
}

function erRenderGeneralHelp(body) {
  const notes = erHelp && Array.isArray(erHelp.general_notes) ? erHelp.general_notes : [];
  const list = erEl("ul", "erosion-pop-notes");
  for (const note of notes) list.appendChild(erEl("li", "", note));
  body.appendChild(list);
  return "نکات مهم";
}

function erPositionHelp(anchor) {
  if (!erPopover || window.matchMedia("(max-width: 720px)").matches) {
    erPopover.style.left = "";
    erPopover.style.top = "";
    return;
  }
  const rect = anchor.getBoundingClientRect();
  const width = erPopover.offsetWidth;
  const height = erPopover.offsetHeight;
  let left = rect.left + rect.width / 2 - width / 2;
  left = Math.max(12, Math.min(left, window.innerWidth - width - 12));
  let top = rect.bottom + 10;
  if (top + height > window.innerHeight - 12) {
    top = Math.max(12, rect.top - height - 10);
  }
  erPopover.style.left = `${left}px`;
  erPopover.style.top = `${top}px`;
}

function erOpenHelp(anchor, render) {
  if (!erPopover || !render) return;
  erPopoverReturn = document.activeElement;
  erPopoverAnchor = anchor;
  erHideTip();
  erPopoverBody.replaceChildren();
  const title = render(erPopoverBody) || "راهنما";
  erPopoverTitle.textContent = title;
  erPopover.hidden = false;
  if (erHelpScrim) erHelpScrim.hidden = false;
  erPositionHelp(anchor);
  erPopoverCloseBtn.focus();
}

function erCloseHelp() {
  if (!erPopover || erPopover.hidden) return;
  erPopover.hidden = true;
  if (erHelpScrim) erHelpScrim.hidden = true;
  const target = erPopoverReturn;
  erPopoverAnchor = null;
  erPopoverReturn = null;
  if (target && typeof target.focus === "function") target.focus();
}

// ---------------------------------------------------------------------- fields
function erBuildFields() {
  erEls.groups.replaceChildren();
  for (const group of erSpec.groups) {
    const fieldset = erEl("fieldset", "erosion-group");
    const legend = erEl("legend", "");
    legend.appendChild(erEl("span", "", group.label_fa));
    if (erHelpGroup(group.id)) legend.appendChild(erInfoButton("group", group.id, group.label_fa));
    fieldset.appendChild(legend);
    const grid = erEl("div", "erosion-group-grid");
    fieldset.appendChild(grid);
    for (const feature of erSpec.features.filter((item) => item.group === group.id)) {
      const field = erEl("div", "erosion-field");
      const label = erEl("label", "erosion-field-label");
      label.setAttribute("for", "er-input-" + feature.name);
      label.appendChild(erEl("span", "", feature.label_fa));
      if (erHelpFeature(feature.name)) {
        label.appendChild(erInfoButton("feature", feature.name, feature.label_fa));
      } else {
        const info = erEl("span", "erosion-info", "؟");
        info.title = feature.help_fa || "";
        info.setAttribute("aria-label", feature.help_fa || "راهنما");
        label.appendChild(info);
      }
      field.appendChild(label);

      const unitWrap = erEl("div", "input-unit");
      const input = document.createElement("input");
      input.type = "text";
      input.inputMode = "decimal";
      input.autocomplete = "off";
      input.id = "er-input-" + feature.name;
      input.dataset.feature = feature.name;
      input.setAttribute("aria-label", feature.label_fa);
      input.addEventListener("input", () => erValidateInputs(false));
      unitWrap.appendChild(input);
      const helpFeature = erHelpFeature(feature.name);
      unitWrap.appendChild(erEl("span", "unit", (helpFeature && helpFeature.unit) || feature.unit));
      field.appendChild(unitWrap);
      grid.appendChild(field);
    }
    erEls.groups.appendChild(fieldset);
  }
}

function erApplyTrainRanges(ranges) {
  if (!ranges) return;
  for (const feature of erSpec.features) {
    const pair = ranges[feature.name];
    const input = erInput(feature.name);
    if (!input || !pair) continue;
    const midpoint = (Number(pair[0]) + Number(pair[1])) / 2;
    input.placeholder = erFormatNumber(midpoint);
  }
}

// -------------------------------------------------------------------- validation
function erReadValues() {
  const values = {};
  const errors = [];
  const warnings = [];
  const errorNames = new Set();
  const warnNames = new Set();
  const ranges = (erStatus && erStatus.train_ranges) || null;

  for (const feature of erSpec.features) {
    const input = erInput(feature.name);
    const raw = input ? input.value.trim() : "";
    if (!raw) {
      errors.push(`«${feature.label_fa}» خالی است.`);
      errorNames.add(feature.name);
      continue;
    }
    const text = erNormalizeNumber(raw);
    const number = Number(text);
    if (!text || !Number.isFinite(number)) {
      errors.push(`«${feature.label_fa}» باید عدد باشد.`);
      errorNames.add(feature.name);
      continue;
    }
    if (feature.min !== null && feature.min !== undefined) {
      const below = feature.exclusive_min ? number <= feature.min : number < feature.min;
      if (below) {
        errors.push(`«${feature.label_fa}» باید ${feature.exclusive_min ? "بزرگ‌تر از" : "حداقل"} ${feature.min} باشد.`);
        errorNames.add(feature.name);
        continue;
      }
    }
    if (feature.max !== null && feature.max !== undefined && number > feature.max) {
      errors.push(`«${feature.label_fa}» نباید بیشتر از ${feature.max} باشد.`);
      errorNames.add(feature.name);
      continue;
    }
    values[feature.name] = number;
    if (ranges && ranges[feature.name]) {
      const low = Number(ranges[feature.name][0]);
      const high = Number(ranges[feature.name][1]);
      if (number < low || number > high) {
        warnNames.add(feature.name);
        warnings.push(`${feature.label_fa}: خارج از بازهٔ آموزش (${erFormatNumber(low)} تا ${erFormatNumber(high)}).`);
      }
    }
  }

  if (!errors.length) {
    const texture = (values.clay || 0) + (values.sand || 0) + (values.silt || 0);
    if (Math.abs(texture - 1000) > 50) {
      warnings.push(`جمع رس، شن و سیلت ${erFormatNumber(texture)} است و باید نزدیک 1000 باشد.`);
    }
    if (values.wind_p95 < values.wind_mean) {
      warnings.push("صدک ۹۵ باد از میانگین سرعت باد کمتر است.");
    }
    if (values.wind_frac_gt8 > values.wind_frac_gt6) {
      warnings.push("کسر ساعت‌های بالای ۸ متر بر ثانیه از کسر بالای ۶ بیشتر است.");
    }
  }

  const strictOut = !!erSettings.strict_range && warnNames.size > 0 && !errors.length;
  if (strictOut) {
    for (const name of warnNames) {
      const feature = erSpec.features.find((item) => item.name === name);
      errors.push(`«${feature.label_fa}» خارج از بازهٔ آموزش است و حالت سخت‌گیرانه فعال است.`);
      errorNames.add(name);
    }
  }

  return { values, errors, warnings, errorNames, warnNames };
}

function erValidateInputs(show) {
  if (!erSpec) return { values: {}, errors: [], warnings: [] };
  if (show) erShowValidation = true;
  const result = erReadValues();

  for (const feature of erSpec.features) {
    const input = erInput(feature.name);
    if (!input) continue;
    const invalid = result.errorNames.has(feature.name)
      && (erShowValidation || input.value.trim() !== "");
    if (invalid) {
      input.setAttribute("aria-invalid", "true");
    } else {
      input.removeAttribute("aria-invalid");
    }
    const warn = result.warnNames.has(feature.name)
      && (erShowValidation || input.value.trim() !== "");
    if (warn) {
      input.dataset.warn = "true";
    } else {
      delete input.dataset.warn;
    }
  }

  const ready = !!(erStatus && erStatus.ready);
  erEls.predictBtn.disabled = !ready || erBusy || result.errors.length > 0;

  if (erShowValidation) {
    if (result.errors.length) {
      erEls.inputFeedback.textContent = "خطا: " + result.errors.join(" ");
      erEls.inputFeedback.dataset.kind = "error";
    } else if (result.warnings.length) {
      erEls.inputFeedback.textContent = "هشدار: " + result.warnings.join(" ");
      erEls.inputFeedback.dataset.kind = "warn";
    } else {
      erEls.inputFeedback.textContent = "ورودی‌ها معتبرند.";
      erEls.inputFeedback.dataset.kind = "ok";
    }
  } else {
    erEls.inputFeedback.textContent = "";
    delete erEls.inputFeedback.dataset.kind;
  }
  return result;
}

// --------------------------------------------------------------------- path/sha
async function erValidatePath(silent) {
  const path = erEls.path.value.trim();
  const token = ++erValidateSeq;
  erPathValid = false;
  erEls.loadBtn.disabled = true;

  if (!path) {
    erSetPathFeedback("مسیر فایل مدل را وارد کنید.", "warn");
    erEls.shaBtn.disabled = true;
    erEls.shaValue.textContent = "";
    return;
  }

  if (!silent) erSetPathFeedback("در حال بررسی مسیر…", "info");
  try {
    const result = await py("erosion_validate_path", path);
    if (token !== erValidateSeq) return;
    erPathValid = !!result.ok;
    if (result.ok) {
      erSetPathFeedback(`مسیر معتبر است — حجم فایل: ${result.size_text}`, "ok");
      erEls.shaBtn.disabled = false;
    } else {
      erSetPathFeedback(result.message_fa || "مسیر معتبر نیست.", "error");
      erEls.shaBtn.disabled = true;
      erEls.shaValue.textContent = "";
    }
  } catch (error) {
    if (token !== erValidateSeq) return;
    erSetPathFeedback("بررسی مسیر ناموفق بود: " + error.message, "error");
    erEls.shaBtn.disabled = true;
  } finally {
    if (token === erValidateSeq) {
      const loading = erStatus && erStatus.state === "loading";
      erEls.loadBtn.disabled = !erPathValid || loading || erBusy;
    }
  }
}

async function erComputeSha() {
  if (!erPathValid) return;
  erEls.shaBtn.disabled = true;
  erEls.shaValue.textContent = "در حال محاسبه…";
  try {
    const result = await py("erosion_sha256", erEls.path.value.trim());
    if (!result.ok) {
      erEls.shaValue.textContent = "";
      erSetStatusLine(result.message_fa || "محاسبهٔ SHA-256 ناموفق بود.", "error");
      return;
    }
    erEls.shaValue.textContent = result.sha256;
    erSetStatusLine(result.message_fa, "ok");
  } catch (error) {
    erEls.shaValue.textContent = "";
    erSetStatusLine("محاسبهٔ SHA-256 ناموفق بود: " + error.message, "error");
  } finally {
    erEls.shaBtn.disabled = !erPathValid;
  }
}

// ----------------------------------------------------------------------- status
function erBadgeLabel(state) {
  return ER_STATE_FA[state] || state || "نامشخص";
}

function erApplyStatus(status) {
  if (!status) return;
  if (!erSpec) {
    erStatus = status;
    return;
  }
  erStatus = status;
  erSettings.variant = status.variant || erSettings.variant;
  if (status.variant) erEls.variant.value = status.variant;
  if (status.path && !erEls.path.value.trim()) erEls.path.value = status.path;

  const state = status.state || "not_loaded";
  erEls.badge.dataset.state = state;
  erEls.badge.textContent = erBadgeLabel(state);
  erEls.loadTime.textContent = status.load_seconds
    ? `زمان لود: ${Number(status.load_seconds).toFixed(3)} ثانیه`
    : "";
  erSetStatusLine(status.message_fa || "", state === "ready" ? "ok" : state === "error" ? "error" : "info");

  const loaded = !!status.loaded || state === "ready";
  const loading = state === "loading";
  erEls.unloadBtn.disabled = !loaded || loading;
  erEls.healthBtn.disabled = !loaded || loading;
  erEls.loadBtn.disabled = !erPathValid || loading || erBusy;
  erEls.sampleBtn.disabled = !status.train_ranges;

  if (status.sha256) erEls.shaValue.textContent = status.sha256;
  if (status.train_ranges) erApplyTrainRanges(status.train_ranges);
  if (status.health) erRenderHealth(status.health);

  if (state === "ready") {
    erEls.modelbarHint.textContent = `مدل آماده است (${status.variant_label_fa || ""}).`;
    if (!erModelBarAutoCollapsed) {
      erModelBarAutoCollapsed = true;
      erEls.modelbar.open = false;
    }
  } else if (state === "loading") {
    erEls.modelbarHint.textContent = "در حال لود مدل…";
    erEls.modelbar.open = true;
  } else if (state === "error") {
    erEls.modelbarHint.textContent = "لود یا بررسی مدل خطا دارد.";
  } else {
    erEls.modelbarHint.textContent = "برای شروع، مدل را لود کنید.";
  }

  erValidateInputs(false);
  document.dispatchEvent(new CustomEvent("erosion-status", { detail: status }));
}

function erRenderHealth(health) {
  erEls.health.hidden = false;
  erEls.health.replaceChildren();
  const checks = Array.isArray(health.checks) ? health.checks : [];
  const title = erEl("h3", "", health.status === "ready" ? "بررسی سلامت مدل: آماده" : "بررسی سلامت مدل: خطا");
  erEls.health.appendChild(title);
  const list = erEl("ul", "erosion-health-list");
  for (const check of checks) {
    const row = erEl("li", "erosion-health-row");
    row.dataset.level = check.level || "info";
    let icon = "✓";
    if (check.level === "info") icon = "ℹ";
    else if (!check.ok && check.level === "warn") icon = "⚠";
    else if (!check.ok) icon = "✗";
    row.appendChild(erEl("span", "erosion-health-icon", icon));
    row.appendChild(erEl("span", "erosion-health-label", check.label_fa || ""));
    row.appendChild(erEl("span", "erosion-health-detail", check.detail_fa || ""));
    list.appendChild(row);
  }
  erEls.health.appendChild(list);
}

// ----------------------------------------------------------------------- legend
function erBuildLegend() {
  erEls.legend.replaceChildren();
  const bar = erEl("div", "erosion-legend-bar");
  const stops = erSpec.gradient
    .map((point) => `${point.color} ${Number(point.t) * 100}%`)
    .join(", ");
  bar.style.background = `linear-gradient(to left, ${stops})`;
  erEls.legend.appendChild(bar);

  const labels = erEl("div", "erosion-legend-labels");
  erSpec.class_names_fa.forEach((name, index) => {
    const item = erEl("span");
    const dot = erEl("span", "erosion-legend-dot");
    dot.style.background = erSpec.class_colors[index];
    item.appendChild(dot);
    item.appendChild(document.createTextNode(`${index} ${name}`));
    labels.appendChild(item);
  });
  erEls.legend.appendChild(labels);
}

// ------------------------------------------------------------------------ tile
/**
 * Fill one reusable risk cell. `cell` = {id, lat, lon, cell_size_deg, result}.
 * The same function will render every cell of the future map grid.
 */
function renderRiskCell(element, cell) {
  const result = cell && cell.result ? cell.result : null;
  element.classList.add("erosion-cell");
  element.replaceChildren();
  if (!result || !result.ok) {
    element.style.setProperty("--cell-color", "#2b2d31");
    element.appendChild(erEl("div", "erosion-cell-fill", "بدون نتیجه"));
    return;
  }

  element.style.setProperty("--cell-color", result.color || "#2b2d31");
  const t = Number(result.risk_t);
  element.style.color = t >= 0.30 && t <= 0.62 ? "#221d05" : "#ffffff";
  element.dataset.classIndex = String(result.pred_class);
  element.setAttribute("role", "gridcell");
  element.setAttribute("aria-label", `کلاس ${result.pred_class} — ${result.pred_name_fa}`);
  element.title = [
    `کلاس ${result.pred_class} — ${result.pred_name_fa}`,
    `احتمال: ${(Number(result.confidence) * 100).toFixed(1)}%`,
    result.range_text_fa,
    "برای جزئیات کلیک کنید",
  ].join("\n");

  const fill = erEl("div", "erosion-cell-fill");
  fill.appendChild(erEl("span", "erosion-cell-class", `کلاس ${result.pred_class}`));
  fill.appendChild(erEl("span", "erosion-cell-name", result.pred_name_fa));
  element.appendChild(fill);

  if (result.extrapolation) {
    const badge = erEl("span", "erosion-cell-badge", "خارج از بازه آموزش");
    element.appendChild(badge);
  }
}

function erShowCell(result) {
  const cell = { id: "manual", lat: null, lon: null, cell_size_deg: 0.05, result };
  erLastCell = cell;
  erEls.placeholder.hidden = true;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "erosion-cell";
  renderRiskCell(button, cell);
  button.addEventListener("click", () => erOpenDrawer(cell));
  erEls.cellHost.replaceChildren(button);
}

// ---------------------------------------------------------------------- drawer
function erMetricRow(label, value) {
  const row = erEl("div", "erosion-metric-row");
  row.appendChild(erEl("span", "", label));
  row.appendChild(erEl("span", "", value));
  return row;
}

function erOpenDrawer(cell) {
  const result = cell && cell.result;
  if (!result) return;
  erCloseHelp();
  erLastFocus = document.activeElement;
  erEls.drawerBody.replaceChildren();

  if (!result.ok) {
    const section = erEl("section", "erosion-drawer-section");
    section.appendChild(erEl("h3", "", "این مربع نتیجهٔ پیش‌بینی ندارد"));
    section.appendChild(erEl("p", "erosion-drawer-muted", result.message_fa || "دادهٔ کافی برای این مربع به دست نیامد."));
    if (result.warnings_fa && result.warnings_fa.length) {
      const list = erEl("ul", "erosion-warnings");
      for (const warning of result.warnings_fa) list.appendChild(erEl("li", "", warning));
      section.appendChild(list);
    }
    erEls.drawerBody.appendChild(section);
    if (cell.extra) cell.extra(erEls.drawerBody);
    erEls.drawer.hidden = false;
    erEls.scrim.hidden = false;
    erEls.drawerClose.focus();
    return;
  }

  const classSection = erEl("section", "erosion-drawer-section");
  const classRow = erEl("div", "erosion-drawer-class");
  const swatch = erEl("span", "erosion-swatch");
  swatch.style.background = result.color;
  classRow.appendChild(swatch);
  classRow.appendChild(document.createTextNode(`کلاس ${result.pred_class} — ${result.pred_name_fa}`));
  classSection.appendChild(classRow);
  classSection.appendChild(erEl("p", "erosion-drawer-muted", result.range_text_fa));
  erEls.drawerBody.appendChild(classSection);

  const metricSection = erEl("section", "erosion-drawer-section");
  metricSection.appendChild(erMetricRow("اطمینان پیش‌بینی", `${(Number(result.confidence) * 100).toFixed(1)}%`));
  metricSection.appendChild(erMetricRow("کلاس انتظاری (0 تا 3)", Number(result.expected_class).toFixed(3)));
  metricSection.appendChild(erMetricRow("شاخص ریسک t", Number(result.risk_t).toFixed(3)));
  erEls.drawerBody.appendChild(metricSection);

  const probabilitySection = erEl("section", "erosion-drawer-section");
  probabilitySection.appendChild(erEl("h3", "", "احتمال کلاس‌ها"));
  erSpec.class_names_fa.forEach((name, index) => {
    const probability = Number(result.probabilities[index] || 0);
    const row = erEl("div", "erosion-prob");
    row.appendChild(erEl("span", "", `${index} ${name}`));
    const track = erEl("div", "erosion-prob-track");
    const fill = erEl("div", "erosion-prob-fill");
    fill.style.width = `${Math.max(0, Math.min(100, probability * 100))}%`;
    fill.style.background = erSpec.class_colors[index];
    track.appendChild(fill);
    row.appendChild(track);
    row.appendChild(erEl("span", "erosion-prob-value", `${(probability * 100).toFixed(1)}%`));
    probabilitySection.appendChild(row);
  });
  erEls.drawerBody.appendChild(probabilitySection);

  const warningSection = erEl("section", "erosion-drawer-section");
  warningSection.appendChild(erEl("h3", "", "هشدارها"));
  if (result.warnings_fa && result.warnings_fa.length) {
    const list = erEl("ul", "erosion-warnings");
    for (const warning of result.warnings_fa) list.appendChild(erEl("li", "", warning));
    warningSection.appendChild(list);
  } else {
    warningSection.appendChild(erEl("p", "erosion-drawer-muted", "هشداری ثبت نشد."));
  }
  erEls.drawerBody.appendChild(warningSection);

  const echoSection = erEl("section", "erosion-drawer-section");
  const details = erEl("details", "erosion-echo");
  details.appendChild(erEl("summary", "", "ورودی‌های استفاده‌شده"));
  const table = erEl("table");
  for (const feature of erSpec.features) {
    const value = erLastInputs ? erLastInputs[feature.name] : undefined;
    if (value === undefined) continue;
    const row = erEl("tr");
    const labelCell = erEl("td", "", feature.label_fa);
    if (erHelpFeature(feature.name)) {
      labelCell.appendChild(erInfoButton("feature", feature.name, feature.label_fa));
    }
    row.appendChild(labelCell);
    row.appendChild(erEl("td", "", `${erFormatNumber(value)} ${feature.unit}`));
    table.appendChild(row);
  }
  details.appendChild(table);
  echoSection.appendChild(details);
  erEls.drawerBody.appendChild(echoSection);

  if (cell.extra) cell.extra(erEls.drawerBody);

  erEls.drawer.hidden = false;
  erEls.scrim.hidden = false;
  erEls.drawerClose.focus();
}

function erCloseDrawer() {
  if (erEls.drawer.hidden) return;
  erEls.drawer.hidden = true;
  erEls.scrim.hidden = true;
  if (erLastFocus && typeof erLastFocus.focus === "function") erLastFocus.focus();
}

// ------------------------------------------------------------------ prediction
async function erPredict(event) {
  if (event) event.preventDefault();
  if (erBusy) return;

  const validation = erValidateInputs(true);
  if (!erStatus || !erStatus.ready) {
    erSetPredictStatus("مدل هنوز آماده نیست.", "error");
    return;
  }
  if (validation.errors.length) {
    erSetPredictStatus("ورودی‌ها معتبر نیستند؛ خطاها را برطرف کنید.", "error");
    return;
  }

  erBusy = true;
  erEls.predictBtn.disabled = true;
  erEls.loadBtn.disabled = true;
  erSetPredictStatus("در حال پیش‌بینی…", "info");
  try {
    const response = await py("erosion_predict", [validation.values]);
    if (!response || !response.ok) {
      erSetPredictStatus((response && response.message_fa) || "پیش‌بینی ناموفق بود.", "error");
      return;
    }
    const result = response.results && response.results[0];
    if (!result || !result.ok) {
      const errors = (result && result.errors_fa) || ["پیش‌بینی انجام نشد."];
      erSetPredictStatus("خطا: " + errors.join(" "), "error");
      return;
    }
    erLastInputs = validation.values;
    erShowCell(result);
    const warningCount = (result.warnings_fa || []).length;
    erSetPredictStatus(
      warningCount
        ? "پیش‌بینی انجام شد؛ هشدارها را در جزئیات ببینید."
        : "پیش‌بینی انجام شد. برای جزئیات روی مربع کلیک کنید.",
      warningCount ? "warn" : "ok",
    );
  } catch (error) {
    erSetPredictStatus("خطای غیرمنتظره: " + error.message, "error");
  } finally {
    erBusy = false;
    erValidateInputs(false);
    erEls.loadBtn.disabled = !erPathValid || (erStatus && erStatus.state === "loading");
  }
}

function erFillSample() {
  if (!erStatus || !erStatus.train_ranges) {
    erSetPredictStatus("اول مدل را لود کنید تا بازهٔ آموزش مشخص شود.", "error");
    return;
  }
  const mids = {};
  for (const feature of erSpec.features) {
    const pair = erStatus.train_ranges[feature.name];
    if (!pair) continue;
    mids[feature.name] = (Number(pair[0]) + Number(pair[1])) / 2;
  }

  // Keep the three texture values consistent: rescale them to sum to 1000.
  const textureKeys = ["clay", "sand", "silt"];
  const textureSum = textureKeys.reduce((total, key) => total + (mids[key] || 0), 0);
  if (textureSum > 0) {
    for (const key of textureKeys) mids[key] = (mids[key] * 1000) / textureSum;
  }
  // Keep the wind statistics ordered so the example triggers no soft warnings.
  if (mids.wind_mean !== undefined && mids.wind_p95 !== undefined) {
    mids.wind_p95 = Math.max(mids.wind_p95, mids.wind_mean);
  }
  if (mids.wind_frac_gt6 !== undefined && mids.wind_frac_gt8 !== undefined) {
    mids.wind_frac_gt8 = Math.min(mids.wind_frac_gt8, mids.wind_frac_gt6);
  }

  for (const feature of erSpec.features) {
    const input = erInput(feature.name);
    if (!input || mids[feature.name] === undefined) continue;
    input.value = erFormatNumber(mids[feature.name]);
  }
  erSetPredictStatus("مقادیر نمونه (وسط بازهٔ آموزش) پر شد؛ این دادهٔ آزمایشی است و واقعی نیست.", "warn");
  erValidateInputs(true);
}

function erClearInputs() {
  for (const feature of erSpec.features) {
    const input = erInput(feature.name);
    if (!input) continue;
    input.value = "";
    input.removeAttribute("aria-invalid");
    delete input.dataset.warn;
  }
  erEls.inputFeedback.textContent = "";
  delete erEls.inputFeedback.dataset.kind;
  erSetPredictStatus("", "");
  erEls.cellHost.replaceChildren();
  erEls.placeholder.hidden = false;
  erLastCell = null;
  erLastInputs = null;
  erCloseDrawer();
  erValidateInputs(false);
}

// -------------------------------------------------------------------- bindings
function erBindEvents() {
  erEls.path.addEventListener("input", () => {
    clearTimeout(erEls.path._timer);
    erEls.path._timer = setTimeout(() => erValidatePath(false), 350);
  });

  erEls.browse.addEventListener("click", async () => {
    try {
      const result = await py("erosion_browse");
      if (result && result.ok && result.path) {
        erEls.path.value = result.path;
        erValidatePath(false);
      } else if (result && result.message_fa) {
        erSetStatusLine(result.message_fa, "warn");
      }
    } catch (error) {
      erSetStatusLine("انتخاب فایل ناموفق بود؛ مسیر را دستی وارد کنید.", "warn");
    }
  });

  erEls.shaBtn.addEventListener("click", erComputeSha);

  erEls.loadBtn.addEventListener("click", async () => {
    if (!erPathValid) return;
    erEls.loadBtn.disabled = true;
    erSetStatusLine("در حال ارسال درخواست لود…", "info");
    try {
      const result = await py("erosion_load", erEls.path.value.trim(), erEls.variant.value);
      if (result && result.message_fa) erSetStatusLine(result.message_fa, result.ok ? "info" : "error");
      if (!result || !result.ok) erEls.loadBtn.disabled = !erPathValid;
    } catch (error) {
      erSetStatusLine("درخواست لود ناموفق بود: " + error.message, "error");
      erEls.loadBtn.disabled = false;
    }
  });

  erEls.unloadBtn.addEventListener("click", async () => {
    try {
      await py("erosion_unload");
    } catch (error) {
      erSetStatusLine("حذف مدل ناموفق بود: " + error.message, "error");
    }
  });

  erEls.healthBtn.addEventListener("click", async () => {
    try {
      const health = await py("erosion_health");
      if (health) erRenderHealth(health);
    } catch (error) {
      erSetStatusLine("بررسی مدل ناموفق بود: " + error.message, "error");
    }
  });

  erEls.variant.addEventListener("change", async () => {
    await erSaveSettings({ variant: erEls.variant.value });
    erSetStatusLine("نوع مدل ذخیره شد؛ برای اعمال، دوباره لود کنید.", "warn");
  });

  erEls.colorMode.addEventListener("change", async () => {
    await erSaveSettings({ color_mode: erEls.colorMode.value });
    if (erLastInputs && erStatus && erStatus.ready) {
      const response = await py("erosion_predict", [erLastInputs]);
      const result = response && response.ok && response.results && response.results[0];
      if (result && result.ok) {
        erShowCell(result);
        erLastCell.result = result;
      }
    }
  });

  erEls.autoLoad.addEventListener("change", () => {
    erSaveSettings({ auto_load_on_start: erEls.autoLoad.checked });
  });

  erEls.strictRange.addEventListener("change", async () => {
    await erSaveSettings({ strict_range: erEls.strictRange.checked });
    erValidateInputs(true);
  });

  erEls.copyName.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(erSpec.model_file_name);
      erSetStatusLine("نام فایل کپی شد.", "ok");
    } catch (error) {
      erSetStatusLine("کپی خودکار ممکن نشد؛ نام فایل را دستی انتخاب کنید.", "warn");
    }
  });

  erEls.composer.addEventListener("submit", erPredict);
  erEls.sampleBtn.addEventListener("click", erFillSample);
  erEls.clearBtn.addEventListener("click", erClearInputs);

  erEls.collapseBtn.addEventListener("click", () => {
    const collapsed = erEls.composer.classList.toggle("is-collapsed");
    erEls.collapseBtn.textContent = collapsed ? "باز کردن" : "جمع کردن";
    erEls.collapseBtn.setAttribute("aria-expanded", String(!collapsed));
  });

  erEls.drawerClose.addEventListener("click", erCloseDrawer);
  erEls.scrim.addEventListener("click", erCloseDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") erCloseDrawer();
  });
}

// ------------------------------------------------------------------------ init
(async () => {
  try {
    erSpec = await py("erosion_get_spec");
    erStatus = await py("erosion_get_status");
    erSettings = erSpec.settings || {};
    erHelp = await erLoadHelpPayload();
    if (erHelp) erBuildHelpUi();
    erBuildModelBar();
    erBuildFields();
    erBuildLegend();
    erBindEvents();
    erApplyStatus(erStatus || erSpec.status);
    erValidateInputs(false);
    document.dispatchEvent(new CustomEvent("erosion-ready", {
      detail: { spec: erSpec, status: erStatus, settings: erSettings },
    }));
  } catch (error) {
    erSetStatusLine("راه‌اندازی تب فرسایش بادی ناموفق بود: " + error.message, "error");
  }
})();

on("erosion_status", erApplyStatus);
