"""
VATSIM / IFR Phraseologie — erweitertes Cheat-Sheet (EN).

Platzhalter u. a.:
  [CALLSIGN] [DEP] [ARR] [ALTN] [RWY] [SID] [STAR] [FREQ] [SQUAWK]
  [ALT] [ATIS] [STAND] [APPR] [WPT] [STATION] [HEADING] [SPEED]
  [QNH] [POSITION] [NATURE] [SOULS] [INTENTION] [INSTRUCTION]
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Phrase:
    title: str
    you_say: str
    atc_may: str = ""
    tip: str = ""


@dataclass(frozen=True)
class PhrasePhase:
    key: str
    label: str
    phrases: tuple[Phrase, ...]


PHASES: tuple[PhrasePhase, ...] = (
    # ------------------------------------------------------------------
    PhrasePhase(
        key="basics",
        label="0 BASICS / RADIO",
        phrases=(
            Phrase(
                "Radio check",
                "[STATION], [CALLSIGN], radio check.",
                "Read you 5, [CALLSIGN].",
            ),
            Phrase(
                "Say again",
                "Say again, [CALLSIGN].",
                "[CALLSIGN], … (wiederholt die letzte Anweisung langsamer).",
            ),
            Phrase(
                "Station calling?",
                "Station calling [CALLSIGN], say again.",
                "[CALLSIGN], [STATION], …",
                tip="Wenn du unsicher bist, wer dich gerufen hat",
            ),
            Phrase(
                "Standby",
                "Standby, [CALLSIGN].",
                "Standby.  /  [CALLSIGN], standby.",
            ),
            Phrase(
                "Wilco",
                "Wilco, [CALLSIGN].",
                "(oft keine weitere Antwort — nächster Auftrag folgt)",
                tip="Will comply — Auftrag verstanden + wird ausgeführt",
            ),
            Phrase(
                "Roger",
                "Roger, [CALLSIGN].",
                "(oft keine weitere Antwort)",
                tip="Verstanden — nicht automatisch Freigabe",
            ),
            Phrase(
                "Affirm / Negative",
                "Affirm, [CALLSIGN].  /  Negative, [CALLSIGN].",
                "Confirm …?  /  Are you able …?",
            ),
            Phrase(
                "Unable",
                "Unable [INSTRUCTION], [CALLSIGN].",
                "Roger, [CALLSIGN].  /  Alternative: …",
                tip="Sicherheit vor Compliance — kurz sagen warum wenn nötig",
            ),
            Phrase(
                "Request",
                "[CALLSIGN], request [INSTRUCTION].",
                "Approved.  /  Unable, maintain …  /  Standby.",
            ),
            Phrase(
                "Correction",
                "Correction, [CALLSIGN], …",
                "Roger, correction noted.  /  Confirm …",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="confirm_forgot",
        label="⚠ SAY AGAIN / CONFIRM / FORGOT",
        phrases=(
            Phrase(
                "Say again",
                "Say again, [CALLSIGN].",
                "[CALLSIGN], I say again: …",
                tip="Alles nochmal — Standard bei zu schnell",
            ),
            Phrase(
                "Say again slowly",
                "Say again slowly, [CALLSIGN].",
                "[CALLSIGN], … (langsamer wiederholt).",
            ),
            Phrase(
                "Say again squawk",
                "Say again squawk, [CALLSIGN].",
                "[CALLSIGN], squawk [SQUAWK].",
            ),
            Phrase(
                "Say again runway",
                "Say again runway, [CALLSIGN].",
                "[CALLSIGN], runway [RWY].",
            ),
            Phrase(
                "Say again frequency",
                "Say again frequency, [CALLSIGN].",
                "[CALLSIGN], contact / frequency [FREQ].",
            ),
            Phrase(
                "Say again altitude",
                "Say again altitude / level, [CALLSIGN].",
                "[CALLSIGN], climb / descend / maintain [ALT].",
            ),
            Phrase(
                "Say again taxi route",
                "Say again taxi route, [CALLSIGN].",
                "[CALLSIGN], taxi via … holding point runway [RWY].",
            ),
            Phrase(
                "Confirm squawk",
                "Confirm squawk [SQUAWK], [CALLSIGN].",
                "Affirm, squawk [SQUAWK].  /  Negative, squawk …",
                tip="Wenn du unsicher bist — nachfragen statt raten",
            ),
            Phrase(
                "Confirm runway",
                "Confirm runway [RWY], [CALLSIGN].",
                "Affirm, runway [RWY].  /  Negative, runway …",
            ),
            Phrase(
                "Confirm SID",
                "Confirm SID [SID], [CALLSIGN].",
                "Affirm, [SID].  /  Negative, SID is …",
            ),
            Phrase(
                "Confirm altitude",
                "Confirm climb / altitude [ALT], [CALLSIGN].",
                "Affirm, climb [ALT].  /  Negative, climb …",
            ),
            Phrase(
                "Confirm frequency",
                "Confirm frequency [FREQ], [CALLSIGN].",
                "Affirm, [FREQ].  /  Negative, frequency …",
            ),
            Phrase(
                "Confirm taxi route",
                "Confirm taxi route, [CALLSIGN].",
                "Taxi via … holding point runway [RWY].",
            ),
            Phrase(
                "Confirm clearance",
                "[CALLSIGN], confirm clearance.",
                "Cleared to [ARR] via [SID], climb [ALT], squawk [SQUAWK].",
            ),
            Phrase(
                "Request full clearance again",
                "[CALLSIGN], request full clearance again.",
                "Cleared to [ARR] via [SID], initial climb [ALT], squawk [SQUAWK], departure [FREQ].",
                tip="Wenn du die Clearance komplett verloren hast",
            ),
            Phrase(
                "Request progressive taxi",
                "[CALLSIGN], request progressive taxi.",
                "Roger, progressive taxi. Turn left/right on …",
                tip="Wenn Taxi-Route unklar / vergessen",
            ),
            Phrase(
                "Station calling me?",
                "Station calling [CALLSIGN], say again.",
                "[CALLSIGN], [STATION], …",
            ),
            Phrase(
                "Was that for us?",
                "[CALLSIGN], confirm that was for us.",
                "Affirm, [CALLSIGN].  /  Negative, disregard.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="clearance",
        label="1 CLEARANCE / DEL",
        phrases=(
            Phrase(
                "Initial call (IFR)",
                "[STATION], [CALLSIGN], request IFR clearance to [ARR], information [ATIS].",
                "[CALLSIGN], cleared to [ARR] via [SID], climb [ALT], squawk [SQUAWK], departure [FREQ].",
            ),
            Phrase(
                "Initial call (short)",
                "[CALLSIGN], request clearance to [ARR].",
                "[CALLSIGN], cleared to [ARR] via [SID], climb [ALT], squawk [SQUAWK].",
            ),
            Phrase(
                "Readback full clearance",
                "Cleared to [ARR] via [SID], initial climb [ALT], squawk [SQUAWK], [FREQ], [CALLSIGN].",
                "Correct.  /  Readback correct.",
                tip="SID + Squawk + Departure-Freq immer zurücklesen",
            ),
            Phrase(
                "Readback SID only",
                "[SID], climb [ALT], squawk [SQUAWK], [CALLSIGN].",
                "Correct.",
            ),
            Phrase(
                "Confirm squawk",
                "Squawk [SQUAWK], [CALLSIGN].",
                "Squawk [SQUAWK].  /  Correct.",
            ),
            Phrase(
                "Confirm departure freq",
                "Departure on [FREQ], [CALLSIGN].",
                "Departure [FREQ].  /  Correct.",
            ),
            Phrase(
                "Request startup",
                "[CALLSIGN], request startup.",
                "Startup approved.  /  Expect startup in … minutes.  /  Standby.",
            ),
            Phrase(
                "Request push & start",
                "[CALLSIGN], stand [STAND], request push and start.",
                "Push and start approved, facing [INSTRUCTION].  /  Expect push in … minutes.",
            ),
            Phrase(
                "Push approved readback",
                "Push and start approved facing [INSTRUCTION], [CALLSIGN].",
                "Correct.",
            ),
            Phrase(
                "Ready for push",
                "[CALLSIGN], ready for push.",
                "Push approved, facing [INSTRUCTION].  /  Standby for push.",
            ),
            Phrase(
                "Brake release / set",
                "Brakes released, [CALLSIGN].  /  Brakes set, [CALLSIGN].",
                "Roger.  /  Confirm brakes set/released.",
            ),
            Phrase(
                "Disconnect / hand signal",
                "[CALLSIGN], disconnect, hand signal on the left.",
                "Roger, [CALLSIGN].  /  Contact ground [FREQ].",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="ground",
        label="2 GROUND / TAXI OUT",
        phrases=(
            Phrase(
                "Taxi request",
                "[STATION], [CALLSIGN], stand [STAND], information [ATIS], request taxi.",
                "[CALLSIGN], taxi to holding point runway [RWY] via …",
            ),
            Phrase(
                "Taxi request short",
                "[CALLSIGN], request taxi, information [ATIS].",
                "[CALLSIGN], taxi holding point runway [RWY] via …",
            ),
            Phrase(
                "Taxi readback",
                "Taxi holding point runway [RWY] via …, [CALLSIGN].",
                "Correct.",
                tip="Holding point + Runway + Route zurücklesen",
            ),
            Phrase(
                "Give way / follow",
                "Give way to … / Follow the …, [CALLSIGN].",
                "Give way to …  /  Follow the … company / traffic.",
            ),
            Phrase(
                "Hold position",
                "Hold position, [CALLSIGN].",
                "Hold position.  /  Hold position, traffic …",
            ),
            Phrase(
                "Hold short runway",
                "Holding short runway [RWY], [CALLSIGN].",
                "Hold short runway [RWY].  /  Correct.",
            ),
            Phrase(
                "Cross runway",
                "Cross runway [RWY], [CALLSIGN].",
                "Cross runway [RWY].  /  Hold short runway [RWY].",
                tip="Nur nach expliziter Freigabe kreuzen",
            ),
            Phrase(
                "Report runway vacated",
                "Runway vacated, [CALLSIGN].",
                "Roger.  /  Taxi to … via …",
            ),
            Phrase(
                "Request progressive taxi",
                "[CALLSIGN], request progressive taxi.",
                "Roger, progressive. Continue / turn left/right on …",
            ),
            Phrase(
                "Request intersection departure",
                "[CALLSIGN], request intersection departure runway [RWY].",
                "Approved, intersection … runway [RWY].  /  Unable, full length available.",
            ),
            Phrase(
                "Contact tower",
                "Contact tower [FREQ], [CALLSIGN].",
                "Contact tower [FREQ].",
            ),
            Phrase(
                "Monitor tower",
                "Monitor tower [FREQ], [CALLSIGN].",
                "Monitor tower [FREQ].",
                tip="Nur hören, nicht sprechen bis gerufen",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="tower",
        label="3 TOWER / TAKEOFF",
        phrases=(
            Phrase(
                "Tower check-in (ready)",
                "[STATION], [CALLSIGN], holding short runway [RWY], ready for departure.",
                "[CALLSIGN], line up and wait runway [RWY].  /  Cleared for takeoff runway [RWY].",
            ),
            Phrase(
                "Ready for departure",
                "[CALLSIGN], ready for departure runway [RWY].",
                "Line up and wait runway [RWY].  /  Cleared for takeoff runway [RWY], wind …",
            ),
            Phrase(
                "Line up and wait",
                "Line up and wait runway [RWY], [CALLSIGN].",
                "Line up and wait runway [RWY].",
            ),
            Phrase(
                "Behind landing / vacating",
                "Behind the landing / vacating, line up and wait runway [RWY], [CALLSIGN].",
                "Behind the landing / vacating, line up and wait runway [RWY].",
            ),
            Phrase(
                "Cleared takeoff",
                "Cleared for takeoff runway [RWY], [CALLSIGN].",
                "Cleared for takeoff runway [RWY].  /  Cleared for takeoff, wind …",
            ),
            Phrase(
                "Cleared takeoff + wind",
                "Cleared for takeoff runway [RWY], wind …, [CALLSIGN].",
                "Wind …, runway [RWY] cleared for takeoff.",
            ),
            Phrase(
                "Cancel takeoff clearance",
                "Stopping, [CALLSIGN].",
                "Cancel takeoff clearance, stop immediately.  /  Hold position.",
                tip="Bei Abort / Stop immediately",
            ),
            Phrase(
                "Airborne",
                "[CALLSIGN], airborne runway [RWY].",
                "Roger.  /  Contact departure [FREQ].",
            ),
            Phrase(
                "Contact departure",
                "Contact departure [FREQ], [CALLSIGN].",
                "Contact departure [FREQ].",
            ),
            Phrase(
                "Remaining this frequency",
                "Remaining this frequency, [CALLSIGN].",
                "Remain this frequency.  /  Identified, continue.",
            ),
            Phrase(
                "Request immediate takeoff",
                "[CALLSIGN], request immediate takeoff.",
                "Cleared for immediate takeoff runway [RWY].  /  Unable, expect … minutes.",
            ),
            Phrase(
                "Unable takeoff / delay",
                "[CALLSIGN], unable, request delay … minutes.",
                "Roger, advise ready.  /  Expect … minutes delay.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="departure",
        label="4 DEPARTURE / CLIMB",
        phrases=(
            Phrase(
                "Check-in DEP",
                "[STATION], [CALLSIGN], passing [ALT] climbing [ALT], [SID].",
                "[CALLSIGN], radar contact, climb [ALT].  /  Identified, climb via SID [ALT].",
            ),
            Phrase(
                "Check-in DEP short",
                "[CALLSIGN], [SID], climbing [ALT].",
                "Radar contact, climb [ALT].  /  Climb via SID [ALT].",
            ),
            Phrase(
                "Climb readback",
                "Climb [ALT], [CALLSIGN].",
                "Climb [ALT].  /  Climb and maintain [ALT].",
            ),
            Phrase(
                "Climb via SID",
                "Climb via SID [ALT], [CALLSIGN].",
                "Climb via SID to [ALT].",
            ),
            Phrase(
                "Direct waypoint",
                "Direct [WPT], [CALLSIGN].",
                "Proceed direct [WPT].  /  When able, direct [WPT].",
            ),
            Phrase(
                "Proceed on course",
                "Proceed on course, [CALLSIGN].",
                "Proceed on course.  /  Resume own navigation.",
            ),
            Phrase(
                "Turn heading",
                "Heading [HEADING], [CALLSIGN].",
                "Turn left/right heading [HEADING].  /  Fly heading [HEADING].",
            ),
            Phrase(
                "Speed assignment",
                "Speed [SPEED] knots, [CALLSIGN].",
                "Maintain [SPEED] knots.  /  Speed [SPEED] or greater/less.",
            ),
            Phrase(
                "Resume own navigation",
                "Resume own navigation, [CALLSIGN].",
                "Resume own navigation.  /  Direct [WPT], resume own navigation.",
            ),
            Phrase(
                "Ident",
                "Ident, [CALLSIGN].",
                "Squawk ident.  /  Identified.",
            ),
            Phrase(
                "Frequency change",
                "Contact [STATION] [FREQ], [CALLSIGN].",
                "Contact [STATION] [FREQ].",
            ),
            Phrase(
                "Request higher",
                "[CALLSIGN], request higher / climb [ALT].",
                "Climb [ALT].  /  Unable, maintain [ALT], expect higher in … miles.",
            ),
            Phrase(
                "Traffic in sight",
                "Traffic in sight, [CALLSIGN].",
                "Maintain visual separation.  /  Roger, traffic no longer a factor.",
            ),
            Phrase(
                "Looking for traffic",
                "Looking for traffic, [CALLSIGN].",
                "Traffic … o'clock, … miles.  /  Report traffic in sight.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="enroute",
        label="5 ENROUTE / CTR",
        phrases=(
            Phrase(
                "Check-in CTR",
                "[STATION], [CALLSIGN], [ALT], [DEP] to [ARR].",
                "[CALLSIGN], radar contact, maintain [ALT].  /  Identified.",
            ),
            Phrase(
                "Check-in with estimate",
                "[CALLSIGN], [ALT], estimating [WPT] at …",
                "Roger.  /  Radar contact, maintain [ALT].",
            ),
            Phrase(
                "Maintain altitude",
                "Maintain [ALT], [CALLSIGN].",
                "Maintain [ALT].",
            ),
            Phrase(
                "Request descent",
                "[CALLSIGN], request descent.",
                "Descend [ALT].  /  Expect descent in … miles / at …",
            ),
            Phrase(
                "Descend readback",
                "Descend [ALT], [CALLSIGN].",
                "Descend [ALT].  /  Descend and maintain [ALT].",
            ),
            Phrase(
                "Request cruise change",
                "[CALLSIGN], request [ALT] / cruise climb.",
                "Climb / descend [ALT].  /  Unable, maintain [ALT].",
            ),
            Phrase(
                "Direct to",
                "Direct [WPT], [CALLSIGN].",
                "Proceed direct [WPT].",
            ),
            Phrase(
                "Weather request",
                "[CALLSIGN], request weather [ARR].",
                "[ARR] weather: wind …, visibility …, QNH [QNH].  /  Information [ATIS].",
            ),
            Phrase(
                "Request divert",
                "[CALLSIGN], request divert to [ALTN].",
                "Divert approved to [ALTN], …  /  Standby, coordination.",
            ),
            Phrase(
                "Turbulence / ride report",
                "[CALLSIGN], moderate turbulence at [ALT].",
                "Roger, thanks.  /  Descend / climb [ALT] for smoother ride?",
            ),
            Phrase(
                "Request deviation weather",
                "[CALLSIGN], request deviation left/right of course for weather.",
                "Deviation approved, report clear of weather.  /  Unable, maintain course.",
            ),
            Phrase(
                "Leaving frequency (short)",
                "[CALLSIGN], request leave frequency for … minutes.",
                "Approved, report back on frequency.  /  Unable, remain this frequency.",
            ),
            Phrase(
                "Back on frequency",
                "[CALLSIGN], back on frequency.",
                "Roger, [CALLSIGN].  /  Identified, continue.",
            ),
            Phrase(
                "Position report (non-radar)",
                "[CALLSIGN], position [WPT], [ALT], estimating next …",
                "Roger.  /  Report [WPT].",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="hold",
        label="6 HOLDING",
        phrases=(
            Phrase(
                "Expect hold",
                "Expect holding at [WPT], [CALLSIGN].",
                "Expect holding at [WPT], EFC …  /  Expect further clearance …",
            ),
            Phrase(
                "Hold as published",
                "Hold at [WPT] as published, [CALLSIGN].",
                "Hold at [WPT] as published, maintain [ALT], EFC …",
            ),
            Phrase(
                "Hold heading / turns",
                "Hold at [WPT], [INSTRUCTION] turns, [CALLSIGN].",
                "Hold at [WPT], [INSTRUCTION] turns, maintain [ALT].",
            ),
            Phrase(
                "Entering hold",
                "[CALLSIGN], entering hold at [WPT].",
                "Roger.  /  Expect further clearance …",
            ),
            Phrase(
                "Leaving hold",
                "[CALLSIGN], leaving hold, proceeding …",
                "Roger, proceed …  /  Cleared … approach.",
            ),
            Phrase(
                "Request delay information",
                "[CALLSIGN], request delay information.",
                "Expect … minutes delay.  /  EFC …  /  No delay expected.",
            ),
            Phrase(
                "Fuel remaining / souls",
                "[CALLSIGN], fuel remaining … minutes, souls on board [SOULS].",
                "Roger.  /  Say intentions.  /  Expect approach in … minutes.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="approach",
        label="7 APPROACH",
        phrases=(
            Phrase(
                "Check-in APP",
                "[STATION], [CALLSIGN], information [ATIS], request [APPR] approach runway [RWY].",
                "[CALLSIGN], cleared [APPR] approach runway [RWY], descend [ALT].",
            ),
            Phrase(
                "Check-in APP short",
                "[CALLSIGN], information [ATIS], inbound.",
                "Radar contact, descend [ALT].  /  Expect [APPR] approach runway [RWY].",
            ),
            Phrase(
                "Descend via STAR",
                "Descend via STAR [STAR], [CALLSIGN].",
                "Descend via [STAR], [ALT].  /  Descend via STAR.",
            ),
            Phrase(
                "Cleared approach",
                "Cleared [APPR] approach runway [RWY], [CALLSIGN].",
                "Cleared [APPR] approach runway [RWY].",
            ),
            Phrase(
                "Cleared ILS",
                "Cleared ILS approach runway [RWY], [CALLSIGN].",
                "Cleared ILS approach runway [RWY].",
            ),
            Phrase(
                "Cleared visual",
                "Cleared visual approach runway [RWY], [CALLSIGN].",
                "Cleared visual approach runway [RWY].",
            ),
            Phrase(
                "Vectors for approach",
                "Heading [HEADING], vectors for [APPR] runway [RWY], [CALLSIGN].",
                "Fly heading [HEADING], vectors for [APPR] runway [RWY].",
            ),
            Phrase(
                "Speed for approach",
                "Speed [SPEED] knots, [CALLSIGN].",
                "Maintain [SPEED] knots.  /  Reduce speed to [SPEED].",
            ),
            Phrase(
                "Localizer established",
                "[CALLSIGN], localizer established.",
                "Roger.  /  Cleared for the approach.  /  Contact tower [FREQ].",
            ),
            Phrase(
                "Established final",
                "[CALLSIGN], established final runway [RWY].",
                "Roger.  /  Contact tower [FREQ].",
            ),
            Phrase(
                "Outer marker / final",
                "[CALLSIGN], outer marker / final approach fix.",
                "Roger.  /  Contact tower [FREQ].",
            ),
            Phrase(
                "Airport in sight",
                "Airport in sight, [CALLSIGN].",
                "Cleared visual approach runway [RWY].  /  Continue, contact tower.",
            ),
            Phrase(
                "Request runway change",
                "[CALLSIGN], request runway [RWY].",
                "Approved, expect runway [RWY].  /  Unable, expect runway …",
            ),
            Phrase(
                "Go around",
                "Going around, [CALLSIGN].",
                "Roger, go around.  /  Fly missed approach.  /  Climb [ALT], heading …",
                tip="Zuerst fliegen, dann melden",
            ),
            Phrase(
                "Missed approach",
                "Missed approach, climbing to [ALT], [CALLSIGN].",
                "Roger, climb [ALT], fly heading …  /  Cleared missed approach.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="landing",
        label="8 TOWER / LANDING",
        phrases=(
            Phrase(
                "Tower check-in final",
                "[STATION], [CALLSIGN], [APPR] approach runway [RWY].",
                "[CALLSIGN], continue approach.  /  Cleared to land runway [RWY].",
            ),
            Phrase(
                "Continue approach",
                "Continue approach, [CALLSIGN].",
                "Continue approach.  /  Expect landing clearance short final.",
            ),
            Phrase(
                "Cleared to land",
                "Cleared to land runway [RWY], [CALLSIGN].",
                "Cleared to land runway [RWY], wind …",
            ),
            Phrase(
                "Cleared touch and go",
                "Cleared touch and go runway [RWY], [CALLSIGN].",
                "Cleared touch and go runway [RWY].",
            ),
            Phrase(
                "Cleared low approach / pass",
                "Cleared low approach runway [RWY], [CALLSIGN].",
                "Cleared low approach / low pass runway [RWY].",
            ),
            Phrase(
                "Wind / report",
                "Wind …, runway [RWY] cleared to land, [CALLSIGN].",
                "Wind …, runway [RWY] cleared to land.",
            ),
            Phrase(
                "On the roll / vacated",
                "[CALLSIGN], on the roll.  /  Runway vacated.",
                "Roger.  /  Vacate next left/right.  /  Contact ground [FREQ].",
            ),
            Phrase(
                "Vacate via",
                "Vacating runway [RWY] via …, [CALLSIGN].",
                "Vacate via …  /  Expedite vacating.",
            ),
            Phrase(
                "Request backtrack",
                "[CALLSIGN], request backtrack runway [RWY].",
                "Backtrack approved runway [RWY].  /  Unable, vacate via …",
            ),
            Phrase(
                "Contact ground",
                "Contact ground [FREQ], [CALLSIGN].",
                "Contact ground [FREQ].",
            ),
            Phrase(
                "Remain this frequency",
                "Remain this frequency, [CALLSIGN].",
                "Remain this frequency.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="taxi_in",
        label="9 TAXI IN / PARK",
        phrases=(
            Phrase(
                "Ground after landing",
                "[STATION], [CALLSIGN], vacated runway [RWY], request taxi to stand [STAND].",
                "[CALLSIGN], taxi to stand [STAND] via …",
            ),
            Phrase(
                "Taxi to stand readback",
                "Taxi stand [STAND] via …, [CALLSIGN].",
                "Correct.",
            ),
            Phrase(
                "Gate occupied / request other",
                "[CALLSIGN], stand [STAND] occupied, request alternate stand.",
                "Taxi stand … via …  /  Hold position, stand will be free shortly.",
            ),
            Phrase(
                "On stand",
                "[CALLSIGN], on stand [STAND].",
                "Roger.  /  Shutdown approved.  /  Good day.",
            ),
            Phrase(
                "Request shutdown",
                "[CALLSIGN], request shutdown.",
                "Shutdown approved.  /  Remain on frequency.",
            ),
            Phrase(
                "Request GPU / APU",
                "[CALLSIGN], request GPU.",
                "GPU is connected / available.  /  Standby, coordination.",
            ),
            Phrase(
                "Good day",
                "Good day / Good night, [CALLSIGN].",
                "Good day / Good night.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="vfr_unicom",
        label="10 VFR / UNICOM",
        phrases=(
            Phrase(
                "Taxi UNICOM",
                "[DEP] traffic, [CALLSIGN], taxiing to runway [RWY].",
                "(kein ATC — andere Traffic antwortet ggf.) Traffic [CALLSIGN], roger / …",
            ),
            Phrase(
                "Departing UNICOM",
                "[DEP] traffic, [CALLSIGN], departing runway [RWY], [INSTRUCTION].",
                "(Traffic-Info möglich) Traffic, [CALLSIGN] departing …",
            ),
            Phrase(
                "Downwind",
                "[DEP] traffic, [CALLSIGN], downwind runway [RWY].",
                "(Traffic) Number … / Traffic in sight.",
            ),
            Phrase(
                "Base / Final",
                "[DEP] traffic, [CALLSIGN], base / final runway [RWY].",
                "(Traffic) Cleared? — auf UNICOM oft keine Freigabe, nur Traffic.",
            ),
            Phrase(
                "Clear of runway",
                "[DEP] traffic, [CALLSIGN], clear of runway [RWY].",
                "(Traffic) Roger.",
            ),
            Phrase(
                "Joining circuit",
                "[DEP] traffic, [CALLSIGN], joining [INSTRUCTION] for runway [RWY].",
                "(Traffic) Number … / Report downwind.",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="special",
        label="11 SPECIAL / WX / TECH",
        phrases=(
            Phrase(
                "Request priority",
                "[CALLSIGN], request priority handling, [NATURE].",
                "Roger, priority approved.  /  Say intentions.  /  Vectors / descend …",
            ),
            Phrase(
                "Bird strike / tech",
                "[CALLSIGN], [NATURE], request return / vectors.",
                "Roger, turn heading …, descend [ALT].  /  Say souls and fuel.",
            ),
            Phrase(
                "Medical",
                "[CALLSIGN], medical situation on board, request …",
                "Roger, say intentions.  /  Priority handling, vectors to [ARR].",
            ),
            Phrase(
                "De-icing request",
                "[CALLSIGN], request de-icing.",
                "Taxi to de-icing pad …  /  Expect de-icing in … minutes.",
            ),
            Phrase(
                "QNH / altimeter",
                "QNH [QNH], [CALLSIGN].",
                "QNH [QNH].  /  Altimeter …",
            ),
            Phrase(
                "Block level / RVSM",
                "[CALLSIGN], request block [ALT] / unable RVSM.",
                "Block [ALT] approved.  /  Roger, unable RVSM, maintain …",
            ),
            Phrase(
                "TCAS RA",
                "[CALLSIGN], TCAS RA.",
                "Roger.  /  (ATC stops conflicting clearances until clear of conflict)",
                tip="Nach RA: ATC informieren, wenn möglich",
            ),
            Phrase(
                "Clear of conflict",
                "[CALLSIGN], clear of conflict, returning to …",
                "Roger, resume …  /  Climb/descend [ALT], fly heading …",
            ),
        ),
    ),
    # ------------------------------------------------------------------
    PhrasePhase(
        key="emergency",
        label="12 EMERGENCY",
        phrases=(
            Phrase(
                "MAYDAY",
                "MAYDAY MAYDAY MAYDAY, [STATION], [CALLSIGN], [NATURE], position [POSITION], [ALT], souls [SOULS], [INTENTION].",
                "[CALLSIGN], [STATION], Roger MAYDAY. Squawk 7700. Say intentions.",
                tip="3× MAYDAY — dann ruhig und klar",
            ),
            Phrase(
                "PAN PAN",
                "PAN PAN PAN PAN PAN PAN, [STATION], [CALLSIGN], [NATURE], request …",
                "[CALLSIGN], Roger PAN PAN. Say intentions / souls and fuel.",
            ),
            Phrase(
                "Fuel emergency",
                "MAYDAY, [CALLSIGN], fuel emergency, request immediate landing [ARR].",
                "Roger MAYDAY fuel. Cleared … / Vectors for approach runway [RWY]. Squawk 7700.",
            ),
            Phrase(
                "Engine failure",
                "MAYDAY, [CALLSIGN], engine failure, [INTENTION].",
                "Roger MAYDAY. Squawk 7700. Turn heading … / Cleared … Say souls and fuel.",
            ),
            Phrase(
                "Fire / smoke",
                "MAYDAY, [CALLSIGN], smoke / fire, request immediate landing.",
                "Roger MAYDAY. Emergency services alerted. Cleared … runway [RWY].",
            ),
            Phrase(
                "Cancel emergency",
                "[CALLSIGN], cancel distress / urgency, situation under control.",
                "Roger, cancel distress. Squawk [SQUAWK] / resume own navigation.",
            ),
            Phrase(
                "Request vectors airport",
                "[CALLSIGN], request vectors to nearest suitable airport.",
                "Turn heading …, vectors to [ARR] / nearest suitable. Descend [ALT].",
            ),
            Phrase(
                "Souls and fuel",
                "[CALLSIGN], souls on board [SOULS], fuel remaining … minutes.",
                "Roger, souls [SOULS], fuel …  /  Say intentions.",
            ),
        ),
    ),
)


def fill_phrase(text: str, values: dict[str, str]) -> str:
    """Ersetzt [KEY] Platzhalter."""
    out = text
    for key, val in values.items():
        if not val:
            continue
        token = f"[{key.upper()}]"
        out = out.replace(token, val)
        out = out.replace(f"[{key.lower()}]", val)
        out = out.replace(f"[{key.title()}]", val)
    return out


def phase_by_key(key: str) -> PhrasePhase | None:
    for p in PHASES:
        if p.key == key:
            return p
    return None


def phrase_count() -> int:
    return sum(len(p.phrases) for p in PHASES)
