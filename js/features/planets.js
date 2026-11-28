"use strict";
/* ---------- Erfolge: Planeten-Leiter, vom Todesstern I über die Planeten bis zum Todesstern II ----------
   Ziel = Gesamtdistanz aller Trainings erreicht den Äquatorumfang (π × Durchmesser). Durchmesser in km nach Star Wars.
   Farben: [hell, mittel, dunkel, Landflächen]. Der Todesstern II kommt als Finale obendrauf (zusätzlich zum grössten Planeten). */
const PLANETS = [
  {name:"Todesstern I", d:160, station:true, c:["#eceef3","#a3a8b6","#4a4f60","#6c7284"]},
  {name:"Mustafar", d:4200,   c:["#ffb347","#d6401c","#4a1408","#2a0c06"]},
  {name:"Endor",    d:4900,   c:["#b9e3a0","#4f9a4a","#1f5a2c","#2f7a38"]},
  {name:"Hoth",     d:7200,   c:["#ffffff","#d7ecfa","#9cc4e4","#ffffff"]},
  {name:"Dagobah",  d:8900,   c:["#b7c98a","#5f7a3c","#2b3d1c","#44582a"]},
  {name:"Mygeeto",  d:10088,  c:["#f2fbff","#b8dff2","#6aa6cf","#e6f4fb"]},
  {name:"Yavin IV", d:10200,  c:["#9fd57e","#3f8f3a","#17501f","#2b7a2e"]},
  {name:"Tatooine", d:10465,  c:["#ffe0a0","#e0aa52","#8a5a1e","#c98e3e"]},
  {name:"Geonosis", d:11370,  c:["#f0b88a","#c0663a","#6a2c14","#a3502a"]},
  {name:"Naboo",    d:12120,  c:["#8fd0f5","#3b82c4","#1b4f93","#5aa86b"]},
  {name:"Coruscant",d:12240,  c:["#e7e2d2","#9a98a0","#4e4f5c","#c7a65a"]},
  {name:"Alderaan", d:12500,  c:["#a9dcf7","#4d98d6","#1f5e9e","#6bb172"]},
  {name:"Kashyyyk", d:12765,  c:["#a9dc8a","#3e9a4e","#14502c","#2a7a3a"]},
  {name:"Kamino",   d:19720,  c:["#c9d8e6","#6f8fb0","#2e4666","#9ab0c8"]},
  {name:"Bespin",   d:118000, c:["#ffe3b8","#f0a47a","#b6587a","#f7c9a0"]}
]; const DEATHSTAR = {name:"Todesstern II", d:900, c:["#e4e7ee","#9096a6","#434858","#6c7284"], station:true, finale:true}; const LADDER = (() => {
  let prev = 0; return [...PLANETS, DEATHSTAR].map((p,i,arr) => {
    const circ = Math.PI*p.d; const need = p.finale ? arr[i-1].d*Math.PI + circ : circ;
    const o = {...p, circ, need, prev, id:p.name.toLowerCase().replace(/[^a-z0-9]/g,"")}; prev = need; return o; }); })();
const planetBg = c => `radial-gradient(circle at 36% 32%,${c[0]} 0,${c[1]} 58%,${c[2]} 100%)`;
/* ---------- Abzeichen und Profilbilder: pro erreichtem Planeten eins von jedem, ausgerüstet erscheinen sie in der Community ---------- */
const byId = id => LADDER.find(a => a.id === id) || null;
/* Die Auswahl gehört zum Konto und gilt nur für Planeten, die gerade erreicht sind. Wird ein Training gelöscht oder auf privat gestellt,
   fällt ein nicht mehr erreichter Planet automatisch aus der Auswahl. */
const equip = {badge:null, avatar:null}; let equipKey = "cw_equip"; const saveEquip = () => lsSet(equipKey, {badge:equip.badge, avatar:equip.avatar}); function loadEquip(){
  equipKey = "cw_equip_" + (api.user() || ""); let st = lsGet(equipKey, null);
  if(!st){ st = lsGet("cw_equip", {}); try{ localStorage.removeItem("cw_equip"); }catch{} }   // alte, kontolose Auswahl übernehmen und prüfen lassen
  equip.badge = byId(st.badge)?.id ?? null; equip.avatar = byId(st.avatar)?.id ?? null; saveEquip(); }
