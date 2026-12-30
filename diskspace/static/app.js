"use strict";

// Same order as TYPES in filetypes.py.
const TYPES = [
  ["video", "Video"], ["images", "Images"], ["audio", "Audio"], ["documents", "Documents"],
  ["code", "Code and data"], ["archives", "Archives"], ["apps", "Apps and system"], ["other", "Other"],
];
const STATES = {
  denied: "macOS did not allow this folder to be read",
  cloud: "Kept in iCloud, not on this disk",
  drive: "On another drive, not measured",
};
// Same order as SAFE, CHECK and FINAL in suggestions.py.
const SAFETY = [["safe", "Usually safe"], ["check", "Check first"], ["final", "Cannot be undone"]];
const GAP = 2;
const MIN_AREA = 380; // smaller blocks, in square pixels, are too fiddly to click
const RINGS = 5;           // same as in scanner.py
const RING_SHARE = 0.003;  // same as in scanner.py
const LIST_STEP = 200;
const FIRST_SUGGESTIONS = 5; // shown per group before "Show all"

const $ = (id) => document.getElementById(id);
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const map = $("map"), tip = $("tip"), details = $("details");

let view = null;       // the folder on screen, as sent by the server
let small = [];        // its items without a block of their own
let drawn = null;      // the folder the map last showed
let status = {};
let request = 0;       // ignores answers that arrive after a newer request
let driveRequest = 0;  // the same, for the list of drives
let findRequest = 0;   // and for Find
const wanted = { q: "", kind: "files", years: "0" }; // what Find looks for, kept until a reload
let mode = sessionStorage.getItem("mode") === "rings" ? "rings" : "blocks";

const token = takeToken();

function takeToken() {
  const given = location.hash.slice(1);
  if (given) {
    sessionStorage.setItem("token", given);
    history.replaceState(history.state, "", "/");
  }
  return sessionStorage.getItem("token") || "";
}

async function ask(path, body) {
  const options = { headers: { "X-Token": token } };
  if (body) Object.assign(options, { method: "POST", body: JSON.stringify(body) });
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("DiskSpace is no longer running. Start it again from the terminal.");
  }
  const answer = await response.json();
  if (!response.ok) throw Object.assign(new Error(answer.error), { lastCopy: answer.lastCopy });
  return answer;
}

// ---- Words and numbers

const whole = new Intl.NumberFormat();
const files = (count) => `${whole.format(count)} ${count === 1 ? "file" : "files"}`;

function bytes(size) {
  const units = ["bytes", "KB", "MB", "GB", "TB", "PB"];
  let unit = 0;
  while (size >= 999.5 && unit < units.length - 1) {
    size /= 1000; // the same units as Finder
    unit++;
  }
  const digits = unit < 2 || size >= 99.95 ? 0 : 1;
  return `${size.toLocaleString(undefined, { maximumFractionDigits: digits })} ${units[unit]}`;
}

function share(size) {
  const part = view.size ? (size / view.size) * 100 : 0;
  if (part > 0 && part < 0.1) return "under 0.1%";
  return `${part.toLocaleString(undefined, { maximumFractionDigits: part < 10 ? 1 : 0 })}%`;
}

const join = (path, name) => `${path === "/" ? "" : path}/${name}`;
const isFolder = (item) => item.folder !== undefined;

function kind(item) {
  if (!isFolder(item)) return item.counted ? TYPES[item.type][1] : "Counted under another name";
  if (item.state !== "ok") return STATES[item.state];
  return item.size ? `Folder, mostly ${TYPES[item.type][1].toLowerCase()}` : "Folder";
}

// ---- Building the page. Names always go in as text, never as HTML.

function make(tag, className, ...children) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...children);
  return element;
}

