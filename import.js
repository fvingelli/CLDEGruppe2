"use strict";
/* ---------- Rückkehr von Strava (OAuth): Code aus der Adresse merken und die Adresse säubern ---------- */
(function(){ try{
  const q = new URLSearchParams(location.search);
  if(q.get("state")==="cw-strava"){
    if(q.get("code") && !q.get("error")) sessionStorage.setItem("cw_strava_cb", JSON.stringify({code:q.get("code"), scope:q.get("scope")||""}));
    history.replaceState(null, "", location.pathname + location.hash);
  } }catch(_){} })();
/* ---------- Import: GPX/TCX/FIT Dateien & Strava ---------- */
function parseGPX(xmlText){
  const parser = new DOMParser(); const xml = parser.parseFromString(xmlText, "text/xml"); const err = xml.querySelector("parsererror");
  if(err) throw new Error("Ungültiges GPX: "+err.textContent.trim().slice(0,200)); const trkpts = xml.querySelectorAll("trkpt, rtept, wpt");
  if(!trkpts.length) throw new Error("Keine Trackpunkte im GPX gefunden"); let coords = [], times = [], elev = []; for(const pt of trkpts){
    const lat = parseFloat(pt.getAttribute("lat")), lon = parseFloat(pt.getAttribute("lon")); if(isNaN(lat)||isNaN(lon)) continue; coords.push([lon,lat]);
    const t = pt.querySelector("time"); if(t) times.push(new Date(t.textContent)); const e = pt.querySelector("ele"); if(e) elev.push(parseFloat(e.textContent)); }
  if(!coords.length) throw new Error("Keine gültigen Koordinaten im GPX"); let dist = 0;
  for(let i=1;i<coords.length;i++) dist += haversine(coords[i-1][1],coords[i-1][0],coords[i][1],coords[i][0]); let duration = 0;
  if(times.length>=2){ duration = (times[times.length-1]-times[0])/60000; }
  else if(times.length===1){ duration = 0; } // single point
  const gain = elev.length? elev.reduce((a,b,i)=>i? a+Math.max(0,b-elev[i-1]):a,0) : 0; const sport = detectSport(dist/1000, duration, gain, coords);
  return {distanceKm: dist/1000, durationMin: duration || Math.round(dist/1000/10*60), elevationGain: Math.round(gain), sport, startTime: times[0]?.toISOString(), coords}; }
function parseTCX(xmlText){
  const parser = new DOMParser(); const xml = parser.parseFromString(xmlText, "text/xml"); const err = xml.querySelector("parsererror");
  if(err) throw new Error("Ungültiges TCX: "+err.textContent.trim().slice(0,200));
  const ns = {"ns":"http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"};
  const trkpts = xml.querySelectorAll("Trackpoint"); if(!trkpts.length) throw new Error("Keine Trackpunkte im TCX gefunden"); let coords = [], times = [], elev = [], hr = [];
  for(const tp of trkpts){
    const pos = tp.querySelector("Position"); if(pos){
      const lat = parseFloat(pos.querySelector("LatitudeDegrees")?.textContent); const lon = parseFloat(pos.querySelector("LongitudeDegrees")?.textContent);
      if(!isNaN(lat)&&!isNaN(lon)) coords.push([lon,lat]); }
    const t = tp.querySelector("Time"); if(t) times.push(new Date(t.textContent)); const e = tp.querySelector("AltitudeMeters"); if(e) elev.push(parseFloat(e.textContent));
    const h = tp.querySelector("HeartRateBpm > Value"); if(h) hr.push(parseInt(h.textContent)); }
  if(!coords.length) throw new Error("Keine gültigen Koordinaten im TCX"); let dist = 0;
  for(let i=1;i<coords.length;i++) dist += haversine(coords[i-1][1],coords[i-1][0],coords[i][1],coords[i][0]); let duration = 0;
  if(times.length>=2){ duration = (times[times.length-1]-times[0])/60000; }
  const gain = elev.length? elev.reduce((a,b,i)=>i? a+Math.max(0,b-elev[i-1]):a,0) : 0; const sport = detectSport(dist/1000, duration, gain, coords);
  return {distanceKm: dist/1000, durationMin: duration || Math.round(dist/1000/10*60), elevationGain: Math.round(gain), avgHR: hr.length? Math.round(hr.reduce((a,b)=>a+b,0)/hr.length) : null, sport, startTime: times[0]?.toISOString(), coords};
}
/* FIT-BEGIN */
/* ---------- Garmin-Dateien lesen: FIT (auch in einer ZIP) direkt im Browser, ohne Bibliothek und ohne Anmeldung bei Garmin ----------
   Gelesen wird nur die Zusammenfassung der Aktivität (Session). Garmin Connect liefert bei "Original exportieren" eine ZIP mit der FIT-Datei. */
