"use strict";

// Plausibilitäts-Konfiguration pro Sportart (muss mit Backend SPORT_VALIDATION_CONFIG identisch sein)
const SPORT_VALIDATION_CONFIG = {
  "laufen":        {min_speed: 3,   max_speed: 24,  max_distance: 250, allow_distance: true},
  "radfahren":     {min_speed: 5,   max_speed: 60,  max_distance: 500, allow_distance: true},
  "schwimmen":     {min_speed: 0.5, max_speed: 6,   max_distance: 30,  allow_distance: true},
  "wandern":       {min_speed: 1,   max_speed: 9,   max_distance: 80,  allow_distance: true},
  "gehen":         {min_speed: 1,   max_speed: 9,   max_distance: 80,  allow_distance: true},
  "krafttraining": {min_speed: null,max_speed: null,max_distance: 0,   allow_distance: false},
  "yoga":          {min_speed: null,max_speed: null,max_distance: 0,   allow_distance: false},
  "sonstiges":     {min_speed: null,max_speed: null,max_distance: null,allow_distance: true},
};

function validate_plausibility(sport, duration_min, distance_km) {
  const cfg = SPORT_VALIDATION_CONFIG[sport];
  if (!cfg) return `Unbekannte Sportart für Plausibilitätsprüfung: ${sport}`;

  // Helper: capitalize first letter of sport name
  const sportLabel = sport.charAt(0).toUpperCase() + sport.slice(1);
  // Helper: format speed without trailing .0
  const fmtSpeed = (v) => Number.isInteger(v) ? String(v) : v.toFixed(1);

  // Dauer validieren
  if (duration_min === null || duration_min === undefined || isNaN(duration_min)) {
    return "Dauer muss eine gültige Zahl sein";
  }
  if (duration_min < 1 || duration_min > 1440) {
    return "Dauer muss zwischen 1 und 1440 Minuten liegen";
  }

  // Distanz validieren
  if (distance_km !== null && distance_km !== undefined && isNaN(distance_km)) {
    return "Distanz muss eine gültige Zahl sein";
  }
  if (distance_km !== null && distance_km !== undefined && distance_km < 0) {
    return "Distanz darf nicht negativ sein";
  }

  // Distanz-Regeln pro Sportart
  if (!cfg.allow_distance) {
    if (distance_km !== null && distance_km !== undefined && distance_km > 0) {
      return `Bei ${sportLabel} ist keine Distanz erlaubt. Bitte Distanz leer lassen oder auf 0 setzen.`;
    }
  } else {
    // Max-Distanz prüfen
    if (cfg.max_distance !== null && distance_km !== null && distance_km !== undefined && distance_km > cfg.max_distance) {
      return `Distanz zu hoch: ${fmtSpeed(distance_km)} km (Maximum für ${sportLabel}: ${cfg.max_distance} km)`;
    }
  }

  // Geschwindigkeit prüfen (nur wenn Distanz > 0 und Speed-Grenzen definiert)
  if (distance_km !== null && distance_km !== undefined && distance_km > 0 && duration_min > 0) {
    const speed_kmh = distance_km / (duration_min / 60);

    if (cfg.min_speed !== null && speed_kmh < cfg.min_speed) {
      return `Geschwindigkeit zu niedrig: ${fmtSpeed(speed_kmh)} km/h (Minimum für ${sportLabel}: ${cfg.min_speed} km/h). Bitte Dauer und Distanz prüfen.`;
    }

    if (cfg.max_speed !== null && speed_kmh > cfg.max_speed) {
      return `${fmtSpeed(speed_kmh)} km/h sind beim ${sportLabel} nicht realistisch. Bitte Dauer und Distanz prüfen.`;
    }
  }

  return null; // Kein Fehler
}