function pruneEquip(totalKm){
  let changed = false; for(const k of ["badge","avatar"]){ const a = byId(equip[k]); if(equip[k] && (!a || totalKm < a.need)){ equip[k] = null; changed = true; } }
  if(changed){ saveEquip(); pushEquip(); }
}
let equipSynced = false;
/* Sichtbarer Sync-Status: Die Auswahl wird beim Ändern ans Backend gesendet. Klappt das nicht (z. B. Backend noch nicht aktualisiert),
   zeigt die App es an und versucht es beim nächsten Öffnen von Übersicht oder Community erneut. */
const eqSync = {state:"idle", msg:"", miss:[]}; let eqSeq = 0;
function paintEqStatus(){
  const s = eqSync, nothing = !equip.badge && !equip.avatar;
  const nm = k => { const a = byId(equip[k]); return `${k==="badge" ? "Abzeichen" : "Profilbild"} ${a ? a.name : ""}`.trim(); };
  let cls = "", txt = "", problem = false;
  if(DEMO){ cls = "muted small"; txt = "Demo-Modus: Die Auswahl gilt nur in diesem Browser."; }
  else if(s.state === "pending"){ cls = "muted small"; txt = "Auswahl wird gespeichert …"; }
  else if(s.state === "ok" && !nothing){ cls = "msg ok"; txt = "✓ Deine Auswahl ist für andere in der Community sichtbar."; }
  else if(s.state === "rejected"){ cls = "msg err"; problem = true; txt = `Vom Server nicht bestätigt: ${s.miss.map(nm).join(", ")}. Andere sehen das nicht. Es zählen nur öffentliche, plausible Trainings.`; }
  else if(s.state === "error"){ cls = "msg err"; problem = true;
    txt = /not found|nicht gefunden|unbekannt|404/i.test(s.msg) ? "Noch nicht gespeichert: Das Backend kennt diese Funktion noch nicht (Deployment fehlt). Es wird beim nächsten Öffnen erneut versucht."
                                                               : `Noch nicht gespeichert (${s.msg}). Es wird beim nächsten Öffnen erneut versucht.`; }
  document.querySelectorAll(".eqstat").forEach(el => { const show = txt && (!el.dataset.only || problem); el.className = "eqstat " + (show ? cls : ""); el.textContent = show ? txt : ""; });
}
function pushEquip(){                         // Auswahl ans Backend, damit andere sie in der Community sehen
  const mine = {badge:equip.badge, avatar:equip.avatar}, seq = ++eqSeq;
  eqSync.state = "pending"; paintEqStatus();
  return api.saveEquip(mine).then(r => {
    if(seq !== eqSeq) return;                 // eine neuere Auswahl ist schon unterwegs
    eqSync.miss = DEMO || !r ? [] : ["badge","avatar"].filter(k => mine[k] && r[k] !== mine[k]);
    eqSync.state = eqSync.miss.length ? "rejected" : "ok"; equipSynced = true; paintEqStatus();
  }).catch(e => {
    if(seq !== eqSeq) return;
    eqSync.state = "error"; eqSync.msg = e.message || "unbekannt"; equipSynced = false;
    console.warn("Abzeichen konnten nicht ans Backend gesendet werden:", eqSync.msg); paintEqStatus();
  });
}
const ensureEquip = () => { if(!equipSynced && eqSync.state !== "pending") pushEquip(); };
const syncEquip = list => { learnOwn(list); pruneEquip(galaxy(list, ymd(new Date())).total); };
const RUNNER = '<circle cx="14" cy="4.6" r="2.1" fill="#fff6dc" stroke="none"/><path d="M13 8.2 11 13M13 8.2l3 1.8 2-1M13 8.2 10 9.6 8 12.6M11 13l3 2.4-.8 4.6M11 13l-2.6 3.6L5 17.6"/>';
/* Figuren im Profilbild: Der Planet zeigt die Leistung (vom Server geprüft), die Figur davor zeigt die Disziplin des jeweiligen Trainings.
   Bei einem Post gilt die Sportart des Posts, beim eigenen Profilbild ohne Post die Hauptdisziplin der letzten 30 Tage. */
