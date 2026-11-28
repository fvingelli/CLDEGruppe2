"use strict";
function start(){
  loadEquip(); equipSynced = false; eqSync.state = "idle"; eqSeq++; $("#nav").hidden = false; navToggle.hidden = false; myNick = null; showWho(); fitNav();
  api.profile().then(p => { myNick = p.nickname || null; showWho(); }).catch(()=>{}); setView("dash"); }
$("#demoBanner").hidden = !DEMO; Sky.place();
/* --- Navigation: passt sie in die Kopfzeile? Sonst kürzere Namen, sonst Hamburger-Menü --- */
const navToggle = $("#navToggle"); const navDrawer = $("#navDrawer"); const navBox = $("#nav"); const barEl = document.querySelector(".bar");
const ICON_BURGER = "M3 6h18M3 12h18M3 18h18", ICON_CLOSE = "M6 6l12 12M18 6 6 18";
function setDrawer(open){
  navDrawer.classList.toggle("open", open); document.body.classList.toggle("nav-open", open);
  navToggle.setAttribute("aria-expanded", open ? "true" : "false"); navToggle.setAttribute("aria-label", open ? "Navigation schließen" : "Navigation öffnen");
  const p = navToggle.querySelector("path"); if(p) p.setAttribute("d", open ? ICON_CLOSE : ICON_BURGER); }
const closeDrawer = () => setDrawer(false);
const toggleDrawer = () => setDrawer(!navDrawer.classList.contains("open"));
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
let fitRaf = 0; const fitSoon = () => { cancelAnimationFrame(fitRaf); fitRaf = requestAnimationFrame(fitNav); };
window.addEventListener("resize", fitSoon); window.addEventListener("orientationchange", fitSoon);
if(document.fonts && document.fonts.ready) document.fonts.ready.then(fitSoon);   // andere Schrift = andere Breite
navToggle.onclick = toggleDrawer;
$("#editProfile").onclick = () => { editing = null; setView("profile"); closeDrawer(); };
$("#logout").onclick = () => { api.logout(); myNick = null; equip.badge = equip.avatar = null; ownIds = null; mainSport = "laufen"; renderAuth(); };
/* --- Navigation clicks --- */
document.addEventListener("click", e => {
  const b = e.target.closest("#navDrawer button[data-view]"); if(b){
    if(b.dataset.view!=="new") editing=null; setView(b.dataset.view); closeDrawer(); }
  else if(navDrawer.classList.contains("open") && !navDrawer.contains(e.target) && !navToggle.contains(e.target)) closeDrawer();   // Klick daneben schliesst das Menü
});
/* Close drawer on Escape */
document.addEventListener("keydown", e => { if(e.key==="Escape" && navDrawer.classList.contains("open")) closeDrawer(); });
window.addEventListener("storage", e => { if(e.key==="cw_session") location.reload(); });
api.user() ? start() : renderAuth();
