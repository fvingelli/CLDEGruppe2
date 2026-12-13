"use strict";
async function renderProfile(note=""){
  busy(); try{
    const p = await api.profile(); myNick = p.nickname || null; showWho(); try{ syncEquip(await api.list()); }catch{}
    const fallback = p.publicName || (p.email||"").split("@")[0];   // Name ohne Nickname: kommt vom Backend (anonyme ID), nicht aus der E-Mail
    app.innerHTML = `
    <div class="panel" style="max-width:560px">
      <h2>Profil</h2><br>
      <form id="pf">
        <label>E-Mail<input type="email" value="${esc(p.email)}" disabled></label>
        <label>Nickname<input name="nickname" value="${esc(p.nickname||"")}" minlength="3" maxlength="20" autocomplete="nickname" spellcheck="false" placeholder="z. B. Seeläufer"></label>
        <p class="muted small" style="margin:-6px 0 0">So erscheinst du in der Community, auch bei bereits geposteten Trainings. 3 bis 20 Zeichen: Buchstaben, Zahlen, _ . - Ohne Nickname erscheinst du mit einer anonymen Kennung, deine E-Mail bleibt privat. Abzeichen und Profilbild rüstest du in der Übersicht unter Erfolge aus.</p>
        <div class="preview" id="pfPv" aria-live="polite"></div>
        <div id="pfMsg">${note?`<div class="msg ok" role="status">${esc(note)}</div>`:""}</div>
        <div class="actions"><button class="btn">Speichern</button>${p.nickname?'<button type="button" class="btn ghost" id="pfClear">Nickname entfernen</button>':""}</div>
      </form>
    </div>
    <div class="panel" style="max-width:560px;margin-top:16px">
      <h2>Konto löschen</h2>
      <p class="muted small">Löscht dein Konto endgültig: alle Trainings, dein Profil, den Nickname und eine verbundene Garmin-Verbindung. Das lässt sich nicht rückgängig machen.</p>
      <form id="delForm" autocomplete="off">
        ${DEMO ? "" : '<label>Passwort zur Bestätigung<input type="password" name="pw" autocomplete="current-password" required></label>'}
        <div id="delMsg"></div>
        <div class="actions"><button class="btn danger" id="delBtn">Konto endgültig löschen</button></div>
      </form>
    </div>`; const f = $("#pf"), msg = (t,k="err") => { $("#pfMsg").innerHTML = t ? `<div class="msg ${k}" role="${k==="err"?"alert":"status"}">${esc(t)}</div>` : ""; };
    const preview = () => {
      const n = f.elements.nickname.value.trim(); $("#pfPv").innerHTML = !n ? `In der Community erscheinst du als ${nameTag(fallback, equip.badge, equip.avatar, true, mainSport)}.`
        : NICK_RE.test(n) ? `In der Community erscheinst du als ${nameTag(n, equip.badge, equip.avatar, true, mainSport)}.` : esc(NICK_HINT); }; f.addEventListener("input", preview); preview();
    f.onsubmit = async ev => {
      ev.preventDefault(); const n = f.elements.nickname.value.trim(); if(n && !NICK_RE.test(n)){ msg(NICK_HINT); return; }
      try{ await api.saveProfile({nickname:n}); renderProfile(n ? "Gespeichert." : "Nickname entfernt."); }
      catch(e){ msg(e.message); }
    }; $("#pfClear")?.addEventListener("click", async () => {
      if(!confirm("Nickname entfernen? In der Community erscheinst du dann wieder mit deiner anonymen Kennung.")) return;
      try{ await api.saveProfile({nickname:""}); renderProfile("Nickname entfernt."); }catch(e){ msg(e.message); }
    });
    $("#delForm").onsubmit = async ev => {
      ev.preventDefault(); const dm = t => { $("#delMsg").innerHTML = t ? `<div class="msg err" role="alert">${esc(t)}</div>` : ""; }; dm("");
      if(!confirm("Konto wirklich endgültig löschen? Alle deine Trainings und Daten gehen verloren.")) return;
      const b = $("#delBtn"); b.disabled = true;
      try{ await api.deleteAccount(DEMO ? undefined : ev.target.elements.pw.value);
        api.logout(); myNick = null; equip.badge = equip.avatar = null; ownIds = null; mainSport = "laufen"; renderAuth(); }
      catch(e){ dm(e.message); b.disabled = false; }
    };
  }catch(e){ fail(e); }
}
