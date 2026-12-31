// The forecast map behind the Aura Map card. aura-cards.js loads it when a map is on the page.

export const HOUR = 3_600_000;
const RAD = Math.PI / 180;
const EARTH_KM = 6371;
const KM_PER_PIXEL = 1.28;
const CELL = 5; // the colour field is painted this many times smaller, then smoothed
const FRAME_MS = 1000 / 30;
const AHEAD = 24;
export const LAYERS = ["rain", "air", "smoke", "dust", "heat"];
const SCALES = { widest: 0.25, wide: 0.5, normal: 1, near: 2 };
const STEPS = Object.keys(SCALES);
const NAMES = { auto: "Auto", rain: "Rain", air: "Air", smoke: "Smoke", dust: "Dust", heat: "Heat" };
const ACCENTS = { rain: "#7cb4ea", air: "#5fd39b", smoke: "#c2b4a4", dust: "#e3b46c", heat: "#e9a35a" };
const ICONS = {
  auto: "map/auto", rain: "weather/rain-moderate", air: "map/air",
  smoke: "map/smoke", dust: "map/dust", heat: "map/heat",
};
const WET = 0.2; // mm/h; weaker rain is hardly visible on the map

const finite = (value) => typeof value === "number" && Number.isFinite(value);
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const wrap = (value, size) => ((value % size) + size) % size;
const mix = (a, b, f) => a + (b - a) * f;
const smooth = (from, to, value) => {
  const t = clamp((value - from) / (to - from), 0, 1);
  return t * t * (3 - 2 * t);
};
const mercator = (latitude) => Math.log(Math.tan(Math.PI / 4 + clamp(latitude, -85, 85) * RAD / 2));
const latitudeAt = (y) => (2 * Math.atan(Math.exp(y)) - Math.PI / 2) / RAD;

// Colours. Each stop is [value, red, green, blue, opacity].
const RAMPS = {
  rain: { log: true, max: 20, ticks: [0.1, 0.4, 1, 3, 8, 20],
    stops: [[0.1, 44, 88, 148, 0], [0.25, 44, 88, 148, 0.4], [0.7, 58, 122, 190, 0.56], [2, 90, 160, 224, 0.68],
      [5, 140, 198, 244, 0.78], [12, 200, 232, 255, 0.86], [20, 226, 243, 255, 0.9]] },
  snow: { log: true, max: 20,
    stops: [[0.1, 112, 100, 172, 0], [0.25, 112, 100, 172, 0.4], [0.7, 146, 132, 208, 0.56], [2, 182, 168, 236, 0.7],
      [5, 214, 204, 250, 0.8], [12, 236, 229, 255, 0.88]] },
  air: { root: true, max: 200, ticks: [0, 12, 35, 55, 100, 150],
    stops: [[0, 63, 191, 127, 0.2], [12, 63, 191, 127, 0.22], [35, 214, 200, 80, 0.3], [55, 238, 160, 69, 0.4],
      [100, 230, 86, 95, 0.48], [150, 180, 60, 130, 0.54]] },
  smoke: { root: true, max: 0.4, ticks: [0.02, 0.05, 0.12, 0.2, 0.3],
    stops: [[0.02, 92, 84, 76, 0], [0.05, 128, 116, 103, 0.36], [0.12, 160, 147, 133, 0.56], [0.2, 192, 178, 162, 0.7],
      [0.3, 214, 202, 188, 0.8]] },
  dust: { root: true, max: 1, ticks: [0.05, 0.1, 0.2, 0.4, 0.7],
    stops: [[0.05, 110, 85, 48, 0], [0.1, 150, 114, 62, 0.34], [0.2, 184, 137, 74, 0.5], [0.4, 214, 168, 98, 0.62],
      [0.7, 238, 196, 126, 0.74]] },
  heat: { min: -30, max: 45, ticks: [-20, -10, 0, 10, 20, 30, 40],
    stops: [[-30, 126, 96, 214, 0.36], [-15, 84, 104, 236, 0.36], [0, 58, 148, 226, 0.34], [10, 80, 192, 190, 0.32],
      [18, 126, 205, 150, 0.32], [25, 240, 200, 95, 0.36], [32, 245, 145, 60, 0.4], [40, 235, 80, 60, 0.46]] },
};
const TABLE = 1024;

export function rampColor(name, value) {
  const { stops } = RAMPS[name];
  if (value <= stops[0][0]) return stops[0].slice(1);
  const next = stops.findIndex((stop) => value <= stop[0]);
  if (next < 0) return stops.at(-1).slice(1);
  const f = (value - stops[next - 1][0]) / (stops[next][0] - stops[next - 1][0]);
  return stops[next].slice(1).map((channel, index) => mix(stops[next - 1][index + 1], channel, f));
}

// Rain is kept and smoothed on a logarithmic scale, the way Link packs it: weak and strong rain keep their shape.
const packRain = (rate) => Math.log1p(8 * rate);
const rainRate = (packed) => Math.expm1(packed) / 8;

function tableIndex({ root, log, min = 0, max }, value) {
  const f = clamp(log ? value / packRain(max) : (value - min) / (max - min), 0, 1);
  return ((root ? Math.sqrt(f) : f) * (TABLE - 1)) | 0;
}

const SEEN = packRain(0.1);

const tables = Object.fromEntries(Object.entries(RAMPS).map(([name, { root, log, min = 0, max }]) => {
  const table = new Uint8ClampedArray(TABLE * 4);
  for (let i = 0; i < TABLE; i++) {
    const f = i / (TABLE - 1);
    const [r, g, b, a] = rampColor(name, log ? rainRate(f * packRain(max)) : min + (root ? f * f : f) * (max - min));
    table.set([r, g, b, a * 255], i * 4);
  }
  return [name, table];
}));

function legendGradient(name) {
  const { ticks } = RAMPS[name];
  const colors = ticks.map((value, index) => {
    const [r, g, b] = rampColor(name, value);
    return `rgb(${r | 0},${g | 0},${b | 0}) ${Math.round(100 * index / (ticks.length - 1))}%`;
  });
  return `linear-gradient(90deg, ${colors.join(", ")})`;
}

// The map is a Mercator picture with the home at a fixed point of the card.
export function createView(width, height, home, scale) {
  const perRadian = EARTH_KM * Math.cos(clamp(home.latitude, -75, 75) * RAD) / KM_PER_PIXEL * SCALES[scale];
  const originY = mercator(home.latitude);
  return {
    width, height, scale, home,
    x: (longitude) => home.x + (longitude - home.longitude) * RAD * perRadian,
    y: (latitude) => home.y - (mercator(latitude) - originY) * perRadian,
    longitude: (x) => home.longitude + (x - home.x) / perRadian / RAD,
    latitude: (y) => latitudeAt(originY + (home.y - y) / perRadian),
  };
}

function viewArea(view) {
  return { west: view.longitude(0), east: view.longitude(view.width),
    north: view.latitude(0), south: view.latitude(view.height) };
}

// Keep only the part of a world grid that the card can show.
export function cutGrid(grid, area, channels) {
  const period = Math.round(360 / grid.step);
  const left = Math.floor((area.west - grid.west) / grid.step) - 2;
  const columns = Math.ceil((area.east - area.west) / grid.step) + 6;
  const top = clamp(Math.floor((grid.north - area.north) / grid.step) - 2, 0, grid.height - 1);
  const bottom = clamp(Math.ceil((grid.north - area.south) / grid.step) + 3, 0, grid.height - 1);
  const rows = bottom - top + 1;
  const values = channels.map((read) => {
    const part = new Float32Array(columns * rows);
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < columns; x++) {
        part[y * columns + x] = read((y + top) * grid.width + wrap(x + left, period));
      }
    }
    return part;
  });
  return { values, columns, rows, step: grid.step, west: grid.west + left * grid.step,
    north: grid.north - top * grid.step,
    coverNorth: grid.north, coverSouth: grid.north - (grid.height - 1) * grid.step };
}

function spline(t) {
  const u = 1 - t;
  return [u * u * u / 6, (3 * t * t * t - 6 * t * t + 4) / 6, (3 * u * u * u - 6 * u * u + 4) / 6, t * t * t / 6];
}

// The same smoothness, but the curve goes through the values: the core of a shower stays as strong as it is.
function sharpSpline(t) {
  return [t * (t * (2 - t) - 1) / 2, (t * t * (3 * t - 5) + 2) / 2, t * (t * (4 - 3 * t) + 1) / 2, t * t * (t - 1) / 2];
}

function place(position, size, sharp) {
  const cell = Math.floor(position), weights = (sharp ? sharpSpline : spline)(position - cell);
  return { cells: [-1, 0, 1, 2].map((offset) => clamp(cell + offset, 0, size - 1)), weights };
}

