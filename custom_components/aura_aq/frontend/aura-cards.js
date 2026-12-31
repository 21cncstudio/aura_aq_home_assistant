const moduleUrl = new URL(import.meta.url);
const assetUrl = (path) => {
  const url = new URL(path, moduleUrl);
  url.search = moduleUrl.search;
  return url.href;
};

const EMPTY = Object.freeze({});
const LEVELS = ["good", "caution", "watch", "alert"];
const COLORS = ["#6fe3a5", "#e8c468", "#f2a65a", "#f06a6a"];
const GRAY = "#5b646d";
const DASH = "—";
const MINUTE = 60_000;
const HISTORY_WINDOW = 360 * MINUTE;
const roomIcons = new Set([
  "balcony", "bathroom", "bedroom", "children_dollhouse", "children_horse",
  "dining", "garage", "garden", "gym", "hall", "kitchen", "laundry",
  "living", "media", "office", "other", "storage", "technical", "wc", "workshop",
]);
const problemIcons = new Set([
  "co2", "pm25", "temperature", "humidity", "leak", "smoke", "gas", "wind",
  "thunderstorm", "icing", "uv", "warning", "ozone", "no2", "so2", "voc",
  "pm05", "pm1", "pm4", "pm10", "nox", "hcho", "co",
]);
const weatherIcons = {
  3: "cloud", 45: "fog", 48: "fog", 51: "drizzle-light", 53: "drizzle-moderate",
  55: "drizzle", 56: "icing", 57: "icing", 61: "rain-light", 63: "rain-moderate",
  65: "rain-heavy", 66: "icing", 67: "icing", 71: "snow-light", 73: "snow-moderate",
  75: "snow-heavy", 77: "snow", 80: "rain-light", 81: "rain-moderate",
  82: "rain-heavy", 85: "snow-light", 86: "snow-heavy", 95: "thunderstorm",
  96: "thunder-hail", 97: "thunderstorm", 99: "thunder-hail",
};
const metrics = [
  ["temperature", "Temperature", 1], ["humidity", "Humidity", 0],
  ["dew_point", "Dew point", 1], ["absolute_humidity", "Absolute humidity", 1],
  ["pm05", "PM0.5", 1], ["pm1", "PM1", 1], ["pm25", "PM2.5", 1],
  ["pm4", "PM4", 1], ["pm10", "PM10", 1], ["voc_index", "VOC", 0],
  ["nox_index", "NOx", 0], ["hcho", "HCHO", 0], ["co", "CO", 1],
  ["pressure_absolute", "Pressure", 0], ["mold_risk", "Mold risk", 0],
  ["aqi", "AQI", 0], ["optional_gas", "Gas", 3], ["o2", "O₂", 2],
  ["rssi_dbm", "Signal", 0],
];
const record = (value) => value && typeof value === "object" && !Array.isArray(value);
const object = (value) => record(value) ? value : EMPTY;
const list = (value) => Array.isArray(value) ? value : [];
const string = (value) => typeof value === "string" ? value : "";
const finite = (value) => typeof value === "number" && Number.isFinite(value);
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const levelIndex = (level) => LEVELS.indexOf(level);
const color = (level, fallback = GRAY) => COLORS[levelIndex(level)] ?? fallback;
const roomIcon = (key) => "rooms/" + (roomIcons.has(key) ? key : "other");
const entityId = (value) => /^[a-z0-9_]+\.[a-z0-9_]+$/.test(string(value)) ? value : "";

export function formatNumber(value, decimals = 0) {
  return finite(value) ? value.toFixed(decimals).replace(/^-0(?=\.0+$|$)/, "0") : DASH;
}

function stateNumber(value) {
  const number = typeof value === "string" && value.trim() ? Number(value) : value;
  return finite(number) ? number : null;
}

function stateTime(value) {
  return typeof value === "string" ? Date.parse(value) : NaN;
}

function updated(timestamp) {
  if (!finite(timestamp) || timestamp <= 0) return "";
  const minutes = Math.max(0, Math.floor((Date.now() - timestamp) / MINUTE));
  if (minutes === 0) return "updated just now";
  if (minutes < 60) return `updated ${minutes} min ago`;
  if (minutes < 1440) return `updated ${Math.floor(minutes / 60)} h ago`;
  return `updated ${Math.floor(minutes / 1440)} d ago`;
}

export function weatherIcon(code, day) {
  if (code === 0 || code === 1) return day === true ? "sun" : day === false ? "moon" : "no-data";
  if (code === 2) return day === true ? "cloud-partly-day" : day === false ? "cloud-partly-night" : "cloud";
  return Number.isInteger(code) ? weatherIcons[code] ?? "no-data" : "no-data";
}

// Display ruler from main_tile::scale and kCo2Ppm. The alarm level is supplied by the Hub.
// The first edge is 400 and the last is orange_max + (orange_max - yellow_max).
const CO2_EDGES = [400, 800, 1000, 1500, 2000];
export function co2Position(value) {
  if (!finite(value)) return null;
  const ppm = clamp(value, CO2_EDGES[0], CO2_EDGES[4]);
  const band = CO2_EDGES.slice(1).findIndex((edge) => ppm <= edge);
  return (band + (ppm - CO2_EDGES[band]) / (CO2_EDGES[band + 1] - CO2_EDGES[band])) / 4;
}

// hub_main_ring_geometry.h and ring_render in hub_main_ring_ui.inc.
export function ringGeometry(count) {
  if (!Number.isInteger(count) || count < 1 || count > 9) return [];
  return Array.from({ length: count }, (_, index) => {
    const start = -90 + Math.round(360 * index / count);
    const end = -90 + Math.round(360 * (index + 1) / count);
    const angle = count === 1 ? -90 : -90 + 360 * (index + 0.5) / count;
    return {
      segment: count === 1 ? [0, 360] : [start + 2, end - 1],
      pointer: count === 1 ? [0, 360] : [start + 3, end - 2],
      icon: polar(128, angle),
      dot: polar(143, count === 1 ? -66 : angle + 0.32 * 360 / count),
    };
  });
}

function polar(radius, angle) {
  const radians = angle * Math.PI / 180;
  return [170 + radius * Math.cos(radians), 170 + radius * Math.sin(radians)];
}

export function cardLayout(kind, size) {
  if (kind === "map") return { columns: 12, minColumns: 12, masonry: 12 }; // a half section is too narrow for it
  if (kind === "ring") return size === "compact"
    ? { columns: 12, minColumns: 6, masonry: 4 }
    : { columns: 12, minColumns: 8, masonry: 10 };
  if (kind === "weather") return { columns: 12, minColumns: 8, masonry: size === "full" ? 11 : 3 };
  return size === "full"
    ? { columns: 12, minColumns: 8, masonry: 11 }
    : { columns: 6, minColumns: 6, masonry: 6 };
}

