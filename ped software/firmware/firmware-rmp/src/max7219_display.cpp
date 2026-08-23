#include "max7219_display.h"

#include <LedControl.h>
#include <string.h>

// Portiert aus RMP.ino (MAQ) — LedControl + charTo7Seg + Digit-Reihenfolge
static LedControl *lc = nullptr;

namespace {
// MAX7219: digit 0 = rechts, digit 5 = links (lc.setRow(dev, 5-pos, ...))
byte charTo7Seg(char c) {
    if (c == '$') {
        return 0b00000100;
    }
    if (c == 'o') {
        return 0b00011101;
    }
    if (c == 'i') {
        return 0b00010000;
    }
    if (c == 'm') {
        return 0b00010101;
    }
    if (c == 'y') {
        return 0b00111011;
    }

    c = static_cast<char>(toupper(static_cast<unsigned char>(c)));
    switch (c) {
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
        case 'A':
            return 0b01110111;
        case 'B':
            return 0b00011111;
        case 'C':
            return 0b01001110;
        case 'D':
            return 0b00111101;
        case 'E':
            return 0b01001111;
        case 'F':
            return 0b01000111;
        case 'G':
            return 0b01011110;
        case 'H':
            return 0b00110111;
        case 'I':
            return 0b00110000;
        case 'J':
            return 0b00111100;
        case 'L':
            return 0b00001110;
        case 'M':
            return 0b00010101;
        case 'N':
            return 0b00010101;
        case 'O':
            return 0b01111110;
        case 'P':
            return 0b01100111;
        case 'R':
            return 0b00000101;
        case 'S':
            return 0b01011011;
        case 'T':
            return 0b00001111;
        case 'U':
            return 0b00111110;
        case 'W':
            return 0b00111110;
        case 'X':
            return 0b00110111;
        case 'Y':
            return 0b00111011;
        case '-':
            return 0b00000001;
        case ' ':
            return 0b00000000;
        default:
            return 0b00000000;
    }
}

void updateModule(uint8_t device, const char *text) {
    if (lc == nullptr || text == nullptr) {
        return;
    }

    int textPos = 0;
    const int len = static_cast<int>(strlen(text));

    for (int digitPos = 0; digitPos < MAX_DIGITS_PER_MODULE; digitPos++) {
        if (textPos >= len) {
            lc->setRow(device, 5 - digitPos, 0b00000000);
            continue;
        }

        char c = text[textPos];
        if (c == '.') {
            textPos++;
            if (textPos >= len) {
                lc->setRow(device, 5 - digitPos, 0b00000000);
                continue;
            }
            c = text[textPos];
        }

        byte pattern = charTo7Seg(c);
        if (textPos + 1 < len && text[textPos + 1] == '.') {
            pattern |= 0b10000000;
        }

        lc->setRow(device, 5 - digitPos, pattern);
        textPos++;
    }
}
}  // namespace

Max7219Display::Max7219Display(uint8_t din, uint8_t clk, uint8_t cs, uint8_t modules)
    : din_pin_(din), clk_pin_(clk), cs_pin_(cs), modules_(modules) {}

void Max7219Display::begin(uint8_t brightness) {
    static LedControl driver(din_pin_, clk_pin_, cs_pin_, modules_);
    lc = &driver;

    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc->shutdown(dev, false);
        lc->setIntensity(dev, brightness & 0x0F);
        lc->clearDisplay(dev);
    }
}

void Max7219Display::clear() {
    if (lc == nullptr) {
        return;
    }
    for (uint8_t dev = 0; dev < modules_; dev++) {
        lc->clearDisplay(dev);
    }
}

void Max7219Display::clearModule(uint8_t module) {
    if (lc == nullptr || module >= modules_) {
        return;
    }
    lc->clearDisplay(module);
}

void Max7219Display::showText(uint8_t module, const char *text, bool) {
    if (module >= modules_) {
        return;
    }
    updateModule(module, text);
}

void Max7219Display::showFrequency(uint8_t module, const char *text) {
    showText(module, text, false);
}

void Max7219Display::showSplashExplicit(const char *left, const char *right) {
    updateModule(0, left);
    updateModule(1, right);
}

void Max7219Display::showSplashSplit(const char *) {
    showSplashExplicit(SPLASH_LEFT, SPLASH_RIGHT);
}