// A smooth value at each longitude and latitude, without the squares of the forecast grid.
export function sampleGrid(part, channel, longitudes, latitudes) {
  const { columns, rows, step, sharp } = part;
  const values = part.values[channel];
  const across = longitudes.map((longitude) => place((longitude - part.west) / step, columns, sharp));
  const lines = new Map();
  const line = (row) => {
    if (!lines.has(row)) {
      lines.set(row, Float32Array.from(across, ({ cells, weights }) =>
        cells.reduce((sum, cell, index) => sum + values[row * columns + cell] * weights[index], 0)));
    }
    return lines.get(row);
  };
  const out = new Float32Array(longitudes.length * latitudes.length);
  latitudes.forEach((latitude, y) => {
    const target = out.subarray(y * longitudes.length, (y + 1) * longitudes.length);
    if (latitude > part.coverNorth || latitude < part.coverSouth) {
      target.fill(NaN);
      return;
    }
    const { cells, weights } = place((part.north - latitude) / step, rows, sharp);
    const [a, b, c, d] = cells.map(line);
    for (let x = 0; x < target.length; x++) {
      target[x] = a[x] * weights[0] + b[x] * weights[1] + c[x] * weights[2] + d[x] * weights[3];
    }
  });
  return out;
}

// Where the rain goes from one hour to the next, in degrees. Each block of the first picture looks for itself in the second.
export function findMotion(a, b) {
  const { columns, rows, step } = a;
  const block = Math.max(1, Math.round(1 / step)), reach = Math.round(2 / step), half = Math.round(1.75 / step);
  const stride = Math.max(1, Math.round(0.5 / step));
  const width = Math.ceil(columns / block) + 1, height = Math.ceil(rows / block) + 1;
  let east = new Float32Array(width * height), north = new Float32Array(width * height), weight = new Float32Array(width * height);
  // A dry margin around both pictures saves asking at every step whether a point is still inside.
  const margin = half + reach + block, line = columns + 2 * margin;
  const [from, to] = [a, b].map(({ values }) => {
    const wide = new Float32Array(line * (rows + 2 * margin));
    for (let y = 0; y < rows; y++) wide.set(values[0].subarray(y * columns, (y + 1) * columns), (y + margin) * line + margin);
    return wide;
  });
  const points = [], ways = [];
  for (let y = -half; y <= half; y += stride) for (let x = -half; x <= half; x += stride) points.push(y * line + x);
  for (let y = -reach; y <= reach; y++) for (let x = -reach; x <= reach; x++) ways.push([x, y, (x * x + y * y) / (reach * reach)]);
  ways.sort((one, two) => one[2] - two[2]); // the likely answers first, then the others are given up early
  for (let row = 0; row < height; row++) {
    for (let column = 0; column < width; column++) {
      const center = (row * block + margin) * line + column * block + margin;
      let energy = 0;
      for (const point of points) energy += from[center + point] ** 2;
      if (energy < 1) continue;
      let best = Infinity, bestX = 0, bestY = 0;
      for (const [x, y, distance] of ways) {
        const other = center + y * line + x;
        let miss = energy * 0.15 * distance; // of two equal answers the shorter way is right
        for (let i = 0; i < points.length && miss < best; i++) {
          const difference = from[center + points[i]] - to[other + points[i]];
          miss += difference * difference;
        }
        if (miss < best) {
          best = miss;
          bestX = x;
          bestY = y;
        }
      }
      const at = row * width + column;
      weight[at] = energy;
      east[at] = bestX * step * energy;
      north[at] = -bestY * step * energy;
    }
  }
  // Neighbours move together, and dry places follow the nearest rain.
  const blur = (values) => values.map((_, at) => {
    const x = at % width, y = (at - x) / width;
    let sum = 0;
    for (let j = -1; j <= 1; j++) {
      for (let i = -1; i <= 1; i++) {
        sum += values[clamp(y + j, 0, height - 1) * width + clamp(x + i, 0, width - 1)] * (i ? 1 : 2) * (j ? 1 : 2);
      }
    }
    return sum / 16;
  });
  for (let pass = 0; pass < 4; pass++) [east, north, weight] = [blur(east), blur(north), blur(weight)];
  const degrees = (values) => values.map((value, at) => value / (weight[at] + 0.01));
  return { values: [degrees(east), degrees(north)], columns: width, rows: height, step: block * step, west: a.west, north: a.north,
    coverNorth: a.coverNorth, coverSouth: a.coverSouth };
}

export function bracket(times, time, early = HOUR) {
  if (!times.length || time > times.at(-1) || time < times[0] - early) return null;
  const next = times.findIndex((value) => value >= time);
  if (next === 0 || times[next] === time) return [times[next], times[next], 0];
  return [times[next - 1], times[next], (time - times[next - 1]) / (times[next] - times[next - 1])];
}

// Outlines from Natural Earth, packed by dev/build_map_outlines.py.
export function readOutlines(buffer) {
  const bytes = new Uint8Array(buffer);
  let at = 0;
  const next = () => {
    let value = 0, shift = 0, byte;
    do {
      byte = bytes[at++];
      value |= (byte & 127) << shift;
      shift += 7;
    } while (byte & 128);
    return (value >>> 1) ^ -(value & 1);
  };
  return ["land", "lakes", "borders", "states"].map(() => Array.from({ length: next() }, () => {
    const count = next();
    const line = { points: new Float32Array(count * 2), west: 181, east: -181, south: 91, north: -91 };
    let x = 0, y = 0;
    for (let i = 0; i < count; i++) {
      x += next();
      y += next();
      const longitude = x / 200, latitude = y / 200;
      line.points[i * 2] = longitude;
      line.points[i * 2 + 1] = latitude;
      line.west = Math.min(line.west, longitude);
      line.east = Math.max(line.east, longitude);
      line.south = Math.min(line.south, latitude);
      line.north = Math.max(line.north, latitude);
    }
    return line;
  }));
}

function tracePath(context, lines, view, closed, seam = false) {
  const area = viewArea(view);
  context.beginPath();
  for (const { points, west, east, south, north } of lines) {
    if (north < area.south || south > area.north) continue;
    for (const turn of [-360, 0, 360]) {
      if (east + turn < area.west || west + turn > area.east) continue;
      let lastX = NaN, lastY = NaN, cut = true;
      for (let i = 0; i < points.length; i += 2) {
        const x = view.x(points[i] + turn), y = view.y(points[i + 1]);
        const end = i === 0 || i === points.length - 2;
        if (!end && Math.abs(x - lastX) < 0.7 && Math.abs(y - lastY) < 0.7) continue;
        // Land is cut at the date line. That cut is not a coast.
        const onSeam = seam && Math.abs(points[i]) >= 179.99;
        if (i === 0 || (onSeam && cut)) context.moveTo(x, y);
        else context.lineTo(x, y);
        cut = onSeam;
        lastX = x;
        lastY = y;
      }
      if (closed) context.closePath();
    }
  }
}

let outlines;
function loadOutlines(assetUrl) {
  const read = async (path, as) => {
    const response = await fetch(assetUrl(path));
    if (!response.ok) throw new Error("Map outlines are missing");
    return response[as]();
  };
  outlines ??= Promise.all([read("map/world.bin", "arrayBuffer"), read("map/names.json", "json")])
    .then(([buffer, names]) => {
      const [land, lakes, borders, states] = readOutlines(buffer);
      return { land, lakes, borders, states, names };
    }).catch((error) => {
      outlines = undefined;
      throw error;
    });
  return outlines;
}

async function unzip(text) {
  const bytes = Uint8Array.from(atob(text), (letter) => letter.charCodeAt(0));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new DataView(await new Response(stream).arrayBuffer());
}

// Forecast grids for one card. They come from Link through Home Assistant.
export class Forecast {
  index = null;
  indexTime = 0;
  frames = new Map([...LAYERS, "wind"].map((layer) => [layer, new Map()]));
  wanted = new Set();
  loading = new Set();
  failed = false;
  stopped = false; // the card is not on the page

  constructor(request, area, changed) {
    this.request = request;
    this.area = area;
    this.changed = changed;
  }

  async json(path) {
    const response = await this.request("/api/aura_aq/map" + path);
    if (!response.ok) throw new Error("Map data is unavailable");
    return response.json();
  }

  // Ask again every ten minutes; Home Assistant itself goes to Link once an hour.
  async refresh(now = Date.now()) {
    if (now - this.indexTime < (this.failed ? 1 : 10) * 60_000) return;
    this.indexTime = now;
    try {
      this.index = await this.json("");
      this.failed = false;
      for (const frames of this.frames.values()) {
        for (const time of frames.keys()) if (time < now - 7 * HOUR) frames.delete(time);
      }
      await Promise.all([...this.wanted].map((layer) => this.load(layer)));
    } catch {
      this.failed = true;
      this.changed();
    }
  }

  resume() {
    if (!this.stopped) return;
    this.stopped = false;
    if (this.index) for (const layer of this.wanted) this.load(layer);
  }