export function readSnapshot(payload) {
  if (!record(payload) || typeof payload.online !== "boolean") return null;
  const auras = list(payload.auras).filter((aura) => record(aura) && string(aura.id));
  return {
    online: payload.online,
    home: payload.home?.v === 1 && record(payload.home) ? payload.home : null,
    outdoor: payload.outdoor?.v === 1 && record(payload.outdoor) ? payload.outdoor : null,
    auras,
  };
}

function metricEntityId(aura, key) {
  return entityId(object(aura?.entities)[key]);
}

export function readMetric(hass, aura, key, includeLevel = true) {
  const id = metricEntityId(aura, key);
  const state = id ? hass?.states?.[id] : undefined;
  const level = includeLevel ? object(aura?.metric_levels)[key] : undefined;
  return {
    id,
    value: stateNumber(state?.state),
    unit: string(state?.attributes?.unit_of_measurement),
    level: levelIndex(level) > 0 ? level : undefined,
    updatedAt: stateTime(state?.last_updated),
  };
}

export function formatRoomMetric(hass, metric, key, decimals) {
  const { id, value } = metric;
  if (!finite(value)) return null;
  const precision = hass?.entities?.[id]?.display_precision;
  if (Number.isInteger(precision) && precision >= 0 && precision <= 100) {
    const parts = hass.formatEntityStateToParts?.(hass.states[id]);
    return parts?.find((part) => part.type === "value")?.value ?? formatNumber(value, precision);
  }
  if (decimals > 0 && key.startsWith("pm")) decimals = value < 10 ? 1 : 0;
  if (key === "co" && value <= 0) decimals = 0;
  return formatNumber(value, decimals);
}

function observedRoomValues(hass, aura) {
  const values = [hass?.locale];
  for (const id of Object.values(object(aura?.entities)).map(entityId)) {
    values.push(hass?.states?.[id], hass?.entities?.[id]?.display_precision);
  }
  return values;
}

// How soon to ask again while the Hub's entry is loading or not set up yet.
const RETRY_MS = 3000;
const feeds = new WeakMap();
export function cardsFeed(connection) {
  if (!feeds.has(connection)) feeds.set(connection, new CardsFeed(connection));
  return feeds.get(connection);
}

class CardsFeed {
  listeners = new Set();
  history = new Map();
  generation = 0;
  state = { status: "loading", data: null };
  choices = [];
  subscription = null;
  retry = null;

  constructor(connection) {
    this.connection = connection;
  }

  listen(listener) {
    const first = this.listeners.size === 0;
    this.listeners.add(listener);
    listener(this.state);
    if (first) {
      this.connection.addEventListener("ready", this.ready);
      this.connection.addEventListener("disconnected", this.disconnected);
      this.start();
    }
    return () => {
      if (!this.listeners.delete(listener) || this.listeners.size) return;
      this.connection.removeEventListener("ready", this.ready);
      this.connection.removeEventListener("disconnected", this.disconnected);
      clearTimeout(this.retry);
      this.state = { status: "loading", data: null };
      this.stop(this.subscription);
    };
  }

  publish(status, data = this.state.data) {
    this.state = { status, data };
    for (const listener of this.listeners) listener(this.state);
  }

  ready = () => this.start();
  disconnected = () => {
    // HA has already dropped this socket and its server-side subscription.
    this.subscription = null;
    this.generation++;
    this.history.clear();
    this.publish("disconnected");
  };

  later() {
    clearTimeout(this.retry);
    if (this.listeners.size) this.retry = setTimeout(() => this.start(), RETRY_MS);
  }

  start() {
    if (this.subscription || !this.listeners.size) return;
    if (this.connection.connected === false) {
      this.publish("disconnected");
      return;
    }
    const session = { stopping: false, request: null };
    this.subscription = session;
    session.request = Promise.resolve().then(() => {
      if (session.stopping || this.subscription !== session) return undefined;
      return this.connection.subscribeMessage((payload) => {
        if (this.subscription !== session || session.stopping) return;
        const data = readSnapshot(payload);
        if (data) {
          this.choices = data.auras;
          this.publish("ready", data);
        } else {
          this.publish("invalid");
        }
        if (payload?.closed) {
          // The entry was reloaded or removed while this socket stayed open.
          session.closed = true;
          this.stop(session);
        }
      }, { type: "aura_aq/cards/subscribe" }, { resubscribe: false });
    });
    session.request.catch((error) => {
      if (this.subscription !== session || session.stopping) return;
      this.subscription = null;
      if (error?.code === "connection_lost") {
        this.publish("disconnected");
        return;
      }
      this.choices = [];
      // The v1 command uses an HA error for an unpaired or ambiguous entry.
      const status = {
        entry_required: "ambiguous",
        not_paired: "unconfigured", not_found: "unconfigured", unknown_command: "unconfigured",
      };
      this.publish(Object.hasOwn(status, error?.code) ? status[error.code] : "invalid", null);
      this.later();
    });
  }

  async stop(session) {
    if (!session || session.stopping) return;
    session.stopping = true;
    try {
      const unsubscribe = await session.request;
      if (this.subscription === session) await unsubscribe?.();
    } catch {
      // The socket may have closed while HA was acknowledging the request.
    } finally {
      if (this.subscription === session) {
        this.subscription = null;
        if (session.closed) this.later();
        else this.start();
      }
    }
  }

  firstSnapshot() {
    if (this.state.data) return Promise.resolve(this.state.data);
    return new Promise((resolve) => {
      let release;
      const done = (state) => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        queueMicrotask(() => release());
        resolve(state?.data);
      };
      // The picker needs a usable fallback even before the server sends its first event.
      let settled = false;
      const timeout = setTimeout(done, 1200);
      release = this.listen((state) => {
        if (state.status !== "loading") done(state);
      });
    });
  }
}

export function historySamples(history, id) {
  return list(object(history)[id]).flatMap((row) => {
    const seconds = row?.lc ?? row?.lu;
    return finite(seconds) && finite(seconds * 1000) && seconds > 0
      ? [{ time: seconds * 1000, value: stateNumber(row?.s) }]
      : [];
  });
}

export function chartWindow(samples, now) {
  const start = now - HISTORY_WINDOW;
  const buckets = new Map();
  for (const sample of samples) {
    if (sample.time < start || sample.time > now) continue;
    const minute = Math.floor((sample.time - start) / MINUTE);
    const previous = buckets.get(minute);
    if (!previous || sample.time >= previous.time) buckets.set(minute, sample);
  }
  return [...buckets.values()].sort((a, b) => a.time - b.time);
}