const FIGURES = {
  laufen: RUNNER,
  radfahren: `<circle cx="14.8" cy="4.6" r="2" fill="#fff6dc" stroke="none"/><circle cx="6.2" cy="17.4" r="3.4"/><circle cx="17.8" cy="17.4" r="3.4"/><path d="M6.2 17.4h4.6L9.6 10.6h6.2l2 6.8M10.8 17.4l5-6.8M8.6 9.8h2.6M15 9.4h2.4"/><path d="M10 10.2l4-2.8 3 2.4M10 10.2l3.8 3L11.2 17"/>`,
  schwimmen: `<circle cx="16.8" cy="9.6" r="1.9" fill="#fff6dc" stroke="none"/><path d="M3.4 11.8l10.2-1.4 4-4.6L21 7.2"/><path d="M2.6 16c1.6-1.5 3.2-1.5 4.8 0s3.2 1.5 4.8 0 3.2-1.5 4.8 0 3.2 1.5 4.6 0"/><path d="M2.6 19.8c1.6-1.5 3.2-1.5 4.8 0s3.2 1.5 4.8 0 3.2-1.5 4.8 0 3.2 1.5 4.6 0"/>`,
  wandern: `<circle cx="11.4" cy="4.6" r="2" fill="#fff6dc" stroke="none"/><path d="M11.4 8l.2 5.4L9 19.8M11.6 13.4l2.8 2.2-.2 4.2"/><path d="M11.4 8.8 15 11.4l1.6-2.6M16.6 8.8 18.4 20"/><path d="M9.4 8.8 8 12.4l2.6.4"/>`,
  gehen: `<circle cx="12" cy="4.6" r="2" fill="#fff6dc" stroke="none"/><path d="M12 8v5.6M12 13.6 10 19.8M12 13.6l2.4 6.2M12 9 9.8 12.6M12 9l2.2 3.6"/>`,
  krafttraining: `<circle cx="12" cy="9" r="2" fill="#fff6dc" stroke="none"/><path d="M2.8 4.6h18.4M4.6 2.4v4.4M19.4 2.4v4.4"/><path d="M12 11.4V16M12 11.6 8 4.8M12 11.6l4-6.8M12 16l-2.6 4.6M12 16l2.6 4.6"/>`,
  yoga: `<circle cx="12" cy="5.6" r="2" fill="#fff6dc" stroke="none"/><path d="M12 8.4v5.2M12 9.4l-3.6 5M12 9.4l3.6 5"/><path d="M5.4 18.4c1.8-2.4 3.8-3.6 6.6-3.6s4.8 1.2 6.6 3.6c-2 1.6-4.2 2.2-6.6 2.2s-4.6-.6-6.6-2.2z"/>`,
  sonstiges: `<path d="M12 3.6l1.8 6.6 6.6 1.8-6.6 1.8L12 20.4l-1.8-6.6L3.6 12l6.6-1.8z"/>`
};
const figureOf = sport => FIGURES[sport] || RUNNER;
let mainSport = "laufen", ownIds = null;     // Hauptdisziplin und IDs der eigenen Trainings
function learnOwn(list){
  ownIds = new Set(list.map(w => w.workoutId));
  const from = new Date(); from.setDate(from.getDate() - 29); const since = ymd(from);
  const top = items => { const sum = {}; items.forEach(w => { sum[w.sport] = (sum[w.sport] || 0) + kmEq(w); }); return Object.keys(SPORTS).filter(k => sum[k] > 0).sort((a,b) => sum[b] - sum[a])[0]; };
  mainSport = top(list.filter(w => w.date >= since)) || top(list) || "laufen";
}
function avatarHtml(id, size=36, sport=""){   // einfache Figur vor der Landschaft des Planeten; ohne Auswahl ein neutrales Standardbild
  const a = byId(id), fig = figureOf(sport), who = sport && SPORTS[sport] ? `, ${SPORTS[sport]}` : "";
  if(!a) return `<span class="avatar" style="--s:${size}px;background:linear-gradient(180deg,var(--sky),var(--ring))" role="img" aria-label="Standard-Profilbild${esc(who)}"><svg viewBox="0 0 24 24" aria-hidden="true">${fig}</svg></span>`;
  return `<span class="avatar" style="--s:${size}px;background:linear-gradient(180deg,#0b1535,${a.c[2]})" role="img" aria-label="Profilbild ${esc(a.name)}${esc(who)}" title="${esc(a.name)}${esc(who)}"><i class="apl" style="background:${planetBg(a.c)}"></i><svg viewBox="0 0 24 24" aria-hidden="true">${fig}</svg></span>`;
}
function badgeHtml(id){
  const a = byId(id); if(!a) return "";
  return `<span class="pbadge" style="background:${planetBg(a.c)}" role="img" aria-label="Abzeichen ${esc(a.name)}" title="${a.finale?"Finale erreicht":"Umrundet"}: ${esc(a.name)}"></span>`;
}
const nameTag = (name, badge, avatar, bold=false, sport="") => `<span class="author">${avatarHtml(avatar,28,sport)}${badgeHtml(badge)}<span${bold?' style="font-weight:700"':""}>${esc(name)}</span></span>`;
function authorOf(w){                       // Autor eines Community-Posts: Daten vom Backend, bei eigenen Posts die eigene Auswahl
  // Eigene Posts erkennt man an der Trainings-ID. Der Anzeigename allein genügt nicht, denn ein anderer Nutzer kann denselben Namen haben.
  const mine = ownIds ? ownIds.has(w.workoutId) : !!w.displayName && w.displayName === (myNick || (api.user()||"").split("@")[0]);
  if(mine) return {badge:equip.badge, avatar:equip.avatar};
  return {badge:w.badge, avatar:w.avatar}; }
