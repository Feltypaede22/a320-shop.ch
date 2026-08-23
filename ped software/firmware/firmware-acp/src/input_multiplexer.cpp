#include "input_multiplexer.h"

InputMultiplexer::InputMultiplexer(
    uint8_t data_pin,
    uint8_t s0,
    uint8_t s1,
    uint8_t s2,
    uint8_t s3,
    uint8_t channels)
    : data_pin_(data_pin),
      s0_pin_(s0),
      s1_pin_(s1),
      s2_pin_(s2),
      s3_pin_(s3),
      num_channels_(channels) {}

void InputMultiplexer::begin() {
    pinMode(data_pin_, INPUT);
    pinMode(s0_pin_, OUTPUT);
    pinMode(s1_pin_, OUTPUT);
    pinMode(s2_pin_, OUTPUT);
    pinMode(s3_pin_, OUTPUT);
}

void InputMultiplexer::select(uint8_t channel) {
    digitalWrite(s0_pin_, channel & 0x01);
    digitalWrite(s1_pin_, (channel >> 1) & 0x01);
    digitalWrite(s2_pin_, (channel >> 2) & 0x01);
    digitalWrite(s3_pin_, (channel >> 3) & 0x01);
    delayMicroseconds(40);
}

uint16_t InputMultiplexer::readChannel(uint8_t channel) {
    if (channel >= num_channels_) {
        return 0;
    }
    select(channel);
    return static_cast<uint16_t>(analogRead(data_pin_));
}

uint8_t InputMultiplexer::readChannelDigital(uint8_t channel) {
    if (channel >= num_channels_) {
        return 0;
    }
    select(channel);
    return digitalRead(data_pin_) == HIGH ? 1 : 0;
}
