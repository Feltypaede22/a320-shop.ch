#pragma once

#include <Arduino.h>

class OutputShiftRegister {
public:
    OutputShiftRegister(uint8_t latch, uint8_t clock, uint8_t data, uint8_t bits);

    void begin();
    void write(uint32_t value);

private:
    uint8_t latch_pin_;
    uint8_t clock_pin_;
    uint8_t data_pin_;
    uint8_t num_bits_;
};

class InputShiftRegister {
public:
    InputShiftRegister(uint8_t latch, uint8_t clock, uint8_t data, uint8_t bits);

    void begin();
    uint32_t read();

private:
    uint8_t latch_pin_;
    uint8_t clock_pin_;
    uint8_t data_pin_;
    uint8_t num_bits_;
};