async function renderForm(){
  const e = editing, today = ymd(new Date()); const v = e || {sport:"laufen",date:today,durationMin:"",distanceKm:"",weightKg:lsGet("cw_weight",70),note:"",visibility:"private"};
  // Profil laden um Nickname-Prüfung für öffentliche Trainings zu machen
  let hasNick = false;
  try { const prof = await api.profile(); hasNick = !!prof?.nickname; } catch {}
  const publicDisabled = !hasNick;
  const publicHelp = publicDisabled
    ? "Nickname im Profil setzen, um öffentlich zu teilen."
    : "Erscheint in der Community unter deinem Nickname. Nur öffentliche Trainings zählen für Planeten, Multiplikator und Erfolge.";

  app.innerHTML = `
  <div class="panel" style="max-width:640px">
    <h2>${e?"Training bearbeiten":"Training erfassen"}</h2><br>
    <form id="wf">
      <div class="row">
        <label>Sportart<select name="sport">${Object.entries(SPORTS).map(([k,n])=>`<option value="${k}" ${v.sport===k?"selected":""}>${n}</option>`).join("")}</select></label>
        <label>Datum<input type="date" name="date" max="${today}" value="${esc(v.date)}" required></label>
      </div>
      <div class="row">
        <label>Dauer (Minuten)<input type="number" name="durationMin" min="1" max="1440" step="any" value="${esc(v.durationMin)}" required></label>
        <label id="distLbl" ${NO_DIST.has(v.sport)?"hidden":""}>Distanz (km, optional)<input type="number" name="distanceKm" min="0" max="1000" step="any" value="${esc(v.distanceKm)}"></label>
        <label>Körpergewicht (kg)<input type="number" name="weightKg" min="30" max="300" step="any" value="${esc(v.weightKg)}"></label>
      </div>
      <label>Notiz (optional)<textarea name="note" maxlength="280">${esc(v.note)}</textarea></label>
      <fieldset class="choice">
        <legend>Wer sieht dieses Training?</legend>
        <label><input type="radio" name="visibility" value="private" ${v.visibility!=="public"?"checked":""}><span><b>Privat</b><br><span class="muted" style="font-weight:400">Nur du siehst es. Zählt nicht für Planeten und Multiplikator.</span></span></label>
        <label><input type="radio" name="visibility" value="public" ${v.visibility==="public"?"checked":""} ${publicDisabled?"disabled":""}><span><b>Öffentlich</b><br><span class="muted" style="font-weight:400">${esc(publicHelp)}</span></span></label>
      </fieldset>
      <div id="pv" aria-live="polite"></div>
      <div id="formMsg"></div>
      <div class="actions"><button class="btn">${e?"Änderungen speichern":"Training speichern"}</button>${e?'<button type="button" class="btn ghost" id="cancel">Abbrechen</button>':""}</div>
    </form>
  </div>`; const f = $("#wf");
  const read = () => { const d = new FormData(f); return {sport:d.get("sport"),date:d.get("date"),durationMin:parseFloat(d.get("durationMin")),distanceKm:NO_DIST.has(d.get("sport")) ? 0 : (parseFloat(d.get("distanceKm"))||0),weightKg:parseFloat(d.get("weightKg"))||70,note:d.get("note").trim(),visibility:d.get("visibility")}; };
  const preview = () => { const w = read();
    // Plausibilitäts-Prüfung für Live-Feedback
    const plausErr = validate_plausibility(w.sport, w.durationMin, w.distanceKm);
    if (plausErr) {
      // Nur Fehlermeldung anzeigen (kein gelbes Preview-Feld)
      $("#pv").innerHTML = `<div class="msg err" role="alert">${esc(plausErr)}</div>`;
    } else {
      // Nur gelbes Preview-Feld anzeigen (Hinweis oder Details)
      const hint = w.durationMin>0 ? (()=>{ const x=derive(w); return `Berechnet: ${x.kcal} kcal`+(x.paceMinKm?`, Tempo ${fmtPace(x.paceMinKm)}, ${num(x.speedKmh)} km/h`:"")+(NO_DIST.has(w.sport)?`. Für die Planeten zählt die Zeit wie Gehen mit ${EQ_KMH} km/h (≈ ${num(kmEq(w),1)} km, nur bei öffentlichen Trainings).`:""); })() : "Gib die Dauer ein, dann berechnen wir Kalorien und Tempo.";
      $("#pv").innerHTML = `<div class="preview">${esc(hint)}</div>`;
    }
  };
  const syncDist = () => { const off = NO_DIST.has(f.elements.sport.value); $("#distLbl").hidden = off; if(off) f.elements.distanceKm.value = ""; };
  f.elements.sport.addEventListener("change", syncDist); syncDist(); f.addEventListener("input", preview); preview();
  $("#cancel")?.addEventListener("click", () => { editing=null; setView("mine"); }); f.onsubmit = async ev => {
    ev.preventDefault(); const w = read();
    // Client-seitige Plausibilitätsprüfung vor Submit
    const plausErr = validate_plausibility(w.sport, w.durationMin, w.distanceKm);
    if (plausErr) {
      $("#formMsg").innerHTML = `<div class="msg err" role="alert">${esc(plausErr)}</div>`;
      return;
    }
    try{
      lsSet("cw_weight", w.weightKg); if(e) await api.update(e.workoutId, w); else await api.create(w); editing = null; setView("mine");
    }catch(err){ $("#formMsg").innerHTML = `<div class="msg err" role="alert">${esc(err.message)}</div>`; }
  }; }
