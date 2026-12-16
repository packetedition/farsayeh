/* Land analysis sub-tab: parcel form, map, streamed results, summary, export. */

const erMapEls = {
  panel: document.getElementById("panel-erosion"),
  manualTab: document.getElementById("erosion-subtab-manual"),
  analysisTab: document.getElementById("erosion-subtab-analysis"),
  manual: document.getElementById("erosion-sub-manual"),
  analysis: document.getElementById("erosion-sub-analysis"),
  modeRect: document.getElementById("erosion-mode-rect"),
  modePoly: document.getElementById("erosion-mode-poly"),
  vertices: document.getElementById("erosion-vertices"),
  vertexFeedback: document.getElementById("erosion-vertex-feedback"),
  swap: document.getElementById("erosion-swap-btn"),
  order: document.getElementById("erosion-order-btn"),
  undo: document.getElementById("erosion-undo-vertex"),
  clear: document.getElementById("erosion-clear-vertices"),
  parcelInfo: document.getElementById("erosion-parcel-info"),
  sizeSelect: document.getElementById("erosion-size-select"),
  customField: document.getElementById("erosion-custom-size-field"),
  customSize: document.getElementById("erosion-custom-size"),
  partsField: document.getElementById("erosion-n-parts-field"),
  parts: document.getElementById("erosion-n-parts"),
  year: document.getElementById("erosion-year"),
  inclusion: document.getElementById("erosion-inclusion"),
  sizeLine: document.getElementById("erosion-size-line"),
  yearNote: document.getElementById("erosion-year-note"),
  estimateBtn: document.getElementById("erosion-estimate-btn"),
  startBtn: document.getElementById("erosion-start-btn"),
  cancelBtn: document.getElementById("erosion-cancel-btn"),
  estimate: document.getElementById("erosion-estimate"),
  scaleBox: document.getElementById("erosion-scale-box"),
  scaleNotes: document.getElementById("erosion-scale-notes"),
  status: document.getElementById("erosion-analysis-status"),
  progress: document.getElementById("erosion-progress"),
  chips: document.getElementById("erosion-stage-chips"),
  progressFill: document.getElementById("erosion-progress-fill"),
  progressCount: document.getElementById("erosion-progress-count"),
  progressTime: document.getElementById("erosion-progress-time"),
  demoBadge: document.getElementById("erosion-demo-badge"),
  map: document.getElementById("erosion-map"),
  fallback: document.getElementById("erosion-map-fallback"),
  svg: document.getElementById("erosion-map-svg"),
  basemap: document.getElementById("erosion-basemap-toggle"),
  mapStatus: document.getElementById("erosion-map-status"),
  legend: document.getElementById("erosion-map-legend"),
  summary: document.getElementById("erosion-summary"),
  summaryBody: document.getElementById("erosion-summary-body"),
  exportCsv: document.getElementById("erosion-export-csv"),
  exportGeo: document.getElementById("erosion-export-geojson"),
  exportStatus: document.getElementById("erosion-export-status"),
};

const erMapState = {
  spec: null,
  ready: false,
  engine: null,
  mode: "rectangle2",
  rawVertices: [],
  parcel: null,
  bboxDeg: null,
  valid: false,
  suggestedVertices: null,
  year: null,
  sizeMode: "",
  runId: null,
  starting: false,
  active: false,
  processed: 0,
  colored: 0,
  totalCells: 0,
  startedAt: 0,
  timer: null,
  cells: {},
  gridById: {},
  buffer: [],
  stageState: {},
  refreshTimer: null,
  saveTimer: null,
  refreshSeq: 0,
  summary: null,
};

const erMapStages = {
  grid: "شبکه",
  weather: "باد و رطوبت",
  soil: "خاک",
  predict: "پیش‌بینی",
};

const ER_MAP_TOOLTIP_MAX = 1500;

// ------------------------------------------------------------------ helpers
function erMapSetStatus(message, kind) {
  erMapEls.status.textContent = message || "";
  erMapEls.status.dataset.kind = kind || "";
}

function erMapSetExportStatus(message, kind) {
  erMapEls.exportStatus.textContent = message || "";
  erMapEls.exportStatus.dataset.kind = kind || "";
}

function erMapSetMapStatus(message) {
  erMapEls.mapStatus.textContent = message || "";
}

function erMapNumber(value) {
  const text = erNormalizeNumber(value);
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

function erMapFormatVertex(point) {
  return `${Number(point[0]).toFixed(6)}, ${Number(point[1]).toFixed(6)}`;
}

function erMapVerticesText(points) {
  return points.map(erMapFormatVertex).join("\n");
}

function erMapReadPoints() {
  return erMapState.rawVertices.map((point) => [point[0], point[1]]);
}

function erMapModelReady() {
  return !!(erStatus && erStatus.ready);
}

function erMapSetStartEnabled() {
  if (!erMapEls.startBtn) return;
  erMapEls.startBtn.disabled = !erMapState.valid || !erMapModelReady() || erMapState.active
    || erMapState.starting;
}

function erMapStageChip(name, active, text) {
  const chip = erEl("span", "erosion-stage-chip");
  chip.dataset.stage = name;
  chip.dataset.state = active ? "active" : "pending";
  chip.appendChild(erEl("span", "erosion-stage-name", erMapStages[name]));
  chip.appendChild(erEl("span", "erosion-stage-text", text || "در انتظار"));
  erMapEls.chips.appendChild(chip);
}

function erMapBuildChips() {
  erMapEls.chips.replaceChildren();
  erMapStageChip("grid", true, "در حال ساخت");
  erMapStageChip("weather", false, "در انتظار");
  erMapStageChip("soil", false, "در انتظار");
  erMapStageChip("predict", false, "در انتظار");
}

function erMapUpdateChip(name, state, text) {
  const chip = erMapEls.chips.querySelector(`[data-stage="${name}"]`);
  if (!chip) return;
  chip.dataset.state = state;
  chip.querySelector(".erosion-stage-text").textContent = text || "";
}

function erMapResetProgress() {
  erMapState.processed = 0;
  erMapState.colored = 0;
  erMapState.totalCells = 0;
  erMapState.stageState = { grid: "active", weather: "pending", soil: "pending", predict: "pending" };
  erMapEls.progress.hidden = false;
  erMapEls.progress.classList.add("is-indeterminate");
  erMapEls.progressFill.style.width = "0%";
  erMapEls.progressCount.textContent = "۰ از ۰ مربع رنگی شد";
  erMapEls.progressTime.textContent = "۰ ثانیه";
  erMapEls.demoBadge.hidden = true;
  erMapEls.cancelBtn.hidden = false;
  erMapBuildChips();
}

function erMapUpdateProgress() {
  const total = erMapState.totalCells;
  const done = erMapState.processed;
  erMapEls.progressCount.textContent = `${erMapState.colored} از ${total} مربع رنگی شد`;
  const ratio = total ? Math.min(1, done / total) : 0;
  erMapEls.progressFill.style.width = `${(ratio * 100).toFixed(1)}%`;
  erMapEls.progress.classList.toggle("is-indeterminate", !total && erMapState.active);
}

function erMapElapsedText() {
  if (!erMapState.startedAt) return "۰ ثانیه";
  const seconds = Math.max(0, Math.round((Date.now() - erMapState.startedAt) / 1000));
  if (seconds < 60) return `${seconds} ثانیه`;
  return `${Math.floor(seconds / 60)} دقیقه و ${seconds % 60} ثانیه`;
}

function erMapStartTimer() {
  erMapStopTimer();
  erMapEls.progressTime.textContent = "۰ ثانیه";
  erMapState.timer = setInterval(() => {
    erMapEls.progressTime.textContent = erMapElapsedText();
  }, 1000);
}

function erMapStopTimer() {
  if (erMapState.timer) clearInterval(erMapState.timer);
  erMapState.timer = null;
}

function erMapSetActive(active) {
  erMapState.active = active;
  erMapEls.cancelBtn.hidden = !active;
  erMapEls.startBtn.hidden = active;
  erMapSetStartEnabled();
  if (!active) erMapStopTimer();
}

// -------------------------------------------------------------- leaflet load
let erMapLeafletPromise = null;

function erMapLoadLeaflet() {
  if (window.L) return Promise.resolve(true);
  if (erMapLeafletPromise) return erMapLeafletPromise;
  erMapLeafletPromise = new Promise((resolve) => {
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      resolve(ok);
    };
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
    document.head.appendChild(link);
    const script = document.createElement("script");
    script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
    script.async = true;
    script.onload = () => finish(!!window.L);
    script.onerror = () => finish(false);
    setTimeout(() => finish(!!window.L), 6000);
    document.head.appendChild(script);
  });
  return erMapLeafletPromise;
}

