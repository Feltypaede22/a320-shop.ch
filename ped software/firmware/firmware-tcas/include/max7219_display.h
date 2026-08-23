#pragma once

#include <Arduino.h>

#include "hardware_config.h"

class Max7219Display {
public:
    Max7219Display(uint8_t din, uint8_t clk, uint8_t cs, uint8_t modules);

    void begin(uint8_t brightness);
    void setBrightness(uint8_t brightness);
    uint8_t brightness() const;
    void clear();
    void showText(uint8_t module, const char *text);
    // Erzwingt Display-Test-Register AUS (0x0F=0) per Roh-SPI. Manche MAX7219
    // (Klone) starten im Display-Test → alle Segmente an (8.8.8.8) und ignorieren
    // jegliche Ziffern-Daten, bis dieses Register explizit gelöscht wird.
    void forceNoDisplayTest();

private:
    uint8_t din_pin_;
    uint8_t clk_pin_;
    uint8_t cs_pin_;
    uint8_t modules_;
};
