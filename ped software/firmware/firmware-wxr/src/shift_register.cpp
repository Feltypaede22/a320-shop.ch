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
    if (num_bits_ > 8) {
        shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>((value >> 8) & 0xFF));
    }
    shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>(value & 0xFF));
    digitalWrite(latch_pin_, HIGH);
}