// ------------------------------------------------------------ leaflet engine
function erMapLeafletEngine() {
  const map = window.L.map(erMapEls.map, {
    zoomControl: true,
    attributionControl: true,
    preferCanvas: false,
  });
  const region = (erMapState.analysis && erMapState.analysis.region) || [45.5, 30.5, 61.5, 36.0];
  map.setView([(region[1] + region[3]) / 2, (region[0] + region[2]) / 2], 5);
  window.L.control.scale({ imperial: false, position: "bottomright" }).addTo(map);

  const svgRenderer = window.L.svg({ padding: 0.4 });
  const canvasRenderer = window.L.canvas({ padding: 0.4 });
  const cellLayer = window.L.layerGroup().addTo(map);
  const parcelLayer = window.L.layerGroup().addTo(map);
  const vertexLayer = window.L.layerGroup().addTo(map);
  let tileLayer = null;
  let canvas = false;
  const layers = {};
  let dragHandler = null;

  function styleFor(result) {
    if (!result) {
      return { color: "#15171a", weight: 0.7, fillColor: "#3b3f45", fillOpacity: 0.55 };
    }
    if (result.status !== "ok") {
      return {
        color: "#d0a24c",
        weight: 1.2,
        dashArray: "4 3",
        fillColor: "#2b2d31",
        fillOpacity: 0.82,
      };
    }
    return {
      color: "#15171a",
      weight: 0.7,
      fillColor: result.color || "#3b3f45",
      fillOpacity: 0.88,
    };
  }

  function tooltipFor(result) {
    if (!result) return "در انتظار نتیجه";
    if (result.status !== "ok") return result.message_fa || "دادهٔ این مربع کامل نشد.";
    const confidence = Number(result.confidence);
    const percent = Number.isFinite(confidence) ? `${(confidence * 100).toFixed(1)}%` : "—";
    return `کلاس ${result.pred_class} — ${result.pred_name_fa}\nاطمینان: ${percent}`;
  }

  function applyCell(layer, result) {
    layer.setStyle(styleFor(result));
    layer.unbindTooltip();
    layer.bindTooltip(tooltipFor(result), {
      sticky: true,
      direction: "top",
      opacity: 0.95,
      className: "erosion-map-tooltip",
    });
  }

  function setBasemap(on) {
    if (on && !tileLayer) {
      tileLayer = window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      });
      tileLayer.addTo(map);
    } else if (!on && tileLayer) {
      map.removeLayer(tileLayer);
      tileLayer = null;
    }
  }

  return {
    kind: "leaflet",
    setBasemap,
    invalidate() {
      map.invalidateSize();
    },
    clearAll() {
      for (const key of Object.keys(layers)) delete layers[key];
      cellLayer.clearLayers();
      parcelLayer.clearLayers();
      vertexLayer.clearLayers();
    },
    drawParcel(ring) {
      parcelLayer.clearLayers();
      if (!ring || ring.length < 3) return;
      window.L.polygon(ring, {
        color: "#5eb3d8",
        weight: 2,
        dashArray: "6 4",
        fill: false,
        interactive: false,
      }).addTo(parcelLayer);
    },
    drawGrid(cells) {
      cellLayer.clearLayers();
      for (const key of Object.keys(layers)) delete layers[key];
      canvas = cells.length > ER_MAP_TOOLTIP_MAX;
      const renderer = canvas ? canvasRenderer : svgRenderer;
      for (const cell of cells) {
        const layer = window.L.polygon(cell.corners, {
          ...styleFor(null),
          renderer,
          bubblingMouseEvents: false,
        });
        layer.on("click", () => erMapOpenCell(cell.id));
        layer.addTo(cellLayer);
        layers[cell.id] = layer;
      }
      if (canvas) cellLayer.addTo(map);
    },
    updateCell(result) {
      const layer = layers[result.id];
      if (layer) applyCell(layer, result);
    },    fitBbox(bbox) {
      if (!bbox || bbox.length !== 4) return;
      const [west, south, east, north] = bbox.map(Number);
      if (![west, south, east, north].every(Number.isFinite)) return;
      if (Math.abs(east - west) < 1e-4 || Math.abs(north - south) < 1e-4) return;
      map.fitBounds([[south, west], [north, east]], { padding: [28, 28], maxZoom: 15 });
    },
    setVertices(points, onMove) {
      dragHandler = onMove;
      vertexLayer.clearLayers();
      points.forEach((point, index) => {
        const marker = window.L.marker([point[0], point[1]], {
          draggable: true,
          icon: window.L.divIcon({
            className: "erosion-vertex-icon",
            iconSize: [14, 14],
            iconAnchor: [7, 7],
          }),
          keyboard: false,
          bubblingMouseEvents: false,
        });
        marker.on("dragend", () => {
          const position = marker.getLatLng();
          if (dragHandler) dragHandler(index, [position.lat, position.lng]);
        });
        marker.addTo(vertexLayer);
      });
    },
    onAddVertex(handler) {
      map.on("click", (event) => {
        if (event.originalEvent && event.originalEvent.target.closest
          && event.originalEvent.target.closest(".leaflet-marker-icon")) return;
        handler([event.latlng.lat, event.latlng.lng]);
      });
    },
    destroy() {
      map.remove();
    },
  };
}

