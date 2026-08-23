#include <Arduino.h>
#include <avr/wdt.h>

void setup() {
    wdt_disable();
    // RX LED (pin 17, active LOW) blinken um zu zeigen dass App läuft
    pinMode(17, OUTPUT);
    for (int i = 0; i < 6; i++) {
        digitalWrite(17, i % 2 == 0 ? LOW : HIGH);
        delay(200);
    }
    digitalWrite(17, HIGH); // aus
    Serial.begin(115200);
    delay(500);
}

void loop() {
    Serial.println("{\"status\":\"ready\",\"panel\":\"PED-WXR\",\"fw\":\"test\"}");
    delay(3000);
}
