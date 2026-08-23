// Fenix Connect JSON serial (fenix_bridge.py) — parallel zu MAQ-Tokens in RMP.ino

static char fenixJsonBuf[220];
static uint16_t fenixJsonLen = 0;
static bool fenixJsonActive = false;
static unsigned long fenixReadyLastMs = 0;

static int fenixJsonIntAfter(const char *json, const char *key) {
  const char *p = strstr(json, key);
  if (!p) return -1;
  p += strlen(key);
  while (*p == ' ' || *p == ':' || *p == '"') p++;
  return atoi(p);
}

static void fenixJsonExtractText(const char *json, char *out, size_t outLen) {
  const char *p = strstr(json, "\"text\"");
  if (!p) { out[0] = 0; return; }
  p = strchr(p, ':');
  if (!p) { out[0] = 0; return; }
  p++;
  while (*p == ' ') p++;
  if (*p != '"') { out[0] = 0; return; }
  p++;
  size_t i = 0;
  while (*p && *p != '"' && i + 1 < outLen) out[i++] = *p++;
  out[i] = 0;
}

void handleFenixBridgeJson(const char *json) {
  if (strstr(json, "\"splash\"")) {
    if (fenixJsonIntAfter(json, "\"splash\"") == 0) {
      bootMessageShown = false;
      for (int d = 0; d < 6; d++) {
        lc.setRow(DISP_LEFT, d, 0);
        lc.setRow(DISP_RIGHT, d, 0);
      }
    }
    return;
  }
  if (strstr(json, "\"sr\"")) {
    int sr = fenixJsonIntAfter(json, "\"sr\"");
    if (sr >= 0) {
      desiredLedState = (uint16_t)sr;
      applyLEDOutputs();
    }
    return;
  }
  if (strstr(json, "\"disp\"")) {
    int disp = fenixJsonIntAfter(json, "\"disp\"");
    char txt[16];
    fenixJsonExtractText(json, txt, sizeof(txt));
    if (displayBrightness <= 0 && txt[0] != 0 && txt[0] != ' ') {
      setDisplayBrightness(15);
    }
    if (disp == 0) {
      strncpy(displayLeft, txt, 11);
      displayLeft[11] = 0;
      updateDisplay(DISP_LEFT, displayLeft);
    } else {
      strncpy(displayRight, txt, 11);
      displayRight[11] = 0;
      updateDisplay(DISP_RIGHT, displayRight);
    }
    return;
  }
  if (strstr(json, "\"device\"")) {
    if (strstr(json, "Backlight_BRT") || strstr(json, "Backlight_Brt")) {
      int st = fenixJsonIntAfter(json, "\"state\"");
      if (st < 0) st = 0;
      desiredBrightness = constrain(st, 0, 255);
      if (st > 0) {
        uint8_t dispBl = constrain((uint8_t)((255 - st) / 17), 1, 15);
        setDisplayBrightness(dispBl);
      } else {
        setDisplayBrightness(0);
      }
      applyLEDOutputs();
    } else if (strstr(json, "ILS_SEL")) {
      desiredIlsLed = fenixJsonIntAfter(json, "\"state\"") != 0;
      applyLEDOutputs();
    } else if (strstr(json, "MLS_SEL")) {
      desiredMlsLed = fenixJsonIntAfter(json, "\"state\"") != 0;
      applyLEDOutputs();
    }
  }
}

bool fenixBridgeConsumeSerialChar(char c) {
  if (c == '\r') return true;
  if (c == '{' || fenixJsonActive) {
    if (c == '\n') {
      if (fenixJsonLen > 0) {
        fenixJsonBuf[fenixJsonLen] = 0;
        handleFenixBridgeJson(fenixJsonBuf);
        fenixJsonLen = 0;
      }
      fenixJsonActive = false;
      return true;
    }
    if (fenixJsonLen < sizeof(fenixJsonBuf) - 1) {
      fenixJsonBuf[fenixJsonLen++] = c;
    }
    fenixJsonActive = true;
    return true;
  }
  return false;
}

void sendFenixBridgeReady() {
  Serial.println(F("{\"status\":\"ready\",\"panel\":\"RMP\",\"inputs\":16}"));
}

void pollFenixBridgeReady(unsigned long now) {
  if (now - fenixReadyLastMs >= 3000) {
    sendFenixBridgeReady();
    fenixReadyLastMs = now;
  }
}
