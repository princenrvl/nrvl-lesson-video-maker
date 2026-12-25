const $ = id => document.getElementById(id);
const chosen = name => document.querySelector(`input[name=${name}]:checked`).value;
const MINE = "My voice";
const EMPTY = { input: 0, output: 0, cached: 0, cost: null };
// One per service, only until the app quits. Not "keys" or "value": pywebview declares those itself.
const savedKeys = {};
let voices = {}, lastVoice, videoName, scriptShape, api;
let thisVideo = { ...EMPTY }, sinceOpening = 0, repairs = 0;

// ---------- Status and buttons ----------

function say(text, problem = false) {
  $("status").textContent = text;
  $("status").classList.toggle("problem", problem);
}

function refresh() {
  const busy = document.body.classList.contains("busy"), ready = $("script").value.trim() !== "";
  $("write").disabled = busy;
  $("render").disabled = busy || !ready;
  $("render").hidden = busy;
  $("stop").hidden = !busy;
  $("stop").disabled = false;
  $("save").hidden = busy || !videoName;
  $("write").classList.toggle("next", !ready);
  $("render").classList.toggle("next", ready);
}

async function work(text, job) {
  const started = Date.now();
  const tick = async () => {
    const line = await api.progress();
    if (!document.body.classList.contains("busy")) return;
    say(`${text(line)} (${Math.round((Date.now() - started) / 1000)} s)`);
  };
  document.body.classList.add("busy");
  refresh();
  tick();
  const timer = setInterval(tick, 1000);
  let done = () => {};
  try { done = await job(); }
  catch (error) { done = () => say(error.message, true); }
  clearInterval(timer);
  document.body.classList.remove("busy");
  refresh();
  done();
}

function show(tab) {
  for (const name of ["video", "script"]) {
    $(`tab-${name}`).setAttribute("aria-selected", name === tab);
    $(`${name}-panel`).hidden = name !== tab;
  }
}

// ---------- AI usage ----------

function count(used, by) {
  for (const k of ["input", "output", "cached"]) thisVideo[k] += used[k];
  if (used.cost !== null) thisVideo.cost = (thisVideo.cost || 0) + used.cost;
  sinceOpening += used.input + used.output;
  const { input, output, cached, cost } = thisVideo, total = input + output;
  const parts = { new: input - cached, cached, output };
  for (const [name, value] of Object.entries(parts)) {
    $(`u-${name}`).textContent = value.toLocaleString();
    document.querySelector(`#meter .${name}`).style.width = `${total ? value / total * 100 : 0}%`;
  }
  $("u-total").textContent = total.toLocaleString();
  $("u-session").textContent = sinceOpening.toLocaleString();
  $("u-cost").textContent = cost === null ? "Not reported" : `$${cost.toFixed(3)}`;
  $("u-repairs").textContent = repairs;
  $("u-model").textContent = $("u-model").title = by;
}

// ---------- Settings ----------

function showShape() {
  const portrait = chosen("shape") === "portrait", short = +$("resolution").value, long = short * 16 / 9;
  document.body.classList.toggle("portrait", portrait);
  $("size").textContent = portrait ? `${short} × ${long}` : `${long} × ${short}`;
  if (scriptShape && scriptShape !== chosen("shape") && $("script").value.trim())
    say(`This script was laid out for ${scriptShape}. Write it again for ${chosen("shape")}.`, true);
}

async function showModels() {
  const provider = chosen("provider"), service = $("service").value, key = savedKeys[service] || "";
  const same = () => provider === chosen("provider") && service === $("service").value;
  $("online").hidden = provider !== "online";
  $("key").value = key;
  $("model-hint").hidden = true;
  $("model").replaceChildren(new Option("Looking for models", ""));
  let models = [], hint;
  try { ({ models, hint } = await api.list_models(provider, service, key)); }
  catch (error) { hint = error.message; }
  if (!same()) return;  // changed while waiting
  $("model").replaceChildren(...models.map(name => new Option(name.replace(`${service}: `, ""), name)));
  if (!models.length) {
    $("model").append(new Option("No models yet", ""));
    $("model-hint").textContent = hint;
    $("model-hint").hidden = false;
  }
}