function shape(tag, attributes, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

const folderIcon = () => shape("svg", { viewBox: "0 0 15 12", class: "icon", "aria-hidden": "true" },
  shape("path", { d: "M0 1.5Q0 0 1.5 0H5l2 2h6.500Q15 2 15 3.500v7Q15 12 13.500 12h-12Q0 12 0 10.500z" }));

const swatch = (type) => make("span", `swatch t-${TYPES[type][0]}`);
const named = (item) => make("span", "name", ...(isFolder(item) ? [folderIcon()] : []), item.name);

function mixBar(mix) {
  const bar = make("span", "mix");
  mix.forEach((size, type) => {
    if (!size) return;
    const part = make("i", `t-${TYPES[type][0]}`);
    part.style.flex = `${size} 0 0`;
    bar.append(part);
  });
  return bar;
}

function show(name) {
  for (const id of ["start", "scanning", "results"]) $(id).hidden = id !== name;
  tip.hidden = true;
  if (details.open) details.close();
  if (name !== "results") document.title = "DiskSpace";
}

// ---- Squarified layout: sizes in descending order fill the shorter side in
// rows, each row growing for as long as its blocks get closer to square.

function squarify(sizes, width, height) {
  const total = sizes.reduce((sum, size) => sum + size, 0);
  const areas = sizes.map((size) => (size / total) * width * height);
  const boxes = [];
  let x = 0, y = 0, start = 0;
  const worst = (sum, first, last, side) =>
    Math.max((side * side * first) / (sum * sum), (sum * sum) / (side * side * last));

  while (start < areas.length) {
    const side = Math.min(width, height);
    let end = start + 1, sum = areas[start];
    while (end < areas.length &&
      worst(sum + areas[end], areas[start], areas[end], side) <= worst(sum, areas[start], areas[end - 1], side)) {
      sum += areas[end++];
    }
    const across = width >= height;
    const depth = Math.min(sum / side, across ? width : height);
    let along = 0;
    for (let i = start; i < end; i++) {
      const length = (areas[i] / sum) * side;
      boxes.push(across ? { x, y: y + along, w: depth, h: length } : { x: x + along, y, w: length, h: depth });
      along += length;
    }
    if (across) { x += depth; width -= depth; } else { y += depth; height -= depth; }
    width = Math.max(width, 0.001);
    height = Math.max(height, 0.001);
    start = end;
  }
  return boxes;
}

function drawMap() {
  if (!view) return;
  const width = map.clientWidth, height = map.clientHeight;
  if (!width || !height) return;
  // Keep the focus when the same folder is drawn again, such as after a resize.
  const focused = drawn === view && map.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  drawn = view;
  const least = mode === "rings" ? view.size * RING_SHARE : (view.size * MIN_AREA) / (width * height);
  let cut = view.items.findIndex((item) => !item.size || item.size < least);
  if (cut < 0) cut = view.items.length;
  small = view.items.slice(cut);
  const blocks = view.items.slice(0, cut).map((item, index) => ({ item, key: String(index), size: item.size }));
  const rest = small.reduce((sum, item) => sum + item.size, 0);
  if (rest) {
    const many = { key: "small", size: rest };
    const place = blocks.findIndex((block) => block.size < rest);
    blocks.splice(place < 0 ? blocks.length : place, 0, many);
  }

  map.setAttribute("aria-label", mode === "rings"
    ? "Rings sized by space, each one a level deeper. Left and right move along a ring, up and down move out and in."
    : "Blocks sized by space. Use the arrow keys to move between them.");
  for (const button of document.querySelectorAll(".modes button")) {
    button.setAttribute("aria-pressed", String(button.dataset.act === mode));
  }
  if (blocks.length) map.replaceChildren(...(mode === "rings" ? [drawRings(blocks, width, height)] : drawBlocks(blocks, width, height)));
  else {
    map.replaceChildren();
    const words = STATES[view.state] || (view.items.length ? "Nothing in here takes up space." : "This folder is empty.");
    map.append(make("p", "empty", words));
  }
  const buttons = [...map.querySelectorAll("[data-key]")];
  const current = buttons.find((button) => button.dataset.key === focused);
  if (buttons.length) (current || buttons[0]).tabIndex = 0;
  if (current) current.focus();

  $("smaller").hidden = !small.length;
  $("smaller").textContent = smallTitle();
}

const smallTitle = () => `${whole.format(small.length)} smaller ${small.length === 1 ? "item" : "items"}`;

const label = (item, size) =>
  `${item ? item.name : smallTitle()}, ${bytes(size)}, ${share(size)}${item ? `, ${kind(item)}` : ""}`;

function drawBlocks(blocks, width, height) {
  const largest = view.items[0].size; // items come biggest first
  const boxes = squarify(blocks.map((block) => block.size), width, height);
  return blocks.map((block, index) => drawBlock(block, boxes[index], largest));
}

function drawBlock({ item, key, size }, box, largest) {
  const w = Math.max(box.w - GAP, 1), h = Math.max(box.h - GAP, 1);
  const button = make("button", `block ${item ? `t-${TYPES[item.type][0]}` : "many"}`);
  button.type = "button";
  button.tabIndex = -1;
  button.dataset.key = key;
  Object.assign(button.style, { left: `${box.x}px`, top: `${box.y}px`, width: `${w}px`, height: `${h}px` });
  // The square root keeps middle-sized items from all looking faded.
  if (item) button.style.setProperty("--strength", `${45 + 55 * Math.sqrt(size / largest)}%`);
  const title = item ? item.name : smallTitle();
  button.setAttribute("aria-label", label(item, size));
  if (w >= 52 && h >= 28) {
    const words = make("span", "words", item ? named(item) : make("span", "name", title));
    if (h >= 46) words.append(make("span", "extra", bytes(size)));
    if (h >= 78 && w >= 80 && item) words.append(make("span", "extra", isFolder(item) ? `Mostly ${TYPES[item.type][1].toLowerCase()}` : TYPES[item.type][1]));
    button.append(words);
  }
  if (item && isFolder(item) && w >= 80 && h >= 96 && item.mix.filter(Boolean).length > 1) button.append(mixBar(item.mix));
  return button;
}

// The first ring holds the same items as the blocks. Each further ring holds what is
// inside the folders of the ring before it, as far as the server sent it.
function drawRings(blocks, width, height) {
  const radius = Math.min(width, height) / 2 - 3;
  const hub = Math.max(radius * 0.24, 42);
  const thick = (radius - hub) / RINGS;
  const arcs = [];
  const add = ({ item, key, size }, start, ring) => {
    const end = start + (size / view.size) * 2 * Math.PI;
    const arc = shape("path", {
      d: sector(hub + ring * thick, hub + (ring + 1) * thick, start, end),
      class: `arc ${item ? `t-${TYPES[item.type][0]}` : "many"}`,
      role: "button", tabindex: "-1", "aria-label": label(item, size), "data-key": key,
    });
    arc.style.setProperty("--strength", `${100 - ring * 13}%`);
    arcs.push(arc);
    let from = start;
    (item?.inside || []).forEach((child, index) => {
      from = add({ item: child, key: `${key}.${index}`, size: child.size }, from, ring + 1);
    });
    return end;
  };
  let from = 0;
  for (const block of blocks) from = add(block, from, 0);

  const words = shape("text", { class: "hub-words", "aria-hidden": "true" }, bytes(view.size));
  return shape("svg", { class: "rings", viewBox: `${-width / 2} ${-height / 2} ${width} ${height}` },
    shape("circle", { class: view.trail.length > 1 ? "hub up" : "hub", r: hub - 3 }), words, ...arcs,
    shape("path", { class: "mark" })); // last, so that it lies on top
}

// A piece of a ring. Angles are clockwise from the top.
function sector(inner, outer, start, end) {
  const circle = (r) => `M0 ${-r}A${r} ${r} 0 1 1 0 ${r}A${r} ${r} 0 1 1 0 ${-r}Z`;
  if (end - start > 2 * Math.PI - 1e-4) return circle(outer) + circle(inner); // one arc cannot go all the way round
  const at = (r, angle) => `${(r * Math.sin(angle)).toFixed(3)} ${(-r * Math.cos(angle)).toFixed(3)}`;
  const large = end - start > Math.PI ? 1 : 0;
  return `M${at(outer, start)}A${outer} ${outer} 0 ${large} 1 ${at(outer, end)}` +
    `L${at(inner, end)}A${inner} ${inner} 0 ${large} 0 ${at(inner, start)}Z`;
}

function setMode(next) {
  mode = next;
  sessionStorage.setItem("mode", mode);
  hideTip();
  drawMap();
}

function listItem(item, key) {
  const button = make("button", "item", swatch(item.type), named(item), make("span", "size", bytes(item.size)),
    make("span", "kind", kind(item)), make("span", "share", share(item.size)));
  button.type = "button";
  if (key !== undefined) button.dataset.key = key;
  button.addEventListener("click", () => open(item));
  return make("li", "", button);
}

function draw() {
  show("results");
  const name = view.trail.at(-1).name;
  document.title = `${name} – DiskSpace`;
  $("up").disabled = view.trail.length === 1;
  $("trail").replaceChildren(...view.trail.map((step, index) => {
    const last = index === view.trail.length - 1;
    const crumb = make(last ? "span" : "button", "crumb", step.name);
    crumb.title = step.name;
    if (last) crumb.setAttribute("aria-current", "page");
    else {
      crumb.type = "button";
      crumb.addEventListener("click", () => go(step.folder));
    }
    return make("li", "", crumb);
  }));
  $("total").textContent = bytes(view.size);
  const time = new Date(view.finished * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  $("facts").textContent = `${files(view.files)}, measured at ${time}`;
  $("legend").replaceChildren(...TYPES.flatMap(([, label], type) => view.mix[type]
    ? [make("li", "", swatch(type), label, make("span", "size", bytes(view.mix[type])))] : []));
  $("top").replaceChildren(...view.items.slice(0, 10).map((item, index) => listItem(item, String(index))));

  const notes = [];
  if (view.unreadable) {
    notes.push(`${whole.format(view.unreadable)} ${view.unreadable === 1 ? "item" : "items"} in this scan could not be read. ` +
      "To include them, give your terminal Full Disk Access in System Settings, under Privacy & Security.");
  }
  if (view.inCloud) notes.push(`${whole.format(view.inCloud)} iCloud ${view.inCloud === 1 ? "folder is" : "folders are"} not downloaded, so not counted.`);
  if (view.otherDrives) notes.push(`${whole.format(view.otherDrives)} ${view.otherDrives === 1 ? "folder" : "folders"} on other drives not measured.`);
  $("notes").textContent = notes.join(" ");
  $("hidden-space").hidden = !view.hidden;
  $("hidden-space").textContent = hiddenTitle();
  drawMap();
}

// ---- Moving around

async function load(id, scan = status.scan) {
  const mine = ++request;
  const answer = await ask(`/api/folder?scan=${scan}&id=${id}`);
  if (mine !== request) return false;
  view = answer;
  return true;
}

async function go(id, { from, record = true } = {}) {
  const inside = $("results").contains(document.activeElement);
  try {
    if (!await load(id)) return;
  } catch (error) {
    await refresh();
    return showStart(error.message);
  }
  const place = { scan: view.scan, folder: view.folder };
  if (record) history.pushState(place, ""); else history.replaceState(place, "");
  draw();
  if (inside && !$("results").contains(document.activeElement)) map.querySelector("[data-key]")?.focus({ focusVisible: false });
  hideTip();
  if (from && !calm.matches) {
    const { left, top, width, height } = map.getBoundingClientRect();
    map.animate(mode === "rings" ? [{ opacity: 0.3 }, { opacity: 1 }] : [
      { transformOrigin: "0 0", opacity: 0.3, transform: `translate(${from.left - left}px, ${from.top - top}px) scale(${from.width / width}, ${from.height / height})` },
      { transformOrigin: "0 0", opacity: 1, transform: "none" },
    ], { duration: 200, easing: "ease-out" });
  }
}

function up() {
  if (view && view.trail.length > 1) go(view.trail.at(-2).folder);
}

// `parent` is the folder the item is in: anything with a `folder` id and a `path`.
function open(item, from, parent = view) {
  if (isFolder(item)) go(item.folder, { from });
  else showFile(item, parent);
}

function showFile(item, parent, found = false) {
  const facts = [
    ["Location", join(parent.path, item.name)],
    ["Type", TYPES[item.type][1]],
    ["Space used", item.counted ? bytes(item.size) : "None extra: this is a second name for a file already counted"],
  ];
  if (bytes(item.length) !== bytes(item.size)) facts.push(["File length", bytes(item.length)]);
  facts.push(["Modified", new Date(item.modified * 1000).toLocaleString([], { dateStyle: "long", timeStyle: "short" })]);
  const list = make("dl");
  for (const [term, value] of facts) list.append(make("dt", "", term), make("dd", "", value));
  const { scan } = view;
  const message = make("span");
  message.setAttribute("role", "status");
  const finder = make("button", "", "Show in Finder");
  finder.type = "button";
  finder.addEventListener("click", async () => {
    message.textContent = "";
    try {
      await ask("/api/reveal", { scan, folder: parent.folder, name: item.name });
    } catch (error) { message.textContent = error.message; }
  });
  const advice = make("section", "advice");
  openDetails(item.name, list, make("div", "row", finder, ...(found ? [mapButton(parent.folder)] : []), message), advice);
  showAdvice(advice, join(parent.path, item.name), scan);
}

// Adds the suggestions a file belongs to: its own, or that of a folder it is in.
async function showAdvice(section, path, scan) {
  const waiting = make("p", "message", "Looking for suggestions…");
  waiting.setAttribute("role", "status");
  section.append(waiting);
  let groups;
  try {
    ({ groups } = await ask(`/api/suggestions?scan=${scan}`));
  } catch (error) {
    waiting.textContent = error.message;
    return;
  }
  const parts = groups.flatMap((group) => group.items.flatMap((item) => {
    const inside = item.places.some((place) => place.length === null && path.startsWith(`${place.path}/`));
    if (!inside && !item.places.some((place) => place.path === path)) return [];
    return [make("h3", "", `Suggestion: ${group.title.toLowerCase()}`),
      ...(inside ? [make("p", "message", "This file is part of a folder with a suggestion. The advice is about the whole folder, not just this file.")] : []),
      make("ul", "", suggestion(item, scan))];
  }));
  section.replaceChildren(...parts);
  const first = section.querySelector("details");
  if (first) first.open = true;
}

const hiddenTitle = () => `${bytes(view.hidden)} more is in use on this drive`;

function showHidden() {
  const reasons = [
    "Storage that macOS keeps for itself, such as for starting up, for recovery and as extra memory.",
    "Snapshots: earlier versions of your files, such as those Time Machine keeps. macOS removes them when it needs the space.",
    "Folders that DiskSpace was not allowed to read.",
    "Other volumes that share the same disk.",
  ];
  openDetails(hiddenTitle(),
    make("p", "", "DiskSpace compared what it measured with what the drive reports as used. The rest is not in any file it could find. It can be:"),
    make("ul", "reasons", ...reasons.map((reason) => make("li", "", reason))),
    make("p", "message", "It is not in the map, because there is nothing to open."));
}

function mapButton(folder) {
  const button = make("button", "", "Show in map");
  button.type = "button";
  button.addEventListener("click", () => {
    details.close();
    go(folder);
  });
  return button;
}

function showFind() {
  const { scan } = view;
  const summary = make("p");
  summary.setAttribute("role", "status");
  const list = make("ol", "found");
  let timer;

  const look = async (mine) => {
    try {
      const answer = await ask(`/api/find?${new URLSearchParams({ scan, ...wanted })}`);
      if (mine !== findRequest) return;
      summary.textContent = foundWords(answer);
      list.replaceChildren(...answer.items.map(foundItem));
      $("details-body").scrollTop = 0;
    } catch (error) {
      if (mine !== findRequest) return;
      summary.textContent = error.message;
      list.replaceChildren();
    }
  };
  const change = (key, value, wait) => {
    wanted[key] = value;
    years.disabled = wanted.kind === "folders"; // the scan keeps no date for them
    clearTimeout(timer);
    const mine = ++findRequest;
    timer = setTimeout(look, wait, mine);
  };
  const menu = (key, options) => {
    const select = make("select", "", ...options.map(([value, words]) => {
      const option = make("option", "", words);
      option.value = value;
      return option;
    }));
    select.value = wanted[key];
    select.addEventListener("change", () => change(key, select.value, 0));
    return select;
  };

  const name = make("input");
  Object.assign(name, { value: wanted.q, maxLength: 200, autocomplete: "off", spellcheck: false });
  name.addEventListener("input", () => change("q", name.value, 200));
  const kinds = menu("kind", [["files", "All files"], ...TYPES.map(([, words], type) => [String(type), words]), ["folders", "Folders"]]);
  const years = menu("years", [["0", "Any time"], ["1", "Over 1 year ago"], ["2", "Over 2 years ago"], ["5", "Over 5 years ago"]]);
  openDetails("Find in the whole scan", make("div", "find", make("label", "", "Name contains", name),
    make("label", "", "Kind", kinds), make("label", "", "Last changed", years)), summary, list);
  name.focus();
  change("q", name.value, 0);
}

function foundWords({ count, size, items }) {
  if (!count) return "Nothing found.";
  const things = wanted.kind === "folders" ? `${whole.format(count)} ${count === 1 ? "folder" : "folders"}` : files(count);
  return `${things}, ${bytes(size)}.${count > items.length ? ` Showing the ${whole.format(items.length)} biggest.` : ""}`;
}

function foundItem(item) {
  const place = make("span", "kind", item.parent.path);
  place.title = item.parent.path;
  const date = isFolder(item) ? "" : new Date(item.modified * 1000).toLocaleDateString([], { dateStyle: "medium" });
  const button = make("button", "item", swatch(item.type), named(item), make("span", "size", bytes(item.size)),
    place, make("span", "share", date));
  button.type = "button";
  button.addEventListener("click", () => {
    if (!isFolder(item)) return showFile(item, item.parent, true);
    details.close();
    go(item.folder);
  });
  return make("li", "", button);
}

async function showFolder() {
  try {
    await ask("/api/reveal", { scan: view.scan, folder: view.folder });
  } catch (error) {
    openDetails("Show in Finder", make("p", "", error.message));
  }
}

function showSmall() {
  const list = make("ol");
  const more = make("button", "", "Show more");
  more.type = "button";
  let shown = 0;
  const add = () => {
    list.append(...small.slice(shown, shown + LIST_STEP).map((item) => listItem(item)));
    shown += LIST_STEP;
    more.hidden = shown >= small.length;
  };
  more.addEventListener("click", add);
  add();
  openDetails(smallTitle(), list, more);
}

async function showSuggestions(button) {
  if (button.ariaBusy === "true") return;
  const before = view;
  button.ariaBusy = "true";
  button.textContent = "Looking…";
  let body;
  try {
    body = suggestionList(await ask(`/api/suggestions?scan=${before.scan}`));
  } catch (error) {
    body = [make("p", "", error.message)];
  } finally {
    button.ariaBusy = "false";
    button.textContent = "Suggestions";
  }
  // Something else was opened in the meantime.
  if (view !== before || $("results").hidden || details.open) return;
  openDetails("Suggestions", ...body);
}

function suggestionList({ scan, groups, unchecked }) {
  const parts = [make("p", "", groups.length
    ? "Click a suggestion to see what it is and how to remove it. DiskSpace moves something to the Trash only when you confirm it, and never empties the Trash."
    : "Nothing stands out in this scan.")];
  if (groups.length) parts.push(make("p", "message", "Sizes are the most you can gain: sometimes less space comes free."));
  if (unchecked.length) {
    parts.push(make("details", "unchecked",
      make("summary", "", `Some places could not be checked: ${unchecked.join(", ")}`),
      make("p", "", "macOS did not let DiskSpace look there. To include them:"),
      steps([
        "Open System Settings, then Privacy & Security, then Full Disk Access.",
        "Turn on the app you start DiskSpace from, such as Terminal.",
        "Quit that app, start DiskSpace again and measure the folder again.",
      ])));
  }
  return [...parts, ...groups.map((group) => suggestionGroup(group, scan))];
}

function suggestionGroup(group, scan) {
  const entry = (item) => suggestion(item, scan);
  const title = make("h3", "", make("span", "name", group.title), make("span", "size", `up to ${bytes(group.size)}`));
  const list = make("ul", "", ...group.items.slice(0, FIRST_SUGGESTIONS).map(entry));
  const body = [make("p", "message", group.about), list];
  const rest = group.items.slice(FIRST_SUGGESTIONS);
  const left = group.count - group.items.length;
  const cut = left ? [make("p", "message", `And ${whole.format(left)} smaller ${left === 1 ? "one" : "ones"}.`)] : [];
  if (rest.length) {
    const more = make("button", "", `Show all ${whole.format(group.items.length)}`);
    more.type = "button";
    more.addEventListener("click", () => {
      const added = rest.map(entry);
      list.append(...added);
      more.replaceWith(...cut);
      added[0].querySelector("summary").focus();
    });
    body.push(more);
  } else body.push(...cut);
  return group.closed
    ? make("details", "group", make("summary", "", title), ...body)
    : make("section", "group", title, ...body);
}

const steps = (list) => make("ol", "steps", ...list.map((step) => make("li", "", step)));

function suggestion(item, scan) {
  const [className, label] = SAFETY[item.safety];
  let what = item.what;
  if (item.modified !== null) {
    what += `, last changed ${new Date(item.modified * 1000).toLocaleDateString([], { dateStyle: "long" })}`;
  }
  const entry = make("details", "",
    make("summary", "",
      make("span", "title", make("span", "name", item.name), make("span", "size", bytes(item.size))),
      make("span", "title", make("span", "message", what), make("span", `safety ${className}`, label))),
    make("h4", "", "If you remove it"), make("p", "", item.after),
    make("h4", "", "How to remove it"), steps(item.steps));
  if (item.command) entry.append(make("code", "", item.command));
  entry.append(make("h4", "", "Where it is"), ...item.places.map((place) => placeOf(place, scan)));
  if (item.morePlaces) entry.append(make("p", "message", `And ${whole.format(item.morePlaces)} more.`));
  return make("li", "suggestion", entry);
}

function placeOf(place, scan) {
  const button = (label, act) => {
    const element = make("button", "", label);
    element.type = "button";
    element.addEventListener("click", () => act(element));
    return element;
  };
  const message = make("p", "", "");
  message.setAttribute("role", "status");
  const say = (words) => { message.textContent = words; };
  const act = (what, extra) => ask(`/api/${what}`, { scan, place: place.id, ...extra });

  const finder = button("Show in Finder", async () => {
    say("");
    try { await act("show"); } catch (error) { say(error.message); }
  });
  const inMap = button("Show in map", () => {
    details.close();
    go(place.folder);
  });
  const buttons = make("div", "row", finder, inMap);
  const done = () => {
    buttons.replaceChildren();
    say("Moved to the Trash. The space comes free when you empty the Trash. Rescan to update the map.");
  };
  const normal = [finder, inMap];
  if (place.trash) {
    const confirmMove = (question, extra) => {
      const cancel = button("Cancel", () => {
        buttons.replaceChildren(...normal);
        say("");
        trash.focus();
      });
      const confirm = button("Move to Trash", async () => {
        confirm.disabled = cancel.disabled = true;
        say("Moving…");
        try {
          await act("trash", extra);
          place.moved = true;
          done();
        } catch (error) {
          if (error.lastCopy) return confirmMove(`${error.message} Move it to the Trash anyway?`, { lastCopy: true });
          buttons.replaceChildren(...normal);
          say(error.message);
          trash.focus();
        }
      });
      buttons.replaceChildren(confirm, cancel);
      say(question);
      cancel.focus();
    };
    const trash = button("Move to Trash…", () =>
      confirmMove(`Move “${place.where.at(-1)}” to the Trash?${place.length === null ? " Quit the app first." : ""}`));
    normal.push(trash);
    buttons.append(trash);
  }
  if (place.moved) done();
  return make("div", "place", make("p", "", place.where.join(" › ")), message, buttons);
}

function openDetails(title, ...body) {
  hideTip();
  $("details-title").textContent = title;
  $("details-body").replaceChildren(...body);
  if (!details.open) details.showModal();
  $("details-body").scrollTop = 0;
}

// ---- Choosing and scanning

function showStart(message = "") {
  request++;
  show("start");
  $("start-message").textContent = message;
  $("back-to-results").hidden = !status.scan;
  loadDrives();
}

async function loadDrives() {
  const mine = ++driveRequest;
  let drives = [];
  try { ({ drives } = await ask("/api/drives")); } catch { /* choosing a folder still works */ }
  if (mine !== driveRequest) return;
  $("drives").hidden = !drives.length;
  $("drive-list").replaceChildren(...drives.map((drive) => make("li", "", driveButton(drive))));
}

function driveButton({ name, path, network, total, used, free }) {
  const known = total !== null;
  const button = make("button", "drive", make("span", "title", make("span", "name", name),
    make("span", "size", known ? `${bytes(free)} free of ${bytes(total)}` : "Not answering")));
  button.type = "button";
  if (known) {
    const part = make("i");
    part.style.width = `${total ? (used / total) * 100 : 0}%`;
    button.append(make("span", "used", part));
  }
  if (network) button.append(make("span", "message", "Network drive, can take a while"));
  button.addEventListener("click", () => scan(path));
  return button;
}

async function refresh() {
  try { status = await ask("/api/status"); } catch { /* the caller already has a message */ }
}

async function pick(button) {
  button.disabled = true;
  $("start-message").textContent = "";
  try {
    const { path } = await ask("/api/pick", {});
    if (path) await scan(path);
  } catch (error) {
    showStart(error.message);
  } finally {
    button.disabled = false;
  }
}

async function scan(path, names = []) {
  try {
    await ask("/api/scan", { path });
  } catch (error) {
    return showStart(error.message);
  }
  await follow(names);
}

// Waits for the running scan, then opens the folder reached by `names`.
async function follow(names = []) {
  request++;
  show("scanning");
  let current = "", since = 0;
  try {
    for (;;) {
      status = await ask("/api/status");
      if (status.state !== "scanning") break;
      $("scan-bytes").textContent = bytes(status.bytes);
      $("scan-files").textContent = files(status.files);
      $("scan-current").textContent = status.current;
      if (status.current !== current) [current, since] = [status.current, Date.now()];
      $("scan-stuck").hidden = Date.now() - since < 4000;
      await new Promise((done) => setTimeout(done, 200));
    }
    if (status.state !== "done") return showStart(status.error || "Scan cancelled.");
    let id = 0;
    await load(id);
    for (const name of names) {
      const next = view.items.find((item) => isFolder(item) && item.name === name);
      if (!next) break;
      id = next.folder;
      await load(id);
    }
    await go(id);
  } catch (error) {
    showStart(error.message);
  }
}

// ---- Hover

function itemFor(element) {
  const key = element?.dataset.key;
  return key === undefined || key === "small" ? null : itemsTo(key).at(-1);
}

// A key such as "3.0.2" is a way down: item 3, the first item inside it, the third inside that.
function itemsTo(key) {
  const way = [];
  let items = view.items;
  for (const index of key.split(".")) {
    way.push(items[index]);
    items = items[index].inside;
  }
  return way;
}

function light(key) {
  for (const element of document.querySelectorAll(".hot")) element.classList.remove("hot");
  if (key !== undefined) for (const element of $("results").querySelectorAll(`[data-key="${key}"]`)) element.classList.add("hot");
  const arc = key === undefined ? null : map.querySelector(`.arc[data-key="${key}"]`);
  map.querySelector(".mark")?.setAttribute("d", arc ? arc.getAttribute("d") : "");
}

function hideTip() {
  tip.hidden = true;
  light();
}

function showTip(target, x, y) {
  const item = itemFor(target);
  light(target.dataset.key);
  if (item) {
    tip.replaceChildren(make("p", "name", item.name), make("p", "", `${bytes(item.size)}, ${share(item.size)}`),
      make("p", "message", isFolder(item) && item.state === "ok" ? files(item.files) : kind(item)));
    if (isFolder(item) && item.size) {
      const parts = item.mix.map((size, type) => ({ size, type })).filter((part) => part.size)
        .sort((a, b) => b.size - a.size);
      tip.append(make("ul", "", ...parts.map(({ size, type }) =>
        make("li", "", swatch(type), TYPES[type][1], make("span", "size", bytes(size))))));
    }
  } else {
    tip.replaceChildren(make("p", "name", smallTitle()), make("p", "", "Click to list them"));
  }
  tip.hidden = false;
  const { width, height } = tip.getBoundingClientRect();
  const left = x + 14 + width > innerWidth - 8 ? x - width - 14 : x + 14;
  const top = Math.min(y + 14, innerHeight - height - 8);
  tip.style.transform = `translate(${Math.max(8, left)}px, ${Math.max(8, top)}px)`;
}

for (const area of [map, $("top")]) {
  area.addEventListener("pointermove", (event) => {
    if (event.pointerType === "touch") return;
    const target = event.target.closest("[data-key]");
    if (target) showTip(target, event.clientX, event.clientY); else hideTip();
  });
  area.addEventListener("pointerleave", hideTip);
  area.addEventListener("focusin", (event) => {
    const target = event.target.closest("[data-key]");
    if (!target?.matches(":focus-visible")) return;
    const box = target.getBoundingClientRect();
    showTip(target, box.left + Math.min(box.width / 2, 120), box.top + Math.min(box.height / 2, 60));
  });
  area.addEventListener("focusout", hideTip);
}

// ---- Clicks and keys

map.addEventListener("click", (event) => {
  if (event.target.closest(".hub")) return up();
  const block = event.target.closest("[data-key]");
  if (!block) return;
  const item = itemFor(block);
  if (!item) return showSmall();
  const parent = itemsTo(block.dataset.key).slice(0, -1)
    .reduce((above, { folder, name }) => ({ folder, path: join(above.path, name) }), view);
  open(item, block.getBoundingClientRect(), parent);
});

map.addEventListener("keydown", (event) => {
  if (event.metaKey || event.ctrlKey || event.altKey) return; // a browser shortcut
  const arc = event.target.closest(".arc");
  if (arc && (event.key === "Enter" || event.key === " ")) { // a real button does this by itself
    event.preventDefault();
    if (!event.repeat) arc.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    return;
  }
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
  if (!step) return;
  const next = arc ? nextArc(arc, event.key)
    : step > 0 ? event.target.nextElementSibling : event.target.previousElementSibling;
  event.preventDefault();
  if (!next) return;
  event.target.tabIndex = -1;
  next.tabIndex = 0;
  next.focus();
});

function nextArc(arc, pressed) {
  const { key } = arc.dataset;
  const find = (wanted) => map.querySelector(`.arc[data-key="${wanted}"]`);
  if (pressed === "ArrowUp") return find(`${key}.0`);
  if (pressed === "ArrowDown") return key.includes(".") ? find(key.slice(0, key.lastIndexOf("."))) : null;
  const depth = key.split(".").length;
  const ring = [...map.querySelectorAll(".arc")].filter((other) => other.dataset.key.split(".").length === depth);
  return ring.at((ring.indexOf(arc) + (pressed === "ArrowRight" ? 1 : -1)) % ring.length);
}

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !details.open && !$("results").hidden) up();
});

