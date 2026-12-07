"use strict";

/**
 * UI-Kernmodul: Zentrale View-Referenz, State-Variablen und Helfer für die Benutzeroberfläche.
 * Exportiert: app (Root-Container), view (aktuelle View), editing (bearbeitetes Item), myNick (Nutzername), showWho() (Profil-Tooltip).
 * Abhängigkeiten: $ (DOM-Helper), api (Auth-Check).
 * Wird von main.js und Feature-Modulen importiert.
 */
/* ---------- Oberfläche ---------- */
const app = $("#app"); let view = "dash", editing = null, myNick = null;

/**
 * Aktualisiert den Tooltip des Profil-Buttons mit dem aktuellen Nutzernamen.
 * Fällt auf api.user() zurück, falls myNick noch nicht gesetzt.
 * @returns {void}
 */
const showWho = () => { const b = $("#editProfile"); if(b) b.title = "Angemeldet als " + (myNick || api.user() || ""); };
