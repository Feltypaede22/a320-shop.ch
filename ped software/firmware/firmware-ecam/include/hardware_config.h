#pragma once

// Defaults only when not set by -D build_flags (Chrono / andere Profile).
// Frueher: #undef + feste ECAM-Werte → Chrono-Build meldete trotzdem PED-ECAM-SW
// und Hub hielt Display-FW fuer „nur Feltypaede“ (8888 blieb).
#ifndef PANEL_NAME
#define PANEL_NAME "PED-ECAM-SW"
#endif
#ifndef FW_VERSION
#define FW_VERSION "1.5"
#endif
#ifndef PANEL_SN_PREFIX
#define PANEL_SN_PREFIX "ECAM-"
#endif