export function watchHistory(feed, hass, id, listener) {
  let series = feed.history.get(id);
  if (!series) {
    const now = Date.now();
    series = { points: [], latest: NaN, listeners: new Set() };
    feed.history.set(id, series);
    const requested = series;
    Promise.resolve().then(() => hass.callWS({
      type: "history/history_during_period",
      entity_ids: [id],
      start_time: new Date(now - HISTORY_WINDOW).toISOString(),
      end_time: new Date(now).toISOString(),
      minimal_response: true,
      no_attributes: true,
    })).then((history) => {
      if (feed.history.get(id) !== requested) return;
      requested.points = chartWindow(
        [...historySamples(history, id), ...requested.points], Date.now()
      );
      for (const notify of requested.listeners) notify();
    }).catch(() => {
      // History can be disabled or the CO₂ entity can be excluded from Recorder.
    });
  }
  series.listeners.add(listener);
  return {
    update(state) {
      const time = stateTime(state?.last_changed ?? state?.last_updated);
      if (!finite(time) || time === series.latest) return;
      series.latest = time;
      series.points = chartWindow([...series.points, { time, value: stateNumber(state.state) }], Date.now());
    },
    points() {
      return chartWindow(series.points, Date.now());
    },
    release() {
      series.listeners.delete(listener);
      if (!series.listeners.size && feed.history.get(id) === series) feed.history.delete(id);
    },
  };
}

function node(tag, className, ...content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...content);
  return element;
}

function svgNode(tag, attributes) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

function icon(key, tint, className = "") {
  const element = node("span", "icon " + className);
  element.setAttribute("aria-hidden", "true");
  element.style.maskImage = `url("${assetUrl("icons/" + key + ".svg")}")`;
  if (tint) element.style.color = tint;
  return element;
}

function dot(tint, className = "") {
  const element = node("span", "dot " + className);
  element.setAttribute("aria-hidden", "true");
  element.style.backgroundColor = tint;
  return element;
}

function pill(text, tint) {
  const element = node("span", "pill", dot(tint), text);
  element.style.setProperty("--level", tint);
  return element;
}

function reading(value, unit, decimals = 0, className = "") {
  return readingText(finite(value) ? formatNumber(value, decimals) : null, unit, className);
}

function readingText(text, unit, className = "") {
  const element = node("div", "reading " + className, text ?? DASH);
  if (text !== null && unit) element.append(node("span", "unit", unit));
  return element;
}

function measure(label, value, unit, decimals, level) {
  return measureReading(label, reading(value, unit, decimals), level);
}

function measureReading(label, number, level) {
  if (levelIndex(level) >= 0) number.style.color = color(level);
  return node("div", "measure", node("div", "label", label), number);
}

function scale(colors, fraction, className = "") {
  const ruler = node("div", "scale " + className);
  ruler.setAttribute("aria-hidden", "true");
  for (const tint of colors) {
    const band = node("span", "band");
    band.style.backgroundColor = tint;
    ruler.append(band);
  }
  if (fraction !== null) {
    const marker = node("span", "marker");
    marker.style.setProperty("--position", fraction);
    ruler.append(marker);
  }
  return ruler;
}

function dimSection(section, stale) {
  if (stale) section.classList.add("stale-section");
  return section;
}

function sectionTitle(label, stale) {
  const heading = node("div", "section-title", label);
  if (stale) heading.append(node("span", "stale-label", "Stale"));
  return heading;
}

function arc(radius, width, [start, end], stroke) {
  const circle = svgNode("circle", { cx: 170, cy: 170, r: radius, fill: "none", stroke, "stroke-width": width });
  if (end - start < 360) {
    circle.setAttribute("pathLength", "360");
    circle.setAttribute("stroke-dasharray", `${end - start} ${360 - (end - start)}`);
    circle.setAttribute("transform", `rotate(${start} 170 170)`);
  }
  return circle;
}

// For a Hub that does not send the light of its ring yet.
// Same rule as the Hub: the worst room lights the ring, a calm one needs an Aura.
// Outdoor counts for official warnings and at Alert.
export function ringGlow(zones, current) {
  const levels = zones.map((zone) => {
    const level = levelIndex(zone.level);
    const counts = zone.id === "@outdoor"
      ? level === 3 || (current.zone === zone.id && current.icon === "warning")
      : level > 0 || list(zone.aura_ids).length > 0;
    return counts ? level : -1;
  });
  return LEVELS[Math.max(...levels)] ?? null;
}

function ringGraphic(zones, current, outdoorWeather, glow) {
  const selected = zones.findIndex((zone) => zone.id === current.zone);
  const figure = node("div", "ring-graphic");
  const drawing = svgNode("svg", { viewBox: "0 0 340 340", "aria-hidden": "true" });
  figure.append(drawing);
  const shapes = ringGeometry(zones.length);
  const names = [];
  zones.forEach((zone, index) => {
    const shape = shapes[index];
    const level = zone.offline === true || zone.no_data === true ? null : zone.level;
    const good = level === "good";
    const missing = levelIndex(level) < 0;
    const tint = missing ? GRAY : good ? COLORS[0] : "#0e1215";
    const fill = missing ? "#181c21" : good ? "#1b3229" : color(level);
    const isOutdoor = zone.id === "@outdoor";
    const key = isOutdoor
      ? "weather/" + weatherIcon(outdoorWeather?.code, outdoorWeather?.is_day)
      : roomIcon(zone.icon);
    names.push(`${string(zone.name) || "Room"} · ${zone.offline === true ? "offline" : missing ? "no data" : level}`);
    drawing.append(arc(128, 44, shape.segment, fill));
    if (index === selected) drawing.append(arc(158, 3, shape.pointer, color(current.level)));
    const symbol = icon(key, tint, "segment-icon");
    placeInRing(symbol, shape.icon);
    figure.append(symbol);
    if (zone.device_warning === true) {
      const warning = dot(color("caution"), "segment-dot");
      placeInRing(warning, shape.dot);
      figure.append(warning);
    }
  });
  figure.setAttribute("role", "img");
  figure.setAttribute("aria-label", names.join(", "));
  const problem = problemIcons.has(current.icon);
  const center = icon(problem ? "problems/" + current.icon : "aura-symbol",
    problem ? color(current.level) : COLORS[0], "ring-center");
  figure.style.setProperty("--glow", color(glow === undefined ? ringGlow(zones, current) : glow, "transparent"));
  figure.append(center);
  return figure;
}

function placeInRing(element, [x, y]) {
  element.style.left = `${x / 3.4}%`;
  element.style.top = `${y / 3.4}%`;
}