  want(layer) {
    if (this.wanted.has(layer)) return;
    this.wanted.add(layer);
    if (this.index) this.load(layer);
  }

  async load(layer) {
    if (this.loading.has(layer)) return;
    this.loading.add(layer);
    try {
      await this.loadFrames(layer);
    } catch {
      this.failed = true; // the next refresh tries again
    } finally {
      this.loading.delete(layer);
      this.changed();
    }
  }

  async loadFrames(layer) {
    const frames = this.frames.get(layer);
    const { weather, air } = this.index;
    if (["air", "smoke", "dust"].includes(layer)) {
      if (!air.run) throw new Error("No air forecast");
      if ([...frames.values()].some((frame) => frame.run === air.run)) return;
      const values = await this.json(`/${layer}?run=${encodeURIComponent(air.run)}`);
      for (const grid of air.grids[layer]) {
        const packed = values[grid.leadtimeHour];
        if (!packed) continue;
        const data = await unzip(packed);
        const read = (index) => {
          const row = grid.height - 1 - Math.floor(index / grid.width); // rows run from south to north
          const value = data.getUint16(2 * (row * grid.width + index % grid.width), true);
          return value === 65535 ? 0 : grid.offset + value * grid.scale;
        };
        const world = { width: grid.width, height: grid.height, west: grid.west, step: grid.degrees,
          north: grid.south + (grid.height - 1) * grid.degrees };
        frames.set(Date.parse(grid.validAt), { ...cutGrid(world, this.area, [read]), run: air.run });
      }
      return;
    }
    if (!weather.run) throw new Error("No weather forecast");
    const now = Date.now();
    const jobs = weather[layer].map(Date.parse)
      .filter((time) => time > now - 3 * HOUR && time < now + (AHEAD + 3) * HOUR && frames.get(time)?.run !== weather.run);
    const worker = async () => {
      for (let time = jobs.shift(); time !== undefined && !this.stopped; time = jobs.shift()) {
        const lead = (time - Date.parse(weather.run)) / HOUR;
        const response = await this.request(`/api/aura_aq/map/${layer}?run=${encodeURIComponent(weather.run)}&lead=${lead}`);
        if (!response.ok) throw new Error("Map layer is unavailable");
        frames.set(time, { ...cutGrid(weather.grids[layer], this.area, await readPicture(layer, await response.blob(), weather.rain_detail)),
          run: weather.run, sharp: layer === "rain" });
        this.changed();
      }
    };
    await Promise.all([worker(), worker(), worker()]);
  }

  pair(layer, time) {
    const frames = this.frames.get(layer);
    // Air data comes every six hours, so its first hour may still be ahead.
    const early = ["air", "smoke", "dust"].includes(layer) ? 6 * HOUR : HOUR;
    const found = bracket([...frames.keys()].sort((a, b) => a - b), time, early);
    return found && [frames.get(found[0]), frames.get(found[1]), found[2]];
  }

  // The values the map shows at one place.
  at(layer, time, { longitude, latitude }) {
    const pair = this.pair(layer, time);
    if (!pair) return [null, null];
    const [a, b] = pair.slice(0, 2).map((frame) => frame.values.map((_, channel) =>
      sampleGrid(frame, channel, [longitude], [latitude])[0]));
    const values = a.map((value, channel) => mix(value, b[channel], pair[2]));
    if (Number.isNaN(values[0])) return [null, null];
    if (layer !== "rain") return values;
    const packed = Math.max(0, values[0]);
    return [rainRate(packed), packed ? clamp(values[1] / packed, 0, 1) : 0];
  }
}

async function readPicture(layer, blob, detail) {
  const bitmap = await createImageBitmap(blob, { colorSpaceConversion: "none" });
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(bitmap, 0, 0);
  const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data;
  bitmap.close();
  if (layer === "heat") return [(index) => pixels[index * 4] / 2 - 50];
  if (layer === "wind") return [0, 1].map((channel) => (index) => (pixels[index * 4 + channel] - 128) / 2);
  // The detailed rain keeps snow in one bit of the same byte.
  const rain = (index) => (pixels[index * 4] & 252) / 48;
  if (detail) return [rain, (index) => pixels[index * 4] & 2 ? rain(index) : 0];
  // The snow share goes together with the amount, so that dry places around do not count as rain.
  return [rain, (index) => rain(index) * pixels[index * 4 + 1] / 255];
}

export function usableZone(timeZone) {
  try {
    return Boolean(timeZone && new Intl.DateTimeFormat("en", { timeZone }));
  } catch {
    return false; // an old browser does not know this name
  }
}

// The Hub counts forecast hours from the start of the local hour, which some countries keep on the half hour.
export function hourStart(now, timeZone) {
  const minute = Number(new Intl.DateTimeFormat("en-GB", { minute: "numeric", timeZone }).format(now));
  return now - now % 60_000 - minute * 60_000;
}

// What the Hub knows about the coming day: now, then every second hour.
export function hubHours(outdoor, now, timeZone) {
  const weather = outdoor.weather ?? {};
  const aqi = outdoor.air?.aqi ?? {};
  const hours = [{ hour: 0, code: weather.code, day: weather.is_day, temperature: weather.temperature,
    aqi: aqi.value, level: aqi.level }];
  const slots = Array.isArray(outdoor.forecast?.hours) ? outdoor.forecast.hours : [];
  const local = Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone }).format(now));
  let late = 0;
  for (const [index, slot] of slots.entries()) {
    const [, hour, half] = /^(\d{1,2})(?::00)?\s*(AM|PM)?$/i.exec(slot?.[0] ?? "") ?? [];
    if (hour === undefined) continue;
    const clock = half ? Number(hour) % 12 + (/pm/i.test(half) ? 12 : 0) : Number(hour);
    late = wrap(local + 2 * (index + 1) - clock, 24); // the Hub may have sent this some hours ago
    break;
  }
  if (late > 12) late = 0;
  slots.forEach((slot, index) => {
    const hour = 2 * (index + 1) - late;
    if (Array.isArray(slot) && hour > 0) {
      hours.push({ hour, code: slot[1], day: slot[2], temperature: slot[3], aqi: slot[4], level: slot[5] });
    }
  });
  return hours;
}

export function hubHour(hours, hour) {
  const next = hours.findIndex((item) => item.hour >= hour);
  if (next < 0) return {};
  const b = hours[next];
  if (b.hour === hour) return b;
  const a = hours[next - 1];
  if (b.hour - a.hour > 3) return {};
  const f = (hour - a.hour) / (b.hour - a.hour);
  const nearest = f > 0.5 ? b : a; // the index and its level always belong to the same hour
  return { ...nearest, hour, temperature: finite(a.temperature) && finite(b.temperature) ? mix(a.temperature, b.temperature, f) : undefined };
}

const WORDS = {
  0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Rime fog", 51: "Light drizzle",
  53: "Drizzle", 55: "Dense drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain",
  65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
  77: "Snow grains", 80: "Rain showers", 81: "Rain showers", 82: "Heavy showers", 85: "Snow showers",
  86: "Snow showers", 95: "Thunderstorm", 96: "Thunder + hail", 97: "Heavy thunder", 99: "Thunder + hail",
};

// Millimetres out of mm/h for every hour.
export function rainTotal(rates) {
  if (!rates.length || rates.includes(null)) return null;
  return rates.reduce((sum, rate) => sum + (rate < 0.1 ? 0 : rate), 0);
}

const ahead = (from, last, clock) => from === 0 ? `for the next ${last} hours` : `until ${clock(last)}`;

// The sentence under the temperature. `rain` holds mm/h at home for every hour from now.
// The weather code decides, as in the headline above: a trace of rain also comes with "Overcast".
export const rainingNow = ({ code, stale } = {}) => stale === true || !finite(code) ? null : code >= 51;

export function rainStory(rain, snow, from, wetNow, clock, amount) {
  const wet = rain.map((value, hour) => hour === 0 && wetNow !== null ? wetNow : value >= WET);
  let hours = rain.findIndex((value) => value === null);
  if (hours < 0) hours = rain.length;
  if (from >= hours) return ["The rain forecast ends here", ""];
  const start = wet.findIndex((value, hour) => hour >= from && hour < hours && value);
  const rest = ahead(from, hours - 1, clock);
  if (start < 0) return [`No rain at home ${rest}`, ""];
  let end = start;
  while (end < hours && wet[end]) end++;
  const spell = rain.slice(start, end);
  const top = Math.max(...spell);
  const share = snow.slice(start, end).reduce((sum, value) => sum + (value ?? 0), 0) / spell.length;
  const kind = share > 0.5 ? "Snow" : share > 0.1 ? "Rain and snow" : "Rain";
  const strength = top < 1 ? "Light" : top < 4 ? "Moderate" : "Heavy";
  // Link packs rain up to 24 mm/h, so above the scale the exact number is not known.
  const most = top > RAMPS.rain.max ? `, more than ${amount(RAMPS.rain.max)}` : top >= WET ? `, up to ${amount(top)}` : "";
  const over = end < hours ? `, dry again by ${clock(end)}` : "";
  if (start > from) return [`${kind} ${kind === "Rain and snow" ? "reach" : "reaches"} home around ${clock(start)}`,
    `${strength}${most}${over}.`];
  return [`${kind} at home ${end < hours ? `until about ${clock(end)}` : rest}`, `${strength}${most}.`];
}