const realKm = (galaxyKm, mult) => { const r = galaxyKm/mult; return num(r, r<10 ? 1 : 0); };   // Galaxie-km in echte km beim aktuellen Multiplikator
function achievements(totalKm, mult){
  const done = LADDER.filter(a => totalKm >= a.need), cur = LADDER.find(a => totalKm < a.need) || null;
  const eqBtn = (kind, a, label) => `<button type="button" class="eq" data-eq="${kind}:${a.id}" aria-pressed="${equip[kind]===a.id}">${label}</button>`; const cards = LADDER.map(a => {
    const got = totalKm >= a.need, isCur = a === cur; const pr = isCur ? Math.min(1, Math.max(0,(totalKm-a.prev)/(a.need-a.prev))) : 0;
    return `<li class="ach ${got?"got":isCur?"cur":"lock"}">
      ${got ? avatarHtml(a.id,48,mainSport) : `<span class="pl" style="background:${planetBg(a.c)}" aria-hidden="true"></span>`}
      <b>${esc(a.name)}</b>
      <span class="muted small">${a.finale?"Finale: ":""}${num(a.need,0)} km</span>
      ${got ? `<span class="state ok">Erreicht ✓</span><span class="eqs">${eqBtn("badge",a,"Abzeichen")}${eqBtn("avatar",a,"Profilbild")}</span>`
        : isCur ? `<span class="meter" role="img" aria-label="${num(pr*100,1)} % der Etappe"><i style="width:${Math.max(pr*100,1.5).toFixed(1)}%"></i></span><span class="small">noch ${num(a.need-totalKm,0)} km (${realKm(a.need-totalKm,mult)} echte km)</span>`
        : `<span class="state">Gesperrt</span><span class="small muted">noch ${num(a.need-totalKm,0)} km (${realKm(a.need-totalKm,mult)} echte km)</span>`}
    </li>`; }).join("");
  return `<div class="ach-head"><h3>Erfolge</h3><span class="muted">${done.length} von ${LADDER.length}</span></div>
    <p class="muted small" style="margin:0 0 12px">Gezählt werden Galaxie-km: deine öffentlichen Trainings mal Multiplikator. Ein Ziel ist erreicht, sobald sie den Umfang des Planeten (beim Todesstern den Äquator) erreichen. Die echten km in Klammern gelten beim aktuellen Multiplikator (×${num(mult,0)}) und ändern sich mit ihm. Dann schaltest du sein Abzeichen und Profilbild frei: Rüste sie aus, und sie erscheinen in der Community neben deinem Namen. Am Anfang wartet der Todesstern I, am Schluss der Todesstern II.</p>
    <p class="eqstat" role="status" aria-live="polite"></p>
    <ul class="achs">${cards}</ul>`; }