const FIT_EPOCH = 631065600;      // FIT zählt Sekunden seit 31.12.1989 (UTC), Unix seit 1970
const FIT_BASE = {                // Basistyp (Nummer) -> [Art, Bytes, Wert für "ungültig"]
  0:["u",1,0xFF], 1:["i",1,0x7F], 2:["u",1,0xFF], 3:["i",2,0x7FFF], 4:["u",2,0xFFFF], 5:["i",4,0x7FFFFFFF], 6:["u",4,0xFFFFFFFF],
  10:["u",1,0], 11:["u",2,0], 12:["u",4,0], 13:["u",1,0xFF] };
function fitRead(dv, off, size, type, little){
  const t = FIT_BASE[type & 0x1F]; if(!t || size < t[1]) return null;       // Texte, Kommazahlen und 64-Bit-Werte brauchen wir nicht
  const [kind, n, bad] = t; let v;
  if(kind === "u") v = n === 1 ? dv.getUint8(off) : n === 2 ? dv.getUint16(off, little) : dv.getUint32(off, little);
  else v = n === 1 ? dv.getInt8(off) : n === 2 ? dv.getInt16(off, little) : dv.getInt32(off, little);
  return v === bad ? null : v;
}
function fitSport(sport, sub){
  if([19,43,44,62].includes(sub)) return "yoga";            // Flexibilität, Yoga, Pilates, Atmung
  if(sub === 20) return "krafttraining";
  switch(sport){ case 1: return "laufen"; case 2: case 21: return "radfahren"; case 5: return "schwimmen"; case 11: return "gehen";
                 case 16: case 17: case 35: return "wandern"; default: return "sonstiges"; }
}
function parseFIT(buffer){
  const dv = new DataView(buffer), len = dv.byteLength, sessions = [], fileId = {}; let pos = 0, valid = false;
  while(pos + 12 <= len){                                    // verkettete FIT-Dateien: mehrere Blöcke hintereinander
    const hs = dv.getUint8(pos);
    if(hs < 12 || pos + hs > len || dv.getUint32(pos + 8) !== 0x2E464954) break;       // ".FIT"
    valid = true; let p = pos + hs; const end = Math.min(len, p + dv.getUint32(pos + 4, true)); const defs = {};
    while(p < end){
      const h = dv.getUint8(p++);
      if(!(h & 0x80) && (h & 0x40)){                         // Definition einer Nachricht
        const dev = !!(h & 0x20); if(p + 5 > end) break; p++;
        const little = dv.getUint8(p++) === 0, num = dv.getUint16(p, little); p += 2; const n = dv.getUint8(p++), fields = [];
        if(p + n*3 > end) break;
        for(let i = 0; i < n; i++){ fields.push({id:dv.getUint8(p), size:dv.getUint8(p+1), type:dv.getUint8(p+2)}); p += 3; }
        let devSize = 0; if(dev){ const dn = dv.getUint8(p++); for(let i = 0; i < dn; i++){ devSize += dv.getUint8(p+1); p += 3; } }
        defs[h & 0x0F] = {num, little, fields, size: fields.reduce((a,f) => a + f.size, 0) + devSize};
      } else {                                               // Datensatz (normal oder mit komprimiertem Zeitstempel)
        const d = defs[(h & 0x80) ? ((h >> 5) & 3) : (h & 0x0F)]; if(!d || p + d.size > end) break;
        if(d.num === 18 || d.num === 0){                     // 18 = Session, 0 = Dateikennung
          const rec = {}; let o = p; for(const f of d.fields){ rec[f.id] = fitRead(dv, o, f.size, f.type, d.little); o += f.size; }
          if(d.num === 18) sessions.push(rec); else Object.assign(fileId, {manufacturer: rec[1]});
        }
        p += d.size;
      }
    }
    pos = end + 2;                                           // + Prüfsumme
  }
  if(!valid) throw new Error("Das ist keine gültige FIT-Datei.");
  if(!sessions.length) throw new Error("In dieser FIT-Datei fehlt die Zusammenfassung der Aktivität. Bitte exportiere sie in Garmin Connect als GPX oder TCX.");
  const secs = r => (r[8] ?? r[7] ?? 0), s = sessions.reduce((a,b) => secs(b) > secs(a) ? b : a);   // bei mehreren Abschnitten (z. B. Triathlon) der längste
  if(!(secs(s) > 0)) throw new Error("Die FIT-Datei enthält keine Dauer.");
  const sport = fitSport(s[5], s[6]), base = fileId.manufacturer === 1 ? "Garmin " + SPORTS[sport] : SPORTS[sport] + " (FIT)";
  return { sport, distanceKm: s[9] != null ? s[9] / 100000 : 0, durationMin: secs(s) / 60000, elevationGain: s[22] || 0,
           startTime: s[2] != null ? new Date((s[2] + FIT_EPOCH) * 1000).toISOString() : null,
           name: sessions.length > 1 ? `${base}, längster von ${sessions.length} Abschnitten` : base };
}
async function unzipFit(buffer){                             // erste .fit-Datei aus einer ZIP holen (Garmin Connect: "Original exportieren")
  const dv = new DataView(buffer); let e = dv.byteLength - 22;
  while(e >= 0 && dv.getUint32(e, true) !== 0x06054b50) e--;
  if(e < 0) throw new Error("Das ist keine gültige ZIP-Datei.");
  let p = dv.getUint32(e + 16, true);
  for(let i = 0, n = dv.getUint16(e + 10, true); i < n && dv.getUint32(p, true) === 0x02014b50; i++){
    const method = dv.getUint16(p + 10, true), csize = dv.getUint32(p + 20, true), nl = dv.getUint16(p + 28, true), xl = dv.getUint16(p + 30, true), cl = dv.getUint16(p + 32, true), lo = dv.getUint32(p + 42, true);
    const name = new TextDecoder().decode(new Uint8Array(buffer, p + 46, nl)); p += 46 + nl + xl + cl;
    if(!/\.fit$/i.test(name)) continue;
    const start = lo + 30 + dv.getUint16(lo + 26, true) + dv.getUint16(lo + 28, true), raw = new Uint8Array(buffer, start, csize);
    if(method === 0) return raw.slice().buffer;
    if(method === 8){
      if(typeof DecompressionStream === "undefined") throw new Error("Dieser Browser kann ZIP-Dateien nicht entpacken. Bitte entpacke die FIT-Datei und lade sie direkt hoch.");
      return await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate-raw"))).arrayBuffer();
    }
    throw new Error("Diese ZIP-Komprimierung wird nicht unterstützt.");
  }
  throw new Error("In der ZIP-Datei wurde keine FIT-Datei gefunden.");
}
/* FIT-END */
function haversine(lat1,lon1,lat2,lon2){
  const R=6371000, toRad=d=>d*Math.PI/180; const dLat=toRad(lat2-lat1), dLon=toRad(lon2-lon1); const a=Math.sin(dLat/2)**2+Math.cos(toRad(lat1))*Math.cos(toRad(lat2))*Math.sin(dLon/2)**2;
  return 2*R*Math.asin(Math.sqrt(a)); }