function renderRing(card, data, config) {
  const home = data.home;
  const full = config.size === "full";
  const title = node("span", "heading", string(config.name).trim() || "Home");
  if (full) {
    card.append(node("header", "card-header", title,
      node("span", "hub-state", dot(data.online ? color("good") : GRAY),
        `Hub ${data.online ? "online" : "offline"} · ${data.auras.filter((aura) => aura.hub !== true).length} Aura`)));
  }
  if (!home) {
    card.append(node("p", "empty", "Waiting for home data"));
    return;
  }
  const current = object(home.current);
  const zones = list(home.zones).filter((zone) => record(zone) && string(zone.id) && zone.id !== "@outdoor").slice(0, 8);
  // The Hub adds Outdoor to its ring only when it has an outdoor source.
  if (data.outdoor || home.outdoor_level) {
    zones.push({ id: "@outdoor", name: "Outdoor", level: home.outdoor_level });
  }
  const weather = data.outdoor?.weather;
  card.append(ringGraphic(zones, current, weather?.stale === true ? null : weather, home.glow));
  if (!full) {
    const text = node("div", "ring-text", title);
    if (!data.online) text.append(node("p", "status", "Hub offline"));
    card.append(text);
    card = text;
  }
  const badge = string(current.badge);
  if (full && badge) card.append(pill(badge, color(current.level)));
  const headline = string(current.headline);
  const room = string(current.room);
  if (headline) {
    const title = node("h2", "headline");
    if (room && headline.startsWith(room)) {
      const prefix = node("span", "", room);
      prefix.style.color = color(current.level);
      title.append(prefix, headline.slice(room.length));
    } else {
      title.textContent = headline;
    }
    card.append(title);
  }
  if (!full) return;
  if (string(current.action)) card.append(node("p", "action", current.action));
  const rest = list(current.rest).filter((line) => string(line?.text)).slice(0, 3);
  if (rest.length) card.append(node("ul", "events", ...rest.map((line) =>
    node("li", "", dot(color(line.level)), line.text))));
}

const weatherMeasures = [
  ["Humidity", "humidity", "humidity", 0], ["Dew point", "dew_point", "temperature", 1],
  ["Pressure", "pressure", "pressure", 0], ["Wind", "wind_speed", "wind", 0],
];
const pollutants = [
  ["pm25", "PM2.5", 1], ["pm10", "PM10", 0], ["o3", "O₃", 0],
  ["no2", "NO₂", 0], ["so2", "SO₂", 1],
];
const AIR_BANDS = ["#3fa37a", "#8fd68f", "#e8c468", "#f2a65a", "#f06a6a", "#b5485a"];

function weatherMark(code, day, className = "") {
  // The weather card shows the approved coloured pictures; the ring keeps one tone.
  const element = node("span", "icon picture " + className);
  element.setAttribute("aria-hidden", "true");
  element.style.backgroundImage = `url("${assetUrl("icons/weather-color/" + weatherIcon(code, day) + ".svg")}")`;
  return element;
}

function degrees(value, unit, decimals = 0) {
  return finite(value) ? formatNumber(value, decimals) + (string(unit) ? "°" : "") : DASH;
}

function compass(degreesValue) {
  if (!finite(degreesValue) || degreesValue < 0 || degreesValue > 360) return "";
  return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(degreesValue / 45) % 8];
}

function renderCompactWeather(card, outdoor) {
  const weather = object(outdoor.weather);
  const units = object(outdoor.units);
  const pm = object(outdoor.air?.pm25);
  const location = string(outdoor.location);
  const label = node("div", "location", location);
  label.title = location;
  const top = node("div", "weather-summary",
    weatherMark(weather.code, weather.is_day, "weather-main-icon"),
    reading(weather.temperature, string(units.temperature), 1, "temp-compact"),
    node("div", "weather-description", node("div", "condition", string(weather.condition) || "Outdoor"), label));
  dimSection(top, weather.stale === true);
  const quick = node("div", "weather-quick",
    dimSection(measure("Humidity", weather.humidity, string(units.humidity), 0), weather.stale === true),
    dimSection(measure("PM2.5", pm.value, string(units.pollutants), 1, pm.level), outdoor.air?.stale === true),
    dimSection(measure("Wind", weather.wind_speed, string(units.wind), 0), weather.stale === true));
  card.append(node("div", "weather-strip", top, quick));
  const stale = [
    weather.stale === true ? "weather" : "",
    outdoor.air?.stale === true ? "air" : "",
    outdoor.forecast?.stale === true ? "forecast" : "",
  ].filter(Boolean);
  if (outdoor.stale === true || stale.length) {
    card.append(node("p", "status", stale.length ? "Stale · " + stale.join(", ") : "Outdoor data is stale"));
  }
}

function renderWeatherNow(weather, units) {
  const temperature = string(units.temperature);
  const stale = weather.stale === true;
  const conditions = node("div", "weather-description",
    node("div", "condition", string(weather.condition) || "Current weather"));
  const detail = [];
  if (finite(weather.feels_like)) detail.push("Feels like " + degrees(weather.feels_like, temperature, 1));
  if (finite(weather.min) || finite(weather.max)) {
    detail.push(`${degrees(weather.min, temperature)} / ${degrees(weather.max, temperature)}`);
  }
  if (detail.length) conditions.append(node("div", "muted", detail.join(" · ")));
  const current = node("section", "subpanel weather-now",
    node("div", "weather-summary", weatherMark(weather.code, weather.is_day, "weather-main-icon"), conditions),
    reading(weather.temperature, temperature, 1, "temp-full"));
  if (stale) current.prepend(node("div", "stale-label", "Weather · stale"));
  const cells = node("div", "weather-measures");
  for (const [label, key, unitKey, decimals] of weatherMeasures) {
    const unit = string(units[unitKey]);
    const direction = key === "wind_speed" ? compass(weather.wind_direction) : "";
    cells.append(measure(label, weather[key], [unit, direction].filter(Boolean).join(" "), decimals));
  }
  current.append(cells);
  return dimSection(current, stale);
}

function renderAiring(airing) {
  const title = string(airing.title);
  const text = string(airing.text);
  const key = { info: "info", check: "check", open: "window", closed: "closed" };
  const asset = Object.hasOwn(key, airing.state) ? key[airing.state] : "info";
  return node("section", "subpanel airing",
    sectionTitle("Airing"),
    node("div", "airing-body", icon(asset, color(airing.level)),
      node("div", "", node("div", "airing-title", title || "No airing advice"),
        node("p", "muted", text))));
}

function renderAir(air, units) {
  const stale = air.stale === true;
  const aqi = object(air.aqi);
  const aqiSummary = node("div", "aqi-summary",
    reading(aqi.value, "", 0, "aqi-value"),
    node("div", "aqi-label", string(aqi.label)),
    node("div", "label", "Worst pollutant decides the index"),
    scale(finite(aqi.value) && !stale ? AIR_BANDS : AIR_BANDS.map(() => "#2a3036"),
      finite(aqi.value) ? clamp(aqi.value / 120, 0, 1) : null, "aqi-scale"));
  aqiSummary.style.color = color(aqi.level, "#eef1f3");
  const grid = node("div", "pollutant-grid");
  const unit = string(units.pollutants);
  for (const [key, label, decimals] of pollutants) {
    const source = object(air[key]);
    const cell = measure(label, source.value, unit, decimals);
    const band = levelIndex(source.level);
    const bars = COLORS.map((tint, index) => tint + (finite(source.value) && index === band ? "ff" : "40"));
    cell.append(scale(bars, null, "pollutant-scale"));
    if (finite(source.value) && band >= 0) cell.setAttribute("aria-label", `${label} · ${source.level}`);
    grid.append(cell);
  }
  const extras = node("div", "air-extras");
  for (const [key, label] of [["pollen", "Pollen"], ["dust", "Dust"], ["co", "CO"]]) {
    const source = object(air[key]);
    const value = node("strong", "", formatNumber(source.value));
    if (finite(source.value)) value.style.color = color(source.level, "#eef1f3");
    const suffix = key === "pollen" ? string(units.pollen) : unit;
    extras.append(node("span", "", label + " ", value, finite(source.value) && suffix ? " " + suffix : ""));
  }
  grid.append(extras);
  return dimSection(node("section", "subpanel air", sectionTitle("Air quality · European AQI", stale),
    node("div", "air-readings", aqiSummary, grid)), stale);
}

