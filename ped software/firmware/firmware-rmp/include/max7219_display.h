#pragma once

#include <Arduino.h>

#include "hardware_config.h"

class Max7219Display {
public:
    Max7219Display(uint8_t din, uint8_t clk, uint8_t cs, uint8_t modules);

    void begin(uint8_t brightness);
    void clear();
    void clearModule(uint8_t module);
    void showText(uint8_t module, const char *text, bool decimal_at_digit3 = false);
    void showFrequency(uint8_t module, const char *text);
    void showSplashSplit(const char *text);
    void showSplashExplicit(const char *left, const char *right);

private:
    uint8_t din_pin_;
    uint8_t clk_pin_;
    uint8_t cs_pin_;
    uint8_t modules_;

    void transferByte(uint8_t value);
    void writeRegister(uint8_t module, uint8_t reg, uint8_t data);
    void setDigit(uint8_t module, uint8_t digit, uint8_t pattern);
};