function showVoice() {
  if ($("voice").value === MINE) $("my-voice").showModal();
  else lastVoice = $("voice").value;
  showVoiceButton();
}

// ---------- Own voice ----------

let recorder;

async function record() {
  if (recorder) return recorder.stop();
  $("voice-problem").textContent = "";
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { $("voice-problem").textContent = "The microphone is blocked. Allow it in System Settings, Privacy & Security, Microphone."; return; }
  const parts = [], started = Date.now();
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = event => parts.push(event.data);
  const timer = setInterval(() => {
    const seconds = Math.round((Date.now() - started) / 1000);
    $("sample").textContent = `Recording, ${seconds} s`;
    if (seconds >= 15) recorder.stop();
  }, 250);
  recorder.onstop = () => {
    clearInterval(timer);
    stream.getTracks().forEach(track => track.stop());
    recorder = null;
    $("record").textContent = "Record again";
    $("record").classList.remove("on");
    const reader = new FileReader();
    reader.onload = () => api.save_recording(reader.result.split(",")[1]).then(
      () => $("sample").textContent = "Recording ready",
      error => $("voice-problem").textContent = error.message);
    reader.readAsDataURL(new Blob(parts, { type: parts[0]?.type }));
  };
  recorder.start();
  $("record").textContent = "Stop";
  $("record").classList.add("on");
}

function leaveVoice() {
  if (recorder) recorder.stop();
  $("my-voice").close();
}

function cancelVoice() {
  leaveVoice();
  $("voice").value = lastVoice;
  showVoiceButton();
}

function showVoiceButton() {
  $("voice-button").textContent = $("voice").value === MINE ? "Change" : "Listen";
}

// ---------- Main steps ----------

const writeScript = () => work(() => "Writing the script", async () => {
  const provider = chosen("provider"), model = $("model").value, shape = chosen("shape");
  const result = await api.write_script($("topic").value, +$("length").value, shape, provider, model, $("key").value);
  return () => {
    thisVideo = { ...EMPTY };
    repairs = 0;
    scriptShape = shape;
    $("script").value = result.script;
    count(result.usage, `${provider === "claude" ? "Claude " : ""}${model.replace(/^.*?: /, "")}`);
    show("script");
    refresh();
    say(`Script ready in ${Math.round(result.seconds)} s. Edit it if you like, then render.`);
  };
});

const renderVideo = () => {
  const lines = $("script").value.split("self.say(").length - 1;
  return work(line => line ? `Making line ${line} of ${Math.max(line, lines)}` : "Starting the render", async () => {
    const model = $("model").value;
    const result = await api.render($("script").value, $("voice").value, chosen("shape"),
      +$("resolution").value, chosen("provider"), model, $("key").value);
    return () => {
      $("script").value = result.script;
      repairs += result.repairs;
      if (result.repairs) count(result.usage, model);
      if (!result.video) return say(`The render failed.\n${result.error}`, true);
      videoName = result.video;
      $("video").src = `videos/${videoName}`;
      $("video").hidden = $("save").hidden = false;
      $("board").hidden = true;
      show("video");
      say(`Video ready in ${Math.round(result.seconds)} s. It is in Movies, in the Lesson Video Maker folder.`);
    };
  });
};

// ---------- Updates ----------