const HAZE = {
  smoke: { name: "Smoke", none: 0.05, some: 0.12, heavy: 0.2 },
  dust: { name: "Dust", none: 0.1, some: 0.2, heavy: 0.4 },
};
export function hazeWord(layer, value) {
  if (!finite(value)) return "";
  const { none, some, heavy } = HAZE[layer];
  return value < none ? "none" : value < some ? "light" : value < heavy ? "medium" : "heavy";
}

export function hazeStory(layer, values, from, clock, nearest) {
  const { name, none } = HAZE[layer];
  const high = values.map((value) => finite(value) && value >= none);
  if (!finite(values[from])) return [`The ${name.toLowerCase()} forecast ends here`, ""];
  let last = values.findIndex((value) => !finite(value));
  last = (last < 0 ? values.length : last) - 1;
  if (high[from]) {
    const end = high.findIndex((value, hour) => hour > from && hour <= last && !value);
    const word = hazeWord(layer, Math.max(...values.slice(from, (end < 0 ? last : end) + 1)));
    return [`${name} in the air over home`, `${word[0].toUpperCase() + word.slice(1)}` +
      (end < 0 ? ` ${ahead(from, last, clock)}.` : `, clears around ${clock(end)}.`)];
  }
  const start = high.findIndex((value, hour) => hour > from && value);
  if (start > 0) return [`${name} reaches home around ${clock(start)}`, "The air near the ground may still be clean."];
  const rest = ahead(from, last, clock);
  return nearest
    ? [`No ${name.toLowerCase()} over home`, `The nearest is about ${nearest.km} km to the ${nearest.side}. It stays away ${rest}.`]
    : [`No ${name.toLowerCase()} near home`, `The sky stays clear of it ${rest}.`];
}

export function autoLayer({ level, smoke, dust, heat, rain }) {
  const reaches = (values, limit) => values.some((value) => finite(value) && value >= limit);
  if (level === "watch" || level === "alert") return "air";
  if (reaches(smoke, HAZE.smoke.some)) return "smoke";
  if (reaches(dust, HAZE.dust.some)) return "dust";
  if (!reaches(rain, WET) && reaches(heat, 32)) return "heat";
  return "rain";
}

export function compassWord(east, north) {
  const names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"];
  return names[Math.round(wrap(Math.atan2(east, north) / RAD, 360) / 45) % 8];
}

const PLAY = ["M8 5.5v13a1 1 0 0 0 1.5.86l10.2-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z",
  "M7.2 5h1.6A1.2 1.2 0 0 1 10 6.2v11.6A1.2 1.2 0 0 1 8.8 19H7.2A1.2 1.2 0 0 1 6 17.8V6.2A1.2 1.2 0 0 1 7.2 5zm8 0h1.6A1.2 1.2 0 0 1 18 6.2v11.6a1.2 1.2 0 0 1-1.2 1.2h-1.6a1.2 1.2 0 0 1-1.2-1.2V6.2A1.2 1.2 0 0 1 15.2 5z"];

export class AuraMap {
  layer = "auto";
  scale = "normal";
  slot = 0;
  time = 0; // hours from now
  playing = false;
  idle = true;
  clock = 0;
  hold = 0;
  legendUntil = 0;
  particles = [];
  timers = {};

  constructor(tools) {
    this.tools = tools;
    const { node } = tools;
    this.root = node("div", "map");
    const canvas = (name) => {
      const element = node("canvas", name);
      element.setAttribute("aria-hidden", "true");
      return element;
    };
    this.canvases = { base: canvas("map-base"), field: canvas("map-field"), wind: canvas("map-wind") };
    this.names = node("div", "map-names");
    this.names.setAttribute("aria-hidden", "true");
    this.homeLabel = node("span", "map-home-label");
    this.homeMark = node("div", "map-home", node("i", "map-pulse"), node("i", "map-point"), this.homeLabel);
    this.now = node("div", "map-now");
    this.stats = node("div", "map-stats");
    this.story = node("div", "map-story");
    this.story.setAttribute("aria-live", "polite");
    this.legend = node("div", "map-legend");
    this.foot = node("div", "map-foot");
    this.root.append(...Object.values(this.canvases), this.names, this.homeMark, node("div", "map-shade-top"),
      node("div", "map-shade-rest"), node("div", "map-shade-controls"),
      node("div", "map-head", node("div", "map-summary", this.now, this.stats), this.story),
      this.zoomButtons(), this.legend, this.layerButtons(), this.timeline(), this.foot);
    this.motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    for (const [name, listener] of [["pointerdown", this.onDown], ["pointermove", this.onMove], ["click", this.onClick],
      ["focusin", this.touched], ["keydown", this.touched]]) this.root.addEventListener(name, listener, true);
    this.resizing = new ResizeObserver(() => {
      this.resize();
      this.render();
    });
    this.seeing = new IntersectionObserver(([entry]) => {
      const watched = entry.intersectionRatio >= 0.4; // the controls open on a card somebody looks at
      if (watched && !this.watched && this.idle) this.timers.open = setTimeout(this.wake, 3000);
      if (!watched) clearTimeout(this.timers.open);
      this.watched = watched;
      this.inView = entry.isIntersecting; // any part of the card loads and moves
      this.run();
    }, { threshold: [0, 0.4] });
  }

  button(className, label, press, ...content) {
    const element = this.tools.node("button", className, ...content);
    element.type = "button";
    if (label) element.setAttribute("aria-label", label);
    element.addEventListener("click", press);
    return element;
  }

  sign(path, filled) {
    const drawing = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    drawing.setAttribute("viewBox", "0 0 24 24");
    drawing.setAttribute("aria-hidden", "true");
    const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
    line.setAttribute("d", path);
    line.setAttribute(filled ? "fill" : "stroke", "currentColor");
    if (!filled) {
      line.setAttribute("fill", "none");
      line.setAttribute("stroke-width", "2.2");
      line.setAttribute("stroke-linecap", "round");
      line.setAttribute("stroke-linejoin", "round");
    }
    drawing.append(line);
    return drawing;
  }

  zoomButtons() {
    this.zoomIn = this.button("", "Zoom in", () => this.setScale(1), this.sign("M12 5v14M5 12h14"));
    this.zoomOut = this.button("", "Zoom out", () => this.setScale(-1), this.sign("M5 12h14"));
    return this.group("map-zoom map-control", "Map scale", this.zoomIn, this.zoomOut);
  }

  layerButtons() {
    this.layers = Object.fromEntries(["auto", ...LAYERS].map((key) => [key, this.button("", "", () => this.pick(key),
      this.tools.icon(ICONS[key]), this.tools.node("span", "", NAMES[key]))]));
    return this.group("map-layers map-control", "Map layer", ...Object.values(this.layers));
  }

  timeline() {
    const { node } = this.tools;
    this.playButton = this.button("map-play", "", () => this.togglePlay());
    this.slots = Array.from({ length: 7 }, (_, index) => this.button("", "", () => this.pickSlot(index)));
    this.progress = node("i", "map-progress");
    this.total = node("div", "map-total");
    return this.group("map-hours map-control", "Forecast hours", this.playButton,
      node("div", "map-slots", ...this.slots, node("i", "map-track"), this.progress), this.total);
  }

  group(className, label, ...content) {
    const element = this.tools.node("div", className, ...content);
    element.setAttribute("role", "group");
    element.setAttribute("aria-label", label);
    return element;
  }

  connect() {
    this.resizing.observe(this.root);
    this.seeing.observe(this.root);
    this.motion.addEventListener("change", this.run);
    document.addEventListener("visibilitychange", this.run);
    this.minute = setInterval(() => this.tick(), 60_000);
    this.forecast?.resume();
  }

  disconnect() {
    this.resizing.disconnect();
    this.seeing.disconnect();
    this.motion.removeEventListener("change", this.run);
    document.removeEventListener("visibilitychange", this.run);
    clearInterval(this.minute);
    Object.values(this.timers).forEach(clearTimeout);
    this.timers = {};
    cancelAnimationFrame(this.request);
    this.request = undefined;
    this.inView = this.watched = false;
    if (this.forecast) this.forecast.stopped = true;
  }

