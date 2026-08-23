"""Montageanleitungen und Zukaufteile für 3D-Hebel (DE/EN)."""
from __future__ import annotations

from i18n import current_lang

GUIDES: dict[int, dict[str, dict]] = {
    9: {
        "de": {
            "sections": [
                {
                    "title": "Montage des Schwenk- und Rastmechanismus",
                    "steps": [
                        "Verkleben Sie die seitlichen Verstärkungsstäbe (22) mit den Rastkörperseiten (18).",
                        "Verkleben Sie 4 × 2 mm Führungsstifte in den gedruckten Federanschlag (19).",
                        "Verkleben Sie den Schwenkkörper (20) mit dem Schwenkkörperrast (21). Stifte und Löcher sind zur Ausrichtung vorgesehen.",
                        "Verkleben Sie 4 × 2 mm Führungsstifte in den gedruckten Schwenkkörper.",
                        "Stecken Sie die äussere Metallwelle in den oberen Rastkörper, bis sie bündig mit der Unterseite abschliesst, und sichern Sie sie mit 3 mm Madenschrauben.",
                        "Führen Sie die innere Messingstange durch den Schwenkkörper.",
                        "Schieben Sie den Federanschlag (19) und die Feder über die Oberseite der Messingwelle.",
                        "Schieben Sie die Messingwelle über der Feder in die äussere Metallwelle und die obere Rastkörperbaugruppe.",
                        "Sichern Sie die Messingstange im Rastkörper mit 3 mm Madenschrauben. Positionieren Sie sie so, dass sie nicht aus der Oberseite des äusseren Metallrohres herausragt.",
                        "Schrauben Sie den oberen Rastkörper (5) und den unteren Rastkörper (6) mit M3-Schrauben an eine der Körperseiten.",
                        "Schrauben Sie die andere Körperseite mit M3-Schrauben an den oberen Körper (5) und den unteren Rastkörper (6).",
                        "Prüfen Sie, ob der Schwenkmechanismus reibungslos gegen die Feder und zwischen den beiden Rastpositionen gleitet. Bei Bedarf eine geringe Menge Silikonfett verwenden.",
                        "Montieren Sie kleine Rastlager und den gedruckten Spannhebel (13) am unteren Rastkörper und sichern Sie sie mit Schraube und Unterlegscheiben. Der Spannhebel sollte auf derselben Seite wie die längere Schwenkwelle sitzen.",
                    ],
                },
                {
                    "title": "Rahmenmontage",
                    "steps": [
                        "Setzen Sie das Schwenklager in den linken Seitenrahmen (07) ein.",
                        "Schieben Sie die kürzere Welle des Schwenkmechanismus durch das Lager im linken Seitenrahmen.",
                        "Setzen Sie das Schwenklager in den rechten Seitenrahmen (04) ein.",
                        "Schieben Sie die längere Welle des Schwenkmechanismus durch das Lager im rechten Seitenrahmen.",
                        "Schrauben Sie die beiden Rahmen mit M4-Schrauben zusammen, inklusive Rahmenhalterung (17) oben links. Dafür wird eine M4 × 30 Schraube benötigt, um die gedruckten Gewinde zu erreichen.",
                        "Montieren Sie den Schwenkabstandshalter (09) auf die lange Schwenkwelle.",
                        "Montieren Sie das Haupt-Schwenkzahnrad auf die Schwenkwelle und sichern Sie es mit 3 mm Madenschrauben.",
                        "Montieren Sie das Hall-Effekt-Zahnrad auf den Hall-Effekt-Sensor und sichern Sie es mit einer 3 mm Madenschraube.",
                        "Montieren Sie den Hall-Effekt-Sensor mit M3-Schrauben am Rahmen.",
                        "Montieren Sie das Dämpferzahnrad (25) auf den Drehmomentdämpfer. Das vorhandene Zahnrad mit einem Flachkopf-Schraubendreher abhebeln. Das Zahnrad sollte fest sitzen, kann aber zusätzlich verklebt werden.",
                        "Montieren Sie den Drehmomentdämpfer mit M3-Schrauben am kleinen Dämpferadapter (24).",
                        "Montieren Sie Dämpfer und Adapter mit M4-Schrauben am Rahmen.",
                        "Montieren Sie den Mikroschalter für die Spannfunktion mit M2-Schrauben am Rahmen.",
                        "Optional: Kabelhalterung (14) unten am rechten Seitenrahmen mit M3-Schrauben anbringen.",
                    ],
                },
                {
                    "title": "Montage an den Blenden",
                    "steps": [
                        "Setzen Sie die LEDs in den Leuchtkasten (12) und den Schlitz-Leuchtkasten (16) ein. LED-COB-Streifen funktionieren gut.",
                        "Montieren Sie den Schlitz-Leuchtkasten (16) oben am Rahmen. Er kann eingeklebt werden, wird aber durch die Blenden gehalten.",
                        "Schrauben Sie die Rahmen mit M4-Schrauben an die Blenden.",
                        "Kleben Sie den Leuchtkasten fest. Stifte und Löcher dienen zur Ausrichtung.",
                        "Montieren Sie den Speedbrake-Griff und sichern Sie ihn mit M3-Madenschrauben.",
                    ],
                },
            ],
            "parts_title": "Zusätzlich kaufen (nicht im 3D-Druck enthalten)",
            "parts": [
                {
                    "label": "Hall-Effekt-Drehwinkelsensor",
                    "urls": ["https://www.aliexpress.com/item/1005005806329401.html"],
                },
                {
                    "label": "Mikroschalter (erster oder zweiter mit kurzem flachem Hebel)",
                    "urls": ["https://www.aliexpress.com/item/32273125391.html"],
                },
                {
                    "label": "Bansbach Easylift FRT-C2-201G1 Drehmomentdämpfer",
                    "urls": [
                        "https://www.amazon.co.uk/Bansbach-Easylift-FRT-C2-201G1-Dampers-Standard/dp/B01N0VYKRV/",
                        "https://www.mscdirect.com/product/details/14148480",
                    ],
                },
                {
                    "label": "22 mm × 8 mm × 7 mm gedichtete Lager",
                    "urls": ["https://www.amazon.co.uk/gp/product/B08H2853D3"],
                },
                {
                    "label": "10 mm × 5 mm × 4 mm gedichtete Lager",
                    "urls": ["https://www.amazon.co.uk/gp/product/B082PQ6VNJ"],
                },
                {
                    "label": "Druckfeder aus Federnsatz",
                    "urls": ["https://www.amazon.co.uk/gp/product/B000QF7JTO"],
                },
                {
                    "label": "Stahlrohr 8 mm Aussendurchmesser, 95 mm lang",
                    "urls": [
                        "https://www.diy.com/departments/varnished-cold-pressed-steel-round-tube-l-1m-dia-8mm-t-1mm/253921_BQ.prd"
                    ],
                },
                {
                    "label": "Messingstange 6 mm Durchmesser, 205 mm lang",
                    "urls": ["https://www.amazon.co.uk/dp/B09BPMWRZC"],
                },
                {
                    "label": "2 mm Stifte",
                    "urls": ["https://www.amazon.co.uk/gp/product/B07M63LBSQ"],
                },
            ],
            "notes": [
                "Es wird eine Adapterplatte für den Drehdämpfer und ein kleineres Dämpferzahnrad mitgeliefert bzw. mitgedruckt, damit der Bansbach C2 (statt D3) passt. Der C2 dämpft weniger und fühlt sich leichter und realistischer an.",
            ],
        },
        "en": {
            "sections": [
                {
                    "title": "Pivot and detent mechanism",
                    "steps": [
                        "Glue the side reinforcement rods (22) to the detent body sides (18).",
                        "Glue 4 × 2 mm guide pins into the printed spring stop (19).",
                        "Glue the pivot body (20) to the pivot detent (21). Pins and holes are for alignment.",
                        "Glue 4 × 2 mm guide pins into the printed pivot body.",
                        "Insert the outer metal shaft into the upper detent body until flush with the underside and secure with 3 mm set screws.",
                        "Pass the inner brass rod through the pivot body.",
                        "Slide the spring stop (19) and the spring over the top of the brass shaft.",
                        "Slide the brass shaft over the spring into the outer metal shaft and the upper detent assembly.",
                        "Secure the brass rod in the detent body with 3 mm set screws. Position it so it does not protrude from the top of the outer metal tube.",
                        "Screw the upper detent body (5) and lower detent body (6) to one body side with M3 screws.",
                        "Screw the other body side to the upper body (5) and lower detent body (6) with M3 screws.",
                        "Check that the pivot slides smoothly against the spring between the two detents. A little silicone grease can help.",
                        "Fit the small detent bearings and the printed tension lever (13) to the lower detent body and secure with screw and washers. The tension lever should sit on the same side as the longer pivot shaft.",
                    ],
                },
                {
                    "title": "Frame assembly",
                    "steps": [
                        "Fit the pivot bearing into the left side frame (07).",
                        "Slide the shorter shaft of the pivot mechanism through the bearing in the left side frame.",
                        "Fit the pivot bearing into the right side frame (04).",
                        "Slide the longer shaft through the bearing in the right side frame.",
                        "Screw the two frames together with M4 screws, including the frame bracket (17) top left. An M4 × 30 screw is needed to reach the printed threads.",
                        "Fit the pivot spacer (09) onto the long pivot shaft.",
                        "Fit the main pivot gear onto the shaft and secure with 3 mm set screws.",
                        "Fit the Hall-effect gear onto the Hall sensor and secure with a 3 mm set screw.",
                        "Mount the Hall-effect sensor to the frame with M3 screws.",
                        "Fit damper gear (25) onto the rotary damper. Pry off the existing gear with a flat screwdriver. It should be a tight fit; glue is optional.",
                        "Mount the rotary damper to the small damper adapter (24) with M3 screws.",
                        "Mount damper and adapter to the frame with M4 screws.",
                        "Mount the tension microswitch to the frame with M2 screws.",
                        "Optional: add cable clip (14) at the bottom of the right side frame with M3 screws.",
                    ],
                },
                {
                    "title": "Mounting to the panels",
                    "steps": [
                        "Fit LEDs into light box (12) and slot light box (16). LED COB strips work well.",
                        "Mount slot light box (16) at the top of the frame. It can be glued, but the panels also hold it in place.",
                        "Screw the frames to the panels with M4 screws.",
                        "Glue the light box in place. Pins and holes are for alignment.",
                        "Fit the speedbrake handle and secure with M3 set screws.",
                    ],
                },
            ],
            "parts_title": "Buy separately (not included with the 3D print)",
            "parts": [
                {
                    "label": "Hall-effect rotary angle sensor",
                    "urls": ["https://www.aliexpress.com/item/1005005806329401.html"],
                },
                {
                    "label": "Microswitch (first or second type with a short flat lever)",
                    "urls": ["https://www.aliexpress.com/item/32273125391.html"],
                },
                {
                    "label": "Bansbach Easylift FRT-C2-201G1 rotary damper",
                    "urls": [
                        "https://www.amazon.co.uk/Bansbach-Easylift-FRT-C2-201G1-Dampers-Standard/dp/B01N0VYKRV/",
                        "https://www.mscdirect.com/product/details/14148480",
                    ],
                },
                {
                    "label": "22 mm × 8 mm × 7 mm sealed bearings",
                    "urls": ["https://www.amazon.co.uk/gp/product/B08H2853D3"],
                },
                {
                    "label": "10 mm × 5 mm × 4 mm sealed bearings",
                    "urls": ["https://www.amazon.co.uk/gp/product/B082PQ6VNJ"],
                },
                {
                    "label": "Compression spring from a spring kit",
                    "urls": ["https://www.amazon.co.uk/gp/product/B000QF7JTO"],
                },
                {
                    "label": "Steel tube 8 mm OD, 95 mm long",
                    "urls": [
                        "https://www.diy.com/departments/varnished-cold-pressed-steel-round-tube-l-1m-dia-8mm-t-1mm/253921_BQ.prd"
                    ],
                },
                {
                    "label": "Brass rod 6 mm diameter, 205 mm long",
                    "urls": ["https://www.amazon.co.uk/dp/B09BPMWRZC"],
                },
                {
                    "label": "2 mm pins",
                    "urls": ["https://www.amazon.co.uk/gp/product/B07M63LBSQ"],
                },
            ],
            "notes": [
                "An adapter plate and a smaller damper gear are included in the print so you can use the Bansbach C2 instead of the D3. The C2 has less damping and a lighter, more realistic feel.",
            ],
        },
    },
    10: {
        "de": {
            "sections": [
                {
                    "title": "Montage",
                    "steps": [
                        "Das kleine Lager in die untere Aussparung des Gehäuses einsetzen.",
                        "2 mm Stifte in den Drehpunktkörper kleben.",
                        "Eine Kerbkörperseite an den unteren und den oberen Kerbkörper montieren (4 × M3-Schrauben).",
                        "Nachdem der Drehpunktkörper eingesetzt ist, die andere Kerbkörperseite montieren (4 × M3-Schrauben).",
                        "Die hohle Stahlstange des Hebels oben in den oberen Teil des Kerbenkörpers einsetzen.",
                        "Der Schiebehebel hat eine feststehende Messingstange, die durch eine Feder in den Aussparungen von Kerbenkörper und Drehzapfenkörper geführt wird (etwas knifflig).",
                        "M3-Madenschrauben festziehen, um die Teile auf den Wellen zu fixieren.",
                        "Den Kunststoffschaft des Drehkörpers durch die Hauptdrehlager an den Seitenrahmen führen.",
                        "Seitenrahmen miteinander verschrauben (4 × M4-Schrauben).",
                        "Distanzstück und Hauptwellenrad hinzufügen. Mit einer M3-Gewindestiftschraube befestigen.",
                        "Zahnräder an Hall-Effekt-Sensor und Dämpfer anbringen.",
                        "Hall-Effekt-Sensor (Zahnradrotation für korrekte Ausgangsleistung ausrichten) und Dämpfer mit M3- und M4-Schrauben montieren.",
                        "Schlitzlichtblocker hinzufügen. Kann eingeklebt werden, wird aber von den Paneelen gehalten.",
                        "Hebel durch den Schlitz in der Frontplatte führen.",
                        "Knöpfe hinzufügen.",
                    ],
                },
            ],
            "parts_title": "Zusätzlich kaufen (nicht im 3D-Druck enthalten)",
            "intro": "Für die Montage werden M3- und M4-Zylinderkopfschrauben sowie M3-Gewindestifte benötigt. Zusätzlich folgende Teile (Amazon, B&Q UK, AliExpress):",
            "parts": [
                {
                    "label": "Hall-Effekt-Drehwinkelsensor",
                    "urls": ["https://www.aliexpress.com/item/1005005806329401.html"],
                },
                {
                    "label": "Rotationsdämpfer",
                    "urls": ["https://www.amazon.co.uk/gp/product/B01N1XDTLX"],
                },
                {
                    "label": "Lager 22 mm × 8 mm × 7 mm",
                    "urls": ["https://www.amazon.co.uk/gp/product/B08H2853D3"],
                },
                {
                    "label": "Lager 10 mm × 5 mm × 4 mm",
                    "urls": ["https://www.amazon.co.uk/gp/product/B082PQ6VNJ"],
                },
                {
                    "label": "Druckfeder aus dem Federnsatz",
                    "urls": ["https://www.amazon.co.uk/gp/product/B000QF7JTO"],
                },
                {
                    "label": "Stahlrohr 8 mm Aussendurchmesser, 95 mm lang",
                    "urls": [
                        "https://www.diy.com/departments/varnished-cold-pressed-steel-round-tube-l-1m-dia-8mm-t-1mm/253921_BQ.prd"
                    ],
                },
                {
                    "label": "Messingstange 6 mm Durchmesser, 205 mm lang",
                    "urls": ["https://www.amazon.co.uk/gp/product/B0BWN9KWHH"],
                },
                {
                    "label": "2 mm Stifte",
                    "urls": ["https://www.amazon.co.uk/gp/product/B07M63LBSQ"],
                },
            ],
            "notes": [
                "Optional: Adapterplatte und kleineres Dämpferzahnrad für den Bansbach C2-Drehdämpfer (statt D3) — leichteres, realistischeres Gefühl: https://www.amazon.co.uk/Bansbach-Easylift-FRT-C2-201G1-Dampers-Standard/dp/B01N0VYKRV/",
            ],
        },
        "en": {
            "sections": [
                {
                    "title": "Assembly",
                    "steps": [
                        "Fit the small bearing into the lower recess of the housing.",
                        "Glue 2 mm pins into the pivot body.",
                        "Mount one detent-body side to the lower and upper detent bodies (4 × M3 screws).",
                        "After the pivot body is in place, mount the other detent-body side (4 × M3 screws).",
                        "Insert the hollow steel lever tube into the top of the upper detent body.",
                        "The sliding lever uses a fixed brass rod guided by a spring in the recesses of the detent body and pivot body (this is a bit fiddly).",
                        "Tighten the M3 set screws to lock the parts on the shafts.",
                        "Pass the plastic shaft of the pivot body through the main pivot bearings in the side frames.",
                        "Screw the side frames together (4 × M4 screws).",
                        "Add spacer and main shaft gear. Secure with an M3 set screw.",
                        "Fit gears to the Hall-effect sensor and the damper.",
                        "Mount the Hall-effect sensor (align gear rotation for correct output) and damper with M3 and M4 screws.",
                        "Add the slot light blocker. It can be glued, but the panels also hold it.",
                        "Pass the lever through the slot in the front plate.",
                        "Add the knobs.",
                    ],
                },
            ],
            "parts_title": "Buy separately (not included with the 3D print)",
            "intro": "You need M3 and M4 cap-head screws plus M3 set screws. Also buy:",
            "parts": [
                {
                    "label": "Hall-effect rotary angle sensor",
                    "urls": ["https://www.aliexpress.com/item/1005005806329401.html"],
                },
                {
                    "label": "Rotary damper",
                    "urls": ["https://www.amazon.co.uk/gp/product/B01N1XDTLX"],
                },
                {
                    "label": "22 mm × 8 mm × 7 mm bearings",
                    "urls": ["https://www.amazon.co.uk/gp/product/B08H2853D3"],
                },
                {
                    "label": "10 mm × 5 mm × 4 mm bearings",
                    "urls": ["https://www.amazon.co.uk/gp/product/B082PQ6VNJ"],
                },
                {
                    "label": "Compression spring from a spring kit",
                    "urls": ["https://www.amazon.co.uk/gp/product/B000QF7JTO"],
                },
                {
                    "label": "Steel tube 8 mm OD, 95 mm long",
                    "urls": [
                        "https://www.diy.com/departments/varnished-cold-pressed-steel-round-tube-l-1m-dia-8mm-t-1mm/253921_BQ.prd"
                    ],
                },
                {
                    "label": "Brass rod 6 mm diameter, 205 mm long",
                    "urls": ["https://www.amazon.co.uk/gp/product/B0BWN9KWHH"],
                },
                {
                    "label": "2 mm pins",
                    "urls": ["https://www.amazon.co.uk/gp/product/B07M63LBSQ"],
                },
            ],
            "notes": [
                "Optional: adapter plate and smaller damper gear for the Bansbach C2 (instead of D3) for a lighter feel: https://www.amazon.co.uk/Bansbach-Easylift-FRT-C2-201G1-Dampers-Standard/dp/B01N0VYKRV/",
            ],
        },
    },
}


def assembly_guide(product_id: int) -> dict | None:
    block = GUIDES.get(int(product_id))
    if not block:
        return None
    lang = current_lang()
    return block.get(lang) or block.get("de")