async function findUpdate() {
  let update;
  try { update = await api.find_update(); } catch { return; }  // offline: look again later
  if (!update || $("update").open) return;
  $("update-open").textContent = `Update to ${update.version}`;
  $("update-open").hidden = false;
  $("update-title").textContent = `What is new in ${update.version}`;
  $("update-notes").replaceChildren(...update.notes.flatMap(({ version, changes }) => {
    const title = document.createElement("h3"), text = document.createElement("p");
    title.textContent = version;
    text.textContent = changes.replace(/^[-*] /gm, "• ").replace(/\*\*|`/g, "");
    return update.notes.length > 1 ? [title, text] : [text];
  }));
  $("update-about").textContent = `Download: ${update.size < 1e9 ? Math.ceil(update.size / 1e6) + " MB" : (update.size / 1e9).toFixed(1) + " GB"}. `
    + "The app closes and opens again by itself. Your videos stay, but the topic and script on screen are cleared.";
}

async function installUpdate() {
  const say = (text, problem = false) => {
    $("update-status").textContent = text;
    $("update-status").classList.toggle("problem", problem);
  };
  if (document.body.classList.contains("busy")) return say("Wait for the current job to finish, or stop it first.", true);
  $("update-now").disabled = $("update-later").disabled = true;
  say("Starting the download");
  const timer = setInterval(async () => {
    const text = await api.update_progress();
    if (text && $("update-now").disabled) say(text);
  }, 500);
  try { await api.install_update(); }  // only returns if it fails
  catch (error) {
    $("update-now").disabled = $("update-later").disabled = false;
    say(error.message, true);
  }
  clearInterval(timer);
}

// ---------- Start ----------

$("length").oninput = () => $("length-text").textContent = `${$("length").value} seconds`;
$("resolution").onchange = showShape;
document.querySelectorAll("input[name=shape]").forEach(input => input.onchange = showShape);
document.querySelectorAll("input[name=provider]").forEach(input => input.onchange = showModels);
$("refresh").onclick = $("service").onchange = showModels;
$("key").onchange = () => { savedKeys[$("service").value] = $("key").value.trim(); showModels(); };
$("get-key").onclick = () => api.get_key($("service").value);
$("stop").onclick = () => { $("stop").disabled = true; api.stop(); };
$("script").oninput = refresh;
$("tab-video").onclick = () => show("video");
$("tab-script").onclick = () => show("script");
$("about-open").onclick = () => $("about").showModal();
$("update-open").onclick = () => $("update").showModal();
$("update-later").onclick = () => $("update").close();
$("update-now").onclick = installUpdate;
$("update").oncancel = event => { if ($("update-now").disabled) event.preventDefault(); };
$("voice").onchange = showVoice;
$("voice-button").onclick = () => {
  if ($("voice").value === MINE) return $("my-voice").showModal();
  $("listen").src = `voices/${voices[$("voice").value].file}`;
  $("listen").play();
};
$("record").onclick = record;
$("pick").onclick = () => api.pick_sample().then(
  name => { if (name) $("sample").textContent = name; $("voice-problem").textContent = ""; },
  error => $("voice-problem").textContent = error.message);
$("voice-cancel").onclick = cancelVoice;
$("my-voice").oncancel = event => { event.preventDefault(); cancelVoice(); };
$("voice-use").onclick = () => api.use_my_voice($("words").value, $("permission").checked).then(
  () => { lastVoice = MINE; leaveVoice(); },
  error => $("voice-problem").textContent = error.message);
$("write").onclick = writeScript;
$("render").onclick = renderVideo;
$("save").onclick = () => api.save_copy(videoName).then(
  saved => saved && say("Copy saved."), error => say(error.message, true));

window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  const start = await api.start();
  voices = start.voices;
  document.querySelectorAll(".version").forEach(place => place.textContent = start.version);
  $("service").append(...start.services.map(name => new Option(name, name)));
  for (const [name, voice] of Object.entries(voices)) $("voice").append(new Option(`${name}. ${voice.about}`, name));
  $("voice").append(new Option(`${MINE}. Record or choose a file`, MINE));
  lastVoice = $("voice").value;
  showModels();
  findUpdate();
  setInterval(findUpdate, 6 * 60 * 60 * 1000);
});
showShape();
refresh();
