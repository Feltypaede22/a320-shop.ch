#pragma once

#include <Arduino.h>

class InputMultiplexer {
public:
    InputMultiplexer(uint8_t data_pin, uint8_t s0, uint8_t s1, uint8_t s2, uint8_t s3, uint8_t channels);

    void begin();
    uint16_t readChannel(uint8_t channel);
    uint8_t readChannelDigital(uint8_t channel);

private:
    uint8_t data_pin_;
    uint8_t s0_pin_;
    uint8_t s1_pin_;
    uint8_t s2_pin_;
    uint8_t s3_pin_;
    uint8_t num_channels_;

    void select(uint8_t channel);
};