function forecastSlot(slot, fullDay, units) {
  if (!Array.isArray(slot)) return node("div", "forecast-slot empty-slot", DASH);
  const [label, code] = slot;
  const temperature = string(units.temperature);
  const isNewDay = !fullDay && slot[6] === true;
  const name = node("div", isNewDay ? "forecast-time day-boundary" : "forecast-time", string(label) || DASH);
  const mark = weatherMark(code, fullDay ? true : slot[2], "forecast-icon");
  if (!fullDay) {
    const air = node("div", "forecast-aqi", formatNumber(slot[4]));
    air.style.color = color(slot[5], "#8e98a2");
    if (finite(slot[4])) air.setAttribute("title", "AQI");
    return node("div", "forecast-slot", name, mark,
      node("div", "forecast-temp", degrees(slot[3], temperature)), air);
  }
  const [, , min, max, rain, gusts, aqi, labelAQI, airLevel, windLevel] = slot;
  const gust = node("div", "forecast-extra", "Gust ", reading(gusts, string(units.wind)));
  gust.style.color = color(windLevel, "#8e98a2");
  const air = node("div", "forecast-aqi", "AQI " + formatNumber(aqi));
  air.style.color = color(airLevel, "#8e98a2");
  if (string(labelAQI)) air.title = labelAQI;
  return node("div", "forecast-slot", name, mark,
    node("div", "forecast-temp", `${degrees(min, temperature)} / ${degrees(max, temperature)}`),
    air, node("div", "forecast-extra", "Rain ", reading(rain, string(units.precipitation), 1)), gust);
}

function renderForecast(outdoor, units, mode, setMode) {
  const forecast = object(outdoor.forecast);
  const header = node("div", "forecast-header");
  const tabs = node("div", "tabs");
  tabs.setAttribute("role", "group");
  tabs.setAttribute("aria-label", "Forecast range");
  for (const [key, label] of [["hours", "Next 24 hours"], ["days", "Next 4 days"]]) {
    const button = node("button", "", label);
    button.type = "button";
    button.dataset.forecast = key;
    button.setAttribute("aria-pressed", String(key === mode));
    button.addEventListener("click", () => setMode(key));
    tabs.append(button);
  }
  header.append(tabs);
  if (forecast.stale === true) header.append(node("span", "stale-label", "Forecast · stale"));
  const slots = list(forecast[mode]);
  const fullDay = mode === "days";
  const label = fullDay ? "Four-day forecast" : "Hourly forecast";
  const body = node("div", "forecast-scroll");
  body.tabIndex = 0;
  body.setAttribute("role", "region");
  body.setAttribute("aria-label", label);
  const grid = node("div", `forecast-grid ${mode}`);
  for (let index = 0; index < (fullDay ? 4 : 12); index++) {
    grid.append(forecastSlot(slots[index], fullDay, units));
  }
  body.append(grid);
  const section = node("section", "subpanel forecast", header,
    slots.some(Array.isArray) ? body : node("p", "empty", "No forecast data"));
  return dimSection(section, forecast.stale === true);
}

function renderFullWeather(card, outdoor, mode, setMode) {
  const units = object(outdoor.units);
  const update = finite(outdoor.ts) ? updated(outdoor.ts * 1000) : "";
  const summary = [string(outdoor.location), "from Aura Link", update].filter(Boolean).join(" · ");
  card.append(node("header", "card-header",
    node("span", "heading", "Outdoor"), node("span", "muted", summary)));
  if (outdoor.stale === true && ![outdoor.weather, outdoor.air, outdoor.forecast].some((section) => section?.stale === true)) {
    card.append(node("p", "status", "Outdoor data is stale"));
  }
  card.append(node("div", "weather-full",
    node("div", "weather-left", renderWeatherNow(object(outdoor.weather), units),
      renderAiring(object(outdoor.airing))),
    node("div", "weather-right", renderAir(object(outdoor.air), units),
      renderForecast(outdoor, units, mode, setMode))));
}

function renderChart(points, level, full) {
  const tint = color(level);
  const figure = node("div", "chart");
  const values = points.filter((point) => finite(point.value)).map((point) => point.value);
  if (values.length === 0) {
    figure.append(node("span", "label", "No CO₂ history"));
    return figure;
  }
  const now = Date.now();
  const bottom = 60;
  const width = 300;
  const lower = Math.min(...values);
  const span = Math.max(100, Math.max(...values) - lower);
  const drawing = svgNode("svg", {
    viewBox: `0 0 ${width} ${bottom}`, preserveAspectRatio: "none",
    role: "img", "aria-label": "CO₂ history over the last six hours",
  });
  const groups = [];
  let group = [];
  for (const point of points) {
    if (!finite(point.value)) {
      if (group.length) groups.push(group);
      group = [];
      continue;
    }
    const x = clamp(1 + (point.time - now) / HISTORY_WINDOW, 0, 1) * width;
    const y = 48 - (point.value - lower) / span * 38;
    group.push([x, y]);
  }
  if (group.length) {
    if (level && group.at(-1)[0] < width) group.push([width, group.at(-1)[1]]);
    groups.push(group);
  }
  const id = "co2-fill";
  const gradient = svgNode("linearGradient", { id, x2: "0", y2: "100%" });
  gradient.append(svgNode("stop", { "stop-color": tint, "stop-opacity": level === "caution" ? 0.30 : 0.28 }),
    svgNode("stop", { offset: "100%", "stop-color": tint, "stop-opacity": 0 }));
  const defs = svgNode("defs", {});
  defs.append(gradient);
  drawing.append(defs);
  for (const track of groups) {
    const line = track.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(" L");
    if (track.length === 1) {
      drawing.append(svgNode("circle", { cx: track[0][0], cy: track[0][1], r: 2, fill: tint }));
    } else {
      drawing.append(svgNode("path", {
        d: `M${line} L${track.at(-1)[0]} ${bottom} L${track[0][0]} ${bottom}Z`,
        fill: `url(#${id})`,
      }), svgNode("path", {
        d: "M" + line, fill: "none", stroke: tint, "stroke-width": 1.6,
        "vector-effect": "non-scaling-stroke", "stroke-linejoin": "round",
      }));
    }
  }
  figure.append(drawing);
  if (full) figure.append(node("div", "chart-axis",
    node("span", "", "6 h ago"), node("span", "", "CO₂ · 6 h"), node("span", "", "now")));
  return figure;
}

