#include "max7219_display.h"

#include <LedControl.h>
#include <string.h>

// Global LedControl wie MAQ ATC.ino — kein static-in-begin (verhindert Stuck-Display)
static LedControl lc(MAX_DIN_PIN, MAX_CLK_PIN, MAX_CS_PIN, MAX_MODULES);
static uint8_t active_brightness = MAX_BRIGHTNESS;

namespace {
byte charTo7Seg(char c) {
    c = static_cast<char>(toupper(static_cast<unsigned char>(c)));
    switch (c) {
        case '@':
            return 0b01101111;
        case 'O':
            return 0b01111110;
        case 'N':
            return 0b01010100;
        case 'L':
            return 0b00001110;
        case 'I':
            return 0b00110000;
        case '0':
            return 0b01111110;
        case '1':
            return 0b00110000;
        case '2':
            return 0b01101101;
        case '3':
            return 0b01111001;
        case '4':
            return 0b00110011;
        case '5':
            return 0b01011011;
        case '6':
            return 0b01011111;
        case '7':
            return 0b01110000;
        case '8':
            return 0b01111111;
        case '9':
            return 0b01111011;
        case '-':
            return 0b00000001;
        case ' ':
            return 0b00000000;
        default:
            return 0b00000000;
    }
}

void updateModule(uint8_t device, const char *text) {
    if (text == nullptr) {
        return;
    }

    lc.shutdown(device, false);
    lc.setIntensity(device, active_brightness & 0x0F);

    int textPos = 0;
    const int len = static_cast<int>(strlen(text));

    for (int digitPos = 0; digitPos < MAX_DIGITS_PER_MODULE; digitPos++) {
        const int hardwareDigit = (MAX_DIGITS_PER_MODULE - 1) - digitPos;
        if (textPos >= len) {
            lc.setRow(device, hardwareDigit, 0b00000000);
            continue;
        }

        char c = text[textPos++];
        lc.setRow(device, hardwareDigit, charTo7Seg(c));
    }
}
}  // namespace

Max7219Display::Max7219Display(uint8_t din, uint8_t clk, uint8_t cs, uint8_t modules)
    : din_pin_(din), clk_pin_(clk), cs_pin_(cs), modules_(modules) {}

void Max7219Display::forceNoDisplayTest() {
    // Display-Test (Reg 0x0F) und Shutdown (0x0C) per Raw-SPI + LedControl.
    pinMode(din_pin_, OUTPUT);
    pinMode(clk_pin_, OUTPUT);
    pinMode(cs_pin_, OUTPUT);
    digitalWrite(cs_pin_, LOW);
    for (uint8_t dev = 0; dev < modules_; dev++) {
        shiftOut(din_pin_, clk_pin_, MSBFIRST, 0x0F);
        shiftOut(din_pin_, clk_pin_, MSBFIRST, 0x00);
    }
    for (uint8_t dev = 0; dev < modules_; dev++) {
        shiftOut(din_pin_, clk_pin_, MSBFIRST, 0x0C);
        shiftOut(din_pin_, clk_pin_, MSBFIRST, 0x01);
    }
    digitalWrite(cs_pin_, HIGH);
    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc.shutdown(dev, false);
        lc.setIntensity(dev, active_brightness & 0x0F);
        lc.clearDisplay(dev);
    }
}

void Max7219Display::begin(uint8_t brightness) {
    active_brightness = brightness & 0x0F;
    forceNoDisplayTest();
    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc.shutdown(dev, false);
        lc.setIntensity(dev, active_brightness);
        lc.clearDisplay(dev);
    }
    forceNoDisplayTest();
}

void Max7219Display::setBrightness(uint8_t brightness) {
    active_brightness = brightness & 0x0F;
    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc.setIntensity(dev, active_brightness);
    }
}

uint8_t Max7219Display::brightness() const {
    return active_brightness;
}

void Max7219Display::clear() {
    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc.clearDisplay(dev);
    }
}

void Max7219Display::showText(uint8_t module, const char *text) {
    if (module >= modules_) {
        return;
    }
    forceNoDisplayTest();
    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc.shutdown(dev, false);
    }
    forceNoDisplayTest();
    updateModule(module, text);
    forceNoDisplayTest();
}
