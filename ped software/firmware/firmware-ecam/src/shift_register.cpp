#include "shift_register.h"

OutputShiftRegister::OutputShiftRegister(uint8_t latch, uint8_t clock, uint8_t data, uint8_t bits)
    : latch_pin_(latch), clock_pin_(clock), data_pin_(data), num_bits_(bits) {}

void OutputShiftRegister::begin() {
    pinMode(latch_pin_, OUTPUT);
    pinMode(clock_pin_, OUTPUT);
    pinMode(data_pin_, OUTPUT);
    digitalWrite(latch_pin_, LOW);
    digitalWrite(clock_pin_, LOW);
    digitalWrite(data_pin_, LOW);
    write(0);
}

void OutputShiftRegister::write(uint32_t value) {
    digitalWrite(latch_pin_, LOW);
    if (num_bits_ > 24) {
        shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>((value >> 24) & 0xFF));
    }
    if (num_bits_ > 16) {
        shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>((value >> 16) & 0xFF));
    }
    if (num_bits_ > 8) {
        shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>((value >> 8) & 0xFF));
    }
    shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>(value & 0xFF));
    digitalWrite(latch_pin_, HIGH);
}

InputShiftRegister::InputShiftRegister(uint8_t latch, uint8_t clock, uint8_t data, uint8_t bits)
    : latch_pin_(latch), clock_pin_(clock), data_pin_(data), num_bits_(bits) {}

void InputShiftRegister::begin() {
    pinMode(latch_pin_, OUTPUT);
    pinMode(clock_pin_, OUTPUT);
    pinMode(data_pin_, INPUT);
    digitalWrite(latch_pin_, HIGH);
    digitalWrite(clock_pin_, LOW);
}

uint32_t InputShiftRegister::read() {
    digitalWrite(latch_pin_, LOW);
    delayMicroseconds(20);
    digitalWrite(latch_pin_, HIGH);
    delayMicroseconds(20);

    uint8_t raw1 = shiftIn(data_pin_, clock_pin_, MSBFIRST);
    uint8_t raw2 = shiftIn(data_pin_, clock_pin_, MSBFIRST);
    uint8_t in1 = static_cast<uint8_t>(~raw1);
    uint8_t in2 = static_cast<uint8_t>(~raw2);
    uint8_t in3 = 0;
    uint8_t in4 = 0;

    if (num_bits_ > 16) {
        uint8_t raw3 = shiftIn(data_pin_, clock_pin_, MSBFIRST);
        uint8_t raw4 = shiftIn(data_pin_, clock_pin_, MSBFIRST);
        in3 = static_cast<uint8_t>(~raw3);
        in4 = static_cast<uint8_t>(~raw4);
    }

    digitalWrite(latch_pin_, LOW);
    delayMicroseconds(20);
    digitalWrite(latch_pin_, HIGH);
    delayMicroseconds(20);

    uint8_t clock_pulses = num_bits_;
    if (clock_pulses > 32) {
        clock_pulses = 32;
    }
    for (uint8_t i = 0; i < clock_pulses; ++i) {
        digitalWrite(clock_pin_, LOW);
        delayMicroseconds(5);
        digitalWrite(clock_pin_, HIGH);
        delayMicroseconds(5);
    }

    if (num_bits_ <= 8) {
        return in1;
    }
    if (num_bits_ <= 16) {
        return (static_cast<uint32_t>(in2) << 8) | in1;
    }
    return (static_cast<uint32_t>(in4) << 24) |
           (static_cast<uint32_t>(in3) << 16) |
           (static_cast<uint32_t>(in2) << 8) |
           in1;
}
