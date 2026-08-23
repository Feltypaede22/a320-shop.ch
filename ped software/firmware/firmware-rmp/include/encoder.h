#pragma once

#include <Arduino.h>

class HalfStepEncoder {
public:
    HalfStepEncoder(uint8_t pin_a, uint8_t pin_b);

    void begin();
    bool poll(int8_t &direction);

private:
    uint8_t pin_a_;
    uint8_t pin_b_;
    uint8_t last_encoded_;
    uint32_t last_change_ms_;
};