// ---------------------------------------------------------------- svg engine
function erMapSvgEngine() {
  const svg = erMapEls.svg;
  const NS = "http://www.w3.org/2000/svg";
  const width = 1000;
  const height = 600;
  const pad = 42;
  let bbox = (erMapState.analysis && erMapState.analysis.region) || [45.5, 30.5, 61.5, 36.0];
  let projection = null;
  const cellPaths = {};
  let parcelPath = null;
  let vertexGroup = null;
  let addHandler = null;

  const defs = document.createElementNS(NS, "defs");
  const pattern = document.createElementNS(NS, "pattern");
  pattern.setAttribute("id", "erosion-map-hatch");
  pattern.setAttribute("width", "7");
  pattern.setAttribute("height", "7");
  pattern.setAttribute("patternUnits", "userSpaceOnUse");
  pattern.setAttribute("patternTransform", "rotate(45)");
  const hatchLine = document.createElementNS(NS, "line");
  hatchLine.setAttribute("x1", "0");
  hatchLine.setAttribute("y1", "0");
  hatchLine.setAttribute("x2", "0");
  hatchLine.setAttribute("y2", "7");
  hatchLine.setAttribute("stroke", "#d0a24c");
  hatchLine.setAttribute("stroke-width", "2");
  pattern.appendChild(hatchLine);
  defs.appendChild(pattern);
  svg.appendChild(defs);

  const baseLayer = document.createElementNS(NS, "g");
  baseLayer.setAttribute("class", "erosion-svg-base");
  const cellLayer = document.createElementNS(NS, "g");
  cellLayer.setAttribute("class", "erosion-svg-cells");
  const outlineLayer = document.createElementNS(NS, "g");
  outlineLayer.setAttribute("class", "erosion-svg-outline");
  const markerLayer = document.createElementNS(NS, "g");
  markerLayer.setAttribute("class", "erosion-svg-vertices");
  const scaleGroup = document.createElementNS(NS, "g");
  scaleGroup.setAttribute("class", "erosion-svg-scale");
  svg.append(baseLayer, cellLayer, outlineLayer, markerLayer, scaleGroup);

  function makeProjection() {
    const [west, south, east, north] = bbox.map(Number);
    const k = Math.max(0.1, Math.cos(((south + north) / 2) * Math.PI / 180));
    const spanX = Math.max(1e-6, (east - west) * k);
    const spanY = Math.max(1e-6, north - south);
    const scale = Math.min((width - pad * 2) / spanX, (height - pad * 2) / spanY);
    const offsetX = pad + ((width - pad * 2) - spanX * scale) / 2;
    const offsetY = pad + ((height - pad * 2) - spanY * scale) / 2;
    return {
      scale,
      toPoint(lat, lon) {
        return [
          offsetX + (lon - west) * k * scale,
          offsetY + (north - lat) * scale,
        ];
      },
      toLatLon(x, y) {
        return [
          north - (y - offsetY) / scale,
          west + (x - offsetX) / (k * scale),
        ];
      },
    };
  }

  function pathFor(points, closed) {
    projection = projection || makeProjection();
    const parts = points.map((point) => {
      const [lat, lon] = point;
      const [x, y] = projection.toPoint(lat, lon);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    return (closed ? "M" : "M") + parts.join(" L") + (closed ? " Z" : "");
  }

  function applyStyle(path, result) {
    if (!result) {
      path.setAttribute("fill", "#3b3f45");
      path.setAttribute("fill-opacity", "0.55");
      path.setAttribute("stroke", "#15171a");
      path.setAttribute("stroke-width", "0.7");
      path.removeAttribute("stroke-dasharray");
      return;
    }
    if (result.status !== "ok") {
      path.setAttribute("fill", "url(#erosion-map-hatch)");
      path.setAttribute("fill-opacity", "0.32");
      path.setAttribute("stroke", "#d0a24c");
      path.setAttribute("stroke-width", "1.2");
      path.setAttribute("stroke-dasharray", "4 3");
      return;
    }
    path.setAttribute("fill", result.color || "#3b3f45");
    path.setAttribute("fill-opacity", "0.88");
    path.setAttribute("stroke", "#15171a");
    path.setAttribute("stroke-width", "0.7");
    path.removeAttribute("stroke-dasharray");
  }

  function tooltipFor(result) {
    if (!result) return "در انتظار نتیجه";
    if (result.status !== "ok") return result.message_fa || "دادهٔ این مربع کامل نشد.";
    const confidence = Number(result.confidence);
    const percent = Number.isFinite(confidence) ? `${(confidence * 100).toFixed(1)}%` : "—";
    return `کلاس ${result.pred_class} — ${result.pred_name_fa} — اطمینان ${percent}`;
  }

  function setTitle(path, result) {
    let title = path.querySelector("title");
    if (!title) {
      title = document.createElementNS(NS, "title");
      path.appendChild(title);
    }
    title.textContent = tooltipFor(result);
  }

  function drawScale() {
    scaleGroup.replaceChildren();
    projection = projection || makeProjection();
    const targetUnits = (width - pad * 2) / 4;
    const metres = (targetUnits / projection.scale) * 111320;
    const nice = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000];
    let chosen = nice[0];
    for (const candidate of nice) {
      if (candidate * 1000 <= metres) chosen = candidate;
    }
    const chosenM = chosen * 1000;
    const barUnits = (chosenM / 111320) * projection.scale;
    const x = pad;
    const y = height - 26;
    const line = document.createElementNS(NS, "line");
    line.setAttribute("x1", x);
    line.setAttribute("y1", y);
    line.setAttribute("x2", x + barUnits);
    line.setAttribute("y2", y);
    line.setAttribute("stroke", "rgba(255,255,255,.8)");
    line.setAttribute("stroke-width", "2");
    const text = document.createElementNS(NS, "text");
    text.setAttribute("x", x);
    text.setAttribute("y", y - 7);
    text.setAttribute("fill", "rgba(255,255,255,.75)");
    text.setAttribute("font-size", "12");
    text.textContent = chosen >= 1 ? `${chosen} km` : `${chosenM} m`;
    scaleGroup.append(line, text);
  }

  function redraw() {
    projection = makeProjection();
    for (const [id, path] of Object.entries(cellPaths)) {
      const cell = erMapState.gridById[id];
      if (cell) path.setAttribute("d", pathFor(cell.corners, true));
    }
    if (parcelPath) {
      const parcel = erMapState.parcel;
      if (parcel && parcel.vertices) parcelPath.setAttribute("d", pathFor(parcel.vertices, true));
    }
    if (vertexGroup) {
      vertexGroup.replaceChildren();
      erMapState.rawVertices.forEach((point) => {
        const [x, y] = projection.toPoint(point[0], point[1]);
        const circle = document.createElementNS(NS, "circle");
        circle.setAttribute("cx", x);
        circle.setAttribute("cy", y);
        circle.setAttribute("r", "5");
        circle.setAttribute("class", "erosion-svg-vertex");
        vertexGroup.appendChild(circle);
      });
    }
    drawScale();
  }

  svg.addEventListener("click", (event) => {
    if (!addHandler) return;
    const point = svg.createSVGPoint();
    point.x = event.clientX;
    point.y = event.clientY;
    const matrix = svg.getScreenCTM();
    if (!matrix) return;
    const local = point.matrixTransform(matrix.inverse());
    projection = projection || makeProjection();
    const [lat, lon] = projection.toLatLon(local.x, local.y);
    addHandler([lat, lon]);
  });

  return {
    kind: "svg",
    setBasemap() {},
    invalidate() {},
    clearAll() {
      cellLayer.replaceChildren();
      outlineLayer.replaceChildren();
      markerLayer.replaceChildren();
      parcelPath = null;
      vertexGroup = null;
      for (const key of Object.keys(cellPaths)) delete cellPaths[key];
    },
    drawParcel(ring) {
      outlineLayer.replaceChildren();
      parcelPath = document.createElementNS(NS, "path");
      parcelPath.setAttribute("class", "erosion-svg-outline-path");
      parcelPath.setAttribute("d", ring && ring.length >= 3 ? pathFor(ring, true) : "");
      outlineLayer.appendChild(parcelPath);
    },
    drawGrid(cells) {
      cellLayer.replaceChildren();
      for (const key of Object.keys(cellPaths)) delete cellPaths[key];
      if (cells.length) {
        bbox = [
          Math.min(...cells.flatMap((cell) => cell.corners.map((point) => point[1]))),
          Math.min(...cells.flatMap((cell) => cell.corners.map((point) => point[0]))),
          Math.max(...cells.flatMap((cell) => cell.corners.map((point) => point[1]))),
          Math.max(...cells.flatMap((cell) => cell.corners.map((point) => point[0]))),
        ];
        projection = null;
      }
      for (const cell of cells) {
        const path = document.createElementNS(NS, "path");
        path.setAttribute("class", "erosion-svg-cell");
        path.setAttribute("d", pathFor(cell.corners, true));
        applyStyle(path, null);
        setTitle(path, null);
        path.addEventListener("click", (event) => {
          event.stopPropagation();
          erMapOpenCell(cell.id);
        });
        cellLayer.appendChild(path);
        cellPaths[cell.id] = path;
      }
      redraw();
    },
    updateCell(result) {
      const path = cellPaths[result.id];
      if (!path) return;
      applyStyle(path, result);
      setTitle(path, result);
    },
    fitBbox(next) {
      if (!next || next.length !== 4) return;
      const values = next.map(Number);
      if (!values.every(Number.isFinite)) return;
      const [west, south, east, north] = values;
      if (Math.abs(east - west) < 1e-4 || Math.abs(north - south) < 1e-4) return;
      bbox = values;
      projection = null;
      redraw();
    },
    setVertices(points) {
      if (!vertexGroup) {
        vertexGroup = document.createElementNS(NS, "g");
        markerLayer.appendChild(vertexGroup);
      }
      redraw();
    },
    onAddVertex(handler) {
      addHandler = handler;
    },
    destroy() {},
  };
}

// --------------------------------------------------------------------- legend
function erMapBuildLegend() {
  const spec = erMapState.spec;
  if (!spec) return;
  erMapEls.legend.replaceChildren();
  const bar = erEl("div", "erosion-map-legend-bar");
  const stops = spec.gradient
    .map((point) => `${point.color} ${Number(point.t) * 100}%`)
    .join(", ");
  bar.style.background = `linear-gradient(to left, ${stops})`;
  erMapEls.legend.appendChild(bar);

  const labels = erEl("div", "erosion-map-legend-labels");
  spec.class_names_fa.forEach((name, index) => {
    const item = erEl("span");
    const dot = erEl("span", "erosion-map-legend-dot");
    dot.style.background = spec.class_colors[index];
    item.append(dot, document.createTextNode(`${index} ${name}`));
    labels.appendChild(item);
  });
  erMapEls.legend.appendChild(labels);

  const extra = erEl("div", "erosion-map-legend-extra");
  const pending = erEl("span");
  pending.appendChild(erEl("span", "erosion-map-swatch is-pending"));
  pending.appendChild(document.createTextNode("در انتظار"));
  const problem = erEl("span");
  problem.appendChild(erEl("span", "erosion-map-swatch is-problem"));
  problem.appendChild(document.createTextNode("دادهٔ ناقص"));
  extra.append(pending, problem);
  erMapEls.legend.appendChild(extra);
}

// ------------------------------------------------------------------ settings
function erMapSaveForm() {
  clearTimeout(erMapState.saveTimer);
  erMapState.saveTimer = setTimeout(() => {
    const form = erMapFormSnapshot();
    erSaveSettings({ analysis_form: form });
  }, 500);
}

function erMapFormSnapshot() {
  return {
    mode: erMapState.mode,
    vertices: erMapEls.vertices.value,
    size_mode: erMapState.sizeMode,
    custom_size: erMapEls.customSize.value,
    n_parts: erMapEls.parts.value,
    year: erMapEls.year.value,
    inclusion: erMapEls.inclusion.value,
  };
}

function erMapRestoreForm() {
  const analysis = erMapState.analysis || {};
  const saved = (erSettings && erSettings.analysis_form) || {};
  erMapState.mode = saved.mode === "polygon" ? "polygon" : "rectangle2";
  erMapState.sizeMode = ["250", "500", "1000", "2000", "5000", "custom", "n_parts"]
    .includes(saved.size_mode) ? saved.size_mode : String(analysis.default_cell_m || 500);
  erMapState.year = Number(saved.year) || Number(analysis.train_year) || 2019;
  erMapEls.vertices.value = typeof saved.vertices === "string" ? saved.vertices : "";
  erMapEls.customSize.value = saved.custom_size || "";
  erMapEls.parts.value = saved.n_parts || "";
  erMapEls.year.value = String(erMapState.year);
  if (!erMapEls.year.value) {
    erMapEls.year.value = String(analysis.train_year || 2019);
    erMapState.year = Number(erMapEls.year.value);
  }
  erMapEls.inclusion.value = saved.inclusion === "coverage" ? "coverage" : "center";
  erMapEls.sizeSelect.value = erMapState.sizeMode;
  erMapSyncModeButtons();
  erMapSyncParameterFields();
}

// ---------------------------------------------------------------------- form
function erMapSyncModeButtons() {
  const rect = erMapState.mode === "rectangle2";
  erMapEls.modeRect.classList.toggle("is-active", rect);
  erMapEls.modePoly.classList.toggle("is-active", !rect);
  erMapEls.modeRect.setAttribute("aria-pressed", String(rect));
  erMapEls.modePoly.setAttribute("aria-pressed", String(!rect));
}

function erMapSyncParameterFields() {
  const custom = erMapState.sizeMode === "custom";
  const parts = erMapState.sizeMode === "n_parts";
  erMapEls.customField.hidden = !custom;
  erMapEls.partsField.hidden = !parts;
}

function erMapBuildSelectors() {
  const analysis = erMapState.analysis || {};
  const options = analysis.size_options_m || [250, 500, 1000, 2000, 5000];
  erMapEls.sizeSelect.replaceChildren();
  for (const size of options) {
    const option = erEl("option", "", size >= 1000 ? `${size / 1000} کیلومتر` : `${size} متر`);
    option.value = String(size);
    erMapEls.sizeSelect.appendChild(option);
  }
  const custom = erEl("option", "", "اندازهٔ دلخواه");
  custom.value = "custom";
  erMapEls.sizeSelect.appendChild(custom);
  const parts = erEl("option", "", "تعداد قطعه");
  parts.value = "n_parts";
  erMapEls.sizeSelect.appendChild(parts);

  const first = Number(analysis.first_year) || 1940;
  const last = Number(analysis.last_year) || (new Date().getFullYear() - 1);
  erMapEls.year.replaceChildren();
  for (let year = last; year >= first; year -= 1) {
    const option = erEl("option", "", String(year));
    option.value = String(year);
    erMapEls.year.appendChild(option);
  }
  erMapEls.sizeSelect.value = erMapState.sizeMode || String(analysis.default_cell_m || 500);
  erMapEls.year.value = String(erMapState.year || analysis.train_year);
}

function erMapUpdateYearNote() {
  const analysis = erMapState.analysis || {};
  const trainYear = Number(analysis.train_year);
  if (!Number.isFinite(trainYear)) {
    erMapEls.yearNote.textContent = "";
    return;
  }
  erMapEls.yearNote.textContent = `سال آموزش مدل: ${trainYear}.`;
  erMapEls.yearNote.dataset.kind = "ok";
}

function erMapRequest() {
  if (!erMapState.valid || !erMapState.rawVertices.length) {
    erMapSetStatus("اول زمین معتبر تعریف کنید.", "error");
    return null;
  }
  const size = erMapSizeArguments();
  if (!size.ok) {
    erMapSetStatus(size.error, "error");
    return null;
  }
  const year = Number(erMapEls.year.value);
  if (!Number.isFinite(year) || year < 1940) {
    erMapSetStatus("سال دادهٔ اقلیم معتبر نیست.", "error");
    return null;
  }
  return {
    vertices: erMapReadPoints(),
    mode: erMapState.mode,
    cell_size_m: size.cell_size_m,
    n_parts: size.n_parts,
    inclusion: erMapEls.inclusion.value,
    coverage_threshold: 0.5,
    year,
  };
}

function erMapSizeArguments() {
  if (erMapState.sizeMode === "n_parts") {
    const parts = erMapNumber(erMapEls.parts.value);
    if (parts === null || parts < 1) {
      return { ok: false, error: "تعداد قطعه باید عددی بزرگ‌تر از صفر باشد." };
    }
    return { ok: true, cell_size_m: null, n_parts: parts };
  }
  const raw = erMapState.sizeMode === "custom"
    ? erMapEls.customSize.value
    : erMapState.sizeMode;
  const size = erMapNumber(raw);
  if (size === null || size <= 0) {
    return { ok: false, error: "اندازهٔ مربع باید عددی بزرگ‌تر از صفر باشد." };
  }
  return { ok: true, cell_size_m: size, n_parts: null };
}

function erMapShowEstimate(payload) {
  erMapEls.estimate.hidden = false;
  erMapEls.estimate.replaceChildren();
  if (!payload.ok && payload.errors_fa && payload.errors_fa.length) {
    const list = erEl("ul", "erosion-warnings");
    for (const error of payload.errors_fa) list.appendChild(erEl("li", "", error));
    erMapEls.estimate.appendChild(list);
    return;
  }
  const grid = erEl("div", "erosion-estimate-grid");
  const rows = [
    ["مربع‌ها", String(payload.n_cells ?? "—")],
    ["گره‌های اقلیم", String(payload.n_weather_nodes ?? "—")],
    ["کاشی‌های خاک", String(payload.n_soil_tiles ?? "—")],
    ["وزن تقریبی اقلیم", String(payload.approx_weather_weight ?? "—")],
    ["سال", String(payload.year ?? "—")],
    ["اندازهٔ مربع", payload.cell_size_m ? `${payload.cell_size_m} متر` : "—"],
  ];
  for (const [label, value] of rows) {
    const row = erEl("div", "erosion-estimate-row");
    row.append(erEl("span", "", label), erEl("span", "", value));
    grid.appendChild(row);
  }
  erMapEls.estimate.appendChild(grid);
  if (!payload.model_ready) {
    erMapEls.estimate.appendChild(erEl("p", "erosion-drawer-muted", "مدل آماده نیست؛ تخمین انجام شد ولی شروع تحلیل به لود مدل نیاز دارد."));
  }
  if (payload.demo) {
    erMapEls.estimate.appendChild(erEl("p", "erosion-demo-note", "حالت نمایشی روشن است؛ ویژگی‌ها ساختگی‌اند."));
  }
  erMapShowScaleNotes(payload.scale_notes || []);
  erMapShowWarnings(payload.warnings_fa || []);
}

function erMapShowWarnings(warnings) {
  if (!warnings.length) return;
  const box = erEl("div", "erosion-map-warnings");
  const list = erEl("ul", "erosion-warnings");
  for (const warning of warnings) list.appendChild(erEl("li", "", warning));
  box.appendChild(list);
  erMapEls.estimate.appendChild(box);
}

function erMapShowScaleNotes(notes) {
  if (!notes.length) {
    erMapEls.scaleBox.hidden = true;
    erMapEls.scaleNotes.replaceChildren();
    return;
  }
  erMapEls.scaleBox.hidden = false;
  erMapEls.scaleNotes.replaceChildren();
  for (const note of notes) {
    const item = erEl("li", "", note.text_fa || "");
    item.dataset.level = note.level || "info";
    erMapEls.scaleNotes.appendChild(item);
  }
}

// --------------------------------------------------------------- parse/refresh
function erMapScheduleRefresh() {
  clearTimeout(erMapState.refreshTimer);
  erMapState.refreshTimer = setTimeout(() => erMapRefresh(), 320);
}

async function erMapRefreshNow() {
  clearTimeout(erMapState.refreshTimer);
  return erMapRefresh();
}

function erMapClearValidity() {
  erMapState.valid = false;
  erMapState.parcel = null;
  erMapState.suggestedVertices = null;
  erMapEls.parcelInfo.textContent = "";
  erMapEls.sizeLine.textContent = "";
  erMapEls.scaleBox.hidden = true;
  erMapSetStartEnabled();
}

async function erMapRefresh() {
  const token = ++erMapState.refreshSeq;
  const text = erMapEls.vertices.value;
  if (!text.trim()) {
    erMapClearValidity();
    erMapEls.vertexFeedback.textContent = "برای شروع، هر رأس را در یک خط بنویسید یا روی نقشه کلیک کنید.";
    erMapEls.vertexFeedback.dataset.kind = "";
    erMapEls.swap.hidden = true;
    erMapEls.order.hidden = true;
    erMapState.rawVertices = [];
    if (erMapState.engine) {
      erMapState.engine.drawParcel(null);
      erMapState.engine.setVertices([], erMapMoveVertex);
    }
    return;
  }
  let parsed;
  try {
    parsed = await py("parcel_parse_text", text);
  } catch (error) {
    if (token !== erMapState.refreshSeq) return;
    erMapClearValidity();
    erMapEls.vertexFeedback.textContent = "بررسی متن ناموفق بود: " + error.message;
    erMapEls.vertexFeedback.dataset.kind = "error";
    return;
  }
  if (token !== erMapState.refreshSeq) return;

  erMapEls.swap.hidden = !parsed.suggest_swap;
  erMapState.rawVertices = (parsed.vertices || []).map((point) => [Number(point[0]), Number(point[1])]);
  if (erMapState.engine) {
    erMapState.engine.setVertices(erMapState.rawVertices, erMapMoveVertex);
  }

  if (!parsed.ok) {
    erMapClearValidity();
    erMapEls.vertexFeedback.textContent = (parsed.errors_fa || []).join(" ");
    erMapEls.vertexFeedback.dataset.kind = "error";
    erMapEls.order.hidden = true;
    if (erMapState.engine) erMapState.engine.drawParcel(null);
    return;
  }

  let checked;
  try {
    checked = await py("parcel_validate", erMapState.rawVertices, erMapState.mode);
  } catch (error) {
    if (token !== erMapState.refreshSeq) return;
    erMapClearValidity();
    erMapEls.vertexFeedback.textContent = "اعتبارسنجی زمین ناموفق بود: " + error.message;
    erMapEls.vertexFeedback.dataset.kind = "error";
    return;
  }
  if (token !== erMapState.refreshSeq) return;

  if (!checked.ok) {
    erMapClearValidity();
    erMapEls.vertexFeedback.textContent = (checked.errors_fa || []).join(" ");
    erMapEls.vertexFeedback.dataset.kind = "error";
    const canOrder = !!(checked.can_auto_order && checked.suggested_vertices);
    erMapState.suggestedVertices = canOrder ? checked.suggested_vertices : null;
    erMapEls.order.hidden = !canOrder;
    if (erMapState.engine) erMapState.engine.drawParcel(null);
    return;
  }

  erMapState.valid = true;
  erMapState.parcel = checked;
  erMapState.bboxDeg = checked.bbox_deg || erMapState.bboxDeg;
  erMapState.suggestedVertices = null;
  erMapEls.order.hidden = true;
  const count = erMapState.rawVertices.length;
  erMapEls.parcelInfo.textContent = `${count} رأس • مساحت ${erFormatNumber(checked.area_ha)} هکتار`;
  if (checked.warnings_fa && checked.warnings_fa.length) {
    erMapEls.vertexFeedback.textContent = checked.warnings_fa.join(" ");
    erMapEls.vertexFeedback.dataset.kind = "warn";
  } else {
    erMapEls.vertexFeedback.textContent = "زمین معتبر است.";
    erMapEls.vertexFeedback.dataset.kind = "ok";
  }
  if (erMapState.engine) {
    erMapState.engine.drawParcel(checked.vertices);
    erMapState.engine.fitBbox(checked.bbox_deg);
  }
  erMapSetStartEnabled();
  await erMapRefreshSize(token);
}

async function erMapRefreshSize(token) {
  const size = erMapSizeArguments();
  if (!size.ok) {
    erMapEls.sizeLine.textContent = size.error;
    erMapEls.sizeLine.dataset.kind = "error";
    erMapState.valid = false;
    erMapSetStartEnabled();
    return;
  }
  let estimate;
  try {
    estimate = await py(
      "parcel_estimate_cells",
      erMapState.rawVertices,
      erMapState.mode,
      size.cell_size_m,
      size.n_parts,
      erMapEls.inclusion.value,
      0.5,
    );
  } catch (error) {
    if (token !== erMapState.refreshSeq) return;
    erMapEls.sizeLine.textContent = "برآورد اندازهٔ مربع ناموفق بود: " + error.message;
    erMapEls.sizeLine.dataset.kind = "error";
    return;
  }
  if (token !== erMapState.refreshSeq) return;
  if (!estimate.ok) {
    erMapState.valid = false;
    erMapEls.sizeLine.textContent = (estimate.errors_fa || []).join(" ");
    erMapEls.sizeLine.dataset.kind = "error";
    erMapSetStartEnabled();
    return;
  }
  const effective = estimate.effective || {};
  const sizeText = erFormatNumber(effective.effective_cell_m || estimate.effective_cell_m);
  let text = `اندازهٔ مؤثر مربع: ${sizeText} متر — حدود ${estimate.n_cells} مربع.`;
  if (effective.clamped) {
    text += ` درخواست ${erFormatNumber(effective.requested_cell_m)} متر بود؛ ${effective.reason_fa || "به حداقل مجاز محدود شد."}`;
  }
  if (estimate.forced_single_cell) {
    text += " زمین کوچک‌تر از یک مربع است؛ فقط یک مربع ساخته می‌شود.";
  }
  erMapEls.sizeLine.textContent = text;
  erMapEls.sizeLine.dataset.kind = effective.clamped ? "warn" : "info";
  erMapState.valid = true;
  erMapSetStartEnabled();
}

// ------------------------------------------------------------------- actions
async function erMapEstimateAction() {
  await erMapRefreshNow();
  const request = erMapRequest();
  if (!request) return;
  erMapEls.estimateBtn.disabled = true;
  erMapSetStatus("در حال تخمین…", "info");
  try {
    const payload = await py("analysis_estimate", request);
    erMapShowEstimate(payload);
    if (payload.ok) {
      erMapSetStatus("تخمین آماده شد.", "ok");
    } else {
      erMapSetStatus((payload.errors_fa || ["تخمین ناموفق بود."]).join(" "), "error");
    }
  } catch (error) {
    erMapSetStatus("تخمین ناموفق بود: " + error.message, "error");
  } finally {
    erMapEls.estimateBtn.disabled = false;
  }
}

function erMapResetRun() {
  erMapStopTimer();
  erMapState.runId = null;
  erMapState.starting = false;
  erMapState.active = false;
  erMapState.buffer = [];
  erMapState.cells = {};
  erMapState.gridById = {};
  erMapState.totalCells = 0;
  erMapState.processed = 0;
  erMapState.colored = 0;
  erMapState.summary = null;
  erMapState.startedAt = 0;
  erMapState.bboxDeg = null;
  erMapEls.summary.hidden = true;
  erMapEls.summaryBody.replaceChildren();
  erMapEls.exportStatus.textContent = "";
  erMapEls.progress.hidden = true;
  erMapEls.demoBadge.hidden = true;
  erMapEls.cancelBtn.hidden = true;
  erMapEls.startBtn.hidden = false;
  if (erMapState.engine) erMapState.engine.clearAll();
}

async function erMapStartAction() {
  if (erMapState.active || erMapState.starting) return;
  await erMapRefreshNow();
  if (!erMapModelReady()) {
    erMapSetStatus("مدل آماده نیست؛ اول وزن مدل را لود کنید و بررسی سلامت را اجرا کنید.", "error");
    return;
  }
  const request = erMapRequest();
  if (!request) return;

  erMapSetStatus("در حال شروع تحلیل…", "info");
  erMapState.starting = true;
  erMapState.buffer = [];
  erMapSetStartEnabled();
  if (erMapState.runId) {
    try { await py("analysis_cancel", erMapState.runId); } catch (error) { /* old run is gone */ }
  }
  erMapResetRun();
  erMapState.starting = true;
  erMapSetStartEnabled();
  try {
    const response = await py("analysis_start", request);
    if (!response || !response.ok) {
      erMapState.starting = false;
      erMapSetStartEnabled();
      erMapSetStatus((response && response.message_fa) || "شروع تحلیل ناموفق بود.", "error");
      return;
    }
    erMapState.starting = false;
    erMapState.runId = response.run_id;
    erMapState.active = true;
    erMapState.startedAt = Date.now();
    erMapResetProgress();
    erMapEls.demoBadge.hidden = !response.demo;
    erMapSetActive(true);
    erMapStartTimer();
    const buffered = erMapState.buffer;
    erMapState.buffer = [];
    for (const event of buffered) {
      if (event.run_id === erMapState.runId) erMapApplyEvent(event);
    }
  } catch (error) {
    erMapState.starting = false;
    erMapSetStartEnabled();
    erMapSetStatus("شروع تحلیل ناموفق بود: " + error.message, "error");
  }
}

async function erMapCancelAction() {
  if (!erMapState.active || !erMapState.runId) return;
  erMapEls.cancelBtn.disabled = true;
  erMapSetStatus("در حال لغو…", "info");
  try {
    const response = await py("analysis_cancel", erMapState.runId);
    if (response && !response.ok) erMapSetStatus(response.message_fa || "لغو ناموفق بود.", "error");
  } catch (error) {
    erMapSetStatus("لغو ناموفق بود: " + error.message, "error");
  } finally {
    erMapEls.cancelBtn.disabled = false;
  }
}

function erMapCancelQuiet() {
  if (!erMapState.runId) return;
  const runId = erMapState.runId;
  const active = erMapState.active;
  navigator.sendBeacon?.(
    "/_call",
    new Blob([JSON.stringify({ name: "analysis_cancel", args: [runId] })], {
      type: "application/json",
    }),
  );
  py("analysis_cancel", runId).catch(() => {});
  if (active) erMapState.active = false;
}

// ------------------------------------------------------------------- events
function erMapOnEvent(event) {
  if (!event || !event.type) return;
  if (!erMapState.runId) {
    if (erMapState.starting) {
      erMapState.buffer.push(event);
      if (erMapState.buffer.length > 4000) erMapState.buffer.shift();
    }
    return;
  }
  if (event.run_id !== erMapState.runId) return;
  erMapApplyEvent(event);
}

function erMapApplyEvent(event) {
  if (event.demo) erMapEls.demoBadge.hidden = false;
  switch (event.type) {
    case "grid":
      erMapOnGrid(event);
      break;
    case "plan":
      erMapOnPlan(event);
      break;
    case "stage":
      erMapOnStage(event);
      break;
    case "cells":
      erMapOnCells(event);
      break;
    case "done":
      erMapOnDone(event);
      break;
    case "error":
      erMapOnError(event);
      break;
    case "cancelled":
      erMapOnCancelled(event);
      break;
    default:
      break;
  }
}

function erMapOnGrid(event) {
  erMapState.gridById = {};
  for (const cell of event.cells || []) erMapState.gridById[cell.id] = cell;
  erMapState.totalCells = (event.cells || []).length;
  erMapState.processed = 0;
  if (event.bbox_deg) erMapState.bboxDeg = event.bbox_deg;
  if (erMapState.engine) {
    erMapState.engine.drawGrid(event.cells || []);
    erMapState.engine.fitBbox(event.bbox_deg);
    erMapState.engine.drawParcel((event.parcel && event.parcel.vertices) || null);
  }
  erMapUpdateChip("grid", "done", `${erMapState.totalCells} مربع`);
  erMapUpdateChip("weather", "active", "در حال دریافت");
  erMapSetMapStatus(`${erMapState.totalCells} مربع ساخته شد؛ رنگ‌ها به‌ترتیب می‌رسند.`);
  erMapUpdateProgress();
}

function erMapOnPlan(event) {
  erMapShowScaleNotes(event.scale_notes || []);
  erMapSetMapStatus(
    `${event.n_cells || 0} مربع • ${event.n_weather_nodes || 0} گرهٔ اقلیم • ${event.n_soil_tiles || 0} کاشی خاک`,
  );
}

function erMapOnStage(event) {
  const name = event.stage;
  if (!erMapStages[name]) return;
  const state = event.state === "error" ? "error"
    : event.state === "done" ? "done"
      : event.state === "start" ? "active" : "active";
  let text = event.message_fa || "";
  if (name === "soil" && Number.isFinite(Number(event.total))) {
    text = `${event.done} از ${event.total} کاشی`;
  } else if (name === "weather" && Number.isFinite(Number(event.total))) {
    text = `${event.done} از ${event.total}`;
  } else if (name === "predict" && Number.isFinite(Number(event.total))) {
    text = `${event.done} از ${event.total} مربع`;
  }
  erMapUpdateChip(name, state, text);
  if (state === "error" && event.message_fa) erMapSetStatus(event.message_fa, "error");
}

function erMapOnCells(event) {
  for (const result of event.results || []) {
    erMapState.cells[result.id] = result;
    erMapState.processed += 1;
    if (result.status === "ok") erMapState.colored += 1;
    if (erMapState.engine) erMapState.engine.updateCell(result);
  }
  erMapUpdateProgress();
}

function erMapOnDone(event) {
  erMapState.active = false;
  erMapState.summary = event.summary || {};
  erMapSetActive(false);
  erMapStopTimer();
  erMapEls.progressTime.textContent = erMapElapsedText();
  erMapUpdateProgress();
  erMapEls.progress.classList.remove("is-indeterminate");
  erMapRenderSummary(event);
  erMapSetStatus("تحلیل تمام شد.", "ok");
  erMapSetMapStatus("برای جزئیات هر مربع روی آن کلیک کنید.");
}

function erMapOnError(event) {
  erMapState.active = false;
  erMapSetActive(false);
  erMapStopTimer();
  erMapEls.progress.classList.remove("is-indeterminate");
  erMapSetStatus(event.message_fa || "تحلیل با خطا متوقف شد.", "error");
  erMapSetMapStatus(event.stage === "model" ? "مدل آماده نیست." : "تحلیل کامل نشد؛ نتیجه‌های رسیده روی نقشه مانده‌اند.");
}

function erMapOnCancelled(event) {
  erMapState.active = false;
  erMapSetActive(false);
  erMapStopTimer();
  erMapEls.progress.classList.remove("is-indeterminate");
  erMapSetStatus(event.message_fa || "تحلیل لغو شد.", "info");
  erMapSetMapStatus("تحلیل لغو شد؛ نتیجه‌های رسیده روی نقشه مانده‌اند.");
}

// -------------------------------------------------------------------- summary
function erMapRenderSummary(event) {
  const spec = erMapState.spec;
  const summary = event.summary || {};
  erMapEls.summary.hidden = false;
  erMapEls.summaryBody.replaceChildren();

  const stats = erEl("div", "erosion-summary-stats");
  const total = Number(summary.n_ok || 0) + Number(summary.n_problem || 0);
  const problemShare = total ? (Number(summary.n_problem || 0) / total) * 100 : 0;
  const cards = [
    ["مربع‌های موفق", String(summary.n_ok ?? 0)],
    ["مربع‌های ناقص", `${summary.n_problem ?? 0} (${problemShare.toFixed(1)}%)`],
    ["میانگین شاخص ریسک", summary.mean_risk_t === null || summary.mean_risk_t === undefined
      ? "—" : Number(summary.mean_risk_t).toFixed(3)],
    ["زمان اجرا", `${summary.elapsed_s ?? 0} ثانیه`],
  ];
  for (const [label, value] of cards) {
    const card = erEl("div", "erosion-summary-card");
    card.appendChild(erEl("span", "erosion-summary-label", label));
    card.appendChild(erEl("span", "erosion-summary-value", value));
    stats.appendChild(card);
  }
  erMapEls.summaryBody.appendChild(stats);

  const counts = summary.counts_by_class || {};
  const areas = summary.area_ha_by_class || {};
  const table = erEl("table", "erosion-summary-table");
  const head = erEl("tr");
  head.append(erEl("th", "", "کلاس"), erEl("th", "", "تعداد مربع"), erEl("th", "", "مساحت (هکتار)"));
  table.appendChild(head);
  (spec.class_names_fa || []).forEach((name, index) => {
    const key = spec.class_names_en ? spec.class_names_en[index] : index;
    const row = erEl("tr");
    const first = erEl("td");
    const dot = erEl("span", "erosion-map-legend-dot");
    dot.style.background = spec.class_colors[index];
    first.append(dot, document.createTextNode(`${index} ${name}`));
    row.append(first, erEl("td", "", String(counts[key] ?? 0)), erEl("td", "", erFormatNumber(areas[key] || 0)));
    table.appendChild(row);
  });
  erMapEls.summaryBody.appendChild(table);

  const meta = erEl("p", "erosion-drawer-muted");
  meta.textContent = `گره‌های اقلیم از کش: ${summary.weather_nodes_from_cache ?? 0} • کاشی‌های خاک از کش: ${summary.soil_tiles_from_cache ?? 0}`;
  erMapEls.summaryBody.appendChild(meta);

  if (event.warnings_fa && event.warnings_fa.length) {
    const details = erEl("details", "erosion-summary-notes");
    details.appendChild(erEl("summary", "", "هشدارها"));
    const list = erEl("ul", "erosion-warnings");
    for (const warning of event.warnings_fa) list.appendChild(erEl("li", "", warning));
    details.appendChild(list);
    erMapEls.summaryBody.appendChild(details);
  }

  if (event.attribution_fa && event.attribution_fa.length) {
    const details = erEl("details", "erosion-summary-notes");
    details.appendChild(erEl("summary", "", "منبع و محدودیت داده"));
    const list = erEl("ul", "erosion-summary-attribution");
    for (const line of event.attribution_fa) list.appendChild(erEl("li", "", line));
    details.appendChild(list);
    erMapEls.summaryBody.appendChild(details);
  }
}

// --------------------------------------------------------------------- drawer
function erMapDrawerExtra(body, cellId, result) {
  const grid = erMapState.gridById[cellId];
  const provenance = (result && result.provenance) || {};
  const section = erEl("section", "erosion-drawer-section");
  section.appendChild(erEl("h3", "", "مشخصات مربع"));
  if (grid) {
    section.appendChild(erMetricRow("مساحت", `${erFormatNumber(grid.area_ha)} هکتار`));
    section.appendChild(erMetricRow("پوشش زمین", `${(Number(grid.coverage) * 100).toFixed(1)}%`));
    const center = grid.center || {};
    section.appendChild(erMetricRow(
      "مرکز",
      `${erFormatNumber(center.lat)}, ${erFormatNumber(center.lon)}`,
    ));
  }
  if (provenance.soil_tile !== null && provenance.soil_tile !== undefined) {
    section.appendChild(erMetricRow("کاشی خاک", `#${provenance.soil_tile}`));
  }
  const nodes = provenance.weather_nodes || [];
  if (nodes.length) {
    const label = nodes
      .map((node) => `${erFormatNumber(node[0])}, ${erFormatNumber(node[1])}`)
      .join(" • ");
    section.appendChild(erMetricRow("گره‌های اقلیم", label));
  } else if (erMapEls.demoBadge.hidden === false) {
    section.appendChild(erMetricRow("گره‌های اقلیم", "دادهٔ نمایشی"));
  }
  body.appendChild(section);
}

async function erMapOpenCell(cellId) {
  const stored = erMapState.cells[cellId];
  if (!stored) return;
  let result = { ...stored, ok: stored.status === "ok" };
  if (erMapState.runId) {
    try {
      const detail = await py("analysis_get_cell", erMapState.runId, cellId);
      if (detail && detail.ok && detail.cell) {
        result = { ...detail.cell, ok: detail.cell.status === "ok" };
      }
    } catch (error) {
      // The streamed copy already holds the full result.
    }
  }
  if (!result.range_text_fa && erMapState.spec && result.pred_class !== null
    && result.pred_class !== undefined) {
    result.range_text_fa = erMapState.spec.class_ranges_fa[Number(result.pred_class)] || "";
  }
  erLastInputs = result.features || null;
  const cell = {
    id: cellId,
    lat: null,
    lon: null,
    cell_size_deg: 0,
    result,
    extra: (body) => erMapDrawerExtra(body, cellId, result),
  };
  erOpenDrawer(cell);
}

// -------------------------------------------------------------------- exports
function erMapDownload(text, filename, type) {
  const blob = new Blob([text], { type });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function erMapExport(fmt) {
  if (!erMapState.runId) {
    erMapSetExportStatus("هنوز اجرایی برای خروجی گرفتن نیست.", "error");
    return;
  }
  erMapSetExportStatus("در حال ساخت خروجی…", "info");
  erMapEls.exportCsv.disabled = true;
  erMapEls.exportGeo.disabled = true;
  try {
    const response = await py("analysis_export", erMapState.runId, fmt);
    if (!response || !response.ok) {
      erMapSetExportStatus((response && response.message_fa) || "خروجی ناموفق بود.", "error");
      return;
    }
    const text = fmt === "csv" ? "\uFEFF" + response.text : response.text;
    const type = fmt === "csv" ? "text/csv;charset=utf-8" : "application/geo+json;charset=utf-8";
    erMapDownload(text, response.filename || `erosion.${fmt}`, type);
    erMapSetExportStatus("خروجی دانلود شد.", "ok");
  } catch (error) {
    erMapSetExportStatus("خروجی ناموفق بود: " + error.message, "error");
  } finally {
    erMapEls.exportCsv.disabled = false;
    erMapEls.exportGeo.disabled = false;
  }
}

// --------------------------------------------------------------- map picking
async function erMapAddVertex(latlng) {
  let parsed;
  try {
    parsed = await py("parcel_parse_text", erMapEls.vertices.value);
  } catch (error) {
    return;
  }
  const points = (parsed.vertices || []).map((point) => [Number(point[0]), Number(point[1])]);
  points.push([Number(latlng[0]), Number(latlng[1])]);
  if (erMapState.mode === "rectangle2" && points.length > 2) {
    points.splice(0, points.length - 2);
  }
  erMapEls.vertices.value = erMapVerticesText(points);
  await erMapRefreshNow();
  erMapSaveForm();
}

async function erMapMoveVertex(index, latlng) {
  let parsed;
  try {
    parsed = await py("parcel_parse_text", erMapEls.vertices.value);
  } catch (error) {
    return;
  }
  const points = (parsed.vertices || []).map((point) => [Number(point[0]), Number(point[1])]);
  if (index < 0 || index >= points.length) return;
  points[index] = [Number(latlng[0]), Number(latlng[1])];
  erMapEls.vertices.value = erMapVerticesText(points);
  await erMapRefreshNow();
  erMapSaveForm();
}

function erMapSwapAxes() {
  py("parcel_parse_text", erMapEls.vertices.value, "lonlat").then((parsed) => {
    if (!parsed || !parsed.ok) {
      erMapSetStatus((parsed && parsed.errors_fa && parsed.errors_fa.join(" ")) || "جابه‌جایی ناموفق بود.", "error");
      return;
    }
    erMapEls.vertices.value = erMapVerticesText(parsed.vertices);
    erMapRefreshNow();
    erMapSaveForm();
  }).catch((error) => {
    erMapSetStatus("جابه‌جایی ناموفق بود: " + error.message, "error");
  });
}

function erMapUseSuggestedVertices() {
  const suggested = erMapState.suggestedVertices;
  if (!suggested) return;
  erMapEls.vertices.value = erMapVerticesText(suggested);
  erMapRefreshNow();
  erMapSaveForm();
}

async function erMapUndoVertex() {
  let parsed;
  try {
    parsed = await py("parcel_parse_text", erMapEls.vertices.value);
  } catch (error) {
    return;
  }
  const points = (parsed.vertices || []).map((point) => [Number(point[0]), Number(point[1])]);
  if (!points.length) return;
  points.pop();
  erMapEls.vertices.value = erMapVerticesText(points);
  await erMapRefreshNow();
  erMapSaveForm();
}

function erMapClearVertices() {
  if (erMapState.active) erMapCancelAction();
  erMapEls.vertices.value = "";
  erMapEls.vertexFeedback.textContent = "متنی وارد نشده است؛ هر رأس در یک خط بنویسید.";
  erMapEls.vertexFeedback.dataset.kind = "warn";
  erMapEls.swap.hidden = true;
  erMapEls.order.hidden = true;
  erMapState.rawVertices = [];
  erMapState.processed = 0;
  erMapState.colored = 0;
  erMapState.totalCells = 0;
  erMapState.cells = {};
  erMapState.gridById = {};
  erMapState.summary = null;
  erMapState.bboxDeg = null;
  erMapClearValidity();
  erMapEls.estimate.hidden = true;
  erMapEls.scaleBox.hidden = true;
  erMapEls.summary.hidden = true;
  erMapEls.progress.hidden = true;
  erMapEls.demoBadge.hidden = true;
  if (erMapState.engine) erMapState.engine.clearAll();
  erMapSetMapStatus("برای شروع، زمین را تعریف کنید.");
  erMapSaveForm();
}

function erMapBuildSettingHelp() {
  if (typeof erAnalysisHelp !== "function" || typeof erInfoButton !== "function") return;
  for (const slot of document.querySelectorAll("[data-analysis-help]")) {
    const key = slot.dataset.analysisHelp;
    const item = erAnalysisHelp(key);
    if (!item) continue;
    slot.replaceWith(erInfoButton("analysis", key, item.title_fa || ""));
  }
}

// ------------------------------------------------------------------ subtabs
function erMapShowSub(name) {
  const analysis = name === "analysis";
  erMapEls.manual.hidden = analysis;
  erMapEls.analysis.hidden = !analysis;
  erMapEls.manualTab.classList.toggle("is-active", !analysis);
  erMapEls.analysisTab.classList.toggle("is-active", analysis);
  erMapEls.manualTab.setAttribute("aria-selected", String(!analysis));
  erMapEls.analysisTab.setAttribute("aria-selected", String(analysis));
  erMapEls.panel.dataset.subtab = analysis ? "analysis" : "manual";
  if (analysis) {
    erMapEnsureEngine().then(() => {
      if (erMapState.engine) erMapState.engine.invalidate();
    });
  }
}

async function erMapEnsureEngine() {
  if (erMapState.engine) return erMapState.engine;
  erMapSetMapStatus("در حال آماده‌سازی نقشه…");
  const ok = await erMapLoadLeaflet();
  if (erMapState.engine) return erMapState.engine;
  if (ok && window.L) {
    erMapEls.fallback.hidden = true;
    erMapEls.map.hidden = false;
    erMapEls.basemap.disabled = false;
    erMapState.engine = erMapLeafletEngine();
    erMapState.engine.onAddVertex(erMapAddVertex);
    erMapState.engine.setBasemap(erMapEls.basemap.checked);
    erMapSetMapStatus("نقشهٔ Leaflet آماده است.");
  } else {
    erMapEls.map.hidden = true;
    erMapEls.fallback.hidden = false;
    erMapEls.basemap.checked = false;
    erMapEls.basemap.disabled = true;
    erMapState.engine = erMapSvgEngine();
    erMapState.engine.onAddVertex(erMapAddVertex);
    erMapSetMapStatus("Leaflet در دسترس نیست؛ نمای سادهٔ SVG بدون نقشهٔ زمینه استفاده می‌شود.");
  }
  if (erMapState.parcel && erMapState.parcel.vertices) {
    erMapState.engine.drawParcel(erMapState.parcel.vertices);
  }
  if (erMapState.rawVertices.length) {
    erMapState.engine.setVertices(erMapState.rawVertices, erMapMoveVertex);
  }
  const cells = Object.values(erMapState.gridById);
  if (cells.length) {
    erMapState.engine.drawGrid(cells);
    for (const result of Object.values(erMapState.cells)) erMapState.engine.updateCell(result);
  }
  const fit = erMapState.bboxDeg || (erMapState.parcel && erMapState.parcel.bbox_deg);
  if (fit) erMapState.engine.fitBbox(fit);
  erMapState.engine.invalidate();
  return erMapState.engine;
}

// --------------------------------------------------------------------- setup
function erMapBindEvents() {
  erMapEls.manualTab.addEventListener("click", () => erMapShowSub("manual"));
  erMapEls.analysisTab.addEventListener("click", () => erMapShowSub("analysis"));

  erMapEls.modeRect.addEventListener("click", () => {
    erMapState.mode = "rectangle2";
    erMapSyncModeButtons();
    erMapRefreshNow();
    erMapSaveForm();
  });
  erMapEls.modePoly.addEventListener("click", () => {
    erMapState.mode = "polygon";
    erMapSyncModeButtons();
    erMapRefreshNow();
    erMapSaveForm();
  });

  erMapEls.vertices.addEventListener("input", () => {
    erMapScheduleRefresh();
    erMapSaveForm();
  });

  erMapEls.swap.addEventListener("click", erMapSwapAxes);
  erMapEls.order.addEventListener("click", erMapUseSuggestedVertices);
  erMapEls.undo.addEventListener("click", erMapUndoVertex);
  erMapEls.clear.addEventListener("click", erMapClearVertices);

  erMapEls.sizeSelect.addEventListener("change", () => {
    erMapState.sizeMode = erMapEls.sizeSelect.value;
    erMapSyncParameterFields();
    erMapRefreshNow();
    erMapSaveForm();
  });
  erMapEls.customSize.addEventListener("input", () => {
    erMapScheduleRefresh();
    erMapSaveForm();
  });
  erMapEls.parts.addEventListener("input", () => {
    erMapScheduleRefresh();
    erMapSaveForm();
  });
  erMapEls.inclusion.addEventListener("change", () => {
    erMapRefreshNow();
    erMapSaveForm();
  });
  erMapEls.year.addEventListener("change", () => {
    erMapUpdateYearNote();
    erMapState.year = Number(erMapEls.year.value);
    erMapSaveForm();
  });

  erMapEls.estimateBtn.addEventListener("click", erMapEstimateAction);
  erMapEls.startBtn.addEventListener("click", erMapStartAction);
  erMapEls.cancelBtn.addEventListener("click", erMapCancelAction);

  erMapEls.basemap.addEventListener("change", () => {
    if (erMapState.engine) erMapState.engine.setBasemap(erMapEls.basemap.checked);
  });

  erMapEls.exportCsv.addEventListener("click", () => erMapExport("csv"));
  erMapEls.exportGeo.addEventListener("click", () => erMapExport("geojson"));

  window.addEventListener("pagehide", erMapCancelQuiet);

  const observer = new MutationObserver(() => {
    if (erMapEls.panel.hidden) erMapCancelQuiet();
  });
  observer.observe(erMapEls.panel, { attributes: true, attributeFilter: ["hidden"] });
}

function erMapSetup(detail) {
  if (erMapState.ready) return;
  erMapState.ready = true;
  erMapState.spec = detail.spec;
  erMapState.analysis = detail.spec.analysis || {};
  erMapState.year = Number(erMapState.analysis.train_year) || 2019;
  erMapEls.panel.dataset.subtab = "manual";
  erMapBuildSelectors();
  erMapRestoreForm();
  erMapBuildLegend();
  erMapBuildSettingHelp();
  erMapBindEvents();
  erMapUpdateYearNote();
  if (detail.status && detail.status.ready) {
    erMapSetStatus("", "");
  } else {
    erMapSetStatus("برای تحلیل زمین، اول مدل را در نوار بالا لود کنید.", "warn");
  }
  erMapRefreshNow();
}

document.addEventListener("erosion-ready", (event) => erMapSetup(event.detail));
document.addEventListener("erosion-status", (event) => {
  if (!erMapState.ready) return;
  erStatus = event.detail;
  erMapSetStartEnabled();
  if (!event.detail || !event.detail.ready) {
    erMapSetStatus("برای تحلیل زمین، اول مدل را در نوار بالا لود کنید.", "warn");
  }
});
on("erosion_analysis", erMapOnEvent);

if (window.erSpec) {
  erMapSetup({ spec: window.erSpec, status: window.erStatus });
}