const actions = {
  pick,
  up,
  blocks: () => setMode("blocks"),
  rings: () => setMode("rings"),
  finder: showFolder,
  find: showFind,
  suggestions: showSuggestions,
  start() {
    history.pushState({ start: true }, "");
    showStart();
  },
  cancel: () => ask("/api/cancel", {}).catch((error) => showStart(error.message)),
  rescan: () => scan(status.path, view.trail.slice(1).map((step) => step.name)),
};
for (const button of document.querySelectorAll("[data-act]")) {
  button.addEventListener("click", () => actions[button.dataset.act](button));
}
$("smaller").addEventListener("click", showSmall);
$("hidden-space").addEventListener("click", showHidden);
$("back-to-results").addEventListener("click", () => go(view?.scan === status.scan ? view.folder : 0));
$("path-form").addEventListener("submit", (event) => {
  event.preventDefault();
  scan($("path").value.trim());
});

function restore(place) {
  if (!$("scanning").hidden) return;
  if (place?.scan && place.scan === status.scan) go(place.folder, { record: false });
  else if (!place || place.start || !status.scan) showStart();
  else go(0, { record: false }); // from before a rescan
}
addEventListener("popstate", (event) => restore(event.state));
addEventListener("hashchange", () => { // a new address was pasted into this tab
  if (location.hash.length < 2) return;
  takeToken();
  location.reload();
});
new ResizeObserver(drawMap).observe(map);

(async () => {
  try {
    status = await ask("/api/status");
  } catch (error) {
    return showStart(error.message);
  }
  if (status.state === "scanning") follow();
  else restore(history.state);
})();