function findAura(data, id) {
  return id ? data.auras.find((aura) => aura.id === id) : data.auras[0];
}

// Direct MQTT normally publishes every 30 seconds. Allow missed updates
// without treating old numeric states from HA as a live monitor.
const ROOM_FRESH_MS = 2 * MINUTE;
function freshRoomMetrics(hass, aura, now) {
  const fresh = new Map();
  let expires = Infinity;
  for (const key of ["co2", ...metrics.map(([key]) => key)]) {
    const metric = readMetric(hass, aura, key, false);
    const reported = stateTime(hass?.states?.[metric.id]?.last_reported);
    const sampleTime = finite(reported) ? reported : metric.updatedAt;
    const deadline = sampleTime + ROOM_FRESH_MS;
    if (!finite(metric.value) || !finite(deadline) || deadline <= now || sampleTime > now + ROOM_FRESH_MS) continue;
    fresh.set(key, metric);
    expires = Math.min(expires, deadline);
  }
  if (!fresh.size || (fresh.size === 1 && fresh.has("rssi_dbm"))) return null;
  return { fresh, expires };
}

function renderRoom(card, data, hass, config, aura, points, direct) {
  const full = config.size === "full";
  const zones = list(data.home?.zones);
  const zone = string(aura.zone) ? zones.find((item) => item?.id === aura.zone) : null;
  const offlineStatus = !data.online ? "Hub offline" : aura.online !== true ? "Aura offline" : "";
  const offline = Boolean(offlineStatus) && !direct;
  const metricFor = (key) => direct ? direct.fresh.get(key) ?? EMPTY : readMetric(hass, aura, key);
  const roomLevel = offlineStatus ? undefined : zone?.level;
  const tint = color(roomLevel);
  const co2 = metricFor("co2");
  const co2Level = !offlineStatus && finite(co2.value) ? co2.level ?? "good" : null;
  const name = string(config.name) || string(zone?.name) || string(aura.name) || "Aura";
  const heading = node("header", "card-header",
    icon(roomIcon(zone?.icon)), node("span", "room-name", name));
  let line = direct ? "" : string(zone?.line?.text);
  const prefix = [string(zone?.name), name].find((label) => label && line.startsWith(label + ": "));
  if (prefix) {
    line = line.slice(prefix.length + 2);
    line = line.charAt(0).toUpperCase() + line.slice(1);
  }
  if (full && line) {
    heading.append(pill(line, color(offline ? null : zone.line.level ?? zone.level)));
  } else if (!full) {
    const indicator = dot(tint, "room-dot");
    indicator.style.color = tint;
    indicator.title = offlineStatus || line || "Room status";
    heading.append(indicator);
  }
  card.style.setProperty("--level", tint);
  card.dataset.level = levelIndex(roomLevel) < 0 ? "unknown" : roomLevel;
  card.classList.toggle("aura-offline", offline);
  card.append(heading);
  if (full) {
    const info = [string(aura.model), updated(co2.updatedAt)].filter(Boolean);
    if (info.length) card.append(node("div", "room-details", info.join(" · ")));
  }
  if (offlineStatus) card.append(node("p", "status", offlineStatus));
  if (zone?.no_data === true && !offline && !direct) card.append(node("p", "status", "Room data unavailable"));
  const co2Label = node("div", "co2-label", "CO₂");
  const primary = readingText(formatRoomMetric(hass, co2, "co2", 0), co2.unit || "ppm", "co2-value");
  if (!direct) {
    co2Label.style.color = co2Level === "good" ? "#7d8790" : color(co2Level);
    if (!co2Level) primary.style.color = color(co2Level);
  }
  card.append(co2Label, primary);
  const current = object(data.home?.current);
  if (!direct && full && string(aura.zone) && current.zone === aura.zone && string(current.action)) {
    card.append(node("p", "room-action", current.action));
  }
  const scaleColors = direct ? COLORS.map(() => GRAY) : COLORS;
  card.append(scale(scaleColors, co2Position(co2.value), "co2-scale"));
  if (full && !direct) card.append(node("div", "scale-labels", ...["Fresh", "Watch", "High", "Hazard"].map((label) =>
    node("span", "", label))));
  card.append(renderChart(points, co2Level, full));
  if (full) {
    const cells = [];
    for (const [key, label, decimals] of metrics) {
      const metric = metricFor(key);
      const value = formatRoomMetric(hass, metric, key, decimals);
      if (value === null) continue;
      cells.push(measureReading(label, readingText(value, metric.unit), offline ? null : metric.level));
    }
    if (cells.length) card.append(node("div", "room-metrics", ...cells));
  } else {
    const cells = [["temperature", "Temp", 1], ["humidity", "RH", 0], ["pm25", "PM2.5", 0]]
      .map(([key, label, decimals]) => {
        const metric = metricFor(key);
        const unit = key === "humidity" ? "%" : "";
        const number = readingText(formatRoomMetric(hass, metric, key, decimals), unit);
        if (!offline && levelIndex(metric.level) >= 0) number.style.color = color(metric.level);
        return node("div", "", number, node("div", "label", label));
      });
    card.append(node("div", "room-quick", ...cells));
  }
}

const labels = { ring: "Aura Ring", weather: "Aura Weather", map: "Aura Map", room: "Aura Room" };
const sizeSelector = {
  name: "size", default: "compact",
  selector: { select: { mode: "dropdown", options: [
    { value: "compact", label: "Compact" }, { value: "full", label: "Full" },
  ] } },
};
const nameSelector = { name: "name", selector: { text: {} } };
let editorFeed;