  // New settings, new Hub data or another state of the Home Assistant connection.
  update({ config, outdoor, hass, notice }) {
    const settings = JSON.stringify(config);
    const changed = this.settings !== undefined && this.settings !== settings;
    const first = this.settings === undefined;
    this.settings = settings;
    this.config = config;
    this.outdoor = outdoor;
    this.hass = hass;
    this.notice = notice;
    // The hours are those of the place, not of the Home Assistant server.
    this.zone = usableZone(outdoor.timezone) ? outdoor.timezone : hass.config.time_zone;
    this.start = hourStart(Date.now(), this.zone);
    // The place chosen in Aura AQ Link. It comes through the Hub together with the weather.
    const place = `${outdoor.latitude},${outdoor.longitude}`;
    const moved = place !== this.place;
    if (moved) {
      this.place = place;
      if (this.forecast) this.forecast.stopped = true;
      this.forecast = this.view = undefined; // a hidden card draws the new place when it is shown again
    }
    if (first || changed) {
      [this.layer, this.scale] = this.starting;
      this.time = 0;
      this.slot = 0;
      this.idle = this.hides;
      this.playing = !this.idle && this.plays;
    }
    if (first || changed || moved) this.resize(true);
    if (changed) this.wake(); // the editor preview shows what a setting does
    this.render();
    this.run();
  }

  get hides() { return this.config.hide_controls !== false; }
  get span() { return { 12: 12, 24: 24 }[this.config.hours] ?? 6; }
  get step() { return this.span / 6; }
  get plays() { return this.config.hours !== "off" && !this.motion.matches; }
  get enabled() {
    const chosen = LAYERS.filter((layer) => this.config.layers?.includes(layer));
    return chosen.length ? chosen : LAYERS;
  }
  get hour() { return this.playing ? 0 : this.slot * this.step; }
  timeAt(hour) { return Math.max(Date.now(), this.start + hour * HOUR); }

  get starting() {
    const { start_layer: layer, start_scale: scale } = this.config;
    return [this.enabled.includes(layer) ? layer : "auto", STEPS.includes(scale) ? scale : "normal"];
  }

  setView(scale) {
    if (scale === this.scale) return;
    this.scale = scale;
    this.resize(true);
  }

  setScale(direction) {
    this.setView(STEPS[clamp(STEPS.indexOf(this.scale) + direction, 0, STEPS.length - 1)]);
    this.render();
  }

  resize(force = false) {
    const width = Math.round(this.root.clientWidth);
    if (!width || !this.config || (!force && width === this.view?.width)) return;
    this.wide = width >= 760;
    this.root.classList.toggle("wide", this.wide);
    this.tight = width < 400;
    this.root.classList.toggle("tight", this.tight);
    const height = this.wide ? 640 : 600;
    const [latitude, longitude] = this.place.split(",").map(Number);
    const home = { latitude, longitude, x: Math.round(width * (this.wide ? 0.598 : 0.5)), y: this.wide ? 346 : 315 };
    this.view = createView(width, height, home, this.scale);
    this.homeMark.style.left = home.x + "px";
    this.homeMark.style.top = home.y + "px";
    const area = viewArea(createView(width, height, home, STEPS[0]));
    if (!this.forecast || area.west < this.forecast.area.west - 0.01 || area.south < this.forecast.area.south - 0.01) {
      this.forecast = new Forecast((path) => this.hass.fetchWithAuth(path), area, this.soon);
      this.series = undefined;
    }
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    for (const canvas of Object.values(this.canvases)) {
      canvas.width = width * ratio;
      canvas.height = height * ratio;
      canvas.getContext("2d").setTransform(ratio, 0, 0, ratio, 0, 0);
    }
    this.columns = Array.from({ length: Math.ceil(width / CELL) }, (_, x) => this.view.longitude((x + 0.5) * CELL));
    this.rows = Array.from({ length: Math.ceil(height / CELL) }, (_, y) => this.view.latitude((y + 0.5) * CELL));
    this.small = document.createElement("canvas");
    this.small.width = this.columns.length;
    this.small.height = this.rows.length;
    this.pixels = this.small.getContext("2d").createImageData(this.small.width, this.small.height);
    this.particles = Array.from({ length: Math.round(clamp(width * height / 1500, 90, 700)) }, () => this.spawn({}, true));
    this.drawBase();
    this.dirty = true;
    this.run();
  }

  // Dozens of frames arrive one after another; show them a few times a second.
  soon = () => {
    this.timers.soon ??= setTimeout(() => {
      this.timers.soon = undefined;
      this.render();
    }, 250);
  };

  // Every minute: a new hour, fresh frames, the age of the data.
  tick() {
    if (this.inView && !document.hidden) this.forecast?.refresh();
    this.render();
  }

  // ---- Rest: the card is a quiet picture until someone comes to it. ----

  touched = () => this.wake();
  onDown = () => {
    this.swallow = this.idle && this.hides;
    this.wake();
  };
  // The touch that wakes the card presses nothing.
  onClick = (event) => {
    if (!this.swallow) return;
    this.swallow = false;
    event.stopPropagation();
    event.preventDefault();
  };
  onMove = (event) => {
    const { x, y } = this.pointer ?? {};
    this.pointer = { x: event.clientX, y: event.clientY };
    // The first event may only mean that the page scrolled under a still pointer.
    if (x === undefined || (x === event.clientX && y === event.clientY) || event.pointerType === "touch") return;
    this.wake();
  };

  wake = () => {
    clearTimeout(this.timers.open);
    clearTimeout(this.timers.rest);
    clearTimeout(this.timers.home);
    this.restDue = false;
    if (this.idle) {
      this.idle = false;
      clearTimeout(this.timers.fold);
      this.toNow();
      this.playing = this.plays;
      this.showLegend();
      this.render();
      this.run();
    }
    if (!this.hides) return;
    this.timers.rest = setTimeout(this.rest, 12_000);
    this.timers.home = setTimeout(this.settle, 60_000);
  };

  rest = () => {
    if (this.root.querySelector(":focus-visible")) this.timers.rest = setTimeout(this.rest, 12_000);
    else if (this.playing) this.restDue = true; // the forecast plays to its end first
    else this.fold();
  };

  fold() {
    this.restDue = false;
    this.idle = true;
    this.playing = false;
    this.slot = 0;
    if (this.time > 0) this.canvases.field.classList.add("map-fading");
    this.timers.fold = setTimeout(this.toNow, 400);
    this.render();
  }

  toNow = () => {
    this.time = 0;
    this.slot = 0;
    this.hold = 0;
    this.dirty = true;
    this.canvases.field.classList.remove("map-fading");
    this.moveProgress();
    this.run();
  };

  settle = () => {
    if (!this.idle) {
      this.timers.home = setTimeout(this.settle, 10_000);
      return;
    }
    const [layer, scale] = this.starting;
    this.layer = layer;
    this.setView(scale);
    this.render();
  };

  showLegend() { this.legendUntil = this.clock + 3.5; }

  pick(layer) {
    this.layer = layer;
    this.showLegend();
    this.render();
    this.run();
  }

  pickSlot(index) {
    this.slot = index;
    this.time = index * this.step;
    this.hold = 0;
    this.playing = false;
    this.moveProgress();
    this.render();
    this.run();
  }

  togglePlay() {
    if (this.motion.matches) return; // nothing moves when the system asks for less motion
    if (!this.playing && this.time >= this.span) this.time = 0;
    this.playing = !this.playing;
    this.render();
    this.run();
  }

  moveProgress() {
    this.progress.style.width = `${(100 * (this.time / this.step + 0.5) / 7).toFixed(2)}%`;
  }

  // ---- Drawing ----

  run = () => {
    if (!this.view) return;
    const visible = this.inView && !document.hidden;
    if (visible) this.forecast?.refresh();
    if (visible && this.motion.matches) {
      this.playing = false;
      this.drawField();
      this.drawWind(0);
    } else if (visible && this.request === undefined) {
      this.last = 0;
      this.request = requestAnimationFrame(this.frame);
    }
  };

  frame = (now) => {
    this.request = undefined;
    if (!this.view || !this.inView || document.hidden || this.motion.matches) return;
    this.request = requestAnimationFrame(this.frame);
    if (this.last && now - this.last < FRAME_MS - 4) return;
    const seconds = this.last ? Math.min(0.1, (now - this.last) / 1000) : 0;
    this.last = now;
    this.clock += seconds;
    if (this.playing) this.advance(seconds);
    if (!this.wide && this.legendOpen && this.clock > this.legendUntil) this.renderLegend();
    if (this.dirty) this.drawField();
    this.drawWind(seconds);
  };

  advance(seconds) {
    if (this.time >= this.span) {
      this.hold += seconds;
      if (this.hold > 1.4) {
        if (this.restDue) this.fold();
        else this.toNow();
      }
      return;
    }
    this.time = Math.min(this.span, this.time + seconds / 2 * this.step);
    this.dirty = true;
    this.moveProgress();
    const slot = Math.round(this.time / this.step);
    if (slot !== this.slot) {
      this.slot = slot;
      this.renderSlots();
    }
  }

