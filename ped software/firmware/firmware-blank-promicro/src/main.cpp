// Blank Pro Micro — neutrale Firmware ohne Panel-Identität.
// Wird ueber "Board leer flashen" genutzt, um ein Board vor der
// Neuzuordnung zu einem anderen Panel-Profil zurueckzusetzen.
#include <Arduino.h>

void setup() {
  Serial.begin(115200);
}

void loop() {
  // Absichtlich leer.
}