class AuraCard extends (globalThis.HTMLElement ?? class {}) {
  defaultSize = "compact";
  config = { size: "compact" };
  stream = { status: "loading", data: null };
  mode = "hours";
  observedStates = [];

  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    const styles = node("link");
    styles.rel = "stylesheet";
    styles.href = assetUrl("aura-cards.css");
    this.surface = node("ha-card", "card");
    // The shadow stylesheet loads asynchronously. Skip the unstyled first frame.
    this.surface.hidden = true;
    const show = () => { this.surface.hidden = false; };
    styles.addEventListener("load", show, { once: true });
    styles.addEventListener("error", show, { once: true });
    root.append(styles, this.surface);
  }

  connectedCallback() {
    if (!this.bind()) this.refresh();
  }

  disconnectedCallback() {
    this.unbind();
  }

  setConfig(config) {
    if (!record(config)) throw new Error("Aura card configuration is required.");
    if (config.size !== undefined && !["compact", "full"].includes(config.size)) {
      throw new Error("Choose Compact or Full for the card size.");
    }
    this.config = { ...config, size: config.size ?? this.defaultSize };
    if (this.isConnected) this.refresh();
  }

  set hass(hass) {
    this.homeAssistant = hass;
    if (!this.isConnected) return;
    const changedConnection = this.bind();
    if (changedConnection || this.kind !== "room") return;
    const states = observedRoomValues(hass, this.selectedAura());
    if (states.length !== this.observedStates.length || states.some((state, index) => state !== this.observedStates[index])) {
      this.refresh();
    }
  }

  static getStubConfig() {
    return { size: "compact" };
  }

  static getConfigForm() {
    return { schema: [sizeSelector], computeLabel: () => "Size" };
  }

  getGridOptions() {
    const { columns, minColumns } = cardLayout(this.kind, this.config.size);
    return { columns, min_columns: minColumns, rows: "auto" };
  }

  getCardSize() {
    return cardLayout(this.kind, this.config.size).masonry;
  }

  bind() {
    const connection = this.homeAssistant?.connection;
    if (connection === this.connection) return false;
    this.unbind();
    if (typeof connection?.subscribeMessage === "function") {
      this.connection = connection;
      this.feed = cardsFeed(connection);
      if (this.kind === "room") editorFeed = this.feed;
      this.releaseFeed = this.feed.listen((stream) => {
        this.stream = stream;
        this.refresh();
      });
    } else {
      this.refresh();
    }
    return true;
  }

  unbind() {
    clearTimeout(this.roomFreshnessTimeout);
    this.releaseFeed?.();
    this.releaseFeed = undefined;
    this.chart?.release();
    this.chart = undefined;
    this.chartId = "";
    this.chartGeneration = undefined;
    this.feed = undefined;
    this.connection = undefined;
    this.stream = { status: "loading", data: null };
  }

  selectedAura() {
    return this.kind === "room" && this.stream.data
      ? findAura(this.stream.data, string(this.config.aura)) : undefined;
  }

  syncHistory(aura) {
    const hass = this.homeAssistant;
    this.observedStates = observedRoomValues(hass, aura);
    const id = metricEntityId(aura, "co2");
    const disconnected = this.stream.status === "disconnected";
    if (!disconnected && this.feed && (id !== this.chartId || this.chartGeneration !== this.feed.generation)) {
      this.chart?.release();
      this.chart = id ? watchHistory(this.feed, hass, id, () => this.render()) : undefined;
      this.chartId = id;
      this.chartGeneration = this.feed.generation;
    }
    if (id === this.chartId) this.chart?.update(hass?.states?.[id]);
  }

  refresh() {
    if (this.kind === "room") this.syncHistory(this.selectedAura());
    this.render();
  }

  render() {
    clearTimeout(this.roomFreshnessTimeout);
    const card = this.surface;
    const { data, status } = this.stream;
    const full = this.config.size === "full";
    const aura = this.selectedAura();
    const focused = this.shadowRoot.activeElement?.dataset.forecast;
    const scroll = card.querySelector(".forecast-scroll")?.scrollLeft;
    const oldMode = card.querySelector(".forecast-grid")?.classList.contains(this.mode);
    card.className = `card ${this.kind} ${full ? "full" : "compact"}`;
    card.setAttribute("aria-label", labels[this.kind]);
    card.removeAttribute("data-level");
    card.style.removeProperty("--level");
    card.replaceChildren();
    this.setTap(card, this.kind === "ring" ? this.ringTap() : this.moreInfoTap(aura));
    if (!data) {
      const message = {
        loading: "Loading Aura data…",
        unconfigured: "Set up Aura AQ and pair a Hub in Home Assistant.",
        ambiguous: "Aura cards need a single paired Hub.",
        invalid: "Aura data is unavailable.",
        disconnected: "Home Assistant is offline.",
      };
      card.append(node("div", "empty-state", node("div", "heading", labels[this.kind]),
        node("p", "empty", message[status] || "Aura data is unavailable.")));
      return;
    }
    const display = node("div", "display");
    card.append(display);
    const showStatus = (message) => card.prepend(node("p", "status banner", message));
    const now = Date.now();
    const direct = status === "ready" && !data.online && aura
      ? freshRoomMetrics(this.homeAssistant, aura, now) : null;
    if (direct && this.isConnected) {
      this.roomFreshnessTimeout = setTimeout(() => this.render(), direct.expires - now);
    }
    if ((!data.online && !direct) || status !== "ready") display.classList.add("dimmed");
    if (status === "disconnected") showStatus("Home Assistant offline · last data");
    else if (status === "invalid") showStatus("Aura data unavailable · last data");
    else if (!data.online && (this.kind === "weather" || (this.kind === "room" && !aura))) {
      showStatus("Hub offline · last data");
    }
    if (this.kind === "ring") {
      renderRing(display, data, this.config);
    } else if (this.kind === "weather" || this.kind === "map") {
      if (!data.outdoor || this.kind === "map") {
        display.append(node("div", "empty-state", node("div", "heading", this.kind === "map" ? labels.map : "Outdoor"),
          node("p", "empty", data.outdoor ? "Update your Hub to see the map." : "No weather from Aura AQ Link.")));
      } else if (full) {
        renderFullWeather(display, data.outdoor, this.mode, (mode) => {
          if (this.mode !== mode) {
            this.mode = mode;
            this.render();
          }
        });
      } else {
        renderCompactWeather(display, data.outdoor);
      }
    } else if (aura) {
      renderRoom(display, data, this.homeAssistant, this.config, aura, this.chart?.points() ?? [], direct);
      card.dataset.level = display.dataset.level;
      card.style.setProperty("--level", display.style.getPropertyValue("--level"));
      card.classList.toggle("aura-offline", display.classList.contains("aura-offline"));
    } else {
      display.append(node("div", "empty-state", node("div", "heading", "Aura Room"),
        node("p", "empty", string(this.config.aura) ? "This Aura is no longer available." : "No Aura monitors found.")));
    }
    const viewport = card.querySelector(".forecast-scroll");
    if (oldMode && viewport) viewport.scrollLeft = scroll;
    if (focused) card.querySelector(`[data-forecast="${focused}"]`)?.focus({ preventScroll: true });
  }

  moreInfoTap(aura) {
    const entityId = metricEntityId(aura, "co2");
    return entityId && (() => this.fire("hass-more-info", { entityId }));
  }

  ringTap() {
    // Home Assistant runs the action chosen in the card editor.
    const action = string(this.config.tap_action?.action);
    return action && action !== "none"
      && (() => this.fire("hass-action", { config: this.config, action: "tap" }));
  }

  fire(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true }));
  }

  setTap(card, open) {
    card.classList.toggle("clickable", Boolean(open));
    if (!open) {
      card.removeAttribute("role");
      card.removeAttribute("tabindex");
      card.onclick = null;
      card.onkeydown = null;
      return;
    }
    card.setAttribute("role", "button");
    card.tabIndex = 0;
    card.onclick = open;
    card.onkeydown = (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      open();
    };
  }
}