  async drawBase() {
    const { view } = this;
    let world;
    try {
      world = await loadOutlines(this.tools.assetUrl);
    } catch {
      return; // the layers and the numbers still work without the outlines
    }
    if (view !== this.view) return;
    const context = this.canvases.base.getContext("2d");
    context.fillStyle = "#12171b";
    context.fillRect(0, 0, view.width, view.height);
    tracePath(context, world.land, view, true);
    context.fillStyle = "#22272b";
    context.fill("evenodd");
    tracePath(context, world.lakes, view, true);
    context.fillStyle = "#12171b";
    context.fill("evenodd");
    context.lineWidth = 1;
    context.strokeStyle = "#30383e";
    tracePath(context, world.land, view, false, true);
    context.stroke();
    tracePath(context, world.lakes, view, false);
    context.stroke();
    context.setLineDash([2, 3]);
    context.strokeStyle = "#363e44";
    tracePath(context, world.states, view, false);
    context.stroke();
    context.setLineDash([4, 3]);
    context.strokeStyle = "#4a5258";
    tracePath(context, world.borders, view, false);
    context.stroke();
    context.setLineDash([]);
    this.names.replaceChildren(...(this.wide ? this.placeNames(world.names) : []));
  }

  placeNames({ countries, states, seas }) {
    const { view } = this;
    const taken = [[view.home.x - 40, view.home.x + 150, view.home.y - 30, view.home.y + 30],
      [view.width - 262, view.width, view.height - 236, view.height], [0, 64, view.height - 268, view.height]];
    const shown = [];
    const add = (rows, className, lowest) => {
      for (const [name, longitude, latitude, rank] of rows.toSorted((a, b) => a[3] - b[3])) {
        if (rank > lowest || shown.length > 9) continue;
        const x = view.x(view.home.longitude + wrap(longitude - view.home.longitude + 180, 360) - 180);
        let y = view.y(latitude);
        if (y < 175 && y > 80) y = 175; // a little lower instead of under the header
        const half = name.length * 3.7 + 8;
        if (x - half < 16 || x + half > view.width - 16 || y < 175 || y > view.height - 200) continue;
        if (taken.some(([left, right, top, bottom]) => x + half > left && x - half < right && y + 12 > top && y - 12 < bottom)) continue;
        taken.push([x - half, x + half, y - 12, y + 12]);
        const label = this.tools.node("span", className, name);
        label.style.left = x + "px";
        label.style.top = y + "px";
        shown.push(label);
      }
    };
    add(countries, "", { widest: 3, wide: 4 }[this.scale] ?? 9);
    if (this.scale !== "widest" && (this.scale !== "wide" || shown.length < 3)) add(states, "", 9);
    add(seas, "sea", 9);
    return shown;
  }

  // Values of one frame at every cell of the picture, kept until the view changes.
  picture(frame) {
    if (frame.view !== this.view) {
      frame.view = this.view;
      frame.picture = frame.values.map((_, channel) => sampleGrid(frame, channel, this.columns, this.rows));
    }
    return frame.picture;
  }

  // How far the rain moves between two hours, in cells of the picture.
  drift(a, b) {
    if (a === b || a.step !== b.step) return null; // while a new forecast replaces the old one the grids may differ
    if (b.from !== a) {
      b.from = a;
      b.flow = findMotion(a, b);
      b.flowView = null;
    }
    if (b.flowView !== this.view) {
      b.flowView = this.view;
      const [east, north] = [0, 1].map((channel) => sampleGrid(b.flow, channel, this.columns, this.rows));
      const across = (this.view.x(this.view.home.longitude + 1) - this.view.home.x) / CELL;
      const width = this.columns.length;
      this.rows.forEach((latitude, row) => {
        const up = across / Math.cos(latitude * RAD);
        for (let at = row * width; at < (row + 1) * width; at++) {
          east[at] *= across;
          north[at] *= -up;
        }
      });
      b.shift = [east, north];
    }
    return b.shift;
  }

  drawField() {
    this.dirty = false;
    const context = this.canvases.field.getContext("2d");
    const { width, height } = this.view;
    context.clearRect(0, 0, width, height);
    const layer = this.shownLayer;
    const pair = this.forecast?.pair(layer, this.timeAt(this.time));
    if (!pair) return;
    const [a, b] = pair.slice(0, 2).map((frame) => this.picture(frame));
    const f = pair[2], ramp = RAMPS[layer], table = tables[layer], out = this.pixels.data;
    const shift = layer === "rain" ? this.drift(pair[0], pair[1]) : null;
    const columns = this.columns.length, rows = this.rows.length;
    const moved = (values, i, way) => {
      const x = clamp(i % columns + shift[0][i] * way, 0, columns - 1.001), y = clamp(((i / columns) | 0) + shift[1][i] * way, 0, rows - 1.001);
      const left = x | 0, top = y | 0, fx = x - left, fy = y - top, at = top * columns + left;
      return (values[at] * (1 - fx) + values[at + 1] * fx) * (1 - fy) + (values[at + columns] * (1 - fx) + values[at + columns + 1] * fx) * fy;
    };
    const between = (channel, i) => shift ? mix(moved(a[channel], i, -f), moved(b[channel], i, 1 - f), f) : mix(a[channel][i], b[channel][i], f);
    let snowing = 0;
    for (let i = 0, at = 0; i < a[0].length; i++, at += 4) {
      const value = between(0, i);
      if (Number.isNaN(value)) {
        out[at + 3] = 0;
        continue;
      }
      const index = tableIndex(ramp, value) * 4;
      const snow = layer === "rain" && value > SEEN ? clamp(between(1, i) / value, 0, 1) : 0;
      if (snow > 0.5) snowing++;
      for (let channel = 0; channel < 4; channel++) {
        out[at + channel] = snow ? mix(table[index + channel], tables.snow[index + channel], snow) : table[index + channel];
      }
    }
    this.small.getContext("2d").putImageData(this.pixels, 0, 0);
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    context.drawImage(this.small, 0, 0, this.small.width * CELL, this.small.height * CELL);
    if (this.snowing !== snowing > 20) {
      this.snowing = snowing > 20;
      this.renderLegend();
    }
  }

  spawn(particle, anyAge) {
    particle.x = Math.random() * this.view.width;
    particle.y = Math.random() * this.view.height;
    particle.life = 1.5 + Math.random() * 2.3;
    particle.age = anyAge ? Math.random() * particle.life : 0;
    return particle;
  }

  drawWind(seconds) {
    const context = this.canvases.wind.getContext("2d");
    const { width, height } = this.view;
    context.clearRect(0, 0, width, height);
    if (this.config.wind === "off") return;
    const pair = this.forecast?.pair("wind", this.timeAt(this.time));
    if (!pair) return;
    const [a, b] = pair.slice(0, 2).map((frame) => this.picture(frame));
    const still = this.motion.matches;
    const travel = (this.config.wind === "normal" ? 21 : 12) * seconds;
    const levels = Array.from({ length: 11 }, () => []);
    for (const particle of this.particles) {
      particle.age += seconds;
      if (particle.age > particle.life) this.spawn(particle, false);
      const cell = Math.floor(clamp(particle.y, 0, height - 1) / CELL) * this.columns.length
        + Math.floor(clamp(particle.x, 0, width - 1) / CELL);
      const east = mix(a[0][cell], b[0][cell], pair[2]), north = mix(a[1][cell], b[1][cell], pair[2]);
      const speed = Math.hypot(east, north); // m/s
      if (!(speed > 0.3)) continue;
      const pace = Math.min(3, 0.35 + speed * 0.12), dx = east / speed, dy = -north / speed;
      particle.x += dx * pace * travel;
      particle.y += dy * pace * travel;
      if (particle.x < -20 || particle.x > width + 20 || particle.y < -20 || particle.y > height + 20) {
        this.spawn(particle, false);
        continue;
      }
      const life = still ? 0.8 : clamp(Math.min(particle.age, particle.life - particle.age) / 0.4, 0, 1);
      const strength = (0.3 + 0.55 * smooth(0.7, 1.9, pace)) * life;
      const length = 5 + pace * 6, x = particle.x - dx * length / 2, y = particle.y - dy * length / 2;
      levels[Math.round(strength * 4.5)].push(particle.x - dx * length, particle.y - dy * length, x, y);
      levels[Math.round(strength * 10)].push(x, y, particle.x, particle.y);
    }
    context.lineWidth = 1.2;
    levels.forEach((lines, level) => {
      if (!level || !lines.length) return;
      context.strokeStyle = `rgba(240,245,250,${level / 10})`;
      context.beginPath();
      for (let i = 0; i < lines.length; i += 4) {
        context.moveTo(lines[i], lines[i + 1]);
        context.lineTo(lines[i + 2], lines[i + 3]);
      }
      context.stroke();
    });
  }

