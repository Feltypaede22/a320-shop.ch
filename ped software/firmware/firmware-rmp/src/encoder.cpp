#include "encoder.h"

HalfStepEncoder::HalfStepEncoder(uint8_t pin_a, uint8_t pin_b)
    : pin_a_(pin_a), pin_b_(pin_b), last_encoded_(0), last_change_ms_(0) {}

void HalfStepEncoder::begin() {
    pinMode(pin_a_, INPUT_PULLUP);
    pinMode(pin_b_, INPUT_PULLUP);
    uint8_t msb = digitalRead(pin_a_);
    uint8_t lsb = digitalRead(pin_b_);
    last_encoded_ = (msb << 1) | lsb;
}

bool HalfStepEncoder::poll(int8_t &direction) {
    uint8_t msb = digitalRead(pin_a_);
    uint8_t lsb = digitalRead(pin_b_);
    uint8_t encoded = (msb << 1) | lsb;
    if (encoded == last_encoded_) {
        return false;
    }

    uint8_t sum = (last_encoded_ << 2) | encoded;
    direction = 0;

    // Mobiflight EncoderType 2 — half-step (alle gültigen Kanten)
    if (sum == 0b0001 || sum == 0b0111 || sum == 0b1110 || sum == 0b1000) {
        direction = 1;
    } else if (sum == 0b0010 || sum == 0b1011 || sum == 0b1101 || sum == 0b0100) {
        direction = -1;
    }

    uint32_t now = millis();
    if (direction != 0) {
        if (last_change_ms_ != 0 && (now - last_change_ms_) < 4) {
            last_encoded_ = encoded;
            direction = 0;
            return false;
        }
        last_change_ms_ = now;
    }

    last_encoded_ = encoded;
    return direction != 0;
}