function detectSport(distKm, durMin, gain, coords){
  if(!durMin || durMin<1) return "laufen"; const pace = durMin/distKm; const speed = distKm/(durMin/60);
  // Heuristik: Schwimmen sehr langsam, Radfahren schnell, Laufen dazwischen
  if(speed>25) return "radfahren";
  if(speed>12) return "laufen"; // schnelles Laufen / Tempo
  if(speed>6) return "laufen"; if(speed>3) return "wandern"; return "gehen"; }
async function fetchStravaActivity(urlOrId){
  // Erwarte Strava Aktivitäts-URL (https://www.strava.com/activities/1234567890) oder nur die ID
  let id = urlOrId.trim(); const m = id.match(/strava\.com\/activities\/(\d+)/i); if(m) id = m[1]; if(!/^\d+$/.test(id)) throw new Error("Keine gültige Strava-Aktivitäts-ID oder URL");
  // Demo-Modus (keine API-URL): erfundene Beispieldaten. Cloud-Modus: echte Aktivität über Strava (OAuth im Backend).
  if(DEMO){
    // Simuliere realistische Daten basierend auf der ID (deterministisch)
    const seed = parseInt(id.slice(-6)); const sports = ["laufen","radfahren","schwimmen","wandern"]; const sport = sports[seed % sports.length];
    const dist = [5,10,21.1,42.2,50,100,200][seed % 7]; const pace = sport==="radfahren" ? 25+seed%15 : sport==="schwimmen" ? 2+seed%2 : 4+seed%6; const dur = Math.round(dist/pace*60);
    return {
      sport, distanceKm: dist, durationMin: dur,
      elevationGain: Math.round(dist*10+seed%500),
      startTime: new Date(Date.now()-seed*86400000).toISOString(),
      name: `Strava Aktivität #${id}`
    }; }
  return await api.stravaActivity(id); }
