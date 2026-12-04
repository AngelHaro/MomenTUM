// MomenTUM site bootstrap: wires every section module to its root element.
import { core, initForms, initReveals, initTickers } from "./core.js";
import * as atmos from "./atmos.js";
import * as header from "./header.js";
import * as stage from "./stage.js";
import * as intake from "./intake.js";
import * as pipeline from "./pipeline.js";
import * as pricing from "./pricing.js";
import * as usecases from "./usecases.js";
import * as faq from "./faq.js";
import * as dock from "./dock.js";
import * as app from "./app.js";

const $ = (sel) => document.querySelector(sel);

function boot(name, fn, root) {
  if (!root) {
    console.error(`[momentum] missing root for ${name}`);
    return undefined;
  }
  try {
    return fn(root, core);
  } catch (err) {
    console.error(`[momentum] ${name} failed to start`, err);
    return undefined;
  }
}

document.documentElement.classList.toggle("is-touch", core.isTouch());

// Hero orb: drawn by atmos, hosted by the stage, driven by stage:state.
let heroOrb;
core.on("stage:state", ({ state }) => heroOrb?.setState(state));

boot("atmos", atmos.init, $("#atmos"));
boot("header", header.init, $("#site-header"));
// Sections that listen to the stage and the flow must be ready before those start emitting.
boot("intake", intake.init, $("#step-brief"));
boot("pipeline", pipeline.init, $("#how"));
boot("pricing", pricing.init, $("#pricing"));
boot("usecases", usecases.init, $("#usecases"));
boot("faq", faq.init, $("#faq"));
boot("cta", faq.initCta, $("#start-cta"));
boot("footer", faq.initFooter, $("#site-footer"));
boot("dock", dock.init, $("#dock"));

const heroCanvas = $("#hero-m");
if (heroCanvas) {
  try {
    heroOrb = atmos.create(heroCanvas, core);
  } catch (err) {
    console.error("[momentum] hero orb failed to start", err);
  }
}

initForms();
initReveals(document);
initTickers(document);
boot("stage", stage.init, $("#stage"));

// The flow goes last: on load it may restore a session and emit app:state / intake:restore.
boot("app", app.init, $("#flow"));
