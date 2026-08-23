import re
import urllib.request

u = (
    "https://raw.githubusercontent.com/MobiFlight/mobiflight-panels/main/"
    "aircraft/airbus-a32x/overhead/mini-overhead/MiniOverheadFenix.mcc"
)
req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
text = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")

for pat in (
    "A_OH_LIGHTING",
    "S_OH_INT_LT",
    "LIGHTING_OVD",
    "POTENTIOMETER:86",
    "INT_LT",
    "Integral",
):
    print(pat, text.count(pat))

for m in re.finditer(
    r"<description>([^<]*Integral[^<]*)</description>([\s\S]{0,1200})", text, re.I
):
    print("===", m.group(1), "===")
    chunk = m.group(0)
    for sm in re.finditer(
        r'Value="([^"]+)"|command="([^"]+)"|expression="([^"]+)"', chunk
    ):
        print(" ", sm.group(1) or sm.group(2) or sm.group(3))
    print()

# any lighting ovd nearby
for m in re.finditer(r".{0,80}A_OH_LIGHTING[^\s\"<]*.{0,80}", text):
    print("CTX:", m.group(0).replace("\n", " ")[:200])
