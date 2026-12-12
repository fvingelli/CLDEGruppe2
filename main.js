"use strict";

/**
 * Haupt-Entry-Point der Anwendung.
 * Initialisiert den App-State, richtet Navigation, Event-Listener und Auth-Status ein.
 * Abhängigkeiten: api (Auth/Profil), Sky (Hintergrund), $ (DOM-Helper), DEMO (Feature-Flag).
 * Initialisierungsreihenfolge: 1) start() -> 2) Navigation/Drawer -> 3) Event-Listener -> 4) Auth-Check -> 5) View-Rendering.
 */
function start(){
  /**
   * Startet die Anwendung nach erfolgreicher Authentifizierung.
   * Lädt Equipment, setzt Sync-State zurück, zeigt Navigation an, lädt Profil asynchron.
   * @returns {void}
   */
  loadEquip(); equipSynced = false; eqSync.state = "idle"; eqSeq++; $("#nav").hidden = false; navToggle.hidden = false; myNick = null; showWho(); fitNav();
  api.profile().then(p => { myNick = p.nickname || null; showWho(); }).catch(()=>{}); setView(sessionStorage.getItem("cw_strava_cb") ? "import" : "dash"); }
$("#demoBanner").hidden = !DEMO; Sky.place();

/* ============================================================
   Navigation & Drawer: Responsive Header-Navigation mit Hamburger-Menü
   ============================================================ */
/* --- Navigation: passt sie in die Kopfzeile? Sonst kürzere Namen, sonst Hamburger-Menü --- */
const navToggle = $("#navToggle"); const navDrawer = $("#navDrawer"); const navBox = $("#nav"); const barEl = document.querySelector(".bar");
const ICON_BURGER = "M3 6h18M3 12h18M3 18h18", ICON_CLOSE = "M6 6l12 12M18 6 6 18";

/**
 * Öffnet oder schliesst das Navigations-Drawer-Menü.
 * Aktualisiert CSS-Klassen, ARIA-Attribute und das Hamburger/Close-Icon.
 * @param {boolean} open - true = öffnen, false = schliessen
 * @returns {void}
 */
function setDrawer(open){
  navDrawer.classList.toggle("open", open); document.body.classList.toggle("nav-open", open);
  navToggle.setAttribute("aria-expanded", open ? "true" : "false"); navToggle.setAttribute("aria-label", open ? "Navigation schließen" : "Navigation öffnen");
  const p = navToggle.querySelector("path"); if(p) p.setAttribute("d", open ? ICON_CLOSE : ICON_BURGER); }
/** Schliesst das Drawer-Menü (Wrapper für setDrawer(false)). */
const closeDrawer = () => setDrawer(false);
/** Toggelt das Drawer-Menü basierend auf aktuellem Zustand. */
const toggleDrawer = () => setDrawer(!navDrawer.classList.contains("open"));

/**
 * Passt die Navigations-Darstellung an die verfügbare Breite an.
 * Wechselt zwischen Modi "full" (alle Labels), "short" (verkürzt) und "drawer" (Hamburger).
 * Berücksichtigt 6px Puffer zum Logo/Dark-Mode-Button und 2px Gap zwischen Items.
 * @returns {void}
 */
function fitNav(){
  if(navBox.hidden) return;                                   // vor der Anmeldung gibt es keine Tabs
  const html = document.documentElement;
  const fits = () => {                                        // Platz für alle Einträge, ohne Logo oder Dunkelmodus-Knopf zu berühren?
    const kids = [...navDrawer.children].filter(e => e.offsetWidth > 0);
    const need = kids.reduce((n,e) => { const c = getComputedStyle(e); return n + e.offsetWidth + (parseFloat(c.marginLeft)||0) + (parseFloat(c.marginRight)||0); }, 0) + Math.max(0, kids.length - 1) * 2;
    return need <= navBox.clientWidth - 6 && barEl.scrollWidth <= barEl.clientWidth + 1; };
  for(const m of ["full","short","drawer"]){ html.dataset.nav = m; if(m === "drawer" || fits()) break; }
  if(html.dataset.nav !== "drawer") closeDrawer();
}
/* --- Responsive Navigation: Debounced Reflow bei Viewport-Änderung --- */
let fitRaf = 0; const fitSoon = () => { cancelAnimationFrame(fitRaf); fitRaf = requestAnimationFrame(fitNav); };
/** Reagiert auf Fenstergrössen-Änderung (Resize/Orientation) per rAF-Debounce. */
window.addEventListener("resize", fitSoon); window.addEventListener("orientationchange", fitSoon);
/** Nach Font-Load neu berechnen (Schriftart beeinflusst Item-Breiten). */
if(document.fonts && document.fonts.ready) document.fonts.ready.then(fitSoon);   // andere Schrift = andere Breite
/** Hamburger-Button toggelt Drawer. */
navToggle.onclick = toggleDrawer;
/** Profil-Button öffnet Profil-View, schliesst Drawer, setzt editing zurück. */
$("#editProfile").onclick = () => { editing = null; setView("profile"); closeDrawer(); };
/** Logout: Session beenden, State zurücksetzen, Auth-View rendern. */
$("#logout").onclick = () => { api.logout(); myNick = null; equip.badge = equip.avatar = null; ownIds = null; mainSport = "laufen"; renderAuth(); };
/* ============================================================
   Navigation Click-Handler: View-Wechsel & Drawer-Schliessen
   ============================================================ */
/* --- Navigation clicks --- */
document.addEventListener("click", e => {
  /** Klick auf Nav-Button: View wechseln, editing zurücksetzen (außer "new"), Drawer schliessen. */
  const b = e.target.closest("#navDrawer button[data-view]"); if(b){
    if(b.dataset.view!=="new") editing=null; setView(b.dataset.view); closeDrawer(); }
  /** Klick ausserhalb des offenen Drawers -> schliessen. */
  else if(navDrawer.classList.contains("open") && !navDrawer.contains(e.target) && !navToggle.contains(e.target)) closeDrawer();   // Klick daneben schliesst das Menü
});
/* ============================================================
   Tastatur & Cross-Tab Sync
   ============================================================ */
/* Close drawer on Escape */
/** Escape-Taste schliesst offenes Drawer-Menü. */
document.addEventListener("keydown", e => { if(e.key==="Escape" && navDrawer.classList.contains("open")) closeDrawer(); });
/** Storage-Event: Session-Änderung in anderem Tab -> Reload für Sync. */
window.addEventListener("storage", e => { if(e.key==="cw_session") location.reload(); });

/* ============================================================
   App-Start: Auth-Check & initiale View
   ============================================================ */
/** Prüft bestehende Session: eingeloggt -> start(), sonst Auth-View rendern. */
api.user() ? start() : renderAuth();