async function renderImport(){
  busy();
  app.innerHTML = `
  <div class="panel" style="max-width:720px">
    <h2>Training importieren</h2>
    <p class="muted">Lade eine GPX-, TCX- oder FIT-Datei hoch, oder gib eine Strava-Aktivitäts-URL/ID ein. Die Daten werden ausgelesen und du kannst sie vor dem Speichern prüfen.</p>

    <div class="tabs" role="group" aria-label="Import-Quelle" style="margin-bottom:16px">
      <button type="button" data-src="file" aria-pressed="true" class="tab-btn">Datei hochladen</button>
      <button type="button" data-src="strava" aria-pressed="false" class="tab-btn">Strava</button>
      <button type="button" data-src="garmin" aria-pressed="false" class="tab-btn">Garmin</button>
    </div>

    <div id="fileTab">
      <label>Garmin-Datei (FIT oder ZIP), GPX oder TCX
        <input type="file" id="importFile" accept=".fit,.zip,.gpx,.tcx" required>
        <span class="muted small">So kommen deine Garmin-Daten hierher: In Garmin Connect (Web) die Aktivität öffnen, dann Zahnrad → „Original exportieren“ (ZIP mit FIT-Datei) oder GPX/TCX wählen. Von der Uhr direkt geht es per USB: Ordner GARMIN/Activity. Alles wird in deinem Browser gelesen, es ist keine Anmeldung bei Garmin nötig.</span>
      </label>
    </div>

    <div id="stravaTab" hidden>
      <div id="stravaStatus" class="msg info" hidden></div>
      <div id="stravaConnectBox" hidden style="margin:8px 0; max-width:460px;">
        <h4>Mit Strava verbinden</h4>
        <p class="muted small">Du meldest dich direkt bei Strava an. Cloudwalker erhält dein Strava-Passwort nie, nur lesenden Zugriff auf deine Aktivitäten. Die Verbindung kannst du jederzeit trennen.</p>
        <button class="btn" id="stravaConnectBtn" type="button">Mit Strava verbinden</button>
      </div>
      <div id="stravaFetchBox" hidden>
        <label>Strava Aktivitäts-URL oder ID
          <input type="url" id="stravaInput" placeholder="https://www.strava.com/activities/1234567890 oder nur 1234567890">
          <span class="muted small" id="stravaHint">Es können nur Aktivitäten des verbundenen Strava-Kontos geladen werden.</span>
        </label>
        <div class="actions" style="margin-top:8px"><button class="btn" id="stravaFetch">Daten laden</button> <button class="btn ghost" id="stravaDisconnect" type="button">Verbindung trennen</button></div>
      </div>
    </div>

    <div id="garminTab" hidden>
      <div id="garminStatus" class="msg info" hidden>Prüfe Garmin-Verbindung...</div>
      <form id="garminConnectForm" hidden autocomplete="off" style="margin:8px 0; max-width:420px;">
        <h4>Mit Garmin Connect verbinden</h4>
        <label>E-Mail von Garmin Connect
          <input type="email" id="garminEmail" required autocomplete="username"></label>
        <label>Passwort von Garmin Connect
          <input type="password" id="garminPassword" required autocomplete="current-password"></label>
        <p class="muted small">Dein Garmin-Passwort wird nur für die Anmeldung verwendet und nicht gespeichert. Gespeichert werden nur Anmelde-Tokens, getrennt pro Person. Konten mit Zwei-Faktor-Code werden nicht unterstützt: Nutze dann den Dateiimport.</p>
        <button class="btn" id="garminConnectBtn" type="submit">Verbinden</button>
      </form>
      <div id="garminActivities" hidden>
        <h4>Deine letzten 20 Aktivitäten</h4>
        <div class="muted small" style="margin-bottom:8px">
          <span class="legend-dot" style="background:#4CAF50"></span> Neu &nbsp;
          <span class="legend-dot" style="background:#FF9800"></span> Bereits importiert &nbsp;
          <span class="legend-dot" style="background:#f44336"></span> Strava-Duplikat
        </div>
        <div id="garminActivityList" style="max-height:300px; overflow-y:auto;"></div>
      </div>
      <div class="actions" style="margin-top:8px; display:flex; gap:8px; flex-wrap:wrap;">
        <button class="btn" id="garminRefresh">Aktivitäten neu laden</button>
        <button class="btn ghost" id="garminDisconnect">Verbindung trennen</button>
      </div>
    </div>

    <div id="importPreview" hidden>
      <h3>Vorschau</h3>
      <div class="preview" id="importData"></div>
      <form id="importForm">
        <input type="hidden" name="source" id="importSource">
        <div class="row">
          <label>Sportart<select name="sport"></select></label>
          <label>Datum<input type="date" name="date" max="${ymd(new Date())}" required></label>
        </div>
        <div class="row">
          <label>Dauer (Minuten)<input type="number" name="durationMin" min="1" max="1440" step="any" required></label>
          <label>Distanz (km)<input type="number" name="distanceKm" min="0" max="1000" step="any"></label>
        </div>
        <div class="row">
          <label>Körpergewicht (kg)<input type="number" name="weightKg" min="30" max="300" step="any" value="${lsGet("cw_weight",70)}"></label>
          <label id="elevLbl" hidden>Höhenmeter<input type="number" name="elevationGain" min="0" max="10000" step="any"></label>
        </div>
        <label>Notiz (optional)<textarea name="note" maxlength="280"></textarea></label>
        <fieldset class="choice">
          <legend>Sichtbarkeit</legend>
          <label><input type="radio" name="visibility" value="private" checked><span><b>Privat</b><br><span class="muted" style="font-weight:400">Nur du siehst es.</span></span></label>
          <label><input type="radio" name="visibility" value="public"><span><b>Öffentlich</b><br><span class="muted" style="font-weight:400">Erscheint in der Community.</span></span></label>
        </fieldset>
        <div id="importMsg"></div>
        <div class="actions">
          <button class="btn" type="submit">Training speichern</button>
          <button type="button" class="btn ghost" id="importCancel">Abbrechen</button>
        </div>
      </form>
    </div>
  </div>`;
  // Tab switching
  app.querySelectorAll(".tab-btn").forEach(b => b.onclick = () => {
    app.querySelectorAll(".tab-btn").forEach(x => x.setAttribute("aria-pressed", "false")); b.setAttribute("aria-pressed", "true");
    const src = b.dataset.src;
    $("#fileTab").hidden = src !== "file";
    $("#stravaTab").hidden = src !== "strava";
    $("#garminTab").hidden = src !== "garmin";
    $("#importPreview").hidden = true;
    if (src === "file") {
      // Auto-trigger file picker when clicking "Datei hochladen" tab
      setTimeout(() => $("#importFile").click(), 0);
    } else if (src === "garmin") {
      loadGarminStatus();
    } else if (src === "strava") {
      loadStravaStatus();
    }
  });
  // File upload
  $("#importFile").addEventListener("change", async e => {
    const file = e.target.files[0]; if(!file) return; const ext = file.name.split(".").pop().toLowerCase(); try{
      let data; if(ext==="gpx") data = parseGPX(await file.text()); else if(ext==="tcx") data = parseTCX(await file.text());
      else if(ext==="fit") data = parseFIT(await file.arrayBuffer()); else if(ext==="zip") data = parseFIT(await unzipFit(await file.arrayBuffer()));
      else throw new Error("Nicht unterstütztes Format: "+ext); showPreview(data, "file"); }catch(err){
      $("#importPreview").hidden = true; alert("Fehler beim Lesen: "+err.message); }
  });
  // Strava: Verbindung (OAuth) und Status
  let stravaClientId = null;
  async function loadStravaStatus() {
    const st = $("#stravaStatus"), box = $("#stravaConnectBox"), fetchBox = $("#stravaFetchBox");
    box.hidden = true; fetchBox.hidden = true; st.hidden = false; st.className = "msg info"; st.textContent = "Prüfe Strava-Verbindung...";
    if (DEMO) { st.hidden = true; fetchBox.hidden = false; $("#stravaHint").textContent = "Demo-Modus: Es werden Beispieldaten erzeugt. Für echte Strava-Daten braucht es die Cloud-Version."; $("#stravaDisconnect").hidden = true; return; }
    try {
      const cb = sessionStorage.getItem("cw_strava_cb");
      if (cb) {
        sessionStorage.removeItem("cw_strava_cb");
        const { code, scope } = JSON.parse(cb);
        st.textContent = "Verbinde mit Strava...";
        await api.stravaConnect(code, scope);
      }
      const res = await api.stravaStatus();
      stravaClientId = res.clientId;
      if (!res.configured) { st.className = "msg err"; st.textContent = "Strava ist in dieser Installation noch nicht eingerichtet (Client-ID und Secret fehlen im Backend)."; return; }
      if (res.connected) { st.className = "msg ok"; st.textContent = "✓ Mit Strava verbunden"; fetchBox.hidden = false; }
      else { st.className = "msg info"; st.textContent = "Noch nicht mit Strava verbunden."; box.hidden = false; }
    } catch (err) { st.className = "msg err"; st.textContent = "Strava: " + err.message; }
  }
  $("#stravaConnectBtn").onclick = () => {
    if (!stravaClientId) { alert("Strava ist noch nicht eingerichtet."); return; }
    const redirect = location.origin + location.pathname;
    location.href = "https://www.strava.com/oauth/authorize?client_id=" + encodeURIComponent(stravaClientId) + "&response_type=code&redirect_uri=" + encodeURIComponent(redirect) + "&approval_prompt=auto&scope=activity:read_all&state=cw-strava";
  };
  $("#stravaDisconnect").onclick = async () => {
    if (!confirm("Strava-Verbindung trennen?")) return;
    try { await api.stravaDisconnect(); } catch (err) { alert("Fehler: " + err.message); }
    loadStravaStatus();
  };
  // Rückkehr von Strava: Tab direkt öffnen
  if (sessionStorage.getItem("cw_strava_cb")) { const b = app.querySelector('.tab-btn[data-src="strava"]'); if (b) b.click(); }

  // Strava fetch
  $("#stravaFetch").addEventListener("click", async () => {
    const input = $("#stravaInput").value.trim(); if(!input){ alert("Bitte Strava URL oder ID eingeben"); return; }
    try{
      const data = await fetchStravaActivity(input); showPreview(data, "strava"); }catch(err){
      alert("Fehler: "+err.message); }
  });

  // Garmin functions
  async function loadGarminStatus() {
    const statusDiv = $("#garminStatus");
    const activitiesDiv = $("#garminActivities");
    statusDiv.hidden = false;
    statusDiv.className = "msg info";
    statusDiv.textContent = "Prüfe Garmin-Verbindung...";
    activitiesDiv.hidden = true;
    $("#garminConnectForm").hidden = true;

    try {
      const res = await api.garminStatus();
      if (res.connected) {
        statusDiv.className = "msg ok";
        statusDiv.textContent = "✓ Mit Garmin Connect verbunden";
        await loadGarminActivities();
      } else {
        statusDiv.className = "msg info";
        statusDiv.textContent = "Noch nicht mit Garmin Connect verbunden.";
        activitiesDiv.hidden = true;
        $("#garminConnectForm").hidden = false;
      }
    } catch (err) {
      statusDiv.className = "msg err";
      statusDiv.textContent = "✗ Fehler: " + err.message;
      activitiesDiv.hidden = true;
    }
  }

  async function loadGarminActivities() {
    const activitiesDiv = $("#garminActivities");
    const listDiv = $("#garminActivityList");
    activitiesDiv.hidden = false;
    listDiv.innerHTML = "<div class='msg info'>Lade Aktivitäten...</div>";

    try {
      const activities = await api.garminActivities();
      if (!activities.length) {
        listDiv.innerHTML = "<div class='msg info'>Keine Aktivitäten gefunden.</div>";
        return;
      }
      listDiv.innerHTML = activities.map(a => {
        let badgeClass = "legend-dot";
        let badgeColor = "#4CAF50"; // grün = neu
        let badgeTitle = "Neu";
        if (a.alreadyImported) { badgeColor = "#FF9800"; badgeTitle = "Bereits importiert"; }
        else if (a.stravaDuplicate) { badgeColor = "#f44336"; badgeTitle = "Strava-Duplikat"; }

        const dateStr = a.date ? fmtDate(a.date) : "–";
        const typeName = a.typeName || a.type || "Unbekannt";
        const dist = a.distanceKm ? a.distanceKm.toFixed(2) + " km" : "–";
        const dur = a.durationMin ? fmtDur(a.durationMin) : "–";

        return `
          <div class="garmin-activity" data-aid="${a.activityId}" style="padding:10px; border-bottom:1px solid var(--border); display:flex; align-items:center; gap:12px; cursor:pointer; ${a.alreadyImported ? 'opacity:0.6;' : ''} ${a.stravaDuplicate ? 'opacity:0.6;' : ''}">
            <span class="${badgeClass}" style="width:10px; height:10px; border-radius:50%; background:${badgeColor}; flex-shrink:0;" title="${badgeTitle}"></span>
            <div style="flex:1; min-width:0;">
              <div style="font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${typeName}</div>
              <div class="muted small" style="white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${dateStr} • ${dist} • ${dur}</div>
            </div>
            <span class="btn ghost" style="font-size:12px; padding:4px 8px;" ${a.alreadyImported || a.stravaDuplicate ? 'disabled' : ''}>${a.alreadyImported ? "Importiert" : a.stravaDuplicate ? "Duplikat" : "Importieren"}</span>
          </div>
        `;
      }).join("");

      // Click handler für Import
      listDiv.querySelectorAll(".garmin-activity").forEach(el => {
        el.onclick = async () => {
          const aid = el.dataset.aid;
          if (el.querySelector("span.btn").disabled) return;
          await importGarminActivity(aid);
        };
      });
    } catch (err) {
      listDiv.innerHTML = `<div class="msg err">Fehler beim Laden: ${err.message}</div>`;
    }
  }

  async function importGarminActivity(activityId) {
    try {
      const btn = $(`#garminActivityList [data-aid="${activityId}"] .btn`);
      if (btn) { btn.textContent = "Importiere..."; btn.disabled = true; }
      const data = await api.garminImport(activityId);
      showPreview(data, "garmin");   // die Vorschau erscheint unter dem Garmin-Tab; gespeichert wird erst mit "Training speichern"
      if (btn) { btn.textContent = "Importieren"; btn.disabled = false; }
    } catch (err) {
      alert("Import fehlgeschlagen: " + err.message);
      const btn = $(`#garminActivityList [data-aid="${activityId}"] .btn`);
      if (btn) { btn.textContent = "Importieren"; btn.disabled = false; }
    }
  }

  $("#garminConnectForm").addEventListener("submit", async e => {
    e.preventDefault();
    const statusDiv = $("#garminStatus"), btn = $("#garminConnectBtn"), pw = $("#garminPassword");
    btn.disabled = true; btn.textContent = "Verbinde...";
    statusDiv.hidden = false; statusDiv.className = "msg info"; statusDiv.textContent = "Melde bei Garmin Connect an...";
    try {
      await api.garminConnect($("#garminEmail").value.trim(), pw.value);
      pw.value = ""; $("#garminEmail").value = "";
      await loadGarminStatus();
    } catch (err) {
      pw.value = "";
      statusDiv.className = "msg err"; statusDiv.textContent = "✗ " + err.message;
    } finally {
      btn.disabled = false; btn.textContent = "Verbinden";
    }
  });

  $("#garminRefresh").addEventListener("click", () => {
    // Cache invalidieren (Backend macht das nach Import, aber hier für manuellen Refresh)
    loadGarminStatus();
  });

  $("#garminDisconnect").addEventListener("click", async () => {
    if (!confirm("Garmin-Verbindung wirklich trennen? Sie müssen sich danach neu verbinden.")) return;
    const statusDiv = $("#garminStatus");
    const activitiesDiv = $("#garminActivities");
    const btn = $("#garminDisconnect");
    btn.disabled = true;
    btn.textContent = "Trenne...";
    statusDiv.hidden = false;
    statusDiv.className = "msg info";
    statusDiv.textContent = "Trenne Garmin-Verbindung...";
    activitiesDiv.hidden = true;

    try {
      await api.garminDisconnect();
      statusDiv.className = "msg ok";
      btn.textContent = "Verbindung trennen";
      btn.disabled = false;
      await loadGarminStatus();
    } catch (err) {
      statusDiv.className = "msg err";
      statusDiv.textContent = "✗ Fehler beim Trennen: " + err.message;
      btn.textContent = "Verbindung trennen";
      btn.disabled = false;
    }
  });

  let pendingStravaId = null;   // Strava-ID der angezeigten Aktivität (Schutz vor Doppel-Import)
  let pendingGarminId = null;   // Garmin-ID der angezeigten Aktivität, wird mitgespeichert (Schutz vor Doppel-Import)
  function showPreview(data, source){
    pendingGarminId = source === "garmin" && data.garminActivityId ? String(data.garminActivityId) : null;
    pendingStravaId = source === "strava" && data.stravaActivityId ? String(data.stravaActivityId) : null;
    const today = ymd(new Date()); const startDate = data.startTime && !isNaN(new Date(data.startTime)) ? ymd(new Date(data.startTime)) : today;  ; /* lokales Datum statt UTC */ $("#importPreview").hidden = false; $("#importSource").value = source;
    $("#importForm [name=date]").value = startDate; $("#importForm [name=sport]").value = data.sport; $("#importForm [name=durationMin]").value = Math.round(data.durationMin);
    $("#importForm [name=distanceKm]").value = data.distanceKm ? data.distanceKm.toFixed(2) : ""; $("#importForm [name=elevationGain]").value = data.elevationGain || "";
    $("#elevLbl").hidden = !data.elevationGain; $("#importForm [name=note]").value = data.name ? `Importiert: ${data.name}` : "";
    // Sport select füllen
    const sel = $("#importForm [name=sport]"); sel.innerHTML = Object.entries(SPORTS).map(([k,n])=>`<option value="${k}" ${k===data.sport?"selected":""}>${n}</option>`).join("");
    // Vorschau-Text
    const kcal = Math.round(MET[data.sport]*($("#importForm [name=weightKg]").value||70)*(data.durationMin/60));
    $("#importData").textContent = `Erkannt: ${SPORTS[data.sport]} • ${fmtDur(data.durationMin)} • ${data.distanceKm?num(data.distanceKm,2)+" km":"–"} • ${data.elevationGain?data.elevationGain+" Hm":"–"} • ca. ${kcal} kcal`;
    window.scrollTo({top:$("#importPreview").offsetTop-80, behavior:"smooth"}); }
  // Form submit
  $("#importCancel").onclick = () => { $("#importPreview").hidden = true; $("#importFile").value=""; $("#stravaInput").value=""; }; $("#importForm").onsubmit = async ev => {
    ev.preventDefault(); const f = new FormData(ev.target); const w = {
      sport: f.get("sport"),
      date: f.get("date"),
      durationMin: parseFloat(f.get("durationMin")),
      distanceKm: parseFloat(f.get("distanceKm")) || 0,
      weightKg: parseFloat(f.get("weightKg")) || 70,
      note: f.get("note").trim(),
      visibility: f.get("visibility")
    }; if(pendingGarminId) w.garminActivityId = pendingGarminId; if(pendingStravaId) w.stravaActivityId = pendingStravaId; const rp = validate_plausibility(w.sport,w.durationMin,w.distanceKm); if(rp){ $("#importMsg").innerHTML = `<div class="msg err" role="alert">${esc(rp)}</div>`; return; } try{
      lsSet("cw_weight", w.weightKg); await api.create(w); pendingGarminId = null; pendingStravaId = null; $("#importPreview").hidden = true; $("#importFile").value = ""; $("#stravaInput").value = ""; setView("mine"); }catch(err){
      $("#importMsg").innerHTML = `<div class="msg err" role="alert">${esc(err.message)}</div>`; }
  }; }