  // ---- Numbers and words ----

  readSeries() {
    const { forecast } = this;
    const { home } = this.view;
    const values = (layer, last = AHEAD) => Array.from({ length: last + 1 }, (_, hour) => forecast.at(layer, this.timeAt(hour), home));
    const first = (layer) => values(layer).map(([value]) => value);
    const rains = values("rain", AHEAD + 3); // the last column of 24 hours sums four more
    const [rain, snow] = [0, 1].map((channel) => rains.map((value) => value[channel]));
    if (this.wetNow === false && rain[0] !== null) rain[0] = 0; // the Hub knows this hour better than the forecast
    const day = AHEAD + 1;
    return { rain: rain.slice(0, day), snow: snow.slice(0, day), sums: rain,
      smoke: first("smoke"), dust: first("dust") };
  }

  hourLabel = (hour) => {
    const options = { timeZone: this.zone, hour: "numeric" };
    const time = this.start + hour * HOUR;
    return this.twelve ? new Intl.DateTimeFormat("en-US", { ...options, hour12: true }).format(time)
      : new Intl.DateTimeFormat("en-GB", { ...options, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(time);
  };

  render() {
    if (!this.config || !this.outdoor || !this.view || !this.forecast) return;
    const { forecast, outdoor } = this;
    this.start = hourStart(Date.now(), this.zone);
    this.twelve = (outdoor.forecast?.hours ?? []).some((slot) => /[AP]M$/i.test(slot?.[0]));
    this.hours = hubHours(outdoor, Date.now(), this.zone);
    this.wetNow = rainingNow(outdoor.weather);
    this.series = this.readSeries();
    const chosen = this.layer !== "auto" && this.enabled.includes(this.layer) ? this.layer : null;
    const heat = this.hours.map((item) => this.celsius(item.temperature)); // the heat layer itself may not be loaded
    const auto = autoLayer({ ...this.series, heat, level: outdoor.air?.aqi?.level });
    const shown = chosen ?? (this.enabled.includes(auto) ? auto : this.enabled[0]);
    if (shown !== this.shownLayer) {
      this.shownLayer = shown;
      this.showLegend();
    }
    if (this.config.wind !== "off") forecast.want("wind");
    forecast.want(shown);
    if (!chosen) for (const layer of ["rain", "smoke", "dust"]) if (this.enabled.includes(layer)) forecast.want(layer);
    this.dirty = true;
    this.root.classList.toggle("resting", this.idle && this.hides);
    this.root.classList.toggle("no-hours", this.config.hours === "off");
    this.root.style.setProperty("--accent", ACCENTS[shown]);
    this.renderHead();
    this.renderStory();
    this.renderLayers();
    this.renderSlots();
    this.renderLegend();
    this.renderFoot();
    this.moveProgress();
    if (this.motion.matches) this.run();
  }

  renderHead() {
    const { node, icon, weatherIcon, formatNumber, compass, color } = this.tools;
    const { weather = {}, units = {}, air = {} } = this.outdoor;
    const hour = this.hour;
    const at = hubHour(this.hours, hour);
    const degrees = (value) => finite(value) ? formatNumber(value) + "°" : "—";
    const words = hour ? WORDS[at.code] ?? "" : weather.condition ?? "";
    const range = finite(weather.max) && finite(weather.min) ? `H ${degrees(weather.max)} L ${degrees(weather.min)}` : "";
    const detail = [hour || !finite(weather.feels_like) ? "" : "Feels like " + degrees(weather.feels_like), range];
    this.now.replaceChildren(icon("weather/" + weatherIcon(at.code, at.day), "#dfe6ea", "map-weather"),
      node("span", "map-temperature", degrees(at.temperature)),
      node("div", "", node("div", "map-condition", words, node("span", "", hour ? this.dayLabel(hour) : "")),
        node("div", "map-detail", detail.filter(Boolean).join(" · "))));
    this.homeLabel.replaceChildren(String(this.config.name ?? "").trim() || "Home");
    if (finite(at.aqi)) {
      const index = node("b", "", formatNumber(at.aqi));
      index.style.color = color(at.level, "#eef2f4");
      this.homeLabel.append(" ", index);
    }
    const later = hour ? "now" : null; // the Hub has these for the current hour only
    const falling = weather.pressure_change_3h;
    const cells = {
      wind: ["Wind", weather.wind_speed, units.wind, later ?? [this.tight ? "" : compass(weather.wind_direction),
        finite(weather.wind_gusts) ? "gusts " + formatNumber(weather.wind_gusts) : ""].filter(Boolean).join(" · ")],
      humidity: ["Humidity", weather.humidity, "%", later ?? (finite(weather.dew_point) ? "Dew point " + degrees(weather.dew_point) : "")],
      pressure: ["Pressure", weather.pressure, units.pressure, later ?? (!finite(falling) ? "" :
        Math.abs(falling) < (units.pressure === "inHg" ? 0.03 : 0.5) ? "Steady" : falling < 0 ? "Falling" : "Rising")],
      air: ["Air quality", at.aqi, "AQI", hour ? "" : air.aqi?.label ?? "", at.level],
      pm25: ["PM2.5", air.pm25?.value, units.pollutants, later ?? "", air.pm25?.level],
    };
    const chosen = Array.isArray(this.config.values) ? this.config.values.filter((key) => Object.hasOwn(cells, key)) : [];
    this.stats.replaceChildren(...(chosen.length ? chosen : ["wind", "humidity", "pressure", "air"]).slice(0, 4).map((key) => {
      const [label, value, unit, note, level] = cells[key];
      const number = node("b", "", formatNumber(value, key === "pressure" && unit === "inHg" ? 2 : 0), node("span", "", unit ?? ""));
      if (level) number.style.color = color(level, "#eef2f4");
      const line = node("span", "map-note");
      if (key === "wind" && !hour && finite(weather.wind_direction)) {
        const arrow = this.sign("M12 19V5M6 11l6-6 6 6");
        arrow.style.transform = `rotate(${weather.wind_direction + 180}deg)`;
        line.append(arrow);
      }
      line.append(note ?? "");
      return node("div", "", node("span", "map-label", label), number, line);
    }));
  }

  isTomorrow(hour) {
    const day = new Intl.DateTimeFormat("en-CA", { timeZone: this.zone });
    return day.format(this.start + hour * HOUR) !== day.format(this.start);
  }

  // "11:00" said at 11 o'clock would mean today.
  timeLabel(hour) {
    return this.hourLabel(hour) + (hour >= 18 && this.isTomorrow(hour) ? " tomorrow" : "");
  }

  dayLabel(hour) {
    return (this.isTomorrow(hour) ? "tomorrow " : "at ") + this.hourLabel(hour);
  }

  amount(value) {
    const inches = this.outdoor.units?.precipitation === "in";
    const number = inches ? value / 25.4 : value;
    return `${Number(number.toFixed(inches ? 2 : number < 10 ? 1 : 0))} ${inches ? "in" : "mm"}`;
  }

  renderStory() {
    const { node, icon } = this.tools;
    const layer = this.shownLayer;
    const [title, text] = this.words(layer);
    this.story.replaceChildren(node("span", "map-story-icon", icon(ICONS[layer], "currentColor")),
      node("p", "", node("b", "", title + "."), text ? " " + text : ""));
  }

  words(layer) {
    const { series, outdoor, forecast } = this;
    const { formatNumber } = this.tools;
    const hour = this.hour;
    const clock = (value) => this.timeLabel(value);
    const airing = outdoor.airing;
    const advice = !hour && ["open", "closed", "check"].includes(airing?.state) && airing.title ? airing.title + "." : "";
    const known = this.hours.filter((item) => item.hour >= hour && item.hour <= AHEAD);
    if (layer === "air") {
      const index = known.filter((item) => finite(item.aqi));
      if (!index.length) return ["No air quality data", ""];
      const at = hubHour(this.hours, hour);
      const top = index.reduce((a, b) => b.aqi > a.aqi ? b : a);
      const label = outdoor.air?.aqi?.label;
      const title = !hour && label ? `Air is ${label.toLowerCase()} at home` : `Air quality index ${formatNumber(at.aqi)} at home`;
      const text = top.hour > hour && top.aqi > (at.aqi ?? 0) + 4
        ? `Rises to ${formatNumber(top.aqi)} around ${clock(top.hour)}.` : `No worse ${ahead(hour, index.at(-1).hour, clock)}.`;
      return [title, [text, advice].filter(Boolean).join(" ")];
    }
    if (layer === "heat") {
      const list = known.filter((item) => finite(item.temperature));
      if (list.length < 2) return ["No temperature forecast", ""];
      const low = list.reduce((a, b) => b.temperature < a.temperature ? b : a);
      const high = list.reduce((a, b) => b.temperature > a.temperature ? b : a);
      const when = (item) => item.hour ? "around " + clock(item.hour) : "now";
      return [`${formatNumber(low.temperature)}° to ${formatNumber(high.temperature)}° at home ${ahead(hour, list.at(-1).hour, clock)}`,
        `Coldest ${when(low)}, warmest ${when(high)}.`];
    }
    const empty = series[layer].every((value) => value === null);
    if (empty && forecast.failed) return ["The forecast map is unavailable right now", "It comes back by itself."];
    if (empty || (series[layer].at(-1) === null && forecast.loading.has(layer))) return ["Loading the forecast map", ""];
    if (layer === "rain") {
      const [title, text] = rainStory(series.rain, series.snow, hour, this.wetNow, clock, (value) => this.amount(value) + "/h");
      return [title, [text, advice].filter(Boolean).join(" ")];
    }
    return hazeStory(layer, series[layer], hour, clock, this.nearestHaze(layer, hour));
  }

  // The closest smoke or dust within about 1000 km.
  nearestHaze(layer, hour) {
    const pair = this.forecast.pair(layer, this.timeAt(hour));
    if (!pair) return null;
    const { home } = this.view;
    const [frame] = pair;
    let best = null;
    for (let y = 0; y < frame.rows; y++) {
      for (let x = 0; x < frame.columns; x++) {
        if (frame.values[0][y * frame.columns + x] < HAZE[layer].some) continue;
        const north = (frame.north - y * frame.step - home.latitude) * RAD * EARTH_KM;
        const east = (frame.west + x * frame.step - home.longitude) * RAD * EARTH_KM * Math.cos(home.latitude * RAD);
        const distance = Math.hypot(north, east);
        if (distance < 1000 && (!best || distance < best.distance)) best = { distance, side: compassWord(east, north) };
      }
    }
    return best && { ...best, km: Math.max(100, Math.round(best.distance / 100) * 100) };
  }

  renderLayers() {
    for (const [key, button] of Object.entries(this.layers)) {
      const automatic = this.layer === "auto";
      button.hidden = key !== "auto" && !this.enabled.includes(key);
      button.setAttribute("aria-pressed", String(key === (automatic ? "auto" : this.layer)));
      button.classList.toggle("chosen", automatic && key === this.shownLayer);
    }
    const index = STEPS.indexOf(this.scale);
    this.zoomIn.setAttribute("aria-disabled", String(index === STEPS.length - 1));
    this.zoomOut.setAttribute("aria-disabled", String(index === 0));
  }

  renderSlots() {
    if (!this.series || this.config.hours === "off") return;
    const { node, icon, weatherIcon, formatNumber, color } = this.tools;
    const layer = this.shownLayer, step = this.step, { series } = this;
    this.slots.forEach((button, index) => {
      const hour = index * step;
      const at = hubHour(this.hours, hour);
      let value = "", bar = 0, tint = "";
      if (layer === "rain") {
        const sum = rainTotal(series.sums.slice(hour, hour + step));
        value = sum === null ? "—" : this.amount(sum);
        bar = clamp((sum ?? 0) * 11 / step, 8, 40);
        tint = sum >= 0.1 ? ACCENTS.rain : "";
      } else if (layer === "air") {
        value = finite(at.aqi) ? "AQI " + formatNumber(at.aqi) : "—";
        bar = clamp((at.aqi ?? 0) * 0.5, 8, 40);
        tint = color(at.level, "");
      } else if (layer === "heat") {
        const [r, g, b] = rampColor("heat", this.celsius(at.temperature ?? 0));
        bar = 26;
        tint = `rgb(${r | 0},${g | 0},${b | 0})`;
      } else {
        value = hazeWord(layer, series[layer][hour]) || "—";
        tint = series[layer][hour] >= HAZE[layer].none ? ACCENTS[layer] : "";
      }
      const line = node("span", "map-slot-value", node("i"), node("span", "", value));
      line.firstChild.style.cssText = `width:${bar}px;background:${layer === "rain" ? ACCENTS.rain : tint}`;
      line.lastChild.style.color = layer === "heat" ? "" : tint;
      button.replaceChildren(node("span", "", index ? this.hourLabel(hour) : "Now"),
        node("span", "map-slot-weather", icon("weather/" + weatherIcon(at.code, at.day), "#cfd6db"),
          node("b", "", finite(at.temperature) ? formatNumber(at.temperature) + "°" : "—")), line);
      button.setAttribute("aria-pressed", String(index === this.slot));
    });
    this.playButton.hidden = this.motion.matches;
    const label = this.playing ? "Pause forecast" : "Play forecast";
    if (this.playButton.getAttribute("aria-label") !== label) {
      this.playButton.setAttribute("aria-label", label);
      this.playButton.replaceChildren(this.sign(PLAY[this.playing ? 1 : 0], true));
    }
    this.total.replaceChildren(...this.totals(layer).map((text, index) => node(index ? "span" : "b", "", text)));
  }

  celsius(value) { return this.outdoor.units?.temperature === "°F" ? (value - 32) / 1.8 : value; }

  totals(layer) {
    const { formatNumber } = this.tools;
    const hours = `in ${this.span} hours`;
    if (layer === "rain") {
      const end = 7 * this.step; // everything the seven columns show, so that they always add up to it
      const sum = rainTotal(this.series.sums.slice(0, end));
      const snow = this.series.snow.slice(0, end).filter((value) => value > 0.5).length;
      return [sum === null ? "—" : this.amount(sum), `${snow > end / 3 && sum > 0 ? "Snow and rain" : "Rain"} at home by ${this.timeLabel(end)}`];
    }
    if (layer === "air") {
      const { value, label } = this.outdoor.air?.aqi ?? {};
      return [[formatNumber(value), label].filter(Boolean).join(" · "), "Air quality now"];
    }
    if (layer === "heat") {
      const list = this.hours.filter((item) => item.hour <= this.span && finite(item.temperature)).map((item) => item.temperature);
      if (!list.length) return ["—", "At home " + hours];
      return [`${formatNumber(Math.min(...list))}° to ${formatNumber(Math.max(...list))}°`, "At home " + hours];
    }
    const values = this.series[layer].slice(0, this.span + 1).filter(finite);
    const word = values.length ? hazeWord(layer, Math.max(...values)) : "—";
    return [word === "none" ? "No " + layer : word[0].toUpperCase() + word.slice(1), `Over home ${hours}`];
  }

  renderLegend() {
    if (!this.shownLayer) return;
    const { node } = this.tools;
    const layer = this.shownLayer;
    const inches = this.outdoor.units?.precipitation === "in", fahrenheit = this.outdoor.units?.temperature === "°F";
    const tick = {
      rain: (value) => inches ? String(Number((value / 25.4).toFixed(2))) : value,
      heat: (value) => (fahrenheit ? Math.round(value * 1.8 + 32) : value) + "°",
      smoke: () => "", dust: () => "",
    }[layer] ?? String;
    const [title, unit] = {
      rain: ["Rain", inches ? "in/h" : "mm/h"], air: ["PM2.5", "µg/m³"], smoke: ["Smoke in the sky", ""],
      dust: ["Dust in the sky", ""], heat: ["Feels like", fahrenheit ? "°F" : "°C"],
    }[layer];
    const ticks = RAMPS[layer].ticks.map((value) => node("span", "", String(tick(value))));
    if (layer === "smoke" || layer === "dust") ticks.splice(0, ticks.length, node("span", "", "Light"), node("span", "", "Heavy"));
    const bar = node("i", "map-ramp");
    bar.style.background = legendGradient(layer);
    this.legendOpen = this.wide || this.clock < this.legendUntil;
    this.legend.classList.toggle("open", this.legendOpen);
    this.legend.replaceChildren(node("div", "", node("span", "", title), node("span", "", unit)), bar, node("div", "map-ticks", ...ticks));
    if (layer === "rain" && this.snowing) this.legend.append(node("div", "map-key", node("i", "snow"), "Snow"));
    if (this.config.wind !== "off" && this.wide) {
      this.legend.append(node("div", "map-key", node("i"), "Wind · brighter is stronger"));
    }
  }

  renderFoot() {
    const { node, updated } = this.tools;
    const { ts, stale } = this.outdoor;
    const age = this.notice || (stale === true ? "Outdoor data is stale" : finite(ts) ? updated(ts * 1000) : "");
    const year = new Date().getFullYear();
    const copernicus = ["air", "smoke", "dust"].includes(this.shownLayer);
    const notice = `Contains modified Copernicus Atmosphere Monitoring Service information ${year}`;
    const source = node("span", "", copernicus ? (this.wide ? notice : `Modified Copernicus Atmosphere data ${year}`) : "NOAA GFS · Natural Earth");
    if (copernicus) source.title = notice;
    this.foot.replaceChildren(node("span", "", ["Aura Link", age].filter(Boolean).join(" · ")), source);
  }
}