export class AuraRingCard extends AuraCard {
  kind = "ring";
  defaultSize = "full"; // Rings added before this setting existed keep their look.
  static getStubConfig() { return { size: "full" }; }
  static getConfigForm() {
    return {
      schema: [
        { ...sizeSelector, default: "full" },
        nameSelector,
        // The ring has no entity, so actions that need one are left out.
        { name: "tap_action", selector: { ui_action: {
          actions: ["navigate", "url", "perform-action", "none"], default_action: "none",
        } } },
      ],
      computeLabel: (field) => ({ size: "Size", name: "Name (optional)", tap_action: "Tap behavior" })[field.name],
    };
  }
}

export class AuraWeatherCard extends AuraCard {
  kind = "weather";
}

export class AuraRoomCard extends AuraCard {
  kind = "room";

  static async getStubConfig(hass) {
    if (typeof hass?.connection?.subscribeMessage !== "function") return { size: "compact" };
    const feed = cardsFeed(hass.connection);
    editorFeed = feed;
    const data = await feed.firstSnapshot();
    const first = data?.auras[0];
    return first ? { size: "compact", aura: first.id } : { size: "compact" };
  }

  static async getConfigForm() {
    const feed = editorFeed;
    const data = feed?.listeners.size ? await feed.firstSnapshot() : null;
    const zones = list(data?.home?.zones);
    const options = (data?.auras ?? feed?.choices ?? []).map((aura) => {
      const zone = zones.find((item) => item?.id === aura.zone);
      const label = [string(zone?.name), string(aura.name), string(aura.model)]
        .filter((part, index, all) => part && all.indexOf(part) === index).join(" · ");
      return { value: aura.id, label: label || aura.id };
    });
    return {
      schema: [
        { name: "aura", selector: { select: { mode: "dropdown", custom_value: options.length === 0, options } } },
        sizeSelector,
        nameSelector,
      ],
      computeLabel: (field) => ({ aura: "Aura", name: "Name (optional)", size: "Size" })[field.name],
    };
  }
}

const options = (...rows) => rows.map(([value, label]) => ({ value, label }));
const layerOptions = options(["rain", "Rain"], ["air", "Air"], ["smoke", "Smoke"], ["dust", "Dust"], ["heat", "Heat"]);
const choice = (name, first, ...rows) => ({
  name, default: first[0], selector: { select: { mode: "dropdown", options: options(first, ...rows) } },
});

export class AuraMapCard extends AuraCard {
  kind = "map";
  // The settings window shows what is written here, so a new card starts with everything it uses.
  static getStubConfig() {
    return { layers: ["rain", "air", "smoke", "dust", "heat"], start_layer: "auto", values: ["wind", "humidity", "pressure", "air"],
      hours: "6", wind: "calm", start_scale: "normal", hide_controls: true };
  }
  static getConfigForm() {
    return {
      schema: [
        nameSelector,
        { name: "layers", selector: { select: { mode: "list", multiple: true, options: layerOptions } } },
        { name: "start_layer", default: "auto", selector: { select: { mode: "dropdown",
          options: [{ value: "auto", label: "Auto" }, ...layerOptions] } } },
        { name: "values", selector: { select: { mode: "list", multiple: true, options: options(["wind", "Wind"],
          ["humidity", "Humidity"], ["pressure", "Pressure"], ["air", "Air quality"], ["pm25", "PM2.5"]) } } },
        choice("hours", ["6", "6 hours"], ["12", "12 hours"], ["24", "24 hours"], ["off", "Off"]),
        choice("wind", ["calm", "Calm"], ["normal", "Normal"], ["off", "Off"]),
        choice("start_scale", ["normal", "Normal"], ["near", "Near"], ["wide", "Wide"], ["widest", "Widest"]),
        { name: "hide_controls", default: true, selector: { boolean: {} } },
      ],
      computeLabel: (field) => ({ name: "Name (optional)", layers: "Layers", start_layer: "Start layer",
        values: "Values at the top (up to 4)", hours: "Forecast", wind: "Wind", start_scale: "Start scale",
        hide_controls: "Hide controls when idle" })[field.name],
    };
  }

  connectedCallback() {
    super.connectedCallback();
    this.map?.connect();
  }

  disconnectedCallback() {
    this.map?.disconnect();
    super.disconnectedCallback();
  }

  render() {
    const { data, status } = this.stream;
    // Without the Link subscription there is no weather and no place. An older Hub sends only the weather.
    if (!finite(data?.outdoor?.latitude) || !finite(data.outdoor.longitude) || !this.homeAssistant) {
      this.map?.disconnect();
      this.map = undefined;
      super.render();
      return;
    }
    if (!this.map) {
      this.openMap();
      return;
    }
    const notice = { disconnected: "Home Assistant offline · last data", invalid: "Aura data unavailable · last data" }[status]
      ?? (data.online ? "" : "Hub offline · last data");
    this.map.update({ config: this.config, outdoor: data.outdoor, hass: this.homeAssistant, notice });
  }

  // The map code is only loaded on dashboards that have a map.
  async openMap() {
    if (this.opening) return;
    this.opening = true;
    try {
      const { AuraMap } = await import(assetUrl("aura-map.js"));
      const map = new AuraMap({ assetUrl, node, icon, weatherIcon, formatNumber, compass, color, updated });
      this.surface.className = "card map-card";
      this.surface.setAttribute("aria-label", labels.map);
      this.surface.replaceChildren(map.root);
      this.map = map;
      if (this.isConnected) map.connect();
      this.render();
    } catch (error) {
      console.error("Aura Map could not start", error);
    } finally {
      this.opening = false;
    }
  }
}

function registerCards() {
  const registry = window.customElements;
  if (![...document.fonts].some((font) => font.family === "AuraManrope")) {
    document.fonts.add(new FontFace("AuraManrope",
      `url("${assetUrl("fonts/manrope.woff2")}") format("woff2")`, { weight: "200 600" }));
  }
  window.customCards ??= [];
  const cards = [
    ["aura-ring-card", AuraRingCard, labels.ring, "See room and outdoor conditions in one ring."],
    ["aura-weather-card", AuraWeatherCard, labels.weather, "See outdoor weather, air quality and the forecast."],
    ["aura-map-card", AuraMapCard, labels.map, "See rain, wind, smoke, dust and heat around your home."],
    ["aura-room-card", AuraRoomCard, labels.room, "See one Aura’s readings and six hours of CO₂ history."],
  ];
  for (const [type, element, name, description] of cards) {
    if (!registry.get(type)) registry.define(type, element);
    if (!window.customCards.some((entry) => entry.type === type)) {
      window.customCards.push({ type, name, description, preview: true });
    }
  }
}

if (globalThis.window?.customElements) {
  if (window.latestJS) {
    // The scoped polyfill also defines native stand-ins, so this wait survives a registry swap.
    window.customElements.whenDefined("home-assistant").then(registerCards);
  } else {
    registerCards();
  }
}
